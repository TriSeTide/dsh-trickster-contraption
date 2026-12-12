"""Regression tests for navigation and command semantics.

Covers the measured issues:

1. ``m open <user id>`` must open a private chat on every page (never a row
   index, never raw HTML).
2. Bare ``open <id>`` resolves by object id even on ``/voice/studio``.
3. ``b`` follows the breadcrumb, not browser history.
4. Help short aliases (``? p`` / ``? m`` / ...) work and match page actions.
5. ``st`` returns only the status bar and keeps the current page.
6. ``wait`` reports an explicit timeout / new-change result.
7. Page actions use real object ids, not a ``<会话id>`` placeholder.
"""
from __future__ import annotations

import copy

from test_runtime_pages import FakeClient, FakePageFactory, make_runtime

from ayla_cli.models import Page
from ayla_cli.runtime.commands import parse
from ayla_cli.runtime.help import help_text


def test_m_open_user_id_always_opens_private_chat(tmp_path):
    runtime, client, factory = make_runtime(tmp_path)
    try:
        runtime.execute("h")
        # A post/profile page must not redefine the argument as "current page
        # target".  The user id stays a user id.
        runtime._state.current = Page(
            route="/posts/p1",
            title="帖子",
            data={"view": "post", "post": {"id": "p1", "author": {"id": "u2"}}},
        )
        result = runtime.execute("m open u2")
        assert result.ok, result.error
        assert result.page.route == "/chat/c1"

        # Friends page used to treat the id as a 1-based row index.
        assert runtime.execute("m friends").page.route == "/messages/friends"
        result = runtime.execute("m open u2")
        assert result.ok, result.error
        assert result.page.route == "/chat/c1"

        # Explicit row-index navigation remains available under `mf open`.
        result = runtime.execute("mf open 1")
        assert result.ok, result.error
        assert result.page.route == "/chat/c1"
    finally:
        runtime.close()


def test_numeric_open_on_posts_page_keeps_post_meaning(tmp_path):
    client = FakeClient()
    client.posts.append({"id": "10", "title": "数字帖子", "content": "正文", "author": {"id": "u2"}})
    client.privates.append({"id": "10", "type": "private", "title": "同名会话"})
    runtime, client, factory = make_runtime(tmp_path, client)
    try:
        assert runtime.execute("p mine").page.route == "/posts/mine"
        result = runtime.execute("open 10")
        assert result.ok, result.error
        assert result.page.route == "/posts/10"
    finally:
        runtime.close()


def test_bare_open_user_id_on_voice_studio(tmp_path):
    runtime, client, factory = make_runtime(tmp_path)
    try:
        result = runtime.execute("v studio")
        assert result.ok, result.error
        assert result.page.route == "/voice/studio"
        result = runtime.execute("open u2")
        assert result.ok, result.error
        assert result.page.route == "/user/u2"
    finally:
        runtime.close()


def test_back_follows_breadcrumb_not_history(tmp_path):
    runtime, client, factory = make_runtime(tmp_path)
    try:
        assert runtime.execute("gr open g1 voice").page.route == "/group/g1/voice"
        assert runtime.execute("b").page.route == "/group/g1/chat"
        assert runtime.execute("b").page.route == "/groups"
        assert runtime.execute("b").page.route == "/home"

        assert runtime.execute("p").page.route == "/posts"
        assert runtime.execute("p open p1").page.route == "/posts/p1"
        assert runtime.execute("b").page.route == "/posts"

        assert runtime.execute("chats").page.route == "/messages"
        assert runtime.execute("chats open u2").page.route == "/chat/c1"
        assert runtime.execute("b").page.route == "/messages"

        assert runtime.execute("h").page.route == "/home"
        assert runtime.execute("s 小鹿").page.route == "/search"
        assert runtime.execute("b").page.route == "/home"

        # Search returns to its source page, not a fixed tab.
        assert runtime.execute("gr open g1 chat").page.route == "/group/g1/chat"
        assert runtime.execute("s 小鹿").page.route == "/search"
        assert runtime.execute("b").page.route == "/group/g1/chat"
    finally:
        runtime.close()


