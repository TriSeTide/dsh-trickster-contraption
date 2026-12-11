"""Headless NDJSON event stream behind `ayla watch --json`.

The watch command is an **event source**, not a renderer: it owns no pages and
never advances unread state.  It reuses the existing socket client
(ayla_cli.api.ws.ChatWsClient) and the Phase 2 normaliser
(ayla_cli.api.ws.normalize_event) and only converts normalised frames into the
three wire shapes consumed by the DSH plugin:

    {"type":"message", ...}
    {"type":"notice",  ...}
    {"type":"resume", "lastSeq": N}

stdout carries one compact JSON object per line and nothing else.  Every log
line goes to stderr through the standard logging module.  The socket clients
themselves never print, so stdout stays machine-readable even while the
connection is flapping.

While the stream is open it also drains stdin: the DSH plugin writes one JSON
object per line there (notably `{"type":"ack","eventId":"..."}`), and an unread
pipe would eventually block the plugin.  Acks are recorded for diagnostics
only; unknown lines are ignored and resume still follows `lastSeq`.

Reconnection: each attempt builds a fresh one-shot ChatWsClient (the class is
not reimplemented) behind an exponential backoff loop.  After a connection that
followed at least one earlier online period succeeds again, a `resume` event
is emitted *before* any event replayed by the new socket, then per-conversation
resume frames ask the backend to continue from the last seen sequence.

This module has no import-time side effects so tests can import the parsers in
isolation.
"""
from __future__ import annotations

import json
import logging
import threading
import time
from datetime import datetime, timezone
from typing import Any, Callable, TextIO

from ..api.ws import ChatWsClient, normalize_event

logger = logging.getLogger("ayla_cli.runtime.watch")

# A small, explicit backoff ladder.  The runner treats the last value as the cap.
DEFAULT_BACKOFF: tuple[float, ...] = (0.5, 1.0, 2.0, 5.0, 10.0)

_NOTICE_TITLES: dict[str, str] = {
    "friend.request.new": "好友申请",
    "friend.request.resolved": "好友申请已处理",
    "group.request.new": "入群申请",
    "group.request.resolved": "入群申请已处理",
    "group.invite.new": "群邀请",
    "group.invite.resolved": "群邀请已处理",
    "join.request.new": "入群申请",
    "join.request.resolved": "入群申请已处理",
}


# ---------------------------------------------------------------------------
# Small value helpers
# ---------------------------------------------------------------------------
def _as_text(value: Any) -> str:
    if value is None:
        return ""
    return str(value)


def _first(*values: Any) -> str:
    """Return the first non-empty value rendered as text."""
    for value in values:
        if value is None:
            continue
        text = str(value)
        if text:
            return text
    return ""


def _now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def _iso(value: Any) -> str:
    """Best-effort ISO-8601 rendering; never returns an empty string."""
    if value is None or value == "":
        return _now_iso()
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        seconds = float(value)
        if seconds > 1e11:  # milliseconds since epoch
            seconds /= 1000.0
        try:
            return datetime.fromtimestamp(seconds, tz=timezone.utc).astimezone().isoformat(
                timespec="seconds"
            )
        except (OverflowError, OSError, ValueError):
            return _now_iso()
    text = str(value).strip()
    return text or _now_iso()


def _as_dict(value: Any) -> dict[str, Any]:
    return dict(value) if isinstance(value, dict) else {}


def _add_id(target: list[str], value: Any) -> None:
    if value is None:
        return
    text = str(value)
    if text and text not in target:
        target.append(text)


def _media_ids(value: Any, target: list[str]) -> None:
    """Collect media ids from a single descriptor, a list, or a bare id."""
    if value is None:
        return
    if isinstance(value, (list, tuple)):
        for item in value:
            _media_ids(item, target)
        return
    if isinstance(value, dict):
        _add_id(target, value.get("media_id") or value.get("id"))
        return
    _add_id(target, value)


