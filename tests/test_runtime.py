"""Unit tests for the persistent runtime (no backend required)."""
from __future__ import annotations

import copy
import threading
import time
from pathlib import Path

import pytest

from ayla_cli.errors import ApiError, CommandError
from ayla_cli.models import MediaRef, Page
from ayla_cli.runtime.commands import parse, parse_duration, status_from_badges
from ayla_cli.runtime.runtime import Runtime
from ayla_cli.runtime.store import SqliteStore, Store


# ---------------------------------------------------------------------------
# Fakes
# ---------------------------------------------------------------------------
class FakeClient:
    def __init__(self, private_count: int = 20):
        self.calls: list[tuple] = []
        self.sent: list[tuple[str, dict]] = []
        self.read_calls: list[tuple[str, str]] = []
        self.recalled: list[str] = []
        self.uploads: list[str] = []
        self.closed = False
        self.send_error: Exception | None = None
        self.me = {"id": "u-me", "username": "me", "nickname": "我"}
        self.badges = {
            "private_unread": 2,
            "group_unread": 3,
            "mention_unread": 1,
            "friend_requests": 1,
            "group_invites": 0,
            "join_requests_pending": 2,
        }
        self.groups = [
            {
                "id": "g1",
                "type": "group",
                "title": "星海旅团",
                "unread_count": 3,
                "mention_unread_count": 1,
                "is_pinned": True,
                "members": [
                    {"user": {"id": "u2", "nickname": "小鹿", "username": "xiaolu"}},
                    {"user": {"id": "u-me", "nickname": "我", "username": "me"}},
                ],
            }
        ]
        self.privates = [
            {
                "id": "c1",
                "type": "private",
                "title": "小鹿",
                "unread_count": 2,
                "is_pinned": False,
                "members": [
                    {"user": {"id": "u2", "nickname": "小鹿", "username": "xiaolu"}},
                    {"user": {"id": "u-me", "nickname": "我", "username": "me"}},
                ],
            }
        ]
        self.messages = {
            "g1": self._seed_messages(3),
            "c1": self._seed_messages(private_count),
        }

    @staticmethod
    def _seed_messages(count: int) -> list[dict]:
        return [
            {
                "id": str(i),
                "conversation_id": "c1",
                "sender_id": "u2",
                "type": "text",
                "content": f"消息{i}",
                "status": "active",
                "seq": i,
                "read_by_me": False,
            }
            for i in range(1, count + 1)
        ]

    # -- API surface ---------------------------------------------------
    def list_conversations(self, type=None):
        self.calls.append(("list_conversations", type))
        rows = self.groups if type == "group" else self.privates
        return copy.deepcopy(rows)

    def get_conversation(self, conv_id, metadata=True):
        self.calls.append(("get_conversation", conv_id, metadata))
        for row in self.groups + self.privates:
            if str(row["id"]) == str(conv_id):
                return copy.deepcopy(row)
        raise ApiError(404, f"会话不存在：{conv_id}")

    def list_messages(self, conv_id, before_seq=None, limit=20, subgroup_id=None):
        self.calls.append(("list_messages", conv_id, before_seq, limit, subgroup_id))
        rows = list(self.messages.get(str(conv_id), []))
        if before_seq is not None:
            rows = [m for m in rows if int(m.get("seq") or 0) < int(before_seq)]
        rows.sort(key=lambda m: int(m.get("seq") or 0))
        return copy.deepcopy(rows[-int(limit):])

    def list_subgroups(self, conv_id):
        self.calls.append(("list_subgroups", conv_id))
        return []

    def send_message(self, conv_id, payload):
        self.calls.append(("send_message", conv_id, copy.deepcopy(payload)))
        if self.send_error is not None:
            raise self.send_error
        rows = self.messages.setdefault(str(conv_id), [])
        seq = max([int(m.get("seq") or 0) for m in rows] + [0]) + 1
        msg_type = payload.get("type") or ("mixed" if payload.get("segments") else "text")
        message = {
            "id": str(seq),
            "conversation_id": str(conv_id),
            "sender_id": self.me["id"],
            "type": msg_type,
            "content": payload.get("content") or "",
            "segments": copy.deepcopy(payload.get("segments")),
            "reply_to": payload.get("reply_to"),
            "status": "active",
            "seq": seq,
            "read_by_me": True,
        }
        rows.append(message)
        self.sent.append((str(conv_id), copy.deepcopy(payload)))
        return copy.deepcopy(message)

    def mark_read(self, conv_id, message_id):
        self.calls.append(("mark_read", conv_id, message_id))
        for message in self.messages.get(str(conv_id), []):
            if str(message.get("id")) == str(message_id):
                message["read_by_me"] = True
        self.read_calls.append((str(conv_id), str(message_id)))
        return {"detail": "已读"}

    def recall_message(self, conv_id, message_id):
        self.calls.append(("recall_message", conv_id, message_id))
        for message in self.messages.get(str(conv_id), []):
            if str(message.get("id")) == str(message_id):
                message["status"] = "recalled"
        self.recalled.append(str(message_id))
        return {"detail": "已撤回"}

    def upload_image(self, path):
        self.calls.append(("upload_image", str(path)))
        self.uploads.append(str(path))
        return {"media_id": "media-" + Path(path).name}

    def get_badges(self):
        self.calls.append(("get_badges",))
        return copy.deepcopy(self.badges)

    def current_user(self):
        self.calls.append(("current_user",))
        return copy.deepcopy(self.me)

    def close(self):
        self.closed = True


