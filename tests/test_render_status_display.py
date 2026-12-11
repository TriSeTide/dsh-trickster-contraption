"""Display/status regressions for the eight reported Ayla CLI problems.

These are page-builder tests: they pin the text a user sees, so ids stay
copyable, search rows stay unambiguous, times carry the date across days and
unavailable/short states read explicitly instead of showing placeholders.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

import pytest

from ayla_cli.pages.chat import build_private_chat
from ayla_cli.pages.common import format_clock_with_date, object_ref, preview_for_message
from ayla_cli.pages.favorites import build_favorites
from ayla_cli.pages.home import build_groups
from ayla_cli.pages.live import build_live_hub
from ayla_cli.pages.messages import build_messages
from ayla_cli.pages.profile import build_profile
from ayla_cli.pages.search import build_search

BADGES: dict[str, Any] = {}


def test_object_ref_is_a_standalone_copyable_token() -> None:
    # Issue 1: ids must never inherit a trailing sentence dot.
    assert object_ref("群", "V7XW8J8V", 1) == "[群 V7XW8J8V]"
    assert object_ref("帖子", "10", 2) == "[帖子 10]"
    # Without an id the ordinal is only a display fallback, never a fake id.
    assert object_ref("群", "", 3) == "[群 #3]"


def test_group_rows_show_copyable_ids_and_visible_summary() -> None:
    groups = [
        {
            "id": "V7XW8J8V",
            "name": "冰樱同好会",
            "unread_count": 3,
            "last_message": {
                "preview": "周末外拍",
                "created_at": "2020-01-02T03:04:05+08:00",
                "sender_name": "小鹿",
            },
        },
        {
            "id": "CN9CEJ35",
            "name": "夜航船",
            # Issue 4: a recall must fall back to the previous visible message.
            "last_message": {"preview": "[已撤回]", "status": "recalled"},
            "last_visible_message": {
                "preview": "明晚继续",
                "created_at": "2020-01-02T09:00:00+08:00",
            },
        },
        {"id": "RR45PSKD", "name": "新群", "last_message": None},
        # Runtime signal: the latest message was recalled and no earlier
        # visible message exists.
        {
            "id": "CR3ZFVA7",
            "name": "撤回归档",
            "last_message": {},
            "last_visible_message": {},
            "last_message_recalled": True,
        },
    ]
    page = build_groups(groups, BADGES)

    for object_id in ("V7XW8J8V", "CN9CEJ35", "RR45PSKD", "CR3ZFVA7"):
        assert f"[群 {object_id}]" in page.text
        assert f"{object_id}." not in page.text

    assert "周末外拍" in page.text
    assert "2020-01-02 03:04" in page.text  # issue 3: cross-day rows keep the date
    assert "明晚继续" in page.text
    assert "[已撤回]" not in page.text
    assert "暂无消息" in page.text  # no message at all
    assert "暂无可见消息" in page.text  # recall with no earlier visible message


def test_live_rows_show_copyable_id_without_trailing_punctuation() -> None:
    page = build_live_hub([{"id": "CN9CEJ35", "title": "深夜电台", "status": "live"}], BADGES)
    assert "[直播 CN9CEJ35]" in page.text
    assert "CN9CEJ35." not in page.text


def test_search_rows_qualify_type_so_same_number_is_not_ambiguous() -> None:
    results = {
        # Same "5" in several result groups: only the type prefix tells them apart.
        "users": [{"id": "user-uuid", "short_id": "5", "nickname": "小鹿"}],
        "voices": [{"id": "5", "name": "闲聊房"}],
        "games": [{"id": "5", "name": "五子棋房"}],
        "posts": [{"post_id": "10", "title": "周末外拍"}],
        "groups": [{"id": "group-1", "name": "冰樱同好会"}],
        "lives": [{"room_id": "room-1", "title": "深夜电台", "status": "live"}],
    }
    page = build_search("test", results, [], BADGES)

    assert "[用户 5]" in page.text
    assert "[语音房 5]" in page.text
    assert "[桌游室 5]" in page.text
    # Primary ids win for non-user results, matching what `s open` resolves.
    assert "[帖子 10]" in page.text
    assert "[群聊 group-1]" in page.text
    assert "[直播间 room-1]" in page.text

    rows = {row["type"]: row for row in page.data["ordered"]}
    assert rows["user"]["id"] == "5"
    assert rows["user"]["label"] == "用户"
    assert rows["voice"]["id"] == "5"
    assert rows["voice"]["target_type"] == "voice"
    assert rows["game"]["id"] == "5"
    assert rows["game"]["target_type"] == "game"
    assert rows["post"]["id"] == "10"

    # Issue 2: the exact syntax `s open <类型> <编号>` is advertised, so the
    # ambiguous bare `s open 5` path is not the documented way in.
    assert "s open <类型> <编号>" in page.actions
    assert "行首 [类型 id]" in page.text


def test_favorites_mark_unavailable_entries_and_block_opening() -> None:
    favorites = [
        {"id": 1, "target_type": "post", "target_id": "9", "target": {"id": "9", "title": "周末外拍"}},
        {"id": 6, "target_type": "post", "target_id": "CR3ZFVA7", "target": None},
    ]
    page = build_favorites(favorites, BADGES)

    assert "[收藏 1] [帖子 9]" in page.text
    # Issue 8: the unavailable entry has an explicit state and a real identity.
    assert "[收藏 6] [帖子 CR3ZFVA7] 内容不可用" in page.text
    assert "帖子已删除或无访问权限" in page.text
    assert "不可打开" in page.text

    ordered = {row["favorite_id"]: row for row in page.data["ordered"]}
    assert ordered[1]["openable"] is True
    assert ordered[6]["available"] is False
    assert ordered[6]["openable"] is False
    assert page.data["unavailable_count"] == 1
    assert "1 条内容不可用" in page.text


def test_cross_day_time_is_rendered_with_the_date() -> None:
    stamp = "2020-01-02T03:04:05+08:00"
    expected = datetime.fromisoformat(stamp).astimezone().strftime("%Y-%m-%d %H:%M")
    assert format_clock_with_date(stamp) == expected

    now = datetime.now().astimezone()
    assert format_clock_with_date(now.isoformat()) == now.strftime("%H:%M")

    conv = {"id": "c1", "type": "private", "peer": {"id": "peer1", "nickname": "小鹿"}}
    messages = [
        {"id": "m1", "sender_id": "peer1", "type": "text", "content": "晚安", "created_at": "2020-01-02T23:50:00+08:00", "seq": 1},
        {"id": "m2", "sender_id": "peer1", "type": "text", "content": "早", "created_at": "2020-01-03T00:02:00+08:00", "seq": 2},
    ]
    page = build_private_chat(conv, messages, BADGES)
    assert "2020-01-02 23:50" in page.text
    assert "2020-01-03 00:02" in page.text


def test_chat_marks_own_messages_and_hides_self_echo() -> None:
    # Issue 6: my own send must be labelled by direction ("我") and its inbound
    # echo must not appear as a second row.
    conv = {
        "id": "c1",
        "type": "private",
        "peer": {"id": "peer1", "nickname": "小鹿"},
        "current_user_id": "me1",
    }
    messages = [
        {"id": "m1", "sender_id": "me1", "type": "text", "content": "今晚开黑", "created_at": "2020-01-02T23:50:00+08:00", "seq": 1},
        {"id": "m2", "sender_id": "peer1", "type": "text", "content": "好", "created_at": "2020-01-02T23:51:00+08:00", "seq": 2},
        # Optimistic/echo copy of m1 without a server id or seq.
        {"sender_id": "me1", "type": "text", "content": "今晚开黑", "created_at": "2020-01-02T23:50:00+08:00"},
    ]
    page = build_private_chat(conv, messages, BADGES)
    assert "今晚开黑" in page.text
    assert page.text.count("今晚开黑") == 1
    # Direction label sits on the message header row, e.g. "23:50  我".
    assert any(line.strip().endswith("  我") for line in page.text.splitlines())


def test_profile_shows_user_id_status_and_readable_avatar() -> None:
    # Issue 5: identity/status/avatar must be readable, without contradictory
    # offline/online wording or a bare "已设置".
    user = {
        "id": "user-uuid",
        "short_id": "RR45PSKD",
        "nickname": "赩汐",
        "username": "xixi",
        "signature": "hi",
        "avatar": "https://cdn.example.com/media/m9/avatar.png",
        "online": False,
        "status": "auto",
    }
    content = {
        "posts": [{"id": 1, "title": "一"}, {"id": 9, "title": "九"}, {"id": 10, "title": "十"}],
    }
    page = build_profile(user, content, BADGES)

    assert "[RR45PSKD]" in page.text
    assert "账号在线状态（后端 presence）：离线" in page.text
    assert "自定义状态：自动" in page.text
    # The status bar "在线" is connection state, explicitly explained.
    assert "底部状态栏「在线」表示 CLI 与服务器连接正常" in page.text
    assert "[avatar] https://cdn.example.com/media/m9/avatar.png" in page.text
    assert "已设置" not in page.text

    # Issue 7: post rows keep the real ids, so `p open 2` cannot hit the wrong
    # post just because it is the second visible row.
    assert "[帖子 1] 一" in page.text
    assert "[帖子 9] 九" in page.text
    assert "[帖子 10] 十" in page.text
    assert "10. 十" not in page.text


def test_message_center_rows_use_ids_and_explicit_empty_state() -> None:
    conversations = [
        {
            "id": "c1",
            "type": "private",
            "title": "小鹿",
            "last_message": {
                "preview": "周末外拍",
                "created_at": "2020-01-02T14:32:00+08:00",
                "sender_name": "小鹿",
            },
        },
        {
            "id": "c2",
            "type": "private",
            "title": "夜航船",
            "last_message": {
                "preview": "（空消息）",
                "created_at": "2020-01-03T01:29:00+08:00",
            },
        },
        {"id": "g1", "type": "group", "title": "冰樱同好会", "last_message": None},
    ]
    page = build_messages(conversations, BADGES)

    assert "[私信 c1]" in page.text
    assert "[私信 c2]" in page.text
    assert "[群 g1]" in page.text
    assert "c1. " not in page.text
    assert "g1. " not in page.text
    # Cross-day windows carry the date on every row; no-message rows say so.
    assert "2020-01-02 14:32" in page.text
    assert "2020-01-03 01:29" in page.text
    assert "暂无消息" in page.text
    assert "--:--" not in page.text
    assert "（空消息）" not in page.text


def test_friend_row_has_copyable_id_and_single_status() -> None:
    page = build_messages(
        [],
        BADGES,
        tab="friends",
        friends=[
            {
                "id": "user-uuid",
                "short_id": "RR45PSKD",
                "nickname": "小鹿",
                "online": True,
                "display_status": "在线",
            }
        ],
    )
    assert "[用户 RR45PSKD]" in page.text
    assert "RR45PSKD." not in page.text
    assert "在线 · 在线" not in page.text


def test_empty_message_preview_is_explicit() -> None:
    # Issue 3: message centers must not print "（空消息）" for missing content.
    assert preview_for_message({}) == "暂无消息"
    assert preview_for_message({"content": ""}) == "暂无消息"
    assert preview_for_message({"content": "hi"}) == "hi"


@pytest.mark.parametrize("width", [80, 100])
def test_display_fixes_fit_narrow_widths(width: int) -> None:
    groups = [
        {
            "id": "V7XW8J8V",
            "name": "冰樱同好会",
            "last_message": {"preview": "周末外拍", "created_at": "2020-01-02T03:04:05+08:00"},
        }
    ]
    page = build_groups(groups, BADGES, width=width)
    for line in page.text.splitlines():
        assert len(line) <= width