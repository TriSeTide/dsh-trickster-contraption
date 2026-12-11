"""Live hub, live room and studio console text page builders (Phase 2).

The builders are pure text/metadata projections: no HLS/FLV playback, no push
streaming and no LiveKit involvement.  stream_key / rtmp_url are never rendered
on ordinary pages (I3); the studio only points at an explicit 'l addresses'
command.

Interface (Ayla-CLI-全页面接口.md):
    build_live_hub(rooms, badges, filter_name="all", width=100) -> Page
    build_live_room(room, status, viewers, danmaku, badges, width=100) -> Page
    build_live_studio(rooms, badges, width=100) -> Page
"""
from __future__ import annotations

from typing import Any

from ..models import Page
from ..render.text import compose_page_text
from .common import (
    as_int,
    as_text,
    format_clock,
    make_page,
    object_ref,
    page_location,
    page_status,
    text_block,
    truncate_display,
)

LIVE_NAV = "Ayla   主页   语音   [直播]   帖子   桌游       搜索   我"
NAV_HINT = (
    "导航: h 主页 · gr 群列表 · v 语音 · l 直播 · p 帖子 · g 桌游"
    " · m 消息 · s 搜索 · me 我 · fav 收藏"
)
WINDOW_LIMIT = 20

_FILTERS: tuple[tuple[str, str], ...] = (
    ("all", "全部"),
    ("live", "在播"),
    ("public", "公开"),
    ("friends", "好友"),
    ("offline", "停播"),
    ("mine", "我的"),
)
_FILTER_ALIASES = {
    "all": "all",
    "live": "live",
    "online": "live",
    "public": "public",
    "friends": "friends",
    "offline": "offline",
    "idle": "offline",
    "ended": "offline",
    "mine": "mine",
    "my": "mine",
}

_STATUS_LABELS = {"live": "直播中", "ended": "已结束", "idle": "未开播"}


def _normalize_filter(filter_name: Any) -> str:
    raw = as_text(filter_name).strip().lower() or "all"
    return _FILTER_ALIASES.get(raw, "all")


def _filter_tabs(current: str) -> str:
    parts: list[str] = []
    for key, label in _FILTERS:
        parts.append(f"[{label}]" if key == current else label)
    return "分类: " + " · ".join(parts)


def _visibility_labels(item: dict[str, Any]) -> list[str]:
    labels: list[str] = []
    visibility = as_text(item.get("visibility"))
    if visibility == "public":
        labels.append("公开")
    elif visibility == "friends":
        labels.append("好友")
    allowed = item.get("allowed_group_names") or []
    if isinstance(allowed, list) and allowed:
        labels.extend(as_text(name) for name in allowed if as_text(name))
    elif visibility == "group" and as_text(item.get("group_name")):
        labels.append(as_text(item.get("group_name")))
    if not labels:
        if visibility == "friends":
            return ["好友"]
        if visibility == "public":
            return ["公开"]
        return ["群可见"]
    return labels


def _public_room(room: dict[str, Any]) -> dict[str, Any]:
    """Drop push credentials before a room enters Page.text or Page.data.

    MCP serialises Page.data, so a raw LiveChannelDescriptor carrying
    stream_key/rtmp_url would leak the push fingerprint (acceptance I3).
    Only a boolean remains for the studio row hint.
    """
    cleaned = dict(room or {})
    has_stream_info = bool(cleaned.get("stream_key") and cleaned.get("rtmp_url"))
    cleaned.pop("stream_key", None)
    cleaned.pop("rtmp_url", None)
    if has_stream_info:
        cleaned["has_stream_info"] = True
    return cleaned


def _title(room: dict[str, Any]) -> str:
    return as_text(room.get("title")).strip() or "未命名直播间"


def _owner_name(room: dict[str, Any]) -> str:
    name = as_text(room.get("owner_nickname")).strip()
    if name:
        return name
    owner = room.get("owner")
    if isinstance(owner, dict):
        return (
            as_text(owner.get("nickname")).strip()
            or as_text(owner.get("username")).strip()
            or ""
        )
    return ""


def _status_label(room: dict[str, Any]) -> str:
    return _STATUS_LABELS.get(as_text(room.get("status")), "未开播")


