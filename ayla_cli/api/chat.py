"""Chat/conversation REST surface for Phase 1.

All paths are relative to /api/v1 and match the backend Ayla routes.
"""
from __future__ import annotations

from typing import Any, Iterable, Sequence, TYPE_CHECKING

from ._common import as_page, payload_dict

if TYPE_CHECKING:  # pragma: no cover
    from .client import AylaClient


def _as_list(data: Any) -> list[dict[str, Any]]:
    """Accept either a raw list or a paginated {"results": [...]} envelope."""
    if isinstance(data, list):
        return [item for item in data if isinstance(item, dict)]
    if isinstance(data, dict):
        results = data.get("results")
        if isinstance(results, list):
            return [item for item in results if isinstance(item, dict)]
    return []


class ChatAPI:
    """Mixin with conversation/message helpers (host supplies HTTP helpers)."""

    def list_conversations(self, type: str | None = None) -> list[dict[str, Any]]:
        params: dict[str, Any] = {}
        if type:
            params["type"] = type
        data = self.get("/chat/conversations/", params=params or None)  # type: ignore[attr-defined]
        rows = _as_list(data)
        # The legacy array endpoint ignores ?type=... unless pagination is
        # requested. Filter locally when the server actually returned typed
        # rows; if rows have no type at all, leave them untouched.
        if type in ("group", "private"):
            typed = [row for row in rows if str(row.get("type") or "") in ("group", "private")]
            if typed and len(typed) == len(rows):
                return [row for row in rows if str(row.get("type") or "") == type]
        return rows

    def get_conversation(self, conv_id: str | int, metadata: bool = True) -> dict[str, Any]:
        params = {"metadata": "1"} if metadata else None
        data = self.get(  # type: ignore[attr-defined]
            f"/chat/conversations/{conv_id}/", params=params
        )
        return data if isinstance(data, dict) else {}

    def list_messages(
        self,
        conv_id: str | int,
        before_seq: int | None = None,
        limit: int = 20,
        subgroup_id: int | str | None = None,
    ) -> list[dict[str, Any]]:
        params: dict[str, Any] = {"limit": int(limit)}
        if before_seq is not None:
            params["before_seq"] = int(before_seq)
        if subgroup_id is not None:
            params["subgroup_id"] = subgroup_id
        data = self.get(  # type: ignore[attr-defined]
            f"/chat/conversations/{conv_id}/messages/", params=params
        )
        return _as_list(data)

    # -- send -------------------------------------------------------------
    def send_message(self, conv_id: str | int, payload: dict[str, Any] | str) -> dict[str, Any]:
        """Send a message payload.

        payload may be an already-built dict (text / mixed / poke / share) or a
        plain string shorthand for a text message.
        """
        data = self.normalize_payload(payload)
        result = self.post(  # type: ignore[attr-defined]
            f"/chat/conversations/{conv_id}/messages/", json=data
        )
        return result if isinstance(result, dict) else {}

    @staticmethod
    def normalize_payload(payload: dict[str, Any] | str) -> dict[str, Any]:
        if isinstance(payload, str):
            data: dict[str, Any] = {"type": "text", "content": payload}
        elif isinstance(payload, dict):
            data = dict(payload)
        else:  # pragma: no cover - defensive
            raise TypeError("payload 必须是 dict 或 str")
        # Convenience alias used by callers: text= -> content=
        if "text" in data and "content" not in data:
            data["content"] = data.pop("text")
        # Segments imply a mixed message.
        if data.get("segments") is not None and "type" not in data:
            data["type"] = "mixed"
        # Drop null optional fields; keep empty strings for content.
        return {key: value for key, value in data.items() if value is not None}

    def send_text(
        self,
        conv_id: str | int,
        text: str,
        *,
        reply_to: int | None = None,
        idempotency_key: str | None = None,
        subgroup_id: int | None = None,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {"type": "text", "content": text}
        if reply_to is not None:
            payload["reply_to"] = reply_to
        if idempotency_key is not None:
            payload["idempotency_key"] = idempotency_key
        if subgroup_id is not None:
            payload["subgroup_id"] = subgroup_id
        return self.send_message(conv_id, payload)

    def send_mixed(
        self,
        conv_id: str | int,
        *,
        segments: Sequence[dict[str, Any]] | None = None,
        text: str | None = None,
        media_ids: Iterable[str] = (),
        reply_to: int | None = None,
        idempotency_key: str | None = None,
        subgroup_id: int | None = None,
    ) -> dict[str, Any]:
        if segments is None:
            built: list[dict[str, Any]] = []
            if text:
                built.append({"type": "text", "text": text})
            for media_id in media_ids:
                built.append({"type": "image", "media_id": media_id})
            segments = built
        payload: dict[str, Any] = {"type": "mixed", "segments": list(segments)}
        if reply_to is not None:
            payload["reply_to"] = reply_to
        if idempotency_key is not None:
            payload["idempotency_key"] = idempotency_key
        if subgroup_id is not None:
            payload["subgroup_id"] = subgroup_id
        return self.send_message(conv_id, payload)

    def send_poke(
        self,
        conv_id: str | int,
        target_user_id: str | int,
        *,
        subgroup_id: int | None = None,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {"type": "poke", "content": str(target_user_id)}
        if subgroup_id is not None:
            payload["subgroup_id"] = subgroup_id
        return self.send_message(conv_id, payload)

    # -- read state / management -----------------------------------------
    def mark_read(
        self,
        conv_id: str | int,
        message_id: str | int,
        *,
        exact: bool = False,
    ) -> dict[str, Any]:
        body = {"exact": True} if exact else None
        data = self.post(  # type: ignore[attr-defined]
            f"/chat/conversations/{conv_id}/messages/{message_id}/read/", json=body
        )
        return data if isinstance(data, dict) else {}

    def mark_conversation_read(
        self,
        conv_id: str | int,
        *,
        through_seq: int | None = None,
        exclude_message_ids: Sequence[str | int] | None = None,
    ) -> dict[str, Any]:
        body: dict[str, Any] = {}
        if through_seq is not None:
            body["through_seq"] = int(through_seq)
        if exclude_message_ids:
            body["exclude_message_ids"] = [str(i) for i in exclude_message_ids]
        data = self.post(  # type: ignore[attr-defined]
            f"/chat/conversations/{conv_id}/read/", json=body or None
        )
        return data if isinstance(data, dict) else {}

    def recall_message(self, conv_id: str | int, message_id: str | int) -> dict[str, Any]:
        data = self.post(  # type: ignore[attr-defined]
            f"/chat/conversations/{conv_id}/messages/{message_id}/recall/"
        )
        return data if isinstance(data, dict) else {}

    def pin_conversation(self, conv_id: str | int, pinned: bool) -> dict[str, Any]:
        data = self.post(  # type: ignore[attr-defined]
            f"/chat/conversations/{conv_id}/pin/", json={"pinned": bool(pinned)}
        )
        return data if isinstance(data, dict) else {}

    def hide_conversation(self, conv_id: str | int) -> dict[str, Any]:
        data = self.post(  # type: ignore[attr-defined]
            f"/chat/conversations/{conv_id}/hide/"
        )
        return data if isinstance(data, dict) else {}

    # -- group creation / management --------------------------------------
    def open_private_conversation(self, user_id: str | int) -> dict[str, Any]:
        """POST /chat/conversations/private/ - open or get a private conversation."""
        data = self.post(  # type: ignore[attr-defined]
            "/chat/conversations/private/", json={"user_id": str(user_id)}
        )
        return data if isinstance(data, dict) else {}

    def create_group_conversation(
        self,
        title: str,
        member_ids: Sequence[str | int],
    ) -> dict[str, Any]:
        """POST /chat/conversations/group/ - create a group and seed members."""
        data = self.post(  # type: ignore[attr-defined]
            "/chat/conversations/group/",
            json={
                "title": str(title),
                "member_ids": [str(member_id) for member_id in member_ids],
            },
        )
        return data if isinstance(data, dict) else {}

    def patch_conversation(self, conv_id: str | int, fields: dict[str, Any]) -> dict[str, Any]:
        """PATCH /chat/conversations/<id>/ - title/announcement/avatar/join_policy."""
        data = self.patch(  # type: ignore[attr-defined]
            f"/chat/conversations/{conv_id}/", json=dict(fields)
        )
        return data if isinstance(data, dict) else {}

    def toggle_pin_conversation(self, conv_id: str | int, pinned: bool) -> dict[str, Any]:
        """POST /chat/conversations/<id>/pin/ - pin/unpin in the caller's view."""
        return self.pin_conversation(conv_id, pinned)

    def add_members(self, conv_id: str | int, user_ids: Sequence[str | int]) -> dict[str, Any]:
        """POST /chat/conversations/<id>/members/ - group manager adds members."""
        data = self.post(  # type: ignore[attr-defined]
            f"/chat/conversations/{conv_id}/members/",
            json={"user_ids": [str(user_id) for user_id in user_ids]},
        )
        return data if isinstance(data, dict) else {}

    def remove_member(self, conv_id: str | int, user_id: str | int) -> dict[str, Any]:
        """DELETE /chat/conversations/<id>/members/<user_id>/ - group manager removes."""
        data = self.delete(  # type: ignore[attr-defined]
            f"/chat/conversations/{conv_id}/members/{user_id}/"
        )
        return data if isinstance(data, dict) else {}

    def set_member_role(
        self,
        conv_id: str | int,
        user_id: str | int,
        role: str,
    ) -> dict[str, Any]:
        """PATCH /chat/conversations/<id>/members/<user_id>/role/ - member/admin."""
        data = self.patch(  # type: ignore[attr-defined]
            f"/chat/conversations/{conv_id}/members/{user_id}/role/",
            json={"role": role},
        )
        return data if isinstance(data, dict) else {}

    def transfer_group_owner(self, conv_id: str | int, user_id: str | int) -> dict[str, Any]:
        """POST /chat/conversations/<id>/transfer-owner/ - hand ownership over."""
        data = self.post(  # type: ignore[attr-defined]
            f"/chat/conversations/{conv_id}/transfer-owner/",
            json={"user_id": str(user_id)},
        )
        return data if isinstance(data, dict) else {}

    def leave_group(self, conv_id: str | int) -> dict[str, Any]:
        """POST /chat/conversations/<id>/leave/ - leave a group."""
        data = self.post(f"/chat/conversations/{conv_id}/leave/")  # type: ignore[attr-defined]
        return data if isinstance(data, dict) else {}

    def dissolve_group(self, conv_id: str | int) -> dict[str, Any]:
        """DELETE /chat/conversations/<id>/dissolve/ - owner dissolves the group."""
        data = self.delete(f"/chat/conversations/{conv_id}/dissolve/")  # type: ignore[attr-defined]
        return data if isinstance(data, dict) else {}

    def apply_to_group(self, conv_id: str | int, message: str = "") -> dict[str, Any]:
        """POST /chat/conversations/<id>/join-requests/ - apply to join a group."""
        data = self.post(  # type: ignore[attr-defined]
            f"/chat/conversations/{conv_id}/join-requests/",
            json={"message": message or ""},
        )
        return data if isinstance(data, dict) else {}

    def list_subgroups(self, conv_id: str | int) -> list[dict[str, Any]]:
        data = self.get(  # type: ignore[attr-defined]
            f"/chat/conversations/{conv_id}/subgroups/"
        )
        return _as_list(data)

    def list_subgroups_page(
        self,
        conv_id: str | int,
        cursor: str | None = None,
        limit: int = 30,
    ) -> dict[str, Any]:
        """GET /chat/conversations/<id>/subgroups/?pagination=cursor.

        Returns the CLI envelope plus the backend's sibling "default" subgroup.
        """
        params: dict[str, Any] = {"pagination": "cursor", "limit": int(limit)}
        if cursor:
            params["cursor"] = cursor
        data = self.get(  # type: ignore[attr-defined]
            f"/chat/conversations/{conv_id}/subgroups/", params=params
        )
        page = as_page(data)
        if isinstance(data, dict) and "default" in data:
            page["default"] = data.get("default")
        return page

    def get_subgroup(self, conv_id: str | int, subgroup_id: str | int) -> dict[str, Any]:
        data = self.get(  # type: ignore[attr-defined]
            f"/chat/conversations/{conv_id}/subgroups/{subgroup_id}/"
        )
        return data if isinstance(data, dict) else {}

    def create_subgroup(
        self,
        conv_id: str | int,
        payload: dict[str, Any] | str,
    ) -> dict[str, Any]:
        """POST /chat/conversations/<id>/subgroups/ - create a subgroup (managers)."""
        body = payload_dict(payload, "name")
        data = self.post(  # type: ignore[attr-defined]
            f"/chat/conversations/{conv_id}/subgroups/", json=body
        )
        return data if isinstance(data, dict) else {}

    def update_subgroup(
        self,
        conv_id: str | int,
        subgroup_id: str | int,
        payload: dict[str, Any] | None = None,
        *,
        name: str | None = None,
        muted: bool | None = None,
    ) -> dict[str, Any]:
        """PATCH /chat/conversations/<id>/subgroups/<sid>/ - rename / mute."""
        body: dict[str, Any] = dict(payload or {})
        if name is not None:
            body["name"] = name
        if muted is not None:
            body["muted"] = bool(muted)
        data = self.patch(  # type: ignore[attr-defined]
            f"/chat/conversations/{conv_id}/subgroups/{subgroup_id}/", json=body
        )
        return data if isinstance(data, dict) else {}

    def delete_subgroup(self, conv_id: str | int, subgroup_id: str | int) -> dict[str, Any]:
        """DELETE /chat/conversations/<id>/subgroups/<sid>/ - default group is protected."""
        data = self.delete(  # type: ignore[attr-defined]
            f"/chat/conversations/{conv_id}/subgroups/{subgroup_id}/"
        )
        return data if isinstance(data, dict) else {}

    def mark_subgroup_read(self, conv_id: str | int, subgroup_id: str | int) -> dict[str, Any]:
        """POST /chat/conversations/<id>/subgroups/<sid>/read/ - mark this subgroup read."""
        data = self.post(  # type: ignore[attr-defined]
            f"/chat/conversations/{conv_id}/subgroups/{subgroup_id}/read/"
        )
        return data if isinstance(data, dict) else {}

    def list_conversation_members(
        self,
        conv_id: str | int,
        cursor: str | None = None,
        limit: int = 30,
        exclude_self: bool | None = None,
        q: str | None = None,
    ) -> dict[str, Any]:
        """GET /chat/conversations/<id>/members/ - true paginated member rows.

        The backend requires pagination=cursor (no legacy array fallback), so the
        method always requests a cursor page and returns the CLI envelope.
        """
        params: dict[str, Any] = {"pagination": "cursor", "limit": int(limit)}
        if cursor:
            params["cursor"] = cursor
        if exclude_self is not None:
            params["exclude_self"] = "1" if exclude_self else "0"
        if q:
            params["q"] = q
        data = self.get(  # type: ignore[attr-defined]
            f"/chat/conversations/{conv_id}/members/", params=params
        )
        return as_page(data)
