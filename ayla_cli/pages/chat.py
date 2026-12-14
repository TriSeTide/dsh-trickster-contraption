"""Group chat and private chat text page builders."""
from __future__ import annotations

from typing import Any, Iterable

from .. import config
from ..models import Page
from ..render.text import compose_page_text
from .common import (
    MediaCollector,
    as_int,
    as_text,
    conversation_title,
    format_clock,
    format_clock_with_date,
    make_page,
    message_block,
    page_location,
    page_status,
    preview_for_message,
    select_message_window,
    sender_name,
    text_block,
    truncate_display,
    user_display_name,
    user_index,
)

NAV = "Ayla   主页   语音   直播   帖子   桌游       搜索   我"

# Wide-screen group shell tabs, in the exact order used by the web channel
# sidebar / narrow top tabs.  The CLI renders them as a text tab strip on every
# group scene page so the user can always see and switch scenes.
GROUP_SCENE_ORDER = ("chat", "voice", "live", "posts", "games", "info")
GROUP_SCENE_LABELS = {
    "chat": "聊天",
    "voice": "语音",
    "live": "直播",
    "posts": "帖子",
    "games": "桌游",
    "info": "群资料",
}


def group_tabs_line(conv: dict[str, Any], active_scene: str = "chat") -> str:
    """Render the group name plus the six scene tabs with the active one marked."""
    title = conversation_title(conv, "群聊")
    cells: list[str] = []
    for key in GROUP_SCENE_ORDER:
        label = GROUP_SCENE_LABELS[key]
        cells.append(f"[{label}]" if key == active_scene else label)
    return f"{title} › " + "  ".join(cells)


def group_navigation_hints() -> list[str]:
    """Short, slash-free hints for group / subgroup / tab switching."""
    return [
        "群切换 gr",
        "子群切换 gr subgroup <id>",
        "群页切换 gr tab <tab>",
    ]


def group_tab_hint() -> str:
    """Short, slash-free operation hint for switching group scenes."""
    return "gr tab <chat|voice|live|posts|games|info>"


def group_unread_for_header(conv: dict[str, Any], badges: dict[str, Any]) -> int:
    """Keep the group header unread count consistent with the status bar.

    The status bar is built from GET /me/badges/.  When that payload contains a
    group_unread value (even 0), use it so a header never says "未读 29" while
    the status bar says "●群 0".  Tests/fixtures without badges fall back to
    the per-conversation count.
    """
    if isinstance(badges, dict) and "group_unread" in badges:
        return as_int(badges.get("group_unread"))
    return as_int(conv.get("unread_count"))


_SHARE_LABELS = {
    "group": "群聊",
    "voice": "语音房",
    "live": "直播间",
    "post": "帖子",
    "boardgame": "桌游",
    "user": "用户",
}

_SHARE_OPEN_COMMANDS = {
    "group": "gr open {target} chat",
    "voice": "v open {target}",
    "live": "l open {target}",
    "post": "p open {target}",
    "boardgame": "g open {target}",
    "user": "user {target}",
}


def _duration_text(descriptor: Any) -> str:
    if not isinstance(descriptor, dict):
        return ""
    try:
        seconds = float(descriptor.get("duration") or 0)
    except (TypeError, ValueError):
        return ""
    if seconds <= 0:
        return ""
    return f" {int(round(seconds))}s"


def _segment_body(
    segments: Iterable[dict[str, Any]],
    media: MediaCollector,
    users: dict[str, dict[str, Any]],
) -> str:
    pieces: list[str] = []
    for segment in segments or []:
        segment = dict(segment or {})
        seg_type = as_text(segment.get("type"))
        if seg_type == "text":
            pieces.append(as_text(segment.get("text")))
        elif seg_type == "mention":
            user = segment.get("user")
            name = user_display_name(user, "") if isinstance(user, dict) else ""
            if not name:
                user_id = segment.get("user_id")
                known = users.get(str(user_id)) if user_id is not None else None
                name = user_display_name(known, "") if isinstance(known, dict) else ""
            name = name or as_text(segment.get("name")) or "用户"
            pieces.append(f"@{name}")
        elif seg_type == "image":
            descriptor = segment.get("media")
            media_id = segment.get("media_id")
            pieces.append(media.image(media_id, descriptor))
        elif seg_type == "video":
            pieces.append("[视频]")
        else:
            pieces.append(f"[{seg_type or '媒体'}]")
    return "".join(pieces) or "（空消息）"


