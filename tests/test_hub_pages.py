"""Hub page builder tests (voice / live / games) — dict fixtures, no network."""
from __future__ import annotations

from ayla_cli.pages.common import display_width
from ayla_cli.pages.games import build_game_create, build_game_room, build_games_hub
from ayla_cli.pages.live import (
    build_live_create,
    build_live_hub,
    build_live_room,
    build_live_studio,
)
from ayla_cli.pages.voice import (
    build_voice_create,
    build_voice_hub,
    build_voice_room,
    build_voice_studio,
)
from ayla_cli.render.text import render_page, render_repl_page

BADGES = {
    "private_unread": 3,
    "group_unread": 17,
    "mention_unread": 2,
    "friend_requests": 1,
    "group_invites": 2,
    "join_requests_pending": 1,
    "connection": "online",
    "clock": "14:22:03",
}

VOICE_ROOMS = [
    {
        "id": "v1",
        "name": "深夜电台",
        "owner_id": "u1",
        "owner_nickname": "小鹿",
        "member_count": 3,
        "visibility": "public",
        "mine": True,
    },
    {
        "id": "v2",
        "name": "猫猫休息室",
        "owner_id": "u3",
        "owner_nickname": "阿蓝",
        "member_count": 0,
        "visibility": "friends",
        "group_name": "猫猫教",
        "mine": False,
    },
    {
        "id": "v3",
        "name": "星海包厢",
        "owner_id": "u2",
        "owner_nickname": "阿狸",
        "member_count": 2,
        "visibility": "group",
        "group_name": "星海旅团",
        "allowed_group_names": ["星海旅团"],
        "mine": False,
        "owner_is_friend": True,
    },
]

VOICE_MEMBERS = [
    {
        "user_id": "u1",
        "joined_at": "2026-12-04T20:00:00+08:00",
        "user": {"id": "u1", "nickname": "小鹿"},
    },
    {
        "user_id": "u2",
        "joined_at": "2026-12-04T20:01:00+08:00",
        "user": {"id": "u2", "nickname": "阿蓝"},
        "is_self": True,
    },
]

VOICE_MESSAGES = [
    {
        "id": "vm1",
        "sender": {"user_id": "u1", "nickname": "小鹿"},
        "content": "晚上好",
        "media_id": None,
        "media": None,
        "created_at": "2026-12-04T20:02:00+08:00",
    },
    {
        "id": "vm2",
        "sender": {"user_id": "u2", "nickname": "阿蓝"},
        "content": "图片",
        "media_id": "media-voice-1",
        "media": {
            "media_id": "media-voice-1",
            "kind": "image",
            "mime_type": "image/png",
            "status": "ready",
        },
        "created_at": "2026-12-04T20:03:00+08:00",
    },
]

LIVE_ROOMS = [
    {
        "id": 1,
        "title": "周五夜聊",
        "status": "live",
        "owner_id": "u1",
        "owner_nickname": "小鹿",
        "viewer_count": 12,
        "visibility": "public",
        "is_owner": True,
        "description": "聊聊这周的新番",
        "started_at": "2026-12-04T20:00:00+08:00",
        "stream_key": "secret-live-key",
        "rtmp_url": "rtmp://push.example/live/secret-live-key",
        "hls_url": "https://cdn.example/live/1.m3u8",
    },
    {
        "id": 2,
        "title": "绘画过程",
        "status": "idle",
        "owner_id": "u2",
        "owner_nickname": "阿蓝",
        "visibility": "friends",
        "viewer_count": 0,
    },
    {
        "id": 3,
        "title": "星海歌会",
        "status": "ended",
        "owner_id": "u3",
        "owner_nickname": "阿狸",
        "visibility": "group",
        "group_name": "星海旅团",
        "viewer_count": None,
    },
]

LIVE_VIEWERS = {
    "channel_id": 1,
    "count": 2,
    "has_more": True,
    "viewers": [
        {"user_id": "u2", "nickname": "阿蓝"},
        {"user_id": "u3", "nickname": "阿狸"},
    ],
}

DANMAKU = [
    {
        "id": "d1",
        "sender": {"user_id": "u2", "nickname": "阿蓝"},
        "content": "来了来了",
        "created_at": "2026-12-04T20:03:00+08:00",
    },
    {
        "id": "d2",
        "sender": {"user_id": "u3", "nickname": "阿狸"},
        "content": "前排",
        "created_at": "2026-12-04T20:04:00+08:00",
    },
]

