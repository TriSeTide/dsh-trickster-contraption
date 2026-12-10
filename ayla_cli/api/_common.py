"""Shared helpers for Phase 2 API mixins.

Every list method returns a stable pagination envelope::

    {"results": [...], "total": int, "has_more": bool, "next_cursor": str | None}

Legacy array responses are wrapped, so page builders can rely on one shape.
"""
from __future__ import annotations

from typing import Any, TYPE_CHECKING

from ..errors import AuthError

if TYPE_CHECKING:  # pragma: no cover - typing only
    from .client import AylaClient


def as_rows(data: Any) -> list[dict[str, Any]]:
    """Return dict rows from a raw list or a {"results": [...]} envelope."""
    if isinstance(data, list):
        return [item for item in data if isinstance(item, dict)]
    if isinstance(data, dict):
        rows = data.get("results")
        if isinstance(rows, list):
            return [item for item in rows if isinstance(item, dict)]
    return []


def as_page(data: Any) -> dict[str, Any]:
    """Normalize list/envelope responses into the CLI pagination envelope."""
    if isinstance(data, dict) and isinstance(data.get("results"), list):
        results = [item for item in data["results"] if isinstance(item, dict)]
        page: dict[str, Any] = {
            "results": results,
            "total": data.get("total", len(results)),
            "has_more": bool(data.get("has_more", False)),
            "next_cursor": data.get("next_cursor"),
        }
        # Preserve directory totals used by sidebar badges.
        if "total_member_count" in data:
            page["total_member_count"] = data.get("total_member_count")
        return page
    rows = as_rows(data)
    return {
        "results": rows,
        "total": len(rows),
        "has_more": False,
        "next_cursor": None,
    }


def clean_params(params: dict[str, Any]) -> dict[str, Any]:
    """Drop unset optional query parameters; keep 0/False when meaningful."""
    return {
        key: value
        for key, value in params.items()
        if value is not None and value != ""
    }


def current_user_id(client: "AylaClient") -> str:
    """Current account id, falling back to /me/ when not cached."""
    user = getattr(client, "user", None)
    if isinstance(user, dict):
        user_id = user.get("id")
        if user_id is not None and str(user_id) != "":
            return str(user_id)
    try:
        data = client.current_user()  # type: ignore[attr-defined]
    except Exception as exc:  # AuthError or transport failure
        raise AuthError("尚未登录") from exc
    if not isinstance(data, dict) or data.get("id") in (None, ""):
        raise AuthError("尚未登录")
    return str(data["id"])


def payload_dict(payload: Any, text_key: str) -> dict[str, Any]:
    """Accept a dict payload or a plain string shorthand."""
    if isinstance(payload, str):
        return {text_key: payload}
    if isinstance(payload, dict):
        return dict(payload)
    raise TypeError("payload 必须是 dict 或 str")


def with_idempotency(payload: dict[str, Any], idempotency_key: str | None) -> dict[str, Any]:
    """Attach an idempotency key only when the caller supplied one."""
    if idempotency_key is not None:
        payload.setdefault("idempotency_key", idempotency_key)
    return payload


def group_scope(group: Any) -> str | None:
    """Translate a group id into the backend's scope=group:<id> form."""
    if group is None or group == "":
        return None
    return f"group:{group}"
