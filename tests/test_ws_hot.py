"""Phase 2 WS hot-update tests (fake frames, no server, no stdout)."""
from __future__ import annotations

import threading
from types import SimpleNamespace

import pytest

from ayla_cli.api.ws import LiveWsClient, VoiceWsClient, ws_url
from ayla_cli.models import Page
from ayla_cli.runtime.commands import status_from_badges
from ayla_cli.runtime.runtime import Runtime
from ayla_cli.runtime.store import SqliteStore
from ayla_cli.runtime.ws_bridge import WsBridge, attach, normalize_event


# ---------------------------------------------------------------------------
# Fake runtime: same in-memory surface the real Runtime exposes to the bridge.
# ---------------------------------------------------------------------------
class FakeRuntime:
    def __init__(self, page: Page):
        self.width = 100
        self._lock = threading.RLock()
        self._cond = threading.Condition(self._lock)
        self._change_counter = 0
        self._state = SimpleNamespace(
            rev=0,
            current=page,
            badges={},
            connection="online",
            closed=False,
        )
        self._me_id = "u-me"
        self.notifications: list[dict] = []
        self._page_factory = None

    def _apply_status(self, page: Page, badges: dict | None = None) -> None:
        page.status = status_from_badges(
            badges if badges is not None else self._state.badges,
            connection=self._state.connection,
            clock="12:00:00",
        )

    def _current_user_id(self) -> str:
        return "u-me"

    def notify_change(self, payload: dict | None = None) -> None:
        self.notifications.append(payload or {})


def make_group_list_page(unread: int = 29, mention: int = 2) -> Page:
    page = Page(route="/groups", title="群列表")
    page.data = {
        "view": "groups",
        "groups": [
            {
                "id": "g1",
                "type": "group",
                "title": "星海旅团",
                "unread_count": unread,
                "mention_unread_count": mention,
                "post_unread_count": 3,
            }
        ],
    }
    return page


def make_group_chat_page(unread: int = 3) -> Page:
    page = Page(route="/group/g1/chat", title="群聊 · 星海旅团")
    page.data = {
        "view": "chat",
        "conv": {
            "id": "g1",
            "type": "group",
            "title": "星海旅团",
            "unread_count": unread,
            "members": [
                {"user": {"id": "u2", "nickname": "小鹿", "username": "xiaolu"}},
                {"user": {"id": "u-me", "nickname": "我", "username": "me"}},
            ],
        },
        "conv_id": "g1",
        "conv_type": "group",
        "subgroup_id": None,
        "window_limit": 20,
        "messages": [
            {
                "id": "m1",
                "conversation_id": "g1",
                "sender_id": "u2",
                "type": "text",
                "content": "旧消息",
                "seq": 1,
                "created_at": "12:00:01",
                "status": "sent",
            }
        ],
        "subgroups": [],
    }
    return page


def make_private_chat_page() -> Page:
    page = Page(route="/chat/c1", title="私信 · 小鹿")
    page.data = {
        "view": "chat",
        "conv": {
            "id": "c1",
            "type": "private",
            "title": "小鹿",
            "unread_count": 0,
            "peer": {"id": "u2", "nickname": "小鹿", "username": "xiaolu", "online": False},
            "members": [
                {"user": {"id": "u2", "nickname": "小鹿", "username": "xiaolu"}},
                {"user": {"id": "u-me", "nickname": "我", "username": "me"}},
            ],
        },
        "conv_id": "c1",
        "conv_type": "private",
        "window_limit": 20,
        "messages": [],
        "subgroups": [],
    }
    return page


def message_new_frame(conv_id: str = "g1", seq: int = 2, content: str = "新消息") -> dict:
    return {
        "type": "message.new",
        "data": {
            "conversation_id": conv_id,
            "message_id": f"m{seq}",
            "sender_id": "u2",
            "content": content,
            "type": "text",
            "media": None,
            "segments": None,
            "reply_to": None,
            "seq": seq,
            "ts": "12:00:05",
            "subgroup_id": None,
        },
    }


