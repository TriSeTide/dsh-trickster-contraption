"""Group scene text pages for the wide-screen CLI experience.

The web group route is a persistent shell: a group name plus six scenes
(聊天 / 语音 / 直播 / 帖子 / 桌游 / 群资料).  The CLI keeps the same shell as a
text tab strip and renders each scene as a plain text page.  Media is metadata
only: the CLI never joins voice, plays live video or streams anything.
"""
from __future__ import annotations

from datetime import datetime
from typing import Any, Iterable

from .. import config
from ..models import Page
from ..render.text import compose_page_text
from .chat import (
    GROUP_SCENE_LABELS,
    GROUP_SCENE_ORDER,
    NAV,
    build_group_chat,
    group_navigation_hints,
)
from .common import (
    as_int,
    as_text,
    conversation_title,
    format_clock,
    make_page,
    object_ref,
    page_location,
    page_status,
    text_block,
    truncate_display,
    user_display_name,
)

GROUP_SCENES = set(GROUP_SCENE_ORDER)

_ROLE_LABELS = {"owner": "群主", "admin": "管理员", "member": "成员"}
_LIVE_LABELS = {"live": "直播中", "idle": "未开播", "ended": "已结束"}
_GAME_LABELS = {"waiting": "等待中", "playing": "对局中", "ended": "已结束"}


def _normalize_scene(scene: Any) -> str:
    value = as_text(scene).strip().lower() or "chat"
    if value in ("group", "conversation"):
        value = "chat"
    return value if value in GROUP_SCENES else "chat"


def _payload_dict(payload: Any, scene: str) -> dict[str, Any]:
    if isinstance(payload, dict):
        return dict(payload)
    if isinstance(payload, list):
        if scene in ("voice", "live", "games"):
            return {"rooms": list(payload)}
        if scene == "posts":
            return {"posts": list(payload)}
    return {}


def _as_rows(value: Any) -> list[dict[str, Any]]:
    if isinstance(value, dict):
        for key in ("results", "items", "data", "rows", "list"):
            nested = value.get(key)
            if isinstance(nested, list):
                return [dict(item or {}) for item in nested if isinstance(item, dict)]
        return []
    if isinstance(value, list):
        return [dict(item or {}) for item in value if isinstance(item, dict)]
    return []


def _format_day(value: Any) -> str:
    raw = as_text(value)
    if not raw:
        return "—"
    try:
        return datetime.fromisoformat(raw.replace("Z", "+00:00")).strftime("%Y-%m-%d")
    except ValueError:
        return raw[:10] if len(raw) >= 10 else raw


def _permission_denied(payload: dict[str, Any], conv: dict[str, Any]) -> bool:
    if payload.get("permission") in ("denied", "forbidden", "none"):
        return True
    if payload.get("forbidden") is True or payload.get("permission_denied") is True:
        return True
    if payload.get("is_member") is False:
        return True
    if "my_role" in conv and conv.get("my_role") in (None, ""):
        return True
    return False


def _owner_name(room: dict[str, Any]) -> str:
    owner = room.get("owner")
    if isinstance(owner, dict):
        name = user_display_name(owner, "")
        if name:
            return name
    return (
        as_text(room.get("owner_nickname")).strip()
        or as_text(room.get("owner_name")).strip()
        or "未知"
    )


def _author_name(item: dict[str, Any]) -> str:
    author = item.get("author")
    if isinstance(author, dict):
        name = user_display_name(author, "")
        if name:
            return name
    return as_text(item.get("author_name")).strip() or "未知作者"


def _group_owner_label(conv: dict[str, Any], members: list[dict[str, Any]]) -> str:
    """Resolve the human owner name instead of showing a raw UUID."""
    owner = conv.get("owner")
    if isinstance(owner, dict):
        name = user_display_name(owner, "")
        if name:
            return name
    owner_id = as_text(conv.get("owner_id")).strip()
    for member in members or []:
        user = member.get("user") if isinstance(member, dict) else member
        user = user if isinstance(user, dict) else {}
        role = as_text((member or {}).get("role")) if isinstance(member, dict) else ""
        if role == "owner" or (owner_id and as_text(user.get("id")) == owner_id):
            name = user_display_name(user, "")
            if name:
                return name
    for key in ("owner_nickname", "owner_name"):
        name = as_text(conv.get(key)).strip()
        if name:
            return name
    return owner_id or "—"


def _meta_line(parts: Iterable[Any]) -> str:
    cleaned = [as_text(part).strip() for part in parts if as_text(part).strip()]
    return " · ".join(cleaned)


