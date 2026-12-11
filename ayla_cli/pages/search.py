"""Global search page: six grouped result types + history + empty/error.""";
from __future__ import annotations

from typing import Any

from .. import config
from ..models import Page
from ..render.text import compose_page_text
from .common import (
    as_int,
    as_text,
    make_page,
    object_ref,
    page_location,
    page_status,
    text_block,
    truncate_display,
)
from .posts import (
    author_name,
    clean_line,
    display_name,
    filter_tabs,
    visibility_labels,
)

NAV = "Ayla   主页   语音   直播   帖子   桌游       [搜索]   我"

SEARCH_FILTERS: tuple[tuple[str, str], ...] = (
    ("all", "全部"),
    ("user", "用户"),
    ("group", "群聊"),
    ("post", "帖子"),
    ("live", "直播间"),
    ("voice", "语音房"),
    ("game", "桌游室"),
)
_FILTER_LABELS = dict(SEARCH_FILTERS)

# (filter key, response group key, display label)
SEARCH_GROUPS: tuple[tuple[str, str, str], ...] = (
    ("user", "users", "用户"),
    ("group", "groups", "群聊"),
    ("post", "posts", "帖子"),
    ("live", "lives", "直播间"),
    ("voice", "voices", "语音房"),
    ("game", "games", "桌游室"),
)

_LIVE_STATUS = {"live": "直播中", "idle": "空闲", "ended": "已结束"}
_GAME_STATUS = {"waiting": "等待中", "playing": "对局中", "ended": "已结束"}

# Copyable object reference shown on every result row, e.g. `[帖子 10]`.
# The trailing bracket makes the id a standalone token, never glued to a dot.
_RESULT_LABELS = {
    "user": "用户",
    "group": "群聊",
    "post": "帖子",
    "live": "直播间",
    "voice": "语音房",
    "game": "桌游室",
}


def _group_items(results: Any, key: str) -> tuple[list[dict[str, Any]], int, bool]:
    value = results.get(key) if isinstance(results, dict) else None
    if isinstance(value, dict):
        items = [dict(item or {}) for item in (value.get("items") or [])]
        raw_total = value.get("total")
        total = len(items) if raw_total is None else as_int(raw_total)
        return items, total, bool(value.get("has_more"))
    if isinstance(value, list):
        items = [dict(item or {}) for item in value]
        return items, len(items), False
    return [], 0, False


def _join_policy_label(item: dict[str, Any]) -> str:
    policy = as_text(item.get("join_policy"))
    if policy == "public":
        return "公开群聊"
    if policy == "application":
        return "申请制群聊"
    return ""


def _public_id(kind: str, item: dict[str, Any]) -> str:
    """The exact id the runtime resolves for this result type.

    Mirrors runtime ``_id_of`` so the printed reference can be pasted into
    ``s open``; users use their short id, everything else its primary id.
    """
    keys = ("short_id", "id") if kind == "user" else (
        "id",
        "conversation_id",
        "room_id",
        "post_id",
        "game_id",
        "user_id",
    )
    for key in keys:
        value = as_text(item.get(key)).strip()
        if value:
            return value
    return ""


def _result_row(index: int, kind: str, item: dict[str, Any], width: int) -> list[dict[str, Any]]:
    lines: list[dict[str, Any]] = []
    label = _RESULT_LABELS.get(kind, kind)
    # `[桌游室 5]` style: the type prefix disambiguates identical ids across
    # result groups, and the bracket keeps the id a standalone copy target.
    ref = object_ref(label, _public_id(kind, item), index)
    if kind == "user":
        name = display_name(item, "用户")
        username = as_text(item.get("username"))
        head = f"{ref} {name}"
        if username:
            head += f"  @{username}"
        status = as_text(item.get("display_status"))
        if status:
            head += f"  {status}"
        lines.append(text_block(head))
        signature = clean_line(item.get("signature"))
        if signature:
            lines.append(text_block(truncate_display(signature, max(10, width - 8)), indent="    "))
        return lines

    if kind == "group":
        title = as_text(item.get("title")).strip() or "未命名群"
        head = f"{ref} {title}"
        if item.get("member_count") is not None:
            head += f"  {as_int(item.get('member_count'))} 人"
        policy = _join_policy_label(item)
        if policy:
            head += f"  {policy}"
        head += "  已加入" if item.get("is_member") else "  " + ("已通过" if item.get("accepted") else "申请入群")
        lines.append(text_block(head))
        return lines

    if kind == "post":
        title = as_text(item.get("title")).strip()
        head = f"{ref} {author_name(item)}"
        if title:
            head += f"  「{truncate_display(title, max(8, width // 2))}」"
        tags = visibility_labels(item)
        if tags:
            head += "  [" + "·".join(tags) + "]"
        lines.append(text_block(head))
        body = clean_line(item.get("body"))
        if body:
            lines.append(text_block(truncate_display(body, max(10, width - 8)), indent="    "))
        stats: list[str] = []
        if item.get("comment_count") is not None:
            stats.append(f"评论 {as_int(item.get('comment_count'))}")
        if item.get("view_count") is not None:
            stats.append(f"浏览 {as_int(item.get('view_count'))}")
        if stats:
            lines.append(text_block(" · ".join(stats), indent="    "))
        return lines

    if kind == "live":
        title = as_text(item.get("title")).strip() or "未命名直播间"
        head = f"{ref} {title}"
        owner = as_text(item.get("owner_nickname")).strip()
        if owner:
            head += f"  {owner}"
        head += "  " + _LIVE_STATUS.get(as_text(item.get("status")), as_text(item.get("status")) or "空闲")
        if item.get("viewer_count") is not None:
            head += f"  {as_int(item.get('viewer_count'))} 人在看"
        lines.append(text_block(head))
        return lines

    if kind == "voice":
        name = as_text(item.get("name")).strip() or "未命名语音房"
        head = f"{ref} {name}"
        owner = as_text(item.get("owner_nickname")).strip()
        if owner:
            head += f"  {owner}"
        if item.get("member_count") is not None:
            head += f"  {as_int(item.get('member_count'))} 人在麦"
        lines.append(text_block(head))
        return lines

    if kind == "game":
        name = as_text(item.get("name")).strip() or "未命名桌游室"
        head = f"{ref} {name}"
        owner = item.get("owner")
        owner_name = display_name(owner, "") if isinstance(owner, dict) else as_text(item.get("owner_nickname"))
        if owner_name:
            head += f"  {owner_name}"
        head += "  " + _GAME_STATUS.get(as_text(item.get("status")), as_text(item.get("status")) or "等待中")
        if item.get("member_count") is not None:
            head += f"  {as_int(item.get('member_count'))} 人"
        lines.append(text_block(head))
        return lines

    return [text_block(f"{ref} {as_text(item.get('title') or item.get('name') or item.get('id'))}")]