# ---------------------------------------------------------------------------
# Normalisation
# ---------------------------------------------------------------------------
def test_normalize_chat_message_new():
    event = normalize_event(message_new_frame())
    assert event["domain"] == "chat"
    assert event["channel"] == "chat"
    assert event["kind"] == "chat.message.created"
    assert event["conversation_id"] == "g1"
    assert event["message"]["id"] == "m2"
    assert event["message"]["content"] == "新消息"
    assert event["activity"] is True


def test_normalize_synthetic_phase1_message():
    event = normalize_event({"type": "message", "conversation_type": "group"})
    assert event["kind"] == "chat.message.created"
    assert event["conversation_type"] == "group"


@pytest.mark.parametrize(
    "raw, domain, kind",
    [
        ({"type": "presence.update", "data": {"user_id": "u2", "status": "online"}}, "presence", "presence.updated"),
        ({"type": "presence.status", "data": {"user_id": "u2", "status": "dnd"}}, "presence", "presence.status"),
        ({"type": "post.created", "post": {"id": "p1", "title": "T"}}, "posts", "posts.created"),
        ({"type": "post.updated", "post": {"id": "p1", "title": "T2"}}, "posts", "posts.updated"),
        ({"type": "post.deleted", "post_id": "p1"}, "posts", "posts.deleted"),
        ({"type": "post.viewed", "data": {"post_id": "p1", "view_count": 2, "viewer_id": "u2", "allowed_group_ids": []}}, "posts", "posts.viewed"),
        ({"type": "comment.created", "data": {"post_id": "p1", "comment_count": 1}}, "posts", "posts.comment.created"),
        ({"type": "favorite.changed", "data": {"target_type": "post", "target_id": "p1", "action": "added"}}, "favorites", "favorites.changed"),
        ({"type": "danmaku", "id": "d1", "content": "hi", "sender": {"id": "u2"}}, "live", "live.danmaku"),
        ({"type": "viewers", "channel_id": 10, "count": 3, "viewers": []}, "live", "live.viewers"),
        ({"type": "live.channel.status.changed", "data": {"channel_id": 10, "status": "live"}}, "live", "live.status.changed"),
        ({"type": "voice.state", "data": {"channel_id": "v1", "user_id": "u2", "state": "joined"}}, "voice", "voice.member"),
        ({"type": "voice.chat.message", "data": {"channel_id": "v1", "content": "hi"}}, "voice", "voice.message"),
        ({"type": "voice.channel.member_count_changed", "data": {"channel_id": "v1", "member_count": 2}}, "voice", "voice.room.member_count"),
        ({"type": "pong", "ts": 1}, "system", "system.pong"),
        ({"type": "totally.unknown", "data": {"x": 1}}, "system", "system.unknown"),
    ],
)
def test_normalize_domains(raw, domain, kind):
    event = normalize_event(raw)
    assert event["domain"] == domain
    assert event["kind"] == kind


def test_normalize_accepts_json_string():
    event = normalize_event('{"type": "presence.update", "data": {"user_id": "u2", "status": "offline"}}')
    assert event["kind"] == "presence.updated"
    assert event["user_id"] == "u2"


def test_bridge_normalize_event_alias():
    bridge = WsBridge(FakeRuntime(make_group_chat_page()))
    assert bridge.normalize_event({"type": "pong", "ts": 1})["kind"] == "system.pong"


def test_live_and_voice_client_urls():
    live = LiveWsClient("https://ayla.test", "tok", 10)
    assert live.url.startswith("wss://ayla.test/ws/live/10/")
    assert "token=tok" in live.url
    voice = VoiceWsClient("https://ayla.test", "tok")
    assert voice.url.startswith("wss://ayla.test/ws/voice/")
    assert voice.subscribe(["v1"]) is False  # no socket yet; but id is remembered
    assert voice._subscribed == {"v1"}
    assert ws_url("http://x", "/ws/chat/", None) == "ws://x/ws/chat/"


