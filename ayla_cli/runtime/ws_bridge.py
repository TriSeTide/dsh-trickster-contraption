"""WS hot-update bridge for the persistent Ayla runtime.

The backend socket clients (api/ws.py) are deliberately dumb: they decode JSON
and call one callback.  This module owns the Phase 2 semantics: normalising
frames from chat/presence/posts/favourites/live/voice into one stable event
shape, applying those events to the Runtime's in-memory Page / badges / status,
and notifying the human REPL so a full-screen redraw can happen.

Design constraints (from the Phase 2 plan):
- never write to stdout, stderr or the terminal;
- WS only updates memory; it must not issue commands or print pages;
- the current page is updated in place; list pages are not pre-cleared;
- a change callback is offered so the full-screen REPL can repaint.  The REPL
  is responsible for merging rapid changes into a single 200 ms repaint; this
  module emits one notification per applied event and never blocks on output.

Runtime integration (runtime-pages owns runtime.py):
    from ayla_cli.runtime.ws_bridge import attach, WsBridge
    bridge = attach(runtime, on_change)          # before runtime starts WS
    # or, if you already started WS:
    bridge = WsBridge.attach(runtime, on_change) # re-binds existing handles
    bridge.handle_event(frame)                   # optional direct feed

The bridge accepts any Runtime-like object exposing the existing Phase 1
attributes (_state / _cond / _lock / _change_counter / _clock / page_factory).
It does not require edits to runtime.py.
"""
from __future__ import annotations

import copy
import logging
import threading
from datetime import datetime
from typing import Any, Callable

from ..api.ws import normalize_event as _normalize_event
from ..models import Page
from .commands import status_from_badges

logger = logging.getLogger("ayla_cli.ws_bridge")

ChangeCallback = Callable[[dict[str, Any]], None]


def normalize_event(event: Any, channel: str | None = None) -> dict[str, Any]:
    """Public alias kept in the runtime namespace for callers/tests."""
    return _normalize_event(event, channel)


def _as_text(value: Any) -> str:
    if value is None:
        return ""
    return str(value)