def build_search(
    query: str,
    results: Any,
    history: list[str],
    badges: dict[str, Any],
    type_filter: str = "all",
    width: int = 100,
    *,
    loading: bool = False,
    error: str | None = None,
    rev: int = 0,
) -> Page:
    """Search page for all six result types with history and empty/error states."""
    width = max(20, int(width or config.DEFAULT_WIDTH))
    query = as_text(query).strip()
    history = [as_text(item) for item in (history or []) if as_text(item).strip()]
    active = type_filter if type_filter in _FILTER_LABELS else "all"
    status = page_status(badges)

    requested = [group for group in SEARCH_GROUPS if active == "all" or group[0] == active]
    ordered: list[dict[str, Any]] = []
    total = 0
    any_more = False

    blocks: list[dict[str, Any]] = []
    if not query:
        header = ["搜索", filter_tabs(SEARCH_FILTERS, active)]
        if history:
            blocks.append(text_block("历史搜索"))
            blocks.append(text_block("  ".join(history), indent="  "))
            blocks.append(text_block("清空历史：s --clear-history", indent="  "))
        else:
            blocks.append(text_block("暂无搜索历史"))
        blocks.append(text_block(""))
        blocks.append(text_block("输入关键词，搜索用户、群聊、帖子、直播间、语音房与桌游室。"))
    else:
        header = [
            f"搜索「{query}」 · {_FILTER_LABELS.get(active, '全部')}",
            filter_tabs(SEARCH_FILTERS, active),
        ]
        index = 0
        for kind, key, label in requested:
            items, group_total, has_more = _group_items(results, key)
            total += group_total
            any_more = any_more or has_more
            if not items:
                continue
            blocks.append(text_block(f"── {label}（{group_total}）"))
            for item in items:
                index += 1
                ordered.append(
                    {
                        "index": index,
                        "type": kind,
                        "label": _RESULT_LABELS.get(kind, kind),
                        "target_type": kind,
                        "id": _public_id(kind, item) or None,
                        "title": item.get("title") or item.get("name") or display_name(item),
                    }
                )
                blocks.extend(_result_row(index, kind, item, width))
                blocks.append(text_block(""))
        if not ordered:
            blocks.append(text_block(f"未找到「{query}」相关结果"))
            blocks.append(text_block("换个关键词试试，或检查是否有拼写错误", indent="  "))
        header.append(f"共 {total} 条结果")

    footer = [f"共 {total} 条结果" if query else "输入关键词后显示结果"]
    if query and ordered:
        footer.append("行首 [类型 id] 可直接复制为 s open <类型> <id>")
    if any_more:
        footer.append("还有更多：s next（按当前分类）")

    actions = ["s <关键词>", "s --type <分类>"]
    if query:
        actions.extend(["s open <类型> <编号>", "s open <id>", "s next"])
    actions.extend(["s --history", "s --clear-history", "b 返回", "? 帮助"])

    data = {
        "query": query,
        "results": results if isinstance(results, dict) else {},
        "history": history,
        "type_filter": active,
        "ordered": ordered,
        "total": total,
        "nav": NAV,
        "header": header,
        "footer": footer,
        "location": page_location("搜索", query or "全部"),
        "_width": width,
    }
    page = make_page(
        route="/search",
        title="全局搜索",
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


__all__ = ["NAV", "SEARCH_FILTERS", "SEARCH_GROUPS", "build_search"]
