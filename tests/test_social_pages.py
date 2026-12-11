"""Social page builder tests (posts/search/profile/favorites, sample dicts)."""
from __future__ import annotations

import re

from ayla_cli.pages.common import display_width
from ayla_cli.pages.favorites import build_favorites
from ayla_cli.pages.posts import (
    build_my_posts,
    build_post_detail,
    build_post_editor,
    build_posts_hub,
    build_user_posts,
)
from ayla_cli.pages.profile import (
    build_profile,
    build_profile_editor,
    build_profile_email,
    build_profile_password,
    build_profile_privacy,
    build_profile_show_content,
    build_profile_status,
    build_user_profile,
)
from ayla_cli.pages.search import build_search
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

POST_A = {
    "id": 9,
    "author": {"id": "u2", "username": "xiaolu", "nickname": "小鹿"},
    "author_id": "u2",
    "title": "周末的冰樱外拍",
    "body": "今天去公园拍了新照片，光线很好。",
    "visibility": "public",
    "group": None,
    "group_name": None,
    "allowed_group_names": [],
    "images": [
        {
            "id": 1,
            "media": {
                "media_id": "media-p1",
                "kind": "image",
                "mime_type": "image/jpeg",
                "status": "ready",
                "expired": False,
            },
        }
    ],
    "comment_count": 3,
    "view_count": 12,
    "is_author": False,
    "is_viewed": True,
    "created_at": "2026-12-03T20:14:00+08:00",
    "updated_at": "2026-12-03T20:14:00+08:00",
}

POST_B = {
    "id": 10,
    "author": {"id": "u1", "username": "ayla", "nickname": "阿狸"},
    "author_id": "u1",
    "title": "",
    "body": "今天天气不错，出去走走。",
    "visibility": "friends",
    "group": None,
    "group_name": None,
    "allowed_group_names": [],
    "images": [],
    "comment_count": 0,
    "view_count": 5,
    "is_author": True,
    "is_viewed": True,
    "created_at": "2026-12-02T09:00:00+08:00",
    "updated_at": "2026-12-02T09:00:00+08:00",
}

COMMENTS = [
    {
        "id": 1,
        "post_id": "9",
        "author": {"username": "alan", "nickname": "阿蓝"},
        "author_id": "u3",
        "body": "好看",
        "media_id": None,
        "media": None,
        "images": [],
        "reply_to": None,
        "is_author": False,
        "created_at": "2026-12-03T20:16:00+08:00",
    },
    {
        "id": 2,
        "post_id": "9",
        "author": {"username": "ayla", "nickname": "阿狸"},
        "author_id": "u1",
        "body": "谢谢",
        "media_id": None,
        "media": None,
        "images": [
            {
                "media_id": "media-c1",
                "kind": "image",
                "mime_type": "image/png",
                "status": "ready",
                "expired": False,
            }
        ],
        "reply_to": "1",
        "is_author": True,
        "created_at": "2026-12-03T20:18:00+08:00",
    },
]

USER = {
    "id": "u1",
    "username": "ayla",
    "nickname": "阿狸",
    "signature": "愿星光与你同在",
    "status": "auto",
    "online": True,
    "display_status": "在线",
    "date_joined": "2026-01-01T00:00:00+08:00",
    "show_content": True,
    "email": "ayla@example.com",
    "avatar": "/api/v1/media/avatar",
}

CONTENT = {
    "posts": [POST_A, POST_B],
    "live": {"id": 1, "title": "深夜电台", "owner_nickname": "阿狸"},
    "voice": {"id": "v1", "name": "闲聊房", "member_count": 2},
}

SEARCH_RESULTS = {
    "users": {
        "items": [
            {
                "id": "u2",
                "username": "xiaolu",
                "nickname": "小鹿",
                "signature": "拍照",
                "display_status": "在线",
            }
        ],
        "total": 1,
        "has_more": False,
        "next_cursor": None,
    },
    "groups": {
        "items": [
            {
                "id": "g1",
                "title": "星海旅团",
                "member_count": 128,
                "join_policy": "public",
                "is_member": True,
            }
        ],
        "total": 1,
        "has_more": False,
        "next_cursor": None,
    },
    "posts": {"items": [POST_A], "total": 1, "has_more": True, "next_cursor": "c1"},
    "lives": {
        "items": [
            {"id": 1, "title": "深夜电台", "owner_nickname": "阿狸", "status": "live", "viewer_count": 3}
        ],
        "total": 1,
        "has_more": False,
        "next_cursor": None,
    },
    "voices": {
        "items": [{"id": "v1", "name": "闲聊房", "owner_nickname": "阿狸", "member_count": 2}],
        "total": 1,
        "has_more": False,
        "next_cursor": None,
    },
    "games": {
        "items": [
            {"id": "g2", "name": "五子棋房", "owner": {"nickname": "阿蓝"}, "status": "waiting", "member_count": 2}
        ],
        "total": 1,
        "has_more": False,
        "next_cursor": None,
    },
}

