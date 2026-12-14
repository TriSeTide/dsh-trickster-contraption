"""Shared helpers for Ayla Phase 1 text pages.

The page builders in this package work on plain backend dictionaries
(ConversationSummary / ChatMessage / SubGroup shaped).  This module keeps the
formatting primitives that all page families need: CJK aware display width,
wrapping, status-bar construction, media collection and small text helpers.
Nothing here talks to the network or to the runtime.
"""
from __future__ import annotations

import re
import unicodedata
from datetime import datetime
from typing import Any, Iterable

from .. import config
from ..models import MediaRef, Page, StatusBar

# ---------------------------------------------------------------------------
# Width / wrapping
# ---------------------------------------------------------------------------

_MEDIA_MARKER_RE = re.compile(r"\[\[image:([A-Za-z0-9_-]+)\]\]")
_URL_RE = re.compile(r"https?://[^\s\u3000]+")
_MENTION_RE = re.compile(r"@[^\s\u3000，。！？、,.!?;；:：)）\]】]+")

_PROTECTED_RES = (_MEDIA_MARKER_RE, _URL_RE, _MENTION_RE)


def char_width(ch: str) -> int:
    """Display width of one character (East Asian / emoji aware)."""
    if not ch or ch == "\n":
        return 0
    if ch == "\t":
        return 4
    codepoint = ord(ch)
    # Emoji blocks are rendered double width by terminals even when
    # unicodedata reports N/A.  Ambiguous-width symbols (● ○ ★) stay 1 column.
    if 0x1F000 <= codepoint <= 0x1FAFF:
        return 2
    if unicodedata.combining(ch):
        return 0
    category = unicodedata.category(ch)
    if category in ("Mn", "Me", "Cf"):
        return 0
    if unicodedata.east_asian_width(ch) in ("W", "F"):
        return 2
    return 1


def display_width(text: str) -> int:
    return sum(char_width(ch) for ch in str(text or ""))


def truncate_display(text: str, max_width: int, suffix: str = "…") -> str:
    """Truncate text to at most max_width display columns."""
    text = str(text or "")
    if max_width <= 0:
        return ""
    if display_width(text) <= max_width:
        return text
    suffix_width = display_width(suffix)
    if suffix_width >= max_width:
        suffix = ""
        suffix_width = 0
    limit = max_width - suffix_width
    out: list[str] = []
    width = 0
    for ch in text:
        cw = char_width(ch)
        if width + cw > limit:
            break
        out.append(ch)
        width += cw
    return "".join(out) + suffix


def pad_display(text: str, width: int) -> str:
    text = str(text or "")
    gap = width - display_width(text)
    return text + (" " * gap) if gap > 0 else text


def _protected_end(text: str, index: int) -> int | None:
    for regex in _PROTECTED_RES:
        match = regex.match(text, index)
        if match:
            return match.end()
    return None


def _wrap_one(text: str, width: int, prefix: str, next_prefix: str) -> list[str]:
    lines: list[str] = []
    current = prefix
    current_width = display_width(prefix)
    index = 0
    length = len(text)

    while index < length:
        token_end = _protected_end(text, index)
        if token_end is not None:
            token = text[index:token_end]
        else:
            token = text[index]
            token_end = index + 1
        token_width = display_width(token)

        if token == " ":
            if current_width == display_width(prefix):
                index = token_end
                continue
            if current_width + token_width > width:
                lines.append(current.rstrip())
                prefix = next_prefix
                current = prefix
                current_width = display_width(prefix)
                index = token_end
                continue
            current += token
            current_width += token_width
            index = token_end
            continue

        available = width - current_width
        if current_width > display_width(prefix) and token_width > available:
            lines.append(current.rstrip())
            prefix = next_prefix
            current = prefix
            current_width = display_width(prefix)
            continue

        # A protected token (URL / @name / media marker) wider than the whole
        # body is split character by character as a last resort.
        if token_width > width - display_width(prefix):
            for ch in token:
                cw = char_width(ch)
                if current_width > display_width(prefix) and current_width + cw > width:
                    lines.append(current.rstrip())
                    prefix = next_prefix
                    current = prefix
                    current_width = display_width(prefix)
                current += ch
                current_width += cw
            index = token_end
            continue

        current += token
        current_width += token_width
        index = token_end

    lines.append(current.rstrip())
    return lines


