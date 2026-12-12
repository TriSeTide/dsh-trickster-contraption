"""Threaded WebSocket clients plus the Phase 2 event normaliser.

The socket clients connect, ping, reconnect, close and hand every decoded JSON
frame to one callback.  They never write to stdout.  normalize_event() turns
the backend wire names (message.new, presence.update, post.created,
favorite.changed, danmaku, voice.state, ...) into the stable chat/presence/
posts/favorites/live/voice envelope consumed by runtime.ws_bridge.

Usage:
    ws = ChatWsClient("http://127.0.0.1:8100", token, on_event=handle)
    ws.connect()
    ws.subscribe(["1", "2"])
    ...
    ws.close()
"""
from __future__ import annotations

import json
import logging
import threading
import time
from typing import Any, Callable
from urllib.parse import quote, urlsplit

logger = logging.getLogger(__name__)

EventCallback = Callable[[dict[str, Any]], None]
StateCallback = Callable[[str], None]


def ws_url(base_url: str, path: str, token: str | None) -> str:
    """Build ws(s)://host/<base-path><path>?token=... from an HTTP base URL.

    A base URL may be mounted under a path (for example
    ``https://example.test/ayla``); WebSocket routes live below that prefix.
    """
    parts = urlsplit(str(base_url))
    scheme = "wss" if parts.scheme == "https" else "ws"
    if not path.startswith("/"):
        path = "/" + path
    prefix = parts.path.rstrip("/")
    url = f"{scheme}://{parts.netloc}{prefix}{path}"
    if token:
        sep = "&" if "?" in url else "?"
        url += f"{sep}token={quote(str(token))}"
    return url


class WsClient:
    """Threaded sync WebSocket client (no stdout output)."""

    def __init__(
        self,
        url: str,
        *,
        on_event: EventCallback | None = None,
        on_state: StateCallback | None = None,
        ping_interval: float = 20.0,
        reconnect: bool = True,
        connector: Callable[[str], Any] | None = None,
        backoff: tuple[float, ...] = (0.5, 1.0, 2.0, 5.0, 10.0),
        name: str = "ayla-ws",
    ) -> None:
        self.url = url
        self.on_event = on_event
        self.on_state = on_state
        self.ping_interval = ping_interval
        self.reconnect = reconnect
        self._connector = connector
        self._backoff = backoff or (1.0,)
        self.name = name
        self._state = "offline"
        self._ws: Any = None
        self._thread: threading.Thread | None = None
        self._pinger: threading.Thread | None = None
        self._stop = threading.Event()
        self._ready = threading.Event()
        self._send_lock = threading.Lock()

    @property
    def state(self) -> str:
        return self._state

    # -- lifecycle ---------------------------------------------------------
    def connect(self, wait: bool = False, timeout: float = 5.0) -> bool:
        """Start the supervisor thread; optionally wait for first connection."""
        if self._thread and self._thread.is_alive():
            return self._state == "online"
        self._stop.clear()
        self._ready.clear()
        self._set_state("connecting")
        self._thread = threading.Thread(
            target=self._run, name=f"{self.name}-supervisor", daemon=True
        )
        self._thread.start()
        if self.ping_interval and self.ping_interval > 0 and not (
            self._pinger and self._pinger.is_alive()
        ):
            self._pinger = threading.Thread(
                target=self._ping_loop, name=f"{self.name}-ping", daemon=True
            )
            self._pinger.start()
        if wait:
            return self._ready.wait(timeout) and self._state == "online"
        return True

    def close(self, timeout: float = 2.0) -> None:
        self._stop.set()
        ws = self._ws
        if ws is not None:
            try:
                ws.close()
            except Exception:
                pass
        for thread in (self._thread, self._pinger):
            if thread and thread.is_alive() and thread is not threading.current_thread():
                thread.join(timeout)
        self._ws = None
        self._set_state("offline")

    # -- sending -----------------------------------------------------------
    def send_json(self, payload: dict[str, Any]) -> bool:
        with self._send_lock:
            ws = self._ws
            if ws is None:
                return False
            try:
                ws.send(json.dumps(payload, ensure_ascii=False))
                return True
            except Exception:
                return False

    def ping(self) -> bool:
        return self.send_json({"type": "ping", "ts": int(time.time() * 1000)})

    # -- receiving ---------------------------------------------------------
    def handle_message(self, raw: str | bytes) -> None:
        """Decode one frame and invoke on_event; exposed for tests."""
        if isinstance(raw, (bytes, bytearray)):
            try:
                raw = raw.decode("utf-8")
            except UnicodeDecodeError:
                return
        if not isinstance(raw, str):
            return
        try:
            event = json.loads(raw)
        except (ValueError, TypeError):
            return
        if not isinstance(event, dict):
            return
        if self.on_event is not None:
            try:
                self.on_event(event)
            except Exception:
                logger.debug("ws event callback failed", exc_info=True)

    # -- internals ---------------------------------------------------------
    def _open(self) -> Any:
        if self._connector is not None:
            return self._connector(self.url)
        from websockets.sync.client import connect as _connect

        return _connect(self.url, open_timeout=10)

    def _run(self) -> None:
        attempt = 0
        while not self._stop.is_set():
            if attempt > 0:
                self._set_state("connecting")
            try:
                ws = self._open()
            except Exception:
                self._ready.clear()
                self._set_state("offline")
                if not self.reconnect or self._stop.is_set():
                    return
                delay = self._backoff[min(attempt, len(self._backoff) - 1)]
                attempt += 1
                self._stop.wait(delay)
                continue
            self._ws = ws
            attempt = 0
            self._set_state("online")
            self._ready.set()
            try:
                while not self._stop.is_set():
                    raw = ws.recv()
                    if raw is None:
                        break
                    self.handle_message(raw)
            except Exception:
                pass
            finally:
                self._ws = None
                try:
                    ws.close()
                except Exception:
                    pass
            if self._stop.is_set() or not self.reconnect:
                break
            self._set_state("connecting")
            self._stop.wait(self._backoff[0])
        self._set_state("offline")

    def _ping_loop(self) -> None:
        while not self._stop.is_set():
            if self._stop.wait(self.ping_interval):
                return
            if self._ws is not None:
                self.ping()

    def _set_state(self, state: str) -> None:
        changed = state != self._state
        self._state = state
        if changed and self.on_state is not None:
            try:
                self.on_state(state)
            except Exception:
                logger.debug("ws state callback failed", exc_info=True)


