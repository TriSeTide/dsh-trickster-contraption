"""Synchronous Ayla API client.

Responsibilities:
- one httpx.Client with optional MockTransport injection for tests;
- Bearer token injection and exactly one 401 refresh+replay;
- session persistence via SessionStore (0600);
- consistent JSON error parsing into ApiError/AuthError;
- Phase 1 auth/chat/media methods via mixins.

Secrets (token, signed URLs) are never logged by this module.
"""
from __future__ import annotations

import os
import threading
from pathlib import Path
from typing import Any

import httpx

from ..config import SESSION_PATH, get_base_url
from ..errors import ApiError, AuthError
from .auth import AuthAPI, SessionStore
from .chat import ChatAPI
from .favorites import FavoritesAPI
from .games import GamesAPI
from .live import LiveAPI
from .media import MediaAPI
from .posts import PostsAPI
from .search import SearchAPI
from .users import UsersAPI
from .voice import VoiceAPI


def _normalise_no_proxy_env() -> None:
    """Rewrite bracketed IPv6 NO_PROXY entries into httpx-safe form.

    Some Windows shells export entries such as [::1] in NO_PROXY. httpx
    parses the trailing ":1]" as an invalid port and raises httpx.InvalidURL
    while constructing any client, which would break every network entry
    point before a request is made. Stripping the brackets keeps exactly the
    same bypass host in the standard ::1 form.

    The helper is idempotent and runs both at import time and at the start of
    AylaClient.__init__ so a process that mutates the environment later is
    still protected.
    """
    for key in ("NO_PROXY", "no_proxy"):
        value = os.environ.get(key)
        if not value:
            continue
        items: list[str] = []
        changed = False
        for raw in value.split(","):
            item = raw.strip()
            if not item:
                continue
            if item.startswith("[") and item.endswith("]"):
                item = item[1:-1]
                changed = True
            items.append(item)
        if changed:
            os.environ[key] = ",".join(items)


# Protect every import path that builds an AylaClient (including test fixtures
# that construct clients with a mocked transport).
_normalise_no_proxy_env()


