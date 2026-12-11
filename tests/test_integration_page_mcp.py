"""End-to-end Page -> MCP image attachment integration (root-owned)."""
from __future__ import annotations

import base64
import io
from pathlib import Path

from PIL import Image

from ayla_cli.mcp.tools import ToolService
from ayla_cli.media.images import ImageAttacher
from ayla_cli.models import Page
from ayla_cli.runtime.runtime import Runtime
from ayla_cli.runtime.store import SqliteStore


class FakeClient:
    def __init__(self) -> None:
        self.me = {"id": "u-me", "username": "me", "nickname": "我"}
        self.badges = {
            "private_unread": 2,
            "group_unread": 3,
            "mention_unread": 1,
            "friend_requests": 1,
            "group_invites": 0,
            "join_requests_pending": 2,
        }
        self.group = {
            "id": "g1",
            "type": "group",
            "title": "星海旅团",
            "unread_count": 3,
            "post_unread_count": 5,
            "is_pinned": False,
            "members": [
                {"user": {"id": "u2", "nickname": "小鹿", "username": "xiaolu"}},
                {"user": self.me},
            ],
        }
        self.private = {
            "id": "c1",
            "type": "private",
            "title": "小鹿",
            "unread_count": 2,
            "is_pinned": False,
            "members": [
                {"user": {"id": "u2", "nickname": "小鹿", "username": "xiaolu"}},
                {"user": self.me},
            ],
        }
        self.messages = [
            {
                "id": "1",
                "conversation_id": "c1",
                "sender_id": "u2",
                "type": "mixed",
                "content": "看这个",
                "segments": [
                    {"type": "text", "text": "看这个"},
                    {"type": "image", "media_id": "med-1", "media": {"media_id": "med-1", "kind": "image", "mime_type": "image/png"}},
                ],
                "status": "active",
                "seq": 1,
                "read_by_me": False,
            }
        ]

    def list_conversations(self, type=None):
        if type == "group":
            return [dict(self.group)]
        return [dict(self.private)] if type in (None, "private") else []

    def get_conversation(self, conv_id, metadata=True):
        if str(conv_id) == "g1":
            return dict(self.group)
        assert conv_id == "c1"
        return dict(self.private)

    def list_messages(self, conv_id, before_seq=None, limit=20, subgroup_id=None):
        return [dict(m) for m in self.messages[-int(limit):]]

    def list_subgroups(self, conv_id):
        return []

    def get_badges(self):
        return dict(self.badges)

    def current_user(self):
        return dict(self.me)

    def close(self):
        pass


class FakeSigner:
    def sign_media(self, media_id, variant="thumb"):
        return f"https://example.invalid/{media_id}/{variant}"


def _png_bytes() -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (4, 4), (255, 0, 0)).save(buf, format="PNG")
    return buf.getvalue()


def test_page_with_image_becomes_text_plus_image_block(tmp_path: Path) -> None:
    client = FakeClient()
    runtime = Runtime(
        client,
        SqliteStore(tmp_path / "state.db"),
        width=100,
        clock=lambda: "12:00:00",
    )
    try:
        result = runtime.execute("/chats open u2")
        assert result.ok, result.error
        page = runtime.read()
        assert page.route.endswith("/c1") or "c1" in page.route
        assert any(m.kind == "image" for m in page.media), page.media
        assert f"=== screen {page.rev}" in page.text

        signer = FakeSigner()
        service = ToolService(
            runtime,
            image_signer=signer,
            images=ImageAttacher(
                signer,
                fetch_bytes=lambda url: _png_bytes(),
                max_images=4,
            ),
        )
        payload = service.call("ayla_read", {})
        text = payload["content"][0]["text"]
        assert "看这个" in text
        assert "base64" not in text
        assert any(block["type"] == "image" for block in payload["content"][1:])
        assert payload["structuredContent"]["page"]["media"][0]["ref"] == "m1"
        assert payload["structuredContent"]["media"][0]["attachment"] == 0
    finally:
        runtime.close()


def test_home_status_aggregates_post_unread(tmp_path: Path) -> None:
    client = FakeClient()
    runtime = Runtime(
        client,
        SqliteStore(tmp_path / "state.db"),
        width=100,
        clock=lambda: "12:00:00",
    )
    try:
        result = runtime.execute("/h")
        assert result.ok, result.error
        page = runtime.read()
        assert page.route == "/home"
        assert page.status.post_unread == 5
        assert "●帖子 5" in page.status.render()
    finally:
        runtime.close()
def test_persisted_page_keeps_images_after_runtime_restart(tmp_path: Path) -> None:
    """The saved current page survives a restart and still renders its image."""
    client = FakeClient()
    store = SqliteStore(tmp_path / "state.db")
    first = Runtime(client, store, width=100, clock=lambda: "12:00:00")
    try:
        result = first.execute("/chats open u2")
        assert result.ok, result.error
        assert any(media.kind == "image" for media in first.read().media)
    finally:
        first.close()

    reopened = SqliteStore(tmp_path / "state.db")
    second = Runtime(client, reopened, width=100, clock=lambda: "12:00:00")
    try:
        page = second.read()
        assert "看这个" in page.text
        assert any(media.kind == "image" for media in page.media), page.media
        signer = FakeSigner()
        service = ToolService(
            second,
            image_signer=signer,
            images=ImageAttacher(
                signer,
                fetch_bytes=lambda url: _png_bytes(),
                max_images=4,
            ),
        )
        payload = service.call("ayla_read", {})
        assert any(block["type"] == "image" for block in payload["content"][1:])
        assert payload["structuredContent"]["media"][0]["attachment"] == 0
    finally:
        second.close()


