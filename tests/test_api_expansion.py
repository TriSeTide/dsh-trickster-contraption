"""Phase 2 API expansion tests (httpx.MockTransport, no server)."""
from __future__ import annotations

import json
from pathlib import Path

import httpx
import pytest

from ayla_cli.api.auth import SessionStore
from ayla_cli.api.client import AylaClient
from ayla_cli.errors import ApiError, AuthError


def make_client(tmp_path: Path, handler) -> AylaClient:
    return AylaClient(
        base_url="http://api.test",
        token_path=tmp_path / "session.json",
        transport=httpx.MockTransport(handler),
    )


def seed_session(tmp_path: Path, access="a1", refresh="r1", user=None) -> Path:
    path = tmp_path / "session.json"
    SessionStore(path).save(
        {"access": access, "refresh": refresh, "user": user or {"id": "1"}}
    )
    return path


def body_json(request: httpx.Request):
    raw = request.content or b""
    if not raw:
        return None
    return json.loads(raw.decode("utf-8"))


def q(request: httpx.Request) -> dict[str, str]:
    return {key: value for key, value in request.url.params.items()}


def envelope(rows=None, total=None, has_more=False, next_cursor=None):
    rows = rows or []
    return {
        "results": rows,
        "total": len(rows) if total is None else total,
        "has_more": has_more,
        "next_cursor": next_cursor,
    }


# ---------------------------------------------------------------------------
# Posts
# ---------------------------------------------------------------------------
def test_posts_list_filters_and_envelope(tmp_path):
    seed_session(tmp_path)
    seen = []

    def handler(request: httpx.Request):
        seen.append((request.method, request.url.path, q(request)))
        return httpx.Response(200, json=envelope(
            [{"id": 1, "view_count": 2}, {"id": 2, "view_count": 9}],
            total=2,
        ))

    with make_client(tmp_path, handler) as client:
        page = client.list_posts()
        assert page["results"][0]["id"] == 1
        assert page["total"] == 2
        assert page["has_more"] is False
        client.list_posts(filter="public", owner="u9", cursor="next", limit=5)
        client.list_posts(filter="mine")
        client.list_posts(group=7)
        hot = client.list_posts(filter="hot")

    assert seen[0][1] == "/api/v1/posts/"
    assert seen[0][2] == {"limit": "20"}
    assert seen[1][2] == {
        "limit": "5",
        "cursor": "next",
        "visibility": "public",
        "owner": "u9",
    }
    assert seen[2][2] == {"limit": "20", "scope": "mine"}
    assert seen[3][2] == {"limit": "20", "scope": "group:7"}
    assert [row["id"] for row in hot["results"]] == [2, 1]


def test_posts_content_alias_normalizes_to_body(tmp_path):
    seed_session(tmp_path)
    bodies = []

    def handler(request: httpx.Request):
        bodies.append(body_json(request))
        return httpx.Response(200, json={"id": 1})

    with make_client(tmp_path, handler) as client:
        client.create_post({"title": "t", "content": "post body"})
        client.update_post(1, {"content": "edited"})
        client.create_comment(1, {"content": "comment body", "reply_to": 2})

    assert bodies[0] == {"title": "t", "body": "post body"}
    assert bodies[1] == {"body": "edited"}
    assert bodies[2] == {"body": "comment body", "reply_to": 2}


