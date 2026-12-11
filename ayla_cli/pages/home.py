"""Home / group-list page builders.

Wide-screen /home is NOT a group directory: like the web app it opens the most
recent group's chat shell, or shows a "create your first group" empty state when
the account has joined no group.  The explicit group list lives on /groups and
is built by build_groups.
"""
from __future__ import annotations

from typing import Any

from .. import config
from ..models import Page
from ..render.text import compose_page_text
from .chat import build_group_chat, group_navigation_hints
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
)

NAV = "Ayla   主页   语音   直播   帖子   桌游       搜索   我"
HOME_NAV = "Ayla   [主页]   语音   直播   帖子   桌游       搜索   我"


_RECALLED_STATUSES = {"recalled", "revoked", "deleted"}


def _message_is_visible(message: dict[str, Any]) -> bool:
    if not message:
        return False
    if message.get("recalled") is True or message.get("is_recalled") is True:
        return False
    return as_text(message.get("status")).strip().lower() not in _RECALLED_STATUSES


def _last_preview(group: dict[str, Any]) -> tuple[str, str, str]:
    # ``last_visible_message`` (when the runtime provides it) is the previous
    # message after a recall; a recalled summary must never be shown as content.
    last = group.get("last_visible_message") or group.get("last_message") or {}
    if not last:
        # The runtime keeps its own "the last message was recalled" signal, so
        # a recalled row with no earlier visible message is not confused with a
        # group that never had any message at all.
        if group.get("last_message_recalled"):
            return "暂无可见消息", "", ""
        return "暂无消息", "", ""
    if not _message_is_visible(last):
        return "暂无可见消息", "", ""
    preview = as_text(last.get("preview")) or preview_for_message(last)
    time_text = format_clock_with_date(last.get("created_at"))
    sender = as_text(last.get("sender_name"))
    if not sender and isinstance(last.get("sender"), dict):
        sender = as_text((last.get("sender") or {}).get("nickname"))
    return preview or "暂无消息", time_text, sender