# ---------------------------------------------------------------------------
# Bridge application
# ---------------------------------------------------------------------------
def test_attach_reconciles_group_unread_from_page():
    page = make_group_list_page(unread=29, mention=2)
    runtime = FakeRuntime(page)
    changes: list[dict] = []
    bridge = WsBridge.attach(runtime, changes.append)

    assert runtime._state.badges["group_unread"] == 29
    assert page.status.group_unread == 29
    assert page.status.mention_unread == 2
    assert runtime._state.current is page
    assert callable(bridge.handle_event)


def test_group_message_on_list_page_increments_page_and_status():
    page = make_group_list_page(unread=29, mention=2)
    runtime = FakeRuntime(page)
    changes: list[dict] = []
    WsBridge.attach(runtime, changes.append)
    changes.clear()

    runtime._on_ws_event(message_new_frame("g1", 30, "群新消息"))

    assert runtime._state.badges["group_unread"] == 30
    assert runtime._state.current.status.group_unread == 30
    assert runtime._state.current.data["groups"][0]["unread_count"] == 30
    assert changes and changes[-1]["source"] == "ws"
    assert changes[-1]["kind"] == "chat.message.created"
    assert "page" in changes[-1]["changed"]
    assert runtime.notifications and runtime.notifications[-1]["kind"] == "chat.message.created"


def test_active_group_chat_appends_message_and_redraws_without_badge():
    page = make_group_chat_page(unread=3)
    runtime = FakeRuntime(page)
    changes: list[dict] = []
    WsBridge.attach(runtime, changes.append)
    changes.clear()

    runtime._on_ws_event(message_new_frame("g1", 2, "实时消息"))

    current = runtime._state.current
    assert [m["id"] for m in current.data["messages"]] == ["m1", "m2"]
    assert "实时消息" in current.text
    assert current.status.group_unread == 0
    assert current.data["conv"]["unread_count"] == 0
    assert current.rev >= 1
    assert changes and changes[-1]["route"] == "/group/g1/chat"


def test_own_message_does_not_inflate_unread():
    page = make_group_list_page(unread=4, mention=0)
    runtime = FakeRuntime(page)
    WsBridge.attach(runtime)
    runtime._on_ws_event(
        {
            "type": "message.new",
            "data": {
                "conversation_id": "g1",
                "message_id": "self1",
                "sender_id": "u-me",
                "content": "自己发的",
                "type": "text",
                "seq": 8,
                "ts": "12:00:08",
            },
        }
    )
    assert runtime._state.current.status.group_unread == 4
    assert runtime._state.current.data["groups"][0]["unread_count"] == 4


def test_private_message_in_active_chat_marks_read():
    page = make_private_chat_page()
    runtime = FakeRuntime(page)
    WsBridge.attach(runtime)
    runtime._on_ws_event(message_new_frame("c1", 1, "私信新消息"))

    current = runtime._state.current
    assert current.data["messages"][0]["read_by_me"] is True
    assert current.status.private_unread == 0


def test_message_recall_and_read_update_page():
    page = make_group_chat_page()
    runtime = FakeRuntime(page)
    WsBridge.attach(runtime)
    runtime._on_ws_event({"type": "message.read", "data": {"conversation_id": "g1", "message_id": "m1", "user_id": "u-me", "seq": 1}})
    assert runtime._state.current.data["messages"][0]["read_by_me"] is True

    runtime._on_ws_event({"type": "message.recall", "data": {"conversation_id": "g1", "message_id": "m1", "seq": 1}})
    assert runtime._state.current.data["messages"][0]["status"] == "recalled"
    assert "[已撤回]" in runtime._state.current.text


def test_one_socket_offline_keeps_connection_online():
    page = make_group_chat_page()
    runtime = FakeRuntime(page)
    WsBridge.attach(runtime)

    runtime._on_ws_status("online", "chat")
    runtime._on_ws_status("online", "presence")
    runtime._on_ws_status("offline", "presence")
    assert runtime._state.connection == "online"
    assert runtime._state.current.status.connection == "online"

    runtime._on_ws_status("offline", "chat")
    assert runtime._state.connection == "offline"