class FakePageFactory:
    def __init__(self):
        self.calls: list[str] = []

    def build_home(self, groups, badges):
        self.calls.append("build_home")
        return Page(title="Ayla · 主页", text="groups=" + str(len(groups)))

    def build_groups(self, groups, badges):
        self.calls.append("build_groups")
        return Page(title="群列表", text="groups=" + str(len(groups)))

    def build_group_chat(self, conv, messages, subgroups, badges):
        self.calls.append("build_group_chat")
        return self._chat_page(conv, messages)

    def build_private_chat(self, conv, messages, badges):
        self.calls.append("build_private_chat")
        return self._chat_page(conv, messages)

    def build_messages(self, conversations, badges):
        self.calls.append("build_messages")
        return Page(title="消息", text="conv=" + str(len(conversations)))

    @staticmethod
    def _chat_page(conv, messages):
        lines: list[str] = []
        media: list[MediaRef] = []
        for message in messages:
            lines.append(str(message.get("content") or ""))
            for segment in message.get("segments") or []:
                if isinstance(segment, dict) and segment.get("type") == "image":
                    ref = f"m{len(media) + 1}"
                    media.append(
                        MediaRef(
                            ref=ref,
                            kind="image",
                            media_id=str(segment.get("media_id") or ""),
                            marker=f"[[image:{ref}]]",
                        )
                    )
        return Page(
            title=str(conv.get("title") or "会话"),
            text=chr(10).join(lines) or "(暂无消息)",
            media=media,
        )


def make_runtime(tmp_path: Path, client: FakeClient | None = None):
    client = client or FakeClient()
    store = SqliteStore(tmp_path / "state.db")
    factory = FakePageFactory()
    runtime = Runtime(client, store, page_factory=factory, width=100, clock=lambda: "12:00:00")
    return runtime, client, store, factory


# ---------------------------------------------------------------------------
# Parsing
# ---------------------------------------------------------------------------
def test_parse_text_and_mixed_and_wait():
    parsed = parse("/text 你好 世界")
    assert parsed.name == "text"
    assert parsed.text_content == "你好 世界"

    parsed = parse('/mixed 看图 --image a.png --image "b c.png"')
    assert parsed.name == "mixed"
    assert parsed.text_content == "看图"
    assert parsed.images == ["a.png", "b c.png"]

    parsed = parse("/wait --status --timeout 2s")
    assert parsed.name == "wait"
    assert "status" in parsed.flags
    assert parsed.options["timeout"] == "2s"

    parsed = parse("gr open g1 chat")
    assert parsed.name == "groups"
    assert parsed.args == ["open", "g1", "chat"]