def _cover_media_id(payload: dict[str, Any]) -> str | None:
    """Extract a media id from a share card cover URL."""
    cover = as_text((payload or {}).get("cover")).strip()
    if not cover:
        return None
    marker = "/media/"
    index = cover.find(marker)
    if index < 0:
        return None
    tail = cover[index + len(marker):].split("/", 1)[0].split("?", 1)[0]
    return tail or None


def _share_body(message: dict[str, Any], media: MediaCollector) -> list[str]:
    payload = message.get("share_payload") or {}
    share_type = as_text((payload or {}).get("share_type"))
    label = _SHARE_LABELS.get(share_type, share_type or "内容")
    title = as_text((payload or {}).get("title")).strip()
    subtitle = as_text((payload or {}).get("subtitle")).strip()
    target_id = as_text((payload or {}).get("target_id")).strip()
    ref = f"[分享·{label} {target_id}]" if target_id else f"[分享·{label}]"
    line = f"{ref} {title or as_text(message.get('content')) or '（无标题）'}"
    lines = [line]
    if subtitle:
        lines.append(subtitle)
    # Share cards carry a cover (post image / live or voice room poster).  Feed
    # it through the page media collector so MCP can attach the actual image,
    # not just a title.
    cover_id = _cover_media_id(payload)
    if cover_id:
        lines.append("封面：" + media.image(cover_id, {"media_id": cover_id, "status": "ready"}))
    # A share card must be actionable: without the target id the model can only
    # see a title and has no way to open the original object.
    open_command = _SHARE_OPEN_COMMANDS.get(share_type)
    if target_id and open_command:
        lines.append("打开：" + open_command.format(target=target_id))
    return lines


def _message_body(
    message: dict[str, Any],
    media: MediaCollector,
    users: dict[str, dict[str, Any]],
) -> list[str]:
    message = dict(message or {})
    message_type = as_text(message.get("type") or "text")
    content = as_text(message.get("content"))

    if as_text(message.get("status")) == "recalled":
        return ["[已撤回]"]
    if message_type == "mixed" and message.get("segments"):
        return _segment_body(message["segments"], media, users).split("\n")
    if message_type == "image":
        marker = media.image(message.get("media_id"), message.get("media"))
        return [marker]
    if message_type == "voice":
        return [f"[语音]{_duration_text(message.get('media'))}"]
    if message_type == "video":
        return [f"[视频]{_duration_text(message.get('media'))}"]
    if message_type == "emoji":
        return ["[表情]"]
    if message_type == "file":
        return [f"[文件] {content}".rstrip()]
    if message_type == "share":
        return _share_body(message, media)
    if message_type == "system":
        return [content or "[系统消息]"]
    if message_type == "poke":
        return [preview_for_message(message, users)]
    if content:
        return content.split("\n")
    return ["（空消息）"]


def _current_user_id(conv: dict[str, Any]) -> str | None:
    """Best-effort id of the current user, used for message direction marks.

    Runtime pages may attach ``current_user_id``/``current_user``; otherwise
    private chats infer direction from the peer (see :func:`_message_is_self`).
    """
    for key in ("current_user_id", "me_id", "self_id"):
        value = as_text(conv.get(key)).strip()
        if value:
            return value
    current = conv.get("current_user")
    if isinstance(current, dict):
        value = as_text(current.get("id") or current.get("user_id")).strip()
        if value:
            return value
    elif current is not None:
        value = as_text(current).strip()
        if value:
            return value
    return None


def _sender_user_id(message: dict[str, Any]) -> str | None:
    sender = message.get("sender")
    sender_id = message.get("sender_id")
    if sender_id is None and isinstance(sender, dict):
        sender_id = sender.get("id")
    return as_text(sender_id).strip() or None


def _looks_like_uuid(value: str) -> bool:
    """True for raw user ids (with or without dashes), which must not be shown."""
    compact = value.strip().replace("-", "")
    return len(compact) >= 12 and all(char in "0123456789abcdefABCDEF" for char in compact)