def _status_text(status: Any, room: dict[str, Any]) -> str:
    """Map GET /status/ (or fallback optimistic room.status) to display text."""
    if isinstance(status, dict):
        raw = as_text(status.get("status")).strip()
        detail = as_text(status.get("detail")).strip()
        if raw == "live":
            return "直播中"
        if raw == "degraded":
            return "服务不可用（SRS 不可用）" + (f"：{detail}" if detail else "")
        if raw == "idle":
            return "未开播"
    return _status_label(room)


def _timestamp(value: Any) -> str:
    raw = as_text(value).strip()
    if not raw:
        return ""
    return raw.replace("T", " ")[:16]


def _matches_filter(room: dict[str, Any], key: str) -> bool:
    if key == "all":
        return True
    status = as_text(room.get("status"))
    if key == "live":
        return status == "live"
    if key == "public":
        return as_text(room.get("visibility")) == "public"
    if key == "friends":
        flags = ("owner_is_friend", "is_friend_owner", "friend", "is_friend")
        if any(room.get(flag) is True for flag in flags):
            return True
        if as_text(room.get("visibility")) == "friends":
            return True
        # The runtime asks the backend directory to filter by friendship.  When
        # the payload carries no friendship projection at all, the upstream
        # filter is authoritative; keep the row instead of hiding valid rooms.
        return not any(flag in room for flag in flags)
    if key == "offline":
        return status != "live"
    if key == "mine":
        return bool(room.get("is_owner") or room.get("mine"))
    return True


def _hub_row(index: int, room: dict[str, Any], width: int) -> str:
    title = _title(room)
    owner = _owner_name(room)
    label = _status_label(room)
    labels = _visibility_labels(room)
    key = as_text(room.get("id")).strip()
    # Copyable ref first; a bare ordinal after "1." cannot be pasted safely.
    parts = [f"{object_ref('直播', key, index)} {label} {title}"]
    if owner:
        parts.append(owner)
    viewers = room.get("viewer_count")
    if isinstance(viewers, int):
        parts.append(f"{viewers} 人在看")
    if labels:
        parts.append("[" + "/".join(labels) + "]")
    return truncate_display("  ".join(parts), width)


def build_live_hub(
    rooms: list[dict[str, Any]],
    badges: dict[str, Any],
    filter_name: str = "all",
    width: int = 100,
    *,
    rev: int = 0,
    loading: bool = False,
    error: str | None = None,
) -> Page:
    """Build the top-level live hall (/live)."""
    width = max(20, int(width))
    all_rooms = [_public_room(room) for room in (rooms or [])]
    key = _normalize_filter(filter_name)
    visible = [room for room in all_rooms if _matches_filter(room, key)]
    live_count = sum(1 for room in visible if as_text(room.get("status")) == "live")
    label = dict(_FILTERS).get(key, "全部")

    context = f"直播间 · {len(visible)} 个 · {live_count} 在播"
    if key != "all":
        context += f" · 筛选 {label}"

    blocks: list[dict[str, Any]] = []
    if visible:
        for index, room in enumerate(visible, start=1):
            blocks.append(text_block(_hub_row(index, room, width)))
    elif key != "all":
        blocks.append(text_block("这个分类还没有直播间"))
        blocks.append(text_block("换个分类看看", indent="  "))
    else:
        blocks.append(text_block("还没有直播间"))
        blocks.append(text_block("输入 l create 发起第一场直播吧", indent="  "))

    actions = [
        "l open <id>",
        "l create",
        "l all",
        "l studio",
        "r",
        "b",
    ]
    footer = [
        f"共 {len(all_rooms)} 个直播间 · 当前显示 {len(visible)} 个 · r 刷新",
        "筛选: l all|live|public|friends|idle|mine",
        NAV_HINT,
    ]
    data = {
        "filter": key,
        "filter_name": key,
        "rooms": visible,
        "all_rooms": all_rooms,
        "total": len(visible),
        "all_total": len(all_rooms),
        "live_count": live_count,
        "nav": LIVE_NAV,
        "header": [context],
        "subheader": [_filter_tabs(key)],
        "footer": footer,
        "location": page_location("直播"),
        "_width": width,
    }
    page = make_page(
        route="/live",
        title="直播大厅",
        status=page_status(badges),
        actions=actions,
        data=data,
        blocks=blocks,
        rev=rev,
        loading=loading,
        error=error,
    )
    page.text = compose_page_text(page, width=width)
    return page