FAVORITES = [
    {
        "id": 1,
        "user_id": "u1",
        "target_type": "post",
        "target_id": "9",
        "target": POST_A,
        "created_at": "2026-12-03T20:14:00+08:00",
    },
    {
        "id": 2,
        "user_id": "u1",
        "target_type": "message",
        "target_id": "m1",
        "target": {
            "id": "m1",
            "conversation_id": "c1",
            "sender_nickname": "小鹿",
            "type": "text",
            "content": "今晚开黑",
            "status": "sent",
            "seq": 10,
            "created_at": "2026-12-03T20:14:00+08:00",
        },
        "created_at": "2026-12-03T20:14:00+08:00",
    },
    {
        "id": 3,
        "user_id": "u1",
        "target_type": "live",
        "target_id": "1",
        "target": {"title": "深夜电台", "owner_nickname": "阿狸", "status": "live"},
        "created_at": "2026-12-03T20:14:00+08:00",
    },
    {
        "id": 4,
        "user_id": "u1",
        "target_type": "voice",
        "target_id": "v1",
        "target": {"name": "闲聊房", "owner_nickname": "阿狸", "member_count": 2},
        "created_at": "2026-12-03T20:14:00+08:00",
    },
    {
        "id": 5,
        "user_id": "u1",
        "target_type": "game",
        "target_id": "g2",
        "target": {"name": "五子棋房", "owner": {"nickname": "阿蓝"}, "status": "waiting", "member_count": 2},
        "created_at": "2026-12-03T20:14:00+08:00",
    },
    {
        "id": 6,
        "user_id": "u1",
        "target_type": "post",
        "target_id": "99",
        "target": None,
        "created_at": "2026-12-03T20:14:00+08:00",
    },
]

EXPECTED_POSTS_80 = "=== screen 0 | 14:22:03 | /posts ===\nAyla   主页   语音   直播   [帖子]   桌游       搜索   我\n帖子 · [全部]   热门   公开   好友   我的\n共 1 条帖子\n────────────────────────────────────────────────────────────────────────────────\n[帖子 9] 小鹿  12-03 20:14  [公开]\n    周末的冰樱外拍\n    今天去公园拍了新照片，光线很好。\n    [图片 m1]\n    评论 3 · 浏览 12\n────────────────────────────────────────────────────────────────────────────────\n已显示 1 条 · r 刷新\n筛选: p all|hot|public|friends|mine\n操作: p open <id> · p create · p all · p mine · p user <id> · r 刷新 · ? 帮助\n── 状态 ────────────────────────────────────────────────────────────────────────\n●私信 3   ●群 17(@2)   ●帖子 0   ●申请 4   14:22:03 在线\nAyla / 帖子 / 帖子"

def test_posts_hub_golden_80_columns() -> None:
    page = build_posts_hub([POST_A], BADGES, "all", 80)
    assert page.route == "/posts"
    assert page.title == "帖子"
    assert render_page(page, width=80) == EXPECTED_POSTS_80