def _avatar_url(message: dict[str, Any], users: dict[str, dict[str, Any]]) -> str:
    """Return the sender's avatar URL from the message or the member index."""
    sender = message.get("sender")
    if isinstance(sender, dict):
        url = as_text(sender.get("avatar")).strip()
        if url:
            return url
    sender_id = _sender_user_id(message)
    user = users.get(sender_id or "")
    return as_text(user.get("avatar")).strip() if isinstance(user, dict) else ""


def _avatar_media_id(url: str) -> str:
    """Return the media id embedded in an avatar URL, when present."""
    marker = "/media/"
    if marker in url:
        tail = url.split(marker, 1)[1]
        return tail.split("/", 1)[0]
    return ""


def _display_sender(message: dict[str, Any], users: dict[str, dict[str, Any]]) -> str:
    """Display name for a chat row, preferring runtime annotations over raw ids."""
    annotated = as_text(message.get("sender_name")).strip()
    if annotated and annotated not in ("我", "用户"):
        return "用户" if _looks_like_uuid(annotated) else annotated
    name = sender_name(message, users)
    if _looks_like_uuid(name):
        return "用户"
    return name


def _message_is_self(
    message: dict[str, Any], conv: dict[str, Any], self_id: str | None
) -> bool:
    """Whether a chat row was sent by the current user ("我")."""
    flag = message.get("is_self")
    if flag is None:
        flag = message.get("mine")
    if isinstance(flag, bool):
        return flag
    if flag is not None:
        flag_text = as_text(flag).strip().lower()
        if flag_text in ("1", "true", "yes", "self", "me"):
            return True
        if flag_text in ("0", "false", "no"):
            return False
    if as_text(message.get("direction")).strip().lower() in (
        "out",
        "sent",
        "self",
        "mine",
        "me",
        "outgoing",
        "outbound",
    ):
        return True
    sender = message.get("sender")
    if isinstance(sender, dict) and (sender.get("is_me") is True or sender.get("is_self") is True):
        return True
    if as_text(message.get("sender_name")).strip() == "我":
        return True
    sender_id = _sender_user_id(message)
    if sender_id is None:
        return False
    if self_id:
        return sender_id == self_id
    if as_text(conv.get("type")) != "private":
        # Group/other conversations need an explicit current user id from the
        # runtime; guessing from the owner role would mark the wrong sender.
        return False
    # Private chats have exactly one peer: anyone else is the current user.
    peer = _peer(conv)
    peer_id = as_text((peer or {}).get("id")).strip()
    return bool(peer_id) and sender_id != peer_id


def _echo_key(message: dict[str, Any]) -> tuple[str, str, str, str]:
    return (
        _sender_user_id(message) or "",
        as_text(message.get("type") or "text"),
        as_text(message.get("content")),
        as_text(message.get("created_at")),
    )


def _dedupe_self_echo(
    messages: list[dict[str, Any]], conv: dict[str, Any], self_id: str | None
) -> list[dict[str, Any]]:
    """Drop duplicate copies of my own message in the visible window.

    Sending can put the local send response, the history snapshot and the WS
    echo in the same window.  Every row is identified by ``id`` first and by
    ``seq`` second (matching runtime ``_merge_messages``); an optimistic copy
    without a server id/seq is dropped when a completed row with the same
    author/type/body/time already exists.
    """
    completed = {
        _echo_key(message)
        for message in messages
        if message.get("seq") is not None and _message_is_self(message, conv, self_id)
    }
    result: list[dict[str, Any]] = []
    index_by_id: dict[str, int] = {}
    index_by_seq: dict[int, int] = {}
    for message in messages:
        message_id = as_text(message.get("id")).strip()
        seq_raw = message.get("seq")
        seq_key = None if seq_raw is None or as_text(seq_raw).strip() == "" else as_int(seq_raw)
        mine = _message_is_self(message, conv, self_id)
        if message_id and message_id in index_by_id:
            # The same server id reached the page twice (send response, history
            # or WS echo); keep one row and merge in whichever fields it has.
            existing_index = index_by_id[message_id]
            existing = result[existing_index]
            merged = dict(existing)
            for key, value in message.items():
                if value not in (None, "", [], {}):
                    merged[key] = value
            result[existing_index] = merged
            seq_key = merged.get("seq")
            seq_value = (
                None
                if seq_key is None or as_text(seq_key).strip() == ""
                else as_int(seq_key)
            )
            if seq_value is not None:
                index_by_seq[seq_value] = existing_index
            continue
        existing_index = index_by_seq.get(seq_key) if seq_key is not None else None
        if existing_index is not None:
            existing = result[existing_index]
            merged = dict(existing)
            for key, value in message.items():
                if value not in (None, "", [], {}):
                    merged[key] = value
            if mine and not _message_is_self(existing, conv, self_id):
                merged.update(message)
            result[existing_index] = merged
            if message_id and not as_text(existing.get("id")).strip():
                index_by_id[message_id] = existing_index
            continue
        if completed and seq_key is None and mine and _echo_key(message) in completed:
            continue
        result.append(message)
        if message_id:
            index_by_id[message_id] = len(result) - 1
        if seq_key is not None:
            index_by_seq[seq_key] = len(result) - 1
    return result