def test_posts_crud_comments_and_views(tmp_path):
    seed_session(tmp_path)
    records = []

    def handler(request: httpx.Request):
        records.append((request.method, request.url.path, body_json(request), q(request)))
        path = request.url.path
        if request.method == "GET" and path == "/api/v1/posts/5/":
            return httpx.Response(200, json={"id": 5, "body": "hello"})
        if request.method == "POST" and path == "/api/v1/posts/":
            return httpx.Response(201, json={"id": 6, "body": "new"})
        if request.method == "PATCH" and path == "/api/v1/posts/5/":
            return httpx.Response(200, json={"id": 5, "title": "t"})
        if request.method == "DELETE" and path == "/api/v1/posts/5/":
            return httpx.Response(200, json={"deleted": True})
        if request.method == "GET" and path == "/api/v1/posts/5/comments/":
            return httpx.Response(200, json=envelope([{"id": 1, "body": "c"}]))
        if request.method == "POST" and path == "/api/v1/posts/5/comments/":
            return httpx.Response(201, json={"id": 2, "body": "reply"})
        if request.method == "DELETE" and path == "/api/v1/posts/comments/9/":
            return httpx.Response(200, json={"deleted": True})
        if request.method == "POST" and path == "/api/v1/posts/views/":
            return httpx.Response(200, json={"updated": {"5": 3}})
        return httpx.Response(404, json={"detail": "unexpected"})

    with make_client(tmp_path, handler) as client:
        assert client.get_post(5)["body"] == "hello"
        assert client.create_post("new body")["body"] == "new"
        assert client.update_post(5, {"title": "t"})["title"] == "t"
        assert client.delete_post(5)["deleted"] is True
        comments = client.list_comments(5, cursor="c1", limit=10)
        assert comments["results"][0]["body"] == "c"
        client.create_comment(5, "reply")
        client.delete_comment(5, 9)
        assert client.record_post_view(5)["updated"]["5"] == 3

    assert records[1][2] == {"body": "new body"}
    assert records[2][2] == {"title": "t"}
    assert records[5][2] == {"body": "reply"}
    assert records[6][1] == "/api/v1/posts/comments/9/"
    assert records[7][2] == {"post_ids": ["5"]}


def test_open_private_conversation(tmp_path):
    seed_session(tmp_path)
    seen = []

    def handler(request: httpx.Request):
        seen.append((request.method, request.url.path, body_json(request)))
        assert request.url.path == "/api/v1/chat/conversations/private/"
        return httpx.Response(
            200,
            json={"id": "c9", "type": "private", "title": "小鹿", "peer": {"id": "u2"}},
        )

    with make_client(tmp_path, handler) as client:
        result = client.open_private_conversation("u2")
        assert result["id"] == "c9"
        assert result["type"] == "private"
        assert result["peer"]["id"] == "u2"

    assert seen == [
        ("POST", "/api/v1/chat/conversations/private/", {"user_id": "u2"})
    ]


def test_group_management_methods(tmp_path):
    seed_session(tmp_path)
    records = []

    def handler(request: httpx.Request):
        records.append((request.method, request.url.path, body_json(request)))
        path = request.url.path
        if path == "/api/v1/chat/conversations/group/":
            return httpx.Response(201, json={"id": "g9", "title": "新群"})
        if request.method == "PATCH" and path == "/api/v1/chat/conversations/g1/":
            return httpx.Response(200, json={"id": "g1", "title": "改名"})
        if path == "/api/v1/chat/conversations/g1/pin/":
            return httpx.Response(200, json={"pinned": True})
        if request.method == "POST" and path == "/api/v1/chat/conversations/g1/members/":
            return httpx.Response(200, json={"id": "g1", "member_count": 5})
        if request.method == "DELETE" and path == "/api/v1/chat/conversations/g1/members/u2/":
            return httpx.Response(204)
        if request.method == "PATCH" and path == "/api/v1/chat/conversations/g1/members/u2/role/":
            return httpx.Response(200, json={"id": "g1"})
        if path == "/api/v1/chat/conversations/g1/transfer-owner/":
            return httpx.Response(200, json={"id": "g1"})
        if path == "/api/v1/chat/conversations/g1/leave/":
            return httpx.Response(200, json={"left": True})
        if request.method == "DELETE" and path == "/api/v1/chat/conversations/g1/dissolve/":
            return httpx.Response(200, json={"deleted": True})
        if path == "/api/v1/chat/conversations/g1/join-requests/":
            return httpx.Response(201, json={"id": 5, "status": "pending"})
        return httpx.Response(404, json={"detail": "unexpected"})

    with make_client(tmp_path, handler) as client:
        assert client.create_group_conversation("新群", ["u2", 3])["id"] == "g9"
        assert client.patch_conversation("g1", {"title": "改名"})["title"] == "改名"
        assert client.toggle_pin_conversation("g1", True)["pinned"] is True
        assert client.add_members("g1", ["u2", "u3"])["id"] == "g1"
        assert client.remove_member("g1", "u2") == {}
        assert client.set_member_role("g1", "u2", "admin")["id"] == "g1"
        assert client.transfer_group_owner("g1", "u2")["id"] == "g1"
        assert client.leave_group("g1")["left"] is True
        assert client.dissolve_group("g1")["deleted"] is True
        assert client.apply_to_group("g1", "想加入")["status"] == "pending"

    assert records[0][1] == "/api/v1/chat/conversations/group/"
    assert records[0][2] == {"title": "新群", "member_ids": ["u2", "3"]}
    assert records[1][2] == {"title": "改名"}
    assert records[2][2] == {"pinned": True}
    assert records[3][2] == {"user_ids": ["u2", "u3"]}
    assert records[4][1].endswith("/members/u2/")
    assert records[5][2] == {"role": "admin"}
    assert records[6][2] == {"user_id": "u2"}
    assert records[8][1].endswith("/dissolve/")
    assert records[9][2] == {"message": "想加入"}