def test_help_short_aliases_and_no_duplicate_common(tmp_path):
    runtime, client, factory = make_runtime(tmp_path)
    try:
        for alias in ("p", "m", "s", "v", "l", "g", "gr", "me", "fav"):
            result = runtime.execute(f"? {alias}")
            assert result.ok, (alias, result.error)
            assert "帮助主题" not in result.page.text
        common = help_text("common")
        assert common.count("通用") == 1
        assert "当前页面路径可作逐级命令前缀" in common
        assert "m open <用户id> text <内容>" in common
        # Help topics and page action rows must agree on destructive/basic
        # actions.
        assert "m pin" in help_text("m")
        assert "m unpin" in help_text("m")
        assert "m remove" in help_text("m")
        assert "m remove <用户id> --yes" in help_text("m")
        remove_help = [line for line in help_text("m").splitlines() if "m remove" in line]
        assert any("删除好友" in line and "隐藏会话" in line for line in remove_help), remove_help
        assert "p share" in help_text("p")
        assert "p del-comment" in help_text("p")
        assert "p comment --image" in help_text("p")
        assert "gr edit" in help_text("gr")
        assert "gr edit <群id> [--name ...] [--description ...]" in help_text("gr")
        assert "v leave --yes" in help_text("v")
        assert "g leave --yes" in help_text("g")
        assert "gr members" in help_text("gr")
        assert "gr policy" in help_text("gr")
        assert "gr create" in help_text("gr")
        assert "gr pin" in help_text("gr") and "gr unpin" in help_text("gr")
        assert "gr join" in help_text("gr")
        assert "gr requests" in help_text("gr")
        # The same actions must be reachable from the page action row.
        post_actions = runtime.execute("p open p1").page.actions
        assert any("p comment --image" in str(action) for action in post_actions)
        message_actions = runtime.execute("m").page.actions
        for action in ("m pin", "m unpin", "m remove"):
            assert any(str(row).startswith(action) for row in message_actions), action
    finally:
        runtime.close()


def test_group_edit_short_form_and_option_aliases(tmp_path):
    runtime, client, factory = make_runtime(tmp_path)
    try:
        page = runtime.execute("gr edit g1").page
        assert page.route == "/group/g1/edit"
        assert page.data["view"] == "group_edit"
        assert "gr edit g1 --name" in page.text
        assert "gr edit g1 --description" in page.text
        assert runtime.execute("b").page.route == "/group/g1/info"

        calls = []
        client.patch_conversation = lambda conv_id, fields: calls.append(
            (str(conv_id), dict(fields))
        ) or {}
        page = runtime.execute("gr edit g1 --name 新群名 --description 新公告").page
        assert calls[-1] == ("g1", {"title": "新群名", "announcement": "新公告"})
        assert page.route == "/group/g1/info"
        assert "群资料已更新" in page.text
    finally:
        runtime.close()


def test_status_returns_only_status_bar_and_keeps_page(tmp_path):
    runtime, client, factory = make_runtime(tmp_path)
    try:
        assert runtime.execute("h").page.route == "/home"
        before = runtime.read()
        result = runtime.execute("st")
        assert result.ok
        assert result.page.route == before.route
        assert result.page.data["status_only"] is True
        assert result.page.data["keep_current"] is True
        assert result.page.text == result.page.status.render()
        assert runtime.read().route == before.route
        assert runtime.read().rev == before.rev
    finally:
        runtime.close()


def test_wait_timeout_has_explicit_feedback(tmp_path):
    runtime, client, factory = make_runtime(tmp_path)
    try:
        runtime.execute("h")
        result = runtime.execute("wait --timeout 10ms")
        assert result.ok
        assert result.page.data["wait_timed_out"] is True
        assert "等待超时" in result.page.text
    finally:
        runtime.close()