GAME_ROOMS = [
    {
        "id": 1,
        "name": "狼人杀",
        "owner": {"id": "u1", "nickname": "小鹿"},
        "owner_id": "u1",
        "status": "waiting",
        "member_count": 5,
        "visibility": "public",
        "is_owner": True,
        "is_member": True,
    },
    {
        "id": 2,
        "name": "剧本杀",
        "owner": {"id": "u2", "nickname": "阿蓝"},
        "owner_id": "u2",
        "status": "playing",
        "member_count": 4,
        "visibility": "friends",
        "is_owner": False,
        "is_member": False,
    },
    {
        "id": 3,
        "name": "星海棋局",
        "owner": {"id": "u3", "nickname": "阿狸"},
        "owner_id": "u3",
        "status": "waiting",
        "member_count": 2,
        "visibility": "group",
        "group_name": "星海旅团",
        "is_owner": False,
        "is_member": True,
    },
]

GAME_MEMBERS = [
    {"user_id": "u1", "seat": 1, "user": {"id": "u1", "nickname": "小鹿"}},
    {"user_id": "u2", "seat": 2, "user": {"id": "u2", "nickname": "阿蓝"}, "is_self": True},
]


def _assert_fits(page, width: int) -> None:
    rendered = render_page(page, width=width)
    assert "\x1b" not in rendered
    for line in rendered.splitlines():
        assert display_width(line) <= width, (width, line)
    assert "base64" not in rendered.lower()
    assert "data:image" not in rendered


def test_voice_hub_fields_filters_and_statistics() -> None:
    page = build_voice_hub(VOICE_ROOMS, BADGES, rev=4)
    assert page.rev == 4
    assert page.route == "/voice"
    assert page.title == "语音大厅"
    assert page.status.group_unread == 17
    assert page.data["total"] == 3
    assert page.data["total_members"] == 5
    text = page.text
    assert "=== screen 4 | 14:22:03 | /voice ===" in text
    assert "语音房间 · 3 房间在线 · 5 人在聊" in text
    assert "分类: [全部] · 公开 · 好友 · 有人 · 我的" in text
    assert "深夜电台" in text and "猫猫休息室" in text and "星海包厢" in text
    assert "h 主页" in text and "gr 群列表" in text
    assert "逐级叠加" not in text

    public_page = build_voice_hub(VOICE_ROOMS, BADGES, "public")
    assert public_page.data["total"] == 1
    assert "筛选 公开" in public_page.text
    assert "深夜电台" in public_page.text
    assert "猫猫休息室" not in public_page.text

    # Both the web key (occupied) and the plan alias (active) must work.
    occupied = build_voice_hub(VOICE_ROOMS, BADGES, "active")
    assert occupied.data["filter"] == "occupied"
    assert occupied.data["total"] == 2
    assert "猫猫休息室" not in occupied.text

    mine = build_voice_hub(VOICE_ROOMS, BADGES, "mine")
    assert mine.data["total"] == 1
    assert "深夜电台" in mine.text


def test_voice_hub_empty_and_error_states() -> None:
    empty = build_voice_hub([], BADGES)
    assert "还没有语音房" in empty.text
    assert "输入 v create" in empty.text

    filtered = build_voice_hub(VOICE_ROOMS, BADGES, "public")
    filtered_empty = build_voice_hub(
        [dict(VOICE_ROOMS[1])], BADGES, "public"
    )
    assert "这个分类还没有语音房" in filtered_empty.text
    assert "换个分类看看" in filtered_empty.text

    failing = build_voice_hub([], BADGES, loading=True, error="网络错误")
    rendered = render_page(failing, width=80)
    assert "正在加载…" in rendered
    assert "[错误] 网络错误" in rendered
    assert "可重试" in rendered