def _voice_row(index: int, room: dict[str, Any], width: int) -> str:
    name = as_text(room.get("name")) or "未命名语音房"
    key = as_text(room.get("id"))
    count = as_int(room.get("member_count"))
    mine = " · 我在" if room.get("mine") else ""
    visibility = {"public": "公开", "friends": "好友", "group": "群内"}.get(
        as_text(room.get("visibility")), ""
    )
    line = f"{object_ref('语音房', key, index)} {name}{mine}   {_meta_line([f'{count} 人', '房主 ' + _owner_name(room), visibility])}"
    return truncate_display(line, max(20, width))


def _live_row(index: int, room: dict[str, Any], width: int) -> str:
    title = as_text(room.get("title")) or "未命名直播间"
    key = as_text(room.get("id"))
    status = _LIVE_LABELS.get(as_text(room.get("status")), as_text(room.get("status")) or "未知")
    viewer = room.get("viewer_count")
    bits = [status, "主播 " + _owner_name(room)]
    if viewer is not None:
        bits.append(f"观看 {as_int(viewer)}")
    if room.get("started_at"):
        bits.append("开播 " + format_clock(room.get("started_at")))
    line = f"{object_ref('直播', key, index)} {title}   {_meta_line(bits)}"
    return truncate_display(line, max(20, width))


def _post_row(index: int, post: dict[str, Any], width: int) -> str:
    dot = "○" if post.get("is_viewed") else "●"
    key = as_text(post.get("id"))
    title = as_text(post.get("title")).strip()
    body = as_text(post.get("body")).strip().replace("\n", " ")
    label = title or body or "（无标题）"
    bits = [
        _author_name(post),
        f"评论 {as_int(post.get('comment_count'))}",
        f"浏览 {as_int(post.get('view_count'))}",
        format_clock(post.get("created_at")),
    ]
    line = f"{object_ref('帖子', key, index)} {dot} {label}   {_meta_line(bits)}"
    return truncate_display(line, max(20, width))


def _game_row(index: int, room: dict[str, Any], width: int) -> str:
    name = as_text(room.get("name")) or "未命名桌游室"
    key = as_text(room.get("id"))
    status = _GAME_LABELS.get(as_text(room.get("status")), as_text(room.get("status")) or "未知")
    bits = [
        status,
        "房主 " + _owner_name(room),
        f"{as_int(room.get('member_count'))} 人",
        as_text(room.get("game_type")) or "boardgame",
    ]
    line = f"{object_ref('桌游房', key, index)} {name}   {_meta_line(bits)}"
    return truncate_display(line, max(20, width))


