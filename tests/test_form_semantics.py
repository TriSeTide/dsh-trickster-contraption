"""Form validation, draft retention and dangerous-action confirmation pages."""
from __future__ import annotations

from ayla_cli.pages.games import build_game_create, build_game_room
from ayla_cli.pages.group import build_group_scene
from ayla_cli.pages.messages import build_friends, build_messages
from ayla_cli.pages.posts import build_post_editor
from ayla_cli.pages.profile import build_profile_editor
from ayla_cli.pages.voice import build_voice_create, build_voice_room

BADGES = {
    "private_unread": 0,
    "group_unread": 0,
    "mention_unread": 0,
    "friend_requests": 0,
    "group_invites": 0,
    "join_requests_pending": 0,
    "connection": "online",
    "clock": "14:22:03",
}

USER = {
    "id": "u1",
    "nickname": "小鹿",
    "username": "deer",
    "signature": "old bio",
    "avatar": "https://example.test/old.png",
}


def test_post_editor_keeps_draft_and_shows_real_submit_command() -> None:
    page = build_post_editor(
        None, BADGES, values={"title": "测试标题"},
        error="正文必填，帖子未发布；已填字段已保留。",
    )
    assert page.error == "正文必填，帖子未发布；已填字段已保留。"
    assert "标题（必填）: 测试标题" in page.text
    assert "正文（必填）: 未填写" in page.text
    assert "p create --title <标题> --content <正文>" in page.actions
    assert "b 取消" in page.actions
    assert "引号" in page.text


def test_voice_create_keeps_draft_and_reports_name_error() -> None:
    page = build_voice_create(
        {"visibility": "friends"},
        BADGES,
        error="名称必填，语音房未创建；已填字段已保留。",
    )
    assert page.error == "名称必填，语音房未创建；已填字段已保留。"
    assert "名称（必填）: （未填写）" in page.text
    assert "可见范围: 好友" in page.text
    assert "v create --name <名称>" in page.actions
    assert "b 取消" in page.actions


def test_voice_create_group_visibility_requires_group_when_missing() -> None:
    page = build_voice_create({"name": "群聊房", "visibility": "group"}, BADGES)
    assert "群可见必填，当前缺失" in page.text
    assert "可见范围=群可见时必须填写 --group" in page.text


def test_voice_create_group_visibility_accepts_group_option() -> None:
    page = build_voice_create(
        {"name": "夜聊", "visibility": "group", "group": "g1"}, BADGES
    )
    assert "群可见必填，当前缺失" not in page.text
    assert "可见群: g1" in page.text


def test_game_create_group_visibility_requires_group_when_missing() -> None:
    page = build_game_create({"name": "狼人杀", "visibility": "group"}, BADGES)
    assert "群可见必填，当前缺失" in page.text
    assert "g create --name <名称>" in page.actions


def test_game_create_group_visibility_accepts_group_option() -> None:
    page = build_game_create(
        {"name": "狼人杀", "visibility": "group", "group": "g1"}, BADGES
    )
    assert "群可见必填，当前缺失" not in page.text
    assert "可见群: g1" in page.text


def test_profile_editor_keeps_failed_values_and_lists_avatar_actions() -> None:
    page = build_profile_editor(
        USER,
        BADGES,
        values={"nickname": "新昵称", "bio": "新签名"},
        error="保存失败：昵称已被占用",
    )
    assert page.error == "保存失败：昵称已被占用"
    assert "昵称: 新昵称" in page.text
    assert "个性签名 (signature): 新签名" in page.text
    assert "me edit --avatar <URL>" in page.actions
    assert "me edit --avatar-image <路径>" in page.actions


def test_voice_room_owner_actions_require_confirmation() -> None:
    room = {"id": "v1", "name": "夜聊", "owner_id": "u1", "mine": True, "joined": True}
    page = build_voice_room(room, [], [], BADGES)
    text = page.text
    assert "v leave --yes" in text
    assert "v kick <用户id> --yes" in text
    assert "v transfer <用户id> --yes" in text
    assert "v delete --yes" in text


def test_game_room_owner_actions_require_confirmation() -> None:
    room = {"id": "g1", "name": "狼人杀", "owner_id": "u1", "is_owner": True, "joined": True}
    page = build_game_room(room, [], BADGES)
    assert "g leave --yes" in page.text
    assert "g kick <用户id> --yes" in page.text
    assert "g delete --yes" in page.text


def test_friends_page_mentions_remove_confirmation() -> None:
    page = build_friends(
        [{"id": "u2", "nickname": "阿蓝", "username": "blue"}], BADGES
    )
    assert "m remove <用户id> --yes" in page.text


def test_message_remove_wording_separates_hide_and_friend_delete() -> None:
    friends_page = build_friends(
        [{"id": "u2", "nickname": "阿蓝", "username": "blue"}], BADGES
    )
    friends_text = friends_page.text.replace("\n", "")
    assert "好友页删除好友需确认" in friends_text
    assert "消息列表仅移除（隐藏）会话" not in friends_text

    chat_page = build_messages([], BADGES, tab="chat")
    assert "好友页删除好友需确认" in chat_page.text.replace("\n", "")
    assert "消息列表仅移除（隐藏）会话" not in chat_page.text.replace("\n", "")


def test_group_info_only_offers_actions_allowed_by_role() -> None:
    member = {"id": "g1", "title": "猫猫教", "my_role": "member", "member_count": 1}
    page = build_group_scene(member, "info", {"conv": member, "members": []}, BADGES)
    assert "gr leave" in page.text
    assert "gr kick" not in page.text

    owner = dict(member, my_role="owner")
    page = build_group_scene(owner, "info", {"conv": owner, "members": []}, BADGES)
    assert "gr kick <用户id>" in page.text
    assert "gr transfer <用户id>" in page.text
    assert "gr dissolve <群id>" in page.text
