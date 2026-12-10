"""Posts REST surface (Phase 2).

Exact backend routes (apps/posts/urls.py):
    GET/POST /posts/
    POST     /posts/views/
    GET/PATCH/DELETE /posts/<id>/
    GET/POST /posts/<id>/comments/
    DELETE   /posts/comments/<comment_id>/
"""
from __future__ import annotations

from typing import Any, TYPE_CHECKING

from ._common import as_page, clean_params, group_scope, payload_dict, with_idempotency

if TYPE_CHECKING:  # pragma: no cover
    from .client import AylaClient


_POST_FILTERS = {"all", "hot", "public", "friends", "mine"}


def _normalize_post_payload(payload: dict[str, Any]) -> dict[str, Any]:
    """Accept the CLI's content alias while sending the backend body field."""
    data = dict(payload)
    if "content" in data and "body" not in data:
        data["body"] = data.pop("content")
    else:
        data.pop("content", None)
    return data


class PostsAPI:
    """Mixin: post feed, detail, mutations, comments and view records."""

    def list_posts(
        self,
        filter: str | None = None,
        scope: str | None = None,
        owner: str | None = None,
        group: str | int | None = None,
        cursor: str | None = None,
        limit: int = 20,
    ) -> dict[str, Any]:
        """GET /posts/ - cursor feed; always returns the CLI envelope.

        scope: "feed" | "mine" | "group:<id>"; group is a convenience alias.
        filter: all|hot|public|friends|mine (hot is sorted client-side).
        """
        params: dict[str, Any] = {"limit": int(limit)}
        effective_scope = scope or group_scope(group)
        name = (filter or "all").strip().lower()
        if name not in _POST_FILTERS:
            name = "all"
        if effective_scope:
            params["scope"] = effective_scope
        elif name == "mine":
            params["scope"] = "mine"
        if name == "public":
            params["visibility"] = "public"
        elif name == "friends":
            params["friends"] = "1"
        if owner:
            params["owner"] = str(owner)
        if cursor:
            params["cursor"] = cursor
        data = self.get("/posts/", params=clean_params(params))  # type: ignore[attr-defined]
        page = as_page(data)
        if name == "hot":
            page["results"] = sorted(
                page["results"],
                key=lambda row: int(row.get("view_count") or 0),
                reverse=True,
            )
        return page

    def get_post(self, post_id: str | int) -> dict[str, Any]:
        data = self.get(f"/posts/{post_id}/")  # type: ignore[attr-defined]
        return data if isinstance(data, dict) else {}

    def create_post(
        self,
        payload: dict[str, Any] | str,
        *,
        idempotency_key: str | None = None,
    ) -> dict[str, Any]:
        body = with_idempotency(
            _normalize_post_payload(payload_dict(payload, "body")),
            idempotency_key,
        )
        data = self.post("/posts/", json=body)  # type: ignore[attr-defined]
        return data if isinstance(data, dict) else {}

    def update_post(
        self,
        post_id: str | int,
        payload: dict[str, Any],
    ) -> dict[str, Any]:
        data = self.patch(  # type: ignore[attr-defined]
            f"/posts/{post_id}/", json=_normalize_post_payload(payload)
        )
        return data if isinstance(data, dict) else {}

    def delete_post(self, post_id: str | int) -> dict[str, Any]:
        data = self.delete(f"/posts/{post_id}/")  # type: ignore[attr-defined]
        return data if isinstance(data, dict) else {}

    def list_comments(
        self,
        post_id: str | int,
        cursor: str | None = None,
        limit: int = 20,
    ) -> dict[str, Any]:
        params: dict[str, Any] = {"limit": int(limit)}
        if cursor:
            params["cursor"] = cursor
        data = self.get(  # type: ignore[attr-defined]
            f"/posts/{post_id}/comments/", params=params
        )
        return as_page(data)

    def create_comment(
        self,
        post_id: str | int,
        payload: dict[str, Any] | str,
        *,
        idempotency_key: str | None = None,
    ) -> dict[str, Any]:
        body = with_idempotency(
            _normalize_post_payload(payload_dict(payload, "body")),
            idempotency_key,
        )
        data = self.post(  # type: ignore[attr-defined]
            f"/posts/{post_id}/comments/", json=body
        )
        return data if isinstance(data, dict) else {}

    def delete_comment(self, post_id: str | int, comment_id: str | int) -> dict[str, Any]:
        # The backend route is flat: /posts/comments/<comment_id>/
        _ = post_id  # kept for interface parity; not part of the URL
        data = self.delete(f"/posts/comments/{comment_id}/")  # type: ignore[attr-defined]
        return data if isinstance(data, dict) else {}

    def record_post_views(self, post_ids: Any) -> dict[str, Any]:
        ids = [str(post_id) for post_id in post_ids]
        data = self.post("/posts/views/", json={"post_ids": ids})  # type: ignore[attr-defined]
        return data if isinstance(data, dict) else {}

    def record_post_view(self, post_id: str | int) -> dict[str, Any]:
        return self.record_post_views([post_id])