def test_voice_room_members_messages_and_actions() -> None:
    room = dict(VOICE_ROOMS[0], owner_id="u1", mine=True)
    page = build_voice_room(room, VOICE_MEMBERS, VOICE_MESSAGES, BADGES)
    assert page.route == "/voice/v1"
    assert page.title == "语音房 · 深夜电台"
    text = page.text
    assert "成员 2 人" in text
    assert "小鹿 [房主]" in text
    assert "阿蓝 [我]" in text
    assert "语音播放暂未开放" in text
    assert "不加入音频" in text
    assert "状态: 你已在房间中" in text
    assert "晚上好" in text
    assert "[[image:m1]]" in text
    assert page.media and page.media[0].media_id == "media-voice-1"
    assert "v leave" in page.actions
    assert "v text <内容>" in page.actions
    assert all(not action.startswith("/") for action in page.actions)

    rendered = render_page(page, width=100)
    assert "[图片 m1]" in rendered
    _assert_fits(page, 100)
    _assert_fits(page, 80)


def test_voice_member_labels_resolve_owner_and_injected_users() -> None:
    owner_id = "5c37ac9e-1111-2222-3333-444455556666"
    room = {
        "id": "v-join",
        "name": "CLI-E2E-VoiceJoin",
        "owner_id": owner_id,
        "owner_nickname": "爱莉希雅",
        "member_count": 3,
        "mine": True,
        "visibility": "public",
        "member_names": {"u2": "小鹿"},
        "members": [{"user_id": "u3", "user": {"nickname": "阿蓝"}}],
    }
    members = [
        {"user_id": owner_id},
        {"user_id": "u2"},
        {"user_id": "u3"},
    ]
    messages = [
        {
            "sender": {"user_id": owner_id},
            "content": "大家好",
            "created_at": "2026-12-04T20:00:00+08:00",
        }
    ]
    page = build_voice_room(room, members, messages, BADGES)
    text = page.text
    assert "爱莉希雅" in text
    assert "5c37ac" not in text
    assert "爱莉希雅 [房主]" in text
    assert "小鹿" in text
    assert "阿蓝" in text
    assert "大家好" in text
    _assert_fits(page, 80)
    _assert_fits(page, 100)

def test_voice_room_empty_not_joined_and_permission() -> None:
    not_joined = build_voice_room(
        {"id": "v9", "name": "空房", "owner_id": "u1"}, [], [], BADGES
    )
    assert "状态: 你不在房间中" in not_joined.text
    assert "当前还没有成员" in not_joined.text
    assert "还没有房内消息" in not_joined.text
    assert "v rejoin" in not_joined.actions

    forbidden = build_voice_room(
        {"id": "v10", "name": "私密房", "can_view": False}, [], [], BADGES
    )
    assert "无权查看该语音房" in forbidden.text
    assert forbidden.actions == ["b", "r"]


def test_live_hub_fields_filters_and_statistics() -> None:
    page = build_live_hub(LIVE_ROOMS, BADGES, rev=2)
    assert page.route == "/live"
    assert page.title == "直播大厅"
    assert page.rev == 2
    assert page.data["total"] == 3
    assert page.data["live_count"] == 1
    text = page.text
    assert "直播间 · 3 个 · 1 在播" in text
    assert "分类: [全部] · 在播 · 公开 · 好友 · 停播 · 我的" in text
    assert "周五夜聊" in text and "绘画过程" in text and "星海歌会" in text
    assert "12 人在看" in text
    assert "h 主页" in text

    live_only = build_live_hub(LIVE_ROOMS, BADGES, "live")
    assert live_only.data["total"] == 1
    assert "周五夜聊" in live_only.text
    assert "绘画过程" not in live_only.text

    offline = build_live_hub(LIVE_ROOMS, BADGES, "idle")  # plan alias for stop
    assert offline.data["filter"] == "offline"
    assert offline.data["total"] == 2
    assert "周五夜聊" not in offline.text

    mine = build_live_hub(LIVE_ROOMS, BADGES, "mine")
    assert mine.data["total"] == 1
    assert "周五夜聊" in mine.text


def test_live_hub_empty_and_error_states() -> None:
    empty = build_live_hub([], BADGES)
    assert "还没有直播间" in empty.text
    assert "输入 l create" in empty.text

    filtered_empty = build_live_hub(
        [dict(LIVE_ROOMS[1])], BADGES, "live"
    )
    assert "这个分类还没有直播间" in filtered_empty.text
    assert "换个分类看看" in filtered_empty.text

    failing = build_live_hub([], BADGES, loading=True, error="直播服务不可用")
    rendered = render_page(failing, width=80)
    assert "[错误] 直播服务不可用" in rendered