def _scene_shell(
    conv: dict[str, Any],
    scene: str,
    badges: dict[str, Any],
    *,
    width: int,
    subheader: list[str],
    blocks: list[dict[str, Any]],
    footer: list[str],
    actions: list[str],
    title: str,
    extra_data: dict[str, Any] | None = None,
    rev: int = 0,
    loading: bool = False,
    error: str | None = None,
) -> Page:
    conv = dict(conv or {})
    conv_id = as_text(conv.get("id")) or "group"
    group_title = conversation_title(conv, "群聊")
    label = GROUP_SCENE_LABELS.get(scene, scene)
    # Renderer owns the tab strip via data["tabs"]; header stays group identity.
    common_header = [conversation_title(conv, "群聊")]
    data = {
        "conversation_id": conv_id,
        "type": "group",
        "title": group_title,
        "scene": scene,
        "active_scene": scene,
        "tabs": [
            {"key": key, "label": GROUP_SCENE_LABELS[key], "active": key == scene}
            for key in GROUP_SCENE_ORDER
        ],
        "conv": conv,
        "group_hints": True,
        "member": not _permission_denied({}, conv),
        "nav": NAV,
        "header": common_header + group_navigation_hints(),
        "subheader": list(subheader),
        "footer": list(footer),
        "location": page_location("主页", f"群「{group_title}」", label),
        "_width": width,
    }
    if extra_data:
        data.update(extra_data)
    page = make_page(
        route=f"/group/{conv_id}/{scene}",
        title=title,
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


def _denied_page(
    conv: dict[str, Any],
    scene: str,
    badges: dict[str, Any],
    *,
    width: int,
    label: str,
    message: str,
    rev: int,
    loading: bool,
    error: str | None,
) -> Page:
    return _scene_shell(
        conv,
        scene,
        badges,
        width=width,
        subheader=[f"{label} · 无访问权限"],
        blocks=[text_block(message)],
        footer=["你没有该群的访问权限。"],
        actions=["gr 群列表", "r 刷新", "b 返回", "? 帮助"],
        title=f"{label} · {conversation_title(conv, '群聊')}",
        extra_data={"permission": "denied"},
        rev=rev,
        loading=loading,
        error=error,
    )


def _voice_scene(
    conv: dict[str, Any],
    payload: dict[str, Any],
    badges: dict[str, Any],
    *,
    width: int,
    rev: int,
    loading: bool,
    error: str | None,
) -> Page:
    if _permission_denied(payload, conv):
        return _denied_page(
            conv, "voice", badges, width=width, label="语音",
            message="（你没有权限查看该群语音房）", rev=rev, loading=loading, error=error,
        )
    rooms = _as_rows(payload.get("rooms") or payload.get("voice_rooms"))
    blocks = [text_block("选择一个房间加入，或创建新的群内语音房。")]
    if rooms:
        blocks.append(text_block(""))
        for index, room in enumerate(rooms, start=1):
            blocks.append(text_block(_voice_row(index, room, width)))
        footer = [f"已显示 {len(rooms)} 个语音房 · v open <id> 进入 · v create 创建"]
    else:
        blocks = [text_block("群内还没有语音房"), text_block("建一个群内语音房，一起连麦", indent="  ")]
        footer = ["还没有语音房 · v create 创建"]
    actions = [
        "v open <id>", "v create", "v members", "v leave", "b 返回",
    ]
    return _scene_shell(
        conv, "voice", badges, width=width,
        subheader=[f"语音 · 群内语音房（{len(rooms)}）"],
        blocks=blocks, footer=footer, actions=actions,
        title=f"语音 · {conversation_title(conv, '群聊')}",
        extra_data={"rooms": rooms, "room_count": len(rooms)},
        rev=rev, loading=loading, error=error,
    )


def _live_scene(
    conv: dict[str, Any],
    payload: dict[str, Any],
    badges: dict[str, Any],
    *,
    width: int,
    rev: int,
    loading: bool,
    error: str | None,
) -> Page:
    if _permission_denied(payload, conv):
        return _denied_page(
            conv, "live", badges, width=width, label="直播",
            message="（你没有权限查看该群直播）", rev=rev, loading=loading, error=error,
        )
    rooms = _as_rows(payload.get("rooms") or payload.get("live_rooms"))
    blocks = [text_block("群内直播仅显示本群可见的直播间，不播放视频。")]
    if rooms:
        blocks.append(text_block(""))
        for index, room in enumerate(rooms, start=1):
            blocks.append(text_block(_live_row(index, room, width)))
        footer = [f"已显示 {len(rooms)} 个直播间 · l open <id> 查看状态 · l create 开播"]
    else:
        blocks = [text_block("群内还没有直播"), text_block("发起本群的第一场直播吧", indent="  ")]
        footer = ["还没有直播 · l create 创建群内直播"]
    actions = [
        "l open <id>", "l status", "l viewers", "l create", "b 返回",
    ]
    return _scene_shell(
        conv, "live", badges, width=width,
        subheader=[f"直播 · 群内直播（{len(rooms)}）"],
        blocks=blocks, footer=footer, actions=actions,
        title=f"直播 · {conversation_title(conv, '群聊')}",
        extra_data={"rooms": rooms, "room_count": len(rooms)},
        rev=rev, loading=loading, error=error,
    )


def _posts_scene(
    conv: dict[str, Any],
    payload: dict[str, Any],
    badges: dict[str, Any],
    *,
    width: int,
    rev: int,
    loading: bool,
    error: str | None,
) -> Page:
    if _permission_denied(payload, conv):
        return _denied_page(
            conv, "posts", badges, width=width, label="帖子",
            message="（你不是该群成员，无法查看群帖子）", rev=rev, loading=loading, error=error,
        )
    posts = _as_rows(payload.get("posts") or payload.get("items"))
    unread = sum(1 for post in posts if not post.get("is_viewed"))
    blocks = [text_block("群内帖子：查看、评论、点赞，都按文本展示。")]
    if posts:
        blocks.append(text_block(""))
        for index, post in enumerate(posts, start=1):
            blocks.append(text_block(_post_row(index, post, width)))
        footer = [f"已显示 {len(posts)} 篇帖子 · 未读 {unread} · p open <id> 查看详情"]
    else:
        blocks = [text_block("群内还没有帖子"), text_block("还没有人发帖，来发第一帖吧", indent="  ")]
        footer = ["还没有帖子 · p create 发帖"]
    actions = [
        "p open <id>", "p create", "p mine", "b 返回",
    ]
    return _scene_shell(
        conv, "posts", badges, width=width,
        subheader=[f"帖子 · 群内帖子（{len(posts)}）"],
        blocks=blocks, footer=footer, actions=actions,
        title=f"帖子 · {conversation_title(conv, '群聊')}",
        extra_data={"posts": posts, "post_count": len(posts), "post_unread": unread},
        rev=rev, loading=loading, error=error,
    )


def _games_scene(
    conv: dict[str, Any],
    payload: dict[str, Any],
    badges: dict[str, Any],
    *,
    width: int,
    rev: int,
    loading: bool,
    error: str | None,
) -> Page:
    if _permission_denied(payload, conv):
        return _denied_page(
            conv, "games", badges, width=width, label="桌游",
            message="（你没有权限查看该群桌游室）", rev=rev, loading=loading, error=error,
        )
    rooms = _as_rows(payload.get("rooms") or payload.get("game_rooms"))
    blocks = [text_block("选择一个房间加入，或创建新的群内桌游室。玩法为占位，暂不开始对局。")]
    if rooms:
        blocks.append(text_block(""))
        for index, room in enumerate(rooms, start=1):
            blocks.append(text_block(_game_row(index, room, width)))
        footer = [f"已显示 {len(rooms)} 个桌游室 · g open <id> 进入 · g create 创建"]
    else:
        blocks = [text_block("群内还没有桌游室"), text_block("建一个群内桌游室吧", indent="  ")]
        footer = ["还没有桌游室 · g create 创建"]
    actions = [
        "g open <id>", "g create", "g leave", "b 返回",
    ]
    return _scene_shell(
        conv, "games", badges, width=width,
        subheader=[f"桌游 · 群内桌游（{len(rooms)}）"],
        blocks=blocks, footer=footer, actions=actions,
        title=f"桌游 · {conversation_title(conv, '群聊')}",
        extra_data={"rooms": rooms, "room_count": len(rooms)},
        rev=rev, loading=loading, error=error,
    )


def _member_rows(members: list[dict[str, Any]], width: int) -> list[dict[str, Any]]:
    blocks: list[dict[str, Any]] = []
    for index, member in enumerate(members, start=1):
        user = member.get("user") if isinstance(member, dict) else None
        user = user if isinstance(user, dict) else member
        name = user_display_name(user, "未知成员")
        role = _ROLE_LABELS.get(as_text((member or {}).get("role")), "成员")
        online = "在线" if (user or {}).get("online") else "离线"
        key = as_text(user.get("short_id") or user.get("id"))
        line = f"{object_ref('用户', key, index)} {name} · {role} · {online}"
        blocks.append(text_block(truncate_display(line, max(20, width))))
    return blocks


def _info_scene(
    conv: dict[str, Any],
    payload: dict[str, Any],
    badges: dict[str, Any],
    *,
    width: int,
    rev: int,
    loading: bool,
    error: str | None,
) -> Page:
    merged = dict(conv or {})
    inner = payload.get("conv")
    if isinstance(inner, dict):
        merged.update(inner)
    if _permission_denied(payload, merged):
        return _denied_page(
            merged, "info", badges, width=width, label="群资料",
            message="（你还不是该群成员，无法查看群资料）", rev=rev, loading=loading, error=error,
        )
    members = _as_rows(payload.get("members") or merged.get("members"))
    subgroups = _as_rows(payload.get("subgroups") or merged.get("subgroups"))
    title = conversation_title(merged, "群聊")
    role = _ROLE_LABELS.get(as_text(merged.get("my_role")), "成员")
    join_policy = {"public": "公开加入", "application": "申请加入"}.get(
        as_text(merged.get("join_policy")), "—"
    )
    member_count = as_int(merged.get("member_count"), len(members))
    conv_id = as_text(merged.get("id") or merged.get("conversation_id")).strip() or "—"
    owner_label = _group_owner_label(merged, members)
    blocks: list[dict[str, Any]] = [
        text_block(f"群名：{title}"),
        text_block(f"群 ID：{conv_id}"),
        text_block(f"群公告：{as_text(payload.get('announcement') or merged.get('announcement')).strip() or '暂无简介'}"),
        text_block(f"创建于：{_format_day(merged.get('created_at'))}"),
        text_block(f"成员：{member_count} · 子群：{len(subgroups) if subgroups else as_int(merged.get('subgroup_count'))}"),
        text_block(f"我的身份：{role} · 加入方式：{join_policy}"),
    ]
    if owner_label:
        blocks.append(text_block(f"群主：{owner_label}"))
    if subgroups:
        blocks.append(text_block(""))
        blocks.append(text_block("子群"))
        for index, subgroup in enumerate(subgroups, start=1):
            name = as_text(subgroup.get("name")) or "未命名子群"
            flags: list[str] = []
            if subgroup.get("is_default") and "默认组" not in name:
                flags.append("默认组")
            if subgroup.get("muted"):
                flags.append("禁言")
            key = as_text(subgroup.get("id"))
            blocks.append(text_block(truncate_display(f"{object_ref('子群', key, index)} {name}   {' · '.join(flags)}".rstrip(), max(20, width))))
    blocks.append(text_block(""))
    blocks.append(text_block(f"成员（{member_count}）"))
    if members:
        blocks.extend(_member_rows(members, width))
    elif member_count:
        # Member count came from the conversation metadata; the directory page
        # simply could not return names.  Do not claim the whole page failed.
        blocks.append(text_block(f"成员名单暂不可用（共 {member_count} 人）"))
    else:
        blocks.append(text_block("暂无成员"))
    role_key = as_text(merged.get("my_role")).strip().lower()
    blocks.append(text_block(""))
    blocks.append(text_block("退出群：gr leave（需二次确认，确认后 gr leave --yes）"))
    if role_key in ("owner", "admin"):
        blocks.append(text_block("成员管理：gr kick <用户id> · gr role <用户id> <角色>（需二次确认）"))
    if role_key == "owner":
        blocks.append(text_block("群主操作：gr transfer <用户id> · gr dissolve <群id>（需二次确认）"))
    footer = [
        f"成员 {member_count} · 子群 {len(subgroups)} · 群公告与设置只读",
        "本人身份只显示可用操作；不可用命令不应出现在动作行",
    ]
    actions = ["gr open <群id> chat"]
    if role_key in ("owner", "admin"):
        actions.extend(["gr kick <用户id> --yes", "gr role <用户id> <角色>"])
    if role_key == "owner":
        actions.extend(["gr transfer <用户id> --yes", "gr dissolve <群id> --yes"])
    actions.extend(["gr leave --yes", "r 刷新", "b 返回"])
    return _scene_shell(
        merged, "info", badges, width=width,
        subheader=[f"群资料 · {title}"],
        blocks=blocks, footer=footer, actions=actions,
        title=f"群资料 · {title}",
        extra_data={
            "members": members,
            "subgroups": subgroups,
            "member_count": member_count,
            "my_role": merged.get("my_role"),
            "join_policy": merged.get("join_policy"),
        },
        rev=rev, loading=loading, error=error,
    )


def build_group_scene(
    conv: dict[str, Any],
    scene: str,
    payload: dict[str, Any] | list[dict[str, Any]] | None,
    badges: dict[str, Any],
    *,
    rev: int = 0,
    width: int | None = None,
    loading: bool = False,
    error: str | None = None,
) -> Page:
    """Build one group shell scene.

    Parameters
    ----------
    conv:
        ConversationSummary/ConversationDetail shaped group dict.
    scene:
        chat | voice | live | posts | games | info (unknown falls back to chat).
    payload:
        Scene data.  Runtime contract:
        chat -> {"messages", "subgroups", "subgroup_id"}; voice/live/games ->
        {"rooms"}; posts -> {"posts"}; info -> {"conv", "members"}.
    badges:
        GET /me/badges/ payload.
    """
    width = max(20, int(width or config.DEFAULT_WIDTH))
    conv = dict(conv or {})
    scene = _normalize_scene(scene)
    data = _payload_dict(payload, scene)
    payload_error = as_text(data.get("error")).strip() or None
    error = error or payload_error

    if scene == "chat":
        messages = data.get("messages")
        if messages is None:
            messages = conv.get("messages") or []
        subgroups = data.get("subgroups")
        if subgroups is None:
            subgroups = conv.get("subgroups") or []
        subgroup_id = data.get("subgroup_id")
        if subgroup_id is not None:
            conv = dict(conv)
            conv["active_subgroup_id"] = subgroup_id
            conv.setdefault("subgroup_id", subgroup_id)
        page = build_group_chat(
            conv, list(messages or []), list(subgroups or []), badges,
            rev=rev, width=width, loading=loading, error=error,
        )
        page.data = dict(page.data or {})
        page.data.update({"scene": "chat", "active_scene": "chat", "view": "group"})
        return page

    builder = {
        "voice": _voice_scene,
        "live": _live_scene,
        "posts": _posts_scene,
        "games": _games_scene,
        "info": _info_scene,
    }[scene]
    return builder(
        conv, data, badges,
        width=width, rev=rev, loading=loading, error=error,
    )


__all__ = [
    "GROUP_SCENES",
    "build_group_scene",
    "group_tab_hint",
    "group_tabs_line",
]