def _image_media_ids(message: dict[str, Any], data: dict[str, Any]) -> list[str]:
    """Return deduplicated media ids carried by one message frame.

    The backend may put the id directly on the message, on the flattened
    payload, or inside a media descriptor (sometimes a list for mixed
    messages).  All of them are gathered in first-seen order.
    """
    ids: list[str] = []
    for key in ("image_media_ids", "imageMediaIds"):
        _media_ids(data.get(key), ids)
    _media_ids(data.get("media_id"), ids)
    _media_ids(message.get("media_id"), ids)
    _media_ids(data.get("media"), ids)
    _media_ids(message.get("media"), ids)
    # Multi-part payloads keep per-segment descriptors.
    for segment in data.get("segments") or []:
        if isinstance(segment, dict):
            _media_ids(segment.get("media") or segment.get("media_id"), ids)
    return ids


def _conversation_type(
    normalized: dict[str, Any],
    conversation_id: str,
    conv_types: dict[str, str] | None,
) -> str:
    """Resolve private/group without inventing a type when evidence exists."""
    for value in (
        normalized.get("conversation_type"),
        _as_dict(normalized.get("data")).get("conversation_type"),
        _as_dict(normalized.get("data")).get("conv_type"),
    ):
        text = _as_text(value).strip().lower()
        if text in ("group", "private"):
            return text
    if conv_types and conversation_id in conv_types:
        mapped = _as_text(conv_types.get(conversation_id)).strip().lower()
        if mapped in ("group", "private"):
            return mapped
    # group_id/group fields are hard evidence of a group conversation.
    data = _as_dict(normalized.get("data"))
    if data.get("group_id") is not None or data.get("subgroup_id") is not None:
        return "group"
    # The plugin contract only admits these two values; fall back to private
    # because most one-to-one conversations omit an explicit type.
    return "private"


# ---------------------------------------------------------------------------
# Event builders (pure, unit-testable)
# ---------------------------------------------------------------------------
def message_event(
    normalized: dict[str, Any],
    conv_types: dict[str, str] | None = None,
) -> dict[str, Any] | None:
    """Convert a normalised `chat.message.created` frame into a message event.

    Returns None for non-message frames and for frames without the two ids the
    plugin needs to dedupe and route (messageId / conversationId).
    """
    if _as_text(normalized.get("kind")) != "chat.message.created":
        return None
    message = _as_dict(normalized.get("message"))
    data = _as_dict(normalized.get("data"))
    message_id = _first(
        message.get("id"), data.get("message_id"), data.get("id")
    )
    conversation_id = _first(
        normalized.get("conversation_id"),
        message.get("conversation_id"),
        data.get("conversation_id"),
    )
    if not message_id or not conversation_id:
        return None
    sender_id = _first(message.get("sender_id"), data.get("sender_id"))
    sender_name = _first(
        data.get("sender_name"),
        data.get("senderName"),
        data.get("sender_nickname"),
        data.get("nickname"),
        data.get("user_name"),
        message.get("sender_name"),
        message.get("sender_nickname"),
    )
    if not sender_name:
        sender_name = sender_id
    text = message.get("content")
    if text is None:
        text = data.get("content")
    return {
        "type": "message",
        "conversationType": _conversation_type(
            normalized, conversation_id, conv_types
        ),
        "conversationId": conversation_id,
        "messageId": message_id,
        "senderId": sender_id,
        "senderName": sender_name,
        "sentAt": _iso(
            _first(message.get("created_at"), data.get("ts"), data.get("created_at"))
        ),
        "text": _as_text(text),
        "imageMediaIds": _image_media_ids(message, data),
    }


def _notice_title(raw_type: str, data: dict[str, Any]) -> str:
    explicit = _first(
        data.get("title"),
        data.get("message"),
        data.get("content"),
        data.get("text"),
        data.get("conversation_title"),
    )
    if explicit:
        return explicit
    return _NOTICE_TITLES.get(raw_type, "通知")