def test_parse_unknown_and_unsupported():
    with pytest.raises(CommandError) as info:
        parse("/nope")
    assert getattr(info.value, "code") == "INVALID_COMMAND"

    with pytest.raises(CommandError) as info:
        parse("/play")
    assert getattr(info.value, "code") == "UNSUPPORTED"

    with pytest.raises(CommandError) as info:
        parse("/mixed hi --video x")
    assert getattr(info.value, "code") == "UNSUPPORTED"

    # Empty /text is syntactically valid; dispatch rejects the empty content.
    parsed = parse("/text")
    assert parsed.name == "text"
    assert parsed.text_content == ""


def test_parse_duration_and_status_mapping():
    assert parse_duration("500ms") == 0.5
    assert parse_duration("2s") == 2.0
    assert parse_duration("1m") == 60.0
    status = status_from_badges(
        {"private_unread": 1, "group_unread": 2, "mention_unread": 3,
         "friend_requests": 1, "group_invites": 2, "join_requests_pending": 3},
        connection="online",
        clock="12:00:00",
    )
    assert status.requests == 6
    assert status.mention_unread == 3


# ---------------------------------------------------------------------------
# Navigation / page stack
# ---------------------------------------------------------------------------
def test_home_groups_chats_and_back(tmp_path):
    runtime, client, store, factory = make_runtime(tmp_path)
    try:
        result = runtime.execute("/h")
        assert result.ok and result.page.route == "/home"
        assert result.page.rev == 1
        assert result.page.status.private_unread == 2
        assert result.page.status.requests == 3

        result = runtime.execute("/gr")
        assert result.ok and result.page.route == "/groups" and result.page.rev == 2

        result = runtime.execute("/chats")
        assert result.ok and result.page.route == "/messages" and result.page.rev == 3
        assert runtime.stack_depth == 2

        result = runtime.execute("/b")
        assert result.ok and result.page.route == "/groups" and result.page.rev == 4
        result = runtime.execute("/b")
        assert result.ok and result.page.route == "/home" and result.page.rev == 5
        assert runtime.stack_depth == 0
    finally:
        runtime.close()


def test_open_group_and_private(tmp_path):
    runtime, client, store, factory = make_runtime(tmp_path)
    try:
        assert runtime.execute("/gr").ok
        assert runtime.execute("/gr open g1 chat").ok
        page = runtime.read()
        assert page.route == "/group/g1/chat"
        assert page.data["conv_id"] == "g1"
        assert page.data["conv_type"] == "group"
        assert page.data["window_limit"] == 20
        assert len(page.data["messages"]) == 3

        assert runtime.execute("/b").page.route == "/groups"
        assert runtime.execute("/chats open u2").ok
        page = runtime.read()
        assert page.route == "/chat/c1"
        assert page.data["conv_type"] == "private"
    finally:
        runtime.close()


def test_open_by_index_and_alias(tmp_path):
    runtime, client, store, factory = make_runtime(tmp_path)
    try:
        runtime.execute("/h")
        assert runtime.execute("/open g1").page.route == "/group/g1/chat"
        runtime.execute("/b")
        runtime.execute("/chats")
        assert runtime.execute("/open u2").page.route == "/chat/c1"
    finally:
        runtime.close()


# ---------------------------------------------------------------------------
# Sending / drafts
# ---------------------------------------------------------------------------
def test_chats_open_uses_user_primary_key_and_reply_payload(tmp_path):
    runtime, client, store, factory = make_runtime(tmp_path)
    try:
        result = runtime.execute("/chats open u2 text 你好")
        assert result.ok, result.error
        assert result.page.route == "/chat/c1"
        assert client.sent[-1][0] == "c1"
        assert client.sent[-1][1]["type"] == "text"
        assert client.sent[-1][1]["content"] == "你好"

        # A numeric value is an id, never a row position.
        runtime.execute("/h")
        missing = runtime.execute("/chats open 12")
        assert not missing.ok
        assert missing.page.route != "/chat/c1"
    finally:
        runtime.close()


