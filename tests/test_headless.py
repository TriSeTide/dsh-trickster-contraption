"""Headless entry-point tests: NDJSON, status payload, login args, watch parsers."""
from __future__ import annotations

import io
import json
import queue
import threading
import time

from ayla_cli.__main__ import (
    _cmd_login_stdin,
    _login_error_code,
    _read_password_stdin,
    build_parser,
    collect_status,
)
from ayla_cli.errors import ApiError, AuthError
from ayla_cli.runtime.watch import (
    WatchRunner,
    encode_event,
    message_event,
    notice_event,
    parse_frame,
    parse_line,
    resume_event,
)

MESSAGE_FRAME = {
    "type": "message.new",
    "data": {
        "conversation_id": "g1",
        "message_id": "m9",
        "sender_id": "u2",
        "sender_name": "小鹿",
        "content": "新消息",
        "type": "text",
        "media": None,
        "reply_to": None,
        "seq": 9,
        "ts": "2026-12-04T14:30:00+08:00",
        "subgroup_id": None,
    },
}

IMAGE_FRAME = {
    "type": "message.new",
    "data": {
        "conversation_id": "c1",
        "message_id": "m10",
        "sender_id": "u3",
        "content": "",
        "type": "image",
        "media": {"media_id": "media-7", "kind": "image", "mime_type": "image/png"},
        "seq": 10,
        "ts": "2026-12-04T14:31:00+08:00",
    },
}

NOTICE_FRAME = {
    "type": "friend.request.new",
    "data": {
        "id": 61,
        "from_user_id": "u2",
        "title": "小鹿 请求加你为好友",
        "created_at": "2026-12-04T14:32:00+08:00",
    },
}


# ---------------------------------------------------------------------------
# NDJSON serialisation
# ---------------------------------------------------------------------------
def test_encode_event_is_single_line_json() -> None:
    event = {"type": "resume", "lastSeq": 12}
    line = encode_event(event)
    assert isinstance(line, str)
    assert "\n" not in line
    assert json.loads(line) == event


def test_encode_event_keeps_chinese_and_is_compact() -> None:
    event = {"type": "message", "text": "你好"}
    line = encode_event(event)
    assert "你好" in line
    assert ", " not in line
    assert json.loads(line)["text"] == "你好"


# ---------------------------------------------------------------------------
# watch frame parsing
# ---------------------------------------------------------------------------
def test_parse_message_frame_shape() -> None:
    event = parse_frame(json.dumps(MESSAGE_FRAME, ensure_ascii=False))
    assert event is not None
    assert event["type"] == "message"
    assert event["conversationId"] == "g1"
    assert event["messageId"] == "m9"
    assert event["senderId"] == "u2"
    assert event["senderName"] == "小鹿"
    assert event["text"] == "新消息"
    assert event["sentAt"] == "2026-12-04T14:30:00+08:00"
    assert event["imageMediaIds"] == []


def test_parse_message_resolves_group_type_from_map() -> None:
    event = parse_frame(MESSAGE_FRAME, {"g1": "group"})
    assert event is not None
    assert event["conversationType"] == "group"


def test_parse_image_message_collects_media_ids() -> None:
    event = parse_frame(IMAGE_FRAME)
    assert event is not None
    assert event["imageMediaIds"] == ["media-7"]
    assert event["text"] == ""


def test_parse_notice_frame_shape() -> None:
    event = parse_line(json.dumps(NOTICE_FRAME, ensure_ascii=False))
    assert event is not None
    assert event["type"] == "notice"
    assert event["noticeType"] == "friend.request.new"
    assert event["id"] == "61"
    assert event["fromUserId"] == "u2"
    assert event["title"] == "小鹿 请求加你为好友"
    assert event["createdAt"] == "2026-12-04T14:32:00+08:00"
    assert "conversationId" not in event


def test_parse_frame_rejects_non_events_and_garbage() -> None:
    assert parse_frame("not json") is None
    assert parse_frame("") is None
    assert parse_frame(b"\xff\xfe") is None
    assert parse_frame({"type": "typing", "data": {"conversation_id": "g1"}}) is None
    assert parse_frame({"type": "presence.update", "data": {"user_id": "u2"}}) is None
    # A message without ids cannot be routed/deduped by the plugin.
    assert parse_frame({"type": "message.new", "data": {"content": "x"}}) is None


def test_message_event_ignores_other_kinds() -> None:
    assert message_event({"kind": "chat.notification", "data": {}}) is None
    assert notice_event({"kind": "chat.message.created", "data": {}}) is None


def test_resume_event_sanitises_sequence() -> None:
    assert resume_event(7) == {"type": "resume", "lastSeq": 7}
    assert resume_event("9") == {"type": "resume", "lastSeq": 9}
    assert resume_event(-3) == {"type": "resume", "lastSeq": 0}
    assert resume_event(None) == {"type": "resume", "lastSeq": 0}