class ChatWsClient(WsClient):
    """Chat channel: /ws/chat/?token=... with subscribe/resume helpers."""

    def __init__(
        self,
        base_url: str,
        token: str | None,
        *,
        on_event: EventCallback | None = None,
        **kwargs: Any,
    ) -> None:
        super().__init__(
            ws_url(base_url, "/ws/chat/", token),
            on_event=on_event,
            name="ayla-chat-ws",
            **kwargs,
        )

    def subscribe(self, conversation_ids: list[str | int]) -> bool:
        return self.send_json(
            {
                "type": "subscribe",
                "conversation_ids": [str(cid) for cid in conversation_ids],
            }
        )

    def resume(self, conversation_id: str | int, last_message_seq: int = 0) -> bool:
        return self.send_json(
            {
                "type": "resume",
                "conversation_id": str(conversation_id),
                "last_message_seq": int(last_message_seq),
            }
        )


class PresenceWsClient(WsClient):
    """Presence channel: /ws/presence/?token=..."""

    def __init__(
        self,
        base_url: str,
        token: str | None,
        *,
        on_event: EventCallback | None = None,
        **kwargs: Any,
    ) -> None:
        super().__init__(
            ws_url(base_url, "/ws/presence/", token),
            on_event=on_event,
            name="ayla-presence-ws",
            **kwargs,
        )


# ---------------------------------------------------------------------------
# Normalised WS events
# ---------------------------------------------------------------------------
#
# The backend speaks four channels: chat, presence, voice and live.  Posts,
# favourites and notifications are broadcast on the chat socket.  Pages and
# the runtime should not have to know those wire names.  normalize_event()
# maps every frame to one stable envelope:
#
#   {
#     "domain": "chat" | "presence" | "posts" | "favorites" | "voice" | "live" | "system",
#     "channel": same as domain for chat/presence/voice/live,
#     "kind": "chat.message.created",
#     "raw_type": "message.new",
#     "data": {...flattened payload...},
#     "badges": {...} | None,
#     "message": {...} | None,
#     "conversation_id": str | None,
#     "conversation_type": "group" | "private" | None,
#     "user_id": str | None,
#     "activity": bool,
#   }
#
# The mapping follows the Phase 2 plan: chat message.created/updated/recalled/
# read, typing, conversation.updated, badges; presence online/offline/activity;
# posts created/updated/deleted/viewed/comment.*; favorites changed; live
# status/viewers/danmaku; voice member/room.

