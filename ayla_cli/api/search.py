"""Aggregated search REST surface (Phase 2).

Route: GET /search/?q=&types=&limit=[&pagination=cursor][&cursor=]

The CLI always requests grouped cursor pages so every group carries
next_cursor/has_more. A continuation must name one type; the backend binds
cursors to a single resource type.
"""
from __future__ import annotations

from typing import Any, TYPE_CHECKING

if TYPE_CHECKING:  # pragma: no cover
    from .client import AylaClient

_TYPE_ALIASES = {
    "user": "user",
    "users": "user",
    "group": "group",
    "groups": "group",
    "post": "post",
    "posts": "post",
    "live": "live",
    "lives": "live",
    "voice": "voice",
    "voices": "voice",
    "game": "game",
    "games": "game",
}


class SearchAPI:
    """Mixin: six-way aggregated search."""

    def search_all(
        self,
        q: str,
        type_filter: str | None = None,
        cursor: str | None = None,
        limit: int = 20,
    ) -> dict[str, Any]:
        name = (type_filter or "all").strip().lower()
        types: list[str] | None = None
        if name not in ("", "all"):
            normalized = _TYPE_ALIASES.get(name)
            if normalized is None:
                raise ValueError(f"不支持的搜索类型：{type_filter}")
            types = [normalized]
        if cursor and not types:
            raise ValueError("搜索翻页必须指定单一类型")

        params: dict[str, Any] = {
            "q": q,
            "pagination": "cursor",
            "limit": int(limit),
        }
        if types:
            params["types"] = ",".join(types)
        if cursor:
            params["cursor"] = cursor
        data = self.get("/search/", params=params)  # type: ignore[attr-defined]
        if not isinstance(data, dict):
            return {}
        _add_search_continuation(data, types)
        return data


_GROUP_KEY = {
    "user": "users",
    "group": "groups",
    "post": "posts",
    "live": "lives",
    "voice": "voices",
    "game": "games",
}


def _add_search_continuation(data: dict[str, Any], types: list[str] | None) -> None:
    """Lift a single group's cursor to the top level for the CLI next command."""
    groups = {
        key: value
        for key, value in data.items()
        if key not in ("total", "has_more", "next_cursor", "cursor")
        and isinstance(value, dict)
    }
    if types:
        group = groups.get(_GROUP_KEY.get(types[0], ""))
        if isinstance(group, dict):
            data.setdefault("has_more", bool(group.get("has_more")))
            data.setdefault("next_cursor", group.get("next_cursor"))
        return
    # Multi-type pages cannot share one continuation cursor.
    data.setdefault(
        "has_more",
        any(bool(group.get("has_more")) for group in groups.values()),
    )
    data.setdefault("next_cursor", None)