def test_chats_list_and_open_accept_short_user_id(tmp_path):
    runtime, client, store, factory = make_runtime(tmp_path)
    client.privates[0]["members"][0]["user"]["short_id"] = "U2SHORT"
    try:
        page = runtime.execute("/chats").page
        assert page.data["conversations"][0]["open_id"] == "U2SHORT"
        result = runtime.execute("/chats open U2SHORT text 短 ID 回复")
        assert result.ok, result.error
        assert result.page.route == "/chat/c1"
        assert client.sent[-1][1]["content"] == "短 ID 回复"
    finally:
        runtime.close()


def test_text_send_updates_page_and_clears_draft(tmp_path):
    runtime, client, store, factory = make_runtime(tmp_path)
    try:
        runtime.execute("/chats open u2")
        before = runtime.rev
        result = runtime.execute("/text 晚上好")
        assert result.ok
        assert result.page.rev == before + 1
        assert client.sent[-1][0] == "c1"
        assert client.sent[-1][1]["type"] == "text"
        assert client.sent[-1][1]["content"] == "晚上好"
        assert "晚上好" in runtime.read().text
        assert runtime.get_draft("c1") == ""
    finally:
        runtime.close()


def test_failed_send_keeps_current_page_and_draft(tmp_path):
    runtime, client, store, factory = make_runtime(tmp_path)
    try:
        runtime.execute("/chats open u2")
        before_rev = runtime.rev
        before_route = runtime.read().route
        client.send_error = ApiError(500, "后端炸了")
        result = runtime.execute("/text 失败草稿")
        assert result.ok is False
        assert result.error == "后端炸了"
        assert result.page.data["error_code"] == "API_ERROR"
        assert runtime.rev == before_rev
        assert runtime.read().route == before_route
        assert runtime.get_draft("c1") == "失败草稿"
    finally:
        runtime.close()


def test_mixed_upload_segments_and_seen_media(tmp_path):
    runtime, client, store, factory = make_runtime(tmp_path)
    try:
        runtime.execute("/chats open u2")
        result = runtime.execute("/mixed 看图 --image a.png --image b.png")
        assert result.ok
        payload = client.sent[-1][1]
        assert payload["segments"][0] == {"type": "text", "text": "看图"}
        assert payload["segments"][1]["type"] == "image"
        assert payload["segments"][2]["media_id"] == "media-b.png"
        seen = runtime.seen_media()
        assert "media-a.png" in seen and "media-b.png" in seen
    finally:
        runtime.close()


def test_reply_recall_poke(tmp_path):
    runtime, client, store, factory = make_runtime(tmp_path, FakeClient(private_count=5))
    try:
        runtime.execute("/chats open u2")
        result = runtime.execute("/reply 1 收到")
        assert result.ok
        payload = client.sent[-1][1]
        assert payload["reply_to"] == 1
        assert payload["content"] == "收到"

        result = runtime.execute("/recall 1")
        assert result.ok
        assert "1" in client.recalled

        result = runtime.execute("/poke 小鹿")
        assert result.ok
        payload = client.sent[-1][1]
        assert payload["type"] == "poke"
        assert payload["content"] == "u2"
    finally:
        runtime.close()


# ---------------------------------------------------------------------------
# History / status / read purity
# ---------------------------------------------------------------------------
def test_next_loads_older_messages(tmp_path):
    runtime, client, store, factory = make_runtime(tmp_path, FakeClient(private_count=40))
    try:
        runtime.execute("/chats open u2")
        page = runtime.read()
        assert len(page.data["messages"]) == 20
        oldest = page.data["messages"][0]["seq"]
        result = runtime.execute("/n")
        assert result.ok
        call = [c for c in client.calls if c[0] == "list_messages"][-1]
        assert call[2] == oldest
        assert call[3] == 50
        # /n pages backwards: the rendered window is the previous 20 messages,
        # not an ever-growing accumulation.
        assert len(result.page.data["messages"]) == 20
        assert result.page.data["messages"][0]["seq"] == 1
        assert result.page.data["messages"][-1]["seq"] == 20
        assert "消息1" in result.page.text
    finally:
        runtime.close()