def _spans_days(messages: list[dict[str, Any]]) -> bool:
    """True when the window crosses a day boundary, so dates must be shown."""
    days: set[str] = set()
    for message in messages:
        stamped = format_clock_with_date(message.get("created_at"))
        if not stamped:
            continue
        days.add(stamped.split(" ")[0] if " " in stamped else "today")
        if len(days) > 1:
            return True
    return False


def _quote_text(
    message: dict[str, Any],
    by_id: dict[str, dict[str, Any]],
    by_seq: dict[int, dict[str, Any]],
    users: dict[str, dict[str, Any]],
    *,
    with_date: bool = False,
) -> str | None:
    reply_to = message.get("reply_to")
    reply_to_seq = message.get("reply_to_seq")
    target = by_id.get(str(reply_to)) if reply_to else None
    if target is None and reply_to_seq is not None:
        target = by_seq.get(as_int(reply_to_seq))
    if target is not None:
        name = _display_sender(target, users)
        time_text = (
            format_clock_with_date(target.get("created_at"), always_date=True)
            if with_date
            else format_clock(target.get("created_at"))
        )
        preview = truncate_display(preview_for_message(target, users), 48)
        return f"回复 {name} {time_text} · {preview}"
    if reply_to_seq is not None:
        return f"回复 #{as_int(reply_to_seq)}"
    if reply_to is not None:
        return f"回复 #{as_text(reply_to)}"
    return None


def _message_blocks(
    messages: list[dict[str, Any]],
    conv: dict[str, Any],
    media: MediaCollector,
) -> list[dict[str, Any]]:
    conv = dict(conv or {})
    messages = [dict(message or {}) for message in messages]
    self_id = _current_user_id(conv)
    messages = _dedupe_self_echo(messages, conv, self_id)
    spans_days = _spans_days(messages)
    users = user_index(conv, messages)
    by_id = {as_text(message.get("id")): message for message in messages if message.get("id") is not None}
    by_seq: dict[int, dict[str, Any]] = {}
    for message in messages:
        if message.get("seq") is not None:
            by_seq[as_int(message.get("seq"))] = message

    blocks: list[dict[str, Any]] = []
    avatar_media_refs: dict[str, str] = {}
    avatar_shown: set[str] = set()
    for message in messages:
        raw_time = message.get("created_at")
        time_text = (
            format_clock_with_date(raw_time, always_date=True)
            if spans_days
            else format_clock(raw_time)
        )
        message_type = as_text(message.get("type") or "text")
        mine = _message_is_self(message, conv, self_id)
        sender = _display_sender(message, users)
        if mine:
            # Direction mark only: raw ids are not names and repeating my
            # nickname on every row is noise.
            sender = "我"
        avatar_url = _avatar_url(message, users)
        sender_key = _sender_user_id(message) or avatar_url
        if avatar_url and sender_key not in avatar_shown:
            marker = avatar_media_refs.get(avatar_url, "")
            if not marker:
                marker = media.image(
                    _avatar_media_id(avatar_url) or avatar_url,
                    {"url": avatar_url, "status": "ready"},
                )
                avatar_media_refs[avatar_url] = marker
            avatar_shown.add(sender_key)
            sender = f"{sender} {marker}"

        if message_type == "system":
            blocks.append(text_block(f"{time_text}  · {as_text(message.get('content')) or '[系统消息]'}"))
            continue
        if message_type == "poke":
            blocks.append(text_block(f"{time_text}  {preview_for_message(message, users)}"))
            continue

        body_lines = _message_body(message, media, users)
        quote = None
        if as_text(message.get("status")) != "recalled":
            quote = _quote_text(message, by_id, by_seq, users, with_date=spans_days)
        blocks.append(
            message_block(
                time_text=time_text,
                sender=sender,
                body_lines=body_lines,
                quote=quote,
                mine=mine,
                seq=as_int(message.get("seq")) if message.get("seq") is not None else None,
                message_id=as_text(message.get("id")) or None,
            )
        )
    return blocks


