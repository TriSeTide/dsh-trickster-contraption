"""Group shell / message-center page tests (hermetic sample dicts).

Covers the Phase 2 wide-screen group experience: home = recent group chat or
empty state, the six group tabs, chat message types/window, each scene's real
fields and empty/error/permission states, the three message-center tabs, and
80/100-column rendering.  No network or running server is required.
"""
from __future__ import annotations

import re

from ayla_cli.pages.chat import build_group_chat, build_private_chat
from ayla_cli.pages.common import display_width
from ayla_cli.pages.group import build_group_scene
from ayla_cli.pages.home import build_groups, build_home
from ayla_cli.pages.messages import build_friends, build_messages, build_requests
from ayla_cli.render.text import render_page

BADGES = {
    "private_unread": 3,
    "group_unread": 2,
    "mention_unread": 1,
    "post_unread": 2,
    "friend_requests": 1,
    "group_invites": 1,
    "join_requests_pending": 1,
    "requests": 3,
    "connection": "online",
    "clock": "14:22:03",
}

CONV = {
    "id": "g1",
    "type": "group",
    "title": "星海旅团",
    "my_role": "owner",
    "member_count": 3,
    "unread_count": 2,
    "mention_unread_count": 1,
    "post_unread_count": 2,
    "is_pinned": True,
    "announcement": "本周主题：星海夜航",
    "join_policy": "public",
    "created_at": "2026-12-01T10:00:00+08:00",
    "owner_id": "u2",
    "members": [
        {"id": "m1", "role": "owner", "user": {"id": "u2", "nickname": "小鹿", "online": True}},
        {"id": "m2", "role": "admin", "user": {"id": "u3", "nickname": "阿蓝", "online": True}},
        {"id": "m3", "role": "member", "user": {"id": "u1", "nickname": "阿狸", "online": False}},
    ],
}

SUBGROUPS = [
    {"id": "sg1", "conversation_id": "g1", "name": "默认组", "is_default": True, "muted": False, "unread_count": 1},
    {"id": "sg2", "conversation_id": "g1", "name": "闲聊", "is_default": False, "muted": True, "unread_count": 1},
]

MESSAGES = [
    {
        "id": "201", "conversation_id": "g1", "subgroup_id": "sg1",
        "sender_id": "u2", "sender": {"id": "u2", "nickname": "小鹿"},
        "type": "text", "content": "今晚八点开黑", "status": "read", "seq": 10,
        "created_at": "2026-12-03T20:10:00+08:00",
    },
    {
        "id": "202", "conversation_id": "g1", "subgroup_id": "sg1",
        "sender_id": "u3", "sender": {"id": "u3", "nickname": "阿蓝"},
        "type": "mixed", "content": "看这个", "status": "read", "seq": 11,
        "created_at": "2026-12-03T20:11:00+08:00",
        "segments": [
            {"type": "mention", "user_id": "u2", "user": {"id": "u2", "nickname": "小鹿"}},
            {"type": "text", "text": " 看这个 "},
            {"type": "image", "media_id": "media-4", "media": {"media_id": "media-4", "kind": "image", "mime_type": "image/png", "status": "ready"}},
        ],
    },
    {
        "id": "203", "conversation_id": "g1", "subgroup_id": "sg1",
        "sender_id": "u1", "sender": {"id": "u1", "nickname": "阿狸"},
        "type": "text", "content": "收到", "reply_to": "201", "reply_to_seq": 10,
        "status": "sent", "seq": 12, "created_at": "2026-12-03T20:12:00+08:00",
    },
    {
        "id": "204", "conversation_id": "g1", "subgroup_id": "sg1",
        "sender_id": "u3", "sender": {"id": "u3", "nickname": "阿蓝"},
        "type": "poke", "content": "u2", "status": "read", "seq": 13,
        "created_at": "2026-12-03T20:13:00+08:00",
    },
    {
        "id": "205", "conversation_id": "g1", "subgroup_id": "sg1",
        "sender_id": "u3", "sender": {"id": "u3", "nickname": "阿蓝"},
        "type": "system", "content": "小鹿 加入了群聊", "status": "read", "seq": 14,
        "created_at": "2026-12-03T20:14:00+08:00",
    },
    {
        "id": "206", "conversation_id": "g1", "subgroup_id": "sg1",
        "sender_id": "u3", "sender": {"id": "u3", "nickname": "阿蓝"},
        "type": "share", "content": "", "status": "read", "seq": 15,
        "created_at": "2026-12-03T20:15:00+08:00",
        "share_payload": {"share_type": "post", "target_id": "9", "title": "周末的冰樱外拍"},
    },
    {
        "id": "207", "conversation_id": "g1", "subgroup_id": "sg1",
        "sender_id": "u3", "sender": {"id": "u3", "nickname": "阿蓝"},
        "type": "text", "content": "这句已撤回", "status": "recalled", "seq": 16,
        "created_at": "2026-12-03T20:16:00+08:00",
    },
]