_VISIBILITY_LABELS = {
    "public": "公开",
    "friends": "好友",
    "group": "群可见",
}


def _visibility_text(value: Any) -> str:
    raw = as_text(value).strip().lower()
    return _VISIBILITY_LABELS.get(raw, "公开")


def _group_names(draft: dict[str, Any]) -> list[str]:
    names = draft.get("allowed_group_names") or []
    if isinstance(names, list):
        cleaned = [as_text(name).strip() for name in names if as_text(name).strip()]
        if cleaned:
            return cleaned
    groups = draft.get("groups") or []
    if isinstance(groups, list):
        cleaned = []
        for group in groups:
            if not isinstance(group, dict):
                continue
            name = (
                as_text(group.get("name")).strip()
                or as_text(group.get("title")).strip()
            )
            if name:
                cleaned.append(name)
        if cleaned:
            return cleaned
    group_ids = draft.get("group_ids") or draft.get("allowed_group_ids") or []
    if isinstance(group_ids, list):
        return [as_text(group_id) for group_id in group_ids if as_text(group_id)]
    return []


def build_live_create(
    draft: dict[str, Any],
    badges: dict[str, Any],
    width: int = 100,
    *,
    rev: int = 0,
    loading: bool = False,
    error: str | None = None,
) -> Page:
    """Build the create-live-room form page shown by bare 'l create'."""
    width = max(20, int(width))
    draft = dict(draft or {})
    title = as_text(draft.get("title")).strip()
    description = as_text(draft.get("description")).strip()
    cover = as_text(draft.get("cover")).strip()
    visibility = _visibility_text(draft.get("visibility"))
    groups = _group_names(draft)
    group_text = "、".join(groups) if groups else "（未选择；可见范围=群可见时必填）"

    context = "创建直播间"
    subheader = [
        "填写字段后提交；本页不会自动开播或推流",
        "创建成功后进入开播控制台，媒体播放暂未开放",
    ]
    blocks = [
        text_block(f"标题（必填）: {title or '（未填写）'}"),
        text_block(f"介绍（可选）: {description or '（未填写）'}"),
        text_block(f"封面（可选）: {'已设置' if cover else '未设置'}"),
        text_block(f"可见范围: {visibility}（公开 / 好友 / 群可见）"),
        text_block(f"可见群: {group_text}"),
        text_block(""),
        text_block("提交: l create <标题>"),
        text_block("可选: --description <介绍> --visibility public|friends|group", indent="  "),
    ]
    actions = ["l create", "b 返回", "r", "? 帮助"]
    footer = ["填写完成后按提交命令创建", NAV_HINT]
    data = {
        "view": "live_create",
        "draft": draft,
        "form": {
            "title": title,
            "description": description,
            "cover": cover,
            "visibility": visibility,
            "groups": groups,
        },
        "refresh_command": "l create",
        "nav": LIVE_NAV,
        "header": [context],
        "subheader": subheader,
        "footer": footer,
        "location": page_location("直播", "创建直播间"),
        "_width": width,
    }
    page = make_page(
        route="/live/create",
        title="创建直播间",
        status=page_status(badges),
        actions=actions,
        data=data,
        blocks=blocks,
        rev=rev,
        loading=loading,
        error=error,
    )
    page.text = compose_page_text(page, width=width)
    return page


def _viewer_summary(viewers: Any) -> tuple[str, list[str], bool]:
    """Return (summary text, names, has_more) from LiveViewersResult/list/None."""
    if viewers is None:
        return "在看人数暂时读不到（presence 不可用）", [], False
    if isinstance(viewers, dict):
        raw_count = viewers.get("count")
        items = viewers.get("viewers") or []
        has_more = bool(viewers.get("has_more"))
    elif isinstance(viewers, list):
        items = viewers
        raw_count = len(items)
        has_more = False
    else:
        items = []
        raw_count = None
        has_more = False

    names: list[str] = []
    for item in items or []:
        if not isinstance(item, dict):
            continue
        name = as_text(item.get("nickname")).strip() or as_text(item.get("user_id")).strip()
        if name:
            names.append(name)
    if raw_count is None:
        return "在看人数暂时读不到（presence 不可用）", names, has_more
    count = as_int(raw_count)
    if count == 0 and not names:
        return "在看: 0 人（还没有人在看）", names, has_more
    return f"在看: {count} 人", names, has_more