_EVENT_KINDS: dict[str, tuple[str, str]] = {
    # chat
    "message.new": ("chat", "chat.message.created"),
    "message.created": ("chat", "chat.message.created"),
    "message_new": ("chat", "chat.message.created"),
    "new_message": ("chat", "chat.message.created"),
    "message": ("chat", "chat.message.created"),
    "message.updated": ("chat", "chat.message.updated"),
    "message.edited": ("chat", "chat.message.updated"),
    "message.recall": ("chat", "chat.message.recalled"),
    "message.recalled": ("chat", "chat.message.recalled"),
    "message.read": ("chat", "chat.message.read"),
    "message.poke": ("chat", "chat.poke"),
    "typing": ("chat", "chat.typing"),
    "chat.subscribed": ("chat", "chat.subscribed"),
    "history.sync": ("chat", "chat.history.sync"),
    "conversation.updated": ("chat", "chat.conversation.updated"),
    "conversation.created": ("chat", "chat.conversation.updated"),
    "group.created": ("chat", "chat.conversation.updated"),
    "group.joined": ("chat", "chat.conversation.updated"),
    "subgroup.created": ("chat", "chat.subgroup.created"),
    "subgroup.updated": ("chat", "chat.subgroup.updated"),
    "subgroup.deleted": ("chat", "chat.subgroup.deleted"),
    "subgroup.read": ("chat", "chat.subgroup.read"),
    "group.request.new": ("chat", "chat.notification"),
    "group.request.resolved": ("chat", "chat.notification"),
    "group.invite.new": ("chat", "chat.notification"),
    "friend.request.new": ("chat", "chat.notification"),
    "friend.request.resolved": ("chat", "chat.notification"),
    "group.member.left": ("chat", "chat.member.left"),
    "badges": ("chat", "chat.badges"),
    "unread": ("chat", "chat.badges"),
    "status": ("chat", "chat.badges"),
    # presence
    "presence.update": ("presence", "presence.updated"),
    "presence.changed": ("presence", "presence.updated"),
    "presence": ("presence", "presence.updated"),
    "presence.offline": ("presence", "presence.updated"),
    "presence.self": ("presence", "presence.self"),
    "presence.online": ("presence", "presence.updated"),
    "presence.offline": ("presence", "presence.updated"),
    "presence.status": ("presence", "presence.status"),
    "presence.activity": ("presence", "presence.activity"),
    "user.updated": ("presence", "presence.profile.updated"),
    "elysia.profile.updated": ("presence", "presence.profile.updated"),
    # posts (broadcast on chat socket)
    "post.created": ("posts", "posts.created"),
    "post.updated": ("posts", "posts.updated"),
    "post.deleted": ("posts", "posts.deleted"),
    "post.viewed": ("posts", "posts.viewed"),
    "comment.created": ("posts", "posts.comment.created"),
    "comment.deleted": ("posts", "posts.comment.deleted"),
    # favourites (broadcast on chat socket)
    "favorite.changed": ("favorites", "favorites.changed"),
    # live
    "danmaku": ("live", "live.danmaku"),
    "viewers": ("live", "live.viewers"),
    "live.danmaku": ("live", "live.danmaku"),
    "live.viewers": ("live", "live.viewers"),
    "live.viewers.changed": ("live", "live.viewers.changed"),
    "live.channel.created": ("live", "live.room.created"),
    "live.channel.updated": ("live", "live.room.updated"),
    "live.channel.deleted": ("live", "live.room.deleted"),
    "live.channel.status.changed": ("live", "live.status.changed"),
    # voice
    "voice.state": ("voice", "voice.member"),
    "voice.chat.message": ("voice", "voice.message"),
    "voice.channel.created": ("voice", "voice.room.created"),
    "voice.channel.updated": ("voice", "voice.room.updated"),
    "voice.channel.deleted": ("voice", "voice.room.deleted"),
    "voice.channel.member_count_changed": ("voice", "voice.room.member_count"),
    "voice.subscribed": ("voice", "voice.subscribed"),
    # transport
    "pong": ("system", "system.pong"),
    "error": ("system", "system.error"),
    "connection": ("system", "system.connection"),
}