VOICE_ROOMS = [
    {"id": "vc1", "name": "夜航连麦", "member_count": 2, "owner_nickname": "小鹿", "visibility": "group", "mine": False},
    {"id": "vc2", "name": "自习室", "member_count": 0, "owner_nickname": "阿蓝", "visibility": "group", "mine": True},
]
LIVE_ROOMS = [
    {"id": 31, "title": "深夜电台", "status": "live", "owner_nickname": "阿蓝", "viewer_count": 12, "started_at": "2026-12-03T21:00:00+08:00"},
    {"id": 32, "title": "周末画画", "status": "idle", "owner_nickname": "小鹿", "viewer_count": 0},
]
POSTS = [
    {"id": 41, "author": {"id": "u2", "nickname": "小鹿"}, "title": "周末的冰樱外拍", "body": "天气很好", "comment_count": 3, "view_count": 21, "is_viewed": False, "created_at": "2026-12-03T20:00:00+08:00"},
    {"id": 42, "author": {"id": "u3", "nickname": "阿蓝"}, "title": "", "body": "今天的晚霞", "comment_count": 0, "view_count": 4, "is_viewed": True, "created_at": "2026-12-02T18:30:00+08:00"},
]
GAME_ROOMS = [
    {"id": 51, "name": "星海桌游夜", "owner": {"id": "u2", "nickname": "小鹿"}, "status": "waiting", "member_count": 3, "game_type": "boardgame"},
    {"id": 52, "name": "已开桌", "owner": {"id": "u3", "nickname": "阿蓝"}, "status": "playing", "member_count": 4, "game_type": "boardgame"},
]

FRIENDS = [
    {"id": 1, "user": {"id": "u2", "nickname": "小鹿", "username": "xiaolu", "online": True, "display_status": "在线"}},
    {"id": 2, "user": {"id": "u3", "nickname": "阿蓝", "username": "alan", "online": False}},
]
REQUESTS = [
    {"id": 61, "kind": "friend", "from_user": {"id": "u2", "nickname": "小鹿"}, "message": "你好呀", "status": "pending"},
    {"id": 62, "kind": "invite", "conversation_title": "猫猫教", "inviter": {"id": "u3", "nickname": "阿蓝"}},
    {"id": 63, "kind": "join", "conversation_title": "星海旅团", "applicant": {"id": "u9", "nickname": "新人"}, "message": "想加入", "status": "pending"},
    {"id": 64, "kind": "leave", "conversation_title": "夜航船", "member_name": "旧友"},
    {"id": 65, "kind": "friend", "from_user": {"id": "u8", "nickname": "赩汐"}, "message": "", "status": "accepted"},
    {"id": 66, "kind": "invite", "conversation_title": "旧群", "inviter": {"id": "u7", "nickname": "旧友"}, "status": "rejected"},
]