def test_live_room_status_viewers_danmaku_and_security() -> None:
    page = build_live_room(
        LIVE_ROOMS[0],
        {"status": "live", "source": "srs", "detail": None, "optimistic": "live"},
        LIVE_VIEWERS,
        DANMAKU,
        BADGES,
    )
    assert page.route == "/live/1"
    assert page.title == "直播间 · 周五夜聊"
    text = page.text
    assert "视频播放暂未开放" in text
    assert "不播放、不推流" in text
    assert "直播状态: 直播中" in text
    assert "应用状态: 直播中" in text
    assert "在看观众" in text
    assert "在看: 2 人" in text
    assert "在看名单: 阿蓝、阿狸" in text
    assert "介绍: 聊聊这周的新番" in text
    assert "来了来了" in text and "前排" in text
    assert page.data["viewer_count"] == 2
    assert "l danmaku <内容>" in page.actions
    assert all(not action.startswith("/") for action in page.actions)

    # I3: stream credentials/hosts never appear on an ordinary page, and
    # Page.data (which MCP serialises) must not carry them either.
    assert "secret-live-key" not in text
    assert "rtmp://" not in text
    assert "https://cdn.example" not in text
    data_text = str(page.data)
    assert "secret-live-key" not in data_text
    assert "rtmp://" not in data_text


def test_live_room_degraded_unknown_viewers_and_empty_danmaku() -> None:
    degraded = build_live_room(
        LIVE_ROOMS[0],
        {"status": "degraded", "source": "srs_unavailable", "detail": "SRS 连接失败"},
        None,
        [],
        BADGES,
    )
    text = degraded.text
    assert "服务不可用（SRS 不可用）" in text
    assert "SRS 连接失败" in text
    assert "在看人数暂时读不到" in text
    assert "还没有弹幕" in text

    fallback = build_live_room(LIVE_ROOMS[0], None, None, [], BADGES)
    assert "直播状态: 直播中" in fallback.text

    zero = build_live_room(
        LIVE_ROOMS[1],
        {"status": "idle"},
        {"channel_id": 2, "count": 0, "has_more": False, "viewers": []},
        [],
        BADGES,
    )
    assert "在看: 0 人（还没有人在看）" in zero.text

    forbidden = build_live_room(
        {"id": 9, "title": "私密直播", "can_view": False},
        None,
        None,
        [],
        BADGES,
    )
    assert "无权查看该直播间" in forbidden.text
    assert forbidden.actions == ["b", "r"]


def test_live_studio_lists_owned_rooms_without_stream_secrets() -> None:
    page = build_live_studio([dict(LIVE_ROOMS[0], is_owner=True)], BADGES)
    assert page.route == "/live/studio"
    assert page.title == "开播控制台"
    text = page.text
    assert "开播控制台 · 1 个直播间 · 1 在播" in text
    assert "周五夜聊" in text
    assert "推流信息已就绪" in text
    assert "推流密钥不在普通页面显示" in text
    assert "secret-live-key" not in text
    assert "rtmp://" not in text
    assert "secret-live-key" not in str(page.data)
    assert "rtmp://" not in str(page.data)
    assert "l addresses <id>" in page.actions
    assert all(not action.startswith("/") for action in page.actions)

    empty = build_live_studio([], BADGES)
    assert "暂无直播间" in empty.text
    assert "创建你的第一个直播间" in empty.text


def test_games_hub_fields_filters_and_statistics() -> None:
    page = build_games_hub(GAME_ROOMS, BADGES, rev=3)
    assert page.route == "/games"
    assert page.title == "桌游大厅"
    assert page.rev == 3
    assert page.data["total"] == 3
    assert page.data["waiting_count"] == 2
    assert page.data["playing_count"] == 1
    text = page.text
    assert "桌游室 · 3 个房间 · 2 等待中 · 1 对局中" in text
    assert "分类: [全部] · 公开 · 好友 · 我的 · 等待中 · 对局中" in text
    assert "狼人杀" in text and "剧本杀" in text and "星海棋局" in text
    assert "[等待中]" in text and "[对局中]" in text
    assert "h 主页" in text

    waiting = build_games_hub(GAME_ROOMS, BADGES, "waiting")
    assert waiting.data["total"] == 2
    assert "剧本杀" not in waiting.text

    playing = build_games_hub(GAME_ROOMS, BADGES, "playing")
    assert playing.data["total"] == 1
    assert "剧本杀" in playing.text

    mine = build_games_hub(GAME_ROOMS, BADGES, "mine")
    assert mine.data["total"] == 1
    assert "狼人杀" in mine.text


