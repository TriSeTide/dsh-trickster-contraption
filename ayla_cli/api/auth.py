"""Session persistence + authentication endpoints for the Ayla CLI.

The token file must always be private (0600).  On Windows POSIX mode bits are
not fully honoured, so we still call os.chmod(0o600) and best-effort restrict
the ACL with icacls; tokens are never printed or logged.
"""
from __future__ import annotations

import base64
import json
import os
import stat
import subprocess
import threading
import time
from pathlib import Path
from typing import Any, TYPE_CHECKING

from ..config import SESSION_PATH
from ..errors import ApiError, AuthError

if TYPE_CHECKING:  # pragma: no cover - typing only
    import httpx


SESSION_VERSION = 1


def _chmod_private(path: Path) -> None:
    """Apply owner-only permissions, cross-platform best effort."""
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass
    if os.name == "nt":
        # NTFS: strip inheritance and grant only the current user.  Failure is
        # non-fatal because %USERPROFILE% is already owner-restricted.
        user = os.environ.get("USERNAME")
        if not user:
            return
        try:
            subprocess.run(
                [
                    "icacls",
                    str(path),
                    "/inheritance:r",
                    "/grant:r",
                    f"{user}:F",
                ],
                check=False,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=5,
            )
        except (OSError, subprocess.SubprocessError):
            pass


class SessionStore:
    """Read/write the CLI session file with private permissions."""

    def __init__(self, path: str | os.PathLike[str] | None = None) -> None:
        self.path = Path(path) if path is not None else Path(SESSION_PATH)

    def load(self) -> dict[str, Any]:
        try:
            raw = self.path.read_text(encoding="utf-8")
        except (FileNotFoundError, OSError):
            return {}
        try:
            data = json.loads(raw)
        except (ValueError, TypeError):
            return {}
        return data if isinstance(data, dict) else {}

    def save(self, data: dict[str, Any]) -> None:
        payload = dict(data)
        payload.setdefault("version", SESSION_VERSION)
        payload["updated_at"] = int(time.time())
        self.path.parent.mkdir(parents=True, exist_ok=True)
        if os.name != "nt":
            try:
                os.chmod(self.path.parent, 0o700)
            except OSError:
                pass
        tmp = self.path.with_name(self.path.name + ".tmp")
        text = json.dumps(payload, ensure_ascii=False, sort_keys=True)
        # Create the temp file with 0600 from the start.
        flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC
        mode = 0o600 if os.name != "nt" else 0o666
        fd = os.open(tmp, flags, mode)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(text)
        finally:
            _chmod_private(tmp)
        os.replace(tmp, self.path)
        _chmod_private(self.path)

    def clear(self) -> None:
        try:
            self.path.unlink()
        except FileNotFoundError:
            pass
        except OSError:
            pass

    def exists(self) -> bool:
        return self.path.exists()

    @staticmethod
    def is_private(path: str | os.PathLike[str]) -> bool:
        """Return True when the file is not group/world readable on POSIX.

        On Windows POSIX bits are meaningless; the NTFS profile ACL is the
        effective control and we return True after save() has applied the
        best-effort hardening above.
        """
        p = Path(path)
        if not p.exists():
            return False
        if os.name == "nt":
            return True
        mode = stat.S_IMODE(p.stat().st_mode)
        return (mode & 0o077) == 0


def _jwt_exp(token: str) -> float | None:
    """Best-effort read of a JWT exp claim without extra dependencies."""
    try:
        payload_b64 = token.split(".")[1]
        padding = "=" * (-len(payload_b64) % 4)
        raw = base64.urlsafe_b64decode(payload_b64 + padding)
        data = json.loads(raw.decode("utf-8"))
        exp = data.get("exp")
        return float(exp) if exp is not None else None
    except Exception:  # malformed/opaque token -> treat as no expiry hint
        return None


