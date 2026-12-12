"""Persistent Ayla CLI runtime.

A single Runtime instance owns the account session's page stack, current
page, revision counter, drafts and read state.  All command execution is
serialised through one condition/lock; WS callbacks only touch memory and
never write to stdout.
"""
from __future__ import annotations

import copy
import inspect
import json
import logging
import re
import threading
import time
import uuid
from datetime import datetime
from typing import Any, Callable, Protocol

from ..config import MAX_PAGE_IMAGES, PAGE_HISTORY_LIMIT, PAGE_HISTORY_PAGE
from ..errors import ApiError, AuthError, CommandError, MediaError
from ..models import CommandResult, Page
from .commands import (
    ParsedCommand,
    make_error,
    normalize_actions,
    parse,
    parse_duration,
    status_from_badges,
)
from .help import ALIASES as HELP_ALIASES
from .help import NAV as HELP_NAV
from .help import TOPICS as HELP_TOPICS
from .help import help_text, resolve_topic
from .state import (
    DraftBook,
    PageStack,
    RuntimeState,
    SeenMedia,
    page_from_dict,
    page_to_dict,
)
from .store import SqliteStore

logger = logging.getLogger("ayla_cli.runtime")


class PageFactory(Protocol):
    """Page builders injected by the Pages agent or by tests.

    Phase 2 builders receive plain dict/list payloads only; width is
    keyword-only so tests can inject tiny fakes.  Optional methods may be
    absent; the runtime raises a clear API_ERROR when a page family is not
    installed instead of pretending to render it.
    """

    def build_home(self, groups: list[dict], badges: dict) -> Page: ...
    def build_groups(self, groups: list[dict], badges: dict) -> Page: ...
    def build_group_chat(
        self,
        conv: dict,
        messages: list[dict],
        subgroups: list[dict],
        badges: dict,
    ) -> Page: ...
    def build_private_chat(self, conv: dict, messages: list[dict], badges: dict) -> Page: ...
    def build_messages(self, conversations: list[dict], badges: dict) -> Page: ...
    def build_group_scene(
        self,
        conv: dict,
        scene: str,
        payload: dict,
        badges: dict,
    ) -> Page: ...
    def build_voice_hub(self, rooms: list[dict], badges: dict, filter_name: str = "all") -> Page: ...
    def build_voice_room(
        self,
        room: dict,
        members: list[dict],
        messages: list[dict],
        badges: dict,
    ) -> Page: ...
    def build_live_hub(self, rooms: list[dict], badges: dict, filter_name: str = "all") -> Page: ...
    def build_live_room(
        self,
        room: dict,
        status: dict,
        viewers: list[dict],
        danmaku: list[dict],
        badges: dict,
    ) -> Page: ...
    def build_live_studio(self, rooms: list[dict], badges: dict) -> Page: ...
    def build_games_hub(self, rooms: list[dict], badges: dict, filter_name: str = "all") -> Page: ...
    def build_game_room(self, room: dict, members: list[dict], badges: dict) -> Page: ...
    def build_posts_hub(self, posts: list[dict], badges: dict, filter_name: str = "all") -> Page: ...
    def build_post_detail(self, post: dict, comments: list[dict], badges: dict) -> Page: ...
    def build_search(
        self,
        query: str,
        results: dict,
        history: list[str],
        badges: dict,
        type_filter: str = "all",
    ) -> Page: ...
    def build_profile(self, user: dict, content: dict, badges: dict) -> Page: ...
    def build_user_profile(
        self,
        user: dict,
        relationship: dict,
        posts: list[dict],
        badges: dict,
    ) -> Page: ...
    def build_favorites(
        self,
        items: list[dict],
        badges: dict,
        type_filter: str = "all",
    ) -> Page: ...


class DefaultPageFactory:
    """Lazy adapter around ayla_cli.pages.* so tests never import them.

    Imports happen inside each method: a Phase 2 page module that is not
    installed yet must not break the Phase 1 runtime or unrelated commands.
    """

    def __init__(self, width: int = 100):
        self.width = int(width)

    # -- Phase 1 ------------------------------------------------------
    def build_home(self, groups: list[dict], badges: dict) -> Page:
        from ..pages.home import build_home

        return build_home(groups, badges, width=self.width)

    def build_groups(self, groups: list[dict], badges: dict) -> Page:
        try:
            from ..pages.home import build_groups  # type: ignore[attr-defined]
        except (ImportError, AttributeError):
            from ..pages.home import build_home

            return build_home(groups, badges, width=self.width)
        return build_groups(groups, badges, width=self.width)

    def build_group_chat(
        self,
        conv: dict,
        messages: list[dict],
        subgroups: list[dict],
        badges: dict,
    ) -> Page:
        from ..pages.chat import build_group_chat

        return build_group_chat(conv, messages, subgroups, badges, width=self.width)

    def build_private_chat(self, conv: dict, messages: list[dict], badges: dict) -> Page:
        from ..pages.chat import build_private_chat

        return build_private_chat(conv, messages, badges, width=self.width)

    def build_messages(self, conversations: list[dict], badges: dict) -> Page:
        from ..pages.messages import build_messages

        return build_messages(conversations, badges, width=self.width)

    def build_friends(self, friends: list[dict], badges: dict) -> Page:
        from ..pages.messages import build_friends

        return build_friends(friends, badges, width=self.width)

    def build_requests(self, requests: Any, badges: dict) -> Page:
        from ..pages.messages import build_requests

        return build_requests(requests, badges, width=self.width)

    # -- Phase 2 ------------------------------------------------------
    def build_group_scene(
        self, conv: dict, scene: str, payload: dict, badges: dict
    ) -> Page:
        from ..pages.group import build_group_scene

        return build_group_scene(conv, scene, payload, badges, width=self.width)

    def build_voice_hub(
        self, rooms: list[dict], badges: dict, filter_name: str = "all"
    ) -> Page:
        from ..pages.voice import build_voice_hub

        return build_voice_hub(rooms, badges, filter_name=filter_name, width=self.width)

    def build_voice_room(
        self, room: dict, members: list[dict], messages: list[dict], badges: dict
    ) -> Page:
        from ..pages.voice import build_voice_room

        return build_voice_room(room, members, messages, badges, width=self.width)

    def build_voice_create(self, draft: dict, badges: dict) -> Page:
        from ..pages.voice import build_voice_create

        return build_voice_create(draft, badges, width=self.width)

    def build_voice_studio(self, rooms: list[dict], badges: dict) -> Page:
        from ..pages.voice import build_voice_studio

        return build_voice_studio(rooms, badges, width=self.width)

    def build_live_hub(
        self, rooms: list[dict], badges: dict, filter_name: str = "all"
    ) -> Page:
        from ..pages.live import build_live_hub

        return build_live_hub(rooms, badges, filter_name=filter_name, width=self.width)

    def build_live_room(
        self,
        room: dict,
        status: dict,
        viewers: list[dict],
        danmaku: list[dict],
        badges: dict,
    ) -> Page:
        from ..pages.live import build_live_room

        return build_live_room(room, status, viewers, danmaku, badges, width=self.width)

    def build_live_create(self, draft: dict, badges: dict) -> Page:
        from ..pages.live import build_live_create

        return build_live_create(draft, badges, width=self.width)

    def build_live_studio(self, rooms: list[dict], badges: dict) -> Page:
        from ..pages.live import build_live_studio

        return build_live_studio(rooms, badges, width=self.width)

    def build_games_hub(
        self, rooms: list[dict], badges: dict, filter_name: str = "all"
    ) -> Page:
        from ..pages.games import build_games_hub

        return build_games_hub(rooms, badges, filter_name=filter_name, width=self.width)

    def build_game_room(self, room: dict, members: list[dict], badges: dict) -> Page:
        from ..pages.games import build_game_room

        return build_game_room(room, members, badges, width=self.width)

    def build_game_create(self, draft: dict, badges: dict) -> Page:
        from ..pages.games import build_game_create

        return build_game_create(draft, badges, width=self.width)

    def build_posts_hub(
        self, posts: list[dict], badges: dict, filter_name: str = "all"
    ) -> Page:
        from ..pages.posts import build_posts_hub

        return build_posts_hub(posts, badges, filter_name=filter_name, width=self.width)

    def build_my_posts(self, posts: list[dict], badges: dict) -> Page:
        from ..pages.posts import build_my_posts

        return build_my_posts(posts, badges, width=self.width)

    def build_user_posts(self, user: dict, posts: list[dict], badges: dict) -> Page:
        from ..pages.posts import build_user_posts

        return build_user_posts(user, posts, badges, width=self.width)

    def build_post_detail(self, post: dict, comments: list[dict], badges: dict) -> Page:
        from ..pages.posts import build_post_detail

        return build_post_detail(post, comments, badges, width=self.width)

    def build_post_editor(
        self,
        post: dict | None,
        badges: dict,
        group: dict | None = None,
        *,
        values: dict | None = None,
    ) -> Page:
        from ..pages.posts import build_post_editor

        return build_post_editor(
            post, badges, width=self.width, group=group, values=values
        )

    def build_search(
        self,
        query: str,
        results: dict,
        history: list[str],
        badges: dict,
        type_filter: str = "all",
    ) -> Page:
        from ..pages.search import build_search

        return build_search(
            query,
            results,
            history,
            badges,
            type_filter=type_filter,
            width=self.width,
        )

    def build_profile(self, user: dict, content: dict, badges: dict) -> Page:
        from ..pages.profile import build_profile

        return build_profile(user, content, badges, width=self.width)

    def build_profile_editor(
        self, user: dict, badges: dict, *, values: dict | None = None
    ) -> Page:
        from ..pages.profile import build_profile_editor

        return build_profile_editor(user, badges, width=self.width, values=values)

    def build_profile_status(self, user: dict, badges: dict) -> Page:
        from ..pages.profile import build_profile_status

        return build_profile_status(user, badges, width=self.width)

    def build_user_profile(
        self,
        user: dict,
        relationship: dict,
        posts: list[dict],
        badges: dict,
    ) -> Page:
        from ..pages.profile import build_user_profile

        return build_user_profile(user, relationship, posts, badges, width=self.width)

    def build_favorites(
        self, items: list[dict], badges: dict, type_filter: str = "all"
    ) -> Page:
        from ..pages.favorites import build_favorites

        return build_favorites(items, badges, type_filter=type_filter, width=self.width)