def test_posts_hub_filters_and_dedicated_scopes() -> None:
    all_page = build_posts_hub([POST_A, POST_B], BADGES, "all")
    assert "帖子 · [全部]   热门   公开   好友   我的" in all_page.text
    assert "[帖子 9] 小鹿" in all_page.text and "[帖子 10] 阿狸" in all_page.text
    assert all_page.data["posts"][0]["id"] == 9
    assert all_page.data["posts"][1]["id"] == 10
    assert "p mine" in all_page.actions
    assert not any(action.startswith(("p comment", "p reply", "p edit", "p delete")) for action in all_page.actions)

    hot_page = build_posts_hub([POST_A], BADGES, "hot")
    assert "[热门]" in hot_page.text
    assert "[公开]" in build_posts_hub([POST_A], BADGES, "public").text
    assert "[好友]" in build_posts_hub([POST_B], BADGES, "friends").text

    mine_page = build_my_posts([POST_B], BADGES)
    assert mine_page.route == "/posts/mine"
    assert mine_page.title == "我的帖子"
    assert "我的帖子" in mine_page.text
    assert "p open <id>" in mine_page.actions and "p create" in mine_page.actions

    owner_page = build_user_posts(USER, [POST_A], BADGES)
    assert owner_page.route == "/user/u1/posts"
    assert owner_page.title == "阿狸的帖子"

    group_page = build_posts_hub([POST_A], BADGES, "all", group={"id": "g1", "title": "星海旅团"})
    assert group_page.route == "/group/g1/posts"
    assert "群「星海旅团」› 帖子" in group_page.text

    assert "还没有帖子" in build_posts_hub([], BADGES, "all").text
    assert "这个分类还没有帖子" in build_posts_hub([], BADGES, "hot").text


def test_user_posts_title_uses_name_or_id_label() -> None:
    named = build_user_posts({"id": "u2", "nickname": "小鹿"}, [POST_A], BADGES)
    assert named.title == "小鹿的帖子"
    assert "小鹿 的帖子" in named.text

    id_only = build_user_posts({"id": "9"}, [POST_A], BADGES)
    assert id_only.route == "/user/9/posts"
    assert id_only.title == "9的帖子"
    assert "9 的帖子" in id_only.text
    assert "用户的帖子" not in id_only.text
    assert "用户 的帖子" not in id_only.text
    assert "9 的帖子" in id_only.data["location"]

    labelled = build_user_posts({"id": "9"}, [POST_A], BADGES, label="小鹿")
    assert labelled.title == "小鹿的帖子"

    placeholder = build_user_posts({"id": "9", "nickname": "用户"}, [POST_A], BADGES)
    assert placeholder.title == "9的帖子"


def test_posts_hub_loading_error_and_no_ansi() -> None:
    page = build_posts_hub([], BADGES, "all", loading=True, error="网络错误")
    rendered = render_page(page, width=80)
    assert "正在加载…" in rendered
    assert "[错误] 网络错误" in rendered
    assert "可重试" in rendered
    assert "\x1b" not in rendered


def test_post_detail_comments_and_media_markers() -> None:
    post = dict(POST_A, is_author=True)
    page = build_post_detail(post, COMMENTS, BADGES, comment_total=2)
    assert page.route == "/posts/9"
    assert page.title == "帖子详情"
    assert page.data["is_author"] is True
    text = page.text
    assert "[[image:m1]]" in text
    assert "[[image:m2]]" in text
    assert text.index("[[image:m1]]") < text.index("[[image:m2]]")
    assert "回复 @阿蓝" in text
    assert "#1 阿蓝" in text and "#2 阿狸" in text
    assert "回复：p reply <评论ID> <内容>" in text
    assert "删除：p del-comment <评论ID>" in text
    assert "行首 # 后的数字就是评论 ID" in text
    assert "[可删除]" in text
    assert "作者：你 · 可编辑/删除" in text
    commands = [action for action in page.actions]
    assert any(action == "p comment" or action.startswith("p comment ") for action in commands)
    assert any(action == "p reply" or action.startswith("p reply ") for action in commands)
    assert "p edit" in commands and "p delete" in commands and "p delete --yes" in commands
    assert "p share --to <用户id|群id>" in commands
    assert "p del-comment <评论ID>" in commands
    assert "p del-comment <评论ID> --yes" in commands
    assert "p del-comment" in page.text
    assert "p share --to u2" in page.text and "p share --to g1" in page.text
    assert [media.ref for media in page.media] == ["m1", "m2"]
    assert [media.media_id for media in page.media] == ["media-p1", "media-c1"]

    rendered = render_page(page, width=80)
    assert "[图片 m1]" in rendered and "[图片 m2]" in rendered
    lowered = text.lower()
    assert "base64" not in lowered
    assert not re.search(r"[A-Za-z0-9+/]{120,}={0,2}", text)


def test_comment_rows_show_real_comment_ids_not_row_numbers() -> None:
    comments = [
        {"id": "14", "author": {"id": "u2", "nickname": "阿蓝"}, "body": "第一条", "is_author": True},
        {"id": "15", "author": {"id": "u3", "nickname": "阿狸"}, "body": "第二条"},
    ]
    page = build_post_detail(dict(POST_A, is_author=True), comments, BADGES)
    assert "#14 阿蓝" in page.text
    assert "#15 阿狸" in page.text
    assert "#1 阿蓝" not in page.text
    assert "p del-comment <评论ID>" in page.actions
    assert "p del-comment <评论ID>" in page.text
    assert "p del-comment <行号>" not in page.text