_BADGE_KEYS = (
    "private_unread",
    "group_unread",
    "mention_unread",
    "post_unread",
    "post_unread_count",
    "requests",
    "friend_requests",
    "group_invites",
    "join_requests_pending",
    "media",
)


def _event_type(event: Any) -> str:
    if not isinstance(event, dict):
        return ""
    raw = event.get("type") or event.get("event") or event.get("kind") or ""
    return str(raw).strip().lower()


def _flatten_event(event: dict[str, Any]) -> dict[str, Any]:
    """Return one payload dict, flattening data while retaining siblings."""
    raw = {key: value for key, value in event.items() if key not in ("type", "event", "kind")}
    data = raw.pop("data", None)
    if isinstance(data, dict):
        payload = dict(data)
        for key, value in raw.items():
            payload.setdefault(key, value)
        return payload
    if data is not None:
        raw.setdefault("data", data)
    return raw


def _conversation_type(payload: dict[str, Any], raw_type: str) -> str | None:
    for key in ("conversation_type", "conv_type"):
        value = str(payload.get(key) or "").strip().lower()
        if value in ("group", "private"):
            return value
    conversation = payload.get("conversation")
    if isinstance(conversation, dict):
        value = str(conversation.get("type") or "").strip().lower()
        if value in ("group", "private"):
            return value
    if raw_type in ("group.created", "group.joined"):
        return "group"
    return None


def _message_from_payload(payload: dict[str, Any], raw_type: str) -> dict[str, Any] | None:
    message_id = payload.get("message_id") or payload.get("id")
    has_message_shape = any(
        key in payload
        for key in ("sender_id", "seq", "content", "segments", "message_id", "reply_to")
    )
    if not has_message_shape and raw_type not in ("message.poke",):
        return None
    media = payload.get("media")
    media_id = payload.get("media_id")
    if isinstance(media, dict):
        media_id = media.get("media_id") or media_id
    elif isinstance(media, str):
        media_id = media
        media = None
    message_type = str(payload.get("message_type") or payload.get("type") or "").strip()
    if raw_type == "message.poke":
        message_type = "poke"
    if not message_type:
        message_type = "text"
    return {
        "id": str(message_id) if message_id is not None else None,
        "conversation_id": (
            str(payload.get("conversation_id"))
            if payload.get("conversation_id") is not None
            else None
        ),
        "sender_id": (
            str(payload.get("sender_id"))
            if payload.get("sender_id") is not None
            else None
        ),
        "type": message_type,
        "content": payload.get("content") or "",
        "media_id": str(media_id) if media_id is not None else None,
        "media": media if isinstance(media, dict) else None,
        "segments": payload.get("segments"),
        "share_payload": payload.get("share_payload"),
        "reply_to": payload.get("reply_to"),
        "reply_to_seq": payload.get("reply_to_seq"),
        "seq": payload.get("seq"),
        "created_at": payload.get("ts") or payload.get("created_at"),
        "subgroup_id": payload.get("subgroup_id"),
        "idempotency_key": payload.get("idempotency_key"),
        "status": payload.get("status"),
        "read_by_me": payload.get("read_by_me"),
    }


def _badges_from_event(event: dict[str, Any], payload: dict[str, Any], raw_type: str) -> dict[str, Any] | None:
    candidates: list[Any] = [event.get("badges"), payload.get("badges")]
    badge = payload.get("badge")
    if isinstance(badge, dict):
        candidates.append(badge)
    for candidate in candidates:
        if isinstance(candidate, dict) and candidate:
            return {str(key): value for key, value in candidate.items()}
    if raw_type in ("badges", "unread", "status"):
        found: dict[str, Any] = {}
        for key in _BADGE_KEYS:
            if key in payload:
                found[key] = payload[key]
        if found:
            return found
    return None


