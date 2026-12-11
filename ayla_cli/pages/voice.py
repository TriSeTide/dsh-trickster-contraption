"""Voice hub and voice-room text page builders (Phase 2).

These builders only accept plain backend dictionaries (VoiceChannelDescriptor /
VoiceChannelMemberDescriptor / VoiceChatMessage shaped) and never touch the
network.  Audio join/playback is intentionally not implemented: the pages are
text/metadata projections that show the room, its members and its written chat.

Interface (Ayla-CLI-全页面接口.md):
    build_voice_hub(rooms, badges, filter_name="all", width=100) -> Page
    build_voice_room(room, members, messages, badges, width=100) -> Page
"""
from __future__ import annotations

from typing import Any, Iterable

from ..models import Page
from ..render.text import compose_page_text
from .common import (
    MediaCollector,
    as_int,
    as_text,
    format_clock,
    make_page,
    message_block,
    object_ref,
    page_location,
    page_status,
    text_block,
    truncate_display,
)

VOICE_NAV = "Ayla   主页   [语音]   直播   帖子   桌游       搜索   我"
NAV_HINT = (
    "导航: h 主页 · gr 群列表 · v 语音 · l 直播 · p 帖子 · g 桌游"
    " · m 消息 · s 搜索 · me 我 · fav 收藏"
)
WINDOW_LIMIT = 20

_FILTERS: tuple[tuple[str, str], ...] = (
    ("all", "全部"),
    ("public", "公开"),
    ("friends", "好友"),
    ("occupied", "有人"),
    ("mine", "我的"),
)
_FILTER_ALIASES = {
    "all": "all",
    "public": "public",
    "friends": "friends",
    "occupied": "occupied",
    "active": "occupied",
    "online": "occupied",
    "mine": "mine",
    "my": "mine",
}


def _normalize_filter(filter_name: Any) -> str:
    raw = as_text(filter_name).strip().lower() or "all"
    return _FILTER_ALIASES.get(raw, "all")


def _filter_tabs(current: str) -> str:
    parts: list[str] = []
    for key, label in _FILTERS:
        parts.append(f"[{label}]" if key == current else label)
    return "分类: " + " · ".join(parts)


def _visibility_labels(item: dict[str, Any]) -> list[str]:
    """Port of web utils/visibility.getVisibilityLabels (公开/好友 + 群名)."""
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


def _room_name(room: dict[str, Any]) -> str:
    return (
        as_text(room.get("name")).strip()
        or as_text(room.get("room_name")).strip()
        or "未命名语音房"
    )


def _member_count(room: dict[str, Any], members: Iterable[dict[str, Any]] = ()) -> int:
    if room.get("member_count") is not None:
        return as_int(room.get("member_count"))
    return len(list(members))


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


def _member_user_id(member: dict[str, Any]) -> str:
    user = member.get("user")
    user_id = as_text(member.get("user_id")) or as_text(member.get("id"))
    if not user_id and isinstance(user, dict):
        user_id = as_text(user.get("id"))
    return user_id


def _member_name(member: dict[str, Any], room: dict[str, Any] | None = None) -> str:
    user = member.get("user")
    if isinstance(user, dict):
        name = (
            as_text(user.get("nickname")).strip()
            or as_text(user.get("username")).strip()
        )
        if name:
            return name
    for key in (
        "nickname",
        "username",
        "name",
        "display_name",
        "user_nickname",
        "user_name",
    ):
        name = as_text(member.get(key)).strip()
        if name:
            return name
    user_id = _member_user_id(member)
    room = room or {}
    if user_id and user_id == as_text(room.get("owner_id")):
        owner_name = _owner_name(room)
        if owner_name:
            return owner_name
    for key in ("member_names", "user_names"):
        mapping = room.get(key)
        if isinstance(mapping, dict):
            name = as_text(mapping.get(user_id)).strip()
            if name:
                return name
    room_members = room.get("members")
    if isinstance(room_members, list):
        for candidate in room_members:
            if not isinstance(candidate, dict):
                continue
            candidate_user = candidate.get("user")
            if isinstance(candidate_user, dict) and _member_user_id(candidate) == user_id:
                name = (
                    as_text(candidate_user.get("nickname")).strip()
                    or as_text(candidate_user.get("username")).strip()
                )
                if name:
                    return name
    return (user_id[:6] or "成员")


def _matches_filter(room: dict[str, Any], key: str) -> bool:
    if key == "all":
        return True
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
    if key == "occupied":
        return _member_count(room) > 0
    if key == "mine":
        return bool(room.get("mine") or room.get("is_owner"))
    return True