def notice_event(normalized: dict[str, Any]) -> dict[str, Any] | None:
    """Convert a normalised `chat.notification` frame into a notice event."""
    if _as_text(normalized.get("kind")) != "chat.notification":
        return None
    data = _as_dict(normalized.get("data"))
    raw_type = _first(normalized.get("raw_type"), data.get("notice_type"))
    if not raw_type:
        raw_type = "notification"
    notice_id = _first(
        data.get("id"),
        data.get("notification_id"),
        data.get("request_id"),
        data.get("invite_id"),
        data.get("message_id"),
    )
    if not notice_id:
        # Resolved frames often omit an id; keep a stable-ish synthetic one so
        # the plugin can still dedupe within one process lifetime.
        notice_id = ":".join(
            part
            for part in (
                raw_type,
                _first(data.get("from_user_id"), data.get("user_id")),
                _first(data.get("conversation_id"), data.get("group_id")),
                _first(data.get("created_at"), data.get("ts")),
            )
            if part
        ) or raw_type
    event: dict[str, Any] = {
        "type": "notice",
        "noticeType": raw_type,
        "id": notice_id,
        "title": _notice_title(raw_type, data),
        "createdAt": _iso(
            _first(data.get("created_at"), data.get("ts"), data.get("createdAt"))
        ),
    }
    from_user_id = _first(
        data.get("from_user_id"),
        data.get("fromUserId"),
        data.get("requester_id"),
        data.get("applicant_id"),
        data.get("inviter_id"),
        data.get("sender_id"),
        data.get("user_id"),
    )
    # An accept/reject resolver may carry the acting user; do not reuse it as
    # the originator when a dedicated from-user field exists.
    if not from_user_id:
        from_user = _as_dict(data.get("from_user"))
        from_user_id = _first(from_user.get("id"))
    conversation_id = _first(
        data.get("conversation_id"),
        data.get("conversationId"),
        data.get("group_id"),
    )
    if not conversation_id:
        conversation = _as_dict(data.get("conversation"))
        conversation_id = _first(conversation.get("id"))
    if from_user_id:
        event["fromUserId"] = from_user_id
    if conversation_id:
        event["conversationId"] = conversation_id
    return event


def resume_event(last_seq: int) -> dict[str, Any]:
    """Build the reconnect marker emitted before replayed events."""
    try:
        seq = int(last_seq)
    except (TypeError, ValueError):
        seq = 0
    return {"type": "resume", "lastSeq": max(0, seq)}


def parse_frame(
    raw: Any,
    conv_types: dict[str, str] | None = None,
) -> dict[str, Any] | None:
    """Parse one raw socket frame (dict / JSON str / bytes) into an event.

    Non-message, non-notification and malformed frames return None.  This is
    the single line-parsing entry point used by the runner and by tests.
    """
    if isinstance(raw, (bytes, bytearray)):
        try:
            raw = raw.decode("utf-8")
        except UnicodeDecodeError:
            return None
    if isinstance(raw, str):
        text = raw.strip()
        if not text:
            return None
        try:
            raw = json.loads(text)
        except (ValueError, TypeError):
            return None
    if not isinstance(raw, dict):
        return None
    normalized = normalize_event(raw)
    event = message_event(normalized, conv_types)
    if event is not None:
        return event
    return notice_event(normalized)


# Backwards-friendly alias; the task calls this "the watch line parser".
parse_line = parse_frame


def encode_event(event: dict[str, Any]) -> str:
    """Serialise one event as a single-line JSON string (no trailing newline)."""
    return json.dumps(event, ensure_ascii=False, separators=(",", ":"))


# ---------------------------------------------------------------------------
# Runner
# ---------------------------------------------------------------------------
SocketFactory = Callable[
    [str, str, Callable[[Any], None], Callable[[Any], None]], Any
]