def test_subgroup_management_methods(tmp_path):
    seed_session(tmp_path)
    records = []

    def handler(request: httpx.Request):
        records.append((request.method, request.url.path, body_json(request), q(request)))
        if request.url.path == "/api/v1/chat/conversations/g1/subgroups/":
            if request.method == "GET" and q(request):
                return httpx.Response(
                    200,
                    json={
                        **envelope([{"id": "s1", "name": "组1"}], total=1),
                        "default": {"id": "s0", "name": "默认组", "is_default": True},
                    },
                )
            if request.method == "GET":
                return httpx.Response(200, json=[{"id": "s1", "name": "组1"}])
            return httpx.Response(201, json={"id": "s9", "name": "新组"})
        if request.url.path == "/api/v1/chat/conversations/g1/subgroups/s1/":
            if request.method == "GET":
                return httpx.Response(200, json={"id": "s1", "name": "组1"})
            if request.method == "PATCH":
                return httpx.Response(200, json={"id": "s1", "name": "改名", "muted": True})
            return httpx.Response(200, json={"detail": "子群已删除"})
        if request.url.path == "/api/v1/chat/conversations/g1/subgroups/s1/read/":
            return httpx.Response(200, json={"marked": 3, "marked_seqs": [1, 2, 3]})
        return httpx.Response(404, json={"detail": "unexpected"})

    with make_client(tmp_path, handler) as client:
        legacy = client.list_subgroups("g1")
        assert legacy == [{"id": "s1", "name": "组1"}]
        page = client.list_subgroups_page("g1", cursor="c1", limit=5)
        assert page["results"][0]["id"] == "s1"
        assert page["default"]["id"] == "s0"
        assert client.get_subgroup("g1", "s1")["name"] == "组1"
        assert client.create_subgroup("g1", "新组")["id"] == "s9"
        assert client.update_subgroup("g1", "s1", name="改名", muted=True)["muted"] is True
        assert client.delete_subgroup("g1", "s1")["detail"] == "子群已删除"
        assert client.mark_subgroup_read("g1", "s1")["marked"] == 3

    assert records[1][3] == {"pagination": "cursor", "limit": "5", "cursor": "c1"}
    assert records[3][2] == {"name": "新组"}
    assert records[4][2] == {"name": "改名", "muted": True}
    assert records[5][1].endswith("/subgroups/s1/")
    assert records[6][1].endswith("/subgroups/s1/read/")


def test_conversation_members_page(tmp_path):
    seed_session(tmp_path)
    seen = []

    def handler(request: httpx.Request):
        seen.append((request.method, request.url.path, q(request)))
        return httpx.Response(200, json=envelope([{"id": "m1", "user": {"id": "u2"}}], total=1))

    with make_client(tmp_path, handler) as client:
        page = client.list_conversation_members("g1")
        assert page["results"][0]["user"]["id"] == "u2"
        client.list_conversation_members("g1", cursor="c1", limit=50, exclude_self=True, q="a")

    assert seen[0][1] == "/api/v1/chat/conversations/g1/members/"
    assert seen[0][2] == {"pagination": "cursor", "limit": "30"}
    assert seen[1][2] == {
        "pagination": "cursor",
        "limit": "50",
        "cursor": "c1",
        "exclude_self": "1",
        "q": "a",
    }