def test_status_change_updates_page_and_notifies():
    page = make_group_chat_page()
    runtime = FakeRuntime(page)
    changes: list[dict] = []
    WsBridge.attach(runtime, changes.append)
    changes.clear()

    runtime._on_ws_status("offline")

    assert runtime._state.connection == "offline"
    assert runtime._state.current.status.connection == "offline"
    assert changes and changes[-1]["kind"] == "system.connection"
    assert changes[-1]["connection"] == "offline"


def test_status_callback_accepts_dict():
    page = make_group_chat_page()
    runtime = FakeRuntime(page)
    WsBridge.attach(runtime)
    runtime._on_ws_status({"connection": "online"})
    assert runtime._state.connection == "online"
    assert runtime._state.current.status.connection == "online"


def test_presence_updates_page_state():
    page = make_group_chat_page()
    runtime = FakeRuntime(page)
    WsBridge.attach(runtime)
    runtime._on_ws_event({"type": "presence.update", "data": {"user_id": "u2", "status": "online"}})
    assert runtime._state.current.data["presence"]["u2"] == "online"
    assert runtime._state.presence["u2"] == "online"


def test_presence_updates_private_peer_online_label():
    page = make_private_chat_page()
    runtime = FakeRuntime(page)
    WsBridge.attach(runtime)
    runtime._on_ws_event({"type": "presence.update", "data": {"user_id": "u2", "status": "online"}})
    assert runtime._state.current.data["conv"]["peer"]["online"] is True


def test_posts_created_updates_list_and_unread():
    page = Page(route="/posts", title="帖子")
    page.data = {"view": "posts", "posts": []}
    runtime = FakeRuntime(page)
    changes: list[dict] = []
    WsBridge.attach(runtime, changes.append)
    runtime._on_ws_event(
        {"type": "post.created", "post": {"id": "p1", "title": "新帖", "body": "B", "owner_id": "u2", "group_id": "g1", "visibility": "group", "created_at": "12:00"}}
    )
    current = runtime._state.current
    assert current.data["posts"][0]["id"] == "p1"
    assert current.status.post_unread == 1
    assert changes[-1]["channel"] == "posts"


def test_post_deleted_and_updated():
    page = Page(route="/posts", title="帖子")
    page.data = {"view": "posts", "posts": [{"id": "p1", "title": "旧"}]}
    runtime = FakeRuntime(page)
    WsBridge.attach(runtime)
    runtime._on_ws_event({"type": "post.updated", "post": {"id": "p1", "title": "新", "owner_id": "u2"}})
    assert runtime._state.current.data["posts"][0]["title"] == "新"
    runtime._on_ws_event({"type": "post.deleted", "post_id": "p1"})
    assert runtime._state.current.data["posts"] == []


def test_favorite_changed_updates_favorites_page():
    page = Page(route="/favorites", title="收藏")
    page.data = {"view": "favorites", "favorites": [{"target_type": "post", "target_id": "p1", "favorite_id": "f1"}]}
    runtime = FakeRuntime(page)
    WsBridge.attach(runtime)
    runtime._on_ws_event({"type": "favorite.changed", "data": {"target_type": "post", "target_id": "p1", "action": "removed"}})
    assert runtime._state.current.data["favorites"] == []


def test_live_viewers_and_danmaku():
    page = Page(route="/live/10", title="直播间")
    page.data = {"view": "live", "room": {"id": "10"}, "danmaku": [], "viewer_count": 0}
    runtime = FakeRuntime(page)
    WsBridge.attach(runtime)
    runtime._on_ws_event({"type": "viewers", "channel_id": 10, "count": 5, "viewers": [{"user_id": "u2"}]})
    assert runtime._state.current.data["viewer_count"] == 5
    runtime._on_ws_event({"type": "danmaku", "id": "d1", "content": "弹幕", "sender": {"id": "u2", "nickname": "小鹿"}, "created_at": "12:00"})
    assert runtime._state.current.data["danmaku"][-1]["content"] == "弹幕"


