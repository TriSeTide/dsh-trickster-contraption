"""Voice channel REST surface (Phase 2).

Routes match apps/voice/urls.py:
    /voice/channels/
    /voice/channels/<id>/
    /voice/channels/<id>/join|leave|members|messages/
    /voice/channels/<id>/members/<user_id>/action/
"""
from __future__ import annotations

from typing import Any, TYPE_CHECKING

from ._common import (
    as_page,
    clean_params,
    current_user_id,
    group_scope,
    payload_dict,
    with_idempotency,
)

if TYPE_CHECKING:  # pragma: no cover
    from .client import AylaClient


class VoiceAPI:
    """Mixin: voice room directory, membership and in-room text chat."""

    def list_voice_rooms(
        self,
        filter: str | None = None,
        group: str | int | None = None,
        cursor: str | None = None,
        limit: int = 20,
        owner: str | None = None,
        visibility: str | None = None,
        friends: bool | None = None,
        occupied: bool | None = None,
    ) -> dict[str, Any]:
        params: dict[str, Any] = {"limit": int(limit)}
        scope = group_scope(group)
        if scope:
            params["scope"] = scope
        if owner:
            params["owner"] = str(owner)
        if visibility:
            params["visibility"] = visibility
        if friends:
            params["friends"] = "1"
        if occupied:
            params["occupied"] = "1"

        name = (filter or "all").strip().lower()
        if name == "public" and "visibility" not in params:
            params["visibility"] = "public"
        elif name == "friends" and "friends" not in params:
            params["friends"] = "1"
        elif name in ("active", "occupied") and "occupied" not in params:
            params["occupied"] = "1"
        elif name in ("mine", "my") and "owner" not in params:
            params["owner"] = current_user_id(self)  # type: ignore[arg-type]
        if cursor:
            params["cursor"] = cursor
        data = self.get("/voice/channels/", params=clean_params(params))  # type: ignore[attr-defined]
        return as_page(data)

    def get_voice_room(self, room_id: str | int) -> dict[str, Any]:
        data = self.get(f"/voice/channels/{room_id}/")  # type: ignore[attr-defined]
        return data if isinstance(data, dict) else {}

    def create_voice_room(
        self,
        payload: dict[str, Any] | str,
        *,
        idempotency_key: str | None = None,
    ) -> dict[str, Any]:
        body = with_idempotency(payload_dict(payload, "name"), idempotency_key)
        data = self.post("/voice/channels/", json=body)  # type: ignore[attr-defined]
        return data if isinstance(data, dict) else {}

    def delete_voice_room(self, room_id: str | int) -> dict[str, Any]:
        data = self.delete(f"/voice/channels/{room_id}/")  # type: ignore[attr-defined]
        return data if isinstance(data, dict) else {}

    def list_voice_members(
        self,
        room_id: str | int,
        cursor: str | None = None,
        limit: int = 20,
    ) -> dict[str, Any]:
        params: dict[str, Any] = {"pagination": "cursor", "limit": int(limit)}
        if cursor:
            params["cursor"] = cursor
        data = self.get(  # type: ignore[attr-defined]
            f"/voice/channels/{room_id}/members/", params=params
        )
        return as_page(data)

    def voice_member_action(
        self,
        room_id: str | int,
        user_id: str,
        action: str,
    ) -> dict[str, Any]:
        data = self.post(  # type: ignore[attr-defined]
            f"/voice/channels/{room_id}/members/{user_id}/action/",
            json={"action": action},
        )
        return data if isinstance(data, dict) else {}

    def list_voice_messages(
        self,
        room_id: str | int,
        cursor: str | None = None,
        limit: int = 20,
    ) -> dict[str, Any]:
        params: dict[str, Any] = {"pagination": "cursor", "limit": int(limit)}
        if cursor:
            params["cursor"] = cursor
        data = self.get(  # type: ignore[attr-defined]
            f"/voice/channels/{room_id}/messages/", params=params
        )
        return as_page(data)

    def send_voice_message(
        self,
        room_id: str | int,
        payload: dict[str, Any] | str,
        *,
        idempotency_key: str | None = None,
    ) -> dict[str, Any]:
        body = with_idempotency(payload_dict(payload, "content"), idempotency_key)
        data = self.post(  # type: ignore[attr-defined]
            f"/voice/channels/{room_id}/messages/", json=body
        )
        return data if isinstance(data, dict) else {}

    def join_voice(self, room_id: str | int) -> dict[str, Any]:
        data = self.post(f"/voice/channels/{room_id}/join/")  # type: ignore[attr-defined]
        return data if isinstance(data, dict) else {}

    def leave_voice(self, room_id: str | int) -> dict[str, Any]:
        data = self.post(f"/voice/channels/{room_id}/leave/")  # type: ignore[attr-defined]
        return data if isinstance(data, dict) else {}