def wrap_display(
    text: str,
    width: int,
    first_prefix: str = "",
    next_prefix: str = "",
) -> list[str]:
    """Wrap text to width display columns without breaking protected tokens.

    Explicit newlines in text are preserved.  first_prefix is used for the
    first physical line of the input, next_prefix for continuation lines.
    """
    width = max(1, int(width))
    raw = (
        str(text if text is not None else "")
        .replace("\r\n", "\n")
        .replace("\r", "\n")
        .replace("\t", "    ")
    )
    pieces = raw.split("\n")
    output: list[str] = []
    for position, piece in enumerate(pieces):
        prefix = first_prefix if position == 0 else next_prefix
        if piece == "":
            output.append(prefix.rstrip())
            continue
        output.extend(_wrap_one(piece, width, prefix, next_prefix))
    return output


# ---------------------------------------------------------------------------
# Time / value helpers
# ---------------------------------------------------------------------------


def as_int(value: Any, default: int = 0) -> int:
    try:
        if value is None or value == "":
            return default
        return int(value)
    except (TypeError, ValueError):
        return default


def as_text(value: Any) -> str:
    return "" if value is None else str(value)


def _parse_clock(value: Any) -> datetime | None:
    """Parse an ISO timestamp (or a bare HH:MM) into local naive time."""
    if not value:
        return None
    raw = str(value).strip()
    if not raw:
        return None
    try:
        parsed = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        match = re.search(r"\b(\d{2}):(\d{2})", raw)
        if not match:
            return None
        today = datetime.now()
        return today.replace(
            hour=int(match.group(1)), minute=int(match.group(2)), second=0, microsecond=0
        )
    if parsed.tzinfo is not None:
        parsed = parsed.astimezone().replace(tzinfo=None)
    return parsed


def format_clock(value: Any) -> str:
    """Turn an ISO timestamp into a short message clock (HH:MM)."""
    if not value:
        return "--:--"
    parsed = _parse_clock(value)
    return parsed.strftime("%H:%M") if parsed else "--:--"


def format_clock_with_date(
    value: Any, *, now: datetime | None = None, always_date: bool = False
) -> str:
    """Clock that never hides the day when it is not today.

    Today keeps the compact ``HH:MM``; any other day carries the date
    (``MM-DD HH:MM``, with the year when it is not the current year).  This is
    the display used for cross-day chats and list previews so an ordered
    history never looks shuffled.  ``always_date`` forces the date even for
    today, which a window spanning several days needs so every row is
    unambiguous.  Invalid/missing values render as "".
    """
    parsed = _parse_clock(value)
    if parsed is None:
        return ""
    reference = now or datetime.now()
    if parsed.date() == reference.date() and not always_date:
        return parsed.strftime("%H:%M")
    if parsed.year == reference.year:
        return parsed.strftime("%m-%d %H:%M")
    return parsed.strftime("%Y-%m-%d %H:%M")


def object_ref(label: str, value: Any = None, index: Any = None) -> str:
    """A copyable, punctuation-free object reference such as ``[群 V7XW8J8V]``.

    Ids must never be glued to a trailing dot: a row starts with the bracketed
    reference, so copying it cannot pick up the list separator.  Rows with no
    public id fall back to an ordinal marked with ``#`` so it is visibly not a
    real id (``[群 #3]``).
    """
    label = as_text(label).strip() or "对象"
    key = as_text(value).strip()
    if key:
        return f"[{label} {key}]"
    if index is not None:
        return f"[{label} #{index}]"
    return f"[{label}]"


def status_from_badges(badges: dict[str, Any] | None) -> StatusBar:
    """Build a StatusBar from GET /me/badges/ (tolerant of missing keys)."""
    badges = dict(badges or {})
    requests_value = badges.get("requests")
    if requests_value is None:
        requests_value = (
            as_int(badges.get("friend_requests"))
            + as_int(badges.get("group_invites"))
            + as_int(badges.get("join_requests_pending"))
        )
    return StatusBar(
        private_unread=as_int(badges.get("private_unread")),
        group_unread=as_int(badges.get("group_unread")),
        mention_unread=as_int(badges.get("mention_unread")),
        post_unread=as_int(badges.get("post_unread", badges.get("post_unread_count"))),
        requests=as_int(requests_value),
        connection=as_text(badges.get("connection") or "online"),
        clock=as_text(badges.get("clock") or datetime.now().strftime("%H:%M:%S")),
        media=as_text(badges.get("media")) or None,
    )


# ---------------------------------------------------------------------------
# Conversation / message helpers
# ---------------------------------------------------------------------------

_USER_NAME_FALLBACK = "未知用户"


def user_display_name(user: Any, fallback: str = _USER_NAME_FALLBACK) -> str:
    if not isinstance(user, dict):
        return fallback
    return (
        as_text(user.get("nickname")).strip()
        or as_text(user.get("username")).strip()
        or as_text(user.get("name")).strip()
        or fallback
    )