def test_post_detail_non_author_has_no_edit_delete() -> None:
    page = build_post_detail(POST_A, COMMENTS, BADGES)
    assert page.data["is_author"] is False
    assert "作者：你" not in page.text
    assert not any(action == "p edit" or action.startswith("p edit ") for action in page.actions)
    assert not any(action == "p delete" or action.startswith("p delete ") for action in page.actions)
    assert any(action.startswith("p comment") for action in page.actions)
    assert any(action.startswith("p share --to") for action in page.actions)


def test_post_detail_empty_comments() -> None:
    page = build_post_detail(POST_B, [], BADGES)
    assert "还没有评论" in page.text
    assert "p edit" in page.actions
    assert "p delete" in page.actions


def test_post_editor_create_and_edit_fields() -> None:
    create_page = build_post_editor(None, BADGES)
    assert create_page.route == "/posts/new"
    assert create_page.title == "发布帖子"
    assert create_page.data["mode"] == "create"
    assert "标题（必填）" in create_page.text
    assert "正文（必填）" in create_page.text
    assert "可见性: 公开" in create_page.text
    assert "图片/视频: 0/9" in create_page.text
    assert "p create" in create_page.actions
    assert "提交：p create --title <标题> --content <正文>" in create_page.text
    assert "可选：--visibility public|friends|group" in create_page.text

    edit_page = build_post_editor(POST_A, BADGES)
    assert edit_page.route == "/posts/9/edit"
    assert edit_page.data["mode"] == "edit"
    assert "周末的冰樱外拍" in edit_page.text
    assert "提交：p edit --title <标题> --content <正文>" in edit_page.text
    assert "p edit" in edit_page.actions


def test_search_history_empty_and_error() -> None:
    history_page = build_search("", {}, ["冰樱", "旅行"], BADGES)
    assert "历史搜索" in history_page.text
    assert "冰樱" in history_page.text and "旅行" in history_page.text
    assert "清空历史：s --clear-history" in history_page.text
    assert "s --clear-history" in history_page.actions

    no_history = build_search("", {}, [], BADGES)
    assert "暂无搜索历史" in no_history.text

    empty = build_search("无", {}, [], BADGES)
    assert "未找到「无」相关结果" in empty.text
    assert "换个关键词" in empty.text

    broken = build_search("无", None, [], BADGES, loading=True, error="网络错误")
    rendered = render_page(broken, width=80)
    assert "正在加载…" in rendered and "[错误] 网络错误" in rendered


def test_search_six_types_and_type_filter() -> None:
    page = build_search("冰樱", SEARCH_RESULTS, ["冰樱"], BADGES)
    for label in ("用户（1）", "群聊（1）", "帖子（1）", "直播间（1）", "语音房（1）", "桌游室（1）"):
        assert label in page.text
    assert len(page.data["ordered"]) == 6
    assert [row["type"] for row in page.data["ordered"]] == [
        "user",
        "group",
        "post",
        "live",
        "voice",
        "game",
    ]
    assert page.data["total"] == 6
    assert page.data["history"] == ["冰樱"]
    assert "s next" in page.actions

    only_posts = build_search("冰樱", SEARCH_RESULTS, [], BADGES, type_filter="post")
    assert len(only_posts.data["ordered"]) == 1
    assert only_posts.data["ordered"][0]["type"] == "post"
    assert "帖子（1）" in only_posts.text
    assert "用户（1）" not in only_posts.text


def test_profile_editor_submit_hint() -> None:
    page = build_profile_editor(USER, BADGES)
    assert page.route == "/profile/edit"
    assert page.title == "编辑资料"
    assert "昵称: 阿狸" in page.text
    assert "用户名: @ayla" in page.text
    assert "个性签名 (signature): 愿星光与你同在" in page.text
    assert "--bio 会映射到后端 signature 字段" in page.text
    assert "提交：me edit --nickname <昵称> --bio <签名>" in page.text
    assert "me edit" in page.actions
    assert all(not action.startswith("/") for action in page.actions)