def test_status_command(tmp_path):
    runtime, client, store, factory = make_runtime(tmp_path)
    try:
        runtime.execute("/h")
        before = runtime.rev
        result = runtime.execute("/st")
        assert result.ok
        assert result.page.rev == before + 1
        assert result.page.route == "/home"
        assert result.page.status.private_unread == 2
        assert result.page.status.group_unread == 3
        assert result.page.status.mention_unread == 1
        assert result.page.status.requests == 3
    finally:
        runtime.close()


def test_read_does_not_mutate_or_call(tmp_path):
    runtime, client, store, factory = make_runtime(tmp_path)
    try:
        runtime.execute("/chats open u2")
        page_before = runtime.read()
        calls_before = len(client.calls)
        seen_before = runtime.seen_media()
        rev_before = runtime.rev

        for _ in range(2):
            page = runtime.read()
            assert page.rev == rev_before
            assert page.route == page_before.route
            assert page.text == page_before.text

        assert runtime.rev == rev_before
        assert len(client.calls) == calls_before
        assert runtime.seen_media() == seen_before

        page.text = "MUTATED"
        assert runtime.read().text != "MUTATED"
    finally:
        runtime.close()


def test_unsupported_command_keeps_page(tmp_path):
    runtime, client, store, factory = make_runtime(tmp_path)
    try:
        runtime.execute("/h")
        before_rev = runtime.rev
        result = runtime.execute("/voice")
        assert result.ok is False
        assert result.page.data["error_code"] == "UNSUPPORTED"
        assert runtime.rev == before_rev
        assert runtime.read().route == "/home"
    finally:
        runtime.close()


def test_wait_timeout_and_ws_change(tmp_path, capsys):
    runtime, client, store, factory = make_runtime(tmp_path)
    try:
        runtime.execute("/h")
        result = runtime.execute("/wait --timeout 10ms")
        assert result.ok
        assert result.page.data["wait_timed_out"] is True

        timer = threading.Timer(
            0.05,
            lambda: runtime._on_ws_event({"type": "badges", "private_unread": 9}),
        )
        timer.start()
        result = runtime.execute("/wait --timeout 2s")
        timer.join(1)
        assert result.ok
        assert result.page.data["wait"] == "changed"
        assert result.page.status.private_unread == 9
        captured = capsys.readouterr()
        assert captured.out == ""
    finally:
        runtime.close()


def test_execute_timeout_sets_pending(tmp_path):
    runtime, client, store, factory = make_runtime(tmp_path)
    try:
        runtime.execute("/h")
        original = runtime._cmd_status

        def slow(parsed):
            time.sleep(0.05)
            return original(parsed)

        runtime._cmd_status = slow  # instance attribute; not bound to self
        result = runtime.execute("/st", timeout=0.01)
        assert result.pending is True
        assert result.ok is False
        assert result.page.data["pending"] is True
        assert result.error and result.error.startswith("TIMEOUT")
    finally:
        runtime.close()


def test_ws_event_is_quiet_and_updates_badges(tmp_path, capsys):
    runtime, client, store, factory = make_runtime(tmp_path)
    try:
        runtime.execute("/h")
        # A message for a group the user is not currently viewing bumps the
        # unread badge; the current page is not pre-cleared or repainted on WS.
        runtime._on_ws_event(
            {"type": "message", "conversation_id": "g2", "conversation_type": "group"}
        )
        captured = capsys.readouterr()
        assert captured.out == ""
        assert runtime._state.badges["group_unread"] == 4
        runtime._on_ws_status("offline")
        assert runtime._state.connection == "offline"
    finally:
        runtime.close()


# ---------------------------------------------------------------------------
# Persistence
# ---------------------------------------------------------------------------
def test_store_alias_and_defaults():
    assert Store is SqliteStore


def test_drafts_and_seen_media_persist(tmp_path):
    db = tmp_path / "state.db"
    store = SqliteStore(db)
    store.save_draft("c1", "草稿")
    assert store.add_seen_media("media-1") is True
    assert store.add_seen_media("media-1") is False
    store.close()

    store2 = SqliteStore(db)
    assert store2.load_drafts() == {"c1": "草稿"}
    assert store2.load_seen_media() == {"media-1"}
    store2.close()