def conversation_title(conv: dict[str, Any] | None, fallback: str = "会话") -> str:
    conv = dict(conv or {})
    title = as_text(conv.get("title")).strip()
    if title:
        return title
    peer = conv.get("peer")
    if isinstance(peer, dict):
        name = user_display_name(peer, "")
        if name:
            return name
    # Private detail responses may only carry members.  Choose a stable one
    # without pretending to know the current user id.
    members = conv.get("members") or []
    if len(members) == 1:
        name = user_display_name((members[0] or {}).get("user"), "")
        if name:
            return name
    return fallback


def user_index(conv: dict[str, Any] | None, messages: Iterable[dict[str, Any]] = ()) -> dict[str, dict[str, Any]]:
    """Map user id -> public user dict from conversation members and senders."""
    result: dict[str, dict[str, Any]] = {}
    conv = dict(conv or {})
    for member in conv.get("members") or []:
        user = (member or {}).get("user")
        if isinstance(user, dict) and user.get("id") is not None:
            result[str(user.get("id"))] = user
    peer = conv.get("peer")
    if isinstance(peer, dict) and peer.get("id") is not None:
        result[str(peer.get("id"))] = peer
    for message in messages:
        sender = (message or {}).get("sender")
        if isinstance(sender, dict) and sender.get("id") is not None:
            key = str(sender.get("id"))
            result[key] = {**result.get(key, {}), **sender}
    return result


def sender_name(message: dict[str, Any], users: dict[str, dict[str, Any]] | None = None) -> str:
    message = dict(message or {})
    sender = message.get("sender")
    if isinstance(sender, dict):
        name = user_display_name(sender, "")
        if name:
            return name
    user_id = message.get("sender_id")
    if users and user_id is not None and str(user_id) in users:
        name = user_display_name(users[str(user_id)], "")
        if name:
            return name
    return as_text(user_id) or _USER_NAME_FALLBACK


def preview_for_message(
    message: dict[str, Any],
    users: dict[str, dict[str, Any]] | None = None,
) -> str:
    """One-line preview used by lists and quote blocks (media becomes [图片])."""
    message = dict(message or {})
    if as_text(message.get("status")) == "recalled":
        return "[已撤回]"
    message_type = as_text(message.get("type") or "text")
    content = as_text(message.get("content"))

    if message_type == "mixed" and message.get("segments"):
        pieces: list[str] = []
        for segment in message["segments"]:
            segment = dict(segment or {})
            seg_type = as_text(segment.get("type"))
            if seg_type == "text":
                pieces.append(as_text(segment.get("text")))
            elif seg_type == "mention":
                user = segment.get("user")
                name = user_display_name(user, "") if isinstance(user, dict) else ""
                name = name or as_text(segment.get("name"))
                pieces.append(f"@{name or '用户'}")
            elif seg_type == "image":
                pieces.append("[图片]")
            elif seg_type == "video":
                pieces.append("[视频]")
            else:
                pieces.append("[媒体]")
        return "".join(pieces)

    if message_type == "image":
        return "[图片]"
    if message_type == "voice":
        return "[语音]"
    if message_type == "video":
        return "[视频]"
    if message_type == "emoji":
        return "[表情]"
    if message_type == "file":
        return content or "[文件]"
    if message_type == "share":
        payload = message.get("share_payload") or {}
        share_type = as_text((payload or {}).get("share_type"))
        labels = {
            "group": "群聊",
            "voice": "语音房",
            "live": "直播间",
            "post": "帖子",
            "boardgame": "桌游",
            "user": "用户",
        }
        label = labels.get(share_type, share_type or "内容")
        target_id = as_text((payload or {}).get("target_id")).strip()
        title = as_text((payload or {}).get("title")).strip()
        ref = f"[分享·{label} {target_id}]" if target_id else f"[分享·{label}]"
        return f"{ref} {title}" if title else (content or ref)
    if message_type == "poke":
        target_id = content.strip()
        target = (users or {}).get(str(target_id)) if target_id else None
        target_name = user_display_name(target, "对方") if isinstance(target, dict) else "对方"
        return f"{sender_name(message, users)} 戳了戳 {target_name}"
    if message_type == "system":
        return content or "[系统消息]"
    # Lists/tabs must not show a placeholder that reads like a broken message;
    # "暂无消息" states the absence plainly.  Chat bodies keep their own
    # "（空消息）" rendering via pages/chat.py.
    return content or "暂无消息"