EXPECTED_GROUP_CHAT_100 = "=== screen 0 | 14:22:03 | /group/g1/chat ===\nAyla   主页   语音   直播   帖子   桌游       搜索   我\n星海旅团\n群切换 gr\n子群切换 gr subgroup <id>\n群页切换 gr tab <tab>\n────────────────────────────────────────────────────────────────────────────────────────────────────\n聊天 · 默认组 · 成员 3 · 未读 2 · @我 1 · ★置顶\n子群: sg1.[默认组] ●1 | sg2.闲聊 ●1·禁言\n────────────────────────────────────────────────────────────────────────────────────────────────────\n20:10  小鹿\n       今晚八点开黑\n20:11  阿蓝\n       @小鹿 看这个 [图片 m1]\n20:12  阿狸\n       收到\n       ↳ 回复 小鹿 20:10 · 今晚八点开黑\n20:13  阿蓝 戳了戳 小鹿\n20:14  · 小鹿 加入了群聊\n20:15  阿蓝\n       [分享·帖子 9] 周末的冰樱外拍\n       打开：p open 9\n20:16  阿蓝\n       [已撤回]\n────────────────────────────────────────────────────────────────────────────────────────────────────\n已显示最新 7 条（seq 10–16） · n 更早 · e 最新 · t 顶部\n操作: text 文本 · mixed 图文 · mention <用户id> <内容> · reply 引用 · recall 撤回 · poke 戳一戳\n  n 更早 · b 返回 · ? 帮助\n── 状态 ────────────────────────────────────────────────────────────────────────────────────────────\n●私信 3   ●群 2(@1)   ●帖子 2   ●申请 3   14:22:03 在线\nAyla / 主页 / 群「星海旅团」 / 聊天 / 默认组"

EXPECTED_VOICE_80 = "=== screen 0 | 14:22:03 | /group/g1/voice ===\nAyla   主页   语音   直播   帖子   桌游       搜索   我\n星海旅团\n群切换 gr\n子群切换 gr subgroup <id>\n群页切换 gr tab <tab>\n────────────────────────────────────────────────────────────────────────────────\n语音 · 群内语音房（2）\n────────────────────────────────────────────────────────────────────────────────\n选择一个房间加入，或创建新的群内语音房。\n\n[语音房 vc1] 夜航连麦   2 人 · 房主 小鹿 · 群内\n[语音房 vc2] 自习室 · 我在   0 人 · 房主 阿蓝 · 群内\n────────────────────────────────────────────────────────────────────────────────\n已显示 2 个语音房 · v open <id> 进入 · v create 创建\n操作: v open <id> · v create · v members · v leave · b 返回\n── 状态 ────────────────────────────────────────────────────────────────────────\n●私信 3   ●群 2(@1)   ●帖子 2   ●申请 3   14:22:03 在线\nAyla / 主页 / 群「星海旅团」 / 语音"

def test_group_chat_golden_100() -> None:
    page = build_group_scene(CONV, "chat", {"messages": MESSAGES, "subgroups": SUBGROUPS}, BADGES, width=100)
    assert render_page(page, width=100) == EXPECTED_GROUP_CHAT_100


def test_voice_scene_golden_80() -> None:
    page = build_group_scene(CONV, "voice", {"rooms": VOICE_ROOMS}, BADGES, width=80)
    assert render_page(page, width=80) == EXPECTED_VOICE_80


