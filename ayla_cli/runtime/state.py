"""Persistent runtime state: page stack, drafts and seen-media tracking.

The runtime owns a single RuntimeState for the lifetime of the process.
Only serialisable snapshots are persisted by store; this module is
deliberately storage-agnostic and talks to a small protocol so tests can
inject an in-memory store when needed.
"""
from __future__ import annotations

import copy
from dataclasses import dataclass, field
from typing import Any, Protocol

from ..models import MediaRef, Page, StatusBar


class StateStore(Protocol):
    """Storage surface the runtime needs from ayla_cli.runtime.store."""

    def load_drafts(self) -> dict[str, str]: ...
    def save_draft(self, scope: str, text: str) -> None: ...
    def delete_draft(self, scope: str) -> None: ...
    def load_stack(self) -> list[dict[str, Any]]: ...
    def save_stack(self, pages: list[dict[str, Any]]) -> None: ...
    def load_seen_media(self) -> set[str]: ...
    def add_seen_media(self, media_id: str) -> bool: ...
    def clear_seen_media(self) -> None: ...
    def close(self) -> None: ...


def _status_to_dict(status: StatusBar) -> dict[str, Any]:
    return {
        "private_unread": status.private_unread,
        "group_unread": status.group_unread,
        "mention_unread": status.mention_unread,
        "post_unread": status.post_unread,
        "requests": status.requests,
        "connection": status.connection,
        "clock": status.clock,
        "media": status.media,
    }


def _status_from_dict(data: dict[str, Any] | None) -> StatusBar:
    data = data or {}
    return StatusBar(
        private_unread=int(data.get("private_unread") or 0),
        group_unread=int(data.get("group_unread") or 0),
        mention_unread=int(data.get("mention_unread") or 0),
        post_unread=int(data.get("post_unread") or 0),
        requests=int(data.get("requests") or 0),
        connection=str(data.get("connection") or "online"),
        clock=str(data.get("clock") or ""),
        media=data.get("media"),
    )


def _media_to_dict(media: MediaRef) -> dict[str, Any]:
    return {
        "ref": media.ref,
        "kind": media.kind,
        "media_id": media.media_id,
        "descriptor": copy.deepcopy(media.descriptor),
        "status": media.status,
        "marker": media.marker,
    }


def _media_from_dict(data: dict[str, Any]) -> MediaRef:
    return MediaRef(
        ref=str(data.get("ref") or ""),
        kind=str(data.get("kind") or "image"),
        media_id=data.get("media_id"),
        descriptor=copy.deepcopy(data.get("descriptor")),
        status=str(data.get("status") or "ready"),
        marker=data.get("marker"),
    )


def page_to_dict(page: Page) -> dict[str, Any]:
    """Serialise a Page into a plain JSON-friendly mapping."""
    return {
        "rev": page.rev,
        "route": page.route,
        "title": page.title,
        "text": page.text,
        "media": [_media_to_dict(m) for m in page.media],
        "status": _status_to_dict(page.status),
        "actions": list(page.actions),
        "loading": page.loading,
        "error": page.error,
        "data": copy.deepcopy(page.data),
    }


def page_from_dict(data: dict[str, Any]) -> Page:
    """Rebuild a Page from page_to_dict output."""
    return Page(
        rev=int(data.get("rev") or 0),
        route=str(data.get("route") or ""),
        title=str(data.get("title") or ""),
        text=str(data.get("text") or ""),
        media=[_media_from_dict(m) for m in (data.get("media") or [])],
        status=_status_from_dict(data.get("status")),
        actions=list(data.get("actions") or []),
        loading=bool(data.get("loading")),
        error=data.get("error"),
        data=copy.deepcopy(data.get("data") or {}),
    )


@dataclass
class PageStack:
    """Bounded LIFO stack used by /b (back)."""

    max_depth: int = 50
    entries: list[Page] = field(default_factory=list)

    def push(self, page: Page | None) -> None:
        if page is None:
            return
        # Repeated navigation to the same logical route must not create a
        # duplicate frame; this keeps /b predictable after /r and /st.
        if self.entries and self.entries[-1].route == page.route:
            return
        self.entries.append(page)
        overflow = len(self.entries) - self.max_depth
        if overflow > 0:
            del self.entries[:overflow]

    def pop(self) -> Page | None:
        if not self.entries:
            return None
        return self.entries.pop()

    def clear(self) -> None:
        self.entries.clear()

    def __len__(self) -> int:
        return len(self.entries)

    def to_dicts(self) -> list[dict[str, Any]]:
        return [page_to_dict(p) for p in self.entries]

    @classmethod
    def from_dicts(cls, rows: list[dict[str, Any]] | None, max_depth: int = 50) -> "PageStack":
        entries = [page_from_dict(r) for r in (rows or [])]
        if len(entries) > max_depth:
            entries = entries[-max_depth:]
        return cls(max_depth=max_depth, entries=entries)


class DraftBook:
    """Per-conversation composer drafts, write-through to the store."""

    def __init__(self, store: StateStore):
        self._store = store
        try:
            self._cache: dict[str, str] = dict(store.load_drafts())
        except Exception:
            self._cache = {}

    def get(self, scope: str) -> str:
        return self._cache.get(str(scope), "")

    def set(self, scope: str, text: str) -> None:
        scope = str(scope)
        text = text or ""
        if text:
            self._cache[scope] = text
            self._store.save_draft(scope, text)
        else:
            self.clear(scope)

    def clear(self, scope: str) -> None:
        scope = str(scope)
        self._cache.pop(scope, None)
        self._store.delete_draft(scope)

    def snapshot(self) -> dict[str, str]:
        return dict(self._cache)


class SeenMedia:
    """Set of media ids already surfaced in this profile."""

    def __init__(self, store: StateStore):
        self._store = store
        try:
            self._seen: set[str] = set(store.load_seen_media())
        except Exception:
            self._seen = set()

    def mark(self, media_id: str | None) -> bool:
        if not media_id:
            return False
        media_id = str(media_id)
        if media_id in self._seen:
            return False
        self._seen.add(media_id)
        try:
            self._store.add_seen_media(media_id)
        except Exception:
            pass
        return True

    def seen(self, media_id: str | None) -> bool:
        return bool(media_id) and str(media_id) in self._seen

    def snapshot(self) -> set[str]:
        return set(self._seen)


@dataclass
class RuntimeState:
    """All mutable state owned by a persistent runtime instance."""

    rev: int = 0
    current: Page | None = None
    stack: PageStack = field(default_factory=PageStack)
    drafts: DraftBook | None = None
    seen: SeenMedia | None = None
    badges: dict[str, Any] = field(default_factory=dict)
    connection: str = "online"
    closed: bool = False

    def next_rev(self) -> int:
        self.rev += 1
        return self.rev