class AuthAPI:
    """Mixin: login / refresh / me / badges / logout.

    Relies on the host client for _request, _persist, _clear_session and the
    token attributes.
    """

    # -- provided by AylaClient -------------------------------------------
    _access_token: str | None
    _refresh_token: str | None
    _user: dict[str, Any] | None
    _lock: threading.RLock
    session: SessionStore

    # -- public API --------------------------------------------------------
    def login(self, username: str, password: str) -> dict[str, Any]:
        try:
            data = self._request(  # type: ignore[attr-defined]
                "POST",
                "/auth/login/",
                json={"username": username, "password": password},
                auth=False,
                retry_401=False,
            )
        except ApiError as exc:
            # Backend detail is user-facing for D2; never include the request.
            raise AuthError(str(exc) or "登录失败") from exc
        except AuthError as exc:
            raise AuthError(str(exc) or "登录失败") from exc

        if not isinstance(data, dict) or not data.get("access"):
            raise AuthError("登录失败：服务器未返回 access token")
        self._access_token = str(data["access"])
        self._refresh_token = str(data["refresh"]) if data.get("refresh") else None
        self._user = None
        # Persist immediately so a transient /me/ failure does not lose login.
        self._persist()  # type: ignore[attr-defined]
        try:
            self.current_user(force=True)
        except (ApiError, AuthError):
            # Tokens remain valid; caller can retry /me later.
            pass
        return {
            "access": self._access_token,
            "refresh": self._refresh_token,
            "user": self._user,
        }

    # -- registration / account maintenance --------------------------------
    def send_email_code(self, email: str) -> dict[str, Any]:
        """POST /auth/send-email-code/ — request a registration email code."""
        data = self._request(  # type: ignore[attr-defined]
            "POST",
            "/auth/send-email-code/",
            json={"email": email},
            auth=False,
            retry_401=False,
        )
        return data if isinstance(data, dict) else {}

    def register(self, payload: dict[str, Any]) -> dict[str, Any]:
        """POST /auth/register/ and persist the returned token pair."""
        try:
            data = self._request(  # type: ignore[attr-defined]
                "POST",
                "/auth/register/",
                json=dict(payload),
                auth=False,
                retry_401=False,
            )
        except ApiError as exc:
            raise AuthError(str(exc) or "注册失败") from exc
        except AuthError as exc:
            raise AuthError(str(exc) or "注册失败") from exc
        if not isinstance(data, dict) or not data.get("access"):
            raise AuthError("注册失败：服务器未返回 access token")
        self._access_token = str(data["access"])
        self._refresh_token = str(data["refresh"]) if data.get("refresh") else None
        user = data.get("user")
        self._user = user if isinstance(user, dict) else None
        self._persist()  # type: ignore[attr-defined]
        return data

    def change_password(self, payload: dict[str, Any]) -> dict[str, Any]:
        data = self._request(  # type: ignore[attr-defined]
            "POST", "/auth/change-password/", json=dict(payload)
        )
        return data if isinstance(data, dict) else {}

    def change_email(self, payload: dict[str, Any]) -> dict[str, Any]:
        data = self._request(  # type: ignore[attr-defined]
            "POST", "/auth/change-email/", json=dict(payload)
        )
        return data if isinstance(data, dict) else {}

    def logout(self) -> None:
        self._access_token = None
        self._refresh_token = None
        self._user = None
        self._clear_session()  # type: ignore[attr-defined]

    def refresh(self) -> str:
        with self._lock:
            self._refresh_locked()
        return self._access_token or ""

    def refresh_if_needed(self) -> None:
        if not self._access_token:
            raise AuthError("尚未登录")
        exp = _jwt_exp(self._access_token)
        if exp is not None and exp - time.time() < 60:
            self.refresh()

    def me(self) -> dict[str, Any]:
        data = self.get("/me/")  # type: ignore[attr-defined]
        if isinstance(data, dict):
            self._user = data
            self._persist()  # type: ignore[attr-defined]
            return data
        return {}

    def ensure_access_token(self, skew_seconds: int = 60) -> str | None:
        """Return a usable access token, refreshing it when expiring/expired.

        WebSocket handshakes cannot trigger the REST 401 refresh path, so
        sockets must ask for a fresh token before connecting.
        """
        token = self._access_token
        if token and not self._token_expiring(token, skew_seconds):
            return token
        if not self._refresh_token:
            return token
        with self._lock:
            if self._access_token == token:
                try:
                    self._refresh_locked()
                except AuthError:
                    return self._access_token
        return self._access_token

    @staticmethod
    def _token_expiring(token: str, skew_seconds: int) -> bool:
        try:
            payload = token.split(".")[1]
            payload += "=" * (-len(payload) % 4)
            data = json.loads(base64.urlsafe_b64decode(payload.encode()))
            exp = float(data.get("exp") or 0)
        except Exception:
            return False
        return bool(exp) and time.time() >= exp - skew_seconds

    def current_user(self, force: bool = False) -> dict[str, Any]:
        if self._user and not force:
            return self._user
        if not self._access_token:
            raise AuthError("尚未登录")
        return self.me()

    def get_badges(self) -> dict[str, Any]:
        data = self.get("/me/badges/")  # type: ignore[attr-defined]
        return data if isinstance(data, dict) else {}

    # -- internals ---------------------------------------------------------
    def _refresh_locked(self) -> None:
        """Refresh access token.  Caller must hold self._lock."""
        refresh_token = self._refresh_token
        if not refresh_token:
            self._clear_session()  # type: ignore[attr-defined]
            raise AuthError("登录已过期，请重新登录")
        try:
            resp: "httpx.Response" = self._http.post(  # type: ignore[attr-defined]
                self._url("/auth/refresh/"),  # type: ignore[attr-defined]
                json={"refresh": refresh_token},
            )
        except Exception as exc:  # httpx transport-level failures
            raise AuthError("无法连接服务器，请稍后重试") from exc
        if resp.status_code >= 400:
            data = self._safe_json(resp)  # type: ignore[attr-defined]
            message = self._format_error(resp, data)  # type: ignore[attr-defined]
            self._clear_session()  # type: ignore[attr-defined]
            raise AuthError(message or "登录已过期，请重新登录")
        data = self._safe_json(resp)  # type: ignore[attr-defined]
        if not isinstance(data, dict) or not data.get("access"):
            self._clear_session()  # type: ignore[attr-defined]
            raise AuthError("刷新登录状态失败，请重新登录")
        self._access_token = str(data["access"])
        if data.get("refresh"):
            self._refresh_token = str(data["refresh"])
        self._persist()  # type: ignore[attr-defined]