def _hub_row(index: int, room: dict[str, Any], width: int) -> str:
    name = _room_name(room)
    members = _member_count(room)
    dot = "●" if members > 0 else "○"
    owner = _owner_name(room)
    labels = _visibility_labels(room)
    key = as_text(room.get("id"))
    segments = [f"{object_ref('语音房', key, index)} {dot} {name}"]
    tail_parts: list[str] = []
    if owner:
        tail_parts.append(owner)
    tail_parts.append(f"{members} 人")
    if room.get("mine"):
        tail_parts.append("我在其中")
    tail = "  " + "  ".join(tail_parts)
    if labels:
        tail += "  [" + "/".join(labels) + "]"
    text = segments[0] + tail
    return truncate_display(text, width)


def _voice_chat_blocks(
    messages: list[dict[str, Any]],
    media: MediaCollector,
    room: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    blocks: list[dict[str, Any]] = []
    for message in messages:
        sender = message.get("sender")
        if isinstance(sender, dict):
            name = _member_name(sender, room)
        else:
            name = _member_name({"user_id": message.get("sender_id")}, room)
        name = name or "成员"
        time_text = format_clock(message.get("created_at"))
        content = as_text(message.get("content"))
        media_id = message.get("media_id")
        descriptor = message.get("media")
        body: list[str] = []
        if media_id or isinstance(descriptor, dict):
            body.append(media.image(media_id, descriptor))
        if content and content != "图片":
            body.extend(content.split("\n"))
        if not body:
            body = ["（空消息）"]
        blocks.append(
            message_block(
                time_text=time_text,
                sender=name,
                body_lines=body,
            )
        )
    return blocks


def build_voice_hub(
    rooms: list[dict[str, Any]],
    badges: dict[str, Any],
    filter_name: str = "all",
    width: int = 100,
    *,
    rev: int = 0,
    loading: bool = False,
    error: str | None = None,
) -> Page:
    """Build the top-level voice hall (/voice)."""
    width = max(20, int(width))
    all_rooms = [dict(room or {}) for room in (rooms or [])]
    key = _normalize_filter(filter_name)
    visible = [room for room in all_rooms if _matches_filter(room, key)]
    total_members = sum(_member_count(room) for room in visible)
    label = dict(_FILTERS).get(key, "全部")

    context = f"语音房间 · {len(visible)} 房间在线 · {total_members} 人在聊"
    if key != "all":
        context += f" · 筛选 {label}"

    blocks: list[dict[str, Any]] = []
    if visible:
        for index, room in enumerate(visible, start=1):
            blocks.append(text_block(_hub_row(index, room, width)))
    elif key != "all":
        blocks.append(text_block("这个分类还没有语音房"))
        blocks.append(text_block("换个分类看看", indent="  "))
    else:
        blocks.append(text_block("还没有语音房"))
        blocks.append(text_block("输入 v create 创建第一个语音房", indent="  "))

    actions = [
        "v open <id>",
        "v create",
        "v all",
        "v studio",
        "r",
        "b",
    ]
    footer = [
        f"共 {len(all_rooms)} 个语音房 · 当前显示 {len(visible)} 个 · r 刷新",
        "筛选: v all|public|friends|active|mine",
        NAV_HINT,
    ]
    data = {
        "filter": key,
        "filter_name": key,
        "rooms": visible,
        "all_rooms": all_rooms,
        "total": len(visible),
        "all_total": len(all_rooms),
        "total_members": total_members,
        "nav": VOICE_NAV,
        "header": [context],
        "subheader": [_filter_tabs(key)],
        "footer": footer,
        "location": page_location("语音"),
        "_width": width,
    }
    page = make_page(
        route="/voice",
        title="语音大厅",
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


def _member_row(index: int, member: dict[str, Any], room: dict[str, Any]) -> str:
    user_id = _member_user_id(member)
    user = member.get("user") if isinstance(member.get("user"), dict) else {}
    key = as_text(user.get("short_id") or user.get("id"))
    name = _member_name(member, room)
    tags: list[str] = []
    if user_id and user_id == as_text(room.get("owner_id")):
        tags.append("房主")
    if member.get("is_self") is True:
        tags.append("我")
    line = f"{object_ref('用户', key, index)} {name}"
    if tags:
        line += f" [{'·'.join(tags)}]"
    joined = format_clock(member.get("joined_at"))
    if joined != "--:--":
        line += f" · {joined} 加入"
    if member.get("muted") is True:
        line += " · 已静音"
    return line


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
        cleaned = [as_text(group_id) for group_id in group_ids if as_text(group_id)]
        if cleaned:
            return cleaned
    group_id = as_text(draft.get("group") or draft.get("group_id")).strip()
    return [group_id] if group_id else []


def build_voice_create(
    draft: dict[str, Any],
    badges: dict[str, Any],
    width: int = 100,
    *,
    rev: int = 0,
    loading: bool = False,
    error: str | None = None,
) -> Page:
    """Build the create-voice-room form page shown by bare 'v create'."""
    width = max(20, int(width))
    draft = dict(draft or {})
    name = as_text(draft.get("name")).strip()
    visibility_raw = as_text(draft.get("visibility")).strip().lower() or "public"
    visibility = _visibility_text(visibility_raw)
    groups = _group_names(draft)
    group_text = "、".join(groups) if groups else "（未选择；可见范围=群可见时必填）"
    group_required = visibility_raw == "group"
    if group_required and not groups:
        group_text += " ← 群可见必填，当前缺失"

    context = "新建语音房"
    subheader = [
        "填写字段后提交；本页不会自动创建",
        "语音播放暂未开放，创建后进入房间文字页",
    ]
    blocks = [
        text_block(f"名称（必填）: {name or '（未填写）'}"),
        text_block(f"可见范围: {visibility}（公开 / 好友 / 群可见）"),
        text_block(f"可见群: {group_text}"),
        text_block(""),
        text_block("提交: v create --name <名称> --visibility public|friends|group"),
        text_block("群可见时必填: --group <群id>", indent="  "),
        text_block("示例: v create --name 夜聊 --visibility friends", indent="  "),
    ]
    if group_required and not groups:
        blocks.append(text_block("提示: 可见范围=群可见时必须填写 --group，否则提交会失败", indent="  "))
    actions = ["v create", "v create --name <名称>", "b 取消", "r", "? 帮助"]
    footer = ["填写完成后按提交命令创建", NAV_HINT]
    data = {
        "view": "voice_create",
        "draft": draft,
        "form": {
            "name": name,
            "visibility": visibility,
            "groups": groups,
        },
        "refresh_command": "v create",
        "nav": VOICE_NAV,
        "header": [context],
        "subheader": subheader,
        "footer": footer,
        "location": page_location("语音", "新建语音房"),
        "_width": width,
    }
    page = make_page(
        route="/voice/create",
        title="新建语音房",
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
    name = _room_name(room)
    members = _member_count(room)
    labels = _visibility_labels(room)
    dot = "●" if members > 0 else "○"
    key = as_text(room.get("id"))
    parts = [f"{object_ref('语音房', key, index)} {dot} {name}", f"{members} 人"]
    if as_text(room.get("group_name")):
        parts.append(as_text(room.get("group_name")))
    if labels:
        parts.append("[" + "/".join(labels) + "]")
    return truncate_display("  ".join(parts), width)


def build_voice_studio(
    rooms: list[dict[str, Any]],
    badges: dict[str, Any],
    width: int = 100,
    *,
    rev: int = 0,
    loading: bool = False,
    error: str | None = None,
) -> Page:
    """Build the my-voice-rooms studio page (/voice/studio)."""
    width = max(20, int(width))
    owned = [dict(room or {}) for room in (rooms or [])]
    total_members = sum(_member_count(room) for room in owned)

    context = f"我的语音房 · {len(owned)} 个 · {total_members} 人在聊"
    subheader = [
        "仅显示你创建的语音房",
        "语音播放暂未开放，本区为房间文字页",
    ]
    blocks: list[dict[str, Any]] = []
    if owned:
        for index, room in enumerate(owned, start=1):
            blocks.append(text_block(_studio_row(index, room, width)))
    else:
        blocks.append(text_block("你还没有创建语音房"))
        blocks.append(text_block("输入 v create 创建第一个语音房", indent="  "))

    actions = ["v open <id>", "v create", "v delete <id>", "v delete <id> --yes", "b 返回", "r"]
    footer = [
        f"共 {len(owned)} 个语音房 · {total_members} 人在聊 · r 刷新",
        "删除房间需二次确认: 先 v delete <id> 预览目标，再 v delete <id> --yes",
        NAV_HINT,
    ]
    data = {
        "view": "voice_studio",
        "filter": "mine",
        "rooms": owned,
        "total": len(owned),
        "total_members": total_members,
        "nav": VOICE_NAV,
        "header": [context],
        "subheader": subheader,
        "footer": footer,
        "location": page_location("语音", "我的语音房"),
        "_width": width,
    }
    page = make_page(
        route="/voice/studio",
        title="语音 · 我的房间",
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


def build_voice_room(
    room: dict[str, Any],
    members: list[dict[str, Any]],
    messages: list[dict[str, Any]],
    badges: dict[str, Any],
    width: int = 100,
    *,
    rev: int = 0,
    loading: bool = False,
    error: str | None = None,
) -> Page:
    """Build a voice room text page (/voice/<id>). No audio is joined."""
    width = max(20, int(width))
    room = dict(room or {})
    member_list = [dict(item or {}) for item in (members or [])]
    message_list = [dict(item or {}) for item in (messages or [])]
    if not room:
        room = {"id": "", "name": "语音房"}

    name = _room_name(room)
    labels = _visibility_labels(room)
    owner = _owner_name(room)
    member_count = _member_count(room, member_list)
    joined = bool(room.get("mine") or room.get("joined") or room.get("is_member"))
    can_view = room.get("can_view", True) is not False and room.get("forbidden") is not True
    current_id = as_text(
        room.get("current_user_id") or room.get("viewer_id") or room.get("me_id")
    )
    is_owner = bool(
        room.get("is_owner")
        or room.get("mine_owner")
        or as_text(room.get("my_role")) == "owner"
        or (current_id and current_id == as_text(room.get("owner_id")))
    )
    channel_id = as_text(room.get("id")) or "voice"

    context = f"{name}   成员 {member_count} 人"
    if owner:
        context += f" · 房主 {owner}"
    if labels:
        context += f" · {'/'.join(labels)}"

    subheader = [
        "语音播放暂未开放，本页为房间文字页（不加入音频）",
        f"状态: {'你已在房间中' if joined else '你不在房间中'}",
    ]
    if as_text(room.get("group_name")):
        subheader.append(f"所属群: {as_text(room.get('group_name'))}")

    media = MediaCollector()
    blocks: list[dict[str, Any]] = []
    if not can_view:
        blocks = [text_block("（无权查看该语音房）")]
    else:
        blocks.append(text_block(f"成员 {len(member_list)} 人"))
        if member_list:
            for index, member in enumerate(member_list, start=1):
                blocks.append(text_block(_member_row(index, member, room)))
        else:
            blocks.append(text_block("当前还没有成员", indent="  "))

        blocks.append(text_block(""))
        window = message_list[-WINDOW_LIMIT:]
        blocks.append(text_block(f"房内聊天 · {len(window)} 条消息"))
        if window:
            blocks.extend(_voice_chat_blocks(window, media, room))
        else:
            blocks.append(text_block("还没有房内消息，说点什么吧", indent="  "))
        if as_text(room.get("group")):
            blocks.append(text_block("（群内语音房的文字会发送到所属群会话）", indent="  "))

    if not can_view:
        actions = ["b", "r"]
    elif joined:
        actions = ["v text <内容>", "v image <路径>", "v members", "v leave", "v leave --yes", "b"]
    else:
        actions = ["v rejoin", "v members", "b"]
    if can_view and is_owner and joined:
        actions = actions[:-1] + [
            "v kick <用户id>", "v kick <用户id> --yes",
            "v transfer <用户id>", "v transfer <用户id> --yes",
            "v delete", "v delete --yes", "v leave", "v leave --yes", "b",
        ]

    footer = [
        f"房内消息 {len(message_list)} 条 · 显示最近 {min(len(message_list), WINDOW_LIMIT)} 条 · r 刷新",
        "二次确认: v leave --yes 离开",
        "v kick <用户id> --yes 移出 · v transfer <用户id> --yes 转让 · v delete --yes 删除房间",
        NAV_HINT,
    ]
    data = {
        "channel_id": channel_id,
        "room": room,
        "members": member_list,
        "messages": message_list,
        "member_count": member_count,
        "joined": joined,
        "is_owner": is_owner,
        "can_view": can_view,
        "nav": VOICE_NAV,
        "header": [context],
        "subheader": subheader,
        "footer": footer,
        "location": page_location("语音", f"「{name}」"),
        "_width": width,
    }
    page = make_page(
        route=f"/voice/{channel_id}",
        title=f"语音房 · {name}",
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


__all__ = ["build_voice_create", "build_voice_hub", "build_voice_room", "build_voice_studio"]