class WatchRunner:
    """Own the socket lifecycle and write NDJSON events to stdout.

    Parameters
    ----------
    client:
        An authenticated AylaClient-like object exposing `base_url`,
        `ensure_access_token` and `list_conversations(type=...)`.
    stdout / stderr:
        Injectable streams for tests.  Defaults to the process streams.
    socket_factory:
        Optional `(base_url, token, on_event, on_state) -> handle` factory used
        instead of constructing ChatWsClient.  Tests use it to drive events
        without a live server.
    """

    def __init__(
        self,
        client: Any,
        *,
        stdout: TextIO | None = None,
        stderr: TextIO | None = None,
        stdin: TextIO | None = None,
        backoff: tuple[float, ...] = DEFAULT_BACKOFF,
        poll_interval: float = 0.2,
        socket_factory: SocketFactory | None = None,
    ) -> None:
        import sys

        self.client = client
        self._stdout = stdout if stdout is not None else sys.stdout
        self._stderr = stderr if stderr is not None else sys.stderr
        self._stdin = stdin if stdin is not None else sys.stdin
        self._backoff = backoff or (1.0,)
        self._poll_interval = max(0.01, float(poll_interval))
        self._socket_factory = socket_factory
        self._stop = threading.Event()
        self._write_lock = threading.Lock()
        self._state_lock = threading.Lock()
        self._conv_types: dict[str, str] = {}
        self._last_seqs: dict[str, int] = {}
        self._last_seq = 0
        self._last_ack_event_id: str | None = None
        self._ever_online = False
        self._ready = False
        self._pending: list[dict[str, Any]] = []
        self._socket: Any = None

    # -- stdout ------------------------------------------------------------
    def _write_line(self, text: str) -> None:
        with self._write_lock:
            try:
                self._stdout.write(text)
                self._stdout.write("\n")
                self._stdout.flush()
            except (BrokenPipeError, ValueError):
                self._stop.set()
            except Exception:
                logger.debug("watch stdout write failed", exc_info=True)
                self._stop.set()

    def _emit(self, event: dict[str, Any]) -> None:
        with self._state_lock:
            if not self._ready:
                self._pending.append(event)
                return
        self._write_line(encode_event(event))

    def _open_gate(self, resume: dict[str, Any] | None) -> None:
        """Emit the resume marker (if any), then flush events buffered while
        the connection was being established.

        Everything happens while holding the state lock, so a frame arriving
        on the new socket cannot slip ahead of the resume marker.
        """
        with self._state_lock:
            if resume is not None:
                self._write_line(encode_event(resume))
            pending = self._pending
            self._pending = []
            for event in pending:
                self._write_line(encode_event(event))
            self._ready = True

    # -- stdin ack consumer ------------------------------------------------
    @property
    def last_ack_event_id(self) -> str | None:
        """Most recent `{"type":"ack","eventId":...}` seen on stdin."""
        with self._state_lock:
            return self._last_ack_event_id

    def _start_stdin_reader(self) -> threading.Thread | None:
        """Consume plugin ack frames from stdin without blocking the stream.

        The DSH plugin writes one JSON object per line to the watch subprocess
        stdin and stops if the pipe backs up, so the reader must always drain
        it.  Unknown or malformed lines are ignored; acks only update a
        diagnostic field and never alter resume semantics.
        """
        stream = self._stdin
        if stream is None:
            return None
        isatty = getattr(stream, "isatty", None)
        if callable(isatty):
            try:
                if isatty():
                    return None
            except Exception:
                pass
        thread = threading.Thread(
            target=self._stdin_loop,
            args=(stream,),
            name="ayla-watch-stdin",
            daemon=True,
        )
        thread.start()
        return thread

    def _stdin_loop(self, stream: TextIO) -> None:
        while not self._stop.is_set():
            try:
                raw = stream.readline()
            except (OSError, ValueError):
                return
            except Exception:
                logger.debug("watch stdin read failed", exc_info=True)
                return
            if raw == "" or raw is None:
                return
            if isinstance(raw, (bytes, bytearray)):
                try:
                    raw = raw.decode("utf-8")
                except UnicodeDecodeError:
                    continue
            text = str(raw).strip()
            if not text:
                continue
            try:
                frame = json.loads(text)
            except (ValueError, TypeError):
                logger.debug("watch stdin ignored non-JSON line")
                continue
            if not isinstance(frame, dict):
                continue
            if _as_text(frame.get("type")).strip().lower() != "ack":
                logger.debug("watch stdin ignored frame type=%s", frame.get("type"))
                continue
            event_id = _first(frame.get("eventId"), frame.get("event_id"), frame.get("id"))
            if not event_id:
                continue
            with self._state_lock:
                self._last_ack_event_id = event_id
            logger.debug("watch ack received: %s", event_id)

    # -- socket callbacks --------------------------------------------------
    def _handle_frame(self, raw: Any) -> None:
        try:
            # Normalise exactly once: parse_frame() would normalise again and
            # an already-normalised dict is not a wire frame.
            normalized = normalize_event(raw)
            kind = _as_text(normalized.get("kind"))
            if kind == "chat.message.created":
                self._remember_sequence(normalized)
            event = message_event(normalized, self._conv_types)
            if event is None:
                event = notice_event(normalized)
        except Exception:
            logger.debug("watch frame dropped", exc_info=True)
            return
        if event is not None:
            self._emit(event)

    def _handle_state(self, state: Any) -> None:
        # The main loop polls handle.state; this hook exists so a future
        # socket can wake it without changing the loop.
        logger.debug("watch socket state: %s", state)

    def _remember_sequence(self, normalized: dict[str, Any]) -> None:
        message = _as_dict(normalized.get("message"))
        data = _as_dict(normalized.get("data"))
        seq = message.get("seq", data.get("seq"))
        if seq is None:
            return
        try:
            value = int(seq)
        except (TypeError, ValueError):
            return
        conversation_id = _first(
            normalized.get("conversation_id"),
            message.get("conversation_id"),
            data.get("conversation_id"),
        )
        with self._state_lock:
            if conversation_id:
                self._last_seqs[conversation_id] = max(
                    value, self._last_seqs.get(conversation_id, 0)
                )
            if value > self._last_seq:
                self._last_seq = value

    # -- connection setup --------------------------------------------------
    def _refresh_conversations(self) -> list[str]:
        for kind in ("group", "private"):
            try:
                rows = self.client.list_conversations(type=kind)
            except Exception:
                logger.debug("watch conversation priming failed: %s", kind, exc_info=True)
                continue
            for row in rows or []:
                if not isinstance(row, dict):
                    continue
                conversation_id = _first(
                    row.get("id"), row.get("conversation_id"), row.get("conv_id")
                )
                if conversation_id:
                    self._conv_types.setdefault(conversation_id, kind)
        return sorted(self._conv_types)

    def _after_connected(self, socket: Any) -> None:
        ids = self._refresh_conversations()
        if ids and hasattr(socket, "subscribe"):
            try:
                socket.subscribe(ids)
            except Exception:
                logger.debug("watch subscribe failed", exc_info=True)
        resume: dict[str, Any] | None = None
        if self._ever_online:
            if ids and hasattr(socket, "resume"):
                for conversation_id in ids:
                    try:
                        socket.resume(
                            conversation_id,
                            int(self._last_seqs.get(conversation_id, 0)),
                        )
                    except Exception:
                        logger.debug(
                            "watch resume failed: %s", conversation_id, exc_info=True
                        )
            resume = resume_event(self._last_seq)
        self._open_gate(resume)
        self._ever_online = True
        if resume is not None:
            logger.info("watch reconnected; resumed at seq %s", self._last_seq)

    def _build_socket(self, base_url: str, token: str) -> Any:
        if self._socket_factory is not None:
            return self._socket_factory(
                base_url, token, self._handle_frame, self._handle_state
            )
        return ChatWsClient(
            base_url,
            token,
            on_event=self._handle_frame,
            on_state=self._handle_state,
            reconnect=False,
        )

    # -- main loop ---------------------------------------------------------
    def run(self) -> int:
        base_url = _as_text(getattr(self.client, "base_url", ""))
        if not getattr(self.client, "is_authenticated", False):
            print(
                encode_event(
                    {
                        "code": "UNAUTHORIZED",
                        "message": "未登录：请先运行 ayla login",
                    }
                ),
                file=self._stderr,
            )
            return 2
        if not base_url:
            print(
                encode_event({"code": "NO_BASE_URL", "message": "未配置服务器地址"}),
                file=self._stderr,
            )
            return 2

        stdin_thread = self._start_stdin_reader()
        attempt = 0
        drop_count = 0
        try:
            while not self._stop.is_set():
                ensure = getattr(self.client, "ensure_access_token", None)
                if callable(ensure):
                    try:
                        ensure()
                    except Exception:
                        logger.debug("watch token refresh failed", exc_info=True)
                token = _as_text(getattr(self.client, "access_token", ""))
                if not token:
                    print(
                        encode_event(
                            {
                                "code": "UNAUTHORIZED",
                                "message": "登录已失效：请重新运行 ayla login",
                            }
                        ),
                        file=self._stderr,
                    )
                    return 2

                with self._state_lock:
                    self._ready = False
                    self._pending = []
                socket = None
                connected = False
                try:
                    socket = self._build_socket(base_url, token)
                    self._socket = socket
                    connected = bool(socket.connect(wait=True, timeout=10.0))
                except Exception as exc:
                    logger.warning("watch connect failed: %s", exc)

                if not connected:
                    if socket is not None:
                        self._close_socket(socket)
                    delay = self._backoff[min(attempt, len(self._backoff) - 1)]
                    attempt += 1
                    logger.info(
                        "watch connect failed; retrying in %.1fs (attempt %d)",
                        delay,
                        attempt,
                    )
                    self._stop.wait(delay)
                    continue

                attempt = 0
                try:
                    self._after_connected(socket)
                except Exception:
                    logger.warning("watch post-connect setup failed", exc_info=True)
                    self._open_gate(None)

                online_since = time.monotonic()
                while not self._stop.is_set():
                    state = _as_text(getattr(socket, "state", "offline"))
                    if state != "online":
                        break
                    self._stop.wait(self._poll_interval)

                self._close_socket(socket)
                self._socket = None
                if self._stop.is_set():
                    break
                # A long-lived connection that finally drops should reconnect
                # promptly; rapid flapping should escalate the delay.
                if time.monotonic() - online_since >= 30.0:
                    drop_count = 0
                else:
                    drop_count += 1
                delay = self._backoff[min(drop_count, len(self._backoff) - 1)]
                logger.info("watch disconnected; reconnecting in %.1fs", delay)
                self._stop.wait(delay)
            return 0
        except KeyboardInterrupt:  # pragma: no cover - exercised interactively
            return 0
        finally:
            self._stop.set()
            socket = self._socket
            if socket is not None:
                self._close_socket(socket)
                self._socket = None
            if stdin_thread is not None and stdin_thread.is_alive():
                stdin_thread.join(0.2)

    def stop(self) -> None:
        """Ask the run loop to exit at the next poll tick."""
        self._stop.set()

    @staticmethod
    def _close_socket(socket: Any) -> None:
        for name in ("close", "stop"):
            action = getattr(socket, name, None)
            if callable(action):
                try:
                    action()
                except Exception:
                    logger.debug("watch socket close failed", exc_info=True)
                return


def run(client: Any, *, stdout: TextIO | None = None, stderr: TextIO | None = None) -> int:
    """Convenience entry point used by `ayla watch`."""
    return WatchRunner(client, stdout=stdout, stderr=stderr).run()
