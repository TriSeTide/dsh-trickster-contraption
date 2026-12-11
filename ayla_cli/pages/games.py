"""Board-game hub and game-room text page builders (Phase 2).

Gameplay itself is not implemented: the room page is an explicit framework
placeholder that still shows real fields, members and member-management
commands.  No media playback is involved.

Interface (Ayla-CLI-全页面接口.md):
    build_games_hub(rooms, badges, filter_name="all", width=100) -> Page
    build_game_room(room, members, badges, width=100) -> Page
"""
from __future__ import annotations

from typing import Any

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

GAMES_NAV = "Ayla   主页   语音   直播   帖子   [桌游]       搜索   我"
NAV_HINT = (
    "导航: h 主页 · gr 群列表 · v 语音 · l 直播 · p 帖子 · g 桌游"
    " · m 消息 · s 搜索 · me 我 · fav 收藏"
)

_FILTERS: tuple[tuple[str, str], ...] = (
    ("all", "全部"),
    ("public", "公开"),
    ("friends", "好友"),
    ("mine", "我的"),
    ("waiting", "等待中"),
    ("playing", "对局中"),
)
_FILTER_ALIASES = {
    "all": "all",
    "public": "public",
    "friends": "friends",
    "mine": "mine",
    "my": "mine",
    "waiting": "waiting",
    "playing": "playing",
    "ended": "playing",
}
_STATUS_LABELS = {"waiting": "等待中", "playing": "对局中", "ended": "已结束"}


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


def _room_name(room: dict[str, Any]) -> str:
    return as_text(room.get("name")).strip() or "未命名桌游室"


def _status_label(room: dict[str, Any]) -> str:
    return _STATUS_LABELS.get(as_text(room.get("status")), "等待中")


def _owner_name(room: dict[str, Any]) -> str:
    owner = room.get("owner")
    if isinstance(owner, dict):
        name = (
            as_text(owner.get("nickname")).strip()
            or as_text(owner.get("username")).strip()
        )
        if name:
            return name
    return as_text(room.get("owner_nickname")).strip()


def _member_count(room: dict[str, Any], members: list[dict[str, Any]]) -> int:
    if room.get("member_count") is not None:
        return as_int(room.get("member_count"))
    return len(members)


def _member_name(member: dict[str, Any]) -> str:
    user = member.get("user")
    if isinstance(user, dict):
        name = (
            as_text(user.get("nickname")).strip()
            or as_text(user.get("username")).strip()
        )
        if name:
            return name
    name = as_text(member.get("nickname")).strip() or as_text(member.get("name")).strip()
    if name:
        return name
    raw_id = as_text(member.get("user_id")) or as_text(member.get("id"))
    return raw_id[:6] or "成员"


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
    if key == "mine":
        return bool(room.get("is_owner") or room.get("mine"))
    if key == "waiting":
        return as_text(room.get("status")) == "waiting"
    if key == "playing":
        return as_text(room.get("status")) in ("playing", "ended")
    return True


def _hub_row(index: int, room: dict[str, Any], width: int) -> str:
    name = _room_name(room)
    label = _status_label(room)
    owner = _owner_name(room)
    members = _member_count(room, [])
    labels = _visibility_labels(room)
    key = as_text(room.get("id"))
    parts = [f"{object_ref('桌游房', key, index)} [{label}] {name}"]
    if owner:
        parts.append(owner)
    parts.append(f"{members} 人")
    if room.get("is_member"):
        parts.append("我在局")
    if labels:
        parts.append("[" + "/".join(labels) + "]")
    return truncate_display("  ".join(parts), width)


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