class AylaClient(
    AuthAPI,
    ChatAPI,
    MediaAPI,
    PostsAPI,
    VoiceAPI,
    LiveAPI,
    GamesAPI,
    SearchAPI,
    FavoritesAPI,
    UsersAPI,
):
    """Synchronous REST client used by the runtime and MCP bridge."""

    API_PREFIX = "/api/v1"

    def __init__(
        self,
        base_url: str | None = None,
        token_path: str | Path | None = None,
        *,
        transport: httpx.BaseTransport | None = None,
        timeout: float = 15.0,
        session_store: SessionStore | None = None,
    ) -> None:
        # A later env mutation (tests, plugin host) must not reach httpx with a
        # malformed bracketed IPv6 NO_PROXY entry.
        _normalise_no_proxy_env()
        base = str(base_url or get_base_url()).rstrip("/")
        if base.endswith(self.API_PREFIX):
            self.api_base = base
            self.root_url = base[: -len(self.API_PREFIX)]
        else:
            self.root_url = base
            self.api_base = base + self.API_PREFIX
        self.base_url = self.root_url
        self.timeout = timeout
        self.session = session_store or SessionStore(token_path if token_path is not None else SESSION_PATH)
        self._http = httpx.Client(timeout=timeout, transport=transport, follow_redirects=True)
        self._lock = threading.RLock()
        self._access_token: str | None = None
        self._refresh_token: str | None = None
        self._user: dict[str, Any] | None = None
        self._load_session()

    # -- lifecycle ---------------------------------------------------------
    def close(self) -> None:
        self._http.close()

    def __enter__(self) -> "AylaClient":
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.close()

    # -- public properties -------------------------------------------------
    @property
    def access_token(self) -> str | None:
        return self._access_token

    @property
    def refresh_token(self) -> str | None:
        return self._refresh_token

    @property
    def user(self) -> dict[str, Any] | None:
        return self._user

    @property
    def is_authenticated(self) -> bool:
        return bool(self._access_token)

    # -- public raw helpers ------------------------------------------------
    def get(self, path: str, params: dict[str, Any] | None = None) -> Any:
        return self._request("GET", path, params=params)

    def post(self, path: str, json: Any = None) -> Any:
        return self._request("POST", path, json=json)

    def patch(self, path: str, json: Any = None) -> Any:
        return self._request("PATCH", path, json=json)

    def delete(self, path: str | None = None) -> Any:
        if not path:
            raise ValueError("delete 需要 path")
        return self._request("DELETE", path)

    # -- session -----------------------------------------------------------
    def _load_session(self) -> None:
        data = self.session.load()
        access = data.get("access") or data.get("access_token")
        refresh = data.get("refresh") or data.get("refresh_token")
        self._access_token = str(access) if access else None
        self._refresh_token = str(refresh) if refresh else None
        user = data.get("user")
        self._user = user if isinstance(user, dict) else None

    def _persist(self) -> None:
        self.session.save(
            {
                "access": self._access_token,
                "refresh": self._refresh_token,
                "user": self._user,
            }
        )

    def _clear_session(self) -> None:
        self._access_token = None
        self._refresh_token = None
        self._user = None
        self.session.clear()

    # -- URL / error helpers ----------------------------------------------
    def _url(self, path: str) -> str:
        if path.startswith(("http://", "https://")):
            return path
        if path.startswith("/api/"):
            return self.root_url + path
        if path.startswith("/"):
            return self.api_base + path
        return self.api_base + "/" + path

    @staticmethod
    def _safe_json(resp: httpx.Response) -> Any:
        try:
            return resp.json()
        except (ValueError, TypeError):
            return None

    @staticmethod
    def _format_error(resp: httpx.Response, data: Any) -> str:
        if isinstance(data, dict):
            detail = data.get("detail")
            if detail is not None:
                if isinstance(detail, (list, tuple)):
                    return "；".join(str(item) for item in detail) or f"HTTP {resp.status_code}"
                return str(detail)
            parts: list[str] = []
            for key, value in data.items():
                if isinstance(value, (list, tuple)):
                    rendered = "，".join(str(item) for item in value)
                else:
                    rendered = str(value)
                parts.append(f"{key}: {rendered}")
            if parts:
                return "；".join(parts)
        if data is not None and not isinstance(data, dict):
            text = str(data).strip()
            if text:
                return text[:500]
        text = (resp.text or "").strip()
        if text:
            return text[:500]
        return f"HTTP {resp.status_code}"

    # -- request core ------------------------------------------------------
    def _request(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        json: Any = None,
        content: bytes | None = None,
        headers: dict[str, str] | None = None,
        auth: bool = True,
        retry_401: bool = True,
    ) -> Any:
        url = self._url(path)
        used_access = self._access_token
        request_headers = dict(headers or {})
        if auth and used_access:
            request_headers.setdefault("Authorization", f"Bearer {used_access}")
        try:
            resp = self._http.request(
                method,
                url,
                params=params,
                json=json,
                content=content,
                headers=request_headers,
            )
        except httpx.HTTPError as exc:
            # Deliberately no URL in the message (it cannot contain tokens here,
            # but keeping errors URL-free satisfies the security contract).
            raise ApiError(0, "无法连接服务器，请稍后重试", None) from exc

        if (
            resp.status_code == 401
            and auth
            and retry_401
            and self._refresh_token
        ):
            with self._lock:
                if self._access_token == used_access:
                    self._refresh_locked()
            retry_headers = dict(headers or {})
            retry_headers.setdefault(
                "Authorization", f"Bearer {self._access_token}"
            )
            try:
                resp = self._http.request(
                    method,
                    url,
                    params=params,
                    json=json,
                    content=content,
                    headers=retry_headers,
                )
            except httpx.HTTPError as exc:
                raise ApiError(0, "无法连接服务器，请稍后重试", None) from exc

        if resp.status_code >= 400:
            data = self._safe_json(resp)
            message = self._format_error(resp, data)
            if resp.status_code == 401 and auth:
                self._clear_session()
                raise AuthError(message or "登录已过期，请重新登录")
            raise ApiError(resp.status_code, message, data)

        if resp.status_code == 204 or not resp.content:
            return None
        return self._safe_json(resp) if self._is_json(resp) else resp.text

    @staticmethod
    def _is_json(resp: httpx.Response) -> bool:
        ctype = (resp.headers.get("content-type") or "").lower()
        return "json" in ctype