def test_group_scene_tabs_and_routes() -> None:
    payloads = {
        "chat": {"messages": MESSAGES, "subgroups": SUBGROUPS},
        "voice": {"rooms": VOICE_ROOMS},
        "live": {"rooms": LIVE_ROOMS},
        "posts": {"posts": POSTS},
        "games": {"rooms": GAME_ROOMS},
        "info": {"members": CONV["members"], "subgroups": SUBGROUPS},
    }
    for scene, payload in payloads.items():
        page = build_group_scene(CONV, scene, payload, BADGES, rev=3)
        assert page.route == f"/group/g1/{scene}"
        assert page.rev == 3
        assert page.title
        assert [tab["label"] for tab in page.data["tabs"]] == ["聊天", "语音", "直播", "帖子", "桌游", "群资料"]
        assert sum(1 for tab in page.data["tabs"] if tab["active"]) == 1
        assert "群切换 gr" in page.text
        assert "子群切换 gr subgroup <id>" in page.text
        assert "群页切换 gr tab <tab>" in page.text
        assert "gr open g1 " not in page.text
        rendered = render_page(page, width=80)
        assert "\x1b" not in rendered
        for line in rendered.splitlines():
            assert display_width(line) <= 80, (scene, line)


def test_share_card_collects_cover_media() -> None:
    from ayla_cli.pages.chat import _share_body
    from ayla_cli.pages.common import MediaCollector

    media = MediaCollector()
    lines = _share_body(
        {
            "type": "share",
            "share_payload": {
                "share_type": "post",
                "target_id": "9",
                "title": "周末的冰樱外拍",
                "cover": "/api/v1/media/cover-9/thumbnail",
            },
        },
        media,
    )
    assert "封面：[[image:m1]]" in lines
    assert media.media[0].media_id == "cover-9"


def test_group_chat_message_types_and_window() -> None:
    page = build_group_scene(CONV, "chat", {"messages": MESSAGES, "subgroups": SUBGROUPS}, BADGES)
    text = page.text
    assert "今晚八点开黑" in text
    assert "@小鹿" in text
    assert "[[image:m1]]" in text
    assert "回复 小鹿 20:10 · 今晚八点开黑" in text
    assert "阿蓝 戳了戳 小鹿" in text
    assert "小鹿 加入了群聊" in text
    assert "[分享·帖子 9] 周末的冰樱外拍" in text
    assert "打开：p open 9" in text
    assert "[已撤回]" in text
    assert len(page.media) == 1

    many = [dict(MESSAGES[0], id=str(i), seq=i, content=f"第 {i} 条") for i in range(1, 26)]
    windowed = build_group_chat(CONV, many, SUBGROUPS, BADGES)
    assert windowed.data["message_count"] == 20
    assert "第 25 条" in windowed.text
    assert "第 6 条" in windowed.text
    assert "第 5 条" not in windowed.text


def test_subgroup_labels_are_numbered_and_visible_on_home_and_long_chat() -> None:
    expected = "子群: sg1.[默认组] ●1 | sg2.闲聊 ●1·禁言"
    page = build_group_scene(CONV, "chat", {"messages": MESSAGES, "subgroups": SUBGROUPS}, BADGES)
    assert expected in page.text

    home = build_home([CONV], BADGES, messages=MESSAGES, subgroups=SUBGROUPS)
    assert expected in home.text

    long_messages = [
        dict(MESSAGES[0], id=str(i), seq=i, content=f"第 {i} 条") for i in range(1, 26)
    ]
    long_page = build_group_chat(CONV, long_messages, SUBGROUPS, BADGES)
    from ayla_cli.render.text import render_repl_page

    rendered = render_repl_page(long_page, width=100)
    lines = rendered.splitlines()
    subgroup_index = next(i for i, line in enumerate(lines) if line.startswith("子群:"))
    first_message_index = next(i for i, line in enumerate(lines) if "第 25 条" in line)
    assert subgroup_index < first_message_index
    assert subgroup_index < 15  # visible without scrolling on a full-screen 20-row window