def test_games_hub_empty_and_error_states() -> None:
    empty = build_games_hub([], BADGES)
    assert "还没有桌游室" in empty.text
    assert "输入 g create" in empty.text

    filtered_empty = build_games_hub([dict(GAME_ROOMS[0])], BADGES, "playing")
    assert "这个分类还没有桌游室" in filtered_empty.text

    failing = build_games_hub([], BADGES, loading=True, error="房间加载失败")
    assert "[错误] 房间加载失败" in render_page(failing, width=80)


def test_game_room_members_commands_and_permission() -> None:
    room = dict(GAME_ROOMS[0], is_member=True, is_owner=True)
    page = build_game_room(room, GAME_MEMBERS, BADGES)
    assert page.route == "/games/1"
    assert page.title == "桌游室 · 狼人杀"
    text = page.text
    assert "桌游玩法后续上线" in text
    assert "成员 2 人" in text
    assert "小鹿 · 座位 1 [房主]" in text
    assert "阿蓝 · 座位 2 [我]" in text
    assert "g kick <用户id>" in page.actions
    assert "g transfer <用户id>" in page.actions
    assert "g delete" in page.actions
    assert all(not action.startswith("/") for action in page.actions)

    member_only = build_game_room(
        dict(GAME_ROOMS[2], is_member=True, is_owner=False), [], BADGES
    )
    assert "g leave" in member_only.actions
    # The owner is always a member; an empty payload still shows 房主.
    assert "阿狸" in member_only.text
    assert "房主" in member_only.text

    truly_empty = build_game_room(
        {"id": "gm-empty", "name": "空房", "is_member": False}, [], BADGES
    )
    assert "还没有成员" in truly_empty.text

    outsider = build_game_room(
        dict(GAME_ROOMS[1], is_member=False, is_owner=False), [], BADGES
    )
    assert "你还没有加入该房间" in outsider.text
    assert "g join" in outsider.actions

    forbidden = build_game_room(
        {"id": 9, "name": "私密房间", "can_view": False}, [], BADGES
    )
    assert "无权查看该桌游室" in forbidden.text
    assert forbidden.actions == ["b", "r"]


def test_voice_studio_lists_my_rooms_and_empty_state() -> None:
    page = build_voice_studio([dict(VOICE_ROOMS[0], mine=True)], BADGES)
    assert page.route == "/voice/studio"
    assert page.title == "语音 · 我的房间"
    assert "我的语音房 · 1 个 · 3 人在聊" in page.text
    assert "深夜电台" in page.text
    assert "仅显示你创建的语音房" in page.text
    assert "v create" in page.actions
    assert "v open <id>" in page.actions
    assert "v delete <id>" in page.actions
    assert all(not action.startswith("/") for action in page.actions)
    _assert_fits(page, 100)
    _assert_fits(page, 80)

    empty = build_voice_studio([], BADGES)
    assert "你还没有创建语音房" in empty.text
    assert "输入 v create" in empty.text

    # The hub's own "mine" filter stays on /voice; the studio is a distinct
    # builder/route used by `v studio`.
    mine_hub = build_voice_hub(VOICE_ROOMS, BADGES, "mine")
    assert mine_hub.route == "/voice"
    assert mine_hub.data["filter"] == "mine"

    failed = build_voice_studio([], BADGES, error="我的语音房加载失败")
    rendered = render_page(failed, width=80)
    assert "[错误] 我的语音房加载失败" in rendered
    assert "可重试" in rendered