def test_profile_content_and_privacy() -> None:
    page = build_profile(USER, CONTENT, BADGES)
    assert page.route == "/profile"
    assert page.title == "我"
    text = page.text
    assert "向他人展示内容: 开启" in text
    assert "隐私: 邮箱 ayla@example.com" in text
    assert "正在直播 · 深夜电台" in text
    assert "正在语音 · 闲聊房 · 2 人在麦" in text
    assert "帖子（2）" in text
    assert "桌游玩法即将上线" in text
    assert "me edit" in page.actions and "me privacy" in page.actions
    assert "fav" in page.actions
    assert len(page.data["content"]["posts"]) == 2

    empty = build_profile(USER, {"posts": []}, BADGES)
    assert "还没有发帖" in empty.text


def test_profile_show_content_uses_boolean_and_on_off() -> None:
    page = build_profile_show_content(USER, BADGES)
    assert page.route == "/profile/show-content"
    assert "当前: true" in page.text
    assert "可选: on / off（true / false）" in page.text
    assert "提交：me show-content on|off" in page.text

    off = build_profile_show_content({**USER, "show_content": False}, BADGES)
    assert "当前: false" in off.text


def test_profile_privacy_menu_hints() -> None:
    page = build_profile_privacy(USER, BADGES)
    assert page.route == "/profile/privacy"
    assert "当前邮箱: ayla@example.com" in page.text
    assert "提交：me email --email <新邮箱> --code <新邮箱验证码>" in page.text
    assert "提交：me password --code <邮箱验证码> --new <新密码>" in page.text
    assert "me email" in page.actions and "me password" in page.actions


def test_profile_password_form_hint() -> None:
    page = build_profile_password(USER, BADGES)
    assert page.route == "/profile/password"
    assert "绑定邮箱: ayla@example.com" in page.text
    assert "提交：me password --code <邮箱验证码> --new <新密码>" in page.text
    assert "me password" in page.actions


def test_profile_email_form_hint() -> None:
    page = build_profile_email(USER, BADGES)
    assert page.route == "/profile/email"
    assert "当前邮箱: ayla@example.com" in page.text
    assert "提交：me email --email <新邮箱> --code <新邮箱验证码>" in page.text
    assert "--current-code <当前邮箱验证码>" in page.text
    assert "me email" in page.actions


def test_profile_status_uses_chinese_labels() -> None:
    page = build_profile_status(USER, BADGES)
    assert page.route == "/profile/status"
    assert page.title == "我的状态"
    assert "当前状态: 自动" in page.text
    assert "可选: 自动 / 离开 / 勿扰 / 隐身" in page.text
    assert "提交：me status <自动|离开|勿扰|隐身>" in page.text
    assert "me status" in page.actions

    dnd = build_profile_status({**USER, "status": "dnd"}, BADGES)
    assert "当前状态: 勿扰" in dnd.text
    assert "auto" not in dnd.text


def test_user_profile_relations_and_content_guard() -> None:
    friend_user = dict(USER, id="u2", username="xiaolu", nickname="小鹿")
    friend = build_user_profile(friend_user, "friend", [POST_A], BADGES)
    assert friend.route == "/user/u2"
    assert friend.title == "小鹿的主页"
    assert "关系：好友" in friend.text
    assert "你们已是好友" in friend.text
    assert "user message u2" in friend.actions
    assert "他的内容 · 帖子（1）" in friend.text
    assert "收藏永不对外展示" in friend.text

    none = build_user_profile(friend_user, "none", [], BADGES)
    assert "你与对方还不是好友" in none.text
    assert "user friend u2" in none.actions and "user message u2" in none.actions

    pending_sent = build_user_profile(friend_user, "pending_sent", [], BADGES)
    assert "好友申请已发送" in pending_sent.text
    assert "user friend u2" not in pending_sent.actions

    pending_received = build_user_profile(friend_user, "pending_received", [], BADGES)
    assert "对方已向你发送好友申请" in pending_received.text
    assert "m requests" in pending_received.actions

    as_dict = build_user_profile(friend_user, {"relation": "friend"}, [POST_A], BADGES)
    assert "关系：好友" in as_dict.text

    blocked = build_user_profile({**friend_user, "show_content": False}, "friend", [], BADGES)
    assert "对方未开启内容展示" in blocked.text
    assert "暂时无法查看其帖子" in blocked.text
    assert "p user <id>" not in blocked.actions