def _as_int(value: Any, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _as_list(value: Any) -> list[Any]:
    return list(value) if isinstance(value, (list, tuple)) else []


def _as_dict(value: Any) -> dict[str, Any]:
    return dict(value) if isinstance(value, dict) else {}


def _status_dict(status: Any) -> dict[str, Any]:
    if status is None:
        return {}
    return {
        "private_unread": int(getattr(status, "private_unread", 0) or 0),
        "group_unread": int(getattr(status, "group_unread", 0) or 0),
        "mention_unread": int(getattr(status, "mention_unread", 0) or 0),
        "post_unread": int(getattr(status, "post_unread", 0) or 0),
        "requests": int(getattr(status, "requests", 0) or 0),
        "connection": _as_text(getattr(status, "connection", "")),
    }


def _invoke(callback: Callable[..., Any] | None, payload: dict[str, Any]) -> None:
    """Call a listener with one payload, tolerating zero-argument callbacks."""
    if callback is None:
        return
    try:
        callback(payload)
        return
    except TypeError:
        # The runtime-pages contract allows 0-arg or 1-arg listeners.
        try:
            callback()
            return
        except Exception:
            logger.debug("ws change listener failed", exc_info=True)
    except Exception:
        logger.debug("ws change listener failed", exc_info=True)


class WsBridge:
    """Apply normalised WS events to a Runtime-like object.

    Parameters
    ----------
    runtime:
        Object with the Phase 1 Runtime surface.  Only in-memory state is
        mutated; network calls are never made from WS callbacks.
    on_change:
        Optional callback invoked after every applied event with a small dict
        describing the change.  Exceptions are swallowed so a bad renderer can
        never kill the socket thread.
    """

    def __init__(self, runtime: Any, on_change: ChangeCallback | None = None) -> None:
        self.runtime = runtime
        self.on_change = on_change
        self._attached = False
        self._original_on_event: Any = None
        self._original_on_status: Any = None
        self._conv_types: dict[str, str] = {}
        self._presence: dict[str, str] = {}
        self._presence_status: dict[str, str] = {}
        self._favorites: dict[str, Any] = {}
        self._me_id: str | None = None
        self._channel_states: dict[str, str] = {}
        self._active_live_channel: str | None = None
        self._active_voice_channel: str | None = None
        self._lock = getattr(runtime, "_lock", None) or threading.RLock()
        self._cond = getattr(runtime, "_cond", None)
        self._registered_on_change = False

    # ------------------------------------------------------------------
    # Installation / teardown
    # ------------------------------------------------------------------
    @classmethod
    def attach(cls, runtime: Any, on_change: ChangeCallback | None = None) -> "WsBridge":
        """Attach to a Runtime-like object and return the bridge."""
        bridge = cls(runtime, on_change=on_change)
        bridge.install()
        return bridge

    def install(self) -> "WsBridge":
        if not self._attached:
            self._original_on_event = getattr(self.runtime, "_on_ws_event", None)
            self._original_on_status = getattr(self.runtime, "_on_ws_status", None)
            try:
                setattr(self.runtime, "_on_ws_event", self.handle_event)
                setattr(self.runtime, "_on_ws_status", self.handle_status)
            except Exception:
                logger.debug("runtime does not accept ws handler binding", exc_info=True)
            self._attached = True
        # Prefer the runtime's own listener fan-out when available so a caller
        # passing both attach(on_change=...) and add_change_listener does not
        # get two callbacks for the same frame.
        if self.on_change is not None and not self._registered_on_change:
            adder = getattr(self.runtime, "add_change_listener", None)
            notifier = getattr(self.runtime, "notify_change", None) or getattr(
                self.runtime, "_notify_change", None
            )
            if callable(adder) and callable(notifier):
                try:
                    adder(self.on_change)
                    self._registered_on_change = True
                except Exception:
                    self._registered_on_change = False
        # If Runtime started sockets before attach(), rebind the live clients.
        for handle in _as_list(getattr(self.runtime, "_ws_handles", None)):
            if hasattr(handle, "on_event"):
                try:
                    handle.on_event = self.handle_event
                except Exception:
                    pass
            if hasattr(handle, "on_state"):
                try:
                    handle.on_state = self.handle_status
                except Exception:
                    pass
        self.sync_from_page()
        return self

    def detach(self) -> None:
        if self._original_on_event is not None:
            try:
                setattr(self.runtime, "_on_ws_event", self._original_on_event)
            except Exception:
                pass
        if self._original_on_status is not None:
            try:
                setattr(self.runtime, "_on_ws_status", self._original_on_status)
            except Exception:
                pass
        self._attached = False

    # ------------------------------------------------------------------
    # Public event entry points
    # ------------------------------------------------------------------
    @staticmethod
    def normalize_event(event: Any, channel: str | None = None) -> dict[str, Any]:
        """Instance-level alias for callers that keep a bridge reference."""
        return normalize_event(event, channel=channel)

    def handle_event(self, event: Any, channel: str | None = None) -> None:
        """Receive one decoded frame (or raw JSON) and apply it quietly."""
        try:
            normalized = normalize_event(event, channel=channel)
            with self._locked():
                change = self._apply_locked(normalized)
        except Exception:
            logger.debug("ws event ignored", exc_info=True)
            return
        if change:
            self._publish(change)

    def handle_status(self, status: Any, channel: str | None = None) -> None:
        """Receive a connection state change from one socket client.

        Sockets are aggregated per channel: a voice/live/presence socket that
        closes must not flip the whole status bar to 离线 while the chat socket
        is still healthy.
        """
        connection = status
        if isinstance(status, dict):
            connection = status.get("connection") or status.get("status")
        connection = _as_text(connection).lower()
        if connection not in ("online", "connecting", "offline"):
            return
        channel = _as_text(channel) or "chat"
        with self._locked():
            state = self._state()
            if state is None:
                return
            self._channel_states[channel] = connection
            values = set(self._channel_states.values())
            if "online" in values:
                connection = "online"
            elif "connecting" in values:
                connection = "connecting"
            else:
                connection = "offline"
            old = _as_text(getattr(state, "connection", "")) or "offline"
            setattr(state, "connection", connection)
            page = getattr(state, "current", None)
            if page is not None:
                self._refresh_status(page)
            self._bump_change_counter()
            change = self._change_payload(
                channel=channel or "presence",
                kind="system.connection",
                page=page,
                changed=["status"],
                extra={"connection": connection, "previous": old},
            )
        if change:
            self._publish(change)

    def sync_from_page(self, page: Page | None = None) -> dict[str, Any] | None:
        """Seed badge/status state from the current page (quiet, no rev bump)."""
        with self._locked():
            state = self._state()
            if state is None:
                return None
            target = page if page is not None else getattr(state, "current", None)
            if target is None:
                return None
            self._remember_conversations(target)
            before = dict(getattr(state, "badges", {}) or {})
            merged = self._merge_page_unread(target, before)
            setattr(state, "badges", merged)
            self._refresh_status(target, merged)
            if merged != before:
                return self._change_payload(
                    channel="chat", kind="chat.badges", page=target, changed=["badges", "status"]
                )
            return None

    # ------------------------------------------------------------------
    # Event application
    # ------------------------------------------------------------------
    def _apply_locked(self, normalized: dict[str, Any]) -> dict[str, Any] | None:
        state = self._state()
        if state is None:
            return None
        page = getattr(state, "current", None)
        badges = dict(getattr(state, "badges", {}) or {})
        before_badges = dict(badges)
        changed: list[str] = []
        kind = _as_text(normalized.get("kind"))
        data = _as_dict(normalized.get("data"))

        if page is not None:
            self._remember_conversations(page)
        cid = normalized.get("conversation_id") or data.get("conversation_id")
        cid = _as_text(cid) or None
        ctype = normalized.get("conversation_type")
        if cid and ctype:
            self._conv_types[cid] = _as_text(ctype)

        # Absolute badge payload always wins.
        incoming_badges = _as_dict(normalized.get("badges"))
        if incoming_badges:
            for key, value in incoming_badges.items():
                if key == "post_unread_count" and "post_unread" not in incoming_badges:
                    badges["post_unread"] = value
                else:
                    badges[key] = value
            changed.append("badges")

        content_changed = False

        if kind == "chat.message.created":
            message = _as_dict(normalized.get("message"))
            content_changed = self._handle_message_created(
                state, page, badges, cid, ctype, message, data, changed
            )
        elif kind in ("chat.message.updated", "chat.message.recalled", "chat.message.read"):
            content_changed = self._handle_message_update(page, kind, data, changed)
        elif kind == "chat.poke":
            content_changed = self._handle_poke(page, cid, normalized, data, changed)
        elif kind == "chat.typing":
            content_changed = self._handle_typing(page, data, changed)
        elif kind == "chat.conversation.updated":
            content_changed = self._handle_conversation_updated(page, data, badges, changed)
        elif kind.startswith("chat.subgroup."):
            content_changed = self._handle_subgroup(page, kind, data, changed)
        elif kind == "chat.badges":
            for key in (
                "private_unread",
                "group_unread",
                "mention_unread",
                "post_unread",
                "post_unread_count",
                "requests",
                "friend_requests",
                "group_invites",
                "join_requests_pending",
            ):
                if key in data:
                    if key == "post_unread_count" and "post_unread" not in data:
                        badges["post_unread"] = data[key]
                    else:
                        badges[key] = data[key]
                    if "badges" not in changed:
                        changed.append("badges")
        elif kind == "chat.notification":
            content_changed = self._handle_notification(state, page, normalized, changed)
        elif kind.startswith("presence."):
            content_changed = self._handle_presence(state, page, normalized, kind, data, changed)
        elif kind.startswith("posts."):
            content_changed = self._handle_posts(state, page, badges, kind, data, changed)
        elif kind == "favorites.changed":
            content_changed = self._handle_favorites(page, data, changed)
        elif kind.startswith("live."):
            content_changed = self._handle_live(page, kind, data, changed)
        elif kind.startswith("voice."):
            content_changed = self._handle_voice(page, kind, data, changed)
        elif kind == "system.connection":
            conn = data.get("connection") or data.get("status")
            if conn in ("online", "connecting", "offline"):
                setattr(state, "connection", conn)
                changed.append("status")
        elif kind in ("system.pong", "system.unknown", "system.error"):
            if kind == "system.error":
                setattr(state, "last_ws_error", _as_text(data.get("detail")))
            return None
        else:
            return None

        # Merge page-derived unread counts without ever pre-clearing.
        if page is not None:
            badges = self._merge_page_unread(page, badges)
        if badges != before_badges:
            setattr(state, "badges", badges)
            if "badges" not in changed:
                changed.append("badges")

        if kind.startswith("presence"):
            changed.append("presence")
        if content_changed and "page" not in changed:
            changed.append("page")
        if not changed:
            return None

        if page is not None:
            page = self._refresh_page(page, content_changed)
            setattr(state, "current", page)
            self._refresh_status(page, badges)
            page.data = dict(page.data or {})
            page.data["badges"] = dict(badges)
            if content_changed or "status" in changed or "badges" in changed:
                self._touch_page(page)
        self._bump_change_counter()
        return self._change_payload(
            channel=normalized.get("channel") or normalized.get("domain"),
            kind=kind,
            page=page,
            changed=changed,
            extra={"route": getattr(page, "route", "") if page is not None else ""},
        )

    # ------------------------------------------------------------------
    # Chat handlers
    # ------------------------------------------------------------------
    def _handle_message_created(
        self,
        state: Any,
        page: Page | None,
        badges: dict[str, Any],
        cid: str | None,
        ctype: str | None,
        message: dict[str, Any],
        data: dict[str, Any],
        changed: list[str],
    ) -> bool:
        if not message:
            message = self._message_from_data(data)
        if not cid:
            cid = _as_text(message.get("conversation_id")) or None
        if not cid:
            return False
        resolved_type = ctype or self._conversation_type(cid)
        if resolved_type:
            self._conv_types[cid] = resolved_type
        is_me = self._is_me(message.get("sender_id"))
        mention = self._mentions_me(data, message)
        active = page is not None and self._is_current_conversation(page, cid)
        content_changed = False

        if page is not None:
            if active:
                self._append_message(page, message, mark_read=not is_me)
                self._set_conv_unread(page, cid, 0, mention=0)
                content_changed = True
            elif not is_me and self._bump_page_conversation(page, cid, resolved_type, mention):
                content_changed = True

        if not is_me and not active:
            if resolved_type == "group":
                badges["group_unread"] = _as_int(badges.get("group_unread")) + 1
                if mention:
                    badges["mention_unread"] = _as_int(badges.get("mention_unread")) + 1
            elif resolved_type == "private":
                badges["private_unread"] = _as_int(badges.get("private_unread")) + 1
            if "badges" not in changed:
                changed.append("badges")
        return content_changed

    def _handle_message_update(self, page: Page | None, kind: str, data: dict[str, Any], changed: list[str]) -> bool:
        if page is None:
            return False
        messages = _as_list((page.data or {}).get("messages"))
        target_id = _as_text(data.get("message_id") or data.get("id"))
        target_seq = data.get("seq")
        hit = False
        for message in messages:
            if not isinstance(message, dict):
                continue
            if target_id and _as_text(message.get("id")) == target_id:
                hit = True
            elif target_seq is not None and _as_int(message.get("seq"), -1) == _as_int(target_seq, -2):
                hit = True
            else:
                continue
            if kind == "chat.message.recalled":
                message["status"] = "recalled"
            elif kind == "chat.message.read":
                user_id = data.get("user_id")
                if user_id is None or self._is_me(user_id):
                    message["read_by_me"] = True
                else:
                    readers = message.setdefault("read_by", [])
                    if isinstance(readers, list) and user_id not in readers:
                        readers.append(user_id)
            else:
                for key in (
                    "content",
                    "type",
                    "segments",
                    "media",
                    "media_id",
                    "reply_to",
                    "reply_to_seq",
                    "status",
                ):
                    if key in data:
                        message[key] = data[key]
            break
        if hit and "page" not in changed:
            changed.append("page")
        return hit

    def _handle_poke(self, page: Page | None, cid: str | None, normalized: dict[str, Any], data: dict[str, Any], changed: list[str]) -> bool:
        if page is None or not cid or not self._is_current_conversation(page, cid):
            # A poke never changes unread counts; it only bumps the list preview.
            return False
        message = _as_dict(normalized.get("message"))
        if not message:
            message = {
                "id": data.get("message_id"),
                "conversation_id": cid,
                "sender_id": data.get("sender_id"),
                "type": "poke",
                "content": data.get("target_user_id") or "",
                "seq": data.get("seq"),
                "created_at": data.get("ts"),
                "subgroup_id": data.get("subgroup_id"),
                "status": "sent",
                "read_by_me": False,
            }
        self._append_message(page, message, mark_read=False)
        if "page" not in changed:
            changed.append("page")
        return True

    def _handle_typing(self, page: Page | None, data: dict[str, Any], changed: list[str]) -> bool:
        if page is None:
            return False
        cid = _as_text(data.get("conversation_id")) or None
        if cid and not self._is_current_conversation(page, cid):
            return False
        page.data = dict(page.data or {})
        typing = dict(page.data.get("typing") or {})
        user_id = _as_text(data.get("user_id")) or "?"
        if data.get("is_typing"):
            typing[user_id] = True
        else:
            typing.pop(user_id, None)
        page.data["typing"] = typing
        if "page" not in changed:
            changed.append("page")
        return True

    def _handle_conversation_updated(self, page: Page | None, data: dict[str, Any], badges: dict[str, Any], changed: list[str]) -> bool:
        if page is None:
            return False
        conversation = _as_dict(data.get("conversation"))
        if not conversation:
            conversation = data
        conv_id = _as_text(conversation.get("id") or conversation.get("conversation_id") or data.get("conversation_id"))
        if not conv_id:
            return False
        ctype = _as_text(conversation.get("type") or data.get("conversation_type")) or self._conversation_type(conv_id)
        if ctype in ("group", "private"):
            self._conv_types[conv_id] = ctype
        updated = False
        for key in ("groups", "conversations"):
            rows = _as_list((page.data or {}).get(key))
            for index, row in enumerate(rows):
                if isinstance(row, dict) and _as_text(row.get("id")) == conv_id:
                    merged = dict(row)
                    merged.update(conversation)
                    rows[index] = merged
                    updated = True
                    break
        conv = _as_dict((page.data or {}).get("conv"))
        if conv and _as_text(conv.get("id")) == conv_id:
            conv.update(conversation)
            page.data["conv"] = conv
            updated = True
        if updated and "page" not in changed:
            changed.append("page")
        return updated

    def _handle_subgroup(self, page: Page | None, kind: str, data: dict[str, Any], changed: list[str]) -> bool:
        if page is None:
            return False
        cid = _as_text(data.get("conversation_id"))
        current_cid = _as_text((page.data or {}).get("conv_id") or (page.data or {}).get("conversation_id"))
        if cid and current_cid and cid != current_cid:
            return False
        subgroups = [dict(row) for row in _as_list((page.data or {}).get("subgroups")) if isinstance(row, dict)]
        sid = _as_text(data.get("subgroup_id") or data.get("id"))
        if kind == "chat.subgroup.deleted":
            subgroups = [row for row in subgroups if _as_text(row.get("id")) != sid]
        else:
            found = False
            for index, row in enumerate(subgroups):
                if _as_text(row.get("id")) == sid:
                    merged = dict(row)
                    merged.update(data)
                    merged["id"] = sid
                    subgroups[index] = merged
                    found = True
                    break
            if not found:
                subgroups.append(
                    {
                        "id": sid,
                        "name": data.get("name") or "未命名子群",
                        "is_default": bool(data.get("is_default")),
                        "unread_count": 0,
                    }
                )
        page.data = dict(page.data or {})
        page.data["subgroups"] = subgroups
        self._sync_payload(page.data, "subgroups", subgroups)
        if "page" not in changed:
            changed.append("page")
        return True

    def _handle_notification(self, state: Any, page: Page | None, normalized: dict[str, Any], changed: list[str]) -> bool:
        notice = {
            "kind": normalized.get("raw_type"),
            "data": dict(normalized.get("data") or {}),
            "created_at": datetime.now().isoformat(timespec="seconds"),
        }
        notices = getattr(state, "notices", None)
        if not isinstance(notices, list):
            notices = []
            setattr(state, "notices", notices)
        notices.append(notice)
        if len(notices) > 100:
            del notices[:-100]
        if page is not None:
            page.data = dict(page.data or {})
            page.data["notices"] = list(notices[-20:])
            if "page" not in changed:
                changed.append("page")
            return True
        return False

    # ------------------------------------------------------------------
    # Presence handlers
    # ------------------------------------------------------------------
    def _handle_presence(self, state: Any, page: Page | None, normalized: dict[str, Any], kind: str, data: dict[str, Any], changed: list[str]) -> bool:
        user_id = _as_text(normalized.get("user_id") or data.get("user_id")) or None
        status = _as_text(data.get("status"))
        if kind == "presence.self":
            if user_id:
                self._me_id = user_id
                setattr(state, "my_id", user_id)
            return False
        if kind == "presence.status":
            if user_id:
                self._presence_status[user_id] = status
            if page is not None:
                page.data = dict(page.data or {})
                statuses = dict(page.data.get("presence_status") or {})
                if user_id:
                    statuses[user_id] = status
                page.data["presence_status"] = statuses
                return True
            return False
        if kind == "presence.activity":
            if page is not None:
                page.data = dict(page.data or {})
                activities = dict(page.data.get("presence_activity") or {})
                activity = data.get("activity") or data.get("type") or data.get("target")
                if user_id:
                    activities[user_id] = activity
                page.data["presence_activity"] = activities
                return True
            return False
        # presence.updated / presence.profile.updated
        if user_id and status in ("online", "offline"):
            self._presence[user_id] = status
            setattr(state, "presence", dict(self._presence))
            # Deliberately do NOT map "my presence" onto the transport
            # connection: a stale server-side presence.offline for this account
            # must not paint the status bar 离线 while the socket is healthy.
            if page is not None:
                page.data = dict(page.data or {})
                presence = dict(page.data.get("presence") or {})
                presence[user_id] = status
                page.data["presence"] = presence
                # Keep the private-chat peer online label in sync.
                conv = _as_dict((page.data or {}).get("conv"))
                peer = _as_dict(conv.get("peer")) if conv else {}
                if peer and _as_text(peer.get("id")) == user_id:
                    peer["online"] = status == "online"
                    conv["peer"] = peer
                    page.data["conv"] = conv
                return True
            return False
        if kind == "presence.profile.updated" and page is not None:
            page.data = dict(page.data or {})
            profiles = dict(page.data.get("profiles") or {})
            if user_id:
                profiles[user_id] = dict(data)
            page.data["profiles"] = profiles
            return True
        return False

    # ------------------------------------------------------------------
    # Posts handlers
    # ------------------------------------------------------------------
    def _handle_posts(self, state: Any, page: Page | None, badges: dict[str, Any], kind: str, data: dict[str, Any], changed: list[str]) -> bool:
        if page is None:
            return False
        page_data = dict(page.data or {})
        posts = [dict(row) for row in _as_list(page_data.get("posts")) if isinstance(row, dict)]
        updated = False
        if kind in ("posts.created", "posts.updated"):
            post = _as_dict(data.get("post"))
            if not post and data.get("id"):
                post = data
            post_id = _as_text(post.get("id") or post.get("post_id"))
            if post_id:
                exists = False
                for index, row in enumerate(posts):
                    if _as_text(row.get("id")) == post_id:
                        merged = dict(row)
                        merged.update(post)
                        posts[index] = merged
                        exists = True
                        updated = True
                        break
                if not exists:
                    posts.insert(0, dict(post))
                    updated = True
                if kind == "posts.created" and not self._is_me(post.get("author_id") or post.get("owner_id")):
                    badges["post_unread"] = _as_int(badges.get("post_unread")) + 1
                    if "badges" not in changed:
                        changed.append("badges")
        elif kind == "posts.deleted":
            post_id = _as_text(data.get("post_id") or data.get("id"))
            before = len(posts)
            posts = [row for row in posts if _as_text(row.get("id")) != post_id]
            updated = len(posts) != before
        elif kind == "posts.viewed":
            post_id = _as_text(data.get("post_id"))
            view_count = data.get("view_count")
            for row in posts:
                if _as_text(row.get("id")) == post_id:
                    if view_count is not None:
                        row["view_count"] = view_count
                    if self._is_me(data.get("viewer_id")):
                        row["is_viewed"] = True
                        badges["post_unread"] = max(0, _as_int(badges.get("post_unread")) - 1)
                        if "badges" not in changed:
                            changed.append("badges")
                    updated = True
                    break
            post = _as_dict(page_data.get("post"))
            if post and _as_text(post.get("id")) == post_id:
                if view_count is not None:
                    post["view_count"] = view_count
                page_data["post"] = post
                updated = True
        elif kind.startswith("posts.comment."):
            post_id = _as_text(data.get("post_id"))
            comments = [dict(row) for row in _as_list(page_data.get("comments")) if isinstance(row, dict)]
            count = data.get("comment_count")
            if kind == "posts.comment.created":
                comment = _as_dict(data.get("comment"))
                cid = _as_text(comment.get("id"))
                if cid and all(_as_text(row.get("id")) != cid for row in comments):
                    comments.append(comment)
                    updated = True
            elif kind == "posts.comment.deleted":
                cid = _as_text(data.get("comment_id"))
                before = len(comments)
                comments = [row for row in comments if _as_text(row.get("id")) != cid]
                updated = len(comments) != before
            if updated:
                page_data["comments"] = comments
                if count is not None:
                    page_data["comment_count"] = count
        if updated:
            page_data["posts"] = posts
            self._sync_payload(page_data, "posts", posts)
            page.data = page_data
            if "page" not in changed:
                changed.append("page")
        return updated

    # ------------------------------------------------------------------
    # Favourites handlers
    # ------------------------------------------------------------------
    def _handle_favorites(self, page: Page | None, data: dict[str, Any], changed: list[str]) -> bool:
        target_type = _as_text(data.get("target_type"))
        target_id = _as_text(data.get("target_id"))
        action = _as_text(data.get("action"))
        if not target_type or not target_id:
            return False
        self._favorites[target_type + ":" + target_id] = None if action == "removed" else data.get("favorite_id")
        if page is None:
            return False
        page_data = dict(page.data or {})
        favorites = [dict(row) for row in _as_list(page_data.get("favorites")) if isinstance(row, dict)]
        if action == "removed":
            before = len(favorites)
            favorites = [
                row
                for row in favorites
                if not (
                    _as_text(row.get("target_type") or row.get("type")) == target_type
                    and _as_text(row.get("target_id") or row.get("id")) == target_id
                )
            ]
            updated = len(favorites) != before
        else:
            updated = True
            found = False
            for row in favorites:
                if (
                    _as_text(row.get("target_type") or row.get("type")) == target_type
                    and _as_text(row.get("target_id") or row.get("id")) == target_id
                ):
                    found = True
                    break
            if not found:
                favorites.insert(
                    0,
                    {
                        "target_type": target_type,
                        "target_id": target_id,
                        "favorite_id": data.get("favorite_id"),
                    },
                )
        if updated:
            page_data["favorites"] = favorites
            if isinstance(page_data.get("items"), list):
                page_data["items"] = favorites
            page.data = page_data
            if "page" not in changed:
                changed.append("page")
        return updated

    # ------------------------------------------------------------------
    # Live handlers
    # ------------------------------------------------------------------
    def _handle_live(self, page: Page | None, kind: str, data: dict[str, Any], changed: list[str]) -> bool:
        if page is None:
            return False
        page_data = dict(page.data or {})
        room_id = _as_text((_as_dict(page_data.get("room")) or {}).get("id"))
        channel_id = _as_text(data.get("channel_id"))
        if not channel_id and kind in ("live.room.created", "live.room.updated", "live.room.deleted"):
            channel_id = _as_text(data.get("id"))
        if not channel_id:
            channel_id = self._active_live_channel or room_id
        if channel_id and room_id and channel_id != room_id:
            return False
        if kind == "live.danmaku":
            danmaku = [dict(row) for row in _as_list(page_data.get("danmaku")) if isinstance(row, dict)]
            danmaku.append(dict(data))
            page_data["danmaku"] = danmaku[-200:]
        elif kind in ("live.viewers", "live.viewers.changed"):
            count = data.get("count", data.get("viewer_count"))
            if count is not None:
                page_data["viewer_count"] = count
            viewers = data.get("viewers")
            if isinstance(viewers, list):
                page_data["viewers"] = viewers
            room = _as_dict(page_data.get("room"))
            if room and count is not None:
                room["viewer_count"] = count
                page_data["room"] = room
        elif kind == "live.status.changed":
            status = data.get("status")
            room = _as_dict(page_data.get("room"))
            if room:
                room["status"] = status
                page_data["room"] = room
            for key in ("rooms", "channels"):
                rows = _as_list(page_data.get(key))
                for row in rows:
                    if isinstance(row, dict) and _as_text(row.get("id")) == channel_id:
                        row["status"] = status
        elif kind == "live.room.created" and channel_id:
            if room_id == channel_id:
                return False
        elif kind == "live.room.deleted":
            before = len(_as_list(page_data.get("rooms")))
            page_data["rooms"] = [
                row
                for row in _as_list(page_data.get("rooms"))
                if not (isinstance(row, dict) and _as_text(row.get("id")) == channel_id)
            ]
            if len(page_data["rooms"]) == before and room_id != channel_id:
                return False
        elif kind == "live.room.updated":
            for key in ("rooms", "channels"):
                for row in _as_list(page_data.get(key)):
                    if isinstance(row, dict) and _as_text(row.get("id")) == channel_id:
                        row.update(data)
        else:
            return False
        self._sync_payload(page_data, "rooms", page_data.get("rooms"))
        page.data = page_data
        if "page" not in changed:
            changed.append("page")
        return True

    # ------------------------------------------------------------------
    # Voice handlers
    # ------------------------------------------------------------------
    def _handle_voice(self, page: Page | None, kind: str, data: dict[str, Any], changed: list[str]) -> bool:
        if page is None:
            return False
        page_data = dict(page.data or {})
        room_id = _as_text((_as_dict(page_data.get("room")) or {}).get("id"))
        channel_id = _as_text(data.get("channel_id"))
        if not channel_id and kind in ("voice.room.created", "voice.room.updated", "voice.room.deleted"):
            channel_id = _as_text(data.get("id"))
        if not channel_id:
            channel_id = self._active_voice_channel or room_id
        if channel_id and room_id and channel_id != room_id:
            return False
        if kind == "voice.member":
            members = [dict(row) for row in _as_list(page_data.get("members") or page_data.get("voice_members")) if isinstance(row, dict)]
            user_id = _as_text(data.get("user_id"))
            state_value = _as_text(data.get("state"))
            found = False
            for row in members:
                target = _as_text(row.get("user_id") or row.get("id"))
                if target == user_id:
                    row["state"] = state_value
                    found = True
                    break
            if not found and state_value != "left" and user_id:
                members.append({"user_id": user_id, "state": state_value})
            if state_value == "left" and user_id:
                members = [row for row in members if _as_text(row.get("user_id") or row.get("id")) != user_id]
            page_data["members"] = members
            page_data["voice_members"] = members
        elif kind == "voice.message":
            messages = [dict(row) for row in _as_list(page_data.get("messages") or page_data.get("voice_messages")) if isinstance(row, dict)]
            message = dict(data)
            messages.append(message)
            page_data["messages"] = messages
            page_data["voice_messages"] = messages
        elif kind in ("voice.room.created", "voice.room.updated"):
            for key in ("rooms", "channels"):
                rows = _as_list(page_data.get(key))
                found = False
                for row in rows:
                    if isinstance(row, dict) and _as_text(row.get("id")) == channel_id:
                        row.update(data)
                        found = True
                if not found and kind == "voice.room.created" and channel_id:
                    rows.append(dict(data))
                page_data[key] = rows
        elif kind == "voice.room.deleted":
            for key in ("rooms", "channels"):
                page_data[key] = [
                    row
                    for row in _as_list(page_data.get(key))
                    if not (isinstance(row, dict) and _as_text(row.get("id")) == channel_id)
                ]
        elif kind == "voice.room.member_count":
            room = _as_dict(page_data.get("room"))
            if room and data.get("member_count") is not None:
                room["member_count"] = data.get("member_count")
                page_data["room"] = room
            for key in ("rooms", "channels"):
                for row in _as_list(page_data.get(key)):
                    if isinstance(row, dict) and _as_text(row.get("id")) == channel_id:
                        row["member_count"] = data.get("member_count")
        else:
            return False
        self._sync_payload(page_data, "rooms", page_data.get("rooms"))
        page.data = page_data
        if "page" not in changed:
            changed.append("page")
        return True

    # ------------------------------------------------------------------
    # Page helpers
    # ------------------------------------------------------------------
    def _refresh_page(self, page: Page, content_changed: bool) -> Page:
        if not content_changed:
            return page
        view = _as_text((page.data or {}).get("view"))
        if view == "chat":
            rebuilt = self._rebuild_chat_page(page)
            if rebuilt is not None:
                return rebuilt
        rebuilt = self._rebuild_from_factory(page, view)
        if rebuilt is not None:
            return rebuilt
        return page

    def _rebuild_from_factory(self, page: Page, view: str) -> Page | None:
        """Rebuild text/blocks for Phase 2 list/room pages after a WS update."""
        factory = getattr(self.runtime, "page_factory", None)
        if factory is None:
            return None
        data = dict(page.data or {})
        badges = dict(getattr(self._state(), "badges", {}) or {})
        builder = None
        args: tuple[Any, ...] = ()
        if view in ("posts", "posts_mine", "user_posts"):
            builder = getattr(factory, "build_posts_hub", None)
            args = (_as_list(data.get("posts")), badges, _as_text(data.get("filter")) or "all")
        elif view == "post":
            builder = getattr(factory, "build_post_detail", None)
            args = (_as_dict(data.get("post")), _as_list(data.get("comments")), badges)
        elif view == "favorites":
            builder = getattr(factory, "build_favorites", None)
            args = (_as_list(data.get("items")), badges, _as_text(data.get("type_filter")) or "all")
        elif view == "live":
            builder = getattr(factory, "build_live_hub", None)
            args = (_as_list(data.get("rooms")), badges, _as_text(data.get("filter")) or "all")
        elif view == "live_room":
            builder = getattr(factory, "build_live_room", None)
            args = (
                _as_dict(data.get("room")),
                data.get("status") if isinstance(data.get("status"), dict) else {},
                data.get("viewers"),
                _as_list(data.get("danmaku")),
                badges,
            )
        elif view == "voice":
            builder = getattr(factory, "build_voice_hub", None)
            args = (_as_list(data.get("rooms")), badges, _as_text(data.get("filter")) or "all")
        elif view == "voice_room":
            builder = getattr(factory, "build_voice_room", None)
            args = (
                _as_dict(data.get("room")),
                _as_list(data.get("members")),
                _as_list(data.get("messages")),
                badges,
            )
        elif view == "games":
            builder = getattr(factory, "build_games_hub", None)
            args = (_as_list(data.get("rooms")), badges, _as_text(data.get("filter")) or "all")
        elif view == "game_room":
            builder = getattr(factory, "build_game_room", None)
            args = (_as_dict(data.get("room")), _as_list(data.get("members")), badges)
        elif view == "messages":
            builder = getattr(factory, "build_messages", None)
            args = (_as_list(data.get("conversations")), badges)
        elif view == "groups":
            builder = getattr(factory, "build_groups", None)
            args = (_as_list(data.get("groups")), badges)
        elif view == "home":
            builder = getattr(factory, "build_home", None)
            args = (_as_list(data.get("groups")), badges)
        elif view.startswith("group_") and view != "group_chat":
            builder = getattr(factory, "build_group_scene", None)
            scene = _as_text(data.get("scene")) or view[len("group_"):]
            payload = _as_dict(data.get("payload"))
            for key in ("messages", "subgroups", "subgroup_id", "rooms", "posts", "members", "conv"):
                if key in data:
                    payload[key] = data[key]
            args = (_as_dict(data.get("conv")), scene, payload, badges)
        if builder is None:
            return None
        try:
            new_page = builder(*args)
        except Exception:
            logger.debug("page rebuild failed for view %s", view, exc_info=True)
            return None
        if not isinstance(new_page, Page):
            return None
        merged = dict(data)
        merged.update(new_page.data or {})
        merged["badges"] = badges
        new_page.data = merged
        new_page.route = page.route or new_page.route
        new_page.title = page.title or new_page.title
        new_page.rev = page.rev
        new_page.error = page.error
        new_page.loading = False
        return new_page

    def _rebuild_chat_page(self, page: Page) -> Page | None:
        data = dict(page.data or {})
        conv = _as_dict(data.get("conv"))
        messages = data.get("messages")
        if not conv or messages is None:
            return None
        conv_type = _as_text(data.get("conv_type") or data.get("type") or "private")
        badges = dict(getattr(self._state(), "badges", {}) or {})
        factory = getattr(self.runtime, "page_factory", None)
        builder = None
        args: tuple[Any, ...]
        if conv_type == "group":
            builder = getattr(factory, "build_group_chat", None) if factory is not None else None
            if builder is None:
                try:
                    from ..pages.chat import build_group_chat as builder
                except Exception:
                    builder = None
            args = (conv, messages, _as_list(data.get("subgroups")), badges)
        else:
            builder = getattr(factory, "build_private_chat", None) if factory is not None else None
            if builder is None:
                try:
                    from ..pages.chat import build_private_chat as builder
                except Exception:
                    builder = None
            args = (conv, messages, badges)
        if builder is None:
            return None
        try:
            new_page = builder(*args)
        except Exception:
            logger.debug("chat page rebuild failed", exc_info=True)
            return None
        if not isinstance(new_page, Page):
            return None
        merged = dict(data)
        merged.update(new_page.data or {})
        merged["messages"] = messages
        merged["badges"] = badges
        new_page.data = merged
        new_page.route = page.route or new_page.route
        new_page.title = page.title or new_page.title
        new_page.rev = page.rev
        new_page.error = page.error
        new_page.loading = False
        return new_page

    def _refresh_status(self, page: Page | None, badges: dict[str, Any] | None = None) -> None:
        if page is None:
            return
        state = self._state()
        if state is None:
            return
        if badges is None:
            badges = dict(getattr(state, "badges", {}) or {})
        apply_status = getattr(self.runtime, "_apply_status", None)
        if callable(apply_status):
            try:
                apply_status(page, badges)
                page.status.connection = _as_text(getattr(state, "connection", "online")) or "online"
                return
            except Exception:
                logger.debug("runtime _apply_status failed", exc_info=True)
        page.status = status_from_badges(
            badges,
            connection=_as_text(getattr(state, "connection", "online")) or "online",
            clock=self._clock(),
        )

    def _touch_page(self, page: Page) -> None:
        state = self._state()
        next_rev = getattr(state, "next_rev", None)
        if callable(next_rev):
            page.rev = next_rev()
        else:
            page.rev = _as_int(getattr(state, "rev", 0)) + 1
            try:
                state.rev = page.rev
            except Exception:
                pass
        page.loading = False
        page.data = dict(page.data or {})
        page.data.setdefault("width", getattr(self.runtime, "width", 100))
        try:
            from ..render.text import compose_page_text

            page.text = compose_page_text(page, width=getattr(self.runtime, "width", None))
        except Exception:
            logger.debug("page re-render failed", exc_info=True)
        persist = getattr(self.runtime, "_persist_stack", None)
        if callable(persist):
            try:
                persist()
            except Exception:
                pass

    def _merge_page_unread(self, page: Page, badges: dict[str, Any]) -> dict[str, Any]:
        data = page.data or {}
        groups = [row for row in _as_list(data.get("groups")) if isinstance(row, dict)]
        conversations = [row for row in _as_list(data.get("conversations")) if isinstance(row, dict)]
        if groups:
            group_total = sum(_as_int(row.get("unread_count")) for row in groups)
            mention_total = sum(_as_int(row.get("mention_unread_count")) for row in groups)
            post_total = sum(_as_int(row.get("post_unread_count")) for row in groups)
            if group_total > _as_int(badges.get("group_unread")):
                badges["group_unread"] = group_total
            if mention_total > _as_int(badges.get("mention_unread")):
                badges["mention_unread"] = mention_total
            if post_total > _as_int(badges.get("post_unread")):
                badges["post_unread"] = post_total
        if conversations:
            private_total = sum(_as_int(row.get("unread_count")) for row in conversations)
            if private_total > _as_int(badges.get("private_unread")):
                badges["private_unread"] = private_total
        conv = _as_dict(data.get("conv"))
        if conv and _as_text(data.get("view")) != "chat":
            if _as_text(conv.get("type") or data.get("conv_type")) == "group":
                if _as_int(conv.get("unread_count")) > _as_int(badges.get("group_unread")):
                    badges["group_unread"] = _as_int(conv.get("unread_count"))
            elif _as_text(conv.get("type") or data.get("conv_type")) == "private":
                if _as_int(conv.get("unread_count")) > _as_int(badges.get("private_unread")):
                    badges["private_unread"] = _as_int(conv.get("unread_count"))
        post_unread = _as_int(data.get("post_unread_count"))
        if post_unread > _as_int(badges.get("post_unread")):
            badges["post_unread"] = post_unread
        return badges

    def _remember_conversations(self, page: Page) -> None:
        data = page.data or {}
        for key, kind in (("groups", "group"), ("conversations", "private")):
            for row in _as_list(data.get(key)):
                if isinstance(row, dict) and row.get("id") is not None:
                    self._conv_types[_as_text(row.get("id"))] = kind
        conv = _as_dict(data.get("conv"))
        if conv and conv.get("id") is not None:
            ctype = _as_text(conv.get("type") or data.get("conv_type"))
            if ctype in ("group", "private"):
                self._conv_types[_as_text(conv.get("id"))] = ctype
        conv_id = _as_text(data.get("conv_id"))
        if conv_id and _as_text(data.get("conv_type")) in ("group", "private"):
            self._conv_types[conv_id] = _as_text(data.get("conv_type"))
        if not self._me_id:
            me = getattr(self.runtime, "_me_id", None)
            if me:
                self._me_id = _as_text(me)

    # ------------------------------------------------------------------
    # State helpers
    # ------------------------------------------------------------------
    def _state(self) -> Any:
        state = getattr(self.runtime, "_state", None)
        if state is None:
            state = getattr(self.runtime, "state", None)
        return state

    def _locked(self) -> Any:
        if self._cond is not None:
            return self._cond
        if self._lock is not None:
            return self._lock
        import contextlib

        return contextlib.nullcontext()

    def _bump_change_counter(self) -> None:
        try:
            self.runtime._change_counter = _as_int(getattr(self.runtime, "_change_counter", 0)) + 1
        except Exception:
            pass
        if self._cond is not None:
            try:
                self._cond.notify_all()
            except Exception:
                pass

    def _publish(self, change: dict[str, Any]) -> None:
        notify = getattr(self.runtime, "notify_change", None) or getattr(self.runtime, "_notify_change", None)
        if callable(notify):
            try:
                notify(change)
            except Exception:
                logger.debug("runtime notify_change failed", exc_info=True)
        if not self._registered_on_change:
            _invoke(self.on_change, change)

    def _change_payload(
        self,
        *,
        channel: str | None,
        kind: str,
        page: Page | None,
        changed: list[str],
        extra: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        state = self._state()
        badges = dict(getattr(state, "badges", {}) or {}) if state is not None else {}
        status = _status_dict(getattr(page, "status", None)) if page is not None else {
            "private_unread": _as_int(badges.get("private_unread")),
            "group_unread": _as_int(badges.get("group_unread")),
            "mention_unread": _as_int(badges.get("mention_unread")),
            "post_unread": _as_int(badges.get("post_unread")),
            "requests": _as_int(badges.get("requests")),
            "connection": _as_text(getattr(state, "connection", "")) if state is not None else "",
        }
        payload = {
            "source": "ws",
            "channel": channel or "chat",
            "kind": kind,
            "route": _as_text(getattr(page, "route", "")) if page is not None else "",
            "badges": badges,
            "status": status,
            "changed": list(dict.fromkeys(changed)),
        }
        if extra:
            payload.update(extra)
        return payload

    def _clock(self) -> str:
        clock = getattr(self.runtime, "_clock", None)
        if callable(clock):
            try:
                return _as_text(clock())
            except Exception:
                pass
        return datetime.now().strftime("%H:%M:%S")

    # ------------------------------------------------------------------
    # Misc helpers
    # ------------------------------------------------------------------
    def _is_me(self, user_id: Any) -> bool:
        if user_id is None:
            return False
        target = _as_text(user_id)
        if self._me_id and target == self._me_id:
            return True
        me = getattr(self.runtime, "_me_id", None)
        if callable(getattr(self.runtime, "_current_user_id", None)):
            try:
                me = self.runtime._current_user_id()
            except Exception:
                pass
        return me is not None and target == _as_text(me)

    def _conversation_type(self, conv_id: str | None) -> str | None:
        if not conv_id:
            return None
        if conv_id in self._conv_types:
            return self._conv_types[conv_id]
        page = getattr(self._state(), "current", None) if self._state() is not None else None
        if page is not None:
            data = page.data or {}
            if _as_text(data.get("conv_id")) == conv_id and _as_text(data.get("conv_type")) in ("group", "private"):
                return _as_text(data.get("conv_type"))
            for key, kind in (("groups", "group"), ("conversations", "private")):
                for row in _as_list(data.get(key)):
                    if isinstance(row, dict) and _as_text(row.get("id")) == conv_id:
                        return kind
        return None

    @staticmethod
    def _is_current_conversation(page: Page, conv_id: str) -> bool:
        data = page.data or {}
        current = _as_text(data.get("conv_id") or data.get("conversation_id"))
        if current and current == conv_id:
            return True
        route = _as_text(page.route)
        return route.endswith("/chat") and (f"/{conv_id}/" in route or route.endswith(f"/{conv_id}/chat")) or route == f"/chat/{conv_id}"

    @staticmethod
    def _append_message(page: Page, message: dict[str, Any], *, mark_read: bool = False) -> None:
        data = dict(page.data or {})
        messages = [dict(row) for row in _as_list(data.get("messages")) if isinstance(row, dict)]
        message = dict(message or {})
        if mark_read:
            message["read_by_me"] = True
        message_id = _as_text(message.get("id"))
        seq = message.get("seq")
        replaced = False
        for index, row in enumerate(messages):
            same_id = message_id and _as_text(row.get("id")) == message_id
            same_seq = seq is not None and _as_int(row.get("seq"), -1) == _as_int(seq, -2)
            if same_id or same_seq:
                messages[index] = message
                replaced = True
                break
        if not replaced:
            messages.append(message)
        messages.sort(key=lambda row: _as_int((row or {}).get("seq"), 0) if isinstance(row, dict) else 0)
        limit = _as_int(data.get("window_limit"), 20) or 20
        if len(messages) > max(limit, 20):
            messages = messages[-max(limit, 20):]
        data["messages"] = messages
        page.data = data

    @staticmethod
    def _set_conv_unread(page: Page, conv_id: str, unread: int, *, mention: int | None = None) -> None:
        data = dict(page.data or {})
        conv = _as_dict(data.get("conv"))
        if conv and _as_text(conv.get("id") or data.get("conv_id")) == conv_id:
            conv["unread_count"] = unread
            if mention is not None:
                conv["mention_unread_count"] = mention
            data["conv"] = conv
        for key in ("groups", "conversations"):
            rows = _as_list(data.get(key))
            for row in rows:
                if isinstance(row, dict) and _as_text(row.get("id")) == conv_id:
                    row["unread_count"] = unread
                    if mention is not None:
                        row["mention_unread_count"] = mention
        page.data = data

    def _bump_page_conversation(self, page: Page, conv_id: str, conv_type: str | None, mention: bool) -> bool:
        data = dict(page.data or {})
        keys = ("groups",) if conv_type == "group" else ("conversations",) if conv_type == "private" else ("groups", "conversations")
        updated = False
        for key in keys:
            rows = _as_list(data.get(key))
            for row in rows:
                if isinstance(row, dict) and _as_text(row.get("id")) == conv_id:
                    row["unread_count"] = _as_int(row.get("unread_count")) + 1
                    if mention:
                        row["mention_unread_count"] = _as_int(row.get("mention_unread_count")) + 1
                    updated = True
                    break
        if updated:
            page.data = data
        return updated

    @staticmethod
    def _sync_payload(data: dict[str, Any], key: str, value: Any) -> None:
        payload = data.get("payload")
        if isinstance(payload, dict):
            payload = dict(payload)
            payload[key] = value
            data["payload"] = payload

    @staticmethod
    def _message_from_data(data: dict[str, Any]) -> dict[str, Any]:
        return {
            "id": data.get("message_id") or data.get("id"),
            "conversation_id": data.get("conversation_id"),
            "sender_id": data.get("sender_id"),
            "type": data.get("message_type") or data.get("type") or "text",
            "content": data.get("content") or "",
            "segments": data.get("segments"),
            "media_id": data.get("media_id"),
            "media": data.get("media"),
            "seq": data.get("seq"),
            "created_at": data.get("ts") or data.get("created_at"),
            "subgroup_id": data.get("subgroup_id"),
            "status": data.get("status") or "sent",
            "read_by_me": data.get("read_by_me"),
        }

    def _mentions_me(self, data: dict[str, Any], message: dict[str, Any]) -> bool:
        me = self._me_id
        if not me and callable(getattr(self.runtime, "_current_user_id", None)):
            try:
                me = self.runtime._current_user_id()
            except Exception:
                me = None
        if not me:
            return False
        segments = message.get("segments") if isinstance(message.get("segments"), list) else data.get("segments")
        for segment in segments or []:
            if not isinstance(segment, dict):
                continue
            if _as_text(segment.get("type")) == "mention" and _as_text(segment.get("user_id")) == _as_text(me):
                return True
        return False


def attach(runtime: Any, on_change: ChangeCallback | None = None) -> WsBridge:
    """Module-level convenience used by runtime-pages."""
    return WsBridge.attach(runtime, on_change=on_change)


__all__ = ["WsBridge", "attach", "normalize_event"]