def test_create_pages_expose_real_fields_and_short_actions() -> None:
    voice = build_voice_create(
        {
            "name": "深夜电台",
            "visibility": "friends",
            "allowed_group_names": ["星海旅团"],
        },
        BADGES,
    )
    assert voice.route == "/voice/create"
    assert voice.title == "新建语音房"
    assert "名称（必填）: 深夜电台" in voice.text
    assert "可见范围: 好友" in voice.text
    assert "可见群: 星海旅团" in voice.text
    assert "提交: v create --name <名称> --visibility public|friends|group" in voice.text
    assert "v create" in voice.actions
    assert "v create --name <名称>" in voice.actions

    empty_voice = build_voice_create({}, BADGES)
    assert "名称（必填）: （未填写）" in empty_voice.text
    assert "可见群: （未选择" in empty_voice.text

    live = build_live_create(
        {"title": "周五夜聊", "description": "聊聊新番", "visibility": "public"},
        BADGES,
    )
    assert live.route == "/live/create"
    assert live.title == "创建直播间"
    assert "标题（必填）: 周五夜聊" in live.text
    assert "介绍（可选）: 聊聊新番" in live.text
    assert "封面（可选）: 未设置" in live.text
    assert "提交: l create <标题>" in live.text
    assert "l create" in live.actions

    game = build_game_create(
        {"name": "狼人杀", "visibility": "group", "group_ids": ["g1"]},
        BADGES,
    )
    assert game.route == "/games/create"
    assert game.title == "创建桌游室"
    assert "房间名（必填）: 狼人杀" in game.text
    assert "可见范围: 群可见" in game.text
    assert "可见群: g1" in game.text
    assert "提交: g create --name <名称> --visibility public|friends|group" in game.text
    assert "g create" in game.actions
    assert "g create --name <名称>" in game.actions

    group_voice = build_voice_create(
        {"name": "群聊房", "visibility": "group"}, BADGES
    )
    assert "群可见必填，当前缺失" in group_voice.text
    assert "可见范围=群可见时必须填写 --group" in group_voice.text
    group_game = build_game_create(
        {"name": "群桌游", "visibility": "group"}, BADGES
    )
    assert "群可见必填，当前缺失" in group_game.text
    assert "可见范围=群可见时必须填写 --group" in group_game.text

    for page in (voice, empty_voice, live, game, group_voice, group_game):
        for action in page.actions:
            assert not action.startswith("/"), action
            assert "  " not in action, action
        _assert_fits(page, 100)
        _assert_fits(page, 80)

    failed = build_voice_create({}, BADGES, error="频道名称不能为空")
    assert "[错误] 频道名称不能为空" in render_page(failed, width=80)

def test_game_creator_is_joined_even_with_empty_members() -> None:
    room = {
        "id": "gm9",
        "name": "新桌游室",
        "status": "waiting",
        "owner": {"id": "u1", "nickname": "小鹿"},
        "owner_id": "u1",
        "is_owner": True,
        "member_count": 0,
    }
    page = build_game_room(room, [], BADGES)
    assert "你已在房间中" in page.text
    assert "成员 1 人" in page.text
    assert "小鹿" in page.text
    assert "房主" in page.text
    assert page.data["member_count"] == 1
    assert page.data["is_member"] is True
    assert len(page.data["members"]) == 1
    assert "g join" not in page.actions
    assert "g delete" in page.actions
    _assert_fits(page, 80)
    _assert_fits(page, 100)

    bare_owner = build_game_room(
        {"id": "gm10", "name": "无资料房", "is_owner": True}, [], BADGES
    )
    assert "成员 1 人" in bare_owner.text
    assert "房主" in bare_owner.text
    assert bare_owner.data["is_member"] is True