def select_message_window(messages: Iterable[dict[str, Any]], limit: int | None = None) -> list[dict[str, Any]]:
    """Return the latest limit messages in ascending sequence order."""
    limit = config.PAGE_HISTORY_LIMIT if limit is None else max(1, int(limit))
    items = [dict(message or {}) for message in messages]
    if any("seq" in message for message in items):
        items.sort(key=lambda message: as_int(message.get("seq")))
    return items[-limit:]


# ---------------------------------------------------------------------------
# Media collection
# ---------------------------------------------------------------------------


def media_status(media_id: Any, descriptor: Any) -> str:
    """Map backend media descriptor state to MediaRef.status."""
    if not media_id and not descriptor:
        return "error"
    if isinstance(descriptor, dict):
        if descriptor.get("expired") is True:
            return "expired"
        raw_status = as_text(descriptor.get("status") or "ready")
        if raw_status == "ready":
            return "ready"
        if raw_status in ("processing", "pending", "uploading", "created"):
            return "loading"
        if raw_status == "expired":
            return "expired"
        return "error"
    # WS frames can carry only a media_id; the descriptor is filled in later.
    return "loading" if media_id else "error"


class MediaCollector:
    """Assigns stable page-local refs (m1, m2 ...) to image media."""

    def __init__(self) -> None:
        self.media: list[MediaRef] = []

    def image(self, media_id: Any, descriptor: Any = None) -> str:
        media_id_text = as_text(media_id) or None
        if not media_id_text and isinstance(descriptor, dict):
            media_id_text = as_text(descriptor.get("media_id")) or None
        ref = f"m{len(self.media) + 1}"
        status = media_status(media_id_text, descriptor)
        self.media.append(
            MediaRef(
                ref=ref,
                kind="image",
                media_id=media_id_text,
                descriptor=descriptor if isinstance(descriptor, dict) else None,
                status=status,
                marker=f"[[image:{ref}]]",
            )
        )
        return f"[[image:{ref}]]"


# ---------------------------------------------------------------------------
# Page assembly
# ---------------------------------------------------------------------------


def page_status(badges: dict[str, Any] | None) -> StatusBar:
    return status_from_badges(badges)


def page_location(*parts: str) -> str:
    cleaned = [as_text(part).strip() for part in parts if as_text(part).strip()]
    return "Ayla" + (" / " + " / ".join(cleaned) if cleaned else "")


def make_page(
    *,
    route: str,
    title: str,
    status: StatusBar,
    actions: list[str],
    data: dict[str, Any],
    blocks: list[dict[str, Any]],
    media: list[MediaRef] | None = None,
    rev: int = 0,
    loading: bool = False,
    error: str | None = None,
) -> Page:
    data = dict(data)
    data.setdefault("_blocks", blocks)
    return Page(
        rev=int(rev),
        route=route,
        title=title,
        text="",
        media=list(media or []),
        status=status,
        actions=list(actions),
        loading=bool(loading),
        error=error,
        data=data,
    )


def text_block(text: str, indent: str = "") -> dict[str, Any]:
    return {"kind": "line", "text": as_text(text), "indent": as_text(indent)}


def message_block(
    *,
    time_text: str,
    sender: str,
    body_lines: list[str],
    quote: str | None = None,
    mine: bool = False,
    seq: int | None = None,
    message_id: str | None = None,
) -> dict[str, Any]:
    return {
        "kind": "message",
        # An unknown timestamp stays empty; the renderer must not invent
        # "--:--" that looks like a real (but broken) clock.
        "time": as_text(time_text),
        "sender": as_text(sender),
        "body_lines": [as_text(line) for line in body_lines],
        "quote": as_text(quote) if quote else None,
        # "我" direction marker for messages the current user sent.
        "mine": bool(mine),
        # The message's own identity, not its position in the visible window:
        # blocks and messages can diverge after dedupe/filtering.
        "seq": seq,
        "message_id": as_text(message_id) if message_id is not None else None,
    }


def row_line(columns: list[str]) -> dict[str, Any]:
    return text_block("  ".join(part for part in columns if part is not None))


__all__ = [
    "MediaCollector",
    "as_int",
    "as_text",
    "char_width",
    "conversation_title",
    "display_width",
    "format_clock",
    "format_clock_with_date",
    "make_page",
    "media_status",
    "message_block",
    "object_ref",
    "pad_display",
    "page_location",
    "page_status",
    "preview_for_message",
    "row_line",
    "select_message_window",
    "sender_name",
    "status_from_badges",
    "text_block",
    "truncate_display",
    "user_display_name",
    "user_index",
    "wrap_display",
]