# ---------------------------------------------------------------------------
# Voice
# ---------------------------------------------------------------------------
def test_voice_directory_filters_and_envelope(tmp_path):
    seed_session(tmp_path)
    seen = []

    def handler(request: httpx.Request):
        seen.append((request.method, request.url.path, q(request)))
        return httpx.Response(200, json=[{"id": "7", "name": "room"}])

    with make_client(tmp_path, handler) as client:
        page = client.list_voice_rooms()
        assert page["results"][0]["name"] == "room"
        client.list_voice_rooms(filter="active", group=3)
        client.list_voice_rooms(filter="mine")
        client.list_voice_rooms(filter="public", cursor="c1", limit=5)

    assert seen[0][2] == {"limit": "20"}
    assert seen[1][2] == {"limit": "20", "scope": "group:3", "occupied": "1"}
    assert seen[2][2] == {"limit": "20", "owner": "1"}
    assert seen[3][2] == {
        "limit": "5",
        "cursor": "c1",
        "visibility": "public",
    }


def test_voice_room_actions_and_chat(tmp_path):
    seed_session(tmp_path)
    records = []

    def handler(request: httpx.Request):
        records.append((request.method, request.url.path, body_json(request), q(request)))
        path = request.url.path
        if request.method == "GET" and path == "/api/v1/voice/channels/7/":
            return httpx.Response(200, json={"id": 7, "name": "room"})
        if request.method == "POST" and path == "/api/v1/voice/channels/":
            return httpx.Response(201, json={"id": 8, "name": "new"})
        if request.method == "DELETE" and path == "/api/v1/voice/channels/7/":
            return httpx.Response(200, json={"deleted": True})
        if request.method == "GET" and path == "/api/v1/voice/channels/7/members/":
            return httpx.Response(200, json=envelope([{"user_id": "2"}]))
        if path == "/api/v1/voice/channels/7/members/2/action/":
            return httpx.Response(200, json={"id": 7})
        if request.method == "GET" and path == "/api/v1/voice/channels/7/messages/":
            return httpx.Response(200, json=envelope([{"id": "m1", "content": "hi"}]))
        if request.method == "POST" and path == "/api/v1/voice/channels/7/messages/":
            return httpx.Response(201, json={"id": "m2", "content": "yo"})
        if path == "/api/v1/voice/channels/7/join/":
            return httpx.Response(200, json={"joined": True})
        if path == "/api/v1/voice/channels/7/leave/":
            return httpx.Response(200, json={"left": True})
        return httpx.Response(404, json={"detail": "unexpected"})

    with make_client(tmp_path, handler) as client:
        assert client.get_voice_room(7)["name"] == "room"
        assert client.create_voice_room("new")["name"] == "new"
        assert client.delete_voice_room(7)["deleted"] is True
        members = client.list_voice_members(7, cursor="c1", limit=10)
        assert members["results"][0]["user_id"] == "2"
        client.voice_member_action(7, "2", "kick")
        messages = client.list_voice_messages(7, limit=5)
        assert messages["results"][0]["content"] == "hi"
        client.send_voice_message(7, "yo")
        assert client.join_voice(7)["joined"] is True
        assert client.leave_voice(7)["left"] is True

    assert records[1][2] == {"name": "new"}
    assert records[3][3] == {"pagination": "cursor", "limit": "10", "cursor": "c1"}
    assert records[4][2] == {"action": "kick"}
    assert records[6][2] == {"content": "yo"}