def test_action_sets_are_role_and_context_aware() -> None:
    voice_room = {
        "id": "v1",
        "name": "深夜电台",
        "owner_id": "u1",
        "owner_nickname": "小鹿",
        "member_count": 2,
        "mine": True,
        "visibility": "public",
    }
    voice_members = [
        {"user_id": "u1", "user": {"id": "u1", "nickname": "小鹿"}},
        {"user_id": "u2", "user": {"id": "u2", "nickname": "阿蓝"}},
    ]

    non_owner = build_voice_room(voice_room, voice_members, [], BADGES)
    assert "v leave" in non_owner.actions
    for action in ("v kick <用户id>", "v transfer <用户id>", "v delete"):
        assert action not in non_owner.actions, action

    owner = build_voice_room(dict(voice_room, is_owner=True), voice_members, [], BADGES)
    for action in ("v kick <用户id>", "v transfer <用户id>", "v delete"):
        assert action in owner.actions, action

    owner_by_id = build_voice_room(
        dict(voice_room, current_user_id="u1"), voice_members, [], BADGES
    )
    assert "v delete" in owner_by_id.actions

    non_owner_by_id = build_voice_room(
        dict(voice_room, current_user_id="u2"), voice_members, [], BADGES
    )
    assert "v delete" not in non_owner_by_id.actions

    not_joined = build_voice_room(dict(voice_room, mine=False), voice_members, [], BADGES)
    assert "v rejoin" in not_joined.actions
    assert "v leave" not in not_joined.actions
    assert "v delete" not in not_joined.actions

    voice_hub = build_voice_hub(VOICE_ROOMS, BADGES)
    assert "v members" not in voice_hub.actions

    live_hub = build_live_hub(LIVE_ROOMS, BADGES)
    for action in (
        "l status",
        "l viewers",
        "l danmaku",
        "l start",
        "l stop",
        "l edit",
        "l delete",
        "l addresses",
        "l next",
        "l prev",
    ):
        assert all(not item.startswith(action) for item in live_hub.actions), action

    games_hub = build_games_hub(GAME_ROOMS, BADGES)
    assert "g members" not in games_hub.actions

    owner_room = build_game_room(
        dict(GAME_ROOMS[0], is_owner=True, is_member=True), GAME_MEMBERS, BADGES
    )
    for action in ("g members", "g kick <用户id>", "g transfer <用户id>", "g delete", "g leave"):
        assert action in owner_room.actions, action
    assert "g join" not in owner_room.actions

    member_room = build_game_room(
        dict(GAME_ROOMS[2], is_owner=False, is_member=True), [], BADGES
    )
    assert "g leave" in member_room.actions
    assert "g join" not in member_room.actions
    for action in ("g members", "g kick <用户id>", "g transfer <用户id>", "g delete"):
        assert action not in member_room.actions, action

    outsider_room = build_game_room(
        dict(GAME_ROOMS[1], is_owner=False, is_member=False), [], BADGES
    )
    assert "g join" in outsider_room.actions
    for action in ("g members", "g leave", "g kick <用户id>", "g transfer <用户id>", "g delete"):
        assert action not in outsider_room.actions, action

def test_all_hub_pages_fit_width_and_use_bare_actions() -> None:
    voice_hub = build_voice_hub(VOICE_ROOMS, BADGES)
    voice_create = build_voice_create({}, BADGES)
    voice_studio = build_voice_studio([VOICE_ROOMS[0]], BADGES)
    voice_room = build_voice_room(VOICE_ROOMS[0], VOICE_MEMBERS, VOICE_MESSAGES, BADGES)
    live_hub = build_live_hub(LIVE_ROOMS, BADGES)
    live_create = build_live_create({}, BADGES)
    live_room = build_live_room(LIVE_ROOMS[0], {"status": "live"}, LIVE_VIEWERS, DANMAKU, BADGES)
    studio = build_live_studio([LIVE_ROOMS[0]], BADGES)
    games_hub = build_games_hub(GAME_ROOMS, BADGES)
    game_create = build_game_create({}, BADGES)
    game_room = build_game_room(GAME_ROOMS[0], GAME_MEMBERS, BADGES)

    pages = [
        voice_hub,
        voice_create,
        voice_studio,
        voice_room,
        live_hub,
        live_create,
        live_room,
        studio,
        games_hub,
        game_create,
        game_room,
    ]
    for page in pages:
        for action in page.actions:
            assert not action.startswith("/"), action
            assert "  " not in action, action
            if page.data.get("view") not in ("voice_create", "game_create"):
                # Destructive commands surface a second-confirm variant;
                # other actions stay bare command words.
                assert "--" not in action or action.endswith(" --yes"), action
            assert len(action) <= 24, action
        _assert_fits(page, 100)
        _assert_fits(page, 80)

    # Navigation hint lives in the page; the REPL renderer owns exactly one
    # layering sentence (builders must not duplicate it in page.text).
    for page in pages:
        assert "h 主页" in page.text
        assert "fav 收藏" in page.text
        assert "逐级叠加" not in page.text
        assert render_repl_page(page).count("逐级叠加") == 1