def test_voice_member_and_message():
    page = Page(route="/voice/v1", title="语音房")
    page.data = {"view": "voice", "room": {"id": "v1"}, "members": [], "messages": []}
    runtime = FakeRuntime(page)
    WsBridge.attach(runtime)
    runtime._on_ws_event({"type": "voice.state", "data": {"channel_id": "v1", "user_id": "u2", "state": "joined", "ts": "12:00"}})
    assert runtime._state.current.data["members"][0]["user_id"] == "u2"
    runtime._on_ws_event({"type": "voice.chat.message", "data": {"id": "vm1", "channel_id": "v1", "content": "房内聊天"}})
    assert runtime._state.current.data["messages"][-1]["content"] == "房内聊天"


def test_typing_and_poke_do_not_change_unread():
    page = make_group_chat_page()
    runtime = FakeRuntime(page)
    WsBridge.attach(runtime)
    before = dict(runtime._state.badges)
    runtime._on_ws_event({"type": "typing", "data": {"conversation_id": "g1", "user_id": "u2", "is_typing": True}})
    runtime._on_ws_event({"type": "message.poke", "data": {"conversation_id": "g1", "message_id": "m9", "sender_id": "u2", "sender_name": "小鹿", "target_user_id": "u-me", "target_name": "我", "seq": 9, "ts": "12:00:06"}})
    assert runtime._state.badges == before
    assert runtime._state.current.data["typing"]["u2"] is True
    assert runtime._state.current.data["messages"][-1]["type"] == "poke"


def test_ws_events_never_print(capsys):
    page = make_group_chat_page()
    runtime = FakeRuntime(page)
    WsBridge.attach(runtime)
    runtime._on_ws_event(message_new_frame())
    runtime._on_ws_status("connecting")
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == ""


def test_listener_exception_is_swallowed(capsys):
    page = make_group_chat_page()
    runtime = FakeRuntime(page)

    def broken(payload):
        raise RuntimeError("renderer exploded")

    WsBridge.attach(runtime, broken)
    runtime._on_ws_event(message_new_frame())
    captured = capsys.readouterr()
    assert captured.out == ""
    assert runtime._state.current.data["messages"][-1]["id"] == "m2"


def test_detach_restores_runtime_handlers():
    page = make_group_chat_page()
    runtime = FakeRuntime(page)
    original_event = lambda event: None
    runtime._on_ws_event = original_event
    bridge = WsBridge.attach(runtime)
    assert runtime._on_ws_event == bridge.handle_event
    bridge.detach()
    assert runtime._on_ws_event == original_event


def test_normalized_envelope_shape():
    event = normalize_event(message_new_frame())
    assert set(event) >= {
        "domain",
        "channel",
        "kind",
        "raw_type",
        "data",
        "badges",
        "message",
        "conversation_id",
        "conversation_type",
        "user_id",
        "activity",
    }


class BareClient:
    access_token = None
    base_url = None

    def close(self):
        pass


def test_bridge_works_with_real_runtime_surface(tmp_path):
    runtime = Runtime(
        BareClient(),
        SqliteStore(tmp_path / "state.db"),
        width=100,
        clock=lambda: "12:00:00",
    )
    try:
        page = make_group_chat_page(unread=3)
        runtime._state.current = page
        changes: list[dict] = []
        runtime.add_change_listener(changes.append)
        WsBridge.attach(runtime)

        runtime._on_ws_event(message_new_frame("g1", 2, "真实运行时消息"))

        current = runtime._state.current
        assert [m["id"] for m in current.data["messages"]] == ["m1", "m2"]
        assert "真实运行时消息" in current.text
        assert current.status.group_unread == 0
        assert changes and changes[-1]["source"] == "ws"
        assert changes[-1]["kind"] == "chat.message.created"
    finally:
        runtime.close()