# ---------------------------------------------------------------------------
# Live
# ---------------------------------------------------------------------------
def test_live_directory_filters_and_room_lifecycle(tmp_path):
    seed_session(tmp_path)
    seen = []

    def handler(request: httpx.Request):
        seen.append((request.method, request.url.path, body_json(request), q(request)))
        path = request.url.path
        if request.method == "GET" and path == "/api/v1/live/channels/":
            return httpx.Response(200, json=[{"id": 1, "title": "L"}])
        if request.method == "GET" and path == "/api/v1/live/channels/1/":
            return httpx.Response(200, json={
                "id": 1,
                "stream_key": "secret",
                "rtmp_url": "rtmp://x",
                "hls_url": "https://hls",
                "flv_url": "https://flv",
            })
        if request.method == "POST" and path == "/api/v1/live/channels/":
            return httpx.Response(201, json={"id": 2, "title": "new"})
        if request.method == "PATCH" and path == "/api/v1/live/channels/1/":
            return httpx.Response(200, json={"id": 1, "title": "edited"})
        if request.method == "DELETE" and path == "/api/v1/live/channels/1/":
            return httpx.Response(200, json={"deleted": True})
        if path in ("/api/v1/live/channels/1:start/", "/api/v1/live/channels/1:stop/"):
            return httpx.Response(200, json={"id": 1, "status": "live"})
        if path == "/api/v1/live/channels/1/status/":
            return httpx.Response(200, json={"status": "live", "optimistic": "live"})
        if path == "/api/v1/live/channels/1/viewers/":
            return httpx.Response(200, json={"channel_id": 1, "count": 3})
        if request.method == "GET" and path == "/api/v1/live/channels/1/danmaku/":
            return httpx.Response(200, json=envelope([{"id": "d1", "content": "hello"}]))
        if request.method == "POST" and path == "/api/v1/live/channels/1/danmaku/":
            return httpx.Response(201, json={"id": "d2", "content": "yo"})
        return httpx.Response(404, json={"detail": "unexpected"})

    with make_client(tmp_path, handler) as client:
        page = client.list_live_rooms(filter="live")
        assert page["results"][0]["title"] == "L"
        client.list_live_rooms(filter="offline")
        client.list_live_rooms(filter="public", group=4)
        client.list_live_rooms(filter="mine")
        assert client.get_live_room(1)["id"] == 1
        assert client.create_live_room("new")["title"] == "new"
        assert client.update_live_room(1, {"title": "edited"})["title"] == "edited"
        assert client.delete_live_room(1)["deleted"] is True
        client.start_live(1)
        client.stop_live(1)
        assert client.get_live_status(1)["status"] == "live"
        assert client.list_live_viewers(1)["count"] == 3
        danmaku = client.list_danmaku(1, limit=5)
        assert danmaku["results"][0]["content"] == "hello"
        client.send_danmaku(1, "yo")
        addresses = client.get_stream_addresses(1)
        assert addresses == {
            "stream_key": "secret",
            "rtmp_url": "rtmp://x",
            "hls_url": "https://hls",
            "flv_url": "https://flv",
        }

    assert seen[0][3] == {"limit": "20", "only_live": "1"}
    assert seen[1][3] == {"limit": "20", "status": "offline"}
    assert seen[2][3] == {"limit": "20", "scope": "group:4", "visibility": "public"}
    assert seen[3][3] == {"limit": "20", "owner": "1"}
    assert seen[8][1] == "/api/v1/live/channels/1:start/"
    assert seen[9][1] == "/api/v1/live/channels/1:stop/"
    assert seen[12][3] == {"pagination": "cursor", "limit": "5"}
    assert seen[13][2] == {"content": "yo"}


# ---------------------------------------------------------------------------
# Games
# ---------------------------------------------------------------------------
def test_games_directory_and_actions(tmp_path):
    seed_session(tmp_path)
    seen = []

    def handler(request: httpx.Request):
        seen.append((request.method, request.url.path, body_json(request), q(request)))
        path = request.url.path
        if request.method == "GET" and path == "/api/v1/boardgame/rooms/":
            return httpx.Response(200, json=[{"id": 11, "name": "G"}])
        if request.method == "GET" and path == "/api/v1/boardgame/rooms/11/":
            return httpx.Response(200, json={"id": 11, "name": "G"})
        if request.method == "POST" and path == "/api/v1/boardgame/rooms/":
            return httpx.Response(201, json={"id": 12, "name": "new"})
        if path == "/api/v1/boardgame/rooms/11:join/":
            return httpx.Response(201, json={"id": 1, "user_id": "1"})
        if path == "/api/v1/boardgame/rooms/11:leave/":
            return httpx.Response(200, json={"left": True})
        if request.method == "GET" and path == "/api/v1/boardgame/rooms/11/members/":
            return httpx.Response(200, json=envelope([{"id": 1, "user_id": "1"}]))
        if path == "/api/v1/boardgame/rooms/11/members/2/action/":
            return httpx.Response(200, json={"id": 11})
        if request.method == "DELETE" and path == "/api/v1/boardgame/rooms/11/":
            return httpx.Response(200, json={"deleted": True})
        return httpx.Response(404, json={"detail": "unexpected"})

    with make_client(tmp_path, handler) as client:
        page = client.list_games()
        assert page["results"][0]["name"] == "G"
        client.list_games(filter="mine")
        client.list_games(filter="waiting", friends=True)
        assert client.get_game(11)["name"] == "G"
        assert client.create_game("new")["name"] == "new"
        assert client.join_game(11)["user_id"] == "1"
        assert client.leave_game(11)["left"] is True
        members = client.list_game_members(11, limit=5)
        assert members["results"][0]["id"] == 1
        client.kick_game(11, "2")
        client.transfer_game(11, "2")
        assert client.delete_game(11)["deleted"] is True

    assert seen[0][3] == {"limit": "20"}
    assert seen[1][3] == {"limit": "20", "owner": "1"}
    assert seen[2][3] == {"limit": "20", "friends": "1", "status": "waiting"}
    assert seen[7][3] == {"pagination": "cursor", "limit": "5"}
    assert seen[8][2] == {"action": "kick"}
    assert seen[9][2] == {"action": "transfer"}


