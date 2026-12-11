"""Message center page builder: 私信 / 好友 / 认证 tabs.

The narrow-screen web MessagesPage has three tabs: the private conversation
list, the friend list, and the certification/request inbox (friend requests,
group invites, join requests and leave notices).  The CLI keeps the same three
tabs as a text page.  This module never calls the network; it formats dicts.
"""
from __future__ import annotations

from typing import Any

from .. import config
from ..models import Page
from ..render.text import compose_page_text
from .common import (
    as_int,
    as_text,
    conversation_title,
    display_width,
    format_clock_with_date,
    make_page,
    object_ref,
    pad_display,
    page_location,
    page_status,
    preview_for_message,
    text_block,
    truncate_display,
    user_display_name,
)

NAV = "Ayla   主页   语音   直播   帖子   桌游       搜索   我"
MESSAGE_TABS = (("chat", "私信"), ("friends", "好友"), ("requests", "认证"))
_TAB_KEYS = {key for key, _ in MESSAGE_TABS}


def _normalize_tab(tab: Any) -> str:
    value = as_text(tab).strip().lower()
    aliases = {"private": "chat", "conversation": "chat", "friend": "friends", "request": "requests"}
    value = aliases.get(value, value)
    return value if value in _TAB_KEYS else "chat"


def _tab_line(tab: str) -> str:
    """Renderer-owned tab strip (one line, active tab bracketed)."""
    cells = [f"[{label}]" if key == tab else label for key, label in MESSAGE_TABS]
    return "消息  " + " ".join(cells)


def _tab_header(tab: str, badges: dict[str, Any], total_unread: int) -> str:
    """Page header carries only the active tab identity.

    The full strip is emitted by the REPL renderer via data["tab_line"], so
    repeating it here would print the same tab row twice.
    """
    active = {"chat": "私信", "friends": "好友", "requests": "认证"}[tab]
    context = f"消息中心 · {active}"
    requests = as_int(badges.get("requests"))
    if requests == 0:
        requests = (
            as_int(badges.get("friend_requests"))
            + as_int(badges.get("group_invites"))
            + as_int(badges.get("join_requests_pending"))
        )
    if requests:
        context += f" ●{requests}"
    if total_unread:
        context += f" · 未读 {total_unread}"
    return context


def _conversation_row(index: int, conv: dict[str, Any], width: int, *, spans_days: bool = False) -> str:
    pinned = bool(conv.get("is_pinned"))
    unread = as_int(conv.get("unread_count"))
    dot = "●" if unread > 0 else "○"
    pin = "★" if pinned else " "
    title = conversation_title(conv, "未命名会话")
    last = conv.get("last_message") or {}
    if last:
        preview = as_text(last.get("preview")).strip()
        if preview in ("（空消息）", "空消息", "--", "-"):
            preview = ""
        preview = preview or preview_for_message(last)
        if preview in ("（空消息）", "空消息", "--", "-"):
            preview = ""
        preview = preview or "暂无消息"
        time_text = format_clock_with_date(last.get("created_at"), always_date=spans_days) or "暂无消息"
    else:
        preview = ""
        time_text = "暂无消息"
    sender = as_text(last.get("sender_name"))

    conv_id = as_text(conv.get("open_id") or conv.get("id"))
    kind = as_text(conv.get("type") or conv.get("kind") or conv.get("conversation_type")).strip().lower()
    is_group = kind == "group" or bool(conv.get("is_group")) or bool(conv.get("group_id"))
    prefix = f"{object_ref('群' if is_group else '私信', conv_id, index)} {pin}{dot} "
    meta = f"({unread})" if unread else "     "
    fixed = f"  {meta}  {time_text}  "
    title_budget = max(6, min(16, width - display_width(prefix) - display_width(fixed) - 20))
    title_cell = pad_display(truncate_display(title, title_budget), title_budget)
    remainder = width - display_width(prefix) - display_width(title_cell) - display_width(fixed)
    if sender:
        body = f"{truncate_display(sender, max(2, remainder // 3))}: {preview}"
    else:
        body = preview
    body = truncate_display(body, max(4, remainder))
    return f"{prefix}{title_cell}{fixed}{body}".rstrip()