def test_group_chat_only_shows_active_subgroup_messages() -> None:
    leaked = dict(
        MESSAGES[0], id="299", seq=20, subgroup_id="sg2", content="这是一条闲聊消息"
    )
    default_page = build_group_scene(
        CONV, "chat", {"messages": MESSAGES + [leaked], "subgroups": SUBGROUPS}, BADGES
    )
    assert "聊天 · 默认组" in default_page.text
    assert "今晚八点开黑" in default_page.text
    assert "这是一条闲聊消息" not in default_page.text

    chitchat_conv = dict(CONV, active_subgroup_id="sg2", subgroup_id="sg2")
    chitchat_page = build_group_scene(
        chitchat_conv, "chat", {"messages": MESSAGES + [leaked], "subgroups": SUBGROUPS}, BADGES
    )
    assert "聊天 · 闲聊" in chitchat_page.text
    assert "这是一条闲聊消息" in chitchat_page.text
    assert "今晚八点开黑" not in chitchat_page.text


def test_group_unread_matches_status_bar() -> None:
    page = build_group_scene(CONV, "chat", {"messages": MESSAGES, "subgroups": SUBGROUPS}, BADGES)
    assert "未读 2" in page.text
    assert "●群 2(@1)" in page.status.render()


def test_home_is_recent_group_chat_or_empty() -> None:
    recent = build_home(
        [CONV], BADGES, messages=MESSAGES, subgroups=SUBGROUPS
    )
    assert recent.route == "/home"
    assert recent.title == "主页"
    assert "主页 · 最近群「星海旅团」" in recent.text
    assert "今晚八点开黑" in recent.text
    assert "群页:" not in recent.text  # tab row is renderer-owned, not duplicated in body
    assert "群切换 gr" in recent.text
    assert "子群切换 gr subgroup <id>" in recent.text
    assert "群页切换 gr tab <tab>" in recent.text
    assert "gr open g1 " not in recent.text  # never hard-code a row position

    empty = build_home([], BADGES)
    assert empty.route == "/home"
    assert "还没有加入群聊" in empty.text
    assert "创建你的第一个群" in empty.text


def test_group_list_is_separate_directory() -> None:
    page = build_groups([CONV], BADGES)
    assert page.route == "/groups"
    assert page.title == "群列表"
    assert "星海旅团" in page.text
    assert "gr open <id> chat" in " ".join(page.actions)


def test_scene_empty_and_permission_states() -> None:
    voice = build_group_scene(CONV, "voice", {"rooms": []}, BADGES)
    assert "群内还没有语音房" in voice.text
    live = build_group_scene(CONV, "live", {"rooms": []}, BADGES)
    assert "群内还没有直播" in live.text
    posts = build_group_scene(CONV, "posts", {"posts": []}, BADGES)
    assert "群内还没有帖子" in posts.text
    games = build_group_scene(CONV, "games", {"rooms": []}, BADGES)
    assert "群内还没有桌游室" in games.text

    denied = build_group_scene(CONV, "posts", {"permission": "denied"}, BADGES)
    assert "无法查看群帖子" in denied.text
    assert denied.data["permission"] == "denied"


def test_scene_real_fields() -> None:
    live = build_group_scene(CONV, "live", {"rooms": LIVE_ROOMS}, BADGES)
    assert "深夜电台" in live.text
    assert "直播中" in live.text
    assert "观看 12" in live.text
    assert "周末画画" in live.text

    posts = build_group_scene(CONV, "posts", {"posts": POSTS}, BADGES)
    assert "周末的冰樱外拍" in posts.text
    assert "评论 3" in posts.text
    assert "浏览 21" in posts.text
    assert "p comment" not in posts.actions  # detail-only action must not appear on the list
    assert "p reply" not in posts.actions
    assert "p edit" not in posts.actions
    assert "p delete" not in posts.actions

    games = build_group_scene(CONV, "games", {"rooms": GAME_ROOMS}, BADGES)
    assert "星海桌游夜" in games.text
    assert "等待中" in games.text
    assert "对局中" in games.text

    info = build_group_scene(CONV, "info", {"members": CONV["members"], "subgroups": SUBGROUPS}, BADGES)
    assert "群公告：本周主题：星海夜航" in info.text
    assert "群主" in info.text
    assert "管理员" in info.text
    assert "小鹿" in info.text
    assert "成员列表加载失败" not in info.text