# ---------------------------------------------------------------------------
# Search
# ---------------------------------------------------------------------------
def test_search_all_modes(tmp_path):
    seed_session(tmp_path)
    seen = []

    def handler(request: httpx.Request):
        seen.append((request.method, request.url.path, q(request)))
        return httpx.Response(200, json={
            "users": {"items": [{"id": "u1"}], "total": 1, "next_cursor": "next", "has_more": True}
        })

    with make_client(tmp_path, handler) as client:
        result = client.search_all("alice")
        assert result["users"]["items"][0]["id"] == "u1"
        assert result["has_more"] is True
        assert result["next_cursor"] is None
        client.search_all("alice", type_filter="live", cursor="c1", limit=5)
        single = client.search_all("alice", type_filter="users")
        assert single["has_more"] is True
        assert single["next_cursor"] == "next"

    assert seen[0][2] == {"q": "alice", "pagination": "cursor", "limit": "20"}
    assert seen[1][2] == {
        "q": "alice",
        "pagination": "cursor",
        "limit": "5",
        "types": "live",
        "cursor": "c1",
    }
    assert seen[2][2] == {
        "q": "alice",
        "pagination": "cursor",
        "limit": "20",
        "types": "user",
    }


def test_search_cursor_requires_type_and_rejects_bad_type(tmp_path):
    seed_session(tmp_path)
    with make_client(tmp_path, lambda request: httpx.Response(200, json={})) as client:
        with pytest.raises(ValueError):
            client.search_all("x", cursor="c1")
        with pytest.raises(ValueError):
            client.search_all("x", type_filter="nope")


# ---------------------------------------------------------------------------
# Favorites
# ---------------------------------------------------------------------------
def test_favorites_list_add_remove_and_status(tmp_path):
    seed_session(tmp_path)
    records = []

    def handler(request: httpx.Request):
        records.append((request.method, request.url.path, body_json(request), q(request)))
        if request.method == "GET" and request.url.path == "/api/v1/favorites/":
            params = q(request)
            if params.get("type") == "post":
                return httpx.Response(200, json=envelope([{"id": 42, "target_id": "9"}]))
            return httpx.Response(200, json=envelope([{"id": 3, "target_id": "5"}]))
        if request.method == "POST" and request.url.path == "/api/v1/favorites/":
            return httpx.Response(201, json={"id": 4, "target_id": "5"})
        if request.method == "POST" and request.url.path == "/api/v1/favorites/status/":
            return httpx.Response(200, json={"target_type": "post", "statuses": {"5": 3}})
        if request.method == "DELETE" and request.url.path == "/api/v1/favorites/3/":
            return httpx.Response(200, json={"detail": "已取消收藏"})
        if request.method == "DELETE" and request.url.path == "/api/v1/favorites/42/":
            return httpx.Response(200, json={"detail": "已取消收藏"})
        return httpx.Response(404, json={"detail": "unexpected"})

    with make_client(tmp_path, handler) as client:
        page = client.list_favorites(type="post", cursor="c1", limit=5)
        assert page["results"][0]["id"] == 42
        assert client.add_favorite("post", 5)["id"] == 4
        assert client.get_favorite_statuses("post", [5])["statuses"]["5"] == 3
        assert client.remove_favorite(3)["detail"] == "已取消收藏"
        assert client.remove_favorite("post", 9)["detail"] == "已取消收藏"

    assert records[0][3] == {"limit": "5", "type": "post", "cursor": "c1"}
    assert records[1][2] == {"target_type": "post", "target_id": "5"}
    assert records[3][1] == "/api/v1/favorites/3/"
    assert records[5][1] == "/api/v1/favorites/42/"