def _friend_row(index: int, friendship: dict[str, Any], width: int) -> str:
    user = friendship.get("user") if isinstance(friendship, dict) else None
    user = user if isinstance(user, dict) else friendship
    name = user_display_name(user, "未知好友")
    online_flag = bool(user.get("online"))
    # display_status is authoritative when present (在线/离开/勿扰/离线); only
    # fall back to the boolean online flag, never print both.
    status_text = as_text(user.get("display_status")).strip() or ("在线" if online_flag else "离线")
    username = as_text(user.get("username")).strip()
    bits: list[str] = []
    for bit in (status_text, ("@" + username) if username else ""):
        if bit and bit not in bits:
            bits.append(bit)
    dot = "●" if online_flag else "○"
    key = as_text(user.get("short_id") or user.get("id"))
    line = f"{object_ref('用户', key, index)} {dot} {name}   {' · '.join(bits)}"
    return truncate_display(line, max(20, width))


def _request_row(index: int, kind: str, name: str, message: str, width: int, entity_id: Any = None) -> str:
    key = as_text(entity_id)
    label = {
        "leave": "退群通知",
        "friend": "好友申请",
        "invite": "群邀请",
        "join": "入群申请",
    }.get(kind, "认证消息")
    detail = f"：{message}" if message else ""
    line = f"{object_ref('请求', key, index)} [{label}] {name}{detail}"
    return truncate_display(line, max(20, width))


def _conversation_spans_days(conversations: list[dict[str, Any]]) -> bool:
    """True when the visible conversation window covers more than one day.

    A list mixing e.g. today's and yesterday's previews must not render all
    times as bare ``HH:MM`` or the order looks shuffled.  ISO timestamps put
    the date in the first ten characters, so no extra parser is needed.
    """
    dates = set()
    for conv in conversations:
        last = conv.get("last_message") or {}
        raw = as_text(last.get("created_at")).strip()
        if len(raw) >= 10 and raw[4] == "-" and raw[7] == "-":
            dates.add(raw[:10])
    return len(dates) > 1


def _build_chat_blocks(conversations: list[dict[str, Any]], width: int) -> list[dict[str, Any]]:
    if not conversations:
        return [
            text_block("暂无会话"),
            text_block("收到一条消息后，会话会出现在这里", indent="  "),
        ]
    spans_days = _conversation_spans_days(conversations)
    return [
        text_block(_conversation_row(index, conv, width, spans_days=spans_days))
        for index, conv in enumerate(conversations, start=1)
    ]


def _build_friend_blocks(friends: list[dict[str, Any]], width: int) -> list[dict[str, Any]]:
    if not friends:
        return [text_block("还没有好友，去搜索添加吧")]
    return [text_block(_friend_row(index, friend, width)) for index, friend in enumerate(friends, start=1)]


def _is_pending(row: dict[str, Any]) -> bool:
    status = as_text(
        row.get("status") or row.get("state") or row.get("request_status")
    ).strip().lower()
    return status in ("", "pending", "requested", "waiting")


