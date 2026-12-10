"""Boardgame REST surface (Phase 2).

Routes match apps/boardgame/urls.py:
    /boardgame/rooms/
    /boardgame/rooms/<id>/
    /boardgame/rooms/<id>:join|leave/
    /boardgame/rooms/<id>/members/
    /boardgame/rooms/<id>/members/<user_id>/action/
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


class GamesAPI:
    """Mixin: game room directory, membership and owner actions."""

    def list_games(
        self,
        filter: str | None = None,
        group: str | int | None = None,
        cursor: str | None = None,
        limit: int = 20,
        owner: str | None = None,
        visibility: str | None = None,
        friends: bool | None = None,
        status: str | None = None,
        mine: bool | None = None,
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
        if status:
            params["status"] = status
        if mine:
            params["mine"] = "1"

        name = (filter or "all").strip().lower()
        if name == "public" and "visibility" not in params:
            params["visibility"] = "public"
        elif name == "friends" and "friends" not in params:
            params["friends"] = "1"
        elif name in ("mine", "my") and "owner" not in params:
            # The web "我的" tab means rooms I created (owner), not rooms I joined.
            params["owner"] = current_user_id(self)  # type: ignore[arg-type]
        elif name in ("waiting", "playing", "ended") and "status" not in params:
            params["status"] = name
        if cursor:
            params["cursor"] = cursor
        data = self.get("/boardgame/rooms/", params=clean_params(params))  # type: ignore[attr-defined]
        return as_page(data)

    def get_game(self, game_id: str | int) -> dict[str, Any]:
        data = self.get(f"/boardgame/rooms/{game_id}/")  # type: ignore[attr-defined]
        return data if isinstance(data, dict) else {}

    def create_game(
        self,
        payload: dict[str, Any] | str,
        *,
        idempotency_key: str | None = None,
    ) -> dict[str, Any]:
        body = with_idempotency(payload_dict(payload, "name"), idempotency_key)
        data = self.post("/boardgame/rooms/", json=body)  # type: ignore[attr-defined]
        return data if isinstance(data, dict) else {}

    def join_game(self, game_id: str | int) -> dict[str, Any]:
        data = self.post(f"/boardgame/rooms/{game_id}:join/")  # type: ignore[attr-defined]
        return data if isinstance(data, dict) else {}

    def leave_game(self, game_id: str | int) -> dict[str, Any]:
        data = self.post(f"/boardgame/rooms/{game_id}:leave/")  # type: ignore[attr-defined]
        return data if isinstance(data, dict) else {}

    def list_game_members(
        self,
        game_id: str | int,
        cursor: str | None = None,
        limit: int = 20,
    ) -> dict[str, Any]:
        params: dict[str, Any] = {"pagination": "cursor", "limit": int(limit)}
        if cursor:
            params["cursor"] = cursor
        data = self.get(  # type: ignore[attr-defined]
            f"/boardgame/rooms/{game_id}/members/", params=params
        )
        return as_page(data)

    def kick_game(self, game_id: str | int, user_id: str) -> dict[str, Any]:
        data = self.post(  # type: ignore[attr-defined]
            f"/boardgame/rooms/{game_id}/members/{user_id}/action/",
            json={"action": "kick"},
        )
        return data if isinstance(data, dict) else {}

    def transfer_game(self, game_id: str | int, user_id: str) -> dict[str, Any]:
        data = self.post(  # type: ignore[attr-defined]
            f"/boardgame/rooms/{game_id}/members/{user_id}/action/",
            json={"action": "transfer"},
        )
        return data if isinstance(data, dict) else {}

    def delete_game(self, game_id: str | int) -> dict[str, Any]:
        data = self.delete(f"/boardgame/rooms/{game_id}/")  # type: ignore[attr-defined]
        return data if isinstance(data, dict) else {}