def _member_count(conv: dict[str, Any]) -> int:
    count = conv.get("member_count")
    if count is not None:
        return as_int(count)
    return len(conv.get("members") or [])


def _is_member(conv: dict[str, Any]) -> bool:
    if "is_member" in conv:
        return bool(conv.get("is_member"))
    if "my_role" in conv:
        return conv.get("my_role") is not None
    return True


def _active_subgroup(conv: dict[str, Any], subgroups: list[dict[str, Any]]) -> dict[str, Any] | None:
    raw = conv.get("active_subgroup_id")
    if raw is None:
        raw = conv.get("subgroup_id")
    if raw is not None:
        for subgroup in subgroups:
            if as_text(subgroup.get("id")) == as_text(raw):
                return subgroup
    for subgroup in subgroups:
        if subgroup.get("is_default"):
            return subgroup
    return subgroups[0] if subgroups else None


def _subgroups_line(conv: dict[str, Any], subgroups: list[dict[str, Any]]) -> str | None:
    if not subgroups:
        return None
    active = _active_subgroup(conv, subgroups)
    parts: list[str] = []
    for index, subgroup in enumerate(subgroups, start=1):
        name = as_text(subgroup.get("name")) or "未命名子群"
        unread = as_int(subgroup.get("unread_count"))
        dot = "●" if unread > 0 else "○"
        is_active = active is not None and as_text(subgroup.get("id")) == as_text(active.get("id"))
        # The command is gr subgroup <id>, so every label carries its 1-based
        # index.  Keep the active subgroup bracketed.
        name_text = f"[{name}]" if is_active else name
        key = as_text(subgroup.get("id")) or str(index)
        label = f"{key}.{name_text} {dot}{unread}"
        if subgroup.get("muted"):
            label += "·禁言"
        parts.append(label)
    return "子群: " + " | ".join(parts)


def _messages_for_subgroup(
    messages: list[dict[str, Any]],
    active: dict[str, Any] | None,
) -> list[dict[str, Any]]:
    """Keep only messages that belong to the active subgroup.

    Web semantics: the default subgroup also owns legacy messages with no
    subgroup id; non-default subgroups only show exact matches.  If the payload
    has no subgroup ids at all (legacy backend), keep everything.
    """
    rows = [dict(message or {}) for message in (messages or [])]
    if active is None or not any("subgroup_id" in row for row in rows):
        return rows
    active_id = as_text(active.get("id"))
    is_default = bool(active.get("is_default"))
    visible: list[dict[str, Any]] = []
    for row in rows:
        subgroup_id = row.get("subgroup_id")
        if subgroup_id is None or subgroup_id == "":
            if is_default:
                visible.append(row)
        elif as_text(subgroup_id) == active_id:
            visible.append(row)
    return visible


def _muted(conv: dict[str, Any], active: dict[str, Any] | None) -> bool:
    if conv.get("my_muted") is True or conv.get("muted") is True:
        return True
    if active and active.get("muted") is True:
        role = as_text(conv.get("my_role"))
        return role not in ("owner", "admin")
    return False