def _danmaku_blocks(danmaku: list[dict[str, Any]]) -> list[dict[str, Any]]:
    blocks: list[dict[str, Any]] = []
    for item in danmaku:
        sender = item.get("sender")
        if isinstance(sender, dict):
            name = as_text(sender.get("nickname")).strip() or as_text(sender.get("user_id")).strip()
        else:
            name = as_text(item.get("sender_id")).strip()
        name = name or "观众"
        content = as_text(item.get("content")).strip()
        if item.get("media_id") or isinstance(item.get("media"), dict):
            content = (content + " [图片]").strip() if content else "[图片]"
        content = content or "（空弹幕）"
        time_text = format_clock(item.get("created_at"))
        blocks.append(text_block(f"{time_text}  {name}: {content}"))
    return blocks


def build_live_room(
    room: dict[str, Any],
    status: Any,
    viewers: Any,
    danmaku: list[dict[str, Any]],
    badges: dict[str, Any],
    width: int = 100,
    *,
    rev: int = 0,
    loading: bool = False,
    error: str | None = None,
) -> Page:
    """Build a live room text page (/live/<id>). No video is played."""
    width = max(20, int(width))
    room = _public_room(room)
    danmaku_list = [dict(item or {}) for item in (danmaku or [])]
    if not room:
        room = {"id": "", "title": "直播间"}

    title = _title(room)
    owner = _owner_name(room)
    labels = _visibility_labels(room)
    can_view = room.get("can_view", True) is not False and room.get("forbidden") is not True
    channel_id = as_text(room.get("id")) or "live"

    context = f"{title}"
    if owner:
        context += f" · 主播 {owner}"
    if labels:
        context += f" · {'/'.join(labels)}"

    status_text = _status_text(status, room)
    viewer_text, viewer_names, has_more = _viewer_summary(viewers)

    # l status must visibly change the page, so status is a dedicated section
    # (service status + app status + source/detail), not only one subheader line.
    status_lines = [f"直播状态: {status_text}", f"应用状态: {_status_label(room)}"]
    if isinstance(status, dict):
        source = as_text(status.get("source")).strip()
        if source:
            status_lines.append(f"数据来源: {source}")
        detail = as_text(status.get("detail")).strip()
        if detail:
            status_lines.append(f"详情: {detail}")

    viewer_lines = [viewer_text]
    if viewer_names:
        preview = "、".join(viewer_names[:12])
        if has_more or len(viewer_names) > 12:
            preview += " …"
        viewer_lines.append(f"在看名单: {preview}")

    subheader = ["视频播放暂未开放，本页为直播文字页（不播放、不推流）"]
    if as_text(room.get("group_name")):
        subheader.append(f"所属群: {as_text(room.get('group_name'))}")
    started = _timestamp(room.get("started_at"))
    if started:
        subheader.append(f"开播时间: {started}")

    blocks: list[dict[str, Any]] = []
    if not can_view:
        blocks = [text_block("（无权查看该直播间）")]
    else:
        blocks.append(text_block("直播状态"))
        for line in status_lines:
            blocks.append(text_block(line, indent="  "))
        blocks.append(text_block(""))
        blocks.append(text_block("在看观众"))
        for line in viewer_lines:
            blocks.append(text_block(line, indent="  "))
        blocks.append(text_block(""))
        description = as_text(room.get("description")).strip()
        if description:
            blocks.append(text_block(f"介绍: {description}"))
        window = danmaku_list[-WINDOW_LIMIT:]
        blocks.append(text_block(f"弹幕 · {len(window)} 条"))
        if window:
            blocks.extend(_danmaku_blocks(window))
        else:
            blocks.append(text_block("还没有弹幕，来说两句吧", indent="  "))

    if not can_view:
        actions = ["b", "r"]
    else:
        actions = ["l status", "l viewers", "l danmaku <内容>", "n", "b"]
        if room.get("is_owner"):
            actions = actions[:-1] + [
                "l edit",
                "l start",
                "l stop",
                "l addresses",
                "l delete",
                "b",
            ]

    footer = [
        f"弹幕共 {len(danmaku_list)} 条 · 显示最近 {min(len(danmaku_list), WINDOW_LIMIT)} 条 · r 刷新",
        NAV_HINT,
    ]
    data = {
        "channel_id": channel_id,
        "room": room,
        "status": status,
        "viewers": viewers,
        "danmaku": danmaku_list,
        "viewer_count": None if viewers is None else (
            viewers.get("count") if isinstance(viewers, dict) else len(viewers)
        ),
        "can_view": can_view,
        "nav": LIVE_NAV,
        "header": [context],
        "subheader": subheader,
        "footer": footer,
        "location": page_location("直播", f"「{title}」"),
        "_width": width,
    }
    page = make_page(
        route=f"/live/{channel_id}",
        title=f"直播间 · {title}",
        status=page_status(badges),
        actions=actions,
        data=data,
        blocks=blocks,
        rev=rev,
        loading=loading,
        error=error,
    )
    page.text = compose_page_text(page, width=width)
    return page