def test_page_stack_persists(tmp_path):
    runtime, client, store, factory = make_runtime(tmp_path)
    try:
        runtime.execute("/h")
        runtime.execute("/gr")
        runtime.execute("/chats")
        assert runtime.stack_depth == 2
        rows = SqliteStore(tmp_path / "state.db").load_stack()
        assert len(rows) == 2
        assert rows[0]["route"] == "/home"
        assert rows[1]["route"] == "/groups"
    finally:
        runtime.close()


def test_draft_survives_new_runtime(tmp_path):
    runtime, client, store, factory = make_runtime(tmp_path)
    try:
        runtime.execute("/chats open u2")
        runtime.set_draft("c1", "跨进程草稿")
    finally:
        runtime.close()
    runtime2, client2, store2, factory2 = make_runtime(tmp_path)
    try:
        assert runtime2.get_draft("c1") == "跨进程草稿"
    finally:
        runtime2.close()


def test_concurrent_execute_is_serial(tmp_path):
    runtime, client, store, factory = make_runtime(tmp_path)
    try:
        runtime.execute("/h")
        barrier = threading.Barrier(2)
        results = []

        def worker():
            barrier.wait()
            results.append(runtime.execute("/st"))

        threads = [threading.Thread(target=worker) for _ in range(2)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(2)

        assert len(results) == 2
        assert all(r.ok for r in results)
        assert sorted(r.page.rev for r in results) == [2, 3]
        assert runtime.rev == 3
    finally:
        runtime.close()


def test_close_is_idempotent(tmp_path):
    runtime, client, store, factory = make_runtime(tmp_path)
    runtime.close()
    runtime.close()
    assert client.closed is True


def test_ayla_prefix_is_optional(tmp_path):
    runtime, client, store, factory = make_runtime(tmp_path)
    try:
        result = runtime.execute("ayla h")
        assert result.ok
        assert runtime.read().route == "/home"
        result = runtime.execute("AYLA m")
        assert result.ok
        assert runtime.read().route.startswith("/messages")
    finally:
        runtime.close()


def test_m_open_accepts_trailing_message(tmp_path):
    runtime, client, store, factory = make_runtime(tmp_path)
    try:
        result = runtime.execute("ayla m open u2 text 你好")
        assert result.ok, getattr(result, "error", None)
        assert client.sent[-1][0] == "c1"
        assert client.sent[-1][1]["content"] == "你好"
        assert result.page.route.endswith("c1")
    finally:
        runtime.close()


def test_current_page_survives_runtime_restart(tmp_path):
    runtime, client, store, factory = make_runtime(tmp_path)
    try:
        result = runtime.execute("/chats open u2")
        assert result.ok
        before = runtime.read()
        assert before.route.endswith("c1")
    finally:
        runtime.close()

    runtime2, client2, store2, factory2 = make_runtime(tmp_path)
    try:
        restored = runtime2.read()
        assert restored is not None
        assert restored.route == before.route
        assert "消息20" in restored.text
    finally:
        runtime2.close()


def test_wait_timeout_notice_is_rendered_once(tmp_path):
    runtime, client, store, factory = make_runtime(tmp_path)
    try:
        runtime.execute("/h")
        result = runtime.execute("/wait --timeout 50ms")
        assert result.ok
        assert result.page.text.count("等待超时") == 1
    finally:
        runtime.close()



def test_progressive_chat_commands_match_one_shot(tmp_path):
    runtime, client, store, factory = make_runtime(tmp_path)
    try:
        assert runtime.execute("m").ok
        assert runtime.execute("open u2").ok
        assert runtime.read().route.endswith("c1")
        assert runtime.execute("text 逐级一").ok
        assert client.sent[-1][1]["content"] == "逐级一"

        assert runtime.execute("m open u2").ok
        assert runtime.execute("text 逐级二").ok
        assert client.sent[-1][1]["content"] == "逐级二"

        assert runtime.execute("ayla m open u2 text 逐级三").ok
        assert client.sent[-1][1]["content"] == "逐级三"
    finally:
        runtime.close()