def _footer_for_messages(messages: list[dict[str, Any]], *, plain: bool = False) -> str:
    slash = "" if plain else "/"
    if not messages:
        return f"{slash}n 更早 · {slash}r 刷新 · {slash}b 返回"
    seqs = [as_int(message.get("seq")) for message in messages if message.get("seq") is not None]
    if seqs:
        return (
            f"已显示最新 {len(messages)} 条（seq {min(seqs)}–{max(seqs)}）"
            f" · {slash}n 更早 · {slash}e 最新 · {slash}t 顶部"
        )
    return f"已显示最新 {len(messages)} 条 · {slash}n 更早 · {slash}e 最新 · {slash}t 顶部"


def build_group_chat(
    conv: dict[str, Any],
    messages: list[dict[str, Any]],
    subgroups: list[dict[str, Any]],
    badges: dict[str, Any],
    *,
    rev: int = 0,
    width: int | None = None,
    loading: bool = False,
    error: str | None = None,
) -> Page:
    """Build a group chat page (latest 20 messages by default)."""
    width = max(20, int(width or config.DEFAULT_WIDTH))
    conv = dict(conv or {})
    subgroups = [dict(item or {}) for item in (subgroups or [])]
    active = _active_subgroup(conv, subgroups)
    visible_messages = _messages_for_subgroup(messages, active)
    window = select_message_window(
        _dedupe_self_echo(visible_messages, conv, _current_user_id(conv))
    )
    status = page_status(badges)
    if "post_unread" not in (badges or {}) and "post_unread_count" not in (badges or {}):
        status.post_unread = as_int(conv.get("post_unread_count"))
    media = MediaCollector()
    blocks = _message_blocks(window, conv, media)

    title = conversation_title(conv, "群聊")
    subgroup_line = _subgroups_line(conv, subgroups)
    active_name = as_text((active or {}).get("name")) or "默认组"
    muted = _muted(conv, active)
    member = _is_member(conv)
    member_count = _member_count(conv)
    unread = group_unread_for_header(conv, badges)
    mention = as_int(conv.get("mention_unread_count"))
    pinned = bool(conv.get("is_pinned"))

    # The renderer owns the group tab strip (data["tabs"] -> "群页: ...").
    # The header only carries the group identity, so tab names never repeat.
    context = conversation_title(conv, "群聊")

    subheader: list[str] = []
    chat_line = f"聊天 · {active_name} · 成员 {member_count} · 未读 {unread}"
    if mention:
        chat_line += f" · @我 {mention}"
    if pinned:
        chat_line += " · ★置顶"
    if muted:
        chat_line += " · 已禁言（仅群主/管理员可发言）"
    subheader.append(chat_line)
    if subgroup_line:
        subheader.append(subgroup_line)

    if not member:
        blocks = [text_block("（你还不是该群成员，无法查看群聊内容）")]
    elif not window:
        blocks = [text_block("（还没有消息，说点什么吧）")]

    # Short, slash-free operations only.  The renderer adds the tab row and
    # the single layering note (commands can be layered) for the human REPL.
    actions = ["n 更早", "e 最新", "r 刷新", "b 返回", "? 帮助"]
    if member:
        if not muted:
            actions = [
                "text 文本",
                "mixed 图文",

                "mention <用户id> <内容>",
                "reply 引用",
                "recall 撤回",
                "poke 戳一戳",
                "n 更早",
                "b 返回",
                "? 帮助",
            ]

    conv_id = as_text(conv.get("id")) or "group"
    data = {
        "conversation_id": conv_id,
        "type": "group",
        "title": title,
        "scene": "chat",
        "active_scene": "chat",
        "tabs": [
            {"key": key, "label": GROUP_SCENE_LABELS[key], "active": key == "chat"}
            for key in GROUP_SCENE_ORDER
        ],
        "subgroup_id": as_text((active or {}).get("id")) or None,
        "group_hints": True,
        "subgroups": subgroups,
        "muted": muted,
        "member": member,
        "members": list(conv.get("members") or []),
        "message_count": len(window),
        "nav": NAV,
        "header": [context] + group_navigation_hints(),
        "subheader": subheader,
        "footer": [_footer_for_messages(window, plain=True)],
        "location": page_location("主页", f"群「{title}」", "聊天", active_name),
        "_width": width,
    }
    page_title = f"群聊 · {title}" if title and title != "群聊" else "群聊"
    page = make_page(
        route=f"/group/{conv_id}/chat",
        title=page_title,
        status=status,
        actions=actions,
        data=data,
        blocks=blocks,
        media=media.media,
        rev=rev,
        loading=loading,
        error=error,
    )
    page.text = compose_page_text(page, width=width)
    return page


