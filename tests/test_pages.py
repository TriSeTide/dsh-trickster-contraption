"""Page builder / renderer tests (sample backend dicts, no network)."""
from __future__ import annotations

import re
from datetime import datetime, timedelta

from ayla_cli.pages.chat import build_group_chat, build_private_chat
from ayla_cli.pages.common import display_width, format_clock_with_date
from ayla_cli.pages.home import build_home
from ayla_cli.pages.messages import build_messages
from ayla_cli.pages.profile import build_user_profile
from ayla_cli.render.text import render_page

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

GROUPS = [
    {
        "id": "g1",
        "type": "group",
        "title": "星海旅团",
        "my_role": "owner",
        "member_count": 128,
        "unread_count": 3,
        "mention_unread_count": 2,
        "is_pinned": True,
        "last_message": {
            "seq": 213,
            "type": "text",
            "sender_name": "小鹿",
            "created_at": "2026-12-03T20:14:00+08:00",
            "preview": "今晚八点开黑，别迟到",
        },
    },
    {
        "id": "g2",
        "type": "group",
        "title": "猫猫教",
        "my_role": "member",
        "member_count": 12,
        "unread_count": 0,
        "mention_unread_count": 0,
        "is_pinned": False,
        "last_message": {
            "seq": 41,
            "type": "text",
            "sender_name": "阿蓝",
            "created_at": "2026-12-02T09:00:00+08:00",
            "preview": "喵",
        },
    },
    {
        "id": "g3",
        "type": "group",
        "title": "夜航船",
        "my_role": "member",
        "member_count": 33,
        "unread_count": 14,
        "mention_unread_count": 0,
        "is_pinned": False,
        "last_message": {
            "seq": 88,
            "type": "mixed",
            "sender_name": "阿蓝",
            "created_at": "2026-12-01T22:10:00+08:00",
            "preview": "看这张[图片]",
        },
    },
]

CONV_PRIVATE = {
    "id": "c1",
    "type": "private",
    "title": "",
    "my_role": "member",
    "unread_count": 3,
    "peer": {
        "id": "u2",
        "username": "xiaolu",
        "nickname": "小鹿",
        "online": True,
        "display_status": "在线",
    },
    "members": [
        {"id": "m1", "role": "member", "user": {"id": "u2", "nickname": "小鹿"}},
        {"id": "m2", "role": "member", "user": {"id": "u1", "nickname": "阿狸"}},
    ],
}

MESSAGES_PRIVATE = [
    {
        "id": "101",
        "conversation_id": "c1",
        "sender_id": "u2",
        "sender": {"id": "u2", "nickname": "小鹿"},
        "type": "text",
        "content": "今天拍了新照片",
        "status": "read",
        "seq": 1,
        "created_at": "2026-12-03T20:14:00+08:00",
    },
    {
        "id": "102",
        "conversation_id": "c1",
        "sender_id": "u2",
        "sender": {"id": "u2", "nickname": "小鹿"},
        "type": "mixed",
        "content": "看这个还有这个",
        "segments": [
            {"type": "text", "text": "看这个 "},
            {
                "type": "image",
                "media_id": "media-1",
                "media": {
                    "media_id": "media-1",
                    "kind": "image",
                    "mime_type": "image/jpeg",
                    "status": "ready",
                    "expired": False,
                },
            },
            {"type": "text", "text": " 还有这个 "},
            {
                "type": "image",
                "media_id": "media-2",
                "media": {
                    "media_id": "media-2",
                    "kind": "image",
                    "mime_type": "image/jpeg",
                    "status": "ready",
                    "expired": True,
                },
            },
            {"type": "video", "media_id": "media-3"},
        ],
        "status": "read",
        "seq": 2,
        "created_at": "2026-12-03T20:15:00+08:00",
    },
    {
        "id": "103",
        "conversation_id": "c1",
        "sender_id": "u1",
        "sender": {"id": "u1", "nickname": "阿狸"},
        "type": "text",
        "content": "好看",
        "reply_to": "101",
        "reply_to_seq": 1,
        "status": "sent",
        "seq": 3,
        "created_at": "2026-12-03T20:16:00+08:00",
    },
]

