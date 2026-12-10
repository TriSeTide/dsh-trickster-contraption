"""Live channel REST surface (Phase 2).

Routes match apps/live/urls.py:
    /live/channels/
    /live/channels/<id>/              (detail/update/delete)
    /live/channels/<id>:start|stop/
    /live/channels/<id>/status|viewers|danmaku/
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


class LiveAPI:
    """Mixin: live directory, room lifecycle, status/viewers/danmaku."""

    def list_live_rooms(
        self,
        filter: str | None = None,
        group: str | int | None = None,
        cursor: str | None = None,
        limit: int = 20,
        owner: str | None = None,
        only_live: bool | None = None,
        visibility: str | None = None,
        friends: bool | None = None,
        status: str | None = None,
    ) -> dict[str, Any]:
        params: dict[str, Any] = {"limit": int(limit)}
        scope = group_scope(group)
        if scope:
            params["scope"] = scope
        if owner:
            params["owner"] = str(owner)
        if only_live:
            params["only_live"] = "1"
        if visibility:
            params["visibility"] = visibility
        if friends:
            params["friends"] = "1"
        if status:
            params["status"] = status

        name = (filter or "all").strip().lower()
        if name in ("live", "active") and "only_live" not in params:
            params["only_live"] = "1"
        elif name == "idle" and "status" not in params:
            params["status"] = "idle"
        elif name == "offline" and "status" not in params:
            params["status"] = "offline"
        elif name == "public" and "visibility" not in params:
            params["visibility"] = "public"
        elif name == "friends" and "friends" not in params:
            params["friends"] = "1"
        elif name in ("mine", "my") and "owner" not in params:
            params["owner"] = current_user_id(self)  # type: ignore[arg-type]
        if cursor:
            params["cursor"] = cursor
        data = self.get("/live/channels/", params=clean_params(params))  # type: ignore[attr-defined]
        return as_page(data)

    def get_live_room(self, room_id: str | int) -> dict[str, Any]:
        data = self.get(f"/live/channels/{room_id}/")  # type: ignore[attr-defined]
        return data if isinstance(data, dict) else {}

    def create_live_room(
        self,
        payload: dict[str, Any] | str,
        *,
        idempotency_key: str | None = None,
    ) -> dict[str, Any]:
        body = with_idempotency(payload_dict(payload, "title"), idempotency_key)
        data = self.post("/live/channels/", json=body)  # type: ignore[attr-defined]
        return data if isinstance(data, dict) else {}

    def update_live_room(
        self,
        room_id: str | int,
        payload: dict[str, Any],
    ) -> dict[str, Any]:
        data = self.patch(f"/live/channels/{room_id}/", json=dict(payload))  # type: ignore[attr-defined]
        return data if isinstance(data, dict) else {}

    def delete_live_room(self, room_id: str | int) -> dict[str, Any]:
        data = self.delete(f"/live/channels/{room_id}/")  # type: ignore[attr-defined]
        return data if isinstance(data, dict) else {}

    def start_live(self, room_id: str | int) -> dict[str, Any]:
        data = self.post(f"/live/channels/{room_id}:start/")  # type: ignore[attr-defined]
        return data if isinstance(data, dict) else {}

    def stop_live(self, room_id: str | int) -> dict[str, Any]:
        data = self.post(f"/live/channels/{room_id}:stop/")  # type: ignore[attr-defined]
        return data if isinstance(data, dict) else {}

    def get_live_status(self, room_id: str | int) -> dict[str, Any]:
        data = self.get(f"/live/channels/{room_id}/status/")  # type: ignore[attr-defined]
        return data if isinstance(data, dict) else {}

    def list_live_viewers(
        self,
        room_id: str | int,
        limit: int | None = None,
    ) -> dict[str, Any]:
        # The backend returns one bounded viewer snapshot; limit is accepted for
        # runtime call-shape parity and intentionally not forwarded.
        _ = limit
        data = self.get(f"/live/channels/{room_id}/viewers/")  # type: ignore[attr-defined]
        if not isinstance(data, dict):
            return {}
        viewers = data.get("viewers")
        rows = [row for row in viewers if isinstance(row, dict)] if isinstance(viewers, list) else []
        result = dict(data)
        result.setdefault("results", rows)
        result.setdefault("total", data.get("count", len(rows)))
        result.setdefault("has_more", False)
        result.setdefault("next_cursor", None)
        return result

    def list_danmaku(
        self,
        room_id: str | int,
        cursor: str | None = None,
        limit: int = 20,
    ) -> dict[str, Any]:
        params: dict[str, Any] = {"pagination": "cursor", "limit": int(limit)}
        if cursor:
            params["cursor"] = cursor
        data = self.get(  # type: ignore[attr-defined]
            f"/live/channels/{room_id}/danmaku/", params=params
        )
        return as_page(data)

    def send_danmaku(
        self,
        room_id: str | int,
        payload: dict[str, Any] | str,
        *,
        idempotency_key: str | None = None,
    ) -> dict[str, Any]:
        body = with_idempotency(payload_dict(payload, "content"), idempotency_key)
        data = self.post(  # type: ignore[attr-defined]
            f"/live/channels/{room_id}/danmaku/", json=body
        )
        return data if isinstance(data, dict) else {}

    def get_stream_addresses(self, room_id: str | int) -> dict[str, Any]:
        """Return stream metadata only; never log or render credentials."""
        data = self.get_live_room(room_id)
        return {
            "stream_key": data.get("stream_key"),
            "rtmp_url": data.get("rtmp_url"),
            "hls_url": data.get("hls_url"),
            "flv_url": data.get("flv_url"),
        }