# ---------------------------------------------------------------------------
# Users / profile / friends
# ---------------------------------------------------------------------------
def test_users_profile_and_social(tmp_path):
    seed_session(tmp_path)
    records = []

    def handler(request: httpx.Request):
        records.append((request.method, request.url.path, body_json(request), q(request)))
        path = request.url.path
        if request.method == "GET" and path == "/api/v1/users/u2/":
            return httpx.Response(200, json={"id": "u2", "nickname": "B", "relation": "friend"})
        if request.method == "GET" and path == "/api/v1/users/search/":
            return httpx.Response(200, json=envelope([{"id": "u3"}]))
        if request.method == "PATCH" and path == "/api/v1/me/profile/":
            return httpx.Response(200, json={"id": "1", "nickname": "New"})
        if request.method == "GET" and path == "/api/v1/friends/":
            return httpx.Response(200, json=envelope([{"id": 1, "user": {"id": "u2"}}]))
        if request.method == "GET" and path == "/api/v1/friends/requests/":
            return httpx.Response(200, json=envelope([{"id": 7, "status": "pending"}]))
        if request.method == "POST" and path == "/api/v1/friends/requests/":
            return httpx.Response(201, json={"id": 8, "status": "pending"})
        if path == "/api/v1/friends/requests/7/action/":
            return httpx.Response(200, json={"detail": "已同意", "status": "accepted"})
        if path == "/api/v1/chat/join-requests/7/action/":
            return httpx.Response(200, json={"id": 7, "status": "accepted"})
        if path == "/api/v1/chat/invites/7/action/":
            return httpx.Response(200, json={"id": 7, "status": "accepted"})
        if request.method == "DELETE" and path == "/api/v1/friends/u2/":
            return httpx.Response(204)
        if request.method == "GET" and path == "/api/v1/chat/me/invites/":
            return httpx.Response(200, json=envelope([{"id": 3}]))
        if request.method == "GET" and path == "/api/v1/chat/me/join-requests/":
            return httpx.Response(200, json=envelope([{"id": 4}]))
        if request.method == "GET" and path == "/api/v1/chat/leave-notices/":
            return httpx.Response(200, json=envelope([{"id": 5}]))
        if request.method == "POST" and path == "/api/v1/chat/leave-notices/5/read/":
            return httpx.Response(200, json={"detail": "已读"})
        return httpx.Response(404, json={"detail": "unexpected"})

    with make_client(tmp_path, handler) as client:
        assert client.get_user("u2")["nickname"] == "B"
        rel = client.get_relationship("u2")
        assert rel == {"relation": "friend", "user": {"id": "u2", "nickname": "B", "relation": "friend"}}
        assert client.search_users("b", limit=5)["results"][0]["id"] == "u3"
        assert client.update_profile({"nickname": "New"})["nickname"] == "New"
        assert client.user["nickname"] == "New"
        friends = client.list_friends(limit=5)
        assert friends["results"][0]["user"]["id"] == "u2"
        requests_page = client.list_requests(direction="received", status="pending", limit=5)
        assert requests_page["results"][0]["id"] == 7
        assert client.friend_request("u2", "hi")["id"] == 8
        assert client.action_request("friend", 7, "accept")["status"] == "accepted"
        assert client.action_request("join", 7, "accept")["status"] == "accepted"
        assert client.action_request("invite", 7, "accept")["status"] == "accepted"
        client.delete_friend("u2")
        assert client.list_invites()["results"][0]["id"] == 3
        assert client.list_join_requests()["results"][0]["id"] == 4
        assert client.list_leave_notices()["results"][0]["id"] == 5
        assert client.action_request("notice", 5, "read")["detail"] == "已读"

    assert records[0][1] == "/api/v1/users/u2/"
    assert records[3][2] == {"nickname": "New"}
    assert records[4][3] == {"pagination": "cursor", "limit": "5"}
    assert records[5][3] == {
        "pagination": "cursor",
        "limit": "5",
        "direction": "received",
        "status": "pending",
    }
    assert records[6][2] == {"to_user_id": "u2", "message": "hi"}
    assert records[9][2] == {"action": "accept"}


