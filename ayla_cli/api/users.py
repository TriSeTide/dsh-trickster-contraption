"""Users, profile, friends and request actions (Phase 2).

Routes match apps/accounts/urls.py (+ chat request/invite actions):
    GET   /users/<id>/
    GET   /users/search/
    PATCH /me/profile/
    GET   /friends/
    GET/POST /friends/requests/
    POST  /friends/requests/<id>/action/
    DELETE /friends/<user_id>/
"""
from __future__ import annotations

from typing import Any, TYPE_CHECKING

from ._common import as_page, current_user_id

if TYPE_CHECKING:  # pragma: no cover
    from .client import AylaClient

_FRIEND_REQUEST_KINDS = {"friend", "friends", "friend_request"}
_JOIN_REQUEST_KINDS = {"join", "join_request", "group_join", "group_join_request"}
_INVITE_KINDS = {"invite", "invites", "group_invite"}
_NOTICE_KINDS = {"notice", "notices", "leave_notice", "group_notice"}


class UsersAPI:
    """Mixin: user profiles and social graph operations."""

    def get_user(self, user_id: str) -> dict[str, Any]:
        data = self.get(f"/users/{user_id}/")  # type: ignore[attr-defined]
        return data if isinstance(data, dict) else {}

    def search_users(self, q: str, cursor: str | None = None, limit: int = 30) -> dict[str, Any]:
        params: dict[str, Any] = {"pagination": "cursor", "limit": int(limit), "q": q}
        if cursor:
            params["cursor"] = cursor
        data = self.get("/users/search/", params=params)  # type: ignore[attr-defined]
        return as_page(data)

    def update_profile(self, payload: dict[str, Any]) -> dict[str, Any]:
        data = self.patch("/me/profile/", json=dict(payload))  # type: ignore[attr-defined]
        updated = data if isinstance(data, dict) else {}
        cached = getattr(self, "_user", None)
        if isinstance(cached, dict):
            merged = dict(cached)
            merged.update(updated)
            self._user = merged  # type: ignore[attr-defined]
        else:
            self._user = updated  # type: ignore[attr-defined]
        try:
            self._persist()  # type: ignore[attr-defined]
        except Exception:
            pass
        return updated

    def get_relationship(self, user_id: str) -> dict[str, Any]:
        """Return {"relation": ..., "user": UserPublic} for one target user."""
        data = self.get_user(user_id)
        relation = data.get("relation") or ("self" if str(data.get("id")) == current_user_id(self) else "none")  # type: ignore[arg-type]
        return {"relation": relation, "user": data}

    def friend_request(
        self,
        user_id: str,
        message: str | None = None,
        *,
        idempotency_key: str | None = None,
    ) -> dict[str, Any]:
        body: dict[str, Any] = {"to_user_id": str(user_id)}
        if message is not None:
            body["message"] = message
        if idempotency_key is not None:
            body["idempotency_key"] = idempotency_key
        data = self.post("/friends/requests/", json=body)  # type: ignore[attr-defined]
        return data if isinstance(data, dict) else {}

    def list_friends(
        self,
        cursor: str | None = None,
        limit: int = 30,
    ) -> dict[str, Any]:
        params: dict[str, Any] = {"pagination": "cursor", "limit": int(limit)}
        if cursor:
            params["cursor"] = cursor
        data = self.get("/friends/", params=params)  # type: ignore[attr-defined]
        return as_page(data)

    def list_requests(
        self,
        direction: str | None = None,
        status: str | None = None,
        cursor: str | None = None,
        limit: int = 30,
    ) -> dict[str, Any]:
        params: dict[str, Any] = {"pagination": "cursor", "limit": int(limit)}
        if direction:
            params["direction"] = direction
        if status:
            params["status"] = status
        if cursor:
            params["cursor"] = cursor
        data = self.get("/friends/requests/", params=params)  # type: ignore[attr-defined]
        return as_page(data)

    def action_request(self, kind: str, request_id: str | int, action: str) -> dict[str, Any]:
        """Handle a friend request, group join request or group invite."""
        name = (kind or "").strip().lower()
        if name in _FRIEND_REQUEST_KINDS:
            path = f"/friends/requests/{request_id}/action/"
        elif name in _JOIN_REQUEST_KINDS:
            path = f"/chat/join-requests/{request_id}/action/"
        elif name in _INVITE_KINDS:
            path = f"/chat/invites/{request_id}/action/"
        elif name in _NOTICE_KINDS:
            return self.mark_leave_notice_read(request_id)
        else:
            raise ValueError(f"未知的申请类型：{kind}")
        data = self.post(path, json={"action": action})  # type: ignore[attr-defined]
        return data if isinstance(data, dict) else {}

    def list_leave_notices(
        self,
        cursor: str | None = None,
        limit: int = 30,
    ) -> dict[str, Any]:
        params: dict[str, Any] = {"pagination": "cursor", "limit": int(limit)}
        if cursor:
            params["cursor"] = cursor
        data = self.get("/chat/leave-notices/", params=params)  # type: ignore[attr-defined]
        return as_page(data)

    def mark_leave_notice_read(self, notice_id: str | int) -> dict[str, Any]:
        data = self.post(f"/chat/leave-notices/{notice_id}/read/")  # type: ignore[attr-defined]
        return data if isinstance(data, dict) else {"read": True}

    def delete_friend(self, user_id: str) -> None:
        self.delete(f"/friends/{user_id}/")  # type: ignore[attr-defined]

    def list_invites(
        self,
        cursor: str | None = None,
        limit: int = 30,
    ) -> dict[str, Any]:
        params: dict[str, Any] = {"pagination": "cursor", "limit": int(limit)}
        if cursor:
            params["cursor"] = cursor
        data = self.get("/chat/me/invites/", params=params)  # type: ignore[attr-defined]
        return as_page(data)

    def list_join_requests(
        self,
        cursor: str | None = None,
        limit: int = 30,
    ) -> dict[str, Any]:
        params: dict[str, Any] = {"pagination": "cursor", "limit": int(limit)}
        if cursor:
            params["cursor"] = cursor
        data = self.get("/chat/me/join-requests/", params=params)  # type: ignore[attr-defined]
        return as_page(data)