# ---------------------------------------------------------------------------
# status --json payload
# ---------------------------------------------------------------------------
def test_collect_status_reports_all_fields_when_logged_in() -> None:
    payload = collect_status(
        version="1.2.3",
        logged_in=True,
        base_url="https://ayla.example",
        config_dir="C:/cfg",
        probe=lambda url: True,
    )
    assert set(payload) == {
        "version",
        "loggedIn",
        "baseUrl",
        "connected",
        "configDir",
    }
    assert payload["loggedIn"] is True
    assert payload["baseUrl"] == "https://ayla.example"
    assert payload["connected"] is True
    assert payload["configDir"] == "C:/cfg"
    assert payload["version"] == "1.2.3"


def test_collect_status_does_not_probe_when_logged_out() -> None:
    calls: list[str] = []
    payload = collect_status(
        version="1.2.3",
        logged_in=False,
        base_url="https://ayla.example",
        config_dir="C:/cfg",
        probe=lambda url: calls.append(url) or True,
    )
    assert payload["loggedIn"] is False
    assert payload["connected"] is False
    assert calls == []


# ---------------------------------------------------------------------------
# login argument parsing and error codes
# ---------------------------------------------------------------------------
def test_login_parser_accepts_non_interactive_flags() -> None:
    args = build_parser().parse_args(
        [
            "login",
            "--username",
            "alice",
            "--password-stdin",
            "--base-url",
            "http://127.0.0.1:8100",
        ]
    )
    assert args.cmd == "login"
    assert args.username == "alice"
    assert args.password_stdin is True
    assert args.base_url == "http://127.0.0.1:8100"


def test_login_parser_defaults_to_interactive() -> None:
    args = build_parser().parse_args(["login"])
    assert args.username is None
    assert args.password_stdin is False


def test_login_error_codes() -> None:
    assert _login_error_code(AuthError("bad")) == "UNAUTHORIZED"
    assert _login_error_code(ApiError(401, "bad")) == "UNAUTHORIZED"
    assert _login_error_code(ApiError(403, "no")) == "FORBIDDEN"
    assert _login_error_code(ApiError(0, "down")) == "NETWORK_ERROR"
    assert _login_error_code(ApiError(500, "boom")) == "API_ERROR"
    wrapped = AuthError("无法连接服务器")
    wrapped.__cause__ = ApiError(0, "无法连接服务器")
    assert _login_error_code(wrapped) == "NETWORK_ERROR"
    assert _login_error_code(RuntimeError("x")) == "ERROR"


def test_password_stdin_reads_one_line(monkeypatch) -> None:
    monkeypatch.setattr("sys.stdin", io.StringIO("s3cret pass\n"))
    assert _read_password_stdin() == "s3cret pass"


def test_password_stdin_refuses_tty(monkeypatch) -> None:
    class _Tty(io.StringIO):
        def isatty(self) -> bool:  # noqa: D401 - tiny test double
            return True

    monkeypatch.setattr("sys.stdin", _Tty("never-read\n"))
    assert _read_password_stdin() == ""


# ---------------------------------------------------------------------------
# AylaClient must survive a bracketed IPv6 NO_PROXY entry
# ---------------------------------------------------------------------------
def test_ayla_client_constructs_with_bracketed_ipv6_no_proxy(tmp_path, monkeypatch) -> None:
    from ayla_cli.api.client import AylaClient

    monkeypatch.setenv("no_proxy", "localhost,127.0.0.1,[::1]")
    client = AylaClient("https://from-env.example", token_path=tmp_path / "session.json")
    try:
        assert client.base_url == "https://from-env.example"
        assert client.api_base == "https://from-env.example/api/v1"
    finally:
        client.close()


def test_login_stdin_requires_username(capsys) -> None:
    rc = _cmd_login_stdin(None, "   ")
    assert rc == 2
    err = capsys.readouterr().err.strip()
    payload = json.loads(err)
    assert payload["code"] == "MISSING_USERNAME"


# ---------------------------------------------------------------------------
# Runner: reconnect emits resume before replayed events
# ---------------------------------------------------------------------------
class _ScriptSocket:
    def __init__(self) -> None:
        self.state = "offline"
        self.subscribed: list[str] = []
        self.resumed: list[tuple[str, int]] = []
        self.closed = False
        self.on_event = None

    def connect(self, wait: bool = False, timeout: float = 5.0) -> bool:
        self.state = "online"
        return True

    def subscribe(self, ids) -> bool:
        self.subscribed = [str(item) for item in ids]
        return True

    def resume(self, conversation_id, last_message_seq: int = 0) -> bool:
        self.resumed.append((str(conversation_id), int(last_message_seq)))
        return True

    def close(self) -> None:
        self.closed = True
        self.state = "offline"

    def emit(self, frame: dict) -> None:
        assert self.on_event is not None
        self.on_event(frame)