def normalize_event(event: Any, channel: str | None = None) -> dict[str, Any]:
    """Normalise one decoded WS frame (or raw JSON string/bytes).

    Unknown frames are preserved as system.unknown with the original type and
    payload so callers can log or inspect them without crashing.
    """
    if isinstance(event, (bytes, bytearray)):
        try:
            event = event.decode("utf-8")
        except UnicodeDecodeError:
            return _unknown_event("", {}, channel)
    if isinstance(event, str):
        try:
            event = json.loads(event)
        except (ValueError, TypeError):
            return _unknown_event("", {}, channel)
    if not isinstance(event, dict):
        return _unknown_event("", {}, channel)

    raw_type = _event_type(event)
    payload = _flatten_event(event)
    domain, kind = _EVENT_KINDS.get(raw_type, ("", ""))
    if raw_type == "status" and not any(key in payload for key in _BADGE_KEYS):
        if "connection" in payload or payload.get("status") in ("online", "connecting", "offline"):
            domain, kind = "system", "system.connection"
    if not domain:
        if raw_type.startswith("post.") or raw_type.startswith("comment."):
            domain = "posts"
            kind = "posts." + raw_type.split(".", 1)[1]
        elif raw_type.startswith("favorite."):
            domain, kind = "favorites", raw_type
        elif raw_type.startswith("live."):
            domain, kind = "live", raw_type
        elif raw_type.startswith("voice."):
            domain, kind = "voice", raw_type
        elif raw_type.startswith(("presence.", "user.", "elysia.")):
            domain, kind = "presence", raw_type
        elif raw_type.startswith(("subgroup.", "group.", "friend.")):
            domain, kind = "chat", raw_type
        elif not raw_type and isinstance(event.get("badges"), dict):
            domain, kind = "chat", "chat.badges"
        else:
            return _unknown_event(raw_type, payload, channel)

    conversation_type = _conversation_type(payload, raw_type)
    conversation_id = payload.get("conversation_id")
    if conversation_id is None:
        conversation = payload.get("conversation")
        if isinstance(conversation, dict):
            conversation_id = conversation.get("id")
    user_id = payload.get("user_id")

    message = None
    if kind in (
        "chat.message.created",
        "chat.message.updated",
        "chat.message.recalled",
        "chat.message.read",
        "chat.poke",
    ):
        message = _message_from_payload(payload, raw_type)
    badges = _badges_from_event(event, payload, raw_type)
    if badges is not None and "post_unread_count" in badges and "post_unread" not in badges:
        badges["post_unread"] = badges["post_unread_count"]

    return {
        "domain": domain,
        "channel": channel or domain,
        "kind": kind,
        "raw_type": raw_type,
        "data": payload,
        "badges": badges,
        "message": message,
        "conversation_id": str(conversation_id) if conversation_id is not None else None,
        "conversation_type": conversation_type,
        "user_id": str(user_id) if user_id is not None else None,
        "activity": kind not in ("system.pong", "system.error", "system.unknown"),
    }


def _unknown_event(raw_type: str, payload: dict[str, Any], channel: str | None) -> dict[str, Any]:
    return {
        "domain": "system",
        "channel": channel or "chat",
        "kind": "system.unknown",
        "raw_type": raw_type,
        "data": payload,
        "badges": None,
        "message": None,
        "conversation_id": None,
        "conversation_type": None,
        "user_id": None,
        "activity": False,
    }


class LiveWsClient(WsClient):
    """Live danmaku/viewer channel: /ws/live/<channel_id>/?token=..."""

    def __init__(
        self,
        base_url: str,
        token: str | None,
        channel_id: str | int,
        *,
        on_event: EventCallback | None = None,
        **kwargs: Any,
    ) -> None:
        self.channel_id = str(channel_id)
        super().__init__(
            ws_url(base_url, f"/ws/live/{self.channel_id}/", token),
            on_event=on_event,
            name="ayla-live-ws",
            **kwargs,
        )


class VoiceWsClient(WsClient):
    """Voice channel socket: /ws/voice/?token=... with subscribe helpers."""

    def __init__(
        self,
        base_url: str,
        token: str | None,
        *,
        on_event: EventCallback | None = None,
        **kwargs: Any,
    ) -> None:
        super().__init__(
            ws_url(base_url, "/ws/voice/", token),
            on_event=on_event,
            name="ayla-voice-ws",
            **kwargs,
        )
        self._subscribed: set[str] = set()

    def subscribe(self, channel_ids: list[str | int]) -> bool:
        ids = [str(cid) for cid in channel_ids]
        self._subscribed.update(ids)
        return self.send_json({"type": "subscribe", "channel_ids": ids})

    def unsubscribe(self, channel_id: str | int) -> None:
        self._subscribed.discard(str(channel_id))


# Compatibility aliases: different agents may import any of these names.
ChatWSClient = ChatWsClient
PresenceWSClient = PresenceWsClient
LiveWSClient = LiveWsClient
VoiceWSClient = VoiceWsClient
AylaWebSocket = WsClient