def build_game_create(
    draft: dict[str, Any],
    badges: dict[str, Any],
    width: int = 100,
    *,
    rev: int = 0,
    loading: bool = False,
    error: str | None = None,
) -> Page:
    """Build the create-game-room form page shown by bare 'g create'."""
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

    context = "创建桌游室"
    subheader = [
        "填写字段后提交；本页不会自动创建",
        "创建者会自动加入并成为房主",
        "桌游玩法后续上线，创建后进入房间框架页",
    ]
    blocks = [
        text_block(f"房间名（必填）: {name or '（未填写）'}"),
        text_block(f"可见范围: {visibility}（公开 / 好友 / 群可见）"),
        text_block(f"可见群: {group_text}"),
        text_block(""),
        text_block("提交: g create --name <名称> --visibility public|friends|group"),
        text_block("群可见时必填: --group <群id>", indent="  "),
        text_block("示例: g create --name 狼人杀 --visibility group --group g1", indent="  "),
    ]
    if group_required and not groups:
        blocks.append(text_block("提示: 可见范围=群可见时必须填写 --group，否则提交会失败", indent="  "))
    actions = ["g create", "g create --name <名称>", "b 取消", "r", "? 帮助"]
    footer = ["填写完成后按提交命令创建", NAV_HINT]
    data = {
        "view": "game_create",
        "draft": draft,
        "form": {
            "name": name,
            "visibility": visibility,
            "groups": groups,
        },
        "refresh_command": "g create",
        "nav": GAMES_NAV,
        "header": [context],
        "subheader": subheader,
        "footer": footer,
        "location": page_location("桌游", "创建桌游室"),
        "_width": width,
    }
    page = make_page(
        route="/games/create",
        title="创建桌游室",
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


def build_games_hub(
    rooms: list[dict[str, Any]],
    badges: dict[str, Any],
    filter_name: str = "all",
    width: int = 100,
    *,
    rev: int = 0,
    loading: bool = False,
    error: str | None = None,
) -> Page:
    """Build the top-level board-game hall (/games)."""
    width = max(20, int(width))
    all_rooms = [dict(room or {}) for room in (rooms or [])]
    key = _normalize_filter(filter_name)
    visible = [room for room in all_rooms if _matches_filter(room, key)]
    waiting = sum(1 for room in visible if as_text(room.get("status")) == "waiting")
    playing = sum(1 for room in visible if as_text(room.get("status")) == "playing")
    label = dict(_FILTERS).get(key, "全部")

    context = f"桌游室 · {len(visible)} 个房间 · {waiting} 等待中 · {playing} 对局中"
    if key != "all":
        context += f" · 筛选 {label}"

    blocks: list[dict[str, Any]] = []
    if visible:
        for index, room in enumerate(visible, start=1):
            blocks.append(text_block(_hub_row(index, room, width)))
    elif key != "all":
        blocks.append(text_block("这个分类还没有桌游室"))
        blocks.append(text_block("换个分类看看", indent="  "))
    else:
        blocks.append(text_block("还没有桌游室"))
        blocks.append(text_block("输入 g create 建一个房间", indent="  "))

    actions = [
        "g open <id>",
        "g create",
        "g all",
        "r",
        "b",
    ]
    footer = [
        f"共 {len(all_rooms)} 个桌游室 · 当前显示 {len(visible)} 个 · r 刷新",
        "筛选: g all|public|friends|mine|waiting|playing",
        NAV_HINT,
    ]
    data = {
        "filter": key,
        "filter_name": key,
        "rooms": visible,
        "all_rooms": all_rooms,
        "total": len(visible),
        "all_total": len(all_rooms),
        "waiting_count": waiting,
        "playing_count": playing,
        "nav": GAMES_NAV,
        "header": [context],
        "subheader": [_filter_tabs(key)],
        "footer": footer,
        "location": page_location("桌游"),
        "_width": width,
    }
    page = make_page(
        route="/games",
        title="桌游大厅",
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


def _owner_member(room: dict[str, Any], *, is_self: bool = False) -> dict[str, Any]:
    owner = room.get("owner") if isinstance(room.get("owner"), dict) else {}
    user_id = as_text(owner.get("id")) or as_text(room.get("owner_id"))
    name = (
        as_text(owner.get("nickname")).strip()
        or as_text(owner.get("username")).strip()
        or _owner_name(room)
        or "房主"
    )
    user = dict(owner) if owner else {"id": user_id, "nickname": name}
    if not as_text(user.get("nickname")):
        user["nickname"] = name
    return {
        "user_id": user_id,
        "user": user,
        "seat": 1,
        "role": "owner",
        "is_self": bool(is_self),
    }


def _member_user_id(member: dict[str, Any]) -> str:
    user = member.get("user")
    user_id = as_text(member.get("user_id")) or as_text(member.get("id"))
    if not user_id and isinstance(user, dict):
        user_id = as_text(user.get("id"))
    return user_id


def _effective_members(
    room: dict[str, Any],
    members: list[dict[str, Any]],
    is_owner: bool,
) -> list[dict[str, Any]]:
    items = [dict(item or {}) for item in members]
    owner = room.get("owner") if isinstance(room.get("owner"), dict) else {}
    owner_id = as_text(room.get("owner_id")) or as_text(owner.get("id"))
    has_owner = any(
        _member_user_id(item) == owner_id for item in items
    ) if owner_id else bool(items)
    if not has_owner and (owner_id or owner or is_owner):
        items.insert(0, _owner_member(room, is_self=is_owner))
    return items


def _member_row(index: int, member: dict[str, Any], room: dict[str, Any]) -> str:
    user_id = _member_user_id(member)
    user = member.get("user") if isinstance(member.get("user"), dict) else {}
    key = as_text(user.get("short_id") or user.get("id"))
    name = _member_name(member)
    tags: list[str] = []
    if user_id and user_id == as_text(room.get("owner_id")):
        tags.append("房主")
    if member.get("is_self") is True:
        tags.append("我")
    line = f"{object_ref('用户', key, index)} {name}"
    seat = member.get("seat")
    if seat is not None:
        line += f" · 座位 {as_int(seat)}"
    if tags:
        line += f" [{'·'.join(tags)}]"
    if member.get("ready") is True:
        line += " · 已准备"
    return line


def build_game_room(
    room: dict[str, Any],
    members: list[dict[str, Any]],
    badges: dict[str, Any],
    width: int = 100,
    *,
    rev: int = 0,
    loading: bool = False,
    error: str | None = None,
) -> Page:
    """Build a board-game room text page (/games/<id>). Gameplay is a placeholder."""
    width = max(20, int(width))
    room = dict(room or {})
    member_list = [dict(item or {}) for item in (members or [])]
    if not room:
        room = {"id": "", "name": "桌游室"}

    name = _room_name(room)
    labels = _visibility_labels(room)
    owner = _owner_name(room)
    status_label = _status_label(room)
    is_owner = bool(room.get("is_owner"))
    # Web creators are joined automatically as owner.  Older/partial payloads
    # can omit is_member and the member rows; infer both from is_owner instead
    # of showing "0 人 / 你还没有加入".
    is_member = bool(room.get("is_member") or room.get("mine") or is_owner)
    member_list = _effective_members(room, member_list, is_owner)
    member_count = max(_member_count(room, member_list), len(member_list))
    can_view = room.get("can_view", True) is not False and room.get("forbidden") is not True
    room_id = as_text(room.get("id")) or "game"

    context = f"{name} · {status_label} · {member_count} 人"
    if owner:
        context += f" · 房主 {owner}"
    if labels:
        context += f" · {'/'.join(labels)}"

    subheader = [
        "桌游玩法后续上线，当前为房间框架占位",
        f"状态: {status_label} · {'你已在房间中' if is_member else '你还没有加入该房间'}",
    ]
    if as_text(room.get("group_name")):
        subheader.append(f"所属群: {as_text(room.get('group_name'))}")

    blocks: list[dict[str, Any]] = []
    if not can_view:
        blocks = [text_block("（无权查看该桌游室）")]
    else:
        blocks.append(text_block(f"成员 {len(member_list)} 人"))
        if member_list:
            for index, member in enumerate(member_list, start=1):
                blocks.append(text_block(_member_row(index, member, room)))
        else:
            blocks.append(text_block("还没有成员", indent="  "))
        blocks.append(text_block(""))
        blocks.append(text_block("玩法: 暂未开放（当前仅房间框架与成员管理）"))

    if not can_view:
        actions = ["b", "r"]
    elif is_owner:
        actions = [
            "g members", "g kick <用户id>", "g kick <用户id> --yes",
            "g transfer <用户id>", "g transfer <用户id> --yes",
            "g delete", "g delete --yes", "g leave", "g leave --yes", "b",
        ]
    elif is_member:
        actions = ["g leave", "g leave --yes", "b"]
    else:
        actions = ["g join", "b"]

    footer = [
        f"成员 {len(member_list)} 人 · r 刷新",
        "二次确认: g leave --yes 离开",
        "g kick <用户id> --yes 移出 · g transfer <用户id> --yes 转让 · g delete --yes 删除房间",
        NAV_HINT,
    ]
    data = {
        "room_id": room_id,
        "room": room,
        "members": member_list,
        "member_count": member_count,
        "is_member": is_member,
        "is_owner": is_owner,
        "can_view": can_view,
        "nav": GAMES_NAV,
        "header": [context],
        "subheader": subheader,
        "footer": footer,
        "location": page_location("桌游", f"「{name}」"),
        "_width": width,
    }
    page = make_page(
        route=f"/games/{room_id}",
        title=f"桌游室 · {name}",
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


__all__ = ["build_game_create", "build_game_room", "build_games_hub"]