def test_info_member_fallback_does_not_claim_failure() -> None:
    page = build_group_scene(dict(CONV, members=[]), "info", {}, BADGES)
    assert "成员名单暂不可用（共 3 人）" in page.text
    assert "成员列表加载失败" not in page.text


def test_info_accepts_paginated_members_dict() -> None:
    page = build_group_scene(
        CONV, "info",
        {"members": {"results": CONV["members"], "total": 3, "has_more": False, "next_cursor": None}},
        BADGES,
    )
    assert "小鹿" in page.text
    assert "成员列表加载失败" not in page.text


def test_group_info_owner_id_and_subgroup_labels_and_group_row_id() -> None:
    owner_id = "c8904a1e-7a1b-4d8c-9e0f-123456789abc"
    conv = dict(CONV, owner_id=owner_id, owner_name="")
    members = [
        {"id": "m1", "role": "owner", "user": {"id": owner_id, "nickname": "赩汐", "online": True}},
        {"id": "m2", "role": "member", "user": {"id": "u3", "nickname": "阿蓝", "online": False}},
    ]
    info = build_group_scene(conv, "info", {"members": members, "subgroups": SUBGROUPS}, BADGES)
    assert "群主：赩汐" in info.text
    assert owner_id in info.text  # member row key is the user primary key
    assert "群 ID：g1" in info.text
    assert "[子群 sg1] 默认组" in info.text
    assert "默认组   默认组" not in info.text
    assert "[子群 sg2] 闲聊" in info.text

    listing = build_groups([conv], BADGES)
    assert "[群 g1]" in listing.text
    assert "g1. " not in listing.text


def test_messages_three_tabs_and_request_sections() -> None:
    chat = build_messages([{"id": "c1", "type": "private", "title": "小鹿", "unread_count": 3}], BADGES)
    assert "消息中心 · 私信" in chat.text
    assert chat.data["tab_line"] == "消息  [私信] 好友 认证"
    assert "小鹿" in chat.text

    friends = build_friends(FRIENDS, BADGES)
    assert "消息中心 · 好友" in friends.text
    assert friends.data["tab_line"] == "消息  私信 [好友] 认证"
    assert "我的好友" not in friends.text
    assert "小鹿" in friends.text
    assert "小鹿   在线 · @xiaolu" in friends.text
    assert "在线 · 在线" not in friends.text
    assert "离线 · 离线" not in friends.text
    assert "解除好友" not in " ".join(friends.actions)  # short operation hints only
    assert "m open <用户id>" in " ".join(friends.actions)

    requests = build_requests(REQUESTS, BADGES)
    assert "消息中心 · 认证" in requests.text
    assert requests.data["tab_line"] == "消息  私信 好友 [认证]"
    assert "[好友申请] 小鹿：你好呀" in requests.text
    assert "[群邀请] 猫猫教：邀请你加入群聊（阿蓝）" in requests.text
    assert "[入群申请] 星海旅团：新人：想加入" in requests.text
    assert "[退群通知] 夜航船：旧友 已离开" in requests.text
    assert "赩汐" not in requests.text  # accepted requests are not pending work
    assert "旧群" not in requests.text  # rejected invitations are filtered too
    assert "m accept <请求id>" in " ".join(requests.actions)
    assert "m notice read <请求id>" in " ".join(requests.actions)

    empty = build_requests([], BADGES)
    assert "暂无待处理认证消息" in empty.text


def test_messages_primary_list_still_works() -> None:
    friends = build_messages([], BADGES, tab="friends", friends=FRIENDS)
    assert "消息中心 · 好友" in friends.text
    assert "还没有好友，去搜索添加吧" not in friends.text

    empty_friends = build_messages([], BADGES, tab="friends")
    assert "还没有好友，去搜索添加吧" in empty_friends.text