def _group_row(index: int, group: dict[str, Any], width: int) -> str:
    pinned = bool(group.get("is_pinned"))
    unread = as_int(group.get("unread_count"))
    mention = as_int(group.get("mention_unread_count"))
    dot = "●" if unread > 0 else "○"
    pin = "★" if pinned else " "
    title = conversation_title(group, "未命名群")

    meta = f"({unread}"
    if mention > 0:
        meta += f" @{mention}"
    meta += ")"

    preview, time_text, sender = _last_preview(group)
    conv_id = as_text(group.get("id") or group.get("conversation_id")).strip()
    prefix = f"{object_ref('群', conv_id, index)} {pin}{dot} "
    fixed = f"  {meta}  {time_text}  "
    title_budget = max(6, min(18, width - display_width(prefix) - display_width(fixed) - 16))
    title_text = truncate_display(title, title_budget)
    title_cell = pad_display(title_text, title_budget)
    remainder = width - display_width(prefix) - display_width(title_cell) - display_width(fixed)
    if sender:
        sender_text = truncate_display(sender, max(2, remainder // 3))
        body = f"{sender_text}: {preview}"
    else:
        body = preview
    body = truncate_display(body, max(4, remainder))
    return f"{prefix}{title_cell}{fixed}{body}".rstrip()


def _empty_home(badges: dict[str, Any], *, width: int, rev: int, loading: bool, error: str | None) -> Page:
    status = page_status(badges)
    blocks = [
        text_block("还没有加入群聊"),
        text_block("创建或加入一个群聊，这里是你的「家」", indent="  "),
        text_block("创建你的第一个群", indent="  "),
    ]
    data = {
        "view": "home",
        "home": True,
        "groups": [],
        "total": 0,
        "nav": HOME_NAV,
        "header": ["主页 · 群聊"],
        "footer": ["还没有群聊 · 创建你的第一个群"],
        "location": page_location("主页"),
        "_width": width,
    }
    page = make_page(
        route="/home",
        title="主页",
        status=status,
        actions=["gr 群列表", "r 刷新", "? 帮助"],
        data=data,
        blocks=blocks,
        rev=rev,
        loading=loading,
        error=error,
    )
    page.text = compose_page_text(page, width=width)
    return page


def build_home(
    groups: list[dict[str, Any]],
    badges: dict[str, Any],
    *,
    rev: int = 0,
    width: int | None = None,
    loading: bool = False,
    error: str | None = None,
    conv: dict[str, Any] | None = None,
    messages: list[dict[str, Any]] | None = None,
    subgroups: list[dict[str, Any]] | None = None,
) -> Page:
    """Build the wide-screen home page.

    With at least one group, this is the most recent group's chat shell (the
    same page /group/:id would show), not a group list.  With no group it is the
    "还没有加入群聊 / 创建你的第一个群" empty state.

    conv / messages / subgroups let the runtime pass the recent-group payload it
    already fetched; without them the first summary is used.
    """
    width = max(20, int(width or config.DEFAULT_WIDTH))
    ordered_groups = [dict(group or {}) for group in (groups or [])]
    if not ordered_groups:
        return _empty_home(badges, width=width, rev=rev, loading=loading, error=error)

    selected = dict(conv or ordered_groups[0])
    message_rows = messages if messages is not None else selected.get("messages")
    message_rows = [dict(row or {}) for row in (message_rows or [])]
    subgroup_rows = subgroups if subgroups is not None else selected.get("subgroups")
    subgroup_rows = [dict(row or {}) for row in (subgroup_rows or [])]

    page = build_group_chat(
        selected,
        message_rows,
        subgroup_rows,
        badges,
        rev=rev,
        width=width,
        loading=loading,
        error=error,
    )
    title = conversation_title(selected, "群聊")
    page.route = "/home"
    page.title = "主页"
    data = dict(page.data or {})
    data.update(
        {
            "view": "home",
            "home": True,
            "groups": ordered_groups,
            "total": len(ordered_groups),
            "conv": selected,
            "conv_id": as_text(selected.get("id")) or data.get("conversation_id"),
            "conv_type": "group",
            "messages": message_rows,
            "subgroups": subgroup_rows,
            "window_limit": config.PAGE_HISTORY_LIMIT,
            "nav": HOME_NAV,
            "header": [f"主页 · 最近群「{title}」"] + group_navigation_hints(),
            "scene": "chat",
            "active_scene": "chat",
            "location": page_location("主页", f"群「{title}」", "聊天"),
        }
    )
    page.data = data
    actions = [action for action in page.actions if "?" not in action]
    if "gr 群列表" not in actions:
        actions.append("gr 群列表")
    actions.append("? 帮助")
    page.actions = actions
    page.text = compose_page_text(page, width=width)
    return page


def build_groups(
    groups: list[dict[str, Any]],
    badges: dict[str, Any],
    *,
    rev: int = 0,
    width: int | None = None,
    loading: bool = False,
    error: str | None = None,
) -> Page:
    """Dedicated group-list page (the explicit gr directory)."""
    width = max(20, int(width or config.DEFAULT_WIDTH))
    ordered_groups = [dict(group or {}) for group in (groups or [])]
    status = page_status(badges)
    total_unread = sum(as_int(group.get("unread_count")) for group in ordered_groups)
    total_mention = sum(as_int(group.get("mention_unread_count")) for group in ordered_groups)
    context = f"群 {len(ordered_groups)} · 未读 {total_unread}"
    if total_mention:
        context += f" · @我 {total_mention}"

    blocks: list[dict[str, Any]] = []
    if ordered_groups:
        for index, group in enumerate(ordered_groups, start=1):
            blocks.append(text_block(_group_row(index, group, width)))
    else:
        blocks = [
            text_block("还没有加入群聊"),
            text_block("创建或加入一个群聊，这里是你的「家」", indent="  "),
            text_block("创建你的第一个群", indent="  "),
        ]

    footer = f"已显示 {len(ordered_groups)} 个群 · gr open <id> chat · r 刷新"
    ordered = [
        {
            "index": index,
            "type": "group",
            "id": as_text(group.get("id") or group.get("conversation_id")) or None,
            "title": conversation_title(group, "未命名群"),
        }
        for index, group in enumerate(ordered_groups, start=1)
    ]
    data = {
        "view": "groups",
        "groups": ordered_groups,
        "ordered": ordered,
        "total": len(ordered_groups),
        "nav": NAV,
        "header": [context],
        "footer": [footer],
        "location": page_location("群列表"),
        "_width": width,
    }
    page = make_page(
        route="/groups",
        title="群列表",
        status=status,
        actions=["gr open <id> chat", "r 刷新", "b 返回", "? 帮助"],
        data=data,
        blocks=blocks,
        rev=rev,
        loading=loading,
        error=error,
    )
    page.text = compose_page_text(page, width=width)
    return page


__all__ = ["build_home", "build_groups"]