class _ScriptClient:
    base_url = "https://ayla.example"
    is_authenticated = True
    access_token = "token"

    def ensure_access_token(self) -> None:
        return None

    def list_conversations(self, type=None):
        if type == "group":
            return [{"id": "g1", "type": "group"}]
        return [{"id": "c1", "type": "private"}]


def _wait_until(predicate, timeout: float = 3.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(0.01)
    raise AssertionError("condition not met before timeout")


def test_runner_reconnect_emits_resume_before_new_events() -> None:
    sockets: list[_ScriptSocket] = []

    def factory(base_url, token, on_event, on_state):
        sock = _ScriptSocket()
        sock.on_event = on_event
        sockets.append(sock)
        return sock

    stdout = io.StringIO()
    stderr = io.StringIO()
    runner = WatchRunner(
        _ScriptClient(),
        stdout=stdout,
        stderr=stderr,
        poll_interval=0.01,
        backoff=(0.01,),
        socket_factory=factory,
    )
    thread = threading.Thread(target=runner.run, daemon=True)
    thread.start()
    try:
        _wait_until(lambda: len(sockets) == 1 and sockets[0].subscribed)
        assert sockets[0].subscribed == ["c1", "g1"]
        sockets[0].emit(MESSAGE_FRAME)

        sockets[0].state = "offline"
        _wait_until(lambda: len(sockets) == 2 and sockets[1].subscribed)
        # Reconnect must announce the last seen seq, and resume each conversation.
        _wait_until(lambda: "resume" in stdout.getvalue())
        sockets[1].emit(
            {
                "type": "message.new",
                "data": {
                    "conversation_id": "g1",
                    "message_id": "m10",
                    "sender_id": "u2",
                    "content": "续传",
                    "seq": 10,
                    "ts": "2026-12-04T14:33:00+08:00",
                },
            }
        )
        _wait_until(lambda: "m10" in stdout.getvalue())
    finally:
        runner.stop()
        thread.join(3.0)

    lines = [json.loads(row) for row in stdout.getvalue().splitlines() if row.strip()]
    types = [row["type"] for row in lines]
    assert types[0] == "message"
    assert types[1] == "resume"
    assert lines[1]["lastSeq"] == 9
    assert {"c1": 0, "g1": 9}.items() <= dict(sockets[1].resumed).items()
    assert all(row["type"] in {"message", "notice", "resume"} for row in lines)
    # Nothing but NDJSON reaches stdout.
    for row in stdout.getvalue().splitlines():
        json.loads(row)


# ---------------------------------------------------------------------------
# Runner: stdin ack frames are drained and do not interrupt event output
# ---------------------------------------------------------------------------
class _BlockingStdin:
    def __init__(self) -> None:
        self._queue: "queue.Queue[str | None]" = queue.Queue()

    def write_line(self, line: str) -> None:
        self._queue.put(line + "\n")

    def close(self) -> None:
        self._queue.put(None)

    def readline(self) -> str:
        item = self._queue.get()
        return "" if item is None else item

    def isatty(self) -> bool:
        return False


def test_runner_consumes_ack_lines_without_interrupting_output() -> None:
    sockets: list[_ScriptSocket] = []

    def factory(base_url, token, on_event, on_state):
        sock = _ScriptSocket()
        sock.on_event = on_event
        sockets.append(sock)
        return sock

    stdin = _BlockingStdin()
    stdout = io.StringIO()
    stderr = io.StringIO()
    runner = WatchRunner(
        _ScriptClient(),
        stdin=stdin,
        stdout=stdout,
        stderr=stderr,
        poll_interval=0.01,
        backoff=(0.01,),
        socket_factory=factory,
    )
    thread = threading.Thread(target=runner.run, daemon=True)
    thread.start()
    try:
        _wait_until(lambda: len(sockets) == 1 and sockets[0].subscribed)
        # A valid ack, an unknown type and a malformed line are all consumed.
        stdin.write_line('{"type":"ack","eventId":"m9"}')
        stdin.write_line('{"type":"something-else","eventId":"x"}')
        stdin.write_line("not json")
        _wait_until(lambda: runner.last_ack_event_id == "m9")
        # Event output continues while the stdin reader keeps draining.
        sockets[0].emit(MESSAGE_FRAME)
        _wait_until(lambda: "m9" in stdout.getvalue())
    finally:
        stdin.close()
        runner.stop()
        thread.join(3.0)

    lines = [json.loads(row) for row in stdout.getvalue().splitlines() if row.strip()]
    assert [row["type"] for row in lines] == ["message"]
    assert lines[0]["messageId"] == "m9"
