"""Runtime-level regressions behind the display fixes.

The page builders render the search rows and favorite states (covered in
``test_render_status_display.py``); these tests pin the runtime side: a typed
search reference must open the requested type instead of the first ambiguous
match, and an unavailable favorite must never reach its (deleted) target.
"""

from __future__ import annotations

import copy


def _search_fixture(client, *, same_id: bool = False):
    """Fake search payload; with ``same_id`` several groups share number 5."""

    def search_all(q, type_filter=None, cursor=None, limit=20):
        if same_id:
            return {
                "voices": [{"id": "5", "name": "语音五"}],
                "games": [{"id": "5", "name": "桌游五"}],
                "users": [copy.deepcopy(client.users["u2"])],
            }
        return {
            "users": [copy.deepcopy(client.users["u2"])],
            "posts": [copy.deepcopy(client.posts[0])],
        }

    client.search_all = search_all


def test_typed_search_reference_opens_the_named_type(tmp_path):
    from test_runtime_pages import make_runtime

    runtime, client, _ = make_runtime(tmp_path)
    try:
        _search_fixture(client)
        assert runtime.execute("s test").ok
        assert runtime.execute("s open game gm1").page.route == "/games/gm1"
        assert runtime.execute("s open voice v1").page.route == "/voice/v1"
        assert runtime.execute("s open gm1 --type game").page.route == "/games/gm1"
        assert runtime.execute("s open v1 --type voice").page.route == "/voice/v1"
        # The reported command used the plural spelling: `s open 5 --type games`.
        assert runtime.execute("s open gm1 --type games").page.route == "/games/gm1"
        assert runtime.execute("s open v1 --type voices").page.route == "/voice/v1"
        assert runtime.execute("s open game gm1 --type games").page.route == "/games/gm1"
    finally:
        runtime.close()


def test_same_number_across_types_requires_an_explicit_type(tmp_path):
    from test_runtime_pages import make_runtime

    runtime, client, _ = make_runtime(tmp_path)
    try:
        _search_fixture(client, same_id=True)
        assert runtime.execute("s test").ok

        plain = runtime.execute("s open 5")
        assert not plain.ok
        message = plain.error or ""
        assert "同时属于多种类型" in message
        # The error must name the alternatives, not silently pick the first one.
        assert "语音房" in message and "桌游室" in message

        typed = runtime.execute("s open 5 --type game")
        # The fake client has no game id 5, so a NOT_FOUND is expected; what
        # matters is that the voice branch is no longer chosen for us.
        assert "类型暂不支持" not in (typed.error or "")
        assert "语音房" not in (typed.error or "")
        accepted = runtime.execute("s open 5 --type games")
        assert "类型暂不支持" not in (accepted.error or "")
        assert "语音房" not in (accepted.error or "")
        clustered = runtime.execute("s open game 5")
        assert "类型暂不支持" not in (clustered.error or "")
    finally:
        runtime.close()


def test_unavailable_favorite_cannot_be_opened(tmp_path):
    from test_runtime_pages import make_runtime

    runtime, client, _ = make_runtime(tmp_path)
    try:
        client.favorites[0]["available"] = False
        client.favorites[0]["unavailable_reason"] = "帖子已删除"
        page = runtime.execute("fav").page
        rows = {row["id"]: row for row in page.data["items"]}
        assert rows["fav1"]["available"] is False

        result = runtime.execute("fav open fav1")
        assert not result.ok
        assert "收藏不可用" in (result.error or "")
        assert "帖子已删除" in (result.error or "")
    finally:
        runtime.close()