def test_action_request_unknown_kind_raises(tmp_path):
    seed_session(tmp_path)
    with make_client(tmp_path, lambda request: httpx.Response(200, json={})) as client:
        with pytest.raises(ValueError):
            client.action_request("nope", 1, "accept")


# ---------------------------------------------------------------------------
# Auth: registration + email code
# ---------------------------------------------------------------------------
def test_register_and_email_code(tmp_path):
    seed_session(tmp_path)

    def handler(request: httpx.Request):
        if request.url.path == "/api/v1/auth/send-email-code/":
            assert request.headers.get("authorization") is None
            assert body_json(request) == {"email": "a@b.c"}
            return httpx.Response(200, json={"detail": "验证码已发送", "code": "email_code_sent"})
        if request.url.path == "/api/v1/auth/register/":
            assert request.headers.get("authorization") is None
            assert body_json(request)["username"] == "u"
            return httpx.Response(
                201,
                json={
                    "user": {"id": "u1", "username": "u"},
                    "access": "a-new",
                    "refresh": "r-new",
                },
            )
        return httpx.Response(404, json={"detail": "unexpected"})

    with make_client(tmp_path, handler) as client:
        sent = client.send_email_code("a@b.c")
        assert sent["code"] == "email_code_sent"
        result = client.register(
            {
                "username": "u",
                "email": "a@b.c",
                "password": "password1",
                "nickname": "N",
                "code": "123456",
            }
        )
        assert result["access"] == "a-new"
        assert client.access_token == "a-new"
        assert client.user["username"] == "u"

    stored = json.loads((tmp_path / "session.json").read_text(encoding="utf-8"))
    assert stored["access"] == "a-new"
    assert stored["refresh"] == "r-new"


# ---------------------------------------------------------------------------
# 401 refresh / auth error behavior on Phase 2 endpoints
# ---------------------------------------------------------------------------
def test_phase2_401_refreshes_once_and_replays(tmp_path):
    seed_session(tmp_path, access="old", refresh="r-old")
    state = {"calls": 0, "refresh": 0}

    def handler(request: httpx.Request):
        if request.url.path == "/api/v1/auth/refresh/":
            state["refresh"] += 1
            assert body_json(request) == {"refresh": "r-old"}
            return httpx.Response(200, json={"access": "new", "refresh": "r-new"})
        if request.url.path == "/api/v1/posts/":
            state["calls"] += 1
            if state["calls"] == 1:
                return httpx.Response(401, json={"detail": "token expired"})
            assert request.headers.get("authorization") == "Bearer new"
            return httpx.Response(200, json=envelope([{"id": 1}]))
        return httpx.Response(404, json={"detail": "unexpected"})

    with make_client(tmp_path, handler) as client:
        page = client.list_posts()
        assert page["results"][0]["id"] == 1

    assert state == {"calls": 2, "refresh": 1}
    stored = json.loads((tmp_path / "session.json").read_text(encoding="utf-8"))
    assert stored["access"] == "new"


def test_phase2_401_without_refresh_clears_and_raises(tmp_path):
    seed_session(tmp_path, access="only", refresh=None)

    def handler(request: httpx.Request):
        return httpx.Response(401, json={"detail": "未登录"})

    with make_client(tmp_path, handler) as client:
        with pytest.raises(AuthError):
            client.list_games()
        assert client.is_authenticated is False
    assert not (tmp_path / "session.json").exists()


def test_phase2_api_error_parsing(tmp_path):
    seed_session(tmp_path)

    def handler(request: httpx.Request):
        return httpx.Response(403, json={"detail": "无权查看该帖子"})

    with make_client(tmp_path, handler) as client:
        with pytest.raises(ApiError) as exc:
            client.get_post(1)
        assert exc.value.status == 403
        assert "无权" in str(exc.value)