def test_favorites_all_types_and_unavailable() -> None:
    page = build_favorites(FAVORITES, BADGES)
    assert page.route == "/favorites"
    assert page.title == "我的收藏"
    for label in ("[帖子 9]", "[消息 m1]", "[直播 1]", "[语音房 v1]", "[桌游房 g2]"):
        assert label in page.text
    assert "内容不可用" in page.text
    assert "[收藏 6] [帖子 99]" in page.text
    assert "帖子已删除或无访问权限" in page.text
    assert page.data["ordered"][-1]["openable"] is False
    assert [row["type"] for row in page.data["ordered"]] == [
        "post",
        "message",
        "live",
        "voice",
        "game",
        "post",
    ]
    assert page.data["ordered"][-1]["available"] is False
    assert page.data["total"] == 6
    for action in ("fav open <收藏id>", "fav remove <收藏id>", "fav --type <分类>"):
        assert action in page.actions

    live_only = build_favorites([FAVORITES[2]], BADGES, type_filter="live")
    assert len(live_only.data["ordered"]) == 1
    assert live_only.data["ordered"][0]["type"] == "live"

    empty = build_favorites([], BADGES)
    assert "这个分类还没有收藏" in empty.text


def test_social_page_contract_fields_and_rev() -> None:
    page = build_posts_hub([POST_A], BADGES, "all", rev=7)
    assert page.rev == 7
    assert page.status.private_unread == 3
    assert page.status.group_unread == 17
    assert page.status.mention_unread == 2
    assert page.status.requests == 4
    assert page.status.clock == "14:22:03"
    assert page.actions and page.text.startswith("=== screen 7 | 14:22:03 | /posts ===")


def test_social_widths_80_and_100_never_overflow() -> None:
    for width in (80, 100):
        pages = [
            build_posts_hub([POST_A, POST_B], BADGES, "all", width=width),
            build_my_posts([POST_B], BADGES, width=width),
            build_user_posts(USER, [POST_A], BADGES, width=width),
            build_post_detail(dict(POST_A, is_author=True), COMMENTS, BADGES, width=width),
            build_post_editor(None, BADGES, width=width),
            build_search("冰樱", SEARCH_RESULTS, ["冰樱", "旅行"], BADGES, width=width),
            build_favorites(FAVORITES, BADGES, width=width),
            build_profile(USER, CONTENT, BADGES, width=width),
            build_profile_editor(USER, BADGES, width=width),
            build_profile_status(USER, BADGES, width=width),
            build_profile_show_content(USER, BADGES, width=width),
            build_profile_password(USER, BADGES, width=width),
            build_profile_privacy(USER, BADGES, width=width),
            build_profile_email(USER, BADGES, width=width),
            build_user_profile(USER, "friend", [POST_A], BADGES, width=width),
        ]
        for page in pages:
            rendered = render_page(page, width=width)
            assert "\x1b" not in rendered
            assert "\x1b" not in page.text
            for line in rendered.splitlines():
                assert display_width(line) <= width, (width, page.route, line)


def test_social_actions_are_plain_and_layer_hint_is_singular() -> None:
    pages = [
        build_posts_hub([POST_A], BADGES, "all"),
        build_post_detail(dict(POST_A, is_author=True), COMMENTS, BADGES),
        build_post_editor(None, BADGES),
        build_search("冰樱", SEARCH_RESULTS, ["冰樱"], BADGES),
        build_favorites(FAVORITES, BADGES),
        build_profile(USER, CONTENT, BADGES),
        build_profile_editor(USER, BADGES),
        build_profile_status(USER, BADGES),
        build_profile_show_content(USER, BADGES),
        build_profile_password(USER, BADGES),
        build_profile_privacy(USER, BADGES),
        build_profile_email(USER, BADGES),
        build_user_profile(USER, "friend", [POST_A], BADGES),
    ]
    for page in pages:
        assert page.actions, page.route
        for action in page.actions:
            assert not action.startswith("/"), (page.route, action)
            if page.data.get("mode") not in ("create", "edit"):
                assert "--title" not in action, (page.route, action)
        assert render_repl_page(page, width=80).count("逐级叠加") == 1, page.route
        assert render_page(page, width=80).count("逐级叠加") == 0, page.route

    # Form pages must expose the real submit/cancel commands, including options.
    editor = build_post_editor(None, BADGES)
    assert "p create --title <标题> --content <正文>" in editor.actions
    assert "b 取消" in editor.actions