def _build_request_blocks(
    friend_requests: list[dict[str, Any]],
    invites: list[dict[str, Any]],
    join_requests: list[dict[str, Any]],
    leave_notices: list[dict[str, Any]],
    width: int,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    blocks: list[dict[str, Any]] = []
    refs: list[dict[str, Any]] = []
    index = 0
    for notice in leave_notices:
        index += 1
        title = as_text(notice.get("conversation_title")) or "群聊"
        member = as_text(notice.get("member_name")) or "群成员"
        blocks.append(text_block(_request_row(index, "leave", f"{title}：{member} 已离开", "", width, notice.get("id"))))
        refs.append({"index": index, "kind": "leave", "id": notice.get("id")})
    for request in friend_requests:
        if not _is_pending(request):
            continue
        index += 1
        from_user = request.get("from_user") if isinstance(request.get("from_user"), dict) else {}
        name = user_display_name(from_user, "未知用户")
        message = as_text(request.get("message")).strip() or "请求添加你为好友"
        blocks.append(text_block(_request_row(index, "friend", name, message, width, request.get("id"))))
        refs.append({"index": index, "kind": "friend", "id": request.get("id")})
    for invite in invites:
        if not _is_pending(invite):
            continue
        index += 1
        name = as_text(invite.get("conversation_title")) or "群聊"
        inviter = invite.get("inviter") if isinstance(invite.get("inviter"), dict) else {}
        inviter_name = user_display_name(inviter, "")
        message = "邀请你加入群聊" + (f"（{inviter_name}）" if inviter_name else "")
        blocks.append(text_block(_request_row(index, "invite", name, message, width, invite.get("id"))))
        refs.append({"index": index, "kind": "invite", "id": invite.get("id")})
    for request in join_requests:
        if not _is_pending(request):
            continue
        index += 1
        title = as_text(request.get("conversation_title")) or "群聊"
        applicant = request.get("applicant") if isinstance(request.get("applicant"), dict) else {}
        name = user_display_name(applicant, "未知用户")
        message = as_text(request.get("message")).strip() or "申请加入群聊"
        blocks.append(text_block(_request_row(index, "join", f"{title}：{name}", message, width, request.get("id"))))
        refs.append({"index": index, "kind": "join", "id": request.get("id")})
    if not blocks:
        blocks = [text_block("暂无待处理认证消息")]
    return blocks, refs


def build_messages(
    conversations: list[dict[str, Any]],
    badges: dict[str, Any],
    *,
    rev: int = 0,
    width: int | None = None,
    loading: bool = False,
    error: str | None = None,
    tab: str = "chat",
    friends: list[dict[str, Any]] | None = None,
    friend_requests: list[dict[str, Any]] | None = None,
    invites: list[dict[str, Any]] | None = None,
    join_requests: list[dict[str, Any]] | None = None,
    leave_notices: list[dict[str, Any]] | None = None,
    requests: list[dict[str, Any]] | None = None,
    current_user_id: str | None = None,
) -> Page:
    """Build one message-center tab.

    conversations: private ConversationSummary dicts.
    friends: Friendship dicts ({user: UserPublic}).
    friend_requests / invites / join_requests / leave_notices: request dicts.
    """
    width = max(20, int(width or config.DEFAULT_WIDTH))
    tab = _normalize_tab(tab)
    ordered = [dict(conv or {}) for conv in (conversations or [])]
    friend_rows = [dict(item or {}) for item in (friends or [])]
    friend_rows = [item for item in friend_rows if item]
    if friend_requests is None and requests is not None:
        friend_requests = list(requests)
    request_rows = [dict(item or {}) for item in (friend_requests or [])]
    invite_rows = [dict(item or {}) for item in (invites or [])]
    join_rows = [dict(item or {}) for item in (join_requests or [])]
    leave_rows = [dict(item or {}) for item in (leave_notices or [])]
    status = page_status(badges)
    total_unread = sum(as_int(conv.get("unread_count")) for conv in ordered)
    context = _tab_header(tab, badges, total_unread if tab == "chat" else 0)

    if tab == "friends":
        blocks = _build_friend_blocks(friend_rows, width)
        footer = f"已显示 {len(friend_rows)} 位好友 · 私信 / 认证 可切换 · m open <用户id> 打开私聊"
        footer += " · 好友页删除好友需确认；消息列表仅移除（隐藏）会话：m remove <用户id> 预览，--yes 执行"
        actions = ["m open <用户id>", "m remove <用户id>", "m remove <用户id> --yes", "m requests", "r 刷新", "b 返回", "? 帮助"]
    elif tab == "requests":
        blocks, refs = _build_request_blocks(
            request_rows, invite_rows, join_rows, leave_rows, width
        )
        footer = f"共 {len(refs)} 条认证消息 · 私信 / 好友 可切换 · 同意/拒绝后即时刷新"
        actions = ["m accept <请求id>", "m reject <请求id>", "m notice read <请求id>", "m friends", "r 刷新", "b 返回", "? 帮助"]
    else:
        blocks = _build_chat_blocks(ordered, width)
        footer = f"已显示 {len(ordered)} 个会话 · 好友 / 认证 可切换 · n 下一页"
        footer += " · 好友页删除好友需确认；消息列表仅移除（隐藏）会话：m remove <用户id> 预览，--yes 执行"
        actions = [
            "m open <用户id>",
            "m pin <用户id>",
            "m unpin <用户id>",
            "m remove <用户id>",
            "m remove <用户id> --yes",
            "m friends",
            "m requests",
            "r 刷新",
            "b 返回",
            "? 帮助",
        ]
        refs = []

    tab_label = {"chat": "私信", "friends": "好友", "requests": "认证"}[tab]
    data = {
        "view": "messages",
        "tab": tab,
        # Renderer-owned tab strip.  The header intentionally does not repeat it.
        "tab_line": _tab_line(tab),
        "conversations": ordered,
        "friends": friend_rows,
        "friend_requests": request_rows,
        "invites": invite_rows,
        "join_requests": join_rows,
        "leave_notices": leave_rows,
        "request_refs": refs if tab == "requests" else [],
        "total": len(ordered) if tab == "chat" else (len(friend_rows) if tab == "friends" else len(refs)),
        "nav": NAV,
        "header": [context],
        "footer": [footer],
        "location": page_location("主页", "消息中心", tab_label),
        "_width": width,
    }
    page = make_page(
        route="/chats" if tab == "chat" else f"/chats/{tab}",
        title="消息中心",
        status=status,
        actions=actions,
        data=data,
        blocks=blocks,
        rev=rev,
        loading=loading,
        error=error,
    )
    page.text = compose_page_text(page, width=width)
    return page


def build_friends(
    friends: list[dict[str, Any]],
    badges: dict[str, Any],
    *,
    rev: int = 0,
    width: int | None = None,
    loading: bool = False,
    error: str | None = None,
) -> Page:
    """Friends tab builder used by the runtime's m friends command."""
    return build_messages(
        [], badges, tab="friends", friends=friends,
        rev=rev, width=width, loading=loading, error=error,
    )


def _split_request_rows(rows: list[dict[str, Any]]) -> dict[str, list[dict[str, Any]]]:
    grouped = {"friend": [], "invite": [], "join": [], "leave": []}
    for row in rows:
        kind = as_text(row.get("kind") or row.get("request_type") or row.get("type")).lower()
        if "leave" in kind:
            grouped["leave"].append(row)
        elif "invite" in kind:
            grouped["invite"].append(row)
        elif "join" in kind:
            grouped["join"].append(row)
        else:
            grouped["friend"].append(row)
    return grouped


def build_requests(
    requests: list[dict[str, Any]] | dict[str, Any],
    badges: dict[str, Any],
    *,
    rev: int = 0,
    width: int | None = None,
    loading: bool = False,
    error: str | None = None,
) -> Page:
    """Certification tab builder used by the runtime's m requests command.

    Accepts either a flat list (each row's kind/type decides its section) or a
    dict with friend_requests / invites / join_requests / leave_notices keys.
    """
    width = max(20, int(width or config.DEFAULT_WIDTH))
    if isinstance(requests, dict):
        grouped = {
            "friend": [dict(row or {}) for row in (requests.get("friend_requests") or requests.get("requests") or [])],
            "invite": [dict(row or {}) for row in (requests.get("invites") or [])],
            "join": [dict(row or {}) for row in (requests.get("join_requests") or [])],
            "leave": [dict(row or {}) for row in (requests.get("leave_notices") or [])],
        }
    else:
        rows = [dict(row or {}) for row in (requests or [])]
        grouped = _split_request_rows(rows)
    return build_messages(
        [], badges, tab="requests",
        friend_requests=grouped["friend"],
        invites=grouped["invite"],
        join_requests=grouped["join"],
        leave_notices=grouped["leave"],
        rev=rev, width=width, loading=loading, error=error,
    )


__all__ = ["MESSAGE_TABS", "build_friends", "build_messages", "build_requests"]