def _studio_row(index: int, room: dict[str, Any], width: int) -> str:
    title = _title(room)
    label = _status_label(room)
    labels = _visibility_labels(room)
    key = as_text(room.get("id")).strip()
    # Copyable ref first; a bare ordinal after "1." cannot be pasted safely.
    parts = [f"{object_ref('直播', key, index)} {label} {title}"]
    viewers = room.get("viewer_count")
    if isinstance(viewers, int):
        parts.append(f"{viewers} 人在看")
    if as_text(room.get("status")) == "live":
        started = _timestamp(room.get("started_at"))
        if started:
            parts.append(f"{started} 开播")
    # 推流指纹永远不直接渲染；只说明是否已具备推流信息。
    if room.get("has_stream_info"):
        parts.append("推流信息已就绪")
    if labels:
        parts.append("[" + "/".join(labels) + "]")
    return truncate_display("  ".join(parts), width)


def build_live_studio(
    rooms: list[dict[str, Any]],
    badges: dict[str, Any],
    width: int = 100,
    *,
    rev: int = 0,
    loading: bool = False,
    error: str | None = None,
) -> Page:
    """Build the owner streaming console (/live/studio)."""
    width = max(20, int(width))
    owned = [_public_room(room) for room in (rooms or [])]
    live_count = sum(1 for room in owned if as_text(room.get("status")) == "live")

    context = f"开播控制台 · {len(owned)} 个直播间 · {live_count} 在播"
    subheader = [
        "仅显示你拥有的直播间",
        "推流地址需显式查看，请勿外泄（推流密钥不在普通页面显示）",
    ]

    blocks: list[dict[str, Any]] = []
    if owned:
        for index, room in enumerate(owned, start=1):
            blocks.append(text_block(_studio_row(index, room, width)))
    else:
        blocks.append(text_block("暂无直播间"))
        blocks.append(text_block("创建你的第一个直播间，开始推流吧", indent="  "))

    actions = ["l create", "l start <id>", "l stop <id>", "l edit <id>", "l addresses <id>", "b"]
    footer = [
        f"共 {len(owned)} 个直播间 · {live_count} 在播 · r 刷新",
        NAV_HINT,
    ]
    data = {
        "rooms": owned,
        "total": len(owned),
        "live_count": live_count,
        "nav": LIVE_NAV,
        "header": [context],
        "subheader": subheader,
        "footer": footer,
        "location": page_location("直播", "开播控制台"),
        "_width": width,
    }
    page = make_page(
        route="/live/studio",
        title="开播控制台",
        status=page_status(badges),
        actions=actions,
        data=data,
        blocks=blocks,
        rev=rev,
        loading=loading,
        error=error,
    )
    page.text = compose_page_text(page, width=width)
    return page


__all__ = ["build_live_create", "build_live_hub", "build_live_room", "build_live_studio"]