def test_group_hint_block_appears_exactly_once() -> None:
    pages = [
        build_group_scene(CONV, "chat", {"messages": MESSAGES, "subgroups": SUBGROUPS}, BADGES),
        build_group_scene(CONV, "voice", {"rooms": VOICE_ROOMS}, BADGES),
        build_group_scene(CONV, "info", {"members": CONV["members"]}, BADGES),
        build_home([CONV], BADGES, messages=MESSAGES, subgroups=SUBGROUPS),
    ]
    labels = ("群切换 gr", "子群切换 gr subgroup <id>", "群页切换 gr tab <")
    from ayla_cli.render.text import render_repl_page

    for page in pages:
        for rendered_text in (page.text, render_repl_page(page, width=100)):
            lines = rendered_text.splitlines()
            for label in labels:
                matches = [line for line in lines if line.startswith(label)]
                assert len(matches) == 1, (page.route, label, matches)
            assert not any(line.startswith("切换：") for line in lines)

    # Even with a full 20-message window, the switch block is in the top header,
    # before any chat body, so it is visible without scrolling.
    long_messages = [
        dict(MESSAGES[0], id=str(i), seq=i, content=f"长消息 {i}") for i in range(1, 26)
    ]
    long_page = build_group_scene(
        CONV, "chat", {"messages": long_messages, "subgroups": SUBGROUPS}, BADGES
    )
    long_lines = long_page.text.splitlines()
    assert long_lines.index("群切换 gr") < 12
    assert long_lines.index("群切换 gr") < next(
        index for index, line in enumerate(long_lines) if "长消息 25" in line
    )


def test_repl_tab_strip_and_layer_hint_are_singular() -> None:
    from ayla_cli.render.text import render_repl_page

    group = build_group_scene(CONV, "chat", {"messages": MESSAGES, "subgroups": SUBGROUPS}, BADGES)
    rendered = render_repl_page(group, width=100)
    assert rendered.count("群页:") == 1
    assert rendered.count("命令可逐级叠加") == 1

    messages = build_messages([], BADGES)
    rendered_messages = render_repl_page(messages, width=100)
    assert "群页:" not in rendered_messages
    assert rendered_messages.count("命令可逐级叠加") == 1


def test_operation_hints_have_no_leading_slash_and_widths() -> None:
    pages = [
        build_group_scene(CONV, "chat", {"messages": MESSAGES, "subgroups": SUBGROUPS}, BADGES),
        build_group_scene(CONV, "voice", {"rooms": VOICE_ROOMS}, BADGES),
        build_group_scene(CONV, "live", {"rooms": LIVE_ROOMS}, BADGES),
        build_group_scene(CONV, "posts", {"posts": POSTS}, BADGES),
        build_group_scene(CONV, "games", {"rooms": GAME_ROOMS}, BADGES),
        build_group_scene(CONV, "info", {"members": CONV["members"]}, BADGES),
        build_messages([], BADGES),
        build_friends(FRIENDS, BADGES),
        build_requests(REQUESTS, BADGES),
        build_home([], BADGES),
    ]
    for width in (80, 100):
        for page in pages:
            # Only user-facing operation hints must be slash-free; the route and
            # breadcrumb legitimately contain "/group/g1/chat".
            for action in page.actions:
                assert not re.search(r"(?<![\w/])/[A-Za-z?]", action), (page.route, action)
            rendered = render_page(page, width=width)
            assert "\x1b" not in rendered
            action_block = "\n".join(
                line for line in rendered.splitlines() if line.lstrip().startswith(("操作:", "操作："))
            )
            assert not re.search(r"(?<![\w/])/[A-Za-z?]", action_block), (page.route, action_block)
            for line in rendered.splitlines():
                assert display_width(line) <= width, (page.route, width, line)