def test_page_actions_have_no_session_placeholder(tmp_path):
    runtime, client, factory = make_runtime(tmp_path)
    try:
        pages = [
            runtime.execute("h").page,
            runtime.execute("p open p1").page,
            runtime.execute("v open v1").page,
            runtime.execute("m open u2").page,
            runtime.execute("gr open g1 info").page,
        ]
        for page in pages:
            assert "<会话" not in page.text
            for action in page.actions:
                assert "<会话" not in str(action), (page.route, action)
    finally:
        runtime.close()


def test_search_opens_typed_references(tmp_path):
    runtime, client, factory = make_runtime(tmp_path)
    try:
        assert runtime.execute("s open game gm1").page.route == "/games/gm1"
        assert runtime.execute("s open voice v1").page.route == "/voice/v1"
        assert runtime.execute("s open gm1 --type games").page.route == "/games/gm1"
    finally:
        runtime.close()


def test_search_ambiguous_number_lists_types_and_needs_type(tmp_path):
    runtime, client, factory = make_runtime(tmp_path)
    try:
        def fake_search(q, type_filter=None, cursor=None, limit=20):
            return {
                "voices": [{"id": "5", "name": "语音房五"}],
                "games": [{"id": "5", "name": "桌游室五"}],
                "has_more": False,
                "next_cursor": None,
            }

        client.search_all = fake_search
        runtime.execute("s 5")
        result = runtime.execute("s open 5")
        assert result.ok is False
        assert result.page.data["error_code"] == "INVALID_COMMAND"
        assert "同时属于多种类型" in result.error
        assert "s open voice 5" in result.error
        assert "s open game 5" in result.error
    finally:
        runtime.close()


def test_unavailable_favorite_reports_not_found(tmp_path):
    runtime, client, factory = make_runtime(tmp_path)
    try:
        client.favorites = copy.deepcopy(client.favorites)
        client.favorites[0]["available"] = False
        client.favorites[0]["reason"] = "原帖已删除"
        result = runtime.execute("fav open fav1")
        assert result.ok is False
        assert result.page.data["error_code"] == "NOT_FOUND"
        assert "收藏不可用" in result.error
    finally:
        runtime.close()


def test_post_edit_form_can_submit_from_form_route(tmp_path):
    runtime, client, factory = make_runtime(tmp_path)
    try:
        assert runtime.execute("p open p1").page.route == "/posts/p1"
        assert runtime.execute("p edit").page.route == "/posts/p1/edit"
        result = runtime.execute("p edit --title 新标题 --content 新正文")
        assert result.ok, result.error
        assert result.page.route == "/posts/p1"
        updates = [call for call in client.calls if call[0] == "update_post"]
        assert updates
        assert updates[-1][2]["title"] == "新标题"
        assert updates[-1][2]["content"] == "新正文"
    finally:
        runtime.close()


def test_unquoted_text_option_keeps_whole_value():
    parsed = parse("p create --content 这是Ayla CLI测试内容，稍后删除")
    assert parsed.options["content"] == "这是Ayla CLI测试内容，稍后删除"
    parsed = parse("p create --title 标题 --content 第一段 第二段")
    assert parsed.options["title"] == "标题"
    assert parsed.options["content"] == "第一段 第二段"


def test_messages_remove_requires_confirmation(tmp_path):
    runtime, client, factory = make_runtime(tmp_path)
    try:
        assert runtime.execute("m friends").page.route == "/messages/friends"
        preview = runtime.execute("m remove u2")
        assert preview.ok
        assert "确认" in preview.page.text
        assert not [call for call in client.calls if call[0] == "delete_friend"]
        done = runtime.execute("m remove u2 --yes")
        assert done.ok, done.error
        assert [call for call in client.calls if call[0] == "delete_friend"]
    finally:
        runtime.close()
