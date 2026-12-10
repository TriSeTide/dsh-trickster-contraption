"""Favorites REST surface (Phase 2).

Routes match apps/favorites/urls.py:
    GET/POST /favorites/
    POST     /favorites/status/
    DELETE   /favorites/<favorite_id>/
"""
from __future__ import annotations

from typing import Any, TYPE_CHECKING

from ..errors import ApiError
from ._common import as_page

if TYPE_CHECKING:  # pragma: no cover
    from .client import AylaClient


class FavoritesAPI:
    """Mixin: list, add and remove favorites."""

    def list_favorites(
        self,
        type: str | None = None,
        cursor: str | None = None,
        limit: int = 20,
    ) -> dict[str, Any]:
        params: dict[str, Any] = {"limit": int(limit)}
        type_name = (type or "").strip().lower()
        if type_name and type_name != "all":
            params["type"] = type_name
        if cursor:
            params["cursor"] = cursor
        data = self.get("/favorites/", params=params)  # type: ignore[attr-defined]
        return as_page(data)

    def add_favorite(self, target_type: str, target_id: str | int) -> dict[str, Any]:
        data = self.post(  # type: ignore[attr-defined]
            "/favorites/",
            json={"target_type": target_type, "target_id": str(target_id)},
        )
        return data if isinstance(data, dict) else {}

    def get_favorite_statuses(
        self,
        target_type: str,
        target_ids: list[str | int],
    ) -> dict[str, Any]:
        data = self.post(  # type: ignore[attr-defined]
            "/favorites/status/",
            json={
                "target_type": target_type,
                "target_ids": [str(target_id) for target_id in target_ids],
            },
        )
        return data if isinstance(data, dict) else {}

    def remove_favorite(
        self,
        favorite_id: str | int,
        target_id: str | int | None = None,
    ) -> dict[str, Any]:
        """Delete a favorite.

        Preferred call: remove_favorite(<favorite row id>).
        Contract-compatible call: remove_favorite(<target_type>, <target_id>);
        the matching favorite row id is resolved first via the list endpoint.
        """
        row_id: str | int = favorite_id
        if target_id is not None:
            row_id = self._find_favorite_id(str(favorite_id), str(target_id))
        data = self.delete(f"/favorites/{row_id}/")  # type: ignore[attr-defined]
        return data if isinstance(data, dict) else {}

    def _find_favorite_id(self, target_type: str, target_id: str) -> str | int:
        cursor: str | None = None
        for _ in range(50):
            page = self.list_favorites(type=target_type, cursor=cursor, limit=100)
            for row in page["results"]:
                if str(row.get("target_id")) == target_id:
                    return row.get("id")
            if not page["has_more"] or not page["next_cursor"]:
                break
            cursor = page["next_cursor"]
        raise ApiError(404, "收藏不存在", None)