class Runtime:
    """Phase 1 persistent runtime.

    Parameters
    ----------
    client:
        Object implementing the API client surface from the task book.
    store:
        SqliteStore (or a store with the same methods).  Defaults to
        ~/.ayla-cli/state.db.
    page_factory:
        Injectable page builders; defaults to a lazy pages.* adapter.
    width:
        Rendering width stored on each Page for the renderer.
    ws_factory:
        Optional callable accepting an event callback and returning a
        startable/closeable handle.  When omitted the runtime tries
        client.start_ws(), then constructs ayla_cli.api.ws ChatWsClient and
        PresenceWsClient once an authenticated token is available.
    """

    def __init__(
        self,
        client: Any,
        store: Any | None = None,
        page_factory: PageFactory | None = None,
        width: int = 100,
        *,
        ws_factory: Callable[[Callable[[Any], None]], Any] | None = None,
        clock: Callable[[], str] | None = None,
        max_stack_depth: int = 50,
    ):
        self.client = client
        self.store = store if store is not None else SqliteStore()
        self.width = int(width)
        self.page_factory = page_factory or DefaultPageFactory(self.width)
        self._clock = clock or (lambda: datetime.now().strftime("%H:%M:%S"))
        self._lock = threading.RLock()
        self._cond = threading.Condition(self._lock)
        self._change_counter = 0
        self._listeners: list[Callable[..., None]] = []
        self._search_history: list[str] = []
        self._last_error: tuple[str, str] | None = None

        loaded_stack = self._load_stack()
        loaded_current = self._load_current_page()
        self._state = RuntimeState(
            rev=int(getattr(loaded_current, "rev", 0) or 0),
            current=loaded_current,
            stack=PageStack.from_dicts(loaded_stack, max_depth=max_stack_depth),
            drafts=DraftBook(self.store),
            seen=SeenMedia(self.store),
            connection="online",
        )
        self._resources_closed = False
        self._store_error: str | None = None
        self._me_id: str | None = None
        self._me_loaded = False
        self._ws_handles: list[Any] = []
        self._ws_error: str | None = None
        self._ws_started = False
        self._live_ws_handle: Any = None
        self._voice_ws_handle: Any = None
        self._chat_ws: Any = None
        self._known_conversations: set[str] = set()
        self._last_seqs: dict[str, int] = {}
        self._ws_online_seen = False
        self._ws_initial_subscribed = False
        # Per-socket connection state (chat/presence/live/voice).  A single
        # socket going offline must not make the whole status bar say 离线.
        self._ws_channel_states: dict[str, str] = {}
        self._base_ws_event = self._on_ws_event
        for stacked in self._state.stack.entries:
            stacked_data = stacked.data or {}
            if stacked_data.get("conv_id"):
                self._known_conversations.add(str(stacked_data.get("conv_id")))
            if stacked_data.get("conversation_id"):
                self._known_conversations.add(str(stacked_data.get("conversation_id")))
        self.ws_bridge: Any = None
        # Install the WS hot-update bridge before sockets start so the
        # callbacks handed to the socket clients are the bridge's handlers.
        # The bridge updates the current Page/badges and calls
        # runtime.notify_change(); it never writes to stdout.
        try:
            from .ws_bridge import WsBridge

            self.ws_bridge = WsBridge.attach(self, on_change=self._on_bridge_change)
            # Wrap the bridge handler to consume chat.subscribed/last_seq
            # frames; the bridge itself ignores that transport control frame.
            self._on_ws_event = self._on_ws_event_with_resume
        except Exception as exc:
            self._ws_error = str(exc)
            logger.debug("WS bridge unavailable", exc_info=True)
        self._start_ws(ws_factory)

    # ------------------------------------------------------------------
    # Public surface
    # ------------------------------------------------------------------
    def execute(self, command: str, timeout: float = 15) -> CommandResult:
        """Execute one command and commit the resulting Page.

        Failures keep the current page intact and return ok=False.  The
        command queue is serialised by the runtime condition lock.
        """
        started = time.monotonic()
        payload: dict | None = None
        command = self._strip_ayla_prefix(command)
        with self._cond:
            self._ensure_ws_locked()
            self._subscribe_chat_ws()
            try:
                parsed = parse(command)
                page = self._dispatch(parsed, timeout=timeout)
            except Exception as exc:  # CommandError/ApiError/AuthError/MediaError
                return self._failure(command, exc)

            if page is None:
                page = copy.deepcopy(self._state.current) if self._state.current else self._blank_page()
            timed_out = False
            try:
                if timeout is not None and time.monotonic() - started > float(timeout):
                    timed_out = True
            except (TypeError, ValueError):
                timed_out = False
            if timed_out:
                page.data = dict(page.data or {})
                page.data["pending"] = True
            self._commit(page)
            payload = self._change_payload(kind="page.commit", changed=["page"])
            error = "TIMEOUT: 页面未在 timeout 内稳定" if timed_out else None
            result = CommandResult(
                ok=not timed_out,
                command=command,
                page=page,
                error=error,
                pending=timed_out,
            )
        # Listeners run outside the condition lock; they may call read().
        if payload is not None:
            self._fanout(payload)
        return result

    def read(self) -> Page:
        """Return the current Page without executing, navigating or marking read.

        The status clock is refreshed from the local clock on every read so the
        bottom-right time keeps moving even without a command; badges come from
        the in-memory WS cache (no network call, pure read).
        """
        with self._lock:
            page = copy.deepcopy(self._state.current) if self._state.current is not None else self._blank_page()
            self._apply_status(page, dict(self._state.badges))
            return page

    def close(self) -> None:
        """Stop WS handles, close the API client and close the SQLite store."""
        with self._cond:
            if self._resources_closed:
                self._state.closed = True
                return
            self._resources_closed = True
            self._state.closed = True
            handles = list(self._ws_handles)
            self._ws_handles.clear()

        for handle in handles:
            self._stop_handle(handle)
        close_client = getattr(self.client, "close", None)
        if callable(close_client):
            try:
                close_client()
            except Exception:
                pass
        try:
            self.store.close()
        except Exception:
            pass

    @property
    def rev(self) -> int:
        return self._state.rev

    @property
    def current(self) -> Page | None:
        return self._state.current

    @property
    def closed(self) -> bool:
        return self._state.closed

    @property
    def stack_depth(self) -> int:
        return len(self._state.stack)

    def set_draft(self, conv_id: str, text: str) -> None:
        """Save a composer draft for the given conversation (REPL helper)."""
        with self._lock:
            self._state.drafts.set(str(conv_id), text)

    def get_draft(self, conv_id: str) -> str:
        with self._lock:
            return self._state.drafts.get(str(conv_id))

    def seen_media(self) -> set[str]:
        with self._lock:
            return self._state.seen.snapshot()

    # -- change listeners (UX shell / WS bridge) ------------------------
    def add_change_listener(self, callback: Callable[..., None]) -> Callable[..., None]:
        """Register a repaint/notification callback.

        The callback may accept zero or one positional argument (the change
        payload).  Exceptions are swallowed so a broken listener can never
        break the command loop or write to stdout.  Callbacks are invoked
        outside the runtime condition lock.
        """
        with self._lock:
            if callback not in self._listeners:
                self._listeners.append(callback)
        return callback

    def remove_change_listener(self, callback: Callable[..., None]) -> None:
        with self._lock:
            try:
                self._listeners.remove(callback)
            except ValueError:
                pass

    def notify_change(self, payload: dict | None = None) -> None:
        """Fan out one change notification to every registered listener."""
        if payload is None:
            payload = self._change_payload()
        self._fanout(payload)

    def _change_payload(self, source: str = "runtime", **extra: Any) -> dict:
        with self._lock:
            page = self._state.current
            badges = dict(self._state.badges)
            connection = self._state.connection
        status = status_from_badges(badges, connection=connection, clock=self._safe_clock())
        payload: dict[str, Any] = {
            "source": source,
            "channel": extra.get("channel"),
            "kind": extra.get("kind"),
            "route": (page.route if page is not None else ""),
            "badges": badges,
            "status": {
                "private_unread": status.private_unread,
                "group_unread": status.group_unread,
                "mention_unread": status.mention_unread,
                "post_unread": status.post_unread,
                "requests": status.requests,
                "connection": status.connection,
            },
            "changed": list(extra.get("changed") or ["page"]),
        }
        payload.update({k: v for k, v in extra.items() if k not in payload})
        return payload

    def _on_bridge_change(self, payload: dict) -> None:
        # The bridge already calls notify_change(); only react to transport
        # transitions here (re-subscribe and resume chat after a reconnect).
        if not isinstance(payload, dict):
            return
        if payload.get("kind") == "system.connection":
            if str(payload.get("connection") or "").lower() == "online":
                first_online = not self._ws_online_seen
                self._ws_online_seen = True
                self._prime_conversations(
                    resume=(not first_online) and self._ws_initial_subscribed
                )

    def _prime_conversations(self, resume: bool = False) -> None:
        """Discover both group and private conversations for chat WS.

        Home only lists groups, so without this a private message arriving
        while the user sits on /h would never be subscribed.  Called once when
        the socket starts and again on every online/reconnect transition.
        """
        for kind in ("group", "private"):
            try:
                rows = self._list_conversations(kind)
                self._sync_bridge_conv_types(kind, rows)
            except Exception:
                logger.debug("conversation priming failed for %s", kind, exc_info=True)
        self._subscribe_chat_ws()
        self._ws_initial_subscribed = True
        if resume:
            self._resume_chat_ws()

    def _sync_bridge_conv_types(self, kind: str, rows: list[dict]) -> None:
        bridge = getattr(self, "ws_bridge", None)
        mapping = getattr(bridge, "_conv_types", None)
        if not isinstance(mapping, dict):
            return
        for row in rows or []:
            conv_id = row.get("id") or row.get("conversation_id")
            if conv_id is not None:
                mapping[str(conv_id)] = "private" if kind == "private" else "group"

    def _track_conversation(self, conv_id: Any, kind: str | None = None) -> None:
        if conv_id is None or not str(conv_id):
            return
        cid = str(conv_id)
        self._known_conversations.add(cid)
        if kind:
            bridge = getattr(self, "ws_bridge", None)
            mapping = getattr(bridge, "_conv_types", None)
            if isinstance(mapping, dict):
                mapping[cid] = "private" if kind == "private" else "group"

    def _subscribe_chat_ws(self) -> None:
        handle = getattr(self, "_chat_ws", None)
        if handle is None or not hasattr(handle, "subscribe"):
            return
        ids = sorted(self._known_conversations)
        if not ids:
            return
        try:
            handle.subscribe(ids)
        except Exception:
            logger.debug("chat WS subscribe failed", exc_info=True)

    def _resume_chat_ws(self) -> None:
        handle = getattr(self, "_chat_ws", None)
        if handle is None or not hasattr(handle, "resume"):
            return
        for cid in sorted(self._known_conversations):
            try:
                handle.resume(cid, int(self._last_seqs.get(cid, 0)))
            except Exception:
                logger.debug("chat WS resume failed for %s", cid, exc_info=True)

    def _capture_chat_state(self, event: Any) -> None:
        if not isinstance(event, dict):
            return
        raw_type = str(event.get("type") or event.get("event") or event.get("kind") or "").lower()
        data = event.get("data") if isinstance(event.get("data"), dict) else event
        if raw_type in ("chat.subscribed", "subscribed", "chat_subscribed"):
            cid = data.get("conversation_id") or event.get("conversation_id")
            seq = data.get("last_seq", data.get("last_message_seq"))
            if cid is not None and seq is not None:
                self._last_seqs[str(cid)] = max(
                    int(self._last_seqs.get(str(cid), 0)), int(seq)
                )
            return
        if "message" in raw_type or raw_type in ("message", "message.new"):
            message = event.get("message") if isinstance(event.get("message"), dict) else data
            cid = message.get("conversation_id") or data.get("conversation_id")
            seq = message.get("seq", data.get("seq"))
            if cid is not None and seq is not None:
                self._last_seqs[str(cid)] = max(
                    int(self._last_seqs.get(str(cid), 0)), int(seq)
                )

    def _on_ws_event_with_resume(self, event: Any) -> None:
        self._capture_chat_state(event)
        bridge = getattr(self, "ws_bridge", None)
        if bridge is not None:
            bridge.handle_event(event)
        elif self._base_ws_event is not None:
            self._base_ws_event(event)

    def _fanout(self, payload: dict) -> None:
        with self._lock:
            listeners = list(self._listeners)
        for callback in listeners:
            try:
                try:
                    callback(payload)
                except TypeError:
                    callback()
            except Exception:
                logger.debug("change listener failed", exc_info=True)

    def _safe_clock(self) -> str:
        try:
            return str(self._clock())
        except Exception:
            return ""

    # ------------------------------------------------------------------
    # Dispatch
    # ------------------------------------------------------------------
    def _dispatch(self, parsed: ParsedCommand, timeout: float = 15) -> Page:
        name = parsed.name
        if name == "home":
            return self._cmd_home(parsed)
        if name == "groups":
            return self._cmd_groups(parsed)
        if name == "tab":
            return self._cmd_tab(parsed)
        if name == "chats":
            return self._cmd_chats(parsed)
        if name == "messages":
            return self._cmd_messages(parsed)
        if name == "voice":
            return self._cmd_voice(parsed)
        if name == "live":
            return self._cmd_live(parsed)
        if name == "posts":
            return self._cmd_posts(parsed)
        if name == "games":
            return self._cmd_games(parsed)
        if name == "search":
            return self._cmd_search(parsed)
        if name == "me":
            return self._cmd_me(parsed)
        if name == "user":
            return self._cmd_user(parsed)
        if name == "favorites":
            return self._cmd_favorites(parsed)
        if name == "share":
            return self._cmd_share(parsed)
        if name == "open":
            return self._cmd_open(parsed)
        if name == "text":
            return self._cmd_text(parsed)
        if name == "mixed":
            return self._cmd_mixed(parsed)
        if name == "mention":
            return self._cmd_mention(parsed)
        if name == "reply":
            return self._cmd_reply(parsed)
        if name == "recall":
            return self._cmd_recall(parsed)
        if name == "poke":
            return self._cmd_poke(parsed)
        if name == "back":
            return self._cmd_back(parsed)
        if name == "next":
            return self._cmd_next(parsed)
        if name == "latest":
            return self._cmd_latest(parsed)
        if name == "top":
            return self._cmd_top(parsed)
        if name == "refresh":
            return self._cmd_refresh(parsed)
        if name == "status":
            return self._cmd_status(parsed)
        if name == "wait":
            return self._cmd_wait(parsed, timeout=timeout)
        if name == "help":
            return self._cmd_help(parsed)
        if name == "quit":
            return self._cmd_quit(parsed)
        raise make_error("INVALID_COMMAND", f"未知命令：{parsed.name}（输入 ? 查看帮助）")

    # ------------------------------------------------------------------
    # List/navigation commands
    # ------------------------------------------------------------------
    def _cmd_home(self, parsed: ParsedCommand) -> Page:
        """Home = the most recent group chat, or the empty state.

        The wide layout is a recent-group chat column, not the group list
        (group list lives on /gr).  No groups -> Phase 1 empty home.
        """
        groups = self._list_conversations("group")
        badges = self._fetch_badges()
        if not groups:
            page = self._factory_call("build_home", [], badges)
            page = self._decorate(
                page,
                route="/home",
                title="主页",
                data={
                    "view": "home",
                    "groups": [],
                    "badges": dict(badges),
                    "refresh_command": "h",
                },
                badges=badges,
            )
            page.actions = self._with_actions(
                page,
                ["gr 群列表", "s 搜索", "? 帮助", "q 退出"],
            )
            return self._navigate(page)
        return self._build_home_chat(groups, badges)

    def _build_home_chat(self, groups: list[dict], badges: dict) -> Page:
        """Render the wide-home equivalent: the most recent group chat."""
        from ..pages.common import conversation_title, page_location

        row = groups[0]
        conv_id = str(row.get("id") or row.get("conversation_id") or "")
        if not conv_id:
            raise make_error("NOT_FOUND", "群会话缺少 id")
        conv = self._conversation_detail(conv_id, fallback=row)
        messages = self._fetch_messages(conv_id, PAGE_HISTORY_LIMIT, None)
        subgroups = self._fetch_subgroups(conv_id)
        page = self._compose_chat(
            conv=conv,
            messages=messages,
            subgroups=subgroups,
            conv_type="group",
            subgroup_id=None,
            window_limit=PAGE_HISTORY_LIMIT,
            push=False,
            badges=badges,
        )
        title = conversation_title(conv, "群聊")
        page.route = "/home"
        page.title = f"主页 · 群「{title}」"
        page.data = dict(page.data or {})
        page.data["home"] = True
        page.data["groups"] = groups
        page.data["group_index"] = 1
        page.data["refresh_command"] = "h"
        page.data["nav"] = "Ayla   [主页]   语音   直播   帖子   桌游       搜索   我"
        page.data["header"] = [self._home_group_line(groups)] + list(page.data.get("header") or [])
        page.data["location"] = page_location("主页", f"群「{title}」", "聊天")
        page.actions = self._with_actions(
            page,
            [self._group_tab_hint(conv_id), "gr 群列表", "b 返回", "? 帮助"],
        )
        return self._navigate(page)

    def _cmd_tab(self, parsed: ParsedCommand) -> Page:
        """Layer-3 navigation: ``gr`` -> ``tab 语音`` -> ``open 1``.

        Works on a group page (switches the group tab) and on a message-center
        page (switches 私信 / 好友 / 认证).
        """
        if not parsed.args:
            raise make_error("INVALID_COMMAND", "用法：tab <chat|voice|live|posts|games|info>")
        name = str(parsed.args[0]).strip()
        page = self._state.current
        data = dict(page.data or {}) if page is not None else {}
        view = str(data.get("view") or "")
        route = str(getattr(page, "route", "") or "")
        if view == "groups":
            groups = self._page_has_list(page, "groups") or self._list_conversations("group")
            if not groups:
                raise make_error("NOT_FOUND", "还没有加入任何群")
            conv = dict(groups[0])
            conv_id = str(conv.get("id") or "")
            if not conv_id:
                raise make_error("NOT_FOUND", "群会话缺少 id")
            return self._open_group_tab(conv_id, name, parsed, conv=conv)
        if view.startswith("group_") or route.startswith("/group/"):
            conv_id, conv = self._current_group_context()
            return self._open_group_tab(str(conv_id), name, parsed, conv=conv)
        if view in ("messages", "friends", "requests"):
            mapped = {
                "私信": "private",
                "好友": "friends",
                "认证": "requests",
                "private": "private",
                "friends": "friends",
                "requests": "requests",
            }.get(name.lower(), name.lower())
            if mapped not in ("private", "friends", "requests"):
                raise make_error("INVALID_COMMAND", "消息中心 tab 只能是 私信|好友|认证")
            return self._cmd_messages(ParsedCommand(raw=f"m {mapped}", name="messages", args=[mapped]))
        raise make_error(
            "INVALID_COMMAND",
            "当前页面没有 tab；先 gr 或 m 进入分组页",
        )
    def _cmd_groups(self, parsed: ParsedCommand) -> Page:
        if parsed.args:
            sub = parsed.args[0].lower()
            if sub == "open":
                return self._open_from_list(parsed, "group")
            if sub == "tab":
                if len(parsed.args) < 2:
                    raise make_error("INVALID_COMMAND", "用法：gr tab <chat|voice|live|posts|games|info>")
                conv_id, conv = self._current_group_context()
                return self._open_group_tab(str(conv_id), parsed.args[1], parsed, conv=conv)
            if sub == "create":
                return self._group_create(parsed)
            if sub == "edit":
                return self._group_edit(parsed)
            if sub in ("pin", "unpin"):
                return self._group_pin(parsed, sub == "pin")
            if sub == "policy":
                return self._group_policy(parsed)
            if sub == "join":
                return self._group_join(parsed)
            if sub == "requests":
                return self._group_join_requests(parsed)
            if sub in ("approve", "reject"):
                return self._group_join_action(parsed, sub)
            if sub == "members":
                return self._group_members(parsed)
            if sub == "subgroups":
                return self._group_subgroups(parsed)
            if sub in ("role", "kick", "transfer", "leave", "dissolve"):
                return self._group_manage(parsed, sub)
            if sub == "subgroup":
                if len(parsed.args) < 2:
                    raise make_error("INVALID_COMMAND", "用法：gr subgroup <id> | gr subgroup add|rename|mute|delete ...")
                keyword = str(parsed.args[1]).lower()
                if keyword in ("add", "rename", "mute", "delete"):
                    return self._group_subgroup_manage(parsed, keyword)
                page = self._open_group_subgroup(parsed, parsed.args[1])
                extra = [str(item) for item in parsed.args[2:]]
                if extra:
                    page = self._send_on_opened_group(page, "chat", extra)
                return page
            raise make_error(
                "INVALID_COMMAND",
                "用法：gr | gr open <群id> <tab> | gr tab <tab> | gr subgroup <id>",
            )
        groups = self._list_conversations("group")
        badges = self._fetch_badges()
        if hasattr(self.page_factory, "build_groups"):
            page = self._factory_call("build_groups", groups, badges)
        else:
            page = self._factory_call("build_home", groups, badges)
        page = self._decorate(
            page,
            route="/groups",
            title="群列表",
            data={
                "view": "groups",
                "groups": groups,
                "badges": dict(badges),
                "refresh_command": "gr",
            },
            badges=badges,
        )
        page = self._add_page_footer_hint(
            page, "群管理: gr create <名称> · gr edit <id> · gr policy public|application · gr pin <id>"
        )
        return self._navigate(page)

    def _cmd_chats(self, parsed: ParsedCommand) -> Page:
        if parsed.args:
            if parsed.args[0].lower() != "open":
                raise make_error(
                    "INVALID_COMMAND",
                    "用法：chats open <用户id> [text|image <内容/路径>]",
                )
            if len(parsed.args) < 2:
                raise make_error("INVALID_COMMAND", "用法：chats open <用户id>")
            return self._open_chats_target(parsed.args[1], parsed)
        return self._messages_private(parsed)

    # ------------------------------------------------------------------
    # Phase 2: message center / hubs / profile / search / favorites
    # ------------------------------------------------------------------
    def _cmd_messages(self, parsed: ParsedCommand) -> Page:
        args = [str(arg).lower() for arg in parsed.args]
        raw_head = str(getattr(parsed, "raw", "") or "").strip().lstrip("/").split()
        head = raw_head[0].lower() if raw_head else ""
        if head == "mf":
            if args and args[0] == "open":
                return self._messages_open(
                    parsed, args[1] if len(args) > 1 else None, force_index=True
                )
            return self._messages_friends(parsed)
        if not args:
            return self._messages_private(parsed)
        sub = args[0]
        if sub in ("friends", "好友"):
            return self._messages_friends(parsed)
        if sub in ("requests", "认证", "request"):
            return self._messages_requests(parsed)
        if sub in ("private", "私信", "chat", "私聊"):
            return self._messages_private(parsed)
        if sub == "open":
            return self._messages_open(parsed)
        if sub in ("pin", "unpin"):
            return self._messages_pin(parsed, pinned=sub == "pin")
        if sub == "remove":
            return self._messages_remove(parsed)
        if sub in ("accept", "reject"):
            return self._request_action(parsed, "accept" if sub == "accept" else "reject")
        if sub == "notice":
            if len(args) >= 2 and args[1] == "read":
                return self._request_action(parsed, "read")
            raise make_error("INVALID_COMMAND", "用法：m notice read <请求id>")
        raise make_error(
            "INVALID_COMMAND",
            "用法：m | m friends | m requests | m open <用户id> | m open #<好友行号> | "
            "mf open <好友行号> | m accept <请求id> | m reject <请求id>",
        )

    def _open_from_list(self, parsed: ParsedCommand, kind: str) -> Page:
        args = list(parsed.args)
        if not args or args[0].lower() != "open":
            raise make_error("INVALID_COMMAND", "缺少 open")
        if len(args) < 2:
            raise make_error("INVALID_COMMAND", "缺少目标会话")
        target = args[1]
        if kind == "group":
            tab = args[2].lower() if len(args) > 2 else "chat"
            extra = [str(item) for item in args[3:]]
            if extra and parsed.options.get("text") is not None:
                raise make_error(
                    "INVALID_COMMAND",
                    "gr open 不能同时使用位置内容与 --text；二选一",
                )
            page = self._open_group_tab(target, tab, parsed)
            if extra:
                page = self._send_on_opened_group(page, tab, extra)
            return page
        conv = self._resolve_conversation(target, expected_kind=kind)
        page = self._build_conversation_page(conv, push=False)
        text = parsed.options.get("text")
        if text:
            page = self._send_text_on_page(page, text)
        return self._navigate(page)

    def _cmd_open(self, parsed: ParsedCommand) -> Page:
        if not parsed.args:
            raise make_error(
                "INVALID_COMMAND",
                "用法：open <id>（按 ID 类型自动识别）或 m open <用户id> / p open <帖子id> / "
                "v open <语音房id> / l open <直播间id> / g open <桌游室id> / s open <搜索结果>。",
            )
        target = str(parsed.args[0])
        page = self._state.current
        data = dict(page.data or {}) if page is not None else {}
        view = str(data.get("view") or "")
        # An object whose row is already on the current page keeps the meaning
        # that page gave it (voice studio -> voice room, group posts -> post...).
        page_target = self._open_target_on_current_page(target, parsed, view, data)
        if page_target is not None:
            return page_target
        if view in ("messages", "messages_private", "friends", "requests"):
            return self._messages_open(parsed, target)
        if view == "search":
            return self._open_search_result(target, parsed)
        if view == "favorites":
            return self._open_favorite(target, parsed)
        # A typed list page defines what `open <id>` means even when the row is
        # not on this page: `p` then `open 10` is a post, not a conversation
        # that happens to share the numeric id.  Public user ids are not
        # numeric (`u2`, `V7XW8J8V`), so they still fall through to a profile.
        numeric = target.isdigit()
        if numeric and view in ("voice", "voice_room", "voice_studio", "group_voice"):
            return self._open_voice_room(target, parsed)
        if numeric and view in ("live", "live_room", "live_studio", "group_live"):
            return self._open_live_room(target, parsed)
        if numeric and view in ("games", "game_room", "group_games"):
            return self._open_game_room(target, parsed)
        if numeric and view in ("posts", "posts_mine", "user_posts", "group_posts", "post"):
            return self._open_post(target, parsed)
        known = self._open_known_object(target, parsed)
        if known is not None:
            return known
        # A short public id such as V7XW8J8V is always a user id.  Never
        # reinterpret it as a room/row number because of the current page.
        if not target.isdigit():
            return self._open_user_profile(target, parsed)
        conv = self._resolve_conversation(target)
        page = self._build_conversation_page(conv, push=False)
        text = parsed.options.get("text")
        if text:
            page = self._send_text_on_page(page, text)
        return self._navigate(page)

    def _open_target_on_current_page(
        self, target: str, parsed: ParsedCommand, view: str, data: dict
    ) -> Page | None:
        """Open `target` with the meaning its row has on the current page."""
        payload = data.get("payload") if isinstance(data.get("payload"), dict) else {}

        def rows(*sources: str) -> list[dict]:
            found: list[dict] = []
            for source in sources:
                for container in (data, payload):
                    value = container.get(source) if isinstance(container, dict) else None
                    if isinstance(value, list):
                        found.extend(row for row in value if isinstance(row, dict))
                    elif isinstance(value, dict):
                        for key in ("items", "data", "results"):
                            inner = value.get(key)
                            if isinstance(inner, list):
                                found.extend(row for row in inner if isinstance(row, dict))
            return found

        def match(rows_: list[dict], *keys: str) -> dict | None:
            for row in rows_:
                for key in ("id",) + keys:
                    if row.get(key) is not None and str(row.get(key)) == target:
                        return row
            return None

        if view in ("voice", "voice_room", "voice_studio", "group_voice"):
            if match(rows("rooms"), "room_id"):
                return self._open_voice_room(target, parsed)
        if view in ("live", "live_room", "live_studio", "group_live"):
            if match(rows("rooms"), "room_id"):
                return self._open_live_room(target, parsed)
        if view in ("games", "game_room", "group_games"):
            if match(rows("rooms"), "room_id"):
                return self._open_game_room(target, parsed)
        if view in ("posts", "posts_mine", "user_posts", "group_posts", "post", "user_profile"):
            if match(rows("posts", "items"), "post_id"):
                return self._open_post(target, parsed)
        if view == "groups":
            found = match(rows("groups"),)
            if found:
                return self._open_group_tab(str(found.get("id") or target), "chat", parsed, conv=found)
        if view in ("messages", "messages_private", "friends", "requests"):
            if match(rows("conversations", "friends", "requests", "items"), "open_id", "peer_user_id"):
                return self._messages_open(parsed, target)
        if view == "search":
            results = data.get("results") if isinstance(data.get("results"), dict) else {}
            for value in results.values():
                if match([row for row in value if isinstance(row, dict)] if isinstance(value, list) else [], "target_id"):
                    return self._open_search_result(target, parsed)
        if view == "favorites":
            if match(rows("items"), "favorite_id", "target_id"):
                return self._open_favorite(target, parsed)
        return None

    def _open_known_object(self, target: str, parsed: ParsedCommand) -> Page | None:
        """Resolve `open <id>` from the id itself, not from the current page.

        Conversation ids are checked across both kinds first (a group id is a
        conversation id, not a user id); user ids still fall through to the
        profile branch unchanged.
        """
        for kind in ("group", "private"):
            for conv in self._list_conversations(kind):
                conv_id = conv.get("id") or conv.get("conversation_id")
                if conv_id is None or str(conv_id) != target:
                    continue
                if kind == "group":
                    return self._open_group_tab(target, "chat", parsed, conv=conv)
                detail = self._conversation_detail(target, fallback=conv)
                return self._navigate(self._build_conversation_page(detail, push=False))
        return None

    def _back_route(self, current: Page | None) -> str:
        """Logical breadcrumb parent for the current page (never history order)."""
        if current is None:
            return ""
        route = str(current.route or "")
        data = dict(current.data or {})
        origin = str(data.get("origin_route") or "")
        if route.startswith("/group/"):
            parts = route.strip("/").split("/")
            group_id = parts[1] if len(parts) > 1 else ""
            tab = parts[2] if len(parts) > 2 else "chat"
            if not group_id:
                return "/groups"
            if tab == "edit":
                return f"/group/{group_id}/info"
            return "/groups" if tab == "chat" else f"/group/{group_id}/chat"
        if route.startswith("/chat/"):
            return "/messages"
        if route.startswith("/posts/") and route != "/posts":
            return "/posts"
        if route == "/posts":
            return origin or "/home"
        if route.startswith("/user/"):
            return origin or "/home"
        if route.startswith("/profile"):
            return "/me"
        if route == "/me":
            return "/home"
        if route.startswith("/messages/"):
            return "/messages"
        if route in ("/messages", "/chats"):
            return origin or "/home"
        if route.startswith("/voice/"):
            return "/voice"
        if route == "/voice":
            return "/home"
        if route.startswith("/live/"):
            return "/live"
        if route == "/live":
            return "/home"
        if route.startswith("/games/"):
            return "/games"
        if route == "/games":
            return "/home"
        if route == "/search":
            return origin or "/home"
        if route == "/help":
            return origin or "/home"
        if route.startswith("/favorites"):
            return origin or "/home"
        if route == "/groups":
            return "/home"
        return ""

    def _reopen_route(self, route: str, parsed: ParsedCommand) -> Page | None:
        """Reopen a page from its route (used when the stack lacks the parent)."""
        route = str(route or "")
        if route == "/home":
            return self._cmd_home(parsed)
        if route == "/groups":
            return self._cmd_groups(parsed)
        if route in ("/messages", "/chats"):
            return self._cmd_chats(parsed)
        if route == "/messages/friends":
            return self._cmd_messages(parse("m friends"))
        if route == "/messages/requests":
            return self._cmd_messages(parse("m requests"))
        if route == "/posts":
            return self._cmd_posts(parsed)
        if route == "/favorites":
            return self._cmd_favorites(parsed)
        if route == "/voice":
            return self._cmd_voice(parse("v"))
        if route == "/live":
            return self._cmd_live(parse("l"))
        if route == "/games":
            return self._cmd_games(parse("g"))
        if route == "/me":
            return self._cmd_me(parse("me"))
        if route == "/profile":
            return self._cmd_me(parse("me"))
        if route.startswith("/group/"):
            parts = route.strip("/").split("/")
            if len(parts) >= 2:
                tab = parts[2] if len(parts) > 2 else "chat"
                return self._open_group_tab(parts[1], tab, parsed)
        if route.startswith("/user/"):
            return self._open_user_profile(route.split("/", 2)[2], parsed)
        return None

    def _pop_page_by_route(self, route: str) -> Page | None:
        entries = self._state.stack.entries
        for index in range(len(entries) - 1, -1, -1):
            candidate = entries[index]
            if str(getattr(candidate, "route", "") or "") == route:
                entries.pop(index)
                return candidate
        return None

    def _restore_page(self, page: Page) -> Page:
        restored = copy.deepcopy(page)
        badges = self._fetch_badges()
        self._apply_status(restored, badges)
        restored.data = dict(restored.data or {})
        restored.data["restored"] = True
        return restored

    def _cmd_back(self, parsed: ParsedCommand) -> Page:
        current = self._state.current
        current_route = str(getattr(current, "route", "") or "")
        parent_route = self._back_route(current)
        if parent_route and parent_route != current_route:
            cached = self._pop_page_by_route(parent_route)
            if cached is not None:
                return self._restore_page(cached)
            reopened = self._reopen_route(parent_route, parsed)
            if reopened is not None:
                return reopened
        # Last resort: walk the stack, but only accept a strict parent route.
        entries = self._state.stack.entries
        while entries:
            candidate = entries.pop()
            candidate_route = str(getattr(candidate, "route", "") or "")
            if candidate_route == parent_route:
                return self._restore_page(candidate)
            if candidate_route == current_route:
                continue
        raise make_error("NOT_FOUND", "没有可返回的页面")

    def _cmd_refresh(self, parsed: ParsedCommand) -> Page:
        page = self._state.current
        if page is None:
            return self._cmd_home(parsed)
        data = page.data or {}
        refresh = data.get("refresh_command")
        if refresh:
            return self._dispatch(parse(str(refresh)))
        route = page.route or ""
        if route == "/home":
            return self._cmd_home(parsed)
        if route == "/groups":
            return self._cmd_groups(parsed)
        if route in ("/messages", "/chats"):
            return self._cmd_chats(parsed)
        if route.startswith("/group/") or route.startswith("/chat/"):
            return self._reload_page(page)
        if data.get("view") == "post":
            return self._open_post(data.get("post_id"), parsed)
        return self._cmd_status(parsed)

    # ------------------------------------------------------------------
    # Phase 2: shared lookup / hub helpers
    # ------------------------------------------------------------------
    GROUP_TABS = ("chat", "voice", "live", "posts", "games", "info")
    VOICE_FILTERS = ("all", "public", "friends", "active", "occupied", "mine")
    LIVE_FILTERS = ("all", "live", "public", "friends", "idle", "offline", "mine")
    POST_FILTERS = ("all", "hot", "public", "friends", "mine")
    GAME_FILTERS = ("all", "public", "friends", "mine", "waiting", "playing")
    FAVORITE_TYPES = ("all", "message", "post", "live", "voice", "game")
    SEARCH_TYPES = ("all", "user", "group", "post", "live", "voice", "game")

    _SENSITIVE_KEYS = {
        "stream_key",
        "streamkey",
        "rtmp",
        "rtmp_url",
        "rtmpurl",
        "stream_url",
        "streamurl",
        "hls",
        "hls_url",
        "flv",
        "flv_url",
        "push_url",
        "play_url",
        "livekit",
        "livekit_token",
        "signed_url",
        "signature",
        "secret",
        "password",
        "access_token",
        "refresh_token",
        "token",
    }

    def _is_sensitive_key(self, key: Any) -> bool:
        name = str(key or "").strip().lower()
        if name in self._SENSITIVE_KEYS:
            return True
        return any(
            fragment in name
            for fragment in (
                "stream_key",
                "rtmp",
                "livekit",
                "signed_url",
                "signature",
                "push_url",
                "play_url",
                "access_token",
                "refresh_token",
            )
        )

    def _sanitize_data(self, value: Any) -> Any:
        """Strip stream keys / signed media URLs from Page.data before storage.

        Page.data is serialised by MCP page_to_dict; a room dict straight from
        the live API may still carry stream_key / rtmp / livekit fields.  They
        must never reach the Page (or logs).  Builders already rendered their
        text from safe fields, so dropping these keys here is lossless.
        """
        if isinstance(value, dict):
            cleaned: dict[str, Any] = {}
            for key, item in value.items():
                if self._is_sensitive_key(key):
                    continue
                cleaned[key] = self._sanitize_data(item)
            return cleaned
        if isinstance(value, list):
            return [self._sanitize_data(item) for item in value]
        if isinstance(value, tuple):
            return tuple(self._sanitize_data(item) for item in value)
        return value

    def _with_actions(self, page: Page, extra: list[str]) -> list[str]:
        actions = list(page.actions or [])
        actions.extend(extra)
        data = page.data or {}
        if data.get("has_more") is False and data.get("view") != "chat":
            actions = [a for a in actions if str(a).split(" ", 1)[0] != "n"]
        return self._slim_actions(actions)

    def _slim_actions(self, actions: Any) -> list[str]:
        """Short, slash-free action hints (root Phase 2 display rule).

        Builders may carry long examples (create --title ... --content ...);
        the runtime keeps the command head so the hint stays actionable and
        caps the list so a page never dumps a wall of commands.
        """
        out: list[str] = []
        simple_seen: set[str] = set()
        for action in normalize_actions(actions):
            text = action
            if "逐级叠加" in text:
                continue
            head = text.split(" ", 1)[0] if text else ""
            if head in ("b", "r", "n", "q", "h", "?") and head in simple_seen:
                continue
            if text.startswith("gr open ") and ("|" in text or len(text) > 28):
                text = "gr open <群id> <tab>"
            # User-visible hints never carry long option examples; keep only
            # the command head ("v create", "p edit", "mixed", ...).  Commands
            # whose flags are the actual contract stay executable: --yes
            # confirmations and the create/edit form fields.
            keep_full = text.endswith(" --yes") or text.startswith(
                ("v create --name", "g create --name", "me edit --avatar", "p comment --image")
            ) or (text.startswith("gr edit ") and ("--name" in text or "--description" in text))
            if " --" in text and not keep_full:
                # Sharing requires a target; keep the flag visible instead of
                # reducing it to the non-executable bare `p share`.
                if text.startswith(("p share --to", "g share --to", "v share --to", "l share --to")):
                    text = text.split(" --", 1)[0].strip() + " --to <用户id|群id>"
                else:
                    text = text.split(" --", 1)[0].strip()
            if len(text) > 32 and not keep_full:
                parts = text.split(" ")
                if len(parts) > 2:
                    text = " ".join(parts[:2])
            merged = False
            for index, existing in enumerate(out):
                if existing == text:
                    merged = True
                    break
                if existing.startswith(text + " ") or text.startswith(existing + " "):
                    # Keep the variant that shows required syntax, e.g.
                    # "p comment <内容>" over a bare "p comment".
                    if len(text) > len(existing):
                        out[index] = text
                    merged = True
                    break
            if not merged and text:
                out.append(text)
                if head in ("b", "r", "n", "q", "h", "?"):
                    simple_seen.add(head)
        # The group tab hint is easy to lose when a page has many commands;
        # keep it visible while still capping the overall hint length.
        tab_actions = [item for item in out if item.startswith("gr open ")]
        back_actions = [item for item in out if item.split(" ", 1)[0] == "b"]
        priority = tab_actions + back_actions
        if priority:
            out = priority + [
                item
                for item in out
                if item not in priority
            ]
        return out

    def _strip_layer_hints(self, page: Page) -> None:
        """Remove builder-level layering hints; the REPL/help keeps exactly one."""
        if page.route == "/help":
            return
        data = dict(page.data or {})

        def clean(lines: Any) -> list[str]:
            return [
                str(line)
                for line in (lines or [])
                if "逐级叠加" not in str(line)
            ]

        for key in ("footer", "subheader", "header"):
            if isinstance(data.get(key), list):
                data[key] = clean(data[key])
        blocks = data.get("_blocks")
        if isinstance(blocks, list):
            kept: list[dict] = []
            for block in blocks:
                if isinstance(block, dict) and block.get("kind") == "line" and "逐级叠加" in str(block.get("text") or ""):
                    continue
                kept.append(block)
            data["_blocks"] = kept
        page.data = data
        if page.text and "逐级叠加" in page.text:
            page.text = "\n".join(
                line for line in page.text.splitlines() if "逐级叠加" not in line
            )

    def _append_notice(self, page: Page, message: str) -> Page:
        message = str(message or "").strip()
        if not message:
            return page
        page.data = dict(page.data or {})
        page.data["notice"] = message
        blocks = list(page.data.get("_blocks") or [])
        blocks.append({"kind": "line", "text": f"（{message}）"})
        page.data["_blocks"] = blocks
        try:
            from ..render.text import compose_page_text

            page.text = compose_page_text(page, width=int(page.data.get("_width") or self.width))
        except Exception:
            page.text = (page.text or "") + "\n" + message
        return page

    def _confirm_required(self, parsed: ParsedCommand, message: str) -> Page | None:
        """Return a preview page unless `--yes` was explicitly passed."""
        if "yes" in parsed.flags:
            return None
        current = self._state.current
        page = copy.deepcopy(current) if current is not None else Page()
        return self._append_notice(page, message)

    def _api(self, name: str) -> Callable[..., Any] | None:
        method = getattr(self.client, name, None)
        return method if callable(method) else None

    def _require_api(self, name: str) -> Callable[..., Any]:
        method = self._api(name)
        if method is None:
            raise make_error("API_ERROR", f"API 客户端未实现 {name}（Phase 2 接口未接入）")
        return method

    def _call_api(self, method_name: str, *args: Any, **kwargs: Any) -> Any:
        return self._call_builder(self._require_api(method_name), *args, **kwargs)

    def _call_builder(self, builder: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
        """Call a page builder/API method, dropping unsupported keyword args."""
        filtered: dict[str, Any] = dict(kwargs)
        try:
            signature = inspect.signature(builder)
        except (TypeError, ValueError):
            return builder(*args, **filtered)
        params = signature.parameters
        if not any(p.kind is inspect.Parameter.VAR_KEYWORD for p in params.values()):
            allowed = {
                key
                for key, p in params.items()
                if p.kind in (inspect.Parameter.POSITIONAL_OR_KEYWORD, inspect.Parameter.KEYWORD_ONLY)
            }
            filtered = {key: value for key, value in filtered.items() if key in allowed}
        return builder(*args, **filtered)

    def _factory_optional(self, name: str) -> Callable[..., Any] | None:
        builder = getattr(self.page_factory, name, None)
        return builder if callable(builder) else None

    def _factory_make(self, name: str, *args: Any, **kwargs: Any) -> Page:
        builder = self._factory_optional(name)
        if builder is None:
            # A not-yet-installed page family must fail this command only; it
            # must never crash the persistent runtime or unrelated pages.
            raise make_error("UNSUPPORTED", f"页面尚未实现：{name}")
        page = self._call_builder(builder, *args, **kwargs)
        return page if isinstance(page, Page) else Page()

    def _rows(self, value: Any) -> list[dict]:
        if isinstance(value, list):
            return [dict(row) for row in value if isinstance(row, dict)]
        if isinstance(value, dict):
            for key in ("results", "items", "data", "rows", "list"):
                rows = value.get(key)
                if isinstance(rows, list):
                    return [dict(row) for row in rows if isinstance(row, dict)]
        return []

    def _paged(self, value: Any) -> tuple[list[dict], bool, str | None]:
        rows = self._rows(value)
        if isinstance(value, dict):
            return rows, bool(value.get("has_more")), value.get("next_cursor")
        return rows, False, None

    def _choice(self, value: Any, allowed: tuple[str, ...], label: str, default: str = "all") -> str:
        text = str(value or default).strip().lower()
        if text not in allowed:
            raise make_error("INVALID_COMMAND", f"{label} 只能是 {'|'.join(allowed)}")
        return text

    def _filter_value(
        self,
        parsed: ParsedCommand,
        allowed: tuple[str, ...],
        *,
        default: str = "all",
        positional: bool = True,
    ) -> str:
        raw = parsed.options.get("filter") or parsed.options.get("type")
        if raw is None and positional and parsed.args:
            candidate = str(parsed.args[0]).lower()
            if candidate in allowed:
                raw = candidate
        return self._choice(raw, allowed, "筛选", default=default)

    def _quote_token(self, value: Any) -> str:
        text = str(value if value is not None else "")
        if not text:
            return '""'
        if any(ch.isspace() for ch in text) or '"' in text:
            return '"' + text.replace('"', '\\"') + '"'
        return text

    def _id_of(self, row: Any) -> str | None:
        if not isinstance(row, dict):
            return None
        for key in ("id", "conversation_id", "room_id", "post_id", "game_id", "user_id", "favorite_id"):
            value = row.get(key)
            if value is not None and value != "":
                return str(value)
        target = row.get("target")
        if isinstance(target, dict) and target.get("id") is not None:
            return str(target["id"])
        return None

    def _page_has_list(self, page: Page | None, *keys: str) -> list[dict]:
        data = (page.data or {}) if page is not None else {}
        for key in keys:
            rows = data.get(key)
            if isinstance(rows, list):
                return [dict(row) for row in rows if isinstance(row, dict)]
        return []

    def _validated_open_target(self, target: Any, rows: list[dict], label: str) -> str:
        text = str(target if target is not None else "").strip()
        if not text:
            raise make_error("INVALID_COMMAND", f"缺少{label} id")
        for row in rows or []:
            if str(row.get("id") or row.get("room_id") or row.get("post_id") or "") == text:
                return text
        if not text.isdigit() and not __import__("re").match(r"^[A-Za-z]+\d+$", text):
            raise make_error("INVALID_COMMAND", f"{label} id 必须是数字")
        return self._resolve_open_target(text, rows)

    def _resolve_open_target(self, target: Any, rows: list[dict]) -> str:
        """Resolve an explicit target by immutable backend primary key."""
        text = str(target if target is not None else "").strip()
        if not text:
            raise make_error("INVALID_COMMAND", "缺少目标 id")
        for row in rows or []:
            for key in ("id", "conversation_id", "room_id", "post_id", "game_id", "open_id"):
                value = row.get(key)
                if value is not None and str(value) == text:
                    return str(value)
        return text

    def _resolve_list_target(
        self,
        target: Any,
        rows: list[dict],
        label: str,
        id_keys: tuple[str, ...] = ("id",),
    ) -> str:
        text = str(target if target is not None else "").strip()
        if not text:
            raise make_error("INVALID_COMMAND", f"缺少{label}")
        # Numeric targets are primary keys, never row positions: lists are
        # ordered by activity and their order can change at any time.
        for row in rows:
            for key in ("open_id", "peer_user_id", *id_keys, "id"):
                value = row.get(key)
                if value is not None and value != "" and str(value) == text:
                    return str(value)
        return text

    def _list_for_kind(self, kind: str) -> list[dict]:
        """Fetch a list page's backing rows for direct open by id from startup."""
        try:
            if kind == "voice":
                return self._rows(self._call_api("list_voice_rooms", filter="all", limit=50))
            if kind == "live":
                return self._rows(self._call_api("list_live_rooms", filter="all", limit=50))
            if kind == "games":
                return self._rows(self._call_api("list_games", filter="all", limit=50))
            if kind == "posts":
                return self._rows(self._call_api("list_posts", filter="all", limit=50))
            if kind == "favorites":
                return self._rows(self._call_api("list_favorites", limit=50))
        except Exception:
            return []
        return []

    def _group_index(self, conv_id: Any) -> int | None:
        page = self._state.current
        rows = self._page_has_list(page, "groups") if page is not None else []
        if not rows:
            return None
        for index, row in enumerate(rows, start=1):
            if str(row.get("id")) == str(conv_id):
                return index
        return None

    def _group_tab_hint(self, conv_id: Any) -> str:
        # Generic hint; a cached list index can differ from the page the user
        # is on, so never hard-code 1 here.  The renderer prints the tab row.
        return "gr open <群id> <tab>"

    def _home_group_line(self, groups: list[dict]) -> str:
        from ..pages.common import as_int, conversation_title, truncate_display

        parts: list[str] = []
        for row in groups[:6]:
            unread = as_int(row.get("unread_count"))
            dot = "●" if unread else "○"
            title = truncate_display(conversation_title(row, "未命名群"), 12)
            parts.append(f"{dot}{title}({unread})")
        text = "群 " + "  ".join(parts) if parts else "群 0"
        if len(groups) > 6:
            text += f"  +{len(groups) - 6}"
        return text + "   [gr 群列表]"

    def _generic_page(
        self,
        *,
        route: str,
        title: str,
        header: list[str],
        rows: list[str],
        badges: dict,
        actions: list[str],
        empty: str,
        data: dict | None = None,
        footer: list[str] | None = None,
    ) -> Page:
        from ..pages.common import make_page, page_location, page_status, text_block
        from ..render.text import compose_page_text

        blocks = [text_block(row) for row in rows] if rows else [text_block(empty)]
        payload = dict(data or {})
        payload.setdefault("nav", HELP_NAV)
        payload.setdefault("header", list(header))
        payload.setdefault("footer", list(footer or []))
        payload.setdefault("location", page_location(title))
        page = make_page(
            route=route,
            title=title,
            status=page_status(badges),
            actions=actions,
            data=payload,
            blocks=blocks,
        )
        page.text = compose_page_text(page, width=self.width)
        return page

    def _simple_list_row(self, index: int, row: dict) -> str:
        from ..pages.common import as_text, user_display_name

        kind = as_text(row.get("kind") or row.get("type") or "").strip()
        user = row.get("user") or row.get("from_user") or row.get("sender")
        user = user if isinstance(user, dict) else row
        name = user_display_name(user, as_text(row.get("title")) or "未知")
        status = as_text(row.get("status") or row.get("relation") or "")
        message = as_text(row.get("message") or row.get("content") or row.get("preview") or "")
        bits = [f"{index:>2}. {name}"]
        if kind:
            bits.append(f"[{kind}]")
        if status:
            bits.append(status)
        if message:
            bits.append(message)
        return "  ".join(bits)

    # ------------------------------------------------------------------
    # Phase 2: message center
    # ------------------------------------------------------------------
    def _messages_open(
        self, parsed: ParsedCommand, target: Any = None, force_index: bool = False
    ) -> Page:
        page = self._state.current
        data = dict(page.data or {}) if page is not None else {}
        view = str(data.get("view") or "")
        if target is None:
            if len(parsed.args) < 2:
                raise make_error("INVALID_COMMAND", "用法：m open <用户id> 或 mf open <行号>")
            target = parsed.args[1]
        target = str(target).strip()
        if force_index:
            if not target.isdigit():
                raise make_error("INVALID_COMMAND", "用法：mf open <好友行号>（1 起）")
            target = "#" + target
        # `m open` always means "open a private chat with this user id", on
        # every page.  Row-index navigation is explicit-only (`m open #3`) so
        # a user id can never be swallowed by a friends/requests row lookup.
        if not target.startswith("#"):
            return self._open_chats_target(target, parsed)
        row_target = target[1:]
        if not row_target.isdigit():
            raise make_error(
                "INVALID_COMMAND",
                "用法：m open <用户id> 打开私聊；按列表行号请用 m open #3",
            )
        index = int(row_target)
        if force_index:
            rows = self._rows(self._call_api("list_friends"))
            if not (1 <= index <= len(rows)):
                raise make_error("NOT_FOUND", f"没有第 {row_target} 个好友")
            row = rows[index - 1]
            friend = row.get("user") if isinstance(row.get("user"), dict) else row
            user_id = (
                (friend.get("short_id") or friend.get("id"))
                if isinstance(friend, dict)
                else None
            )
            if user_id is not None:
                return self._open_private_with_user(str(user_id), parsed)
            raise make_error("NOT_FOUND", f"第 {row_target} 个好友缺少用户 id")
        if view == "friends":
            rows = self._page_has_list(page, "friends")
            if not rows:
                rows = self._rows(self._call_api("list_friends"))
            if not (1 <= index <= len(rows)):
                raise make_error("NOT_FOUND", f"没有第 {row_target} 个好友")
            row = rows[index - 1]
            friend = row.get("user") if isinstance(row.get("user"), dict) else row
            user_id = (friend.get("short_id") or friend.get("id")) if isinstance(friend, dict) else None
            if user_id is not None:
                try:
                    return self._open_private_with_user(str(user_id), parsed)
                except Exception:
                    pass
            # Fall back to the private conversation list for this index.
            conv = self._resolve_conversation(row_target, expected_kind="private")
            return self._navigate(self._build_conversation_page(conv, push=False))
        if view == "requests":
            rows = self._page_has_list(page, "requests")
            if not rows:
                rows = self._rows(self._call_api("list_requests"))
            if 1 <= index <= len(rows):
                row = rows[index - 1]
                user = row.get("user") or row.get("from_user")
                user_id = (user.get("short_id") or user.get("id")) if isinstance(user, dict) else None
                if user_id is not None:
                    try:
                        return self._open_private_with_user(str(user_id), parsed)
                    except Exception:
                        pass
            # Requests tab can still open a peer chat by immutable user id.
            return self._open_chats_target(row_target, parsed)
        if view == "messages":
            rows = self._page_has_list(page, "conversations")
            if 1 <= index <= len(rows):
                row = rows[index - 1]
                open_id = row.get("open_id") or row.get("peer_user_id")
                if open_id is not None:
                    return self._open_chats_target(str(open_id), parsed)
            for row in rows:
                open_id = row.get("open_id") or row.get("peer_user_id")
                if open_id is not None and str(open_id) == row_target:
                    return self._open_chats_target(str(open_id), parsed)
            return self._open_chats_target(row_target, parsed)
        conv = self._resolve_conversation(row_target, expected_kind="private")
        page = self._build_conversation_page(conv, push=False)
        text = parsed.options.get("text")
        if text:
            page = self._send_text_on_page(page, text)
        return self._navigate(page)

    def _messages_private(self, parsed: ParsedCommand) -> Page:
        conversations = []
        for item in self._list_conversations("private"):
            conv = dict(item or {})
            conv["open_id"] = self._peer_public_id(conv)
            conversations.append(conv)
        badges = self._fetch_badges()
        previous = self._state.current
        origin_route = str(getattr(previous, "route", "") or "")
        page = self._factory_make("build_messages", conversations, badges)
        page = self._decorate(
            page,
            route="/messages",
            title="消息中心",
            data={
                "view": "messages",
                "tab": "private",
                "conversations": conversations,
                "badges": dict(badges),
                "origin_route": origin_route if origin_route not in ("", "/messages") else "",
                "refresh_command": "m",
            },
            badges=badges,
        )
        page.actions = self._with_actions(
            page,
            [
                "m open <用户id>",
                "chats open <用户id> text <内容>",
                "m pin <用户id>",
                "m unpin <用户id>",
                "m remove <用户id>",
                "m friends",
                "m requests",
                "n 下一页",
                "b 返回",
                "? 帮助",
            ],
        )
        return self._navigate(page)

    def _messages_pin(self, parsed: ParsedCommand, *, pinned: bool) -> Page:
        page = self._state.current
        if page is None or (page.data or {}).get("view") != "messages":
            raise make_error("INVALID_COMMAND", "当前页面不是私信列表")
        args = list(parsed.args)
        if len(args) < 2:
            raise make_error("INVALID_COMMAND", f"用法：m {'pin' if pinned else 'unpin'} <用户id>")
        rows = self._page_has_list(page, "conversations")
        target = str(args[1])
        row = next(
            (r for r in rows if str(r.get("open_id") or r.get("peer_user_id") or "") == target),
            None,
        )
        if row is None:
            raise make_error("NOT_FOUND", f"没有用户 {target} 的私信会话")
        conv_id = row.get("id")
        if conv_id is None:
            raise make_error("NOT_FOUND", "会话缺少 id")
        self._call_api("toggle_pin_conversation", str(conv_id), bool(pinned))
        result = self._messages_private(parsed)
        return self._append_notice(result, "已置顶" if pinned else "已取消置顶")

    def _messages_friends(self, parsed: ParsedCommand) -> Page:
        friends = self._rows(self._call_api("list_friends"))
        badges = self._fetch_badges()
        builder = self._factory_optional("build_friends")
        if builder is not None:
            page = self._call_builder(builder, friends, badges, width=self.width)
            page = page if isinstance(page, Page) else Page()
            route = "/messages/friends"
            title = "消息 · 好友"
        else:
            rows = [self._simple_list_row(i, row) for i, row in enumerate(friends, start=1)]
            page = self._generic_page(
                route="/messages/friends",
                title="消息 · 好友",
                header=["消息  私信  [好友]  认证", f"我的好友（{len(friends)}）"],
                rows=rows,
                badges=badges,
                actions=["m 私信", "m requests", "user <id>", "b 返回", "? 帮助"],
                empty="还没有好友，去搜索添加吧",
                data={"view": "friends", "tab": "friends", "friends": friends},
            )
            route = "/messages/friends"
            title = "消息 · 好友"
        page = self._decorate(
            page,
            route=route,
            title=title,
            data={
                "view": "friends",
                "tab": "friends",
                "tab_line": "消息  私信  [好友]  认证",
                "friends": friends,
                "badges": dict(badges),
                "refresh_command": "m friends",
            },
            badges=badges,
        )
        page.actions = self._with_actions(page, ["m 私信", "m requests", "b 返回", "? 帮助"])
        return self._navigate(page)

    def _messages_remove(self, parsed: ParsedCommand) -> Page:
        page = self._state.current
        if page is None:
            raise make_error("NOT_FOUND", "还没有打开任何页面")
        data = dict(page.data or {})
        args = list(parsed.args)
        if len(args) < 2:
            raise make_error("INVALID_COMMAND", "用法：m remove <用户id>")
        target = str(args[1])
        if data.get("view") == "friends":
            rows = self._page_has_list(page, "friends")
            if not rows:
                rows = self._rows(self._call_api("list_friends"))
            row = next((r for r in rows if str((r.get("user") if isinstance(r.get("user"), dict) else r).get("id") or "") == target), None)
            if row is None:
                raise make_error("NOT_FOUND", f"没有用户 {target} 的好友记录")
            user = row.get("user") if isinstance(row.get("user"), dict) else row
            user_id = (user.get("short_id") or user.get("id")) if isinstance(user, dict) else None
            if user_id is None:
                raise make_error("NOT_FOUND", "好友缺少 user id")
            preview = self._confirm_required(
                parsed, f"确认删除好友 {user_id}？加 --yes 执行"
            )
            if preview is not None:
                return preview
            self._call_api("delete_friend", str(user_id))
            result = self._messages_friends(parsed)
            return self._append_notice(result, "已删除好友")
        if data.get("view") == "messages":
            conversations = self._page_has_list(page, "conversations")
            row = next((r for r in conversations if str(r.get("open_id") or r.get("peer_user_id") or "") == target), None)
            if row is None:
                raise make_error("NOT_FOUND", f"没有用户 {target} 的私信会话")
            conv_id = row.get("id")
            if conv_id is None:
                raise make_error("NOT_FOUND", "会话缺少 id")
            preview = self._confirm_required(
                parsed, f"确认将 {target} 的私信会话移出列表？加 --yes 执行"
            )
            if preview is not None:
                return preview
            self._call_api("hide_conversation", str(conv_id))
            result = self._messages_private(parsed)
            return self._append_notice(result, "会话已移出列表")
        raise make_error("INVALID_COMMAND", "当前页面不支持删除")

    def _collect_requests(self) -> list[dict]:
        """Friend requests + group invites + join requests + leave notices."""
        out: list[dict] = []
        sources = (
            ("list_requests", "friend"),
            ("list_invites", "invite"),
            ("list_join_requests", "join"),
            ("list_leave_notices", "leave"),
        )
        for method, kind in sources:
            if self._api(method) is None:
                continue
            try:
                if method == "list_requests":
                    # Web only renders incoming pending friend requests; the
                    # default API also returns sent/accepted history, which
                    # shifts m accept <请求id> onto the wrong row.
                    envelope = self._call_api(
                        method, direction="incoming", status="pending"
                    )
                else:
                    envelope = self._call_api(method)
                rows = self._rows(envelope)
            except Exception:
                rows = []
            for row in rows:
                item = dict(row)
                item.setdefault("kind", kind)
                out.append(item)
        return out

    def _messages_requests(self, parsed: ParsedCommand) -> Page:
        requests = self._collect_requests()
        badges = self._fetch_badges()
        builder = self._factory_optional("build_requests")
        if builder is not None:
            page = self._call_builder(builder, requests, badges, width=self.width)
            page = page if isinstance(page, Page) else Page()
        else:
            rows = [self._simple_list_row(i, row) for i, row in enumerate(requests, start=1)]
            page = self._generic_page(
                route="/messages/requests",
                title="消息 · 认证",
                header=["消息  私信  好友  [认证]", f"待处理 {len(requests)}"],
                rows=rows,
                badges=badges,
                actions=[
                    "m accept <请求id>",
                    "m reject <请求id>",
                    "m notice read <请求id>",
                    "m 私信",
                    "b 返回",
                    "? 帮助",
                ],
                empty="暂无待处理认证消息",
                data={"view": "requests", "tab": "requests", "requests": requests},
            )
        page = self._decorate(
            page,
            route="/messages/requests",
            title="消息 · 认证",
            data={
                "view": "requests",
                "tab": "requests",
                "tab_line": "消息  私信  好友  [认证]",
                "requests": requests,
                "badges": dict(badges),
                "refresh_command": "m requests",
            },
            badges=badges,
        )
        page.actions = self._with_actions(
            page,
            ["m accept <请求id>", "m reject <请求id>", "m notice read <请求id>", "m 私信", "b 返回", "? 帮助"],
        )
        return self._navigate(page)

    def _request_action(self, parsed: ParsedCommand, action: str) -> Page:
        page = self._state.current
        if page is None or (page.data or {}).get("view") != "requests":
            raise make_error("INVALID_COMMAND", "当前页面不是认证消息页")
        args = list(parsed.args)
        if action in ("accept", "reject") and len(args) < 2:
            raise make_error("INVALID_COMMAND", f"用法：m {action} <请求id>")
        if action == "read" and len(args) < 3:
            raise make_error("INVALID_COMMAND", "用法：m notice read <请求id>")
        target = str(args[-1])
        rows = self._page_has_list(page, "requests")
        row = next(
            (item for item in rows if str(item.get("id") or item.get("request_id") or "") == target),
            None,
        )
        if row is None:
            raise make_error("NOT_FOUND", f"没有 id={target} 的认证消息")
        kind = str(row.get("kind") or row.get("request_type") or row.get("type") or "friend")
        request_id = row.get("id") or row.get("request_id")
        if request_id is None:
            raise make_error("NOT_FOUND", "认证消息缺少 id")
        if kind in ("leave", "notice", "leave_notice") and action == "read":
            self._call_api("mark_leave_notice_read", request_id)
        else:
            self._call_api("action_request", kind, request_id, action)
        result = self._messages_requests(parsed)
        return self._append_notice(result, f"已{ {'accept': '同意', 'reject': '拒绝', 'read': '标记已读'}[action] }")

    def _normalize_group_tab(self, value: Any) -> str:
        text = str(value or "chat").strip().lower()
        return {
            "聊天": "chat",
            "语音": "voice",
            "直播": "live",
            "帖子": "posts",
            "桌游": "games",
            "群资料": "info",
            "群聊": "chat",
        }.get(text, text)

    def _current_group_context(self) -> tuple[str, dict]:
        page = self._state.current
        data = dict(page.data or {}) if page is not None else {}
        conv = data.get("conv") if isinstance(data.get("conv"), dict) else {}
        conv_id = data.get("conv_id") or conv.get("id")
        if not conv_id and page is not None:
            parts = [part for part in str(page.route or "").split("/") if part]
            if len(parts) >= 2 and parts[0] == "group":
                conv_id = parts[1]
        if not conv_id:
            raise make_error("INVALID_COMMAND", "当前页面不是群页；先 gr open <群id> 进入群")
        if not conv:
            conv = self._conversation_detail(str(conv_id))
        if self._conv_type(conv) != "group":
            raise make_error("INVALID_COMMAND", "当前会话不是群聊")
        return str(conv_id), conv

    def _group_hint_line(self) -> str:
        return "切换：群切换 gr · 子群切换 gr subgroup <id> · 群页切换 gr tab <tab>"

    def _add_group_hints(self, page: Page) -> Page:
        """Ensure exactly one page-level switch block.

        Phase 2 page builders (chat/group) now append the three switch hints to
        their footer.  If a builder (or a test fake) does not, add that block
        once; never inject a second header/action copy.
        """
        data = dict(page.data or {})
        if data.get("group_hints") is True:
            return page
        footer = list(data.get("footer") or [])
        already = "群切换" in str(page.text or "") or any(
            "群切换" in str(line) for line in footer
        )
        if already:
            return page
        footer.extend(
            [
                "群切换 gr",
                "子群切换 gr subgroup <id>",
                "群页切换 gr tab <tab>",
            ]
        )
        data["footer"] = footer
        page.data = data
        try:
            from ..render.text import compose_page_text

            width = int(data.get("_width") or self.width)
            page.text = compose_page_text(page, width=width)
        except Exception:
            pass
        return page

    def _group_conv(self, target: Any = None) -> tuple[str, dict]:
        if target:
            conv = self._conversation_detail(str(target))
            return str(conv.get("id") or target), conv
        return self._current_group_context()

    def _group_info_page(self, conv_id: str, parsed: ParsedCommand, notice: str | None = None) -> Page:
        page = self._open_group_tab(str(conv_id), "info", parsed)
        if notice:
            page = self._append_notice(page, notice)
        return page

    def _group_create(self, parsed: ParsedCommand) -> Page:
        title = parsed.options.get("title") or (parsed.args[1] if len(parsed.args) > 1 else "")
        if not title:
            raise make_error("INVALID_COMMAND", "用法：gr create <名称> [--member <id>]")
        raw_members = parsed.options.get("member") or ""
        member_ids = [item.strip() for item in str(raw_members).split(",") if item.strip()]
        created = self._call_api("create_group_conversation", str(title), member_ids)
        created = created if isinstance(created, dict) else {}
        conv_id = created.get("id") or created.get("conversation_id")
        if conv_id:
            return self._open_group_tab(str(conv_id), "chat", parsed)
        result = self._cmd_groups(parse("gr"))
        return self._append_notice(result, "群聊已创建")

    def _group_edit(self, parsed: ParsedCommand) -> Page:
        if len(parsed.args) < 2:
            raise make_error(
                "INVALID_COMMAND",
                "用法：gr edit <id> [--name <名称>] [--description <公告>]",
            )
        conv_id, conv = self._group_conv(parsed.args[1])
        aliases = {"name": "title", "description": "announcement"}
        fields: dict[str, Any] = {}
        for key, target in aliases.items():
            value = parsed.options.get(key)
            if value is not None:
                fields[target] = value
        for key in ("title", "announcement", "avatar", "join_policy"):
            value = parsed.options.get(key)
            if value is not None:
                fields[key] = value
        avatar_image = parsed.options.get("avatar-image")
        if avatar_image:
            uploaded = self.client.upload_image(str(avatar_image))
            media_id = self._extract_media_id(uploaded)
            if not media_id:
                raise MediaError(f"群头像上传未返回 media_id：{avatar_image}")
            fields["avatar"] = f"/api/v1/media/{media_id}/content"
        if not fields:
            return self._group_edit_form(conv_id, conv, parsed)
        self._call_api("patch_conversation", conv_id, fields)
        return self._group_info_page(conv_id, parsed, "群资料已更新")

    def _group_edit_form(
        self, conv_id: str, conv: dict, parsed: ParsedCommand
    ) -> Page:
        """Open a short group-profile form instead of a bare usage error."""
        badges = self._fetch_badges()
        name = str(conv.get("title") or conv.get("name") or "（未填写）").strip()
        announcement = str(conv.get("announcement") or "").strip() or "（未填写）"
        rows = [
            f"群名称: {name}",
            f"群公告: {announcement}",
            f"提交: gr edit {conv_id} --name <新名称> --description <新公告>",
        ]
        page = self._generic_page(
            route=f"/group/{conv_id}/edit",
            title="编辑群资料",
            header=["编辑群资料"],
            rows=rows,
            badges=badges,
            actions=[
                f"gr edit {conv_id} --name <新名称>",
                f"gr edit {conv_id} --description <新公告>",
                "b 取消",
                "? 帮助",
            ],
            empty="填写要修改的字段后提交",
            data={
                "view": "group_edit",
                "tab": "edit",
                "conv_id": conv_id,
                "conv": conv,
                "refresh_command": f"gr edit {conv_id}",
            },
        )
        return self._navigate(page)

    def _group_pin(self, parsed: ParsedCommand, pinned: bool) -> Page:
        target = parsed.args[1] if len(parsed.args) > 1 else ""
        conv_id, _ = self._group_conv(target or None)
        self._call_api("toggle_pin_conversation", conv_id, bool(pinned))
        result = self._cmd_groups(parse("gr"))
        return self._append_notice(result, "已置顶" if pinned else "已取消置顶")

    def _group_join(self, parsed: ParsedCommand) -> Page:
        if len(parsed.args) < 2:
            raise make_error("INVALID_COMMAND", "用法：gr join <id> [--message 说明]")
        conv_id = str(parsed.args[1])
        message = parsed.options.get("message") or (parsed.args[2] if len(parsed.args) > 2 else "")
        self._call_api("apply_to_group", conv_id, str(message or ""))
        return self._group_info_page(conv_id, parsed, "已提交入群申请")

    def _group_join_requests(self, parsed: ParsedCommand) -> Page:
        if len(parsed.args) < 2:
            raise make_error("INVALID_COMMAND", "用法：gr requests <id>")
        conv_id = str(parsed.args[1])
        rows: list[dict] = []
        if self._api("list_join_requests") is not None:
            try:
                rows = self._rows(self._call_api("list_join_requests"))
            except Exception:
                rows = []
        rows = [
            dict(row)
            for row in rows
            if str(row.get("group_id") or row.get("conversation_id") or "") in ("", conv_id)
        ]
        display = []
        for index, row in enumerate(rows, start=1):
            user = row.get("user") if isinstance(row.get("user"), dict) else {}
            name = user.get("nickname") or user.get("username") or row.get("user_id") or "未知用户"
            display.append(f"{index}. {name} · {row.get('status') or 'pending'}")
        badges = self._fetch_badges()
        page = self._generic_page(
            route=f"/group/{conv_id}/requests",
            title="入群申请",
            header=[f"群入群申请 · {len(rows)}"],
            rows=display,
            badges=badges,
            actions=["gr approve <n>", "gr reject <n>", "b 返回", "? 帮助"],
            empty="暂无入群申请",
            data={"view": "group_requests", "group_id": conv_id, "requests": rows},
        )
        page = self._decorate(
            page, route=f"/group/{conv_id}/requests", title="入群申请",
            data={"view": "group_requests", "group_id": conv_id, "requests": rows},
            badges=badges,
        )
        return self._navigate(page)

    def _group_join_action(self, parsed: ParsedCommand, action: str) -> Page:
        page = self._state.current
        data = dict(page.data or {}) if page is not None else {}
        if data.get("view") != "group_requests":
            raise make_error("INVALID_COMMAND", "当前页面不是入群申请页")
        if len(parsed.args) < 2:
            raise make_error("INVALID_COMMAND", f"用法：gr {action} <n>")
        rows = data.get("requests") or []
        target = str(parsed.args[1])
        index = int(target) if target.isdigit() else 0
        if not (1 <= index <= len(rows)):
            raise make_error("NOT_FOUND", f"没有第 {target} 条入群申请")
        request_id = rows[index - 1].get("id") or rows[index - 1].get("request_id")
        if request_id is None:
            raise make_error("NOT_FOUND", "入群申请缺少 id")
        self._call_api("action_request", "join", request_id, action)
        conv_id = str(data.get("group_id") or "")
        result = self._group_join_requests(
            type(parsed)(raw=parsed.raw, name=parsed.name, args=["requests", conv_id])
        )
        return self._append_notice(result, "已同意" if action == "approve" else "已拒绝")

    def _group_policy(self, parsed: ParsedCommand) -> Page:
        args = list(parsed.args)
        if len(args) < 2:
            raise make_error("INVALID_COMMAND", "用法：gr policy <public|application> 或 gr policy <id> <public|application>")
        if len(args) >= 3:
            conv_id, _ = self._group_conv(args[1])
            policy = str(args[2]).lower()
        else:
            conv_id, _ = self._current_group_context()
            policy = str(args[1]).lower()
        if policy not in ("public", "application"):
            raise make_error("INVALID_COMMAND", "加入方式只能是 public|application")
        self._call_api("patch_conversation", conv_id, {"join_policy": policy})
        return self._group_info_page(conv_id, parsed, f"加入方式已设为 {policy}")

    def _group_members(self, parsed: ParsedCommand) -> Page:
        target = parsed.args[1] if len(parsed.args) > 1 else ""
        conv_id, _ = self._group_conv(target or None)
        return self._group_info_page(conv_id, parsed)

    def _group_subgroups(self, parsed: ParsedCommand) -> Page:
        target = parsed.args[1] if len(parsed.args) > 1 else ""
        conv_id, _ = self._group_conv(target or None)
        return self._group_info_page(conv_id, parsed)

    def _group_manage(self, parsed: ParsedCommand, action: str) -> Page:
        if action == "dissolve":
            target = parsed.args[1] if len(parsed.args) > 1 else ""
            conv_id, _ = self._group_conv(target or None)
            preview = self._confirm_required(
                parsed, f"确认解散群聊请执行 gr dissolve {conv_id} --yes"
            )
            if preview is not None:
                return preview
            self._call_api("dissolve_group", conv_id)
            result = self._cmd_groups(parse("gr"))
            return self._append_notice(result, "群聊已解散")
        conv_id, _ = self._current_group_context()
        if action == "leave":
            preview = self._confirm_required(parsed, "确认退出群聊请执行 gr leave --yes")
            if preview is not None:
                return preview
            self._call_api("leave_group", conv_id)
            result = self._cmd_groups(parse("gr"))
            return self._append_notice(result, "已退出群聊")
        if len(parsed.args) < 2:
            raise make_error("INVALID_COMMAND", f"用法：gr {action} <用户>")
        user_id = self._resolve_group_member(conv_id, parsed.args[1])
        if action == "kick":
            preview = self._confirm_required(
                parsed, f"确认移出成员请执行 gr kick {user_id} --yes"
            )
            if preview is not None:
                return preview
            self._call_api("remove_member", conv_id, user_id)
            return self._group_info_page(conv_id, parsed, "已移出成员")
        if action == "transfer":
            preview = self._confirm_required(
                parsed, f"确认转让群主请执行 gr transfer {user_id} --yes"
            )
            if preview is not None:
                return preview
            self._call_api("transfer_group_owner", conv_id, user_id)
            return self._group_info_page(conv_id, parsed, "已转让群主")
        if action == "role":
            if len(parsed.args) < 3:
                raise make_error("INVALID_COMMAND", "用法：gr role <用户id> <admin|member|owner>")
            role = str(parsed.args[2]).lower()
            if role not in ("owner", "admin", "member"):
                raise make_error("INVALID_COMMAND", "角色只能是 owner|admin|member")
            if role == "owner":
                self._call_api("transfer_group_owner", conv_id, user_id)
                return self._group_info_page(conv_id, parsed, "已转让群主")
            self._call_api("set_member_role", conv_id, user_id, role)
            return self._group_info_page(conv_id, parsed, f"已设为 {role}")
        raise make_error("INVALID_COMMAND", f"未知群操作：{action}")

    def _my_group_role(self, conv: dict) -> str:
        role = str(conv.get("my_role") or "").strip().lower()
        if role in ("owner", "admin", "member"):
            return role
        me = str(self._current_user_id() or "")
        if me and str(conv.get("owner_id") or "") == me:
            return "owner"
        for member in conv.get("members") or []:
            if not isinstance(member, dict):
                continue
            user = member.get("user") if isinstance(member.get("user"), dict) else member
            if isinstance(user, dict) and str(user.get("id") or "") == me:
                member_role = str(member.get("role") or user.get("role") or "").lower()
                if member_role in ("owner", "admin", "member"):
                    return member_role
        return "member"

    def _resolve_group_member(self, conv_id: str, target: Any) -> str:
        text = str(target if target is not None else "").strip()
        members: list[dict] = []
        try:
            members = self._rows(self._call_api("list_conversation_members", conv_id, limit=50))
        except Exception:
            members = []
        if not members:
            try:
                conv = self._conversation_detail(conv_id)
                members = [dict(row) for row in (conv.get("members") or []) if isinstance(row, dict)]
            except Exception:
                members = []
        return self._resolve_member_id(members, text)

    def _group_subgroup_manage(self, parsed: ParsedCommand, keyword: str) -> Page:
        conv_id, _ = self._current_group_context()
        subgroups = self._page_has_list(self._state.current, "subgroups")
        if not subgroups:
            subgroups = self._fetch_subgroups(conv_id)
        if keyword == "add":
            name = parsed.options.get("name") or (parsed.args[2] if len(parsed.args) > 2 else "")
            if not name:
                raise make_error("INVALID_COMMAND", "用法：gr subgroup add <名称>")
            self._call_api("create_subgroup", conv_id, str(name))
            return self._group_info_page(conv_id, parsed, f"已创建子群「{name}」")
        if len(parsed.args) < 3:
            raise make_error("INVALID_COMMAND", f"用法：gr subgroup {keyword} <子群id> ...")
        index = self._subgroup_index(subgroups, parsed.args[2])
        subgroup = subgroups[index - 1]
        subgroup_id = subgroup.get("id")
        if subgroup_id is None:
            raise make_error("NOT_FOUND", "子群缺少 id")
        if keyword == "rename":
            name = parsed.options.get("name") or (parsed.args[3] if len(parsed.args) > 3 else "")
            if not name:
                raise make_error("INVALID_COMMAND", "用法：gr subgroup rename <子群id> <名称>")
            self._call_api("update_subgroup", conv_id, subgroup_id, name=str(name))
            return self._group_info_page(conv_id, parsed, f"子群已重命名为「{name}」")
        if keyword == "mute":
            mode = str(parsed.args[3]).lower() if len(parsed.args) > 3 else "on"
            muted = mode not in ("off", "0", "unmute", "false")
            self._call_api("update_subgroup", conv_id, subgroup_id, muted=muted)
            return self._group_info_page(conv_id, parsed, "子群已禁言" if muted else "子群已解除禁言")
        if keyword == "delete":
            self._call_api("delete_subgroup", conv_id, subgroup_id)
            return self._group_info_page(conv_id, parsed, "子群已删除")
        raise make_error("INVALID_COMMAND", f"未知子群操作：{keyword}")

    def _subgroup_index(self, subgroups: list[dict], target: Any) -> int:
        text = str(target if target is not None else "").strip()
        for pos, subgroup in enumerate(subgroups, start=1):
            if str(subgroup.get("id")) == text:
                return pos
        raise make_error("NOT_FOUND", f"没有子群 id={target}")

    def _open_group_subgroup(self, parsed: ParsedCommand, target: Any) -> Page:
        conv_id, conv = self._current_group_context()
        page = self._state.current
        data = dict(page.data or {}) if page is not None else {}
        subgroups = self._page_has_list(page, "subgroups")
        if not subgroups:
            subgroups = self._fetch_subgroups(conv_id)
        if not subgroups:
            raise make_error("NOT_FOUND", "当前群没有子群")
        text = str(target if target is not None else "").strip()
        subgroup = next(
            (row for row in subgroups if str(row.get("id")) == text),
            None,
        )
        if subgroup is None:
            raise make_error("NOT_FOUND", f"没有子群 id={target}")
        subgroup_id = subgroup.get("id")
        if subgroup_id is None:
            raise make_error("NOT_FOUND", "子群缺少 id")
        messages = self._fetch_messages(conv_id, PAGE_HISTORY_LIMIT, subgroup_id)
        result = self._compose_chat(
            conv=conv,
            messages=messages,
            subgroups=subgroups,
            conv_type="group",
            subgroup_id=subgroup_id,
            window_limit=PAGE_HISTORY_LIMIT,
            push=False,
        )
        result = self._apply_home_shell(result, data)
        result.data = dict(result.data or {})
        result.data["tab"] = "chat"
        result.data["subgroup_id"] = subgroup_id
        result.data["refresh_command"] = f"gr subgroup {subgroup_id}"
        result = self._add_group_hints(result)
        return self._navigate(result)

    # ------------------------------------------------------------------
    # Phase 2: group tabs
    # ------------------------------------------------------------------
    def _send_on_opened_group(self, page: Page, tab: str, extra: list[str]) -> Page:
        """One-shot reply: gr open <群id> chat [text|image] <内容/路径>.

        Mirrors chats open <用户id> [text|image] <内容> so an agent can answer
        a group message with one command instead of opening the page first.
        """
        if self._normalize_group_tab(tab) != "chat":
            raise make_error(
                "INVALID_COMMAND",
                "只有 chat 页能直接发消息；其他 tab 请先 gr open <群id> chat",
            )
        msg_type = "text"
        first = extra[0].lower() if extra else ""
        if first in ("text", "image"):
            msg_type = first
            content = " ".join(extra[1:]).strip()
        elif first in ("mixed", "voice", "video", "file", "emoji"):
            raise make_error("UNSUPPORTED", "暂不支持的消息类型：" + first)
        else:
            content = " ".join(extra).strip()
        if not content:
            raise make_error("INVALID_COMMAND", "消息内容为空")
        if msg_type == "text":
            return self._send_text_on_page(page, content)
        uploaded = self.client.upload_image(content)
        media_id = self._extract_media_id(uploaded)
        if not media_id:
            raise MediaError("图片上传未返回 media_id")
        payload: dict[str, Any] = {
            "segments": [{"type": "image", "media_id": str(media_id)}],
            "idempotency_key": uuid.uuid4().hex,
        }
        data = page.data or {}
        if data.get("conv_type") == "group" and data.get("subgroup_id") is not None:
            payload["subgroup_id"] = data.get("subgroup_id")
        return self._send_payload_on_page(page, payload)

    def _open_group_tab(
        self,
        target: str,
        tab: str,
        parsed: ParsedCommand,
        conv: dict | None = None,
    ) -> Page:
        tab = self._normalize_group_tab(tab)
        if tab not in self.GROUP_TABS:
            raise make_error(
                "INVALID_COMMAND",
                "群页 tab 只能是 " + "|".join(self.GROUP_TABS),
            )
        if not isinstance(conv, dict) or not (conv.get("id") or conv.get("conversation_id")):
            conv = self._resolve_conversation(target, expected_kind="group")
        conv_id = str(conv.get("id") or conv.get("conversation_id") or "")
        if not conv_id:
            raise make_error("NOT_FOUND", "群会话缺少 id")
        groups = self._page_has_list(self._state.current, "groups")
        if not groups:
            groups = self._list_conversations("group")
        if tab == "chat":
            page = self._build_conversation_page(conv, push=False)
            page.data = dict(page.data or {})
            page.data["tab"] = "chat"
            page.data["view"] = "chat"
            page.data["groups"] = groups
            page.data["refresh_command"] = f"gr open {conv_id} chat"
            page.actions = self._with_actions(page, [self._group_tab_hint(conv_id)])
            text = parsed.options.get("text")
            if text:
                page = self._send_text_on_page(page, text)
            return self._navigate(page)

        if self._factory_optional("build_group_scene") is None:
            raise make_error("UNSUPPORTED", "页面尚未实现：build_group_scene")
        badges = self._fetch_badges()
        payload: dict[str, Any] = {"conv": conv, "tab": tab}
        if tab == "voice":
            rooms = self._rows(self._call_api(
                "list_voice_rooms", filter="all", group=conv_id, limit=20
            ))
            payload["rooms"] = rooms
        elif tab == "live":
            rooms = self._rows(self._call_api(
                "list_live_rooms", filter="all", group=conv_id, limit=20
            ))
            payload["rooms"] = rooms
        elif tab == "posts":
            posts = self._rows(self._call_api(
                "list_posts", filter="all", group=conv_id, limit=20
            ))
            payload["posts"] = posts
        elif tab == "games":
            rooms = self._rows(self._call_api(
                "list_games", filter="all", group=conv_id, limit=20
            ))
            payload["rooms"] = rooms
        else:  # info
            members = self._fetch_group_members(conv_id, conv)
            payload["members"] = members
            payload["subgroups"] = self._fetch_subgroups(conv_id)
            # Enrich owner display so the info page never falls back to a raw
            # UUID when the member row carries the nickname.
            owner_id = conv.get("owner_id")
            if owner_id is not None and members:
                from ..pages.common import user_display_name

                wanted = str(owner_id)
                for member in members:
                    user = member.get("user") if isinstance(member.get("user"), dict) else member
                    if isinstance(user, dict) and str(user.get("id")) == wanted:
                        conv = dict(conv)
                        conv["owner_name"] = user_display_name(user, wanted)
                        payload["conv"] = conv
                        break

        builder = self._factory_optional("build_group_scene")
        if builder is None:
            raise make_error("UNSUPPORTED", "页面尚未实现：build_group_scene")
        page = self._call_builder(builder, conv, tab, payload, badges, width=self.width)
        page = page if isinstance(page, Page) else Page()
        page = self._decorate(
            page,
            route=f"/group/{conv_id}/{tab}",
            title=page.title or f"群 · {tab}",
            data={
                "view": f"group_{tab}",
                "tab": tab,
                "conv": conv,
                "conv_id": conv_id,
                "conv_type": "group",
                "scene": tab,
                "payload": payload,
                "badges": dict(badges),
                "groups": groups,
                "refresh_command": f"gr open {conv_id} {tab}",
            },
            badges=badges,
        )
        page.actions = self._with_actions(
            page,
            [self._group_tab_hint(conv_id), "b 返回", "r 刷新", "? 帮助"],
        )
        page = self._add_group_hints(page)
        if tab == "info":
            role = self._my_group_role(conv)
            extras = [
                "gr edit <id>",
                "gr members <id>",
                "gr subgroups <id>",
                "gr policy public|application",
            ]
            if role == "admin":
                extras += [
                    "gr role <用户id> <admin|member>",
                    "gr kick <用户id> --yes",
                ]
            elif role == "owner":
                extras += [
                    "gr role <用户id> <admin|member>",
                    "gr kick <用户id> --yes",
                    "gr transfer <用户id> --yes",
                    "gr dissolve --yes",
                ]
            if role != "owner":
                extras.append("gr leave --yes")
            page.actions = self._with_actions(page, extras)
            page = self._add_page_footer_hint(
                page,
                "群管理: gr edit <id> · gr policy public|application · gr members <id> · gr subgroups <id> · gr role <用户id> <角色> · gr kick <用户id> --yes · gr transfer <用户id> --yes · gr leave --yes · gr dissolve --yes",
            )
            page = self._add_page_footer_hint(page, "群头像: gr edit <id> --avatar <URL> | --avatar-image <路径>")
        return self._navigate(page)

    # ------------------------------------------------------------------
    # Phase 2: voice
    # ------------------------------------------------------------------
    def _open_create_form(
        self, kind: str, parsed: ParsedCommand, *, error: str | None = None
    ) -> Page:
        """Open the dedicated create-form builder when it is installed."""
        builders = {
            "voice": (
                "build_voice_create",
                "/voice/create",
                "voice_create",
                "v create --name <名称> --visibility public|friends|group --group <群id>",
            ),
            "live": (
                "build_live_create",
                "/live/create",
                "live_create",
                "l create --title <标题> --description <描述>",
            ),
            "games": (
                "build_game_create",
                "/games/create",
                "game_create",
                "g create --name <名称> --visibility public|friends|group --group <群id>",
            ),
        }
        builder_name, route, view, refresh = builders[kind]
        if self._factory_optional(builder_name) is None:
            return self._create_form_page(kind, error=error, draft=dict(parsed.options))
        badges = self._fetch_badges()
        page = self._factory_make(
            builder_name, dict(parsed.options), badges, error=error
        )
        page = self._decorate(
            page,
            route=route,
            title=page.title or "创建",
            data={"view": view, "create_kind": kind, "refresh_command": refresh},
            badges=badges,
        )
        # Keep the builder's real submit actions; the refresh example carries
        # the --group hint but must not replace them.
        page.actions = self._with_actions(page, [refresh, "b 取消", "? 帮助"])
        if error:
            page.error = error
        return self._navigate(page)

    def _create_form_page(
        self,
        kind: str,
        *,
        error: str | None = None,
        draft: dict[str, Any] | None = None,
    ) -> Page:
        """Show a short create form instead of a bare usage error."""
        draft = dict(draft or {})
        configs = {
            "voice": {
                "route": "/voice/create",
                "title": "创建语音房",
                "fields": ["名称: （必填，≤64）", "可见范围: public / friends / 群"],
                "submit": "v create --name <名称>",
                "action": "v create --name <名称>",
            },
            "live": {
                "route": "/live/create",
                "title": "创建直播间",
                "fields": ["标题: （必填）", "描述: （可选）", "可见范围: public / friends / 群"],
                "submit": "l create --title <标题>",
                "action": "l create --title <标题>",
            },
            "games": {
                "route": "/games/create",
                "title": "创建桌游室",
                "fields": ["名称: （必填）", "可见范围: public / friends / 群"],
                "submit": "g create --name <名称>",
                "action": "g create --name <名称>",
            },
        }
        cfg = configs[kind]
        badges = self._fetch_badges()
        filled_name = str(draft.get("name") or "").strip()
        rows: list[str] = []
        for field in cfg["fields"]:
            if field.startswith("名称:"):
                rows.append(f"名称: {filled_name or '（未填写）'}（必填，≤64）")
            else:
                rows.append(field)
        rows.append(f"提交: {cfg['submit']}")
        page = self._generic_page(
            route=cfg["route"],
            title=cfg["title"],
            header=[cfg["title"]],
            rows=rows,
            badges=badges,
            actions=[cfg["action"], "b 取消", "? 帮助"],
            empty="填写必填项后提交",
            data={"view": f"{kind}_create", "create_kind": kind, "draft": draft},
        )
        page = self._decorate(
            page,
            route=cfg["route"],
            title=cfg["title"],
            data={"view": f"{kind}_create", "create_kind": kind, "draft": draft},
            badges=badges,
        )
        if error:
            page.error = error
        return self._navigate(page)

    def _cmd_voice(self, parsed: ParsedCommand) -> Page:
        args = [str(arg).lower() for arg in parsed.args]
        sub = args[0] if args else ""
        if sub == "open":
            if len(args) < 2:
                raise make_error("INVALID_COMMAND", "用法：v open <id>")
            return self._open_voice_room(args[1], parsed)
        if sub in ("members", "text", "image", "leave", "rejoin", "kick", "transfer"):
            return self._voice_room_action(parsed, sub)
        if sub == "create":
            return self._voice_create(parsed)
        if sub == "delete":
            return self._voice_delete(parsed)
        if sub == "fav":
            return self._favorite_current("voice", parsed)
        if sub == "share":
            return self._share_current("voice", parsed)
        if sub == "studio":
            return self._voice_studio(parsed)
        if sub and sub not in self.VOICE_FILTERS:
            raise make_error(
                "INVALID_COMMAND",
                "用法：v [--filter all|public|friends|active|mine] | v open <id> | "
                "v members|text|image|leave|rejoin|create|delete|kick|transfer|studio",
            )
        filter_name = self._filter_value(parsed, self.VOICE_FILTERS)
        return self._voice_hub(parsed, filter_name)

    def _voice_hub(self, parsed: ParsedCommand, filter_name: str) -> Page:
        if self._factory_optional("build_voice_hub") is None:
            raise make_error("UNSUPPORTED", "页面尚未实现：build_voice_hub")
        self._stop_extra_ws("voice")
        badges = self._fetch_badges()
        envelope = None
        if filter_name in ("all", "public", "friends", "active", "occupied", "mine"):
            envelope = self._call_api(
                "list_voice_rooms", filter=None if filter_name == "all" else filter_name, limit=20
            )
        rows, has_more, cursor = self._paged(envelope)
        page = self._factory_make(
            "build_voice_hub", rows, badges, filter_name=filter_name
        )
        page = self._decorate(
            page,
            route="/voice",
            title=page.title or "语音",
            data={
                "view": "voice",
                "filter": filter_name,
                "rooms": rows,
                "has_more": has_more,
                "next_cursor": cursor,
                "list_kind": "voice",
                "list_filter": filter_name,
                "badges": dict(badges),
                "refresh_command": f"v --filter {filter_name}",
            },
            badges=badges,
        )
        page.actions = self._with_actions(
            page,
            ["v open <id>", "v create", "v studio", "v mine", "n 下一页", "b 返回", "? 帮助"],
        )
        return self._navigate(page)

    def _open_voice_room(
        self, target: Any, parsed: ParsedCommand, *, force_joined: bool = False
    ) -> Page:
        current = self._state.current
        rows = self._page_has_list(current, "rooms") if current is not None else []
        room_id = self._validated_open_target(target, rows, "语音房")
        room = self._call_api("get_voice_room", room_id)
        room = dict(room) if isinstance(room, dict) else {}
        if not room:
            raise make_error("NOT_FOUND", f"语音房不存在：{room_id}")
        if force_joined:
            room.update({"joined": True, "is_member": True, "mine": True})
        me_id = self._current_user_id()
        if me_id:
            room["current_user_id"] = str(me_id)
            room["is_owner"] = str(room.get("owner_id") or "") == str(me_id)
        members = self._rows(self._call_api("list_voice_members", room_id, limit=20))
        members = self._hydrate_member_users(members)
        messages = self._rows(self._call_api("list_voice_messages", room_id, limit=20))
        return self._build_voice_room_page(room, members, messages, parsed)

    def _hydrate_member_users(self, members: list[dict]) -> list[dict]:
        out: list[dict] = []
        for member in members or []:
            row = dict(member)
            user = row.get("user") if isinstance(row.get("user"), dict) else None
            user_id = row.get("user_id") or row.get("id")
            if user is None and user_id is not None:
                try:
                    fetched = self._call_api("get_user", str(user_id))
                    if isinstance(fetched, dict) and fetched:
                        user = fetched
                except Exception:
                    user = None
            if user is not None:
                row["user"] = dict(user)
            out.append(row)
        return out

    def _build_voice_room_page(
        self,
        room: dict,
        members: list[dict],
        messages: list[dict],
        parsed: ParsedCommand | None = None,
        *,
        notice: str | None = None,
    ) -> Page:
        badges = self._fetch_badges()
        room = dict(room or {})
        me_id = self._current_user_id()
        if me_id:
            room["current_user_id"] = str(me_id)
            room["is_owner"] = str(room.get("owner_id") or "") == str(me_id)
        members = self._hydrate_member_users(list(members or []))
        page = self._factory_make("build_voice_room", room, members, messages, badges)
        room_id = str(room.get("id") or room.get("room_id") or "")
        page = self._decorate(
            page,
            route=f"/voice/{room_id}",
            title=page.title or "语音房",
            data={
                "view": "voice_room",
                "room": room,
                "room_id": room_id,
                "members": members,
                "messages": messages,
                "badges": dict(badges),
                "refresh_command": f"v open {room_id}",
            },
            badges=badges,
        )
        # Builder owns role/join-state actions; runtime only fills common hints.
        page.actions = self._with_actions(page, ["b 返回", "? 帮助"])
        if notice:
            page = self._append_notice(page, notice)
        page = self._add_page_footer_hint(page, "收藏: v fav · 分享: v share --to <用户id|群id>")
        self._ensure_voice_ws(room_id)
        self._mark_page_media(page)
        return self._navigate(page)

    def _voice_room(self, parsed: ParsedCommand) -> dict:
        page = self._state.current
        data = dict(page.data or {}) if page is not None else {}
        room = data.get("room")
        if data.get("view") != "voice_room" or not isinstance(room, dict):
            raise make_error("INVALID_COMMAND", "当前页面不是语音房")
        return dict(room, id=data.get("room_id") or room.get("id"))

    def _voice_room_action(self, parsed: ParsedCommand, action: str) -> Page:
        room = self._voice_room(parsed)
        room_id = str(room.get("id") or room.get("room_id") or "")
        if action == "members":
            members = self._rows(self._call_api("list_voice_members", room_id, limit=20))
            messages = self._rows(self._call_api("list_voice_messages", room_id, limit=20))
            return self._build_voice_room_page(room, members, messages)
        if action in ("text", "image"):
            page = self._state.current
            page_data = dict(page.data or {}) if page is not None else {}
            joined = bool(
                page_data.get("joined")
                or room.get("joined")
                or room.get("is_member")
                or room.get("mine")
            )
            if not joined:
                return self._append_notice(
                    copy.deepcopy(page), "你还没有加入语音房，先 v rejoin 再加入"
                )
            content = parsed.options.get("text") or " ".join(parsed.args[1:])
            segments: list[dict] = []
            if content:
                segments.append({"type": "text", "text": content})
            if action == "image":
                path = parsed.images[0] if parsed.images else (parsed.args[1] if len(parsed.args) > 1 else "")
                if not path:
                    raise make_error("INVALID_COMMAND", "用法：v image <路径>")
                uploaded = self._call_api("upload_image", path)
                media_id = self._extract_media_id(uploaded)
                if not media_id:
                    raise MediaError(f"图片上传未返回 media_id：{path}")
                segments.append({"type": "image", "media_id": media_id})
            if not segments:
                raise make_error("INVALID_COMMAND", "发送内容不能为空")
            payload = {
                "type": "mixed" if action == "image" else "text",
                "segments": segments,
                "content": content,
                "idempotency_key": uuid.uuid4().hex,
            }
            self._call_api("send_voice_message", room_id, payload)
            members = self._rows(self._call_api("list_voice_members", room_id, limit=20))
            messages = self._rows(self._call_api("list_voice_messages", room_id, limit=20))
            return self._build_voice_room_page(room, members, messages)
        if action == "leave":
            preview = self._confirm_required(parsed, "确认离开语音房请执行 v leave --yes")
            if preview is not None:
                return preview
            self._call_api("leave_voice", room_id)
            page = self._voice_hub(parsed, "all")
            return self._append_notice(page, "已离开语音房（未加入音频）")
        if action == "rejoin":
            self._call_api("join_voice", room_id)
            room = dict(room)
            room.update({"joined": True, "is_member": True, "mine": True})
            members = self._rows(self._call_api("list_voice_members", room_id, limit=20))
            messages = self._rows(self._call_api("list_voice_messages", room_id, limit=20))
            return self._build_voice_room_page(room, members, messages, notice="已重新加入语音房")
        if action in ("kick", "transfer"):
            if len(parsed.args) < 2:
                raise make_error("INVALID_COMMAND", f"用法：v {action} <n|user>")
            members = self._page_has_list(self._state.current, "members")
            user_id = self._resolve_member_id(members, parsed.args[1])
            preview = self._confirm_required(
                parsed, f"确认{'移出' if action == 'kick' else '转让'}请执行 v {action} {user_id} --yes"
            )
            if preview is not None:
                return preview
            self._call_api("voice_member_action", room_id, user_id, action)
            members = self._rows(self._call_api("list_voice_members", room_id, limit=20))
            messages = self._rows(self._call_api("list_voice_messages", room_id, limit=20))
            return self._build_voice_room_page(
                room, members, messages, notice=f"已{'移出' if action == 'kick' else '转让'}"
            )
        raise make_error("INVALID_COMMAND", f"未知语音房操作：{action}")

    def _apply_group_scope(self, parsed: ParsedCommand, payload: dict[str, Any]) -> dict[str, Any]:
        """Mirror Web's group-scoped create payloads.

        Web passes `group` when creating from a group tab; selected group ids
        also constrain visibility.  The backend accepts these optional fields.
        """
        group_id = parsed.options.get("group") or parsed.options.get("group_id")
        if group_id:
            gid = str(group_id)
            payload.setdefault("group", gid)
            payload.setdefault("visibility", "group")
            payload.setdefault("allowed_group_ids", [gid])
        return payload

    def _voice_create(self, parsed: ParsedCommand) -> Page:
        name = parsed.options.get("name") or (parsed.args[1] if len(parsed.args) > 1 else "")
        if not name:
            error = (
                "名称必填，语音房未创建；已填字段已保留。"
                if parsed.options
                else None
            )
            return self._open_create_form("voice", parsed, error=error)
        visibility = str(parsed.options.get("visibility") or "").lower()
        if visibility == "group" and not (
            parsed.options.get("group") or parsed.options.get("group_id")
        ):
            return self._open_create_form(
                "voice",
                parsed,
                error="可见群必填，语音房未创建；已填字段已保留。",
            )
        payload: dict[str, Any] = {"name": str(name), "idempotency_key": uuid.uuid4().hex}
        for key in ("visibility", "topic", "description"):
            if key in parsed.options:
                payload[key] = parsed.options[key]
        self._apply_group_scope(parsed, payload)
        created = self._call_api("create_voice_room", payload)
        created = created if isinstance(created, dict) else {}
        room_id = self._extract_media_id(created) or created.get("id") or created.get("room_id")
        if room_id:
            # Web makes the creator the owner/member immediately.  If the API
            # does not do it server-side, join explicitly before rendering.
            join_error: str | None = None
            if self._api("join_voice") is not None:
                try:
                    self._call_api("join_voice", str(room_id))
                except Exception as exc:
                    join_error = str(exc)
            page = self._open_voice_room(str(room_id), parsed, force_joined=True)
            if join_error:
                page = self._append_notice(page, f"自动加入语音房失败：{join_error}")
            return page
        page = self._voice_hub(parsed, "mine")
        return self._append_notice(page, "语音房已创建")

    def _voice_delete(self, parsed: ParsedCommand) -> Page:
        page = self._state.current
        data = dict(page.data or {}) if page is not None else {}
        target = parsed.args[1] if len(parsed.args) > 1 else ""
        if target:
            rows = self._page_has_list(page, "rooms") if page is not None else []
            room_id = self._resolve_open_target(target, rows)
        elif data.get("view") == "voice_room":
            room_id = str(data.get("room_id") or "")
        else:
            room_id = ""
        if not room_id:
            raise make_error("INVALID_COMMAND", "用法：v delete <id>")
        preview = self._confirm_required(parsed, f"确认删除语音房请执行 v delete {room_id} --yes")
        if preview is not None:
            return preview
        self._call_api("delete_voice_room", room_id)
        result = self._voice_hub(parsed, "mine")
        return self._append_notice(result, "语音房已删除")

    def _voice_studio(self, parsed: ParsedCommand) -> Page:
        self._stop_extra_ws("voice")
        badges = self._fetch_badges()
        self._last_error = None
        try:
            envelope = self._call_api("list_voice_rooms", filter="mine", limit=20)
            rows, has_more, cursor = self._paged(envelope)
        except Exception as exc:
            # The studio page itself must still render (route /voice/studio);
            # a backend filter failure is shown as a notice, not a dead page.
            rows, has_more, cursor = [], False, None
            self._last_error = ("API_ERROR", str(exc))
        builder = self._factory_optional("build_voice_studio")
        if builder is not None:
            page = self._call_builder(builder, rows, badges, width=self.width)
        else:
            fallback = self._factory_optional("build_voice_hub")
            if fallback is None:
                raise make_error("UNSUPPORTED", "页面尚未实现：build_voice_studio")
            page = self._call_builder(
                fallback, rows, badges, filter_name="mine", width=self.width
            )
        page = page if isinstance(page, Page) else Page()
        page = self._decorate(
            page,
            route="/voice/studio",
            title=page.title or "语音 · 我的房间",
            data={
                "view": "voice_studio",
                "filter": "mine",
                "rooms": rows,
                "has_more": has_more,
                "next_cursor": cursor,
                "list_kind": "voice",
                "list_filter": "mine",
                "badges": dict(badges),
                "refresh_command": "v studio",
            },
            badges=badges,
        )
        page.actions = self._with_actions(
            page,
            ["v open <id>", "v create", "v delete <id>", "b 返回", "? 帮助"],
        )
        if self._last_error and self._last_error[1] and not rows:
            page = self._append_notice(page, "我的语音房加载失败")
        return self._navigate(page)

    # ------------------------------------------------------------------
    # Phase 2: live
    # ------------------------------------------------------------------
    def _cmd_live(self, parsed: ParsedCommand) -> Page:
        args = [str(arg).lower() for arg in parsed.args]
        sub = args[0] if args else ""
        if sub == "open":
            if len(args) < 2:
                raise make_error("INVALID_COMMAND", "用法：l open <id>")
            return self._open_live_room(args[1], parsed)
        if sub in ("status", "viewers", "danmaku", "next", "prev", "start", "stop", "edit", "delete", "addresses"):
            return self._live_room_action(parsed, sub)
        if sub == "create":
            return self._live_create(parsed)
        if sub == "fav":
            return self._favorite_current("live", parsed)
        if sub == "share":
            return self._share_current("live", parsed)
        if sub == "studio":
            return self._live_studio(parsed)
        if sub and sub not in self.LIVE_FILTERS:
            raise make_error(
                "INVALID_COMMAND",
                "用法：l [--filter all|live|public|friends|idle|mine] | l open <id> | "
                "l status|viewers|danmaku|next|prev|create|start|stop|edit|delete|addresses|studio",
            )
        filter_name = self._filter_value(parsed, self.LIVE_FILTERS)
        return self._live_hub(parsed, filter_name)

    def _live_hub(self, parsed: ParsedCommand, filter_name: str) -> Page:
        self._stop_extra_ws("live")
        badges = self._fetch_badges()
        rows, has_more, cursor = self._paged(
            self._call_api(
                "list_live_rooms", filter=None if filter_name == "all" else filter_name, limit=20
            )
        )
        page = self._factory_make("build_live_hub", rows, badges, filter_name=filter_name)
        page = self._decorate(
            page,
            route="/live",
            title=page.title or "直播",
            data={
                "view": "live",
                "filter": filter_name,
                "rooms": rows,
                "has_more": has_more,
                "next_cursor": cursor,
                "list_kind": "live",
                "list_filter": filter_name,
                "badges": dict(badges),
                "refresh_command": f"l --filter {filter_name}",
            },
            badges=badges,
        )
        page.actions = self._with_actions(
            page,
            ["l open <id>", "l create --title <标题>", "l studio", "n 下一页", "b 返回", "? 帮助"],
        )
        return self._navigate(page)

    def _open_live_room(self, target: Any, parsed: ParsedCommand) -> Page:
        current = self._state.current
        rows = self._page_has_list(current, "rooms") if current is not None else []
        room_id = self._validated_open_target(target, rows, "直播间")
        room = dict(self._call_api("get_live_room", room_id) or {})
        if not room:
            raise make_error("NOT_FOUND", f"直播间不存在：{room_id}")
        return self._build_live_room_page(room, parsed)

    def _build_live_room_page(
        self,
        room: dict,
        parsed: ParsedCommand | None = None,
        *,
        status: dict | None = None,
        viewers: list[dict] | None = None,
        danmaku: list[dict] | None = None,
        notice: str | None = None,
    ) -> Page:
        badges = self._fetch_badges()
        room_id = str(room.get("id") or room.get("room_id") or "")
        status = dict(status) if isinstance(status, dict) else self._safe_api("get_live_status", room_id)
        viewers = viewers if viewers is not None else self._rows(self._safe_api("list_live_viewers", room_id, limit=20) or [])
        danmaku = danmaku if danmaku is not None else self._rows(self._safe_api("list_danmaku", room_id, limit=20) or [])
        page = self._factory_make("build_live_room", room, status, viewers, danmaku, badges)
        page = self._decorate(
            page,
            route=f"/live/{room_id}",
            title=page.title or "直播间",
            data={
                "view": "live_room",
                "room": room,
                "room_id": room_id,
                "status": status,
                "viewers": viewers,
                "danmaku": danmaku,
                "rooms": self._page_has_list(self._state.current, "rooms"),
                "badges": dict(badges),
                "refresh_command": f"l open {room_id}",
            },
            badges=badges,
        )
        page.actions = self._with_actions(
            page,
            [
                "l status",
                "l viewers",
                "l danmaku <内容>",
                "l next",
                "l prev",
                "l addresses",
                "l stop",
                "b 返回",
                "? 帮助",
            ],
        )
        if notice:
            page = self._append_notice(page, notice)
        page = self._add_page_footer_hint(page, "收藏: l fav · 分享: l share --to <用户id|群id>")
        self._ensure_live_ws(room_id)
        self._mark_page_media(page)
        return self._navigate(page)

    def _safe_api(self, name: str, *args: Any, **kwargs: Any) -> Any:
        if self._api(name) is None:
            return None
        try:
            return self._call_api(name, *args, **kwargs)
        except Exception:
            return None

    def _live_room(self, parsed: ParsedCommand) -> dict:
        page = self._state.current
        data = dict(page.data or {}) if page is not None else {}
        room = data.get("room")
        if data.get("view") != "live_room" or not isinstance(room, dict):
            raise make_error("INVALID_COMMAND", "当前页面不是直播间")
        return dict(room, id=data.get("room_id") or room.get("id"))

    def _live_room_action(self, parsed: ParsedCommand, action: str) -> Page:
        page = self._state.current
        data = dict(page.data or {}) if page is not None else {}
        if data.get("view") == "live_studio" and action in (
            "start",
            "stop",
            "edit",
            "addresses",
        ):
            rows = self._page_has_list(page, "rooms")
            target = parsed.args[1] if len(parsed.args) > 1 else ""
            if not target:
                raise make_error("INVALID_COMMAND", f"用法：l {action} <id>")
            room_id = self._resolve_list_target(target, rows, "直播间")
            if action == "addresses":
                return self._live_addresses(parsed, room_id)
            if action == "start":
                self._call_api("start_live", room_id)
                result = self._live_studio(parsed)
                return self._append_notice(result, "已开始直播（仅状态，不推流）")
            if action == "stop":
                self._call_api("stop_live", room_id)
                result = self._live_studio(parsed)
                return self._append_notice(result, "已停止直播")
            payload = {
                key: parsed.options[key]
                for key in ("title", "description")
                if key in parsed.options
            }
            if not payload:
                raise make_error("INVALID_COMMAND", "用法：l edit <id> --title <标题>")
            self._call_api("update_live_room", room_id, payload)
            result = self._live_studio(parsed)
            return self._append_notice(result, "直播间已更新")
        if action == "delete" and data.get("view") == "live_studio":
            rows = self._page_has_list(page, "rooms")
            target = parsed.args[1] if len(parsed.args) > 1 else (
                self._id_of(rows[0]) if rows else ""
            )
            if not target:
                raise make_error("INVALID_COMMAND", "用法：l delete <id>")
            room_id = self._resolve_list_target(target, rows, "直播间")
            self._call_api("delete_live_room", room_id)
            result = self._live_studio(parsed)
            return self._append_notice(result, "直播间已删除")
        room = self._live_room(parsed)
        room_id = str(room.get("id") or room.get("room_id") or "")
        if action == "status":
            status = dict(self._call_api("get_live_status", room_id) or {})
            page = self._build_live_room_page(room, status=status)
            state = str(status.get("status") or room.get("status") or "—")
            count = status.get("viewer_count")
            detail = f"直播状态：{state}"
            if count is not None:
                detail += f" · 观众 {count}"
            return self._append_notice(page, detail)
        if action == "viewers":
            viewers = self._rows(self._call_api("list_live_viewers", room_id, limit=20))
            page = self._build_live_room_page(room, viewers=viewers)
            return self._append_notice(page, f"观众：{len(viewers)} 人")
        if action == "danmaku":
            content = parsed.options.get("text") or " ".join(parsed.args[1:])
            if content:
                self._call_api(
                    "send_danmaku",
                    room_id,
                    {"content": content, "idempotency_key": uuid.uuid4().hex},
                )
                return self._build_live_room_page(room, notice="弹幕已发送")
            danmaku = self._rows(self._call_api("list_danmaku", room_id, limit=20))
            return self._build_live_room_page(room, danmaku=danmaku)
        if action in ("next", "prev"):
            return self._switch_live_room(parsed, action)
        if action == "start":
            self._call_api("start_live", room_id)
            return self._build_live_room_page(room, notice="已开始直播（仅状态，不推流）")
        if action == "stop":
            self._call_api("stop_live", room_id)
            return self._build_live_room_page(room, notice="已停止直播")
        if action == "edit":
            payload = {key: parsed.options[key] for key in ("title", "description") if key in parsed.options}
            if not payload:
                raise make_error("INVALID_COMMAND", "用法：l edit --title <标题> [--description ...]")
            self._call_api("update_live_room", room_id, payload)
            room = dict(self._call_api("get_live_room", room_id) or room)
            return self._build_live_room_page(room, notice="直播间已更新")
        if action == "delete":
            self._call_api("delete_live_room", room_id)
            result = self._live_studio(parsed)
            return self._append_notice(result, "直播间已删除")
        if action == "addresses":
            return self._live_addresses(parsed, room_id)
        raise make_error("INVALID_COMMAND", f"未知直播操作：{action}")

    def _switch_live_room(self, parsed: ParsedCommand, action: str) -> Page:
        page = self._state.current
        data = dict(page.data or {}) if page is not None else {}
        rooms = self._page_has_list(page, "rooms") if page is not None else []
        ids = [str(row.get("id")) for row in rooms if row.get("id") is not None]
        current_id = str(data.get("room_id") or "")
        if not ids or current_id not in ids:
            if self._api("list_live_rooms") is not None:
                ids = [str(row.get("id")) for row in self._rows(
                    self._call_api("list_live_rooms", filter="all", limit=50)
                ) if row.get("id") is not None]
                current_id = str(data.get("room_id") or "")
        if len(ids) < 2 or current_id not in ids:
            raise make_error("NOT_FOUND", "没有可切换的直播间")
        index = ids.index(current_id)
        next_index = (index + 1) % len(ids) if action == "next" else (index - 1) % len(ids)
        return self._open_live_room(ids[next_index], parsed)

    def _live_addresses(self, parsed: ParsedCommand, room_id: str) -> Page:
        addresses = self._call_api("get_stream_addresses", room_id)
        rows: list[str] = []
        def walk(value: Any, prefix: str = "") -> None:
            if isinstance(value, dict):
                for key, item in value.items():
                    walk(item, f"{prefix}{key}.")
            elif isinstance(value, list):
                for item in value:
                    walk(item, prefix)
            elif value not in (None, ""):
                label = prefix.rstrip(".") or "地址"
                if any(word in label.lower() for word in ("key", "token", "secret", "sign")):
                    rows.append(f"{label}: ***（已隐藏）")
                elif isinstance(value, str) and "://" in value:
                    rows.append(f"{label}: {self._redact_url(value)}")
                else:
                    rows.append(f"{label}: {value}")

        walk(addresses)
        badges = self._fetch_badges()
        page = self._generic_page(
            route=f"/live/{room_id}/addresses",
            title="直播 · 流地址",
            header=["流地址（仅元数据）", "推流/播放地址已脱敏，不写入 Page"],
            rows=rows,
            badges=badges,
            actions=["l open <id>", "b 返回", "r 刷新", "? 帮助"],
            empty="没有可显示的流地址",
            data={
                "view": "live_addresses",
                "room_id": room_id,
                "refresh_command": f"l open {room_id}",
            },
        )
        page = self._decorate(
            page,
            route=f"/live/{room_id}/addresses",
            title="直播 · 流地址",
            data={"view": "live_addresses", "room_id": room_id, "refresh_command": f"l open {room_id}"},
            badges=badges,
        )
        return self._navigate(page)

    def _redact_url(self, value: str) -> str:
        from urllib.parse import urlsplit

        try:
            parts = urlsplit(value)
        except ValueError:
            return "***"
        if not parts.scheme or not parts.netloc:
            return "***"
        return f"{parts.scheme}://{parts.netloc}/…"

    def _live_create(self, parsed: ParsedCommand) -> Page:
        title = parsed.options.get("title") or (parsed.args[1] if len(parsed.args) > 1 else "")
        if not title:
            error = (
                "标题必填，直播间未创建；已填字段已保留。"
                if parsed.options
                else None
            )
            return self._open_create_form("live", parsed, error=error)
        payload: dict[str, Any] = {"title": str(title), "idempotency_key": uuid.uuid4().hex}
        for key in ("description", "visibility"):
            if key in parsed.options:
                payload[key] = parsed.options[key]
        self._apply_group_scope(parsed, payload)
        created = self._call_api("create_live_room", payload)
        created = created if isinstance(created, dict) else {}
        room_id = created.get("id") or created.get("room_id") or created.get("channel_id")
        if room_id:
            return self._open_live_room(str(room_id), parsed)
        result = self._live_studio(parsed)
        return self._append_notice(result, "直播间已创建")

    def _live_studio(self, parsed: ParsedCommand) -> Page:
        self._stop_extra_ws("live")
        badges = self._fetch_badges()
        rows, has_more, cursor = self._paged(
            self._call_api("list_live_rooms", filter="mine", limit=20)
        )
        builder = self._factory_optional("build_live_studio")
        if builder is None:
            raise make_error("API_ERROR", "页面构建器 build_live_studio 尚未就绪")
        page = self._call_builder(builder, rows, badges, width=self.width)
        page = page if isinstance(page, Page) else Page()
        page = self._decorate(
            page,
            route="/live/studio",
            title=page.title or "直播 · 开播台",
            data={
                "view": "live_studio",
                "filter": "mine",
                "rooms": rows,
                "has_more": has_more,
                "next_cursor": cursor,
                "list_kind": "live",
                "list_filter": "mine",
                "badges": dict(badges),
                "refresh_command": "l studio",
            },
            badges=badges,
        )
        page.actions = self._with_actions(
            page,
            ["l create --title <标题>", "l open <id>", "l start <id>", "l stop <id>", "l delete <id>", "b 返回", "? 帮助"],
        )
        return self._navigate(page)

    # ------------------------------------------------------------------
    # Phase 2: posts
    # ------------------------------------------------------------------
    def _cmd_posts(self, parsed: ParsedCommand) -> Page:
        args = [str(arg).lower() for arg in parsed.args]
        sub = args[0] if args else ""
        if sub == "open":
            if len(args) < 2:
                raise make_error("INVALID_COMMAND", "用法：p open <id>")
            return self._open_post(args[1], parsed)
        if sub == "mine":
            return self._posts_for(parsed, scope="mine", owner=self._current_user_id(), filter_name="mine", route="/posts/mine", view="posts_mine", title="帖子 · 我的")
        if sub == "user":
            if len(args) < 2:
                raise make_error("INVALID_COMMAND", "用法：p user <id>")
            user = dict(self._call_api("get_user", args[1]) or {})
            canonical = str(user.get("id") or args[1])
            public = str(user.get("short_id") or args[1])
            return self._posts_for(parsed, scope=None, owner=canonical, filter_name="all", route=f"/user/{public}/posts", view="user_posts", title=f"帖子 · {public}")
        if sub == "create":
            return self._post_create(parsed)
        if sub == "fav":
            return self._favorite_current("post", parsed)
        if sub == "share":
            return self._share_current("post", parsed)
        if sub == "edit":
            return self._post_edit(parsed)
        if sub == "delete":
            return self._post_delete(parsed)
        if sub == "comment":
            return self._post_comment(parsed, reply=False)
        if sub == "reply":
            return self._post_comment(parsed, reply=True)
        if sub in ("del-comment", "delcomment", "delete-comment"):
            return self._post_comment_delete(parsed)
        if sub and sub not in self.POST_FILTERS:
            raise make_error(
                "INVALID_COMMAND",
                "用法：p [--filter all|hot|public|friends|mine] | p open <id> | "
                "p mine|user <id>|create|edit|delete|comment|reply",
            )
        filter_name = self._filter_value(parsed, self.POST_FILTERS)
        return self._posts_hub(parsed, filter_name)

    def _posts_hub(self, parsed: ParsedCommand, filter_name: str) -> Page:
        badges = self._fetch_badges()
        rows, has_more, cursor = self._paged(
            self._call_api(
                "list_posts", filter=None if filter_name == "all" else filter_name, limit=20
            )
        )
        return self._build_posts_page(
            rows, badges, filter_name, route="/posts", view="posts", title="帖子",
            has_more=has_more, cursor=cursor,
        )

    def _posts_for(
        self,
        parsed: ParsedCommand,
        *,
        scope: str | None,
        owner: Any,
        filter_name: str,
        route: str,
        view: str,
        title: str,
    ) -> Page:
        badges = self._fetch_badges()
        rows, has_more, cursor = self._paged(
            self._call_api(
                "list_posts",
                filter=None if filter_name == "all" else filter_name,
                scope=scope,
                owner=owner,
                limit=20,
            )
        )
        user: dict | None = None
        if view == "user_posts" and owner is not None:
            try:
                user = dict(self._call_api("get_user", owner) or {})
            except Exception:
                user = {}
            if not user:
                user = {"id": str(owner)}
            if not (user.get("nickname") or user.get("username") or user.get("name")):
                author = next(
                    (
                        row.get("author")
                        for row in rows
                        if isinstance(row.get("author"), dict)
                        and str(row.get("author", {}).get("id")) == str(owner)
                    ),
                    None,
                )
                if isinstance(author, dict):
                    user.update(author)
                if not (user.get("nickname") or user.get("username") or user.get("name")):
                    user["nickname"] = str(owner)
        return self._build_posts_page(
            rows, badges, filter_name, route=route, view=view, title=title,
            has_more=has_more, cursor=cursor, owner=owner, user=user,
        )

    def _build_posts_page(
        self,
        rows: list[dict],
        badges: dict,
        filter_name: str,
        *,
        route: str,
        view: str,
        title: str,
        has_more: bool = False,
        cursor: str | None = None,
        owner: Any = None,
        user: dict | None = None,
    ) -> Page:
        if view == "posts_mine" and self._factory_optional("build_my_posts") is not None:
            page = self._factory_make("build_my_posts", rows, badges)
        elif view == "user_posts" and self._factory_optional("build_user_posts") is not None:
            page = self._factory_make(
                "build_user_posts", dict(user or {"id": owner}), rows, badges
            )
        else:
            page = self._factory_make("build_posts_hub", rows, badges, filter_name=filter_name)
        page = self._decorate(
            page,
            route=route,
            title=page.title or title,
            data={
                "view": view,
                "filter": filter_name,
                "posts": rows,
                "has_more": has_more,
                "next_cursor": cursor,
                "owner": owner,
                "list_kind": "posts",
                "list_filter": filter_name,
                "list_owner": owner,
                "badges": dict(badges),
                "refresh_command": (
                    "p" if route == "/posts" and filter_name == "all"
                    else f"p --filter {filter_name}" if route == "/posts"
                    else f"p user {owner}" if view == "user_posts"
                    else "p mine"
                ),
            },
            badges=badges,
        )
        page.actions = self._with_actions(
            page,
            ["p open <id>", "p create --title <标题> --content <正文>", "p mine", "n 下一页", "b 返回", "? 帮助"],
        )
        return self._navigate(page)

    def _open_post(self, target: Any, parsed: ParsedCommand) -> Page:
        page = self._state.current
        rows = self._page_has_list(page, "posts") if page is not None else []
        post_id = self._validated_open_target(target, rows, "帖子")
        post = dict(self._call_api("get_post", post_id) or {})
        if not post:
            raise make_error("NOT_FOUND", f"帖子不存在：{post_id}")
        comments = self._rows(self._call_api("list_comments", post_id, limit=20))
        if self._api("record_post_view") is not None:
            try:
                self._call_api("record_post_view", post_id)
            except Exception:
                pass
        badges = self._fetch_badges()
        page = self._factory_make("build_post_detail", post, comments, badges)
        page = self._decorate(
            page,
            route=f"/posts/{post_id}",
            title=page.title or "帖子",
            data={
                "view": "post",
                "post": post,
                "post_id": post_id,
                "comments": comments,
                "is_author": bool(post.get("is_author")),
                "badges": dict(badges),
                "refresh_command": f"p open {post_id}",
            },
            badges=badges,
        )
        # Builder applies author-only edit/delete; keep comment/reply always.
        is_author = bool(post.get("is_author") or (page.data or {}).get("is_author"))
        extra_actions = [
            "p comment <内容>",
            "p comment --image <路径> <内容>",
            "p reply <评论id> <内容>",
        ]
        if is_author:
            extra_actions.extend(["p edit", "p delete --yes"])
        page.actions = self._with_actions(
            page, extra_actions + ["b 返回", "r 刷新", "? 帮助"]
        )
        page = self._add_page_footer_hint(
            page, "收藏: p fav · 分享: p share --to <用户id|群id> · 图片评论: p comment --image <路径> <内容>"
        )
        self._mark_page_media(page)
        return self._navigate(page)

    def _post(self, parsed: ParsedCommand) -> tuple[str, dict]:
        page = self._state.current
        data = dict(page.data or {}) if page is not None else {}
        post = data.get("post")
        if data.get("view") == "post" and isinstance(post, dict):
            return str(data.get("post_id") or post.get("id")), post
        target = parsed.args[1] if len(parsed.args) > 1 else ""
        rows = self._page_has_list(page, "posts") if page is not None else []
        post_id = self._resolve_list_target(target, rows, "帖子") if target else ""
        if not post_id:
            raise make_error("INVALID_COMMAND", "当前页面不是帖子详情")
        return post_id, {}

    def _post_create(self, parsed: ParsedCommand) -> Page:
        title = str(parsed.options.get("title") or "").strip()
        content = str(
            parsed.options.get("content") or parsed.options.get("body") or ""
        ).strip()
        missing = [label for label, value in (("标题", title), ("正文", content)) if not value]
        if missing:
            # A form submit with missing required fields must say what is
            # missing instead of silently returning the untouched form.
            error = "、".join(missing) + "必填，内容未发布；已填字段已保留。"
            draft = {
                "title": title,
                "body": content,
                "visibility": parsed.options.get("visibility") or "",
            }
            badges = self._fetch_badges()
            if self._factory_optional("build_post_editor") is not None:
                page = self._factory_make(
                    "build_post_editor", None, badges, group=None, values=draft
                )
                page = self._decorate(
                    page,
                    route=page.route or "/posts/new",
                    title=page.title or "发布帖子",
                    data={"view": "post_create", "refresh_command": "p create", "draft": draft},
                    badges=badges,
                )
                page.actions = [
                    "p create",
                    "p create --title <标题> --content <正文>",
                    "b 取消",
                    "? 帮助",
                ]
                page.error = error
                return self._navigate(page)
            page = self._generic_page(
                route="/posts/create",
                title="发帖",
                header=["发帖", "标题必填（≤128），正文必填"],
                rows=[
                    f"标题: {title or '（未填写）'}",
                    f"正文: {content or '（未填写）'}",
                    "提交: p create --title <标题> --content <正文>",
                ],
                badges=badges,
                actions=[
                    "p create",
                    "p create --title <标题> --content <正文>",
                    "b 取消",
                    "? 帮助",
                ],
                empty="填写标题和正文后提交",
                data={"view": "post_create", "draft": draft},
            )
            page = self._decorate(
                page, route="/posts/create", title="发帖",
                data={"view": "post_create", "refresh_command": "p create", "draft": draft},
                badges=badges,
            )
            page.error = error
            return self._navigate(page)
        payload: dict[str, Any] = {
            "title": str(title),
            "content": str(content),
            "idempotency_key": uuid.uuid4().hex,
        }
        for key in ("visibility", "topic"):
            if key in parsed.options:
                payload[key] = parsed.options[key]
        self._apply_group_scope(parsed, payload)
        if parsed.images:
            image_ids: list[str] = []
            for path in parsed.images:
                uploaded = self.client.upload_image(path)
                media_id = self._extract_media_id(uploaded)
                if not media_id:
                    raise MediaError(f"图片上传未返回 media_id：{path}")
                image_ids.append(str(media_id))
            payload["images"] = image_ids
        created = self._call_api("create_post", payload)
        created = created if isinstance(created, dict) else {}
        post_id = created.get("id") or created.get("post_id")
        if post_id:
            return self._open_post(str(post_id), parsed)
        result = self._posts_hub(parsed, "mine")
        return self._append_notice(result, "帖子已发布")

    def _current_post(self) -> tuple[str, dict]:
        page = self._state.current
        data = dict(page.data or {}) if page is not None else {}
        post = data.get("post")
        if data.get("view") not in ("post", "post_edit") or not isinstance(post, dict):
            raise make_error("INVALID_COMMAND", "当前页面不是帖子详情")
        post_id = data.get("post_id") or post.get("id")
        if post_id is None:
            raise make_error("NOT_FOUND", "帖子缺少 id")
        return str(post_id), post

    def _post_edit(self, parsed: ParsedCommand) -> Page:
        if len(parsed.args) > 1:
            raise make_error("INVALID_COMMAND", "用法：p edit [--title ... --content ...]")
        post_id, post = self._current_post()
        payload = {
            key: parsed.options[key]
            for key in ("title", "content", "body", "visibility")
            if key in parsed.options
        }
        if not payload:
            badges = self._fetch_badges()
            if self._factory_optional("build_post_editor") is not None:
                page = self._factory_make("build_post_editor", post, badges, group=None)
                page = self._decorate(
                    page,
                    route=page.route or f"/posts/{post_id}/edit",
                    title=page.title or "编辑帖子",
                    data={
                        "view": "post_edit",
                        "post_id": post_id,
                        "post": post,
                        "refresh_command": f"p edit {post_id}",
                    },
                    badges=badges,
                )
                page.actions = [
                    "p edit",
                    "p edit --title <标题> --content <正文>",
                    "b 取消",
                    "? 帮助",
                ]
                return self._navigate(page)
            page = self._generic_page(
                route=f"/posts/{post_id}/edit",
                title="编辑帖子",
                header=[f"编辑帖子 · {post.get('title') or post_id}"],
                rows=[
                    f"标题: {post.get('title') or '（未修改）'}",
                    f"正文: {post.get('content') or '（未修改）'}",
                ],
                badges=badges,
                actions=["p edit --title <标题> --content <正文>", "b 返回", "? 帮助"],
                empty="没有可编辑字段",
                data={"view": "post_edit", "post_id": post_id, "post": post},
            )
            page = self._decorate(
                page, route=f"/posts/{post_id}/edit", title="编辑帖子",
                data={"view": "post_edit", "post_id": post_id, "post": post, "refresh_command": f"p edit {post_id}"},
                badges=badges,
            )
            return self._navigate(page)
        self._call_api("update_post", post_id, payload)
        return self._open_post(post_id, parsed)

    def _post_delete(self, parsed: ParsedCommand) -> Page:
        post_id, _ = self._current_post()
        if "yes" not in parsed.flags:
            return self._append_notice(copy.deepcopy(self._state.current), "确认删除请执行 p delete --yes")
        self._call_api("delete_post", post_id)
        result = self._posts_hub(parsed, "mine")
        return self._append_notice(result, "帖子已删除")

    def _post_comment_delete(self, parsed: ParsedCommand) -> Page:
        post_id, _ = self._current_post()
        if len(parsed.args) < 2:
            raise make_error("INVALID_COMMAND", "用法：p del-comment <评论id>")
        comments = self._page_has_list(self._state.current, "comments")
        target = str(parsed.args[1])
        comment = next(
            (row for row in comments if str(row.get("id") or row.get("comment_id") or "") == target),
            None,
        )
        if comment is None:
            raise make_error("NOT_FOUND", f"没有评论 id={target}")
        comment_id = comment.get("id") or comment.get("comment_id")
        if comment_id is None:
            raise make_error("NOT_FOUND", "评论缺少 id")
        preview = self._confirm_required(
            parsed, f"确认删除请执行 p del-comment {comment_id} --yes"
        )
        if preview is not None:
            return preview
        self._call_api("delete_comment", post_id, comment_id)
        return self._open_post(post_id, parsed)

    def _post_comment(self, parsed: ParsedCommand, *, reply: bool) -> Page:
        post_id, _ = self._current_post()
        args = list(parsed.args)
        if reply:
            if len(args) < 3 and "content" not in parsed.options:
                return self._append_notice(copy.deepcopy(self._state.current), "用法：p reply <评论id> <内容>")
            reply_token = str(args[1])
            comments = self._page_has_list(self._state.current, "comments")
            reply_to = reply_token
            for comment in comments:
                comment_id = comment.get("id") or comment.get("comment_id")
                if comment_id is not None and str(comment_id) == reply_token:
                    reply_to = str(comment_id)
                    break
            else:
                raise make_error("NOT_FOUND", f"没有评论 id={reply_token}")
            content = parsed.options.get("content") or " ".join(args[2:])
        else:
            content = parsed.options.get("content") or " ".join(args[1:])
        content = str(content or "").strip()
        if not content and not parsed.images:
            return self._append_notice(copy.deepcopy(self._state.current), "用法：p comment <内容> [--image <路径>]")
        payload: dict[str, Any] = {"content": content, "idempotency_key": uuid.uuid4().hex}
        if parsed.images:
            image_ids: list[str] = []
            for path in parsed.images:
                uploaded = self.client.upload_image(path)
                media_id = self._extract_media_id(uploaded)
                if not media_id:
                    raise MediaError(f"评论图片上传未返回 media_id：{path}")
                image_ids.append(str(media_id))
            payload["images"] = image_ids
        if reply:
            payload["reply_to"] = reply_to
        self._call_api("create_comment", post_id, payload)
        return self._open_post(post_id, parsed)

    # ------------------------------------------------------------------
    # Phase 2: games
    # ------------------------------------------------------------------
    def _cmd_games(self, parsed: ParsedCommand) -> Page:
        args = [str(arg).lower() for arg in parsed.args]
        sub = args[0] if args else ""
        if sub == "open":
            if len(args) < 2:
                raise make_error("INVALID_COMMAND", "用法：g open <id>")
            return self._open_game_room(args[1], parsed)
        if sub == "join":
            return self._game_join(parsed)
        if sub in ("leave", "members", "kick", "transfer", "delete"):
            return self._game_action(parsed, sub)
        if sub == "create":
            return self._game_create(parsed)
        if sub == "fav":
            return self._favorite_current("game", parsed)
        if sub == "share":
            return self._share_current("game", parsed)
        if sub and sub not in self.GAME_FILTERS:
            raise make_error(
                "INVALID_COMMAND",
                "用法：g [--filter all|public|friends|mine|waiting|playing] | g open <id> | "
                "g create|leave|members|kick|transfer|delete",
            )
        filter_name = self._filter_value(parsed, self.GAME_FILTERS)
        return self._games_hub(parsed, filter_name)

    def _games_hub(self, parsed: ParsedCommand, filter_name: str) -> Page:
        badges = self._fetch_badges()
        rows, has_more, cursor = self._paged(
            self._call_api(
                "list_games", filter=None if filter_name == "all" else filter_name, limit=20
            )
        )
        page = self._factory_make("build_games_hub", rows, badges, filter_name=filter_name)
        page = self._decorate(
            page,
            route="/games",
            title=page.title or "桌游",
            data={
                "view": "games",
                "filter": filter_name,
                "rooms": rows,
                "has_more": has_more,
                "next_cursor": cursor,
                "list_kind": "games",
                "list_filter": filter_name,
                "badges": dict(badges),
                "refresh_command": f"g --filter {filter_name}",
            },
            badges=badges,
        )
        page.actions = [
            action for action in self._with_actions(
                page,
                ["g open <id>", "g create --name <名称>", "n 下一页", "b 返回", "? 帮助"],
            )
            if not str(action).startswith("g members")
        ]
        return self._navigate(page)

    def _open_game_room(
        self, target: Any, parsed: ParsedCommand, *, force_joined: bool = False
    ) -> Page:
        current = self._state.current
        rows = self._page_has_list(current, "rooms") if current is not None else []
        room_id = self._validated_open_target(target, rows, "桌游室")
        room = dict(self._call_api("get_game", room_id) or {})
        if not room:
            raise make_error("NOT_FOUND", f"桌游室不存在：{room_id}")
        if force_joined:
            room.update({"joined": True, "is_member": True, "mine": True})
        members = self._rows(self._call_api("list_game_members", room_id, limit=20))
        return self._build_game_room_page(room, members)

    def _game_join(self, parsed: ParsedCommand) -> Page:
        page = self._state.current
        data = dict(page.data or {}) if page is not None else {}
        if len(parsed.args) > 1:
            target = parsed.args[1]
        elif data.get("view") == "game_room":
            target = data.get("room_id") or ""
        else:
            target = ""
        if not target:
            raise make_error("INVALID_COMMAND", "用法：g join <id>")
        rows = self._page_has_list(page, "rooms")
        room_id = self._resolve_open_target(target, rows)
        self._call_api("join_game", room_id)
        return self._open_game_room(room_id, parsed, force_joined=True)

    def _build_game_room_page(self, room: dict, members: list[dict], notice: str | None = None) -> Page:
        badges = self._fetch_badges()
        page = self._factory_make("build_game_room", room, members, badges)
        room_id = str(room.get("id") or room.get("room_id") or "")
        page = self._decorate(
            page,
            route=f"/games/{room_id}",
            title=page.title or "桌游室",
            data={
                "view": "game_room",
                "room": room,
                "room_id": room_id,
                "members": members,
                "badges": dict(badges),
                "refresh_command": f"g open {room_id}",
            },
            badges=badges,
        )
        # Builder owns the role-aware action matrix (owner/member/non-member);
        # `g delete` stays the preview step, `--yes` is only the confirmation
        # form the runtime asks for after that.
        page.actions = self._with_actions(page, ["b 返回", "? 帮助"])
        page = self._add_page_footer_hint(page, "收藏: g fav · 分享: g share --to <用户id|群id>")
        if notice:
            page = self._append_notice(page, notice)
        return self._navigate(page)

    def _game_room(self, parsed: ParsedCommand) -> dict:
        page = self._state.current
        data = dict(page.data or {}) if page is not None else {}
        room = data.get("room")
        if data.get("view") != "game_room" or not isinstance(room, dict):
            raise make_error("INVALID_COMMAND", "当前页面不是桌游室")
        return dict(room, id=data.get("room_id") or room.get("id"))

    def _game_action(self, parsed: ParsedCommand, action: str) -> Page:
        room = self._game_room(parsed)
        room_id = str(room.get("id") or room.get("room_id") or "")
        if action == "members":
            members = self._rows(self._call_api("list_game_members", room_id, limit=20))
            return self._build_game_room_page(room, members)
        if action == "leave":
            preview = self._confirm_required(parsed, "确认离开桌游室请执行 g leave --yes")
            if preview is not None:
                return preview
            self._call_api("leave_game", room_id)
            result = self._games_hub(parsed, "all")
            return self._append_notice(result, "已离开桌游室")
        if action in ("kick", "transfer"):
            if len(parsed.args) < 2:
                raise make_error("INVALID_COMMAND", f"用法：g {action} <用户id>")
            members = self._page_has_list(self._state.current, "members")
            user_id = self._resolve_member_id(members, parsed.args[1])
            preview = self._confirm_required(
                parsed, f"确认{'移出' if action == 'kick' else '转让'}请执行 g {action} {user_id} --yes"
            )
            if preview is not None:
                return preview
            self._call_api("kick_game" if action == "kick" else "transfer_game", room_id, user_id)
            members = self._rows(self._call_api("list_game_members", room_id, limit=20))
            return self._build_game_room_page(
                room, members, notice=f"已{'移出' if action == 'kick' else '转让'}"
            )
        if action == "delete":
            preview = self._confirm_required(parsed, "确认删除请执行 g delete --yes")
            if preview is not None:
                return preview
            self._call_api("delete_game", room_id)
            result = self._games_hub(parsed, "mine")
            return self._append_notice(result, "桌游室已删除")
        raise make_error("INVALID_COMMAND", f"未知桌游操作：{action}")

    def _game_create(self, parsed: ParsedCommand) -> Page:
        name = parsed.options.get("name") or (parsed.args[1] if len(parsed.args) > 1 else "")
        if not name:
            error = (
                "名称必填，桌游室未创建；已填字段已保留。"
                if parsed.options
                else None
            )
            return self._open_create_form("games", parsed, error=error)
        visibility = str(parsed.options.get("visibility") or "").lower()
        if visibility == "group" and not (
            parsed.options.get("group") or parsed.options.get("group_id")
        ):
            return self._open_create_form(
                "games",
                parsed,
                error="可见群必填，桌游室未创建；已填字段已保留。",
            )
        payload: dict[str, Any] = {"name": str(name), "idempotency_key": uuid.uuid4().hex}
        for key in ("visibility", "category"):
            if key in parsed.options:
                payload[key] = parsed.options[key]
        self._apply_group_scope(parsed, payload)
        created = self._call_api("create_game", payload)
        created = created if isinstance(created, dict) else {}
        room_id = created.get("id") or created.get("game_id") or created.get("room_id")
        if room_id:
            join_error: str | None = None
            if self._api("join_game") is not None:
                try:
                    self._call_api("join_game", str(room_id))
                except Exception as exc:
                    join_error = str(exc)
            page = self._open_game_room(str(room_id), parsed, force_joined=True)
            if join_error:
                page = self._append_notice(page, f"自动加入桌游室失败：{join_error}")
            return page
        result = self._games_hub(parsed, "mine")
        return self._append_notice(result, "桌游室已创建")

    def _resolve_member_id(self, members: list[dict], target: Any) -> str:
        text = str(target if target is not None else "").strip()
        for row in members:
            user = row.get("user") if isinstance(row.get("user"), dict) else row
            if not isinstance(user, dict):
                continue
            if str(user.get("id") or "") == text or str(user.get("short_id") or "") == text:
                return str(user.get("id"))
        raise make_error("NOT_FOUND", f"成员用户 id={target} 不在当前列表")

    # ------------------------------------------------------------------
    # Phase 2: search
    # ------------------------------------------------------------------
    def _cmd_search(self, parsed: ParsedCommand) -> Page:
        args = list(parsed.args)
        sub = str(args[0]).lower() if args else ""
        if "clear-history" in parsed.flags:
            self._search_history.clear()
            return self._search_page("", {}, "all", notice="搜索历史已清空")
        if "history" in parsed.flags:
            return self._search_page("", {}, "all")
        if sub == "open":
            rest = args[1:]
            if not rest:
                raise make_error(
                    "INVALID_COMMAND",
                    "用法：s open <类型> <编号>（如 s open game 5）或 s open <编号> --type <类型>",
                )
            type_hint = None
            first = str(rest[0]).lower()
            if len(rest) >= 2 and (first in self._SEARCH_KIND_ALIASES or first == "all"):
                type_hint = self._SEARCH_KIND_ALIASES.get(first)
                target = rest[1]
            else:
                target = rest[0]
                raw_type = parsed.options.get("type") or parsed.options.get("as")
                if raw_type is not None and str(raw_type).lower() not in ("", "all"):
                    type_hint = self._SEARCH_KIND_ALIASES.get(str(raw_type).lower())
                    if not type_hint:
                        raise make_error(
                            "INVALID_COMMAND",
                            "s open --type 只支持 user|group|post|live|voice|game"
                            "（也接受 users/groups/posts/lives/voices/games）",
                        )
            return self._open_search_result(target, parsed, type_hint=type_hint)
        if sub == "next":
            return self._search_next(parsed)
        query = parsed.options.get("query") or parsed.options.get("text") or " ".join(args)
        query = str(query or "").strip()
        if not query:
            return self._search_page("", {}, "all")
        raw_filter = parsed.options.get("type")
        if raw_filter is not None:
            normalised = str(raw_filter).lower()
            type_filter = self._SEARCH_KIND_ALIASES.get(normalised, normalised)
        else:
            type_filter = None
        type_filter = self._choice(type_filter, self.SEARCH_TYPES, "搜索类型")
        data = self._call_api(
            "search_all", query, type_filter=None if type_filter == "all" else type_filter, limit=20
        )
        results = self._normalise_search_results(data)
        if query not in self._search_history:
            self._search_history.insert(0, query)
            del self._search_history[10:]
        return self._search_page(
            query, results, type_filter, cursor=self._next_cursor(data), has_more=bool(
                isinstance(data, dict) and data.get("has_more")
            )
        )

    def _normalise_search_results(self, data: Any) -> dict:
        if not isinstance(data, dict):
            return {"items": self._rows(data)}
        results: dict[str, list[dict]] = {}
        for key, value in data.items():
            if key in ("total", "has_more", "next_cursor", "cursor"):
                continue
            rows = self._rows(value)
            if rows:
                results[str(key)] = rows
        if "items" in data and isinstance(data["items"], list):
            results["items"] = self._rows(data["items"])
        return results

    def _next_cursor(self, data: Any) -> str | None:
        return data.get("next_cursor") if isinstance(data, dict) else None

    def _search_page(
        self,
        query: str,
        results: dict,
        type_filter: str,
        *,
        cursor: str | None = None,
        has_more: bool = False,
        notice: str | None = None,
    ) -> Page:
        badges = self._fetch_badges()
        history = list(self._search_history)
        page = self._factory_make(
            "build_search", query, results, history, badges, type_filter=type_filter
        )
        flat: list[dict] = []
        for type_name, rows in results.items():
            for row in rows:
                flat.append({"type": type_name, "item": row})
        self._last_search_index = flat
        origin_page = self._state.current
        origin_route = str(getattr(origin_page, "route", "") or "")
        if origin_route == "/search":
            origin_route = str((origin_page.data or {}).get("origin_route") or "")
        page = self._decorate(
            page,
            route="/search",
            title=page.title or "搜索",
            data={
                "view": "search",
                "query": query,
                "type_filter": type_filter,
                "results": results,
                "result_index": flat,
                "history": history,
                "has_more": has_more,
                "next_cursor": cursor,
                "origin_route": origin_route,
                "badges": dict(badges),
                "refresh_command": f"s {self._quote_token(query)} --type {type_filter}" if query else "s --history",
            },
            badges=badges,
        )
        page.actions = self._with_actions(
            page,
            [
                "s <关键词>",
                "s open <类型> <编号>",
                "s open <结果id>",
                "s next",
                "s --history",
                "b 返回",
                "? 帮助",
            ],
        )
        if notice:
            page = self._append_notice(page, notice)
        return self._navigate(page)

    _SEARCH_KIND_ALIASES = {
        "user": "user",
        "users": "user",
        "group": "group",
        "groups": "group",
        "post": "post",
        "posts": "post",
        "live": "live",
        "lives": "live",
        "live_room": "live",
        "voice": "voice",
        "voices": "voice",
        "voice_room": "voice",
        "game": "game",
        "games": "game",
        "boardgame": "game",
    }

    def _search_rows(self) -> list[dict]:
        """Rows of the last search, available after leaving the search page."""
        page = self._state.current
        data = dict(page.data or {}) if page is not None else {}
        if str(data.get("view") or "") == "search":
            rows = list(data.get("result_index") or [])
            if rows:
                self._last_search_index = rows
                return rows
        return list(getattr(self, "_last_search_index", []) or [])

    def _open_search_ref(self, kind: str, target_id: str, parsed: ParsedCommand) -> Page:
        """Open one object by canonical search type, even outside the search page."""
        if kind == "user":
            return self._open_user_profile(target_id, parsed)
        if kind == "group":
            conv = self._conversation_detail(str(target_id))
            return self._build_conversation_page(conv, push=True)
        if kind == "post":
            return self._open_post(str(target_id), parsed)
        if kind == "live":
            return self._open_live_room(str(target_id), parsed)
        if kind == "voice":
            return self._open_voice_room(str(target_id), parsed)
        if kind == "game":
            return self._open_game_room(str(target_id), parsed)
        raise make_error("UNSUPPORTED", f"搜索结果类型暂不支持：{kind}")

    def _open_search_result(
        self, target: Any, parsed: ParsedCommand, type_hint: str | None = None
    ) -> Page:
        target_id = str(target)
        hint = self._SEARCH_KIND_ALIASES.get(str(type_hint or "").lower())
        rows = self._search_rows()

        matches: list[tuple[str, dict]] = []
        for row in rows:
            kind = self._SEARCH_KIND_ALIASES.get(str(row.get("type") or "").lower())
            if not kind:
                continue
            if hint and kind != hint:
                continue
            item = row.get("item") if isinstance(row.get("item"), dict) else {}
            public_id = item.get("short_id") if kind == "user" else None
            row_id = str(public_id or self._id_of(item) or row.get("id") or "")
            if row_id == target_id:
                matches.append((kind, item))

        distinct = {kind for kind, _ in matches}
        if len(distinct) > 1:
            labels = "、".join(
                f"{label}（s open {kind} {target_id}）"
                for kind, label in (
                    ("user", "用户"),
                    ("group", "群聊"),
                    ("post", "帖子"),
                    ("live", "直播间"),
                    ("voice", "语音房"),
                    ("game", "桌游室"),
                )
                if kind in distinct
            )
            raise make_error(
                "INVALID_COMMAND",
                f"搜索结果编号 {target_id} 同时属于多种类型：{labels}；请带类型重新打开",
            )
        if matches:
            kind, item = matches[0]
            item_id = (item.get("short_id") or self._id_of(item)) if kind == "user" else self._id_of(item)
            return self._open_search_ref(kind, str(item_id), parsed)

        # No cached row: a typed reference is still fully usable after the
        # search page is gone (e.g. `s open game 5`).
        if hint:
            return self._open_search_ref(hint, target_id, parsed)
        if not rows:
            raise make_error(
                "NOT_FOUND",
                f"没有 id={target_id} 的搜索结果；离开搜索页后请用完整引用："
                "s open <类型> <编号>（user|group|post|live|voice|game）",
            )
        raise make_error(
            "NOT_FOUND",
            f"搜索结果中没有 [{target_id}]；请复制结果行里的「[类型 编号]」引用，"
            "或使用 s open <类型> <编号>",
        )

    def _search_next(self, parsed: ParsedCommand) -> Page:
        page = self._state.current
        data = dict(page.data or {}) if page is not None else {}
        query = str(data.get("query") or "")
        type_filter = str(data.get("type_filter") or "all")
        cursor = data.get("next_cursor")
        if not query or not cursor:
            raise make_error("NOT_FOUND", "没有更多搜索结果")
        data = self._call_api(
            "search_all", query, type_filter=None if type_filter == "all" else type_filter, cursor=cursor, limit=20
        )
        results = self._normalise_search_results(data)
        if not results:
            raise make_error("NOT_FOUND", "没有更多搜索结果")
        return self._search_page(
            query, results, type_filter,
            cursor=self._next_cursor(data),
            has_more=bool(isinstance(data, dict) and data.get("has_more")),
        )

    # ------------------------------------------------------------------
    # Phase 2: me / user / favorites
    # ------------------------------------------------------------------
    def _cmd_me(self, parsed: ParsedCommand) -> Page:
        args = [str(arg).lower() for arg in parsed.args]
        sub = args[0] if args else ""
        if not sub:
            return self._open_me_profile(parsed)
        if sub == "edit":
            return self._me_edit(parsed)
        if sub == "status":
            return self._me_status(parsed)
        if sub == "show-content":
            return self._me_show_content(parsed)
        if sub == "privacy":
            return self._me_privacy(parsed)
        if sub == "password":
            return self._me_password(parsed)
        if sub == "email":
            return self._me_email(parsed)
        raise make_error(
            "INVALID_COMMAND",
            "用法：me | me edit | me status | me show-content | me privacy | me password | me email | user <id>",
        )

    def _open_me_profile(self, parsed: ParsedCommand) -> Page:
        me_id = self._current_user_id()
        user: dict[str, Any] = {}
        if me_id:
            user = dict(self._call_api("get_user", me_id) or {})
        if not user:
            getter = self._api("current_user") or self._api("me")
            if getter is not None:
                value = self._call_builder(getter)
                user = dict(value) if isinstance(value, dict) else {}
        if not user:
            raise make_error("UNAUTHORIZED", "无法读取当前用户资料")
        posts: list[dict] = []
        if self._api("list_posts") is not None:
            posts = self._rows(self._call_api("list_posts", scope="mine", owner=me_id, limit=20))
        content = {"posts": posts, "post_count": len(posts)}
        badges = self._fetch_badges()
        page = self._factory_make("build_profile", user, content, badges)
        page = self._decorate(
            page,
            route="/profile",
            title=page.title or "我的主页",
            data={
                "view": "profile",
                "user": user,
                "content": content,
                "posts": posts,
                "badges": dict(badges),
                "refresh_command": "me",
            },
            badges=badges,
        )
        page.actions = self._with_actions(
            page,
            ["me edit", "me status", "me show-content", "me privacy", "fav", "b 返回", "? 帮助"],
        )
        return self._navigate(page)

    def _me_edit(self, parsed: ParsedCommand) -> Page:
        payload = {
            key: parsed.options[key]
            for key in ("nickname", "status", "visibility", "name", "avatar")
            if key in parsed.options
        }
        if "bio" in parsed.options:
            payload["signature"] = parsed.options["bio"]
        avatar_image = parsed.options.get("avatar-image")
        if avatar_image:
            uploaded = self.client.upload_image(str(avatar_image))
            media_id = self._extract_media_id(uploaded)
            if not media_id:
                raise MediaError(f"头像上传未返回 media_id：{avatar_image}")
            payload["avatar"] = f"/api/v1/media/{media_id}/content"
        if not payload:
            return self._me_edit_form(parsed)
        try:
            self._call_api("update_profile", payload)
        except Exception as exc:
            return self._me_edit_form(parsed, error=str(exc))
        result = self._open_me_profile(parsed)
        return self._append_notice(result, "资料已更新")

    def _me_edit_form(self, parsed: ParsedCommand, error: str | None = None) -> Page:
        me_id = self._current_user_id()
        user = dict(self._call_api("get_user", me_id) or {}) if me_id else {}
        values = dict(parsed.options)
        badges = self._fetch_badges()
        form_actions = [
            "me edit --nickname <昵称> --bio <签名>",
            "me edit --avatar <URL>",
            "me edit --avatar-image <路径>",
            "me status",
            "b 取消",
            "? 帮助",
        ]
        if self._factory_optional("build_profile_editor") is not None:
            page = self._factory_make("build_profile_editor", user, badges, values=values)
            page = self._decorate(
                page,
                route="/profile/edit",
                title=page.title or "编辑资料",
                data={
                    "view": "profile_edit",
                    "user": user,
                    "values": values,
                    "refresh_command": "me edit",
                },
                badges=badges,
            )
            page.actions = self._with_actions(page, form_actions)
        else:
            page = self._generic_page(
                route="/profile/edit",
                title="编辑资料",
                header=["编辑资料"],
                rows=[
                    f"昵称: {user.get('nickname') or '（未设置）'}",
                    f"用户名: @{user.get('username') or '-'}",
                    f"签名: {user.get('signature') or user.get('bio') or '（未设置）'}",
                    "提交: me edit --nickname <昵称> --bio <签名>",
                ],
                badges=badges,
                actions=form_actions,
                empty="没有可编辑字段",
                data={"view": "profile_edit", "user": user, "values": values},
            )
            page = self._decorate(
                page, route="/profile/edit", title="编辑资料",
                data={"view": "profile_edit", "user": user, "values": values, "refresh_command": "me edit"},
                badges=badges,
            )
        if error:
            page.error = error
        return self._navigate(page)

    def _me_status(self, parsed: ParsedCommand) -> Page:
        value = parsed.options.get("status") or " ".join(parsed.args[1:])
        value = str(value or "").strip()
        me_id = self._current_user_id()
        user = dict(self._call_api("get_user", me_id) or {}) if me_id else {}
        if value:
            self._call_api("update_profile", {"status": value})
            result = self._open_me_profile(parsed)
            return self._append_notice(result, f"状态已更新为「{value}」")
        badges = self._fetch_badges()
        if self._factory_optional("build_profile_status") is not None:
            page = self._factory_make("build_profile_status", user, badges)
            page = self._decorate(
                page,
                route="/profile/status",
                title=page.title or "我的状态",
                data={
                    "view": "profile_status",
                    "user": user,
                    "refresh_command": "me status",
                },
                badges=badges,
            )
            page.actions = self._with_actions(page, ["b 返回", "? 帮助"])
            return self._navigate(page)
        page = self._generic_page(
            route="/profile/status",
            title="我的状态",
            header=["我的状态"],
            rows=[f"当前状态: {user.get('status') or '（未设置）'}"],
            badges=badges,
            actions=["me status <状态>", "b 返回", "? 帮助"],
            empty="还没有设置状态",
            data={"view": "profile_status", "user": user},
        )
        page = self._decorate(
            page, route="/profile/status", title="我的状态",
            data={"view": "profile_status", "user": user, "refresh_command": "me status"}, badges=badges,
        )
        return self._navigate(page)

    def _me_show_content(self, parsed: ParsedCommand) -> Page:
        value = parsed.options.get("visibility") or " ".join(parsed.args[1:])
        value = str(value or "").strip().lower()
        if value:
            truthy = {"on", "true", "1", "yes", "show"}
            falsey = {"off", "false", "0", "no", "hide"}
            if value in truthy:
                enabled = True
            elif value in falsey:
                enabled = False
            else:
                raise make_error("INVALID_COMMAND", "用法：me show-content on|off")
            self._call_api("update_profile", {"show_content": enabled})
            result = self._open_me_profile(parsed)
            return self._append_notice(result, "已开启内容展示" if enabled else "已关闭内容展示")
        me_id = self._current_user_id()
        user = dict(self._call_api("get_user", me_id) or {}) if me_id else {}
        badges = self._fetch_badges()
        if self._factory_optional("build_profile_show_content") is not None:
            page = self._factory_make("build_profile_show_content", user, badges, width=self.width)
            page = self._decorate(
                page,
                route="/profile/show-content",
                title=page.title or "向他人展示内容",
                data={
                    "view": "profile_show_content",
                    "user": user,
                    "refresh_command": "me show-content",
                },
                badges=badges,
            )
            page.actions = self._with_actions(page, ["b 返回", "? 帮助"])
            return self._navigate(page)
        current = "true" if user.get("show_content") else "false"
        page = self._generic_page(
            route="/profile/show-content",
            title="向他人展示内容",
            header=["向他人展示内容"],
            rows=[f"当前: {current}", "可选: on / off（true / false）"],
            badges=badges,
            actions=["me show-content on|off", "b 返回", "? 帮助"],
            empty="未设置",
            data={"view": "profile_show_content", "user": user},
        )
        page = self._decorate(
            page, route="/profile/show-content", title="向他人展示内容",
            data={"view": "profile_show_content", "user": user, "refresh_command": "me show-content"},
            badges=badges,
        )
        return self._navigate(page)

    def _me_password(self, parsed: ParsedCommand) -> Page:
        code = str(parsed.options.get("code") or "").strip()
        new_password = str(parsed.options.get("new") or "").strip()
        me_id = self._current_user_id()
        user = dict(self._call_api("get_user", me_id) or {}) if me_id else {}
        badges = self._fetch_badges()
        if not code or not new_password:
            if self._factory_optional("build_profile_password") is not None:
                page = self._factory_make("build_profile_password", user, badges, width=self.width)
                page = self._decorate(
                    page, route="/profile/password", title=page.title or "修改密码",
                    data={"view": "profile_password", "user": user, "refresh_command": "me password"},
                    badges=badges,
                )
                page.actions = self._with_actions(page, ["b 返回", "? 帮助"])
                return self._navigate(page)
            raise make_error("INVALID_COMMAND", "用法：me password --code <邮箱验证码> --new <新密码>")
        self._call_api("change_password", {"code": code, "new_password": new_password})
        result = self._open_me_profile(parsed)
        return self._append_notice(result, "密码已更新")

    def _me_email(self, parsed: ParsedCommand) -> Page:
        email = str(parsed.options.get("email") or "").strip()
        code = str(parsed.options.get("code") or "").strip()
        current_code = str(parsed.options.get("current-code") or "").strip()
        me_id = self._current_user_id()
        user = dict(self._call_api("get_user", me_id) or {}) if me_id else {}
        badges = self._fetch_badges()
        if not email or not code:
            if self._factory_optional("build_profile_email") is not None:
                page = self._factory_make("build_profile_email", user, badges, width=self.width)
                page = self._decorate(
                    page, route="/profile/email", title=page.title or "换绑邮箱",
                    data={"view": "profile_email", "user": user, "refresh_command": "me email"},
                    badges=badges,
                )
                page.actions = self._with_actions(page, ["b 返回", "? 帮助"])
                return self._navigate(page)
            raise make_error("INVALID_COMMAND", "用法：me email --email <新邮箱> --code <新邮箱验证码>")
        body: dict[str, Any] = {"new_email": email, "new_code": code}
        if current_code:
            body["current_code"] = current_code
        self._call_api("change_email", body)
        result = self._open_me_profile(parsed)
        return self._append_notice(result, "邮箱已更新")

    def _me_privacy(self, parsed: ParsedCommand) -> Page:
        # Privacy page is read-only.  Password/email changes live in their own
        # explicit subcommands; never treat arbitrary --key values as a profile
        # PATCH payload.
        if parsed.options:
            raise make_error("INVALID_COMMAND", "用法：me privacy | me password ... | me email ...")
        me_id = self._current_user_id()
        user = dict(self._call_api("get_user", me_id) or {}) if me_id else {}
        badges = self._fetch_badges()
        if self._factory_optional("build_profile_privacy") is not None:
            page = self._factory_make("build_profile_privacy", user, badges, width=self.width)
            page = self._decorate(
                page,
                route="/profile/privacy",
                title=page.title or "隐私设置",
                data={
                    "view": "profile_privacy",
                    "user": user,
                    "refresh_command": "me privacy",
                },
                badges=badges,
            )
            page.actions = self._with_actions(page, ["me email", "me password", "b 返回", "? 帮助"])
            return self._navigate(page)
        privacy = user.get("privacy") if isinstance(user.get("privacy"), dict) else {}
        rows = [f"{key}: {value}" for key, value in privacy.items()] or ["（当前账号未返回隐私字段）"]
        page = self._generic_page(
            route="/profile/privacy",
            title="隐私设置",
            header=["隐私设置"],
            rows=rows,
            badges=badges,
            actions=["me email", "me password", "b 返回", "? 帮助"],
            empty="（当前账号未返回隐私字段）",
            data={"view": "profile_privacy", "user": user},
        )
        page = self._decorate(
            page, route="/profile/privacy", title="隐私设置",
            data={"view": "profile_privacy", "user": user, "refresh_command": "me privacy"}, badges=badges,
        )
        return self._navigate(page)

    def _cmd_user(self, parsed: ParsedCommand) -> Page:
        args = list(parsed.args)
        if not args:
            raise make_error("INVALID_COMMAND", "用法：user <id> | user friend <id> | user message <id>")
        sub = str(args[0]).lower()
        if sub in ("friend", "message"):
            if len(args) < 2:
                raise make_error("INVALID_COMMAND", f"用法：user {sub} <id>")
            user_id = str(args[1])
            if sub == "friend":
                self._call_api("friend_request", user_id)
                result = self._open_user_profile(user_id, parsed)
                return self._append_notice(result, "好友申请已发送")
            return self._open_private_with_user(user_id, parsed)
        return self._open_user_profile(str(args[0]), parsed)

    def _open_user_profile(self, user_id: Any, parsed: ParsedCommand) -> Page:
        user_id = str(user_id or "").strip()
        if not user_id:
            raise make_error("INVALID_COMMAND", "缺少用户 id")
        user = dict(self._call_api("get_user", user_id) or {})
        if not user:
            raise make_error("NOT_FOUND", f"用户不存在：{user_id}")
        public_id = str(user.get("short_id") or user_id)
        canonical_id = str(user.get("id") or user_id)
        relationship = self._call_api("get_relationship", canonical_id)
        relationship = dict(relationship) if isinstance(relationship, dict) else {}
        posts = self._rows(self._call_api("list_posts", owner=canonical_id, limit=20))
        badges = self._fetch_badges()
        previous = self._state.current
        origin_route = str(getattr(previous, "route", "") or "")
        page = self._factory_make("build_user_profile", user, relationship, posts, badges)
        page = self._decorate(
            page,
            route=f"/user/{public_id}",
            title=page.title or "用户主页",
            data={
                "view": "user_profile",
                "user": user,
                "relationship": relationship,
                "posts": posts,
                "badges": dict(badges),
                "origin_route": origin_route if origin_route and not origin_route.startswith("/user/") else "",
                "refresh_command": f"user {public_id}",
            },
            badges=badges,
        )
        relation = str(relationship.get("relation") or relationship.get("status") or "").lower()
        extras: list[str] = []
        if relation == "friend":
            extras.append(f"user message {public_id}")
        elif relation == "pending_received":
            extras.append("m requests")
        elif relation in ("", "none"):
            extras.extend([f"user friend {public_id}", f"user message {public_id}"])
        extras.extend([f"p user {public_id}", "b 返回", "r 刷新", "? 帮助"])
        page.actions = self._with_actions(page, extras)
        return self._navigate(page)

    def _peer_public_id(self, conversation: dict) -> str:
        """Short stable user id when available; UUID fallback for old servers."""
        peer = conversation.get("peer")
        if isinstance(peer, dict):
            value = peer.get("short_id") or peer.get("id")
            if value is not None and str(value) != "":
                return str(value)
        me = str(self._current_user_id() or "")
        for member in conversation.get("members") or []:
            user = member.get("user") if isinstance(member, dict) else member
            if isinstance(user, dict) and user.get("id") is not None:
                candidate = str(user["id"])
                if candidate != me:
                    return str(user.get("short_id") or candidate)
        for key in ("peer_short_id", "open_id", "peer_user_id", "user_id"):
            value = conversation.get(key)
            if value is not None and str(value) != "":
                return str(value)
        return ""

    def _peer_user_id(self, conversation: dict) -> str:
        """Immutable user primary key for a private conversation."""
        peer = conversation.get("peer")
        if isinstance(peer, dict) and peer.get("id") is not None:
            return str(peer["id"])
        me = str(self._current_user_id() or "")
        for member in conversation.get("members") or []:
            user = member.get("user") if isinstance(member, dict) else member
            if isinstance(user, dict) and user.get("id") is not None:
                candidate = str(user["id"])
                if candidate != me:
                    return candidate
        for key in ("peer_user_id", "user_id", "open_id"):
            value = conversation.get(key)
            if value is not None and str(value) != "":
                return str(value)
        return ""

    def _open_chats_target(self, target: Any, parsed: ParsedCommand) -> Page:
        """Open a private chat by the peer's user primary key."""
        user_id = str(target or "").strip()
        if not user_id:
            raise make_error("INVALID_COMMAND", "缺少用户 id")
        page = self._open_private_with_user(user_id, parsed)
        args = list(parsed.args)
        if len(args) == 3:
            # Convenience reply form: chats open <用户id> <内容>
            msg_type = "text"
            content = str(args[2]).strip()
        elif len(args) > 3:
            msg_type = args[2].lower()
            content = " ".join(str(x) for x in args[3:]).strip()
        else:
            msg_type = ""
            content = ""
        if not msg_type:
            return page
        if not content:
            raise make_error("INVALID_COMMAND", msg_type + " 消息缺少内容")
        if msg_type == "text":
            return self._send_text_on_page(page, content)
        if msg_type == "image":
            uploaded = self.client.upload_image(content)
            media_id = self._extract_media_id(uploaded)
            if not media_id:
                raise MediaError("图片上传未返回 media_id")
            payload: dict[str, Any] = {
                "segments": [{"type": "image", "media_id": str(media_id)}],
                "idempotency_key": uuid.uuid4().hex,
            }
            return self._send_payload_on_page(page, payload)
        raise make_error("UNSUPPORTED", "暂不支持消息类型：" + msg_type)

    def _private_conversation_for_user(self, user_id: str) -> dict | None:
        """Find (or create) the private conversation whose peer is `user_id`."""
        target = str(user_id or "").strip()
        if not target:
            return None
        for conv in self._list_conversations("private"):
            ids = set()
            peer = conv.get("peer")
            if isinstance(peer, dict):
                for key in ("id", "short_id"):
                    if peer.get(key) is not None:
                        ids.add(str(peer.get(key)))
            for member in conv.get("members") or []:
                user = member.get("user") if isinstance(member, dict) else member
                if isinstance(user, dict):
                    for key in ("id", "short_id"):
                        if user.get(key) is not None:
                            ids.add(str(user.get(key)))
            if target in ids:
                return self._conversation_detail(str(conv.get("id")), fallback=conv)
        opener = self._api("open_private_conversation")
        if opener is not None:
            conv = self._call_api("open_private_conversation", target)
            if isinstance(conv, dict) and conv.get("id") is not None:
                return conv
        return None

    def _open_private_with_user(self, user_id: str, parsed: ParsedCommand) -> Page:
        conv = self._private_conversation_for_user(str(user_id))
        if conv is not None:
            return self._navigate(self._build_conversation_page(conv, push=False))
        raise make_error(
            "NOT_FOUND",
            "还没有与该用户的私信会话；请先在消息中心发起私信（网页/手机端）后再用 user message",
        )

    def _cmd_favorites(self, parsed: ParsedCommand) -> Page:
        args = [str(arg).lower() for arg in parsed.args]
        sub = args[0] if args else ""
        type_filter = self._filter_value(parsed, self.FAVORITE_TYPES)
        if sub == "add":
            return self._favorite_add(parsed)
        if sub == "open":
            if len(args) < 2:
                raise make_error("INVALID_COMMAND", "用法：fav open <id>")
            return self._open_favorite(args[1], parsed)
        if sub == "remove":
            return self._favorite_remove(parsed)
        if sub and sub not in self.FAVORITE_TYPES:
            raise make_error(
                "INVALID_COMMAND",
                "用法：fav [--type all|message|post|live|voice|game] | fav open <id> | fav remove <收藏id>",
            )
        return self._favorites_hub(parsed, type_filter)

    def _add_page_footer_hint(self, page: Page, line: str) -> Page:
        page.data = dict(page.data or {})
        footer = list(page.data.get("footer") or [])
        if line not in footer:
            footer.append(line)
            page.data["footer"] = footer
            try:
                from ..render.text import compose_page_text

                page.text = compose_page_text(
                    page, width=int(page.data.get("_width") or self.width)
                )
            except Exception:
                pass
        return page

    def _current_target_id(self, kind: str) -> str:
        page = self._state.current
        data = dict(page.data or {}) if page is not None else {}
        if kind == "post":
            value = data.get("post_id") or (data.get("post") or {}).get("id")
        elif kind in ("voice", "live", "game"):
            value = data.get("room_id") or (data.get("room") or {}).get("id")
        else:
            value = None
        if value is None:
            raise make_error("INVALID_COMMAND", "当前页面没有可操作的目标")
        return str(value)

    def _favorite_current(self, kind: str, parsed: ParsedCommand) -> Page:
        target_id = self._current_target_id(kind)
        favorite_id = None
        if self._api("get_favorite_statuses") is not None:
            try:
                status = self._call_api("get_favorite_statuses", kind, [target_id]) or {}
                favorite_id = (status.get("statuses") or {}).get(str(target_id))
            except Exception:
                favorite_id = None
        if favorite_id:
            self._call_api("remove_favorite", favorite_id)
            notice = "已取消收藏"
        else:
            self._call_api("add_favorite", kind, target_id)
            notice = "已收藏"
        page = copy.deepcopy(self._state.current)
        return self._append_notice(page, notice)

    def _favorite_add(self, parsed: ParsedCommand) -> Page:
        args = list(parsed.args)
        if len(args) < 3:
            raise make_error("INVALID_COMMAND", "用法：fav add <post|voice|live|game|message> <id>")
        target_type = str(args[1]).lower()
        if target_type not in ("post", "voice", "live", "game", "message"):
            raise make_error(
                "INVALID_COMMAND", "收藏类型只能是 post|voice|live|game|message"
            )
        self._call_api("add_favorite", target_type, str(args[2]))
        result = self._favorites_hub(parsed, "all")
        return self._append_notice(result, "已加入收藏")

    def _share_title(self, share_type: str, target_id: str) -> str:
        from ..pages.common import conversation_title, user_display_name

        if share_type == "group":
            conv = self._conversation_detail(target_id)
            return conversation_title(conv, "")
        if share_type == "voice":
            room = dict(self._call_api("get_voice_room", target_id) or {})
            return str(room.get("name") or room.get("title") or "")
        if share_type == "live":
            room = dict(self._call_api("get_live_room", target_id) or {})
            return str(room.get("title") or room.get("name") or "")
        if share_type == "post":
            post = dict(self._call_api("get_post", target_id) or {})
            return str(post.get("title") or "")
        if share_type == "boardgame":
            room = dict(self._call_api("get_game", target_id) or {})
            return str(room.get("name") or room.get("title") or "")
        if share_type == "user":
            user = dict(self._call_api("get_user", target_id) or {})
            return user_display_name(user, "")
        return ""

    def _share_to(self, share_type: str, target_id: str, conversation: str, parsed: ParsedCommand) -> Page:
        from ..pages.common import conversation_title

        share_type = {"game": "boardgame", "post": "post"}.get(share_type, share_type)
        if share_type not in ("group", "voice", "live", "post", "boardgame", "user"):
            raise make_error(
                "INVALID_COMMAND",
                "分享类型只能是 group|voice|live|post|game|user",
            )
        title = self._share_title(share_type, target_id)
        if not title:
            raise make_error("INVALID_COMMAND", "目标缺少标题，无法生成分享卡片")
        try:
            conv = self._resolve_conversation(conversation)
        except Exception as exc:
            # The page action says "分享到 <用户id|群id>".  A bare user id is
            # resolved to that user's private conversation; group ids already
            # resolve through _resolve_conversation above.
            conv = self._private_conversation_for_user(conversation)
            if conv is None:
                raise exc
        conv_id = str(conv.get("id") or conv.get("conversation_id") or "")
        if not conv_id:
            raise make_error("NOT_FOUND", "目标会话缺少 id")
        payload = {
            "type": "share",
            "share_payload": {
                "share_type": share_type,
                "target_id": str(target_id),
                "title": title,
            },
            "idempotency_key": uuid.uuid4().hex,
        }
        self.client.send_message(conv_id, payload)
        # Web keeps the user on the shared content and shows a toast; don't
        # navigate away, otherwise p edit/delete right after p share break.
        current = self._state.current
        page = copy.deepcopy(current) if current is not None else self._build_conversation_page(conv, push=False)
        return self._append_notice(
            page, f"已分享到 {conversation_title(conv, '会话')}"
        )

    def _cmd_share(self, parsed: ParsedCommand) -> Page:
        args = list(parsed.args)
        if len(args) < 2:
            raise make_error("INVALID_COMMAND", "用法：share <type> <id> --to <用户id|群id>")
        target_type = str(args[0]).lower()
        target_id = str(args[1])
        to = parsed.options.get("to")
        if not to:
            raise make_error("INVALID_COMMAND", "缺少 --to <用户id|群id>")
        return self._share_to(target_type, target_id, str(to), parsed)

    def _share_current(self, kind: str, parsed: ParsedCommand) -> Page:
        target_id = self._current_target_id(kind)
        to = parsed.options.get("to")
        prefix = {"post": "p", "voice": "v", "live": "l", "game": "g"}.get(kind, kind)
        if not to:
            raise make_error("INVALID_COMMAND", f"用法：{prefix} share --to <用户id|群id>")
        return self._share_to(kind, target_id, str(to), parsed)

    def _favorites_hub(self, parsed: ParsedCommand, type_filter: str) -> Page:
        badges = self._fetch_badges()
        envelope = self._call_api(
            "list_favorites", type=None if type_filter == "all" else type_filter, limit=20
        )
        items, has_more, cursor = self._paged(envelope)
        items = [self._normalise_favorite_item(item) for item in items]
        page = self._factory_make(
            "build_favorites", items, badges, type_filter=type_filter
        )
        page = self._decorate(
            page,
            route="/favorites",
            title=page.title or "收藏",
            data={
                "view": "favorites",
                "type_filter": type_filter,
                "items": items,
                "has_more": has_more,
                "next_cursor": cursor,
                "list_kind": "favorites",
                "list_filter": type_filter,
                "badges": dict(badges),
                "refresh_command": f"fav --type {type_filter}",
            },
            badges=badges,
        )
        page.actions = self._with_actions(
            page,
            ["fav add <type> <id>", "fav open <id>", "fav remove <收藏id>", "n 下一页", "b 返回", "? 帮助"],
        )
        page = self._add_page_footer_hint(page, "添加收藏: fav add <type> <id>")
        return self._navigate(page)

    @staticmethod
    def _normalise_favorite_item(item: dict) -> dict:
        row = dict(item)
        target = row.get("target") if isinstance(row.get("target"), dict) else {}
        type_name = str(
            row.get("type")
            or row.get("favorite_type")
            or row.get("target_type")
            or target.get("type")
            or ""
        ).lower()
        row["type"] = type_name
        row["target_type"] = type_name
        target_id = (
            row.get("target_id")
            or target.get("id")
            or (row.get("id") if not target else None)
        )
        if target_id is not None:
            row["target_id"] = str(target_id)
        available = row.get("available")
        if available is None:
            available = target.get("available")
        row["available"] = True if available is None else bool(available)
        reason = (
            row.get("unavailable_reason")
            or row.get("reason")
            or target.get("unavailable_reason")
            or target.get("reason")
            or ""
        )
        if reason:
            row["unavailable_reason"] = str(reason)
        return row

    def _favorite_entry(self, target: Any, page: Page | None, allow_fetch: bool = True) -> dict:
        items = self._page_has_list(page, "items") if page is not None else []
        target_id = str(target)

        def match(rows: list[dict]) -> dict | None:
            for item in rows:
                target_obj = item.get("target") if isinstance(item.get("target"), dict) else item
                keys = (
                    item.get("id"),
                    item.get("favorite_id"),
                    self._id_of(target_obj),
                    item.get("target_id"),
                )
                if any(value is not None and str(value) == target_id for value in keys):
                    return item
            return None

        found = match(items)
        if found is not None:
            return found
        if allow_fetch:
            # Favorites are addressable from every page: fall back to the
            # server list instead of requiring the favorites page to be open.
            envelope = self._call_api("list_favorites", type=None, limit=100)
            fetched, _has_more, _cursor = self._paged(envelope)
            found = match([self._normalise_favorite_item(row) for row in fetched])
            if found is not None:
                return found
        raise make_error("NOT_FOUND", f"没有 id={target} 的收藏")

    def _open_favorite(self, target: Any, parsed: ParsedCommand) -> Page:
        page = self._state.current
        item = self._normalise_favorite_item(self._favorite_entry(target, page))
        if item.get("available") is False:
            reason = str(item.get("unavailable_reason") or "原内容已删除或不可见")
            raise make_error("NOT_FOUND", f"收藏不可用：{reason}")
        type_name = str(item.get("type") or item.get("favorite_type") or item.get("target_type") or "").lower()
        target_obj = item.get("target") if isinstance(item.get("target"), dict) else item
        target_id = self._id_of(target_obj) or self._id_of(item)
        if type_name in ("message", "chat"):
            conv_id = target_obj.get("conversation_id") if isinstance(target_obj, dict) else None
            conv_id = conv_id or item.get("conversation_id") or target_id
            conv = self._conversation_detail(str(conv_id))
            return self._navigate(self._build_conversation_page(conv, push=False))
        if type_name == "post":
            return self._open_post(str(target_id), parsed)
        if type_name == "live":
            return self._open_live_room(str(target_id), parsed)
        if type_name == "voice":
            return self._open_voice_room(str(target_id), parsed)
        if type_name in ("game", "boardgame"):
            return self._open_game_room(str(target_id), parsed)
        raise make_error("UNSUPPORTED", f"收藏类型暂不支持：{type_name or '未知'}")

    def _favorite_remove(self, parsed: ParsedCommand) -> Page:
        page = self._state.current
        if page is None or (page.data or {}).get("view") != "favorites":
            raise make_error("INVALID_COMMAND", "当前页面不是收藏页")
        args = list(parsed.args)
        if len(args) < 2:
            raise make_error("INVALID_COMMAND", "用法：fav remove <收藏id>")
        item = self._favorite_entry(args[1], page)
        favorite_id = item.get("id") or item.get("favorite_id")
        type_name = str(item.get("type") or item.get("favorite_type") or item.get("target_type") or "")
        target_obj = item.get("target") if isinstance(item.get("target"), dict) else item
        target_id = self._id_of(target_obj) or item.get("target_id")
        if favorite_id is not None:
            self._call_api("remove_favorite", favorite_id)
        elif type_name and target_id:
            self._call_api("remove_favorite", type_name, target_id)
        else:
            raise make_error("NOT_FOUND", "收藏项缺少 id")
        result = self._favorites_hub(parsed, str((page.data or {}).get("type_filter") or "all"))
        return self._append_notice(result, "已取消收藏")

    # ------------------------------------------------------------------
    # Chat page construction
    # ------------------------------------------------------------------
    def _build_conversation_page(self, conv: dict, push: bool = False) -> Page:
        conv_type = self._conv_type(conv)
        conv_id = str(conv.get("id") or conv.get("conversation_id") or "")
        if not conv_id:
            raise make_error("NOT_FOUND", "会话缺少 id")
        subgroups = self._fetch_subgroups(conv_id) if conv_type == "group" else []
        subgroup_id = None
        if conv_type == "group":
            subgroup_id = conv.get("active_subgroup_id") or conv.get("subgroup_id")
            if subgroup_id is None:
                default = next(
                    (row for row in subgroups if row.get("is_default")),
                    subgroups[0] if subgroups else None,
                )
                if default is not None:
                    subgroup_id = default.get("id")
        messages = self._fetch_messages(conv_id, PAGE_HISTORY_LIMIT, subgroup_id)
        return self._compose_chat(
            conv=conv,
            messages=messages,
            subgroups=subgroups,
            conv_type=conv_type,
            subgroup_id=subgroup_id,
            window_limit=PAGE_HISTORY_LIMIT,
            push=push,
        )

    def _compose_chat(
        self,
        conv: dict,
        messages: list[dict],
        subgroups: list[dict],
        conv_type: str,
        subgroup_id: Any = None,
        window_limit: int = PAGE_HISTORY_LIMIT,
        push: bool = False,
        badges: dict | None = None,
    ) -> Page:
        messages = self._annotate_message_identity(self._sort_messages(messages))
        badges = badges if badges is not None else self._fetch_badges()
        if conv_type == "group" and subgroup_id is not None:
            conv = dict(conv)
            conv["active_subgroup_id"] = subgroup_id
            conv.setdefault("subgroup_id", subgroup_id)
        page = self._render_chat(
            conv, messages, subgroups, conv_type, subgroup_id, window_limit, badges
        )
        marked = self._mark_visible_read(page, messages)
        if marked:
            # The header still shows the pre-read unread count.  Reduce it by
            # the messages we actually marked and re-render from the same
            # payload so header and status bar cannot disagree (29 vs 0).
            conv = dict(conv)
            old_unread = int(conv.get("unread_count") or 0)
            conv["unread_count"] = max(0, old_unread - marked)
            page = self._render_chat(
                conv, messages, subgroups, conv_type, subgroup_id, window_limit, badges
            )
            page.data = dict(page.data or {})
            page.data["read_marked"] = marked
            page.data["unread_before"] = old_unread
            # A failed mark_read leaves the red dot in place; a successful one
            # uses fresh server badges (which may lag, so _apply_status max()s
            # with the reduced per-conversation count).
            fresh = self._fetch_badges(strict=False)
            badges = fresh or badges
            self._apply_status(page, badges)
            page.data["badges"] = dict(badges)
        self._mark_page_media(page)
        if push:
            self._navigate(page)
        return page

    def _render_chat(
        self,
        conv: dict,
        messages: list[dict],
        subgroups: list[dict],
        conv_type: str,
        subgroup_id: Any,
        window_limit: int,
        badges: dict,
    ) -> Page:
        conv_id = str(conv.get("id") or conv.get("conversation_id") or "")
        self._track_conversation(conv_id, conv_type)
        self._subscribe_chat_ws()
        if conv_type == "group":
            builder = self._factory_optional("build_group_scene")
            if builder is not None:
                payload = {
                    "messages": messages,
                    "subgroups": subgroups,
                    "subgroup_id": subgroup_id,
                }
                try:
                    page = self._call_builder(builder, conv, "chat", payload, badges, width=self.width)
                except (ImportError, AttributeError):
                    page = self._factory_call(
                        "build_group_chat", conv, messages, subgroups, badges
                    )
            else:
                page = self._factory_call(
                    "build_group_chat", conv, messages, subgroups, badges
                )
            route = f"/group/{conv_id}/chat"
            fallback_title = "群聊"
            data: dict[str, Any] = {
                "view": "chat",
                "tab": "chat",
                "scene": "chat",
                "refresh_command": f"gr open {conv_id} chat",
            }
        else:
            page = self._factory_call("build_private_chat", conv, messages, badges)
            route = f"/chat/{conv_id}"
            fallback_title = "私信"
            data = {"view": "chat", "refresh_command": f"chats open {conv_id}"}
        page = page if isinstance(page, Page) else Page()
        data.update(
            {
                "conv": conv,
                "conv_id": conv_id,
                "conv_type": conv_type,
                "subgroup_id": subgroup_id,
                "window_limit": int(window_limit),
                "messages": messages,
                "subgroups": subgroups,
                "badges": dict(badges),
                "draft": self._state.drafts.get(conv_id),
                "current_user_id": self._current_user_id(),
            }
        )
        page = self._decorate(
            page,
            route=route,
            title=page.title or str(conv.get("title") or fallback_title),
            data=data,
            badges=badges,
        )
        if conv_type == "group":
            page.actions = self._with_actions(page, [self._group_tab_hint(conv_id)])
            page = self._add_group_hints(page)
        page = self._annotate_message_seqs(page, messages)
        return page

    def _annotate_message_seqs(self, page: Page, messages: list[dict]) -> Page:
        blocks = (page.data or {}).get("_blocks")
        if not isinstance(blocks, list):
            return page
        msg_blocks = [block for block in blocks if isinstance(block, dict) and block.get("kind") == "message"]
        # Each block carries its own seq/id from the message it was built from.
        # Do not pair blocks with the raw message list by position: the page
        # filters and deduplicates messages, so positions legitimately differ.
        for block in msg_blocks:
            seq = block.get("seq")
            if seq is None:
                continue
            sender = str(block.get("sender") or "")
            if block.get("mine"):
                # The renderer adds the "我 · " direction prefix itself. Keep
                # only the seq here so the header stays "我 · #283", not
                # "我 · #283 我".
                block["sender"] = f"#{seq}"
            elif not sender.startswith("#"):
                block["sender"] = f"#{seq} {sender}".strip()
        try:
            from ..render.text import compose_page_text

            page.text = compose_page_text(
                page, width=int((page.data or {}).get("_width") or self.width)
            )
        except Exception:
            pass
        return page

    def _reload_page(self, page: Page) -> Page:
        data = dict(page.data or {})
        conv = data.get("conv")
        conv_id = data.get("conv_id")
        if not conv or not conv_id:
            raise make_error("NOT_FOUND", "当前页面无法刷新")
        window_limit = int(data.get("window_limit") or PAGE_HISTORY_LIMIT)
        messages = self._fetch_messages(conv_id, window_limit, data.get("subgroup_id"))
        subgroups = self._fetch_subgroups(str(conv_id)) if data.get("conv_type") == "group" else []
        return self._compose_chat(
            conv=conv,
            messages=messages,
            subgroups=subgroups,
            conv_type=str(data.get("conv_type") or "private"),
            subgroup_id=data.get("subgroup_id"),
            window_limit=window_limit,
            push=False,
        )

    # ------------------------------------------------------------------
    # Message commands
    # ------------------------------------------------------------------
    def _cmd_text(self, parsed: ParsedCommand) -> Page:
        page = self._require_chat_page()
        content = parsed.text_content.strip()
        if not content:
            raise make_error("INVALID_COMMAND", "发送内容不能为空")
        return self._send_text_on_page(page, content)

    def _cmd_mixed(self, parsed: ParsedCommand) -> Page:
        page = self._require_chat_page()
        if not parsed.images:
            raise make_error("INVALID_COMMAND", "用法：mixed <文本> --image <路径>")
        if len(parsed.images) > MAX_PAGE_IMAGES:
            raise make_error("INVALID_COMMAND", f"一次最多 {MAX_PAGE_IMAGES} 张图片")
        text = parsed.text_content.strip()
        data = page.data or {}
        conv_id = str(data.get("conv_id"))
        if text:
            self._state.drafts.set(conv_id, text)

        segments: list[dict] = []
        if text:
            segments.append({"type": "text", "text": text})
        for path in parsed.images:
            uploaded = self.client.upload_image(path)
            media_id = self._extract_media_id(uploaded)
            if not media_id:
                raise MediaError(f"图片上传未返回 media_id：{path}")
            segments.append({"type": "image", "media_id": media_id})
        payload = {
            "segments": segments,
            "idempotency_key": uuid.uuid4().hex,
        }
        return self._send_payload_on_page(page, payload, clear_draft=bool(text))

    def _cmd_mention(self, parsed: ParsedCommand) -> Page:
        page = self._require_chat_page()
        data = dict(page.data or {})
        if data.get("conv_type") != "group":
            raise make_error("INVALID_COMMAND", "只有群聊支持 @ 提及")
        if not parsed.args:
            raise make_error("INVALID_COMMAND", "用法：mention <用户id> <内容>")
        target = parsed.args[0]
        content = (parsed.options.get("text") or " ".join(parsed.args[1:])).strip()
        conv_id = str(data.get("conv_id") or "")
        conv = data.get("conv") if isinstance(data.get("conv"), dict) else {}
        members = data.get("members")
        if not isinstance(members, list) or not members:
            members = self._fetch_group_members(conv_id, conv)
        user_id = self._resolve_member_id(members, target)
        if not user_id:
            raise make_error("NOT_FOUND", f"群成员不存在：{target}")
        segments: list[dict[str, Any]] = []
        if content:
            segments.append({"type": "text", "text": content})
        segments.append({"type": "mention", "user_id": str(user_id)})
        payload: dict[str, Any] = {
            "segments": segments,
            "idempotency_key": uuid.uuid4().hex,
        }
        subgroup_id = data.get("subgroup_id")
        if subgroup_id is not None:
            payload["subgroup_id"] = subgroup_id
        return self._send_payload_on_page(page, payload, clear_draft=bool(content))

    def _cmd_reply(self, parsed: ParsedCommand) -> Page:
        page = self._require_chat_page()
        if len(parsed.args) < 2 and "text" not in parsed.options:
            raise make_error("INVALID_COMMAND", "用法：reply <seq> <内容>")
        seq_token = parsed.args[0]
        content = parsed.options.get("text") or " ".join(parsed.args[1:])
        content = content.strip()
        if not content:
            raise make_error("INVALID_COMMAND", "回复内容不能为空")
        message = self._find_message(page, seq_token)
        media_id = self._message_id(message)
        payload = {
            "type": "text",
            "content": content,
            "reply_to": int(media_id) if str(media_id).isdigit() else media_id,
            "idempotency_key": uuid.uuid4().hex,
        }
        return self._send_payload_on_page(page, payload)

    def _cmd_recall(self, parsed: ParsedCommand) -> Page:
        page = self._require_chat_page()
        if not parsed.args:
            raise make_error("INVALID_COMMAND", "用法：recall <seq>")
        message = self._find_message(page, parsed.args[0])
        if str(message.get("status") or "") == "recalled":
            raise make_error("INVALID_COMMAND", "该消息已撤回，不能再次撤回")
        conv_id = str((page.data or {}).get("conv_id"))
        self.client.recall_message(conv_id, self._message_id(message))
        return self._reload_page(page)

    def _cmd_poke(self, parsed: ParsedCommand) -> Page:
        page = self._require_chat_page()
        target = parsed.text_content.strip()
        if not target:
            raise make_error("INVALID_COMMAND", "用法：poke <用户id>")
        user_id = self._resolve_member(page, target)
        if not user_id:
            conv_id = str((page.data or {}).get("conv_id") or "")
            try:
                members = self._rows(self._call_api("list_conversation_members", conv_id, limit=50))
            except Exception:
                members = []
            user_id = self._find_member_id(members, target)
        if not user_id:
            raise make_error("NOT_FOUND", f"会话成员不存在：{target}")
        payload = {
            "type": "poke",
            "content": str(user_id),
            "idempotency_key": uuid.uuid4().hex,
        }
        return self._send_payload_on_page(page, payload)

    # ------------------------------------------------------------------
    # History / status / wait / quit
    # ------------------------------------------------------------------
    def _cmd_next(self, parsed: ParsedCommand) -> Page:
        page = self._state.current
        if page is None:
            raise make_error("NOT_FOUND", "还没有打开任何页面")
        data = dict(page.data or {})
        view = str(data.get("view") or "")
        if view == "chat":
            return self._next_chat(page)
        if view == "search":
            return self._search_next(parsed)
        if data.get("list_kind"):
            return self._load_more_list(page)
        raise make_error("NOT_FOUND", "当前页面没有下一页")

    def _next_chat(self, page: Page) -> Page:
        data = page.data or {}
        messages = list(data.get("messages") or [])
        if not messages:
            raise make_error("NOT_FOUND", "没有更早的消息")
        oldest = self._min_seq(messages)
        older = self._fetch_messages(
            str(data.get("conv_id")),
            PAGE_HISTORY_PAGE,
            data.get("subgroup_id"),
            before_seq=oldest,
        )
        if not older:
            return self._append_notice(copy.deepcopy(page), "没有更早的消息")
        # Page builders render the latest window they are given.  Fetch a
        # generous slice and hand them only the previous page so /n visibly
        # moves backwards instead of re-rendering the same newest 20.
        older = self._sort_messages(older)
        page_messages = older[-PAGE_HISTORY_LIMIT:]
        result = self._compose_chat(
            conv=data.get("conv") or {},
            messages=page_messages,
            subgroups=list(data.get("subgroups") or []),
            conv_type=str(data.get("conv_type") or "private"),
            subgroup_id=data.get("subgroup_id"),
            window_limit=PAGE_HISTORY_LIMIT,
            push=False,
        )
        if data.get("home"):
            result.route = "/home"
            result.title = page.title
            result.data = dict(result.data or {})
            result.data.update({
                "home": True,
                "groups": data.get("groups") or [],
                "group_index": data.get("group_index") or 1,
                "refresh_command": "h",
            })
        return result

    def _apply_home_shell(self, result: Page, source: dict) -> Page:
        if source.get("home"):
            result.route = "/home"
            result.title = source.get("title") or result.title
            result.data = dict(result.data or {})
            result.data.update(
                {
                    "home": True,
                    "groups": source.get("groups") or [],
                    "group_index": source.get("group_index") or 1,
                    "refresh_command": "h",
                }
            )
        return result

    def _cmd_latest(self, parsed: ParsedCommand) -> Page:
        page = self._require_chat_page()
        data = dict(page.data or {})
        messages = self._fetch_messages(
            str(data.get("conv_id")),
            PAGE_HISTORY_LIMIT,
            data.get("subgroup_id"),
        )
        if not messages:
            raise make_error("NOT_FOUND", "没有消息")
        result = self._compose_chat(
            conv=data.get("conv") or {},
            messages=messages,
            subgroups=list(data.get("subgroups") or []),
            conv_type=str(data.get("conv_type") or "private"),
            subgroup_id=data.get("subgroup_id"),
            window_limit=PAGE_HISTORY_LIMIT,
            push=False,
        )
        result = self._apply_home_shell(result, data)
        result.data = dict(result.data or {})
        result.data["at_latest"] = True
        return result

    def _cmd_top(self, parsed: ParsedCommand) -> Page:
        page = self._require_chat_page()
        data = dict(page.data or {})
        all_messages = self._fetch_messages(
            str(data.get("conv_id")),
            1000,
            data.get("subgroup_id"),
        )
        if not all_messages:
            raise make_error("NOT_FOUND", "没有消息")
        first = self._sort_messages(all_messages)[:PAGE_HISTORY_LIMIT]
        result = self._compose_chat(
            conv=data.get("conv") or {},
            messages=first,
            subgroups=list(data.get("subgroups") or []),
            conv_type=str(data.get("conv_type") or "private"),
            subgroup_id=data.get("subgroup_id"),
            window_limit=PAGE_HISTORY_LIMIT,
            push=False,
        )
        result = self._apply_home_shell(result, data)
        result.data = dict(result.data or {})
        result.data["at_top"] = True
        if len(all_messages) <= PAGE_HISTORY_LIMIT:
            result = self._append_notice(result, "已到最早消息")
        return result

    def _load_more_list(self, page: Page) -> Page:
        data = dict(page.data or {})
        if not data.get("has_more") or not data.get("next_cursor"):
            return self._append_notice(copy.deepcopy(page), "没有更多")
        kind = str(data.get("list_kind"))
        filter_name = str(data.get("list_filter") or "all")
        cursor = data.get("next_cursor")
        owner = data.get("list_owner")
        old_rows = self._page_has_list(page, "rooms", "posts", "items")
        if kind == "voice":
            new_rows, has_more, next_cursor = self._paged(
                self._call_api("list_voice_rooms", filter=None if filter_name == "all" else filter_name, cursor=cursor, limit=20)
            )
        elif kind == "live":
            new_rows, has_more, next_cursor = self._paged(
                self._call_api("list_live_rooms", filter=None if filter_name == "all" else filter_name, cursor=cursor, limit=20)
            )
        elif kind == "games":
            new_rows, has_more, next_cursor = self._paged(
                self._call_api("list_games", filter=None if filter_name == "all" else filter_name, cursor=cursor, limit=20)
            )
        elif kind == "posts":
            new_rows, has_more, next_cursor = self._paged(
                self._call_api(
                    "list_posts",
                    filter=None if filter_name == "all" else filter_name,
                    owner=owner,
                    cursor=cursor,
                    limit=20,
                )
            )
        elif kind == "favorites":
            new_rows, has_more, next_cursor = self._paged(
                self._call_api("list_favorites", type=None if filter_name == "all" else filter_name, cursor=cursor, limit=20)
            )
        else:
            raise make_error("INVALID_COMMAND", f"当前列表不支持分页：{kind}")
        rows = old_rows + [row for row in new_rows if row not in old_rows]
        badges = self._fetch_badges()
        route, title, view = page.route, page.title, data.get("view")
        if kind == "posts":
            result = self._build_posts_page(
                rows, badges, filter_name, route=route, view=str(view or "posts"),
                title=title, has_more=has_more, cursor=next_cursor, owner=owner,
            )
        elif kind == "favorites":
            result = self._factory_make("build_favorites", rows, badges, type_filter=filter_name)
            result = self._decorate(
                result, route=route, title=title,
                data=dict(data, items=rows, has_more=has_more, next_cursor=next_cursor), badges=badges,
            )
        else:
            builder_name = {"voice": "build_voice_hub", "live": "build_live_hub", "games": "build_games_hub"}[kind]
            result = self._factory_make(builder_name, rows, badges, filter_name=filter_name)
            result = self._decorate(
                result, route=route, title=title,
                data=dict(data, rooms=rows, has_more=has_more, next_cursor=next_cursor), badges=badges,
            )
        result.actions = list(page.actions or [])
        return result

    def _cmd_status(self, parsed: ParsedCommand) -> Page:
        """Return the status bar only, without disturbing the current page."""
        badges = self._fetch_badges(strict=True)
        current = self._state.current
        page = copy.deepcopy(current) if current is not None else Page(route="/home", title="主页")
        page.route = str(getattr(current, "route", "") or "/home")
        page.title = str(getattr(current, "title", "") or "状态")
        page.actions = []
        page.status = status_from_badges(
            badges,
            connection=self._state.connection or "online",
            clock=self._safe_clock() or self._clock(),
        )
        page.text = page.status.render()
        # `st` must be status-only output: dropping the old block/footer data
        # also keeps the renderer from re-rendering the previous page body.
        page.data = {
            "status_only": True,
            "keep_current": True,
            "_blocks": [{"kind": "line", "text": line} for line in page.text.splitlines()],
        }
        return page

    def _cmd_wait(self, parsed: ParsedCommand, timeout: float = 15) -> Page:
        default = min(10.0, max(0.1, float(timeout or 10)))
        seconds = parse_duration(parsed.options.get("timeout"), default=default)
        start = self._change_counter
        changed = self._cond.wait_for(lambda: self._change_counter != start, timeout=seconds)
        # WS events update the in-memory badge cache; /wait must surface that
        # cache rather than overwriting it with a fresh server read.
        badges = dict(self._state.badges)
        if not badges:
            badges = self._fetch_badges(strict=False)
        current = self._state.current
        page = copy.deepcopy(current) if current is not None else self._blank_page()
        # Chat pages can really refresh their message window; other pages keep
        # their content and get an explicit result banner so `wait` never ends
        # silently.
        if changed and current is not None and (current.data or {}).get("conv_id"):
            try:
                page = self._reload_page(current)
            except Exception:
                page = copy.deepcopy(current)
        self._apply_status(page, badges)
        page.data = dict(page.data or {})
        page.data["wait"] = "changed" if changed else "timeout"
        page.data["wait_timed_out"] = not changed
        if changed:
            notice = f"✅ 收到新变化，页面已刷新（等待 {seconds:g}s 内）"
        else:
            notice = f"⏳ 等待超时：{seconds:g}s 内没有新消息或页面变化；可继续 r 刷新"
        blocks = list(page.data.get("_blocks") or [])
        page.data["_blocks"] = [
            {"kind": "line", "text": notice},
            {"kind": "line", "text": ""},
        ] + blocks
        # Keep a plain-text result even if a custom renderer stops consuming
        # _blocks; `wait` must always say whether it timed out or changed.
        page.text = notice + ("\n\n" + page.text if page.text else "")
        if current is None:
            page.route = "/status"
            page.title = "状态"
            page.text = page.status.render()
        return page

    def _cmd_help(self, parsed: ParsedCommand) -> Page:
        topic = parsed.args[0] if parsed.args else None
        requested = resolve_topic(str(topic)) if topic else None
        if requested and requested not in HELP_TOPICS:
            allowed = list(HELP_TOPICS)
            allowed.extend(alias for alias in HELP_ALIASES if alias not in allowed)
            raise make_error(
                "INVALID_COMMAND",
                "帮助主题：" + " | ".join(allowed),
            )
        text = help_text(requested or None)
        previous = self._state.current
        origin_route = str(getattr(previous, "route", "") or "")
        page = Page(route="/help", title="帮助", text=text)
        page.data = {"_blocks": [{"kind": "line", "text": line} for line in text.splitlines()]}
        page = self._decorate(
            page,
            route="/help",
            title="帮助",
            data={
                "nav": HELP_NAV,
                "header": ["帮助 · Phase 2" + (f" · {requested}" if requested else "")],
                "location": "Ayla / 帮助",
                "origin_route": origin_route if origin_route and origin_route != "/help" else "",
                "refresh_command": None,
            },
        )
        page.actions = self._with_actions(page, ["b 返回", "h 主页", "? 帮助", "q 退出"])
        return self._navigate(page)

    def _cmd_quit(self, parsed: ParsedCommand) -> Page:
        current = self._state.current
        page = copy.deepcopy(current) if current is not None else self._blank_page()
        page.data = dict(page.data or {})
        page.data["quit"] = True
        self._state.closed = True
        return page

    # ------------------------------------------------------------------
    # Sending helpers
    # ------------------------------------------------------------------
    def _send_text_on_page(self, page: Page, content: str) -> Page:
        data = page.data or {}
        conv_id = str(data.get("conv_id"))
        self._state.drafts.set(conv_id, content)
        payload = {
            "type": "text",
            "content": content,
            "idempotency_key": uuid.uuid4().hex,
        }
        if data.get("conv_type") == "group" and data.get("subgroup_id") is not None:
            payload["subgroup_id"] = data.get("subgroup_id")
        return self._send_payload_on_page(page, payload, clear_draft=True)

    def _send_payload_on_page(
        self,
        page: Page,
        payload: dict,
        clear_draft: bool = False,
    ) -> Page:
        data = page.data or {}
        conv_id = str(data.get("conv_id"))
        response = self.client.send_message(conv_id, payload)
        if clear_draft:
            self._state.drafts.clear(conv_id)
        extra = [response] if isinstance(response, dict) else []
        messages = self._fetch_messages(
            conv_id,
            int(data.get("window_limit") or PAGE_HISTORY_LIMIT),
            data.get("subgroup_id"),
            extra=extra,
        )
        return self._compose_chat(
            conv=data.get("conv") or {},
            messages=messages,
            subgroups=list(data.get("subgroups") or []),
            conv_type=str(data.get("conv_type") or "private"),
            subgroup_id=data.get("subgroup_id"),
            window_limit=int(data.get("window_limit") or PAGE_HISTORY_LIMIT),
            push=False,
        )

    # ------------------------------------------------------------------
    # Lookup / normalisation helpers
    # ------------------------------------------------------------------
    def _resolve_conversation(
        self,
        target: str,
        expected_kind: str | None = None,
    ) -> dict:
        target = str(target).strip()
        if not target:
            raise make_error("INVALID_COMMAND", "缺少目标会话")

        if target.isdigit():
            rows = self._rows_for(expected_kind)
            for row in rows:
                if str(row.get("id")) == target:
                    return self._conversation_detail(target, fallback=row)
            # No row-index fallback: a numeric target is the immutable
            # conversation id, even when it is outside the current page.
            return self._conversation_detail(target)

        # Direct backend id; try cached rows first to avoid a metadata call.
        for row in self._rows_for(expected_kind):
            if str(row.get("id")) == target:
                return self._conversation_detail(target, fallback=row)
        return self._conversation_detail(target)

    def _conversation_detail(self, conv_id: str, fallback: dict | None = None) -> dict:
        getter = getattr(self.client, "get_conversation", None)
        if callable(getter):
            conv = getter(conv_id, metadata=True)
            if isinstance(conv, dict) and conv:
                merged = dict(fallback or {})
                merged.update(conv)
                self._track_conversation(conv_id)
                self._subscribe_chat_ws()
                return merged
        raise make_error("NOT_FOUND", f"会话不存在：{conv_id}")

    def _rows_for(self, kind: str | None) -> list[dict]:
        page = self._state.current
        data = dict(page.data or {}) if page is not None else {}
        # Home is a recent-group chat, so its data carries the whole group list
        # (and view == "chat").  Any page that cached groups can resolve gN/n.
        if kind == "group" or (
            kind is None
            and (data.get("groups") is not None or data.get("view") in ("home", "groups"))
        ):
            rows = data.get("groups")
            if rows is not None:
                return list(rows)
            return self._list_conversations("group")
        if kind == "private" or (kind is None and data.get("view") in ("messages", "friends")):
            rows = data.get("conversations")
            if rows:
                return list(rows)
            return self._list_conversations("private")
        return []

    @staticmethod
    def _last_visible_message(conv: dict) -> dict:
        """Last non-recalled message with visible content, newest first."""
        candidates: list[dict] = []
        last = conv.get("last_message")
        if isinstance(last, dict):
            candidates.append(last)
        elif isinstance(last, str) and last.strip():
            return {"preview": last.strip()}
        messages = conv.get("messages")
        if isinstance(messages, list):
            candidates.extend(
                message for message in reversed(messages) if isinstance(message, dict)
            )
        for message in candidates:
            if str(message.get("status") or "") == "recalled":
                continue
            content = (
                message.get("content")
                or message.get("text")
                or message.get("preview")
                or ""
            )
            if not str(content).strip():
                message_type = str(message.get("type") or "")
                if message_type and message_type != "text":
                    content = f"[{message_type}]"
            if str(content).strip():
                return dict(message)
        return {}

    def _list_conversations(self, kind: str) -> list[dict]:
        lister = getattr(self.client, "list_conversations", None)
        if not callable(lister):
            return []
        result = lister(type=kind)
        if result is None:
            return []
        rows = [dict(row) for row in result if isinstance(row, dict)]
        for row in rows:
            visible = self._last_visible_message(row)
            row["last_visible_message"] = visible
            last = row.get("last_message")
            recalled = isinstance(last, dict) and str(
                (last or {}).get("status") or ""
            ) == "recalled"
            if recalled or not isinstance(last, dict):
                row["last_message"] = visible
            if recalled:
                # Home uses this to say 暂无可见消息 instead of 暂无消息.
                row["last_message_recalled"] = True
            self._track_conversation(
                row.get("id") or row.get("conversation_id"), kind
            )
        self._subscribe_chat_ws()
        return rows

    def _fetch_messages(
        self,
        conv_id: str,
        limit: int,
        subgroup_id: Any = None,
        before_seq: Any = None,
        extra: list[dict] | None = None,
    ) -> list[dict]:
        lister = getattr(self.client, "list_messages", None)
        messages: list[dict] = []
        if callable(lister):
            try:
                result = lister(
                    conv_id,
                    before_seq=before_seq,
                    limit=limit,
                    subgroup_id=subgroup_id,
                )
            except TypeError:
                result = lister(conv_id, before_seq=before_seq, limit=limit)
            messages = [dict(m) for m in (result or []) if isinstance(m, dict)]
        if extra:
            messages = self._merge_messages(messages, [m for m in extra if isinstance(m, dict)])
        messages = self._sort_messages(messages)
        seqs = [int(m.get("seq")) for m in messages if str(m.get("seq") or "").isdigit()]
        if seqs:
            cid = str(conv_id)
            self._last_seqs[cid] = max(self._last_seqs.get(cid, 0), max(seqs))
        return messages

    def _fetch_subgroups(self, conv_id: str) -> list[dict]:
        getter = getattr(self.client, "list_subgroups", None)
        if not callable(getter):
            return []
        try:
            result = getter(conv_id)
        except Exception:
            return []
        return [dict(row) for row in (result or []) if isinstance(row, dict)]

    def _fetch_group_members(self, conv_id: str, conv: dict | None = None) -> list[dict]:
        """Load group member rows for the info scene.

        api-expansion does not expose a chat-members method yet, but the
        backend route exists (GET /chat/conversations/<id>/members/).  Try the
        typed helpers first, then the raw client, then whatever the detail
        payload already carried.
        """
        for name in ("list_conversation_members", "list_group_members", "list_members"):
            method = self._api(name)
            if method is None:
                continue
            try:
                rows = self._rows(self._call_api(name, conv_id, limit=50))
            except Exception:
                rows = []
            if rows:
                return rows
        raw = getattr(self.client, "get", None)
        if callable(raw):
            try:
                data = raw(f"/chat/conversations/{conv_id}/members/", params={"limit": 50})
                rows = self._rows(data)
                if rows:
                    return rows
            except Exception:
                pass
        members = (conv or {}).get("members")
        return [dict(row) for row in (members or []) if isinstance(row, dict)]

    def _fetch_badges(self, strict: bool = False) -> dict:
        getter = getattr(self.client, "get_badges", None)
        if not callable(getter):
            if strict:
                raise ApiError(0, "API 客户端未实现 get_badges")
            return dict(self._state.badges)
        try:
            badges = getter()
        except Exception:
            if strict:
                raise
            return dict(self._state.badges)
        if isinstance(badges, dict):
            self._state.badges = dict(badges)
            return dict(badges)
        return dict(self._state.badges)

    def _require_chat_page(self) -> Page:
        page = self._state.current
        if page is None:
            raise make_error("NOT_FOUND", "还没有打开任何页面")
        data = page.data or {}
        if not data.get("conv_id") or data.get("view") != "chat":
            raise make_error("INVALID_COMMAND", "当前页面不是聊天页")
        return copy.deepcopy(page)

    def _find_message(self, page: Page, seq_token: str) -> dict:
        try:
            seq = int(str(seq_token))
        except (TypeError, ValueError):
            raise make_error("INVALID_COMMAND", f"消息序号无效：{seq_token}")
        messages = list((page.data or {}).get("messages") or [])
        for message in messages:
            try:
                if int(message.get("seq")) == seq:
                    return message
            except (TypeError, ValueError):
                continue
        if 1 <= seq <= len(messages):
            return messages[seq - 1]
        raise make_error("NOT_FOUND", f"消息不存在：{seq_token}")

    def _find_member_id(self, members: list[dict], target: str) -> str | None:
        text = str(target or "").strip()
        if text.isdigit():
            return text
        for member in members:
            user = member.get("user") if isinstance(member, dict) else member
            user = user if isinstance(user, dict) else member
            if not isinstance(user, dict):
                continue
            uid = user.get("id")
            names = {
                str(uid or ""),
                str(user.get("username") or ""),
                str(user.get("nickname") or ""),
            }
            if text in names and uid is not None:
                return str(uid)
        return None

    def _resolve_member(self, page: Page, target: str) -> str | None:
        conv = (page.data or {}).get("conv") or {}
        target_str = str(target).strip()
        for member in conv.get("members") or []:
            user = member.get("user") if isinstance(member, dict) else None
            user = user if isinstance(user, dict) else member
            if not isinstance(user, dict):
                continue
            uid = user.get("id")
            names = {
                str(uid or ""),
                str(user.get("username") or ""),
                str(user.get("nickname") or ""),
            }
            if target_str in names:
                return str(uid) if uid is not None else None
        if target_str.isdigit():
            return target_str
        return None

    def _message_id(self, message: dict) -> str:
        mid = message.get("id")
        if mid is None:
            raise make_error("NOT_FOUND", "消息缺少 id")
        return str(mid)

    def _extract_media_id(self, uploaded: Any) -> str | None:
        if isinstance(uploaded, str):
            return uploaded
        if isinstance(uploaded, dict):
            for key in ("media_id", "mediaId", "id"):
                value = uploaded.get(key)
                if value:
                    return str(value)
            nested = uploaded.get("media")
            if isinstance(nested, dict):
                return self._extract_media_id(nested)
        return None

    def _conv_type(self, conv: dict) -> str:
        value = str(conv.get("type") or conv.get("conversation_type") or "").lower()
        if value in ("group", "private"):
            return value
        if value == "1":
            return "private"
        if value == "2":
            return "group"
        return "group" if conv.get("members_complete") is False else "private"

    def _sort_messages(self, messages: list[dict]) -> list[dict]:
        def key(message: dict) -> int:
            try:
                return int(message.get("seq") or 0)
            except (TypeError, ValueError):
                return 0

        return sorted(messages, key=key)

    @staticmethod
    def _looks_like_uuid(value: Any) -> bool:
        text = str(value or "").strip()
        if len(text) == 36 and text.count("-") == 4:
            return all(part for part in text.split("-"))
        return len(text) >= 24 and text.isalnum()

    def _annotate_message_identity(self, messages: list[dict]) -> list[dict]:
        """Give every message a stable sender name and an is_self flag."""
        me = self._current_user_id()
        out: list[dict] = []
        for message in messages:
            item = dict(message)
            sender_id = item.get("sender_id")
            sender = item.get("sender") if isinstance(item.get("sender"), dict) else {}
            if sender_id is None and sender:
                sender_id = sender.get("id") or sender.get("user_id")
            if me is not None and sender_id is not None:
                item["is_self"] = str(sender_id) == str(me)
            name = str(item.get("sender_name") or "").strip()
            if not name and sender:
                name = str(
                    sender.get("nickname")
                    or sender.get("name")
                    or sender.get("username")
                    or ""
                ).strip()
            if not name:
                name = str(
                    item.get("sender_nickname")
                    or item.get("nickname")
                    or item.get("username")
                    or ""
                ).strip()
            if item.get("is_self"):
                name = "我"
            elif not name or self._looks_like_uuid(name):
                name = "用户"
            item["sender_name"] = name
            if item.get("sender_id") is None and sender_id is not None:
                item["sender_id"] = sender_id
            out.append(item)
        return out

    @staticmethod
    def _message_minute(message: dict) -> str:
        created = str(message.get("created_at") or message.get("time") or "")
        return created[:16]

    def _merge_messages(self, older: list[dict], newer: list[dict]) -> list[dict]:
        """Merge two message windows without duplicating live/echo rows.

        Server rows and local send responses can describe the same message with
        different ids (or one side missing an id).  Match by id, then seq, then
        the same sender/content/minute tuple; newer fields win.
        """
        out: list[dict] = []
        by_id: dict[str, dict] = {}
        by_seq: dict[str, dict] = {}
        by_content: dict[tuple[str, str, str], dict] = {}

        def index(message: dict) -> None:
            mid = message.get("id")
            if mid is not None:
                by_id[str(mid)] = message
            seq = message.get("seq")
            if seq is not None:
                by_seq[str(seq)] = message
            sender = str(message.get("sender_id") or "")
            content = str(message.get("content") or message.get("text") or "")
            minute = self._message_minute(message)
            if sender and content and minute:
                by_content[(sender, content, minute)] = message

        for message in list(older) + list(newer):
            existing = None
            mid = message.get("id")
            if mid is not None:
                existing = by_id.get(str(mid))
            if existing is None and message.get("seq") is not None:
                existing = by_seq.get(str(message.get("seq")))
            if existing is None:
                sender = str(message.get("sender_id") or "")
                content = str(message.get("content") or message.get("text") or "")
                minute = self._message_minute(message)
                if sender and content and minute:
                    existing = by_content.get((sender, content, minute))
            if existing is not None:
                for key, value in message.items():
                    if value is not None and value != "":
                        existing[key] = value
                index(existing)
                continue
            out.append(message)
            index(message)
        return out

    def _min_seq(self, messages: list[dict]) -> int | None:
        values: list[int] = []
        for message in messages:
            try:
                values.append(int(message.get("seq")))
            except (TypeError, ValueError):
                continue
        return min(values) if values else None

    def _mark_visible_read(self, page: Page, messages: list[dict]) -> int:
        conv_id = (page.data or {}).get("conv_id")
        if not conv_id:
            return 0
        marker = getattr(self.client, "mark_read", None)
        if not callable(marker):
            return 0
        me = self._current_user_id()
        errors: list[str] = []
        marked = 0
        for message in messages:
            if message.get("read_by_me"):
                continue
            if str(message.get("status") or "") == "recalled":
                continue
            if str(message.get("type") or "") == "poke":
                continue
            sender = message.get("sender_id")
            if me is not None and sender is not None and str(sender) == str(me):
                continue
            mid = message.get("id")
            if mid is None:
                continue
            try:
                marker(str(conv_id), str(mid))
                marked += 1
            except Exception as exc:
                errors.append(str(exc))
        if errors:
            page.data = dict(page.data or {})
            page.data["read_errors"] = errors
        return marked

    def _current_user_id(self) -> str | None:
        if self._me_loaded:
            return self._me_id
        getter = getattr(self.client, "current_user", None)
        if callable(getter):
            try:
                user = getter()
                if isinstance(user, dict) and user.get("id") is not None:
                    self._me_id = str(user.get("id"))
            except Exception:
                self._me_id = None
        self._me_loaded = True
        return self._me_id

    def _mark_page_media(self, page: Page) -> None:
        for media in page.media or []:
            if getattr(media, "kind", None) == "image" and getattr(media, "status", None) == "ready":
                self._state.seen.mark(getattr(media, "media_id", None))

    # ------------------------------------------------------------------
    # Page helpers / lifecycle
    # ------------------------------------------------------------------
    def _decorate(
        self,
        page: Page | None,
        route: str,
        title: str | None = None,
        data: dict | None = None,
        badges: dict | None = None,
    ) -> Page:
        if page is None:
            page = Page()
        page.route = route
        page.title = title if title is not None else (page.title or route)
        merged = dict(page.data or {})
        merged.update(data or {})
        page.data = self._sanitize_data(merged)
        self._strip_layer_hints(page)
        page.actions = self._slim_actions(page.actions)
        if badges is not None:
            self._apply_status(page, badges)
        page.loading = False
        page.error = None
        return page

    def _apply_status(self, page: Page, badges: dict | None = None) -> None:
        if badges is None:
            badges = self._state.badges
        badges = dict(badges or {})
        data = page.data or {}
        groups = data.get("groups")
        conversations = data.get("conversations")
        conv = data.get("conv")
        # Reconcile the status bar with what the page itself shows.  The
        # backend badges payload can lag behind a conversation's own
        # unread_count (e.g. header 未读 29 while badges.group_unread == 0);
        # showing 0 there is worse than showing the page count.  Never
        # pre-clear unread; max() only raises the badge to match the page.
        if isinstance(conv, dict):
            conv_type = str(
                data.get("conv_type") or conv.get("type") or conv.get("conversation_type") or ""
            ).lower()
            conv_unread = int(conv.get("unread_count") or 0)
            conv_mention = int(conv.get("mention_unread_count") or 0)
            if conv_type in ("group", "2", "group_chat"):
                if conv_unread > int(badges.get("group_unread") or 0):
                    badges["group_unread"] = conv_unread
                if conv_mention > int(badges.get("mention_unread") or 0):
                    badges["mention_unread"] = conv_mention
            elif conv_type in ("private", "1", "direct"):
                if conv_unread > int(badges.get("private_unread") or 0):
                    badges["private_unread"] = conv_unread
        if isinstance(groups, list):
            total = sum(int(row.get("unread_count") or 0) for row in groups if isinstance(row, dict))
            if total > int(badges.get("group_unread") or 0):
                badges["group_unread"] = total
            total_mention = sum(
                int(row.get("mention_unread_count") or 0) for row in groups if isinstance(row, dict)
            )
            if total_mention > int(badges.get("mention_unread") or 0):
                badges["mention_unread"] = total_mention
        if isinstance(conversations, list):
            total_private = sum(
                int(row.get("unread_count") or 0) for row in conversations if isinstance(row, dict)
            )
            if total_private > int(badges.get("private_unread") or 0):
                badges["private_unread"] = total_private
        if "post_unread" not in badges and "post_unread_count" not in badges:
            if isinstance(groups, list):
                badges["post_unread"] = sum(
                    int(group.get("post_unread_count") or 0) for group in groups
                )
            elif isinstance(conv, dict):
                badges["post_unread"] = int(conv.get("post_unread_count") or 0)
            else:
                badges["post_unread"] = int(page.status.post_unread or 0)
        page.status = status_from_badges(
            badges,
            connection=self._state.connection or "online",
            clock=self._safe_clock() or self._clock(),
        )

    def _navigate(self, page: Page) -> Page:
        current = self._state.current
        if current is not None and current.route != page.route:
            self._state.stack.push(current)
        return page

    def _commit(self, page: Page) -> Page:
        page.rev = self._state.next_rev()
        page.loading = False
        self._strip_layer_hints(page)
        page.actions = self._slim_actions(page.actions)
        page.data = self._sanitize_data(dict(page.data or {}))
        page.data.setdefault("width", self.width)
        if not page.data.get("status_only"):
            try:
                from ..render.text import compose_page_text

                page.text = compose_page_text(page, width=self.width)
            except Exception:
                pass
        # A status-only page is a read, not a navigation: keep the user's
        # current page and stack intact.
        if not (page.data.get("status_only") and page.data.get("keep_current")):
            self._state.current = page
            self._persist_stack()
            self._persist_current()
        self._change_counter += 1
        self._cond.notify_all()
        return page

    def _persist_stack(self) -> None:
        try:
            self.store.save_stack(self._state.stack.to_dicts())
        except Exception as exc:  # persistence must not break the REPL
            self._store_error = str(exc)

    def _persist_current(self) -> None:
        page = self._state.current
        if page is None:
            return
        try:
            self.store.set_meta("current_page", json.dumps(page_to_dict(page), ensure_ascii=False))
        except Exception as exc:  # persistence must not break the REPL
            self._store_error = str(exc)

    def _load_current_page(self) -> Page | None:
        try:
            raw = self.store.get_meta("current_page")
        except Exception:
            return None
        if not raw:
            return None
        try:
            payload = json.loads(raw)
            if not isinstance(payload, dict):
                return None
            return page_from_dict(payload)
        except Exception:
            return None

    @staticmethod
    def _strip_ayla_prefix(command: str) -> str:
        """Accept a leading `ayla`/`ayla-cli` token before the real command."""
        return re.sub(r"^\s*(?:ayla(?:-cli)?\s+)+", "", str(command or ""), flags=re.IGNORECASE).strip()

    def _load_stack(self) -> list[dict]:
        try:
            return self.store.load_stack()
        except Exception:
            return []

    def _blank_page(self) -> Page:
        return Page(
            rev=self._state.rev,
            route="/",
            title="Ayla",
            text="尚未加载页面。输入 h 开始。",
            actions=["h 主页", "m 消息", "? 帮助"],
        )

    def _factory_call(self, method: str, *args: Any) -> Page:
        builder = getattr(self.page_factory, method, None)
        if builder is None and method == "build_groups":
            builder = getattr(self.page_factory, "build_home", None)
        if builder is None:
            raise make_error("UNSUPPORTED", f"页面尚未实现：{method}")
        page = builder(*args)
        if page is None:
            page = Page()
        return page

    # ------------------------------------------------------------------
    # Error handling
    # ------------------------------------------------------------------
    def _failure(self, command: str, exc: Exception) -> CommandResult:
        code = self._error_code(exc)
        message = str(exc) or code
        if self._state.current is not None:
            page = copy.deepcopy(self._state.current)
        else:
            page = self._blank_page()
            page.text = f"错误：{message}"
            page.route = "/"
            page.title = "Ayla"
        page.error = message
        page.loading = False
        page.data = dict(page.data or {})
        page.data["error_code"] = code
        self._last_error = (code, message)
        return CommandResult(ok=False, command=command, page=page, error=message)

    def _error_code(self, exc: Exception) -> str:
        if isinstance(exc, CommandError):
            return str(getattr(exc, "code", "INVALID_COMMAND"))
        if isinstance(exc, AuthError):
            return "UNAUTHORIZED"
        if isinstance(exc, MediaError):
            return "MEDIA_ERROR"
        if isinstance(exc, ApiError):
            return {
                401: "UNAUTHORIZED",
                403: "FORBIDDEN",
                404: "NOT_FOUND",
            }.get(int(getattr(exc, "status", 0) or 0), "API_ERROR")
        return "API_ERROR"

    # ------------------------------------------------------------------
    # WebSocket glue (state-only; never stdout)
    # ------------------------------------------------------------------
    def start_ws(self) -> None:
        """Start chat/presence WS threads when an authenticated client exists."""
        with self._cond:
            self._start_ws(None)

    def _ensure_ws_locked(self) -> None:
        if self._ws_started or self._ws_handles:
            return
        if getattr(self.client, "access_token", None) and getattr(self.client, "base_url", None):
            self._start_ws(None)

    def _start_ws(self, ws_factory: Callable[[Callable[[Any], None]], Any] | None) -> None:
        if self._ws_started:
            return
        if ws_factory is not None:
            try:
                handle = ws_factory(self._on_ws_event)
                if handle is not None:
                    self._ws_handles.append(handle)
                    self._ws_started = True
                    if hasattr(handle, "subscribe"):
                        self._chat_ws = handle
                        self._prime_conversations()
            except Exception as exc:
                self._ws_error = str(exc)
            return

        starter = getattr(self.client, "start_ws", None)
        if callable(starter):
            try:
                handle = starter(self._on_ws_event)
                if handle is not None:
                    self._ws_handles.append(handle)
                    self._ws_started = True
                    if hasattr(handle, "subscribe"):
                        self._chat_ws = handle
                        self._prime_conversations()
            except Exception as exc:
                self._ws_error = str(exc)
            return

        base_url = getattr(self.client, "base_url", None)
        ensure = getattr(self.client, "ensure_access_token", None)
        if callable(ensure):
            try:
                ensure()
            except Exception:
                logger.debug("token refresh before WS failed", exc_info=True)
        token = getattr(self.client, "access_token", None)
        if not base_url or not token:
            # No session yet: execute() retries after a successful login.
            return
        try:
            from ..api import ws as ws_module
        except Exception:
            return
        chat_cls = getattr(ws_module, "ChatWsClient", None)
        presence_cls = getattr(ws_module, "PresenceWsClient", None)
        if not callable(chat_cls) or not callable(presence_cls):
            return
        try:
            chat = chat_cls(
                str(base_url),
                str(token),
                on_event=self._on_ws_event,
                on_state=lambda state: self._on_ws_status(state, "chat"),
            )
            presence = presence_cls(
                str(base_url),
                str(token),
                on_event=self._on_ws_event,
                on_state=lambda state: self._on_ws_status(state, "presence"),
            )
            chat.connect()
            presence.connect()
        except Exception as exc:
            self._ws_error = str(exc)
            return
        self._ws_handles.extend([chat, presence])
        self._ws_started = True
        self._chat_ws = chat
        self._prime_conversations()

    def _stop_handle(self, handle: Any) -> None:
        for name in ("stop", "close", "join"):
            action = getattr(handle, name, None)
            if name == "join" and action is not None:
                try:
                    action(timeout=1)
                except Exception:
                    pass
                continue
            if callable(action):
                try:
                    action()
                except Exception:
                    pass
                return

    def _ws_credentials(self) -> tuple[str | None, str | None]:
        ensure = getattr(self.client, "ensure_access_token", None)
        if callable(ensure):
            try:
                ensure()
            except Exception:
                logger.debug("token refresh for extra WS failed", exc_info=True)
        base_url = getattr(self.client, "base_url", None)
        token = getattr(self.client, "access_token", None)
        return (str(base_url) if base_url else None, str(token) if token else None)

    def _stop_extra_ws(self, kind: str) -> None:
        attr = "_live_ws_handle" if kind == "live" else "_voice_ws_handle"
        handle = getattr(self, attr, None)
        if handle is None:
            return
        setattr(self, attr, None)
        try:
            self._ws_handles.remove(handle)
        except ValueError:
            pass
        self._stop_handle(handle)

    def _ensure_live_ws(self, room_id: str) -> None:
        """Subscribe the live danmaku/viewer socket for the current room."""
        base_url, token = self._ws_credentials()
        if not base_url or not token or not room_id:
            return
        existing = getattr(self, "_live_ws_handle", None)
        if existing is not None and str(getattr(existing, "channel_id", "")) == str(room_id):
            return
        self._stop_extra_ws("live")
        try:
            from ..api.ws import LiveWsClient

            handle = LiveWsClient(
                base_url,
                token,
                str(room_id),
                on_event=self._on_ws_event,
                on_state=lambda state: self._on_ws_status(state, "live"),
            )
            handle.connect()
        except Exception as exc:
            self._ws_error = str(exc)
            logger.debug("live WS unavailable", exc_info=True)
            return
        self._live_ws_handle = handle
        self._ws_handles.append(handle)

    def _ensure_voice_ws(self, room_id: str) -> None:
        """Subscribe the voice member frame socket for the current room."""
        base_url, token = self._ws_credentials()
        if not base_url or not token or not room_id:
            return
        existing = getattr(self, "_voice_ws_handle", None)
        if existing is not None and str(room_id) in getattr(existing, "_subscribed", set()):
            return
        self._stop_extra_ws("voice")
        try:
            from ..api.ws import VoiceWsClient

            handle = VoiceWsClient(
                base_url,
                token,
                on_event=self._on_ws_event,
                on_state=lambda state: self._on_ws_status(state, "voice"),
            )
            handle.connect()
            handle.subscribe([str(room_id)])
        except Exception as exc:
            self._ws_error = str(exc)
            logger.debug("voice WS unavailable", exc_info=True)
            return
        self._voice_ws_handle = handle
        self._ws_handles.append(handle)

    def _on_ws_status(self, status: Any, channel: str = "chat") -> None:
        """Aggregate one socket's state; online wins over one dead socket."""
        with self._cond:
            if isinstance(status, dict):
                status = status.get("connection") or status.get("status")
            value = str(status or "").lower()
            if value not in ("online", "connecting", "offline"):
                return
            self._ws_channel_states[str(channel)] = value
            states = set(self._ws_channel_states.values())
            if "online" in states:
                aggregate = "online"
            elif "connecting" in states:
                aggregate = "connecting"
            else:
                aggregate = "offline"
            self._state.connection = aggregate
            if aggregate == "online":
                self._prime_conversations()
            self._change_counter += 1
            self._cond.notify_all()

    def _on_ws_event(self, event: Any) -> None:
        """Apply one WS frame to in-memory badges/status only."""
        with self._cond:
            try:
                if isinstance(event, dict):
                    badges = event.get("badges")
                    if isinstance(badges, dict):
                        self._state.badges.update(badges)
                    kind = str(event.get("type") or event.get("event") or "").lower()
                    if kind in ("message", "message_new", "new_message"):
                        conv = event.get("conversation") if isinstance(event.get("conversation"), dict) else {}
                        ctype = str(
                            event.get("conversation_type")
                            or conv.get("type")
                            or event.get("conv_type")
                            or ""
                        ).lower()
                        message_payload = event.get("message")
                        message_kind = ""
                        if isinstance(message_payload, dict):
                            message_kind = str(message_payload.get("type") or "")
                        message_kind = str(event.get("message_type") or message_kind or "")
                        if message_kind == "poke":
                            pass
                        elif ctype == "group":
                            self._state.badges["group_unread"] = int(
                                self._state.badges.get("group_unread") or 0
                            ) + 1
                        elif ctype == "private":
                            self._state.badges["private_unread"] = int(
                                self._state.badges.get("private_unread") or 0
                            ) + 1
                    elif kind in ("unread", "badges", "status"):
                        for key in (
                            "private_unread",
                            "group_unread",
                            "mention_unread",
                            "post_unread",
                            "requests",
                        ):
                            if key in event:
                                self._state.badges[key] = event[key]
                    elif kind == "presence":
                        conn = event.get("connection") or event.get("status")
                        if conn in ("online", "connecting", "offline"):
                            self._state.connection = str(conn)
                    if event.get("connection") in ("online", "connecting", "offline"):
                        self._state.connection = str(event.get("connection"))
                self._change_counter += 1
                self._cond.notify_all()
            except Exception:
                # WS must never kill the command loop or print to stdout.
                logger.debug("WS event ignored", exc_info=True)


__all__ = ["Runtime", "PageFactory", "DefaultPageFactory"]