def _peer(conv: dict[str, Any]) -> dict[str, Any] | None:
    peer = conv.get("peer")
    if isinstance(peer, dict) and peer:
        return peer

    users: list[dict[str, Any]] = []
    for member in conv.get("members") or []:
        user = (member or {}).get("user")
        if isinstance(user, dict):
            users.append(user)
    if not users:
        return None
    if len(users) == 1:
        return users[0]

    # Private detail responses carry both members plus my_role.  For a private
    # conversation the owner is one participant; my_role tells us which side
    # the current user is on, so the other participant is the peer.
    owner_id = conv.get("owner_id")
    my_role = as_text(conv.get("my_role"))
    if owner_id is not None:
        if my_role == "owner":
            for user in users:
                if as_text(user.get("id")) != as_text(owner_id):
                    return user
        if my_role == "member":
            for user in users:
                if as_text(user.get("id")) == as_text(owner_id):
                    return user
    return users[0]


def _private_can_send(conv: dict[str, Any]) -> bool:
    if "can_send" in conv:
        return bool(conv.get("can_send"))
    if conv.get("is_friend") is False:
        return False
    if as_text(conv.get("relationship")) in ("stranger", "blocked", "none"):
        return False
    return True


def build_private_chat(
    conv: dict[str, Any],
    messages: list[dict[str, Any]],
    badges: dict[str, Any],
    *,
    rev: int = 0,
    width: int | None = None,
    loading: bool = False,
    error: str | None = None,
) -> Page:
    """Build a one-to-one private chat page (latest 20 messages by default)."""
    width = max(20, int(width or config.DEFAULT_WIDTH))
    conv = dict(conv or {})
    window = select_message_window(
        _dedupe_self_echo(messages, conv, _current_user_id(conv))
    )
    media = MediaCollector()
    blocks = _message_blocks(window, conv, media)

    title = conversation_title(conv, "私信")
    peer = _peer(conv)
    if isinstance(peer, dict):
        peer_name = user_display_name(peer, "")
        if peer_name and (not conv.get("title")):
            title = peer_name
        online_text = as_text(peer.get("display_status"))
        if not online_text:
            online_text = "在线" if peer.get("online") else "离线"
    else:
        online_text = ""

    can_send = _private_can_send(conv)
    unread = as_int(conv.get("unread_count"))
    context = f"私信 · {title}"
    if online_text:
        context += f"   {online_text}"
    context += f" · 未读 {unread}"

    if not window:
        blocks = [text_block("（还没有聊天记录，发个招呼吧）")]
    if not can_send:
        blocks = [text_block("（对方已不是你的好友，无法发送消息）")] + blocks

    # User-facing hints omit the leading slash; the parser accepts both h and /h.
    actions = ["n 更早", "e 最新", "r 刷新", "b 返回", "? 帮助"]
    if can_send:
        actions = [
            "text 文本",
            "mixed 图文",

            "reply 引用",
            "recall 撤回",
            "poke 戳一戳",
            "n 更早",
            "b 返回",
            "? 帮助",
        ]

    conv_id = as_text(conv.get("id")) or "private"
    data = {
        "conversation_id": conv_id,
        "type": "private",
        "title": title,
        "peer": peer,
        "can_send": can_send,
        "message_count": len(window),
        "nav": NAV,
        "header": [context],
        "subheader": [],
        "footer": [_footer_for_messages(window)],
        "location": page_location("主页", "私信", title),
        "_width": width,
    }
    page_title = f"私信 · {title}" if title and title != "私信" else "私信"
    page = make_page(
        route=f"/chat/{conv_id}",
        title=page_title,
        status=page_status(badges),
        actions=actions,
        data=data,
        blocks=blocks,
        media=media.media,
        rev=rev,
        loading=loading,
        error=error,
    )
    page.text = compose_page_text(page, width=width)
    return page


__all__ = ["build_group_chat", "build_private_chat"]
