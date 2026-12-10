"""Favorites page: all target types with explicit unavailable states.""";
from __future__ import annotations

from typing import Any

from .. import config
from ..models import Page
from ..render.text import compose_page_text
from .common import (
    as_int,
    as_text,
    make_page,
    page_location,
    page_status,
    preview_for_message,
    text_block,
    truncate_display,
)
from .posts import author_name, clean_line, display_name, filter_tabs

NAV = "Ayla   主页   语音   直播   帖子   桌游       搜索   [我]"

FAVORITE_FILTERS: tuple[tuple[str, str], ...] = (
    ("all", "全部"),
    ("message", "消息"),
    ("post", "帖子"),
    ("live", "直播"),
    ("voice", "语音房"),
    ("game", "桌游房"),
)
_FILTER_LABELS = dict(FAVORITE_FILTERS)
_TYPE_LABELS = {
    "message": "消息",
    "post": "帖子",
    "live": "直播",
    "voice": "语音房",
    "game": "桌游房",
}
_LIVE_STATUS = {"live": "直播中", "idle": "空闲", "ended": "已结束"}
_GAME_STATUS = {"waiting": "等待中", "playing": "对局中", "ended": "已结束"}


def _favorite_type(favorite: dict[str, Any]) -> str:
    return as_text(favorite.get("target_type")) or "unknown"


def _message_preview(target: dict[str, Any]) -> str:
    if as_text(target.get("status")) == "recalled":
        return "[已撤回]"
    message = {
        "type": as_text(target.get("type")) or "text",
        "content": as_text(target.get("content")),
        "status": as_text(target.get("status")) or "sent",
        "segments": target.get("segments"),
        "sender": {"nickname": as_text(target.get("sender_nickname"))},
    }
    return preview_for_message(message)


def _favorite_row(index: int, favorite: dict[str, Any], width: int) -> list[dict[str, Any]]:
    kind = _favorite_type(favorite)
    target = favorite.get("target") if isinstance(favorite.get("target"), dict) else {}
    key = as_text(favorite.get("id") or favorite.get("favorite_id") or favorite.get("target_id") or target.get("id")) or str(index)
    label = _TYPE_LABELS.get(kind, kind or "内容")
    target = favorite.get("target")
    if not isinstance(target, dict) or not target:
        return [text_block(f"{key:>2}. [{label}] 内容不可用")]

    lines: list[dict[str, Any]] = []
    if kind == "post":
        title = as_text(target.get("title")).strip()
        head = f"{key:>2}. [帖子] {title or truncate_display(clean_line(target.get('body')), 24)}"
        lines.append(text_block(head))
        lines.append(text_block(author_name(target), indent="    "))
        stats: list[str] = []
        if target.get("comment_count") is not None:
            stats.append(f"评论 {as_int(target.get('comment_count'))}")
        if target.get("view_count") is not None:
            stats.append(f"浏览 {as_int(target.get('view_count'))}")
        if stats:
            lines.append(text_block(" · ".join(stats), indent="    "))
        return lines

    if kind == "message":
        sender = as_text(target.get("sender_nickname")).strip() or "消息"
        head = f"{key:>2}. [消息] {sender}"
        if target.get("seq") is not None:
            head += f"  #{as_int(target.get('seq'))}"
        lines.append(text_block(head))
        preview = _message_preview(target)
        if preview:
            lines.append(text_block(truncate_display(preview, max(10, width - 8)), indent="    "))
        return lines

    if kind == "live":
        title = as_text(target.get("title")).strip() or "未命名直播间"
        head = f"{key:>2}. [直播] {title}"
        owner = as_text(target.get("owner_nickname")).strip()
        if owner:
            head += f"  {owner}"
        head += "  " + _LIVE_STATUS.get(as_text(target.get("status")), as_text(target.get("status")) or "空闲")
        lines.append(text_block(head))
        return lines

    if kind == "voice":
        name = as_text(target.get("name")).strip() or "未命名语音房"
        head = f"{key:>2}. [语音房] {name}"
        owner = as_text(target.get("owner_nickname")).strip()
        if owner:
            head += f"  {owner}"
        if target.get("member_count") is not None:
            head += f"  {as_int(target.get('member_count'))} 人在麦"
        lines.append(text_block(head))
        return lines

    if kind == "game":
        name = as_text(target.get("name")).strip() or "未命名桌游房"
        head = f"{key:>2}. [桌游房] {name}"
        owner = target.get("owner")
        owner_name = display_name(owner, "") if isinstance(owner, dict) else as_text(target.get("owner_nickname"))
        if owner_name:
            head += f"  {owner_name}"
        head += "  " + _GAME_STATUS.get(as_text(target.get("status")), as_text(target.get("status")) or "等待中")
        lines.append(text_block(head))
        return lines

    head = f"{key:>2}. [{label}] {as_text(target.get('title') or target.get('name') or favorite.get('target_id'))}"
    return [text_block(head)]


def build_favorites(
    items: list[dict[str, Any]],
    badges: dict[str, Any],
    type_filter: str = "all",
    width: int = 100,
    *,
    total: int | None = None,
    has_more: bool = False,
    loading: bool = False,
    error: str | None = None,
    rev: int = 0,
) -> Page:
    """Favorites list for every target type; missing targets render 内容不可用."""
    width = max(20, int(width or config.DEFAULT_WIDTH))
    items = [dict(item or {}) for item in (items or [])]
    active = type_filter if type_filter in _FILTER_LABELS else "all"
    status = page_status(badges)
    count = len(items) if total is None else as_int(total)

    header = [f"我的收藏 · {filter_tabs(FAVORITE_FILTERS, active)}", f"共 {count} 条收藏"]

    blocks: list[dict[str, Any]] = []
    ordered: list[dict[str, Any]] = []
    if items:
        for index, favorite in enumerate(items, start=1):
            ordered.append(
                {
                    "index": index,
                    "type": _favorite_type(favorite),
                    "favorite_id": favorite.get("id"),
                    "target_id": favorite.get("target_id"),
                    "available": isinstance(favorite.get("target"), dict) and bool(favorite.get("target")),
                }
            )
            blocks.extend(_favorite_row(index, favorite, width))
    else:
        blocks.append(text_block("这个分类还没有收藏"))
        blocks.append(text_block("在对应场景点收藏，内容会出现在这里", indent="  "))

    footer = [f"已显示 {len(items)} 条 · " + ("n 下一页 · " if has_more else "") + "r 刷新"]

    actions = ["fav open <收藏id>", "fav remove <收藏id>", "fav --type <分类>"]
    if has_more:
        actions.append("n 下一页")
    actions.extend(["b 返回", "? 帮助"])

    data = {
        "items": items,
        "type_filter": active,
        "ordered": ordered,
        "total": count,
        "has_more": bool(has_more),
        "nav": NAV,
        "header": header,
        "footer": footer,
        "location": page_location("我", "收藏", _FILTER_LABELS.get(active, "全部")),
        "_width": width,
    }
    page = make_page(
        route="/favorites",
        title="我的收藏",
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


__all__ = ["FAVORITE_FILTERS", "NAV", "build_favorites"]