CONV_GROUP = {
    "id": "g1",
    "type": "group",
    "title": "星海旅团",
    "my_role": "member",
    "member_count": 128,
    "unread_count": 3,
    "mention_unread_count": 2,
    "is_pinned": True,
    "my_muted": False,
}

SUBGROUPS = [
    {"id": "sg1", "conversation_id": "g1", "name": "默认组", "is_default": True, "muted": False, "unread_count": 12},
    {"id": "sg2", "conversation_id": "g1", "name": "闲聊", "is_default": False, "muted": True, "unread_count": 3},
    {"id": "sg3", "conversation_id": "g1", "name": "约稿", "is_default": False, "muted": False, "unread_count": 0},
]

MESSAGES_GROUP = [
    {
        "id": "201",
        "conversation_id": "g1",
        "subgroup_id": "sg1",
        "sender_id": "u2",
        "sender": {"id": "u2", "nickname": "小鹿"},
        "type": "text",
        "content": "今晚八点开黑",
        "status": "read",
        "seq": 10,
        "created_at": "2026-12-03T20:10:00+08:00",
    },
    {
        "id": "202",
        "conversation_id": "g1",
        "subgroup_id": "sg1",
        "sender_id": "u3",
        "sender": {"id": "u3", "nickname": "阿蓝"},
        "type": "mixed",
        "content": "看这个",
        "segments": [
            {"type": "mention", "user_id": "u2", "user": {"id": "u2", "nickname": "小鹿"}},
            {"type": "text", "text": " 看这个 "},
            {
                "type": "image",
                "media_id": "media-4",
                "media": {
                    "media_id": "media-4",
                    "kind": "image",
                    "mime_type": "image/png",
                    "status": "ready",
                    "expired": False,
                },
            },
        ],
        "status": "read",
        "seq": 11,
        "created_at": "2026-12-03T20:11:00+08:00",
    },
    {
        "id": "203",
        "conversation_id": "g1",
        "subgroup_id": "sg1",
        "sender_id": "u3",
        "sender": {"id": "u3", "nickname": "阿蓝"},
        "type": "share",
        "content": "",
        "share_payload": {"share_type": "post", "target_id": "9", "title": "周末的冰樱外拍"},
        "status": "read",
        "seq": 12,
        "created_at": "2026-12-03T20:12:00+08:00",
    },
    {
        "id": "204",
        "conversation_id": "g1",
        "subgroup_id": "sg1",
        "sender_id": "u3",
        "sender": {"id": "u3", "nickname": "阿蓝"},
        "type": "system",
        "content": "小鹿 加入了群聊",
        "status": "read",
        "seq": 13,
        "created_at": "2026-12-03T20:13:00+08:00",
    },
    {
        "id": "205",
        "conversation_id": "g1",
        "subgroup_id": "sg1",
        "sender_id": "u3",
        "sender": {"id": "u3", "nickname": "阿蓝"},
        "type": "poke",
        "content": "u2",
        "status": "read",
        "seq": 14,
        "created_at": "2026-12-03T20:14:00+08:00",
    },
]

CONVERSATIONS = [
    {
        "id": "c1",
        "type": "private",
        "title": "小鹿",
        "peer": {"id": "u2", "nickname": "小鹿", "online": True},
        "unread_count": 3,
        "is_pinned": True,
        "last_message": {
            "seq": 12,
            "sender_name": "小鹿",
            "created_at": "2026-12-03T20:15:00+08:00",
            "preview": "[分享·帖子 9] 周末的冰樱外拍",
        },
    },
    {
        "id": "c2",
        "type": "private",
        "title": "阿蓝",
        "peer": {"id": "u3", "nickname": "阿蓝", "online": False},
        "unread_count": 0,
        "is_pinned": False,
        "last_message": {
            "seq": 4,
            "sender_name": "阿蓝",
            "created_at": "2026-12-02T19:40:00+08:00",
            "preview": "在吗",
        },
    },
]

EXPECTED_HOME_100 = "=== screen 0 | 14:22:03 | /home ===\nAyla   [主页]   语音   直播   帖子   桌游       搜索   我\n主页 · 最近群「星海旅团」\n群切换 gr\n子群切换 gr subgroup <id>\n群页切换 gr tab <tab>\n────────────────────────────────────────────────────────────────────────────────────────────────────\n聊天 · 默认组 · 成员 128 · 未读 17 · @我 2 · ★置顶\n────────────────────────────────────────────────────────────────────────────────────────────────────\n（还没有消息，说点什么吧）\n────────────────────────────────────────────────────────────────────────────────────────────────────\nn 更早 · r 刷新 · b 返回\n操作: text 文本 · mixed 图文 · mention <用户id> <内容> · reply 引用 · recall 撤回 · poke 戳一戳\n  n 更早 · b 返回 · gr 群列表 · ? 帮助\n── 状态 ────────────────────────────────────────────────────────────────────────────────────────────\n●私信 3   ●群 17(@2)   ●帖子 0   ●申请 4   14:22:03 在线\nAyla / 主页 / 群「星海旅团」 / 聊天"

EXPECTED_PRIVATE_80 = "=== screen 0 | 14:22:03 | /chat/c1 ===\nAyla   主页   语音   直播   帖子   桌游       搜索   我\n私信 · 小鹿   在线 · 未读 3\n────────────────────────────────────────────────────────────────────────────────\n20:14  小鹿\n       今天拍了新照片\n20:15  小鹿\n       看这个 [图片 m1] 还有这个 [图片 m2 · 已过期][视频]\n20:16  我\n       好看\n       ↳ 回复 小鹿 20:14 · 今天拍了新照片\n────────────────────────────────────────────────────────────────────────────────\n已显示最新 3 条（seq 1–3） · n 更早 · e 最新 · t 顶部\n操作: text 文本 · mixed 图文 · reply 引用 · recall 撤回 · poke 戳一戳 · n 更早\n  b 返回 · ? 帮助\n── 状态 ────────────────────────────────────────────────────────────────────────\n●私信 3   ●群 17(@2)   ●帖子 0   ●申请 4   14:22:03 在线\nAyla / 主页 / 私信 / 小鹿"

def test_home_golden_100_columns() -> None:
    page = build_home(GROUPS, BADGES)
    assert render_page(page, width=100) == EXPECTED_HOME_100


def test_private_golden_80_columns() -> None:
    page = build_private_chat(CONV_PRIVATE, MESSAGES_PRIVATE, BADGES)
    assert render_page(page, width=80) == EXPECTED_PRIVATE_80


def test_page_fields_status_and_rev() -> None:
    page = build_home(GROUPS, BADGES, rev=7)
    assert page.rev == 7
    assert page.route == "/home"
    assert page.title == "主页"
    assert page.status.private_unread == 3
    assert page.status.group_unread == 17
    assert page.status.mention_unread == 2
    assert page.status.requests == 4
    assert page.status.clock == "14:22:03"
    assert page.actions
    assert page.text.startswith("=== screen 7 | 14:22:03 | /home ===")


def test_private_mixed_markers_and_media_mapping() -> None:
    page = build_private_chat(CONV_PRIVATE, MESSAGES_PRIVATE, BADGES)
    assert page.route == "/chat/c1"
    assert page.title == "私信 · 小鹿"
    assert page.data["type"] == "private"
    assert page.data["message_count"] == 3

    text = page.text
    assert "[[image:m1]]" in text
    assert "[[image:m2]]" in text
    assert text.index("[[image:m1]]") < text.index("[[image:m2]]")
    assert text.index("看这个") < text.index("[[image:m1]]") < text.index("还有这个")

    assert len(page.media) == 2
    first, second = page.media
    assert first.ref == "m1"
    assert first.kind == "image"
    assert first.media_id == "media-1"
    assert first.status == "ready"
    assert first.marker == "[[image:m1]]"
    assert first.descriptor["mime_type"] == "image/jpeg"
    assert second.ref == "m2"
    assert second.media_id == "media-2"
    assert second.status == "expired"

    rendered = render_page(page, width=80)
    assert "[图片 m1]" in rendered
    assert "[图片 m2 · 已过期]" in rendered
    assert "[视频]" in rendered

    lowered = text.lower()
    assert "base64" not in lowered
    assert "data:image" not in lowered
    assert not re.search(r"[A-Za-z0-9+/]{120,}={0,2}", text)


def test_private_detail_derives_peer_from_members() -> None:
    detail = {
        "id": "c2",
        "type": "private",
        "title": "",
        "owner_id": "u1",
        "my_role": "member",
        "members": [
            {"id": "m1", "role": "owner", "user": {"id": "u1", "nickname": "阿狸"}},
            {"id": "m2", "role": "member", "user": {"id": "u2", "nickname": "小鹿"}},
        ],
    }
    page = build_private_chat(detail, [], BADGES)
    assert page.title == "私信 · 阿狸"
    assert page.data["peer"]["id"] == "u1"


def test_chat_uses_annotation_and_hides_raw_uuid() -> None:
    raw_id = "5c37acf3dfaa4b1c9e2f7f0d1a2b3c4d"
    private = {"id": "c3", "type": "private", "peer": {"id": "u2", "nickname": "小鹿"}}
    private_messages = [
        {
            "id": "1",
            "sender_id": raw_id,
            "is_self": True,
            "sender_name": "我",
            "type": "text",
            "content": "我发的",
            "seq": 1,
            "created_at": "2026-12-11T10:00:00+08:00",
        },
        {
            "id": "2",
            "sender_id": "u2",
            "type": "text",
            "content": "对方发的",
            "seq": 2,
            "created_at": "2026-12-11T10:01:00+08:00",
        },
    ]
    text = build_private_chat(private, private_messages, BADGES, width=80).text
    assert "我\n       我发的" in text
    assert "小鹿\n       对方发的" in text
    assert "5c37acf3df" not in text

    group = dict(CONV_GROUP, current_user_id="u1")
    group_messages = [
        {
            "id": "3",
            "sender_id": "u1",
            "type": "text",
            "content": "群里的我",
            "seq": 30,
            "created_at": "2026-12-11T10:02:00+08:00",
        },
        {
            "id": "4",
            "sender_id": raw_id,
            "type": "text",
            "content": "匿名发件人",
            "seq": 31,
            "created_at": "2026-12-11T10:03:00+08:00",
        },
    ]
    group_text = build_group_chat(group, group_messages, SUBGROUPS, BADGES, width=80).text
    assert "我\n       群里的我" in group_text
    assert "5c37acf3df" not in group_text
    assert "用户\n       匿名发件人" in group_text


def test_private_chat_dedupes_send_echo_by_id_and_seq() -> None:
    conv = {"id": "c4", "type": "private", "peer": {"id": "u2", "nickname": "小鹿"}}
    message = {
        "id": "201",
        "sender_id": "u1",
        "type": "text",
        "content": "只出现一次",
        "seq": 5,
        "created_at": "2026-12-11T10:02:00+08:00",
    }
    optimistic = {key: value for key, value in message.items() if key != "id"}
    page = build_private_chat(conv, [message, dict(message), optimistic], BADGES, width=80)
    assert page.text.count("只出现一次") == 1
    assert page.data["message_count"] == 1


def test_private_chat_cross_day_window_shows_dates() -> None:
    yesterday = (datetime.now() - timedelta(days=1)).replace(
        hour=23, minute=50, second=0, microsecond=0
    )
    today = datetime.now().replace(hour=0, minute=10, second=0, microsecond=0)
    messages = [
        {
            "id": "301",
            "sender_id": "u2",
            "type": "text",
            "content": "昨天",
            "seq": 1,
            "created_at": yesterday.isoformat(),
        },
        {
            "id": "302",
            "sender_id": "u1",
            "type": "text",
            "content": "今天",
            "seq": 2,
            "created_at": today.isoformat(),
        },
    ]
    text = build_private_chat(CONV_PRIVATE, messages, BADGES, width=80).text
    assert format_clock_with_date(yesterday.isoformat(), always_date=True) in text
    assert format_clock_with_date(today.isoformat(), always_date=True) in text


def test_group_subgroups_mentions_and_special_messages() -> None:
    page = build_group_chat(CONV_GROUP, MESSAGES_GROUP, SUBGROUPS, BADGES)
    assert page.route == "/group/g1/chat"
    assert page.title == "群聊 · 星海旅团"
    assert page.data["subgroup_id"] == "sg1"
    text = page.text
    assert "子群: sg1.[默认组] ●12 | sg2.闲聊 ●3·禁言 | sg3.约稿 ○0" in text
    assert "@小鹿" in text
    assert "[[image:m1]]" in text
    assert "[分享·帖子 9] 周末的冰樱外拍" in text
    assert "打开：p open 9" in text
    assert "小鹿 加入了群聊" in text
    assert "阿蓝 戳了戳 小鹿" in text
    assert len(page.media) == 1
    assert page.media[0].media_id == "media-4"


def test_group_muted_and_non_member_actions() -> None:
    muted_conv = dict(CONV_GROUP, my_muted=True)
    muted = build_group_chat(muted_conv, MESSAGES_GROUP, SUBGROUPS, BADGES)
    assert "已禁言" in muted.text
    assert not any("/text" in action for action in muted.actions)

    outsider_conv = dict(CONV_GROUP, my_role=None)
    outsider = build_group_chat(outsider_conv, MESSAGES_GROUP, SUBGROUPS, BADGES)
    assert "你还不是该群成员" in outsider.text
    assert not any("/text" in action for action in outsider.actions)


def test_message_window_keeps_latest_20() -> None:
    messages = []
    for index in range(1, 26):
        messages.append(
            {
                "id": str(1000 + index),
                "conversation_id": "c1",
                "sender_id": "u2",
                "sender": {"id": "u2", "nickname": "小鹿"},
                "type": "text",
                "content": f"第 {index} 条",
                "status": "read",
                "seq": index,
                "created_at": "2026-12-03T20:14:00+08:00",
            }
        )
    page = build_private_chat(CONV_PRIVATE, messages, BADGES)
    assert page.data["message_count"] == 20
    assert "第 25 条" in page.text
    assert "第 6 条" in page.text
    assert "第 5 条" not in page.text


def test_messages_center_and_empty_states() -> None:
    page = build_messages(CONVERSATIONS, BADGES)
    assert page.route == "/chats"
    assert page.title == "消息中心"
    assert "消息中心 · 私信" in page.text
    assert page.data["tab_line"] == "消息  [私信] 好友 认证"
    assert "★● 小鹿" in page.text
    # Conversation rows expose copyable references; the old "1." dotted prefix
    # cannot be copied to `m open <用户id>` without picking up the dot.
    assert "[私信 c1]" in page.text and "[私信 c2]" in page.text
    assert "c1. " not in page.text and "c2. " not in page.text
    # Both previews are on different days, so the window must carry dates.
    assert "12-03 20:15" in page.text
    assert "--:--" not in page.text
    assert "暂无会话" not in page.text

    empty_last = build_messages([{"id": "c3", "type": "group", "title": "空群会话"}], BADGES)
    assert "[群 c3]" in empty_last.text
    assert "暂无消息" in empty_last.text
    assert empty_last.text.count("暂无消息") == 1
    assert "--:--" not in empty_last.text

    assert "暂无会话" in build_messages([], BADGES).text
    assert "还没有加入群聊" in build_home([], BADGES).text
    assert "还没有聊天记录" in build_private_chat(
        {"id": "c9", "type": "private", "title": "小鹿"}, [], BADGES
    ).text
    assert "还没有消息" in build_group_chat(
        {"id": "g9", "type": "group", "title": "空群", "my_role": "member"}, [], [], BADGES
    ).text


def test_loading_error_and_no_ansi() -> None:
    page = build_home([], BADGES, loading=True, error="网络错误")
    rendered = render_page(page, width=80)
    assert "正在加载…" in rendered
    assert "[错误] 网络错误" in rendered
    assert "可重试" in rendered
    assert "\x1b" not in rendered
    assert "\x1b" not in page.text


def test_widths_80_and_100_never_overflow() -> None:
    for width in (80, 100):
        pages = [
            build_home(GROUPS, BADGES, width=width),
            build_messages(CONVERSATIONS, BADGES, width=width),
            build_group_chat(CONV_GROUP, MESSAGES_GROUP, SUBGROUPS, BADGES, width=width),
            build_private_chat(CONV_PRIVATE, MESSAGES_PRIVATE, BADGES, width=width),
        ]
        for page in pages:
            rendered = render_page(page, width=width)
            assert "\x1b" not in rendered
            for line in rendered.splitlines():
                assert display_width(line) <= width, (width, line)


def test_expired_image_placeholder_stays_within_width() -> None:
    message = {
        "id": "901",
        "conversation_id": "c1",
        "sender_id": "u2",
        "sender": {"id": "u2", "nickname": "小鹿"},
        "type": "mixed",
        "content": "长" * 60,
        "segments": [
            {"type": "text", "text": "长" * 60},
            {
                "type": "image",
                "media_id": "media-x",
                "media": {
                    "media_id": "media-x",
                    "kind": "image",
                    "mime_type": "image/jpeg",
                    "status": "ready",
                    "expired": True,
                },
            },
        ],
        "status": "read",
        "seq": 1,
        "created_at": "2026-12-03T20:14:00+08:00",
    }
    page = build_private_chat(CONV_PRIVATE, [message], BADGES, width=80)
    rendered = render_page(page, width=80)
    assert "[图片 m1 · 已过期]" in rendered
    for line in rendered.splitlines():
        assert display_width(line) <= 80, line


def test_cjk_width_and_protected_tokens() -> None:
    assert display_width("中文ab") == 6
    assert display_width("😀") == 2
    long_text = "前缀" * 18 + " https://example.com/path?a=1 " + "@很长的昵称"
    page = build_private_chat(
        CONV_PRIVATE,
        [
            {
                "id": "900",
                "conversation_id": "c1",
                "sender_id": "u2",
                "sender": {"id": "u2", "nickname": "小鹿"},
                "type": "text",
                "content": long_text,
                "status": "read",
                "seq": 1,
                "created_at": "2026-12-03T20:14:00+08:00",
            }
        ],
        BADGES,
    )
    rendered = render_page(page, width=80)
    assert "https://example.com/path?a=1" in rendered
    assert "@很长的昵称" in rendered


def test_chat_and_user_profile_show_avatar_images() -> None:
    avatar = "/api/v1/media/avatar-1/content"
    conv = {
        **CONV_PRIVATE,
        "peer": {**CONV_PRIVATE["peer"], "avatar": avatar},
        "members": [
            {"id": "m1", "role": "member", "user": {"id": "u2", "nickname": "小鹿", "avatar": avatar}},
            {"id": "m2", "role": "member", "user": {"id": "u1", "nickname": "阿狸"}},
        ],
    }
    message = {
        "id": "901",
        "conversation_id": "c1",
        "sender_id": "u2",
        "sender": {"id": "u2", "nickname": "小鹿"},
        "type": "text",
        "content": "你好",
        "status": "read",
        "seq": 1,
        "created_at": "2026-12-03T20:14:00+08:00",
    }
    second = {**message, "id": "902", "content": "再见", "seq": 2, "created_at": "2026-12-03T20:15:00+08:00"}
    chat = build_private_chat(conv, [message, second], BADGES, width=80)
    assert chat.text.count("[[image:m1]]") == 1
    assert chat.media[0].media_id == "avatar-1"

    profile = build_user_profile(
        {"id": "u2", "nickname": "小鹿", "avatar": avatar},
        "friend",
        [],
        BADGES,
        show_content=True,
    )
    assert "[[image:m1]]" in profile.text
    assert profile.media[0].media_id == "avatar-1"

