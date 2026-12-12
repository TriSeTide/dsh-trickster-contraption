"""Phase 2 runtime page routing and command grammar tests (hermetic)."""
from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest

from ayla_cli.errors import ApiError
from ayla_cli.models import Page
from ayla_cli.pages.chat import build_private_chat
from ayla_cli.runtime.commands import COMMAND_ALIASES, parse
from ayla_cli.runtime.runtime import Runtime
from ayla_cli.runtime.store import SqliteStore


class FakePageFactory:
    def __init__(self) -> None:
        self.calls: list[tuple[str, tuple]] = []
        self.scenes: list[tuple[str, str]] = []

    def _record(self, name: str, *args) -> None:
        self.calls.append((name, args))

    def _page(self, title: str, text: str, data: dict | None = None, actions: list[str] | None = None) -> Page:
        return Page(
            title=title,
            text=text,
            data=dict(data or {}),
            actions=list(actions or ["/h 主页", "/r 刷新", "? 帮助"]),
        )

    def build_home(self, groups, badges, **kwargs):
        self._record("build_home", groups)
        if groups:
            return self._page("主页", "GROUP LIST " + str(len(groups)))
        return self._page("主页", "还没有加入群聊", actions=["gr 群列表", "s 搜索", "? 帮助"])

    def build_groups(self, groups, badges, **kwargs):
        self._record("build_groups", groups)
        return self._page("群列表", "groups=" + str(len(groups)))

    def build_group_chat(self, conv, messages, subgroups, badges, **kwargs):
        self._record("build_group_chat", conv, messages, subgroups)
        return self._page("群聊", "\n".join(str(m.get("content") or "") for m in messages))

    def build_private_chat(self, conv, messages, badges, **kwargs):
        self._record("build_private_chat", conv, messages)
        return self._page("私信", "\n".join(str(m.get("content") or "") for m in messages))

    def build_messages(self, conversations, badges, **kwargs):
        self._record("build_messages", conversations)
        return self._page("消息中心", "conversations=" + str(len(conversations)))

    def build_group_scene(self, conv, scene, payload, badges, **kwargs):
        self.scenes.append((str(conv.get("id")), str(scene)))
        self._record("build_group_scene", conv, scene, payload)
        if scene == "chat":
            messages = payload.get("messages") or []
            text = "\n".join(str(m.get("content") or "") for m in messages)
        elif scene == "info":
            owner = conv.get("owner_name") or conv.get("owner_id") or "？"
            text = f"群主：{owner}\nscene=info"
        else:
            text = f"scene={scene} payload_keys=" + ",".join(sorted(payload.keys()))
        return self._page(
            f"群 · {scene}",
            text,
            data={"scene_members": payload.get("members") or []},
        )

    def build_voice_hub(self, rooms, badges, filter_name="all", **kwargs):
        self._record("build_voice_hub", rooms, filter_name)
        return self._page("语音", "rooms=" + str(len(rooms)))

    def build_voice_room(self, room, members, messages, badges, **kwargs):
        self._record("build_voice_room", room, members, messages)
        return self._page("语音房", f"room={room.get('id')} members={len(members)} messages={len(messages)}")

    def build_voice_create(self, draft, badges, **kwargs):
        self._record("build_voice_create", draft)
        return self._page("创建语音房", "form voice", actions=["v create", "b 返回"])

    def build_voice_studio(self, rooms, badges, **kwargs):
        self._record("build_voice_studio", rooms)
        return self._page("语音 · 我的房间", "studio=" + str(len(rooms)), actions=["v open <n>", "v create", "b 返回"])

    def build_live_hub(self, rooms, badges, filter_name="all", **kwargs):
        self._record("build_live_hub", rooms, filter_name)
        return self._page("直播", "live rooms=" + str(len(rooms)))

    def build_live_room(self, room, status, viewers, danmaku, badges, **kwargs):
        self._record("build_live_room", room, status, viewers, danmaku)
        return self._page("直播间", f"room={room.get('id')} viewers={len(viewers)} danmaku={len(danmaku)}")

    def build_live_studio(self, rooms, badges, **kwargs):
        self._record("build_live_studio", rooms)
        return self._page("开播台", "studio=" + str(len(rooms)))

    def build_live_create(self, draft, badges, **kwargs):
        self._record("build_live_create", draft)
        return self._page("创建直播间", "form live", actions=["l create", "b 返回"])

    def build_games_hub(self, rooms, badges, filter_name="all", **kwargs):
        self._record("build_games_hub", rooms, filter_name)
        return self._page("桌游", "game rooms=" + str(len(rooms)))

    def build_game_room(self, room, members, badges, **kwargs):
        self._record("build_game_room", room, members)
        return self._page("桌游室", f"game={room.get('id')} members={len(members)}")

    def build_game_create(self, draft, badges, **kwargs):
        self._record("build_game_create", draft)
        return self._page("创建桌游室", "form game", actions=["g create", "b 返回"])

    def build_posts_hub(self, posts, badges, filter_name="all", **kwargs):
        self._record("build_posts_hub", posts, filter_name)
        return self._page("帖子", "posts=" + str(len(posts)))

    def build_post_detail(self, post, comments, badges, **kwargs):
        self._record("build_post_detail", post, comments)
        return self._page("帖子详情", f"post={post.get('id')} comments={len(comments)}")

    def build_post_editor(self, post, badges, group=None, **kwargs):
        self._record("build_post_editor", post, group)
        return self._page("发布帖子" if not post else "编辑帖子", "form post", actions=["p create", "b 取消"])

    def build_profile_editor(self, user, badges, **kwargs):
        self._record("build_profile_editor", user)
        return self._page("编辑资料", "form profile", actions=["me edit", "b 返回"])

    def build_profile_status(self, user, badges, **kwargs):
        self._record("build_profile_status", user)
        return self._page("我的状态", "当前状态: 自动\n提交：me status <自动|离开|勿扰|隐身>", actions=["me status", "b 返回"])

    def build_my_posts(self, posts, badges, **kwargs):
        self._record("build_my_posts", posts)
        return self._page("我的帖子", "my posts=" + str(len(posts)))

    def build_user_posts(self, user, posts, badges, **kwargs):
        self._record("build_user_posts", user, posts)
        return self._page("用户帖子", f"user={user.get('id')} posts={len(posts)}")

    def build_search(self, query, results, history, badges, type_filter="all", **kwargs):
        self._record("build_search", query, results, history, type_filter)
        total = sum(len(rows) for rows in results.values() if isinstance(rows, list))
        return self._page("搜索", f"search={query} results={total}")

    def build_profile(self, user, content, badges, **kwargs):
        self._record("build_profile", user, content)
        return self._page("我的主页", f"me={user.get('id')} posts={len(content.get('posts') or [])}")

    def build_user_profile(self, user, relationship, posts, badges, **kwargs):
        self._record("build_user_profile", user, relationship, posts)
        return self._page("用户主页", f"user={user.get('id')} posts={len(posts)}")

    def build_favorites(self, items, badges, type_filter="all", **kwargs):
        self._record("build_favorites", items, type_filter)
        return self._page("收藏", f"favorites={len(items)}")


class FakeClient:
    def __init__(self) -> None:
        self.closed = False
        self.calls: list[tuple] = []
        self.sent: list[tuple] = []
        self.me = {"id": "u-me", "username": "me", "nickname": "我", "status": "在线"}
        self.badges = {
            "private_unread": 2,
            "group_unread": 3,
            "mention_unread": 1,
            "friend_requests": 1,
            "group_invites": 0,
            "join_requests_pending": 2,
            "post_unread": 5,
        }
        self.groups = [
            {
                "id": "g1",
                "type": "group",
                "title": "星海旅团",
                "unread_count": 3,
                "mention_unread_count": 1,
                "post_unread_count": 5,
                "member_count": 2,
                "members": [
                    {"user": {"id": "u2", "nickname": "小鹿", "username": "xiaolu"}},
                    {"user": {"id": "u-me", "nickname": "我", "username": "me"}},
                ],
            },
            {"id": "g2", "type": "group", "title": "猫猫教", "unread_count": 2},
            {
                "id": "20",
                "type": "group",
                "title": "第二群",
                "unread_count": 0,
                "owner_id": "u2",
                "members": [
                    {"user": {"id": "u2", "nickname": "小鹿", "username": "xiaolu"}},
                    {"user": self.me},
                ],
            },
        ]
        self.privates = [
            {
                "id": "c1",
                "type": "private",
                "title": "小鹿",
                "unread_count": 2,
                "members": [
                    {"user": {"id": "u2", "nickname": "小鹿", "username": "xiaolu"}},
                    {"user": {"id": "u-me", "nickname": "我", "username": "me"}},
                ],
            }
        ]
        self.subgroups = {
            "g1": [
                {"id": "sg1", "name": "默认组", "is_default": True, "unread_count": 0},
                {"id": "sg2", "name": "夜谈", "unread_count": 2},
            ],
            "20": [
                {"id": "s20a", "name": "默认组", "is_default": True, "unread_count": 0},
                {"id": "s20b", "name": "夜谈", "unread_count": 1},
            ],
        }
        self.messages = {
            "g1": [
                {"id": str(i), "conversation_id": "g1", "sender_id": "u2", "type": "text", "content": f"群消息{i}", "seq": i, "read_by_me": True}
                for i in range(1, 4)
            ],
            "c1": [
                {"id": str(i), "conversation_id": "c1", "sender_id": "u2", "type": "text", "content": f"私信{i}", "seq": i, "read_by_me": True}
                for i in range(1, 3)
            ],
        }
        self.voice_rooms = [
            {"id": "v1", "name": "一起写代码", "owner": {"id": "u2", "nickname": "小鹿"}, "member_count": 2, "group_id": "g1"},
            {"id": "v2", "name": "夜谈", "owner": {"id": "u3", "nickname": "阿蓝"}, "member_count": 0},
        ]
        self.live_rooms = [
            {"id": "l1", "title": "晨间直播", "status": "live", "owner": {"id": "u2"}},
            {"id": "l2", "title": "夜间直播", "status": "idle", "owner": {"id": "u3"}},
        ]
        self.game_rooms = [
            {"id": "gm1", "name": "狼人杀", "status": "waiting", "owner": {"id": "u2"}},
            {"id": "gm2", "name": "剧本杀", "status": "playing", "owner": {"id": "u3"}},
        ]
        self.posts = [
            {"id": "p1", "title": "第一篇", "content": "正文1", "author": {"id": "u2"}, "view_count": 3},
            {"id": "p2", "title": "第二篇", "content": "正文2", "author": {"id": "u3"}, "view_count": 8},
        ]
        self.favorites = [
            {"id": "fav1", "type": "message", "target": {"id": "c1", "conversation_id": "c1"}},
            {"id": "fav2", "type": "post", "target": {"id": "p1"}},
        ]
        self.friends = [{"user": {"id": "u2", "nickname": "小鹿", "username": "xiaolu"}}]
        self.requests = [{"id": "r1", "kind": "friend", "user": {"id": "u3", "nickname": "阿蓝"}, "status": "pending"}]
        self.join_requests = [
            {"id": "j1", "kind": "join", "group_id": "20", "status": "pending",
             "user": {"id": "u2", "nickname": "小鹿"}}
        ]
        self.users = {
            "u-me": self.me,
            "u2": {"id": "u2", "nickname": "小鹿", "username": "xiaolu", "bio": "你好"},
            "u3": {"id": "u3", "nickname": "阿蓝", "username": "alan"},
        }

    # -- helpers -------------------------------------------------------
    def _env(self, rows):
        return {"results": list(rows), "total": len(rows), "has_more": False, "next_cursor": None}

    def _filter(self, rows, value):
        if value in (None, "", "all", "live"):
            return rows
        if value == "mine":
            return [row for row in rows if str((row.get("owner") or {}).get("id") or row.get("owner_id")) == "u-me"]
        if value == "public":
            return [row for row in rows if row.get("visibility", "public") == "public"]
        if value in ("active", "occupied"):
            return [row for row in rows if int(row.get("member_count") or 0) > 0]
        if value in ("waiting", "playing"):
            return [row for row in rows if row.get("status") == value]
        if value == "idle":
            return [row for row in rows if row.get("status") != "live"]
        return rows

    def _group(self, rows, group):
        if not group:
            return rows
        return [row for row in rows if str(row.get("group_id") or "") == str(group)]

    # -- Phase 1 / chat ------------------------------------------------
    def list_conversations(self, type=None):
        self.calls.append(("list_conversations", type))
        return copy.deepcopy(self.groups if type == "group" else self.privates)

    def get_conversation(self, conv_id, metadata=True):
        self.calls.append(("get_conversation", str(conv_id), metadata))
        for row in self.groups + self.privates:
            if str(row.get("id")) == str(conv_id):
                return copy.deepcopy(row)
        raise ApiError(404, f"会话不存在：{conv_id}")

    def list_messages(self, conv_id, before_seq=None, limit=20, subgroup_id=None):
        self.calls.append(("list_messages", str(conv_id), subgroup_id, before_seq, limit))
        rows = list(self.messages.get(str(conv_id), []))
        if subgroup_id is not None and any("subgroup_id" in m for m in rows):
            rows = [m for m in rows if str(m.get("subgroup_id")) == str(subgroup_id)]
        if before_seq is not None:
            rows = [m for m in rows if int(m.get("seq") or 0) < int(before_seq)]
        return copy.deepcopy(rows[-int(limit):])

    def list_subgroups(self, conv_id):
        self.calls.append(("list_subgroups", str(conv_id)))
        return copy.deepcopy(self.subgroups.get(str(conv_id), []))

    def send_message(self, conv_id, payload):
        self.sent.append((str(conv_id), copy.deepcopy(payload)))
        row = {
            "id": "new",
            "conversation_id": str(conv_id),
            "sender_id": "u-me",
            "type": payload.get("type") or "text",
            "content": payload.get("content") or "",
            "seq": 99,
            "read_by_me": True,
        }
        self.messages.setdefault(str(conv_id), []).append(row)
        return copy.deepcopy(row)

    def mark_read(self, conv_id, message_id):
        return {"detail": "ok"}

    def recall_message(self, conv_id, message_id):
        return {"detail": "ok"}

    def upload_image(self, path):
        self.calls.append(("upload_image", str(path)))
        return {"media_id": "media-" + Path(path).name}

    def get_badges(self):
        return copy.deepcopy(self.badges)

    def current_user(self):
        return copy.deepcopy(self.me)

    def list_conversation_members(self, conv_id, cursor=None, limit=30, exclude_self=None, q=None):
        self.calls.append(("list_conversation_members", str(conv_id)))
        for row in self.groups:
            if str(row.get("id")) == str(conv_id):
                return self._env(copy.deepcopy(row.get("members") or []))
        return self._env(copy.deepcopy(self.groups[0]["members"]))

    def create_group_conversation(self, title, member_ids):
        self.calls.append(("create_group_conversation", title, list(member_ids)))
        row = {"id": "99", "type": "group", "title": title, "unread_count": 0,
               "members": [{"user": self.me}] + [
                   {"user": self.users.get(str(uid), {"id": str(uid), "nickname": str(uid)})}
                   for uid in member_ids
               ]}
        self.groups.append(row)
        return copy.deepcopy(row)

    def patch_conversation(self, conv_id, fields):
        self.calls.append(("patch_conversation", str(conv_id), copy.deepcopy(fields)))
        return {"ok": True}

    def toggle_pin_conversation(self, conv_id, pinned):
        self.calls.append(("toggle_pin_conversation", str(conv_id), bool(pinned)))
        return {"ok": True}

    def add_members(self, conv_id, user_ids):
        self.calls.append(("add_members", str(conv_id), list(user_ids)))
        return {"ok": True}

    def remove_member(self, conv_id, user_id):
        self.calls.append(("remove_member", str(conv_id), str(user_id)))
        return {"ok": True}

    def set_member_role(self, conv_id, user_id, role):
        self.calls.append(("set_member_role", str(conv_id), str(user_id), role))
        return {"ok": True}

    def transfer_group_owner(self, conv_id, user_id):
        self.calls.append(("transfer_group_owner", str(conv_id), str(user_id)))
        return {"ok": True}

    def leave_group(self, conv_id):
        self.calls.append(("leave_group", str(conv_id)))
        return {"ok": True}

    def dissolve_group(self, conv_id):
        self.calls.append(("dissolve_group", str(conv_id)))
        return {"ok": True}

    def create_subgroup(self, conv_id, payload):
        self.calls.append(("create_subgroup", str(conv_id), copy.deepcopy(payload)))
        return {"id": "s99", "name": payload.get("name") if isinstance(payload, dict) else str(payload)}

    def update_subgroup(self, conv_id, subgroup_id, payload=None, *, name=None, muted=None):
        self.calls.append(("update_subgroup", str(conv_id), str(subgroup_id), name, muted))
        return {"ok": True}

    def delete_subgroup(self, conv_id, subgroup_id):
        self.calls.append(("delete_subgroup", str(conv_id), str(subgroup_id)))
        return {"ok": True}

    def get(self, path, params=None):
        self.calls.append(("raw_get", path))
        if path.endswith("/members/"):
            return {"results": copy.deepcopy(self.groups[0]["members"])}
        return {}

    def close(self):
        self.closed = True

    # -- voice ---------------------------------------------------------
    def list_voice_rooms(self, filter=None, group=None, cursor=None, limit=20, **kwargs):
        rows = self._group(self._filter(copy.deepcopy(self.voice_rooms), filter), group)
        return self._env(rows)

    def get_voice_room(self, room_id):
        for row in self.voice_rooms:
            if str(row.get("id")) == str(room_id):
                return copy.deepcopy(row)
        raise ApiError(404, "语音房不存在")

    def list_voice_members(self, room_id, cursor=None, limit=20):
        return self._env([{"user": self.users["u2"]}, {"user": self.me}])

    def list_voice_messages(self, room_id, cursor=None, limit=20):
        return self._env([{"id": "vm1", "content": "语音房文本", "sender": self.users["u2"]}])

    def send_voice_message(self, room_id, payload):
        self.sent.append((f"voice:{room_id}", copy.deepcopy(payload)))
        return {"id": "vm2"}

    def join_voice(self, room_id):
        self.calls.append(("join_voice", str(room_id)))
        return {"ok": True}

    def leave_voice(self, room_id):
        self.calls.append(("leave_voice", str(room_id)))
        return {"ok": True}

    def voice_member_action(self, room_id, user_id, action):
        self.calls.append(("voice_member_action", str(room_id), str(user_id), action))
        return {"ok": True}

    def create_voice_room(self, payload):
        self.calls.append(("create_voice_room", copy.deepcopy(payload)))
        row = {"id": "v9", "name": payload.get("name") if isinstance(payload, dict) else str(payload)}
        self.voice_rooms.append(row)
        return copy.deepcopy(row)

    def delete_voice_room(self, room_id):
        self.calls.append(("delete_voice_room", str(room_id)))
        return {"ok": True}

    # -- live ----------------------------------------------------------
    def list_live_rooms(self, filter=None, group=None, cursor=None, limit=20, **kwargs):
        rows = self._filter(copy.deepcopy(self.live_rooms), filter)
        return self._env(self._group(rows, group))

    def get_live_room(self, room_id):
        for row in self.live_rooms:
            if str(row.get("id")) == str(room_id):
                return copy.deepcopy(row)
        raise ApiError(404, "直播间不存在")

    def get_live_status(self, room_id):
        return {"status": "live", "viewer_count": 3}

    def list_live_viewers(self, room_id, limit=20):
        return self._env([self.users["u2"], self.users["u3"]])

    def list_danmaku(self, room_id, cursor=None, limit=20):
        return self._env([{"id": "d1", "content": "加油"}])

    def send_danmaku(self, room_id, payload):
        self.sent.append((f"live:{room_id}", copy.deepcopy(payload)))
        return {"id": "d2"}

    def get_stream_addresses(self, room_id):
        return {
            "rtmp": "rtmp://live.example/sk/live-secret?token=abc",
            "stream_key": "live-secret",
            "hls": "https://live.example/hls/secret.m3u8?sign=xyz",
        }

    def create_live_room(self, payload):
        self.calls.append(("create_live_room", copy.deepcopy(payload)))
        row = {
            "id": "l9",
            "title": payload.get("title") if isinstance(payload, dict) else str(payload),
            "owner": {"id": "u-me"},
        }
        self.live_rooms.append(row)
        return copy.deepcopy(row)

    def update_live_room(self, room_id, payload):
        self.calls.append(("update_live_room", str(room_id), copy.deepcopy(payload)))
        return {"ok": True}

    def delete_live_room(self, room_id):
        self.calls.append(("delete_live_room", str(room_id)))
        return {"ok": True}

    def start_live(self, room_id):
        self.calls.append(("start_live", str(room_id)))
        return {"ok": True}

    def stop_live(self, room_id):
        self.calls.append(("stop_live", str(room_id)))
        return {"ok": True}

    # -- games ---------------------------------------------------------
    def list_games(self, filter=None, group=None, cursor=None, limit=20, **kwargs):
        rows = self._filter(copy.deepcopy(self.game_rooms), filter)
        return self._env(self._group(rows, group))

    def get_game(self, game_id):
        for row in self.game_rooms:
            if str(row.get("id")) == str(game_id):
                return copy.deepcopy(row)
        raise ApiError(404, "桌游室不存在")

    def list_game_members(self, game_id, cursor=None, limit=20):
        return self._env([{"user": self.users["u2"]}, {"user": self.me}])

    def create_game(self, payload):
        self.calls.append(("create_game", copy.deepcopy(payload)))
        row = {"id": "gm9", "name": payload.get("name") if isinstance(payload, dict) else str(payload)}
        self.game_rooms.append(row)
        return copy.deepcopy(row)

    def join_game(self, game_id):
        self.calls.append(("join_game", str(game_id)))
        return {"ok": True}

    def leave_game(self, game_id):
        self.calls.append(("leave_game", str(game_id)))
        return {"ok": True}

    def kick_game(self, game_id, user_id):
        self.calls.append(("kick_game", str(game_id), str(user_id)))
        return {"ok": True}

    def transfer_game(self, game_id, user_id):
        self.calls.append(("transfer_game", str(game_id), str(user_id)))
        return {"ok": True}

    def delete_game(self, game_id):
        self.calls.append(("delete_game", str(game_id)))
        return {"ok": True}

    # -- posts ---------------------------------------------------------
    def list_posts(self, filter=None, scope=None, owner=None, group=None, cursor=None, limit=20, **kwargs):
        rows = copy.deepcopy(self.posts)
        if owner:
            rows = [row for row in rows if str((row.get("author") or {}).get("id")) == str(owner)]
        rows = self._filter(rows, filter)
        return self._env(rows)

    def get_post(self, post_id):
        for row in self.posts:
            if str(row.get("id")) == str(post_id):
                return copy.deepcopy(row)
        raise ApiError(404, "帖子不存在")

    def list_comments(self, post_id, cursor=None, limit=20):
        return self._env([{"id": "cm1", "content": "评论1", "post_id": str(post_id)}])

    def create_post(self, payload):
        self.calls.append(("create_post", copy.deepcopy(payload)))
        row = {"id": "p9", "title": payload.get("title"), "content": payload.get("content")}
        self.posts.append(row)
        return copy.deepcopy(row)

    def update_post(self, post_id, payload):
        self.calls.append(("update_post", str(post_id), copy.deepcopy(payload)))
        return {"ok": True}

    def delete_post(self, post_id):
        self.calls.append(("delete_post", str(post_id)))
        return {"ok": True}

    def create_comment(self, post_id, payload):
        self.calls.append(("create_comment", str(post_id), copy.deepcopy(payload)))
        return {"id": "cm2"}

    def delete_comment(self, post_id, comment_id):
        self.calls.append(("delete_comment", str(post_id), str(comment_id)))
        return {"ok": True}

    def record_post_view(self, post_id):
        self.calls.append(("record_post_view", str(post_id)))
        return {"ok": True}

    # -- social/search/profile/favorites -------------------------------
    def search_all(self, q, type_filter=None, cursor=None, limit=20):
        self.calls.append(("search_all", q, type_filter, cursor))
        if cursor:
            return {"posts": [copy.deepcopy(self.posts[1])], "has_more": False, "next_cursor": None}
        return {
            "users": [copy.deepcopy(self.users["u2"])],
            "posts": [copy.deepcopy(self.posts[0])],
            "has_more": True,
            "next_cursor": "c2",
        }

    def list_favorites(self, type=None, cursor=None, limit=20):
        rows = copy.deepcopy(self.favorites)
        if type and type != "all":
            rows = [row for row in rows if row.get("type") == type]
        return self._env(rows)

    def add_favorite(self, target_type, target_id):
        self.calls.append(("add_favorite", str(target_type), str(target_id)))
        return {"id": "fav-new"}

    def remove_favorite(self, *args):
        self.calls.append(("remove_favorite",) + tuple(str(arg) for arg in args))
        return {"ok": True}

    def get_user(self, user_id):
        value = self.users.get(str(user_id))
        if value is None:
            raise ApiError(404, "用户不存在")
        return copy.deepcopy(value)

    def update_profile(self, payload):
        self.calls.append(("update_profile", copy.deepcopy(payload)))
        self.me.update({k: v for k, v in payload.items() if k in ("nickname", "bio", "signature", "status", "show_content")})
        return copy.deepcopy(self.me)

    def change_password(self, payload):
        self.calls.append(("change_password", copy.deepcopy(payload)))
        return {"ok": True}

    def change_email(self, payload):
        self.calls.append(("change_email", copy.deepcopy(payload)))
        return {"ok": True}

    def get_relationship(self, user_id):
        return {"relation": "friend" if str(user_id) == "u2" else "none", "user": copy.deepcopy(self.users.get(str(user_id)) or {})}

    def friend_request(self, user_id, message=None):
        self.calls.append(("friend_request", str(user_id), message))
        return {"status": "pending"}

    def delete_friend(self, user_id):
        self.calls.append(("delete_friend", str(user_id)))
        return {"ok": True}

    def list_friends(self, cursor=None, limit=30):
        return self._env(self.friends)

    def list_requests(self, direction=None, status=None, cursor=None, limit=30):
        return self._env(self.requests)

    def action_request(self, kind, request_id, action):
        self.calls.append(("action_request", str(kind), str(request_id), action))
        return {"status": action}

    def apply_to_group(self, conv_id, message=""):
        self.calls.append(("apply_to_group", str(conv_id), str(message)))
        return {"status": "pending"}

    def list_join_requests(self, cursor=None, limit=30):
        self.calls.append(("list_join_requests",))
        return self._env(copy.deepcopy(self.join_requests))


class FakeChatWs:
    def __init__(self) -> None:
        self.subscribed: list[list[str]] = []
        self.resumed: list[tuple[str, int]] = []

    def subscribe(self, conversation_ids):
        self.subscribed.append([str(cid) for cid in conversation_ids])
        return True

    def resume(self, conversation_id, last_message_seq=0):
        self.resumed.append((str(conversation_id), int(last_message_seq)))
        return True

    def stop(self) -> None:
        pass

    def close(self) -> None:
        pass


def make_runtime(tmp_path: Path, client: FakeClient | None = None, *, clock=None, ws_factory=None):
    client = client or FakeClient()
    factory = FakePageFactory()
    runtime = Runtime(
        client,
        SqliteStore(tmp_path / "state.db"),
        page_factory=factory,
        width=100,
        clock=clock or (lambda: "12:00:00"),
        ws_factory=ws_factory,
    )
    return runtime, client, factory


# ---------------------------------------------------------------------------
# Parser / global navigation
# ---------------------------------------------------------------------------
def test_phase2_aliases_accept_slash_and_bare():
    for command, name in [
        ("h", "home"),
        ("/h", "home"),
        ("gr", "groups"),
        ("v", "voice"),
        ("l", "live"),
        ("p", "posts"),
        ("g", "games"),
        ("m", "messages"),
        ("s", "search"),
        ("me", "me"),
        ("fav", "favorites"),
        ("user", "user"),
    ]:
        assert parse(command).name == name


def test_global_pages_reach_their_routes(tmp_path):
    runtime, client, factory = make_runtime(tmp_path)
    try:
        assert runtime.execute("h").page.route == "/home"
        assert runtime.execute("gr").page.route == "/groups"
        assert runtime.execute("v").page.route == "/voice"
        assert runtime.execute("l").page.route == "/live"
        assert runtime.execute("p").page.route == "/posts"
        assert runtime.execute("g").page.route == "/games"
        assert runtime.execute("m").page.route == "/messages"
        assert runtime.execute("s 天气").page.route == "/search"
        assert runtime.execute("me").page.route == "/profile"
        assert runtime.execute("fav").page.route == "/favorites"
    finally:
        runtime.close()


# ---------------------------------------------------------------------------
# Home / group tabs
# ---------------------------------------------------------------------------
def test_home_is_recent_group_chat_not_group_list(tmp_path):
    runtime, client, factory = make_runtime(tmp_path)
    try:
        result = runtime.execute("h")
        assert result.ok, result.error
        page = result.page
        assert page.route == "/home"
        assert page.data["view"] == "chat"
        assert page.data["conv_id"] == "g1"
        assert page.data["home"] is True
        assert "群消息1" in page.text
        assert not any(name == "build_home" for name, _ in factory.calls)
        assert ("g1", "chat") in factory.scenes
        assert all(not a.startswith("/") for a in page.actions)
        assert any(a.startswith("gr open ") and a.endswith("<tab>") for a in page.actions)
    finally:
        runtime.close()


def test_home_without_groups_shows_empty_state(tmp_path):
    client = FakeClient()
    client.groups = []
    runtime, client, factory = make_runtime(tmp_path, client)
    try:
        page = runtime.execute("h").page
        assert page.route == "/home"
        assert page.data["view"] == "home"
        assert "还没有加入群聊" in page.text
        assert any(name == "build_home" for name, _ in factory.calls)
    finally:
        runtime.close()


def test_gr_open_chat_can_send_text_in_one_command(tmp_path):
    runtime, client, factory = make_runtime(tmp_path)
    try:
        result = runtime.execute("gr open g1 chat text 收到，马上处理")
        assert result.ok, result.error
        assert result.page.route == "/group/g1/chat"
        assert client.sent[-1][0] == "g1"
        assert client.sent[-1][1]["type"] == "text"
        assert client.sent[-1][1]["content"] == "收到，马上处理"
        assert client.sent[-1][1]["subgroup_id"] == "sg1"

        # Bare content after the tab is a text reply as well.
        runtime.execute("gr open g1 chat 第二条")
        assert client.sent[-1][1]["content"] == "第二条"
    finally:
        runtime.close()


def test_gr_open_chat_image_and_non_chat_tab_guard(tmp_path):
    runtime, client, factory = make_runtime(tmp_path)
    try:
        result = runtime.execute("gr open g1 chat image C:/tmp/pic.png")
        assert result.ok, result.error
        payload = client.sent[-1][1]
        assert payload["segments"][0]["type"] == "image"
        assert payload["subgroup_id"] == "sg1"

        bad = runtime.execute("gr open g1 voice text 不该发出")
        assert not bad.ok
        assert "chat" in bad.error
    finally:
        runtime.close()


def test_gr_subgroup_can_send_text_in_one_command(tmp_path):
    runtime, client, factory = make_runtime(tmp_path)
    try:
        runtime.execute("gr open g1 chat")
        page = runtime.execute("gr subgroup sg2 text 子群回复").page
        assert page.data["subgroup_id"] == "sg2"
        assert client.sent[-1][1]["content"] == "子群回复"
        assert client.sent[-1][1]["subgroup_id"] == "sg2"
    finally:
        runtime.close()


def test_progressive_navigation_gr_tab_open(tmp_path):
    runtime, client, factory = make_runtime(tmp_path)
    try:
        assert runtime.execute("gr").page.route == "/groups"
        assert runtime.execute("tab 语音").page.route == "/group/g1/voice"
        assert runtime.execute("open v1").page.route == "/voice/v1"

        runtime.execute("h")
        assert runtime.execute("gr").ok
        assert runtime.execute("open g1").page.route == "/group/g1/chat"
        assert runtime.execute("tab posts").page.route == "/group/g1/posts"
        assert runtime.execute("open p1").page.route == "/posts/p1"
    finally:
        runtime.close()


def test_progressive_chats_and_message_tabs(tmp_path):
    runtime, client, factory = make_runtime(tmp_path)
    try:
        assert runtime.execute("chats").page.route == "/messages"
        assert runtime.execute("tab 好友").page.route == "/messages/friends"
        assert runtime.execute("tab 认证").page.route == "/messages/requests"
        assert runtime.execute("tab 私信").page.route == "/messages"
        assert runtime.execute("open u2").page.route == "/chat/c1"
    finally:
        runtime.close()


def test_tab_requires_a_group_or_message_page(tmp_path):
    runtime, client, factory = make_runtime(tmp_path)
    try:
        runtime.execute("h")
        result = runtime.execute("tab 语音")
        assert not result.ok
        assert "tab" in result.error
    finally:
        runtime.close()


def test_group_tabs_all_scenes(tmp_path):
    runtime, client, factory = make_runtime(tmp_path)
    try:
        for tab in ("voice", "live", "posts", "games", "info"):
            result = runtime.execute(f"gr open g1 {tab}")
            assert result.ok, result.error
            page = result.page
            assert page.route == f"/group/g1/{tab}"
            assert page.data["view"] == f"group_{tab}"
            assert page.data["tab"] == tab
        assert [scene for _, scene in factory.scenes] == ["voice", "live", "posts", "games", "info"]
        info = runtime.execute("gr open g1 info").page
        assert info.data["payload"]["members"]
        assert any(call[0] == "list_conversation_members" for call in client.calls)
    finally:
        runtime.close()


def test_direct_numeric_backend_ids_open_from_home(tmp_path):
    client = FakeClient()
    client.posts.append({"id": "11", "title": "直接帖子", "content": "正文"})
    client.voice_rooms.append({"id": "7", "name": "直接语音房", "member_count": 0})
    client.live_rooms.append({"id": "54", "title": "直接直播间", "status": "live"})
    client.game_rooms.append({"id": "7", "name": "直接桌游室", "status": "waiting"})
    runtime, client, factory = make_runtime(tmp_path, client)
    try:
        runtime.execute("h")
        assert runtime.execute("p open 11").page.route == "/posts/11"
        assert runtime.execute("v open 7").page.route == "/voice/7"
        assert runtime.execute("l open 54").page.route == "/live/54"
        assert runtime.execute("g open 7").page.route == "/games/7"
    finally:
        runtime.close()


def test_group_switch_hints_are_visible(tmp_path):
    runtime, client, factory = make_runtime(tmp_path)
    try:
        home = runtime.execute("h").page
        assert "群切换 gr" in home.text
        assert "子群切换 gr subgroup <id>" in home.text
        assert "群页切换 gr tab <tab>" in home.text

        chat_page = runtime.execute("gr open g1 chat").page
        assert "群切换 gr" in chat_page.text
        assert "子群切换 gr subgroup <id>" in chat_page.text
        assert "群页切换 gr tab <tab>" in chat_page.text
    finally:
        runtime.close()


def test_direct_group_id_and_gr_tab_on_that_group(tmp_path):
    runtime, client, factory = make_runtime(tmp_path)
    try:
        runtime.execute("h")
        opened = runtime.execute("gr open 20 chat")
        assert opened.ok, opened.error
        assert opened.page.route == "/group/20/chat"
        assert opened.page.data["conv_id"] == "20"
        assert not opened.page.error

        info_result = runtime.execute("gr open 20 info")
        assert info_result.ok, info_result.error
        assert info_result.page.route == "/group/20/info"
        assert "群主：小鹿" in info_result.page.text

        voice = runtime.execute("gr tab voice").page
        assert voice.route == "/group/20/voice"
        assert voice.data["conv_id"] == "20"
    finally:
        runtime.close()


def test_gr_tab_switches_current_group_scene(tmp_path):
    runtime, client, factory = make_runtime(tmp_path)
    try:
        runtime.execute("h")
        voice = runtime.execute("gr tab voice").page
        assert voice.route == "/group/g1/voice"
        assert voice.data["tab"] == "voice"
        info = runtime.execute("gr tab info").page
        assert info.route == "/group/g1/info"
        chat_page = runtime.execute("gr tab chat").page
        assert chat_page.route == "/group/g1/chat"
    finally:
        runtime.close()


def test_chinese_tab_and_message_aliases(tmp_path):
    runtime, client, factory = make_runtime(tmp_path)
    try:
        assert runtime.execute("m 私信").page.route == "/messages"
        assert runtime.execute("m private").page.route == "/messages"
        runtime.execute("gr open 20 chat")
        assert runtime.execute("gr tab 聊天").page.route == "/group/20/chat"
        assert runtime.execute("gr tab 语音").page.route == "/group/20/voice"
        assert runtime.execute("gr open 20 直播").page.route == "/group/20/live"
        assert runtime.execute("gr open 20 群资料").page.route == "/group/20/info"
    finally:
        runtime.close()


def test_group_join_apply_and_approve_chain(tmp_path):
    runtime, client, factory = make_runtime(tmp_path)
    try:
        joined = runtime.execute("gr join 20 --message 申请入群")
        assert joined.ok, joined.error
        assert joined.page.route == "/group/20/info"
        assert any(call[0] == "apply_to_group" and call[1] == "20" for call in client.calls)

        requests_page = runtime.execute("gr requests 20").page
        assert requests_page.route == "/group/20/requests"
        assert "小鹿" in requests_page.text
        result = runtime.execute("gr approve 1")
        assert result.ok, result.error
        assert any(call[0] == "action_request" and call[1] == "join" and call[2] == "j1" for call in client.calls)
    finally:
        runtime.close()


def test_gr_policy_sets_join_policy(tmp_path):
    runtime, client, factory = make_runtime(tmp_path)
    try:
        runtime.execute("gr open 20 info")
        page = runtime.execute("gr policy application").page
        assert page.route == "/group/20/info"
        assert any(
            call[0] == "patch_conversation"
            and call[2].get("join_policy") == "application"
            for call in client.calls
        )
        assert "gr policy public|application" in page.text
    finally:
        runtime.close()


def test_default_group_does_not_leak_other_subgroup_messages(tmp_path):
    client = FakeClient()
    client.messages["g1"] = [
        {"id": "1", "conversation_id": "g1", "sender_id": "u2", "type": "text",
         "content": "默认组消息", "seq": 1, "read_by_me": True, "subgroup_id": "sg1"},
        {"id": "2", "conversation_id": "g1", "sender_id": "u2", "type": "text",
         "content": "夜谈子群消息", "seq": 2, "read_by_me": True, "subgroup_id": "sg2"},
    ]
    runtime, client, factory = make_runtime(tmp_path, client)
    try:
        page = runtime.execute("gr open g1 chat").page
        assert page.data["subgroup_id"] == "sg1"
        assert "默认组消息" in page.text
        assert "夜谈子群消息" not in page.text

        sub = runtime.execute("gr subgroup sg2").page
        assert sub.data["subgroup_id"] == "sg2"
        assert "夜谈子群消息" in sub.text
        assert "默认组消息" not in sub.text

        again = runtime.execute("gr open g1 chat").page
        assert again.data["subgroup_id"] == "sg1"
        assert "默认组消息" in again.text
        assert "夜谈子群消息" not in again.text
    finally:
        runtime.close()


def test_group_management_commands_on_owner_group(tmp_path):
    runtime, client, factory = make_runtime(tmp_path)
    try:
        runtime.execute("gr open 20 info")
        assert runtime.execute("gr members 20").page.route == "/group/20/info"
        assert runtime.execute("gr edit 20 --title 新群名 --announcement 公告").page.route == "/group/20/info"
        assert any(call[0] == "patch_conversation" for call in client.calls)

        pinned = runtime.execute("gr pin 20")
        assert pinned.ok and pinned.page.route == "/groups"
        assert any(call[0] == "toggle_pin_conversation" and call[2] is True for call in client.calls)
        runtime.execute("gr unpin 20")

        created = runtime.execute("gr create 新群 --member u2")
        assert created.ok, created.error
        assert created.page.route == "/group/99/chat"
        assert any(call[0] == "create_group_conversation" for call in client.calls)

        runtime.execute("gr open 20 info")
        runtime.execute("gr role u2 admin")
        assert any(call[0] == "set_member_role" and call[3] == "admin" for call in client.calls)
        runtime.execute("gr kick u2 --yes")
        assert any(call[0] == "remove_member" and call[2] == "u2" for call in client.calls)
        runtime.execute("gr transfer u2 --yes")
        assert any(call[0] == "transfer_group_owner" and call[2] == "u2" for call in client.calls)

        runtime.execute("gr subgroup add 新子群")
        assert any(call[0] == "create_subgroup" for call in client.calls)
        runtime.execute("gr subgroup rename s20a 改名子群")
        assert any(call[0] == "update_subgroup" and call[3] == "改名子群" for call in client.calls)
        runtime.execute("gr subgroup mute s20a")
        assert any(call[0] == "update_subgroup" and call[4] is True for call in client.calls)
        runtime.execute("gr subgroup delete s20a")
        assert any(call[0] == "delete_subgroup" for call in client.calls)

        left = runtime.execute("gr leave --yes")
        assert left.page.route == "/groups"
        assert any(call[0] == "leave_group" for call in client.calls)
        runtime.execute("gr open 20 info")
        runtime.execute("gr dissolve 20 --yes")
        assert any(call[0] == "dissolve_group" and call[1] == "20" for call in client.calls)
    finally:
        runtime.close()


def test_gr_subgroup_loads_that_subgroups_messages(tmp_path):
    runtime, client, factory = make_runtime(tmp_path)
    try:
        runtime.execute("gr open g1 chat")
        page = runtime.execute("gr subgroup sg2").page
        assert page.route == "/group/g1/chat"
        assert page.data["subgroup_id"] == "sg2"
        assert page.data["refresh_command"] == "gr subgroup sg2"
        calls = [call for call in client.calls if call[0] == "list_messages"]
        assert calls and calls[-1][2] == "sg2"
        assert "子群切换 gr subgroup <id>" in page.text
    finally:
        runtime.close()


def test_invalid_open_and_detail_context_guards(tmp_path):
    runtime, client, factory = make_runtime(tmp_path)
    try:
        runtime.execute("p")
        bad = runtime.execute("p open abc")
        assert not bad.ok
        assert "id 必须是数字" in (bad.error or "")
        assert not any(call[0] == "get_post" and call[1] == "abc" for call in client.calls)

        runtime.execute("g")
        bad = runtime.execute("g open abc")
        assert not bad.ok
        assert "id 必须是数字" in (bad.error or "")

        runtime.execute("p")
        bad_comment = runtime.execute("p comment hi")
        assert not bad_comment.ok
        assert "当前页面不是帖子详情" in (bad_comment.error or "")
        assert not any(call[0] == "create_comment" for call in client.calls)
        bad_edit = runtime.execute("p edit abc")
        assert not bad_edit.ok
        assert "p edit" in (bad_edit.error or "")

        runtime.execute("p open p1")
        missing_to = runtime.execute("p share")
        assert not missing_to.ok
        assert "p share --to" in (missing_to.error or "")
    finally:
        runtime.close()


def test_posts_hub_has_no_next_action_when_has_more_false(tmp_path):
    runtime, client, factory = make_runtime(tmp_path)
    try:
        page = runtime.execute("p").page
        assert page.data["has_more"] is False
        assert not any(str(action).startswith("n ") for action in page.actions)
    finally:
        runtime.close()


def test_group_chat_page_has_tab_hint(tmp_path):
    runtime, client, factory = make_runtime(tmp_path)
    try:
        page = runtime.execute("gr open g1 chat").page
        assert page.route == "/group/g1/chat"
        assert page.data["tab"] == "chat"
        assert any(a.startswith("gr open ") and a.endswith("<tab>") for a in page.actions)
        assert all(not a.startswith("/") for a in page.actions)
    finally:
        runtime.close()


# ---------------------------------------------------------------------------
# Voice
# ---------------------------------------------------------------------------
def test_voice_hub_filters_and_room_commands(tmp_path):
    runtime, client, factory = make_runtime(tmp_path)
    try:
        runtime.execute("v")
        page = runtime.execute("v --filter mine").page
        assert page.route == "/voice"
        assert page.data["filter"] == "mine"

        runtime.execute("v")
        page = runtime.execute("v open v1").page
        assert page.route == "/voice/v1"
        assert page.data["view"] == "voice_room"
        assert page.data["members"] and page.data["messages"]

        page = runtime.execute("v members").page
        assert page.route == "/voice/v1"
        before = runtime.execute("v text 你好").page
        assert "先 v rejoin" in before.text
        assert not client.sent
        runtime.execute("v rejoin")
        page = runtime.execute("v text 你好").page
        assert client.sent[-1][0] == "voice:v1"
        assert client.sent[-1][1]["content"] == "你好"
        page = runtime.execute("v image a.png").page
        assert client.sent[-1][1]["segments"][-1]["type"] == "image"

        runtime.execute("v kick u2 --yes")
        assert any(call[0] == "voice_member_action" and call[3] == "kick" for call in client.calls)
        runtime.execute("v transfer u2 --yes")
        assert any(call[0] == "voice_member_action" and call[3] == "transfer" for call in client.calls)

        runtime.execute("v leave --yes")
        assert any(call[0] == "leave_voice" for call in client.calls)
        assert runtime.read().route == "/voice"
    finally:
        runtime.close()


def test_post_and_profile_editor_forms_use_builders(tmp_path):
    runtime, client, factory = make_runtime(tmp_path)
    try:
        post = runtime.execute("p create").page
        assert post.route == "/posts/new"
        assert post.data["view"] == "post_create"
        assert "form post" in post.text
        assert any(name == "build_post_editor" for name, _ in factory.calls)

        me = runtime.execute("me edit").page
        assert me.route == "/profile/edit"
        assert me.data["view"] == "profile_edit"
        assert "form profile" in me.text
        assert any(name == "build_profile_editor" for name, _ in factory.calls)
    finally:
        runtime.close()


def test_bare_create_commands_show_form_pages(tmp_path):
    runtime, client, factory = make_runtime(tmp_path)
    try:
        voice = runtime.execute("v create").page
        assert voice.route == "/voice/create"
        assert voice.data["view"] == "voice_create"
        assert any(name == "build_voice_create" for name, _ in factory.calls)
        live = runtime.execute("l create").page
        assert live.route == "/live/create"
        assert live.data["view"] == "live_create"
        game = runtime.execute("g create").page
        assert game.route == "/games/create"
        assert game.data["view"] == "game_create"
        for page in (voice, live, game):
            assert len(page.actions) <= 7
            assert all(not a.startswith("/") for a in page.actions)
    finally:
        runtime.close()


def test_voice_create_delete_studio(tmp_path):
    runtime, client, factory = make_runtime(tmp_path)
    try:
        page = runtime.execute("v create --name 新房间").page
        assert page.route == "/voice/v9"
        assert any(call[0] == "create_voice_room" for call in client.calls)
        assert any(call[0] == "join_voice" and call[1] == "v9" for call in client.calls)
        assert page.data["room"].get("joined") is True
        page = runtime.execute("v delete --yes").page
        assert page.route == "/voice"
        assert any(call[0] == "delete_voice_room" for call in client.calls)
        studio = runtime.execute("v studio").page
        assert studio.route == "/voice/studio"
        assert studio.data["view"] == "voice_studio"
        assert any(name == "build_voice_studio" for name, _ in factory.calls)
    finally:
        runtime.close()


# ---------------------------------------------------------------------------
# Live
# ---------------------------------------------------------------------------
def test_live_hub_room_and_actions(tmp_path):
    runtime, client, factory = make_runtime(tmp_path)
    try:
        page = runtime.execute("l --filter live").page
        assert page.route == "/live"
        page = runtime.execute("l open l1").page
        assert page.route == "/live/l1"
        assert page.data["view"] == "live_room"

        status_page = runtime.execute("l status").page
        assert "直播状态" in status_page.text
        viewers_page = runtime.execute("l viewers").page
        assert "观众" in viewers_page.text
        runtime.execute("l danmaku 加油")
        assert client.sent[-1][0] == "live:l1"

        page = runtime.execute("l next").page
        assert page.route == "/live/l2"
        page = runtime.execute("l prev").page
        assert page.route == "/live/l1"

        page = runtime.execute("l start").page
        assert any(call[0] == "start_live" for call in client.calls)
        page = runtime.execute("l stop").page
        assert any(call[0] == "stop_live" for call in client.calls)
        runtime.execute("l edit --title 新标题")
        assert any(call[0] == "update_live_room" for call in client.calls)
    finally:
        runtime.close()


def test_live_addresses_mask_stream_secret(tmp_path):
    runtime, client, factory = make_runtime(tmp_path)
    try:
        runtime.execute("l")
        runtime.execute("l open l1")
        page = runtime.execute("l addresses").page
        assert page.route == "/live/l1/addresses"
        assert "live-secret" not in page.text
        assert "abc" not in page.text
        assert "***" in page.text
    finally:
        runtime.close()


def test_live_create_studio_delete(tmp_path):
    runtime, client, factory = make_runtime(tmp_path)
    try:
        page = runtime.execute("l create --title 新直播").page
        assert page.route == "/live/l9"
        assert any(call[0] == "create_live_room" for call in client.calls)
        assert runtime.execute("l studio").page.route == "/live/studio"
        start_page = runtime.execute("l start l9").page
        assert start_page.route == "/live/studio"
        assert any(call[0] == "start_live" for call in client.calls)
        runtime.execute("l stop l9")
        assert any(call[0] == "stop_live" for call in client.calls)
        assert runtime.execute("l addresses l9").page.route == "/live/l9/addresses"
        runtime.execute("l studio")
        page = runtime.execute("l delete").page
        assert page.route == "/live/studio"
        assert any(call[0] == "delete_live_room" for call in client.calls)
    finally:
        runtime.close()


# ---------------------------------------------------------------------------
# Posts
# ---------------------------------------------------------------------------
def test_posts_hub_detail_comment_create_edit_delete(tmp_path):
    runtime, client, factory = make_runtime(tmp_path)
    try:
        page = runtime.execute("p --filter hot").page
        assert page.route == "/posts"
        page = runtime.execute("p open p1").page
        assert page.route == "/posts/p1"
        assert page.data["view"] == "post"
        assert any(call[0] == "record_post_view" for call in client.calls)
        comments = [action for action in page.actions if action.startswith("p comment")]
        assert "p comment <内容>" in comments, comments
        assert any("p comment --image" in action for action in comments), comments

        bare = runtime.execute("p comment").page
        assert "p comment <内容>" in bare.text
        assert not bare.error
        runtime.execute("p comment 好帖")
        assert any(call[0] == "create_comment" for call in client.calls)
        runtime.execute("p reply cm1 同意")
        replies = [call for call in client.calls if call[0] == "create_comment"]
        assert replies[-1][2].get("reply_to") == "cm1"
        runtime.execute("p reply cm1 再次")
        replies = [call for call in client.calls if call[0] == "create_comment"]
        assert replies[-1][2].get("reply_to") == "cm1"
        runtime.execute("p del-comment cm1 --yes")
        assert any(call[0] == "delete_comment" and call[2] == "cm1" for call in client.calls)

        page = runtime.execute("p create --title 新帖 --content 正文").page
        assert page.route == "/posts/p9"
        page = runtime.execute("p edit --title 改标题").page
        assert any(call[0] == "update_post" for call in client.calls)
        page = runtime.execute("p delete --yes").page
        assert page.route == "/posts"
        assert any(call[0] == "delete_post" for call in client.calls)
    finally:
        runtime.close()


def test_posts_mine_and_user(tmp_path):
    runtime, client, factory = make_runtime(tmp_path)
    try:
        mine = runtime.execute("p mine").page
        assert mine.route == "/posts/mine"
        assert mine.data["view"] == "posts_mine"
        user_page = runtime.execute("p user u2").page
        assert user_page.route == "/user/u2/posts"
        assert user_page.data["view"] == "user_posts"
        calls = [args for name, args in factory.calls if name == "build_user_posts"]
        assert calls and calls[-1][0].get("nickname") == "小鹿"
        assert calls[-1][0].get("id") == "u2"
    finally:
        runtime.close()


# ---------------------------------------------------------------------------
# Games
# ---------------------------------------------------------------------------
def test_games_hub_room_and_owner_actions(tmp_path):
    runtime, client, factory = make_runtime(tmp_path)
    try:
        assert runtime.execute("g --filter waiting").page.route == "/games"
        page = runtime.execute("g open gm1").page
        assert page.route == "/games/gm1"
        runtime.execute("g join")
        assert any(call[0] == "join_game" and call[1] == "gm1" for call in client.calls)
        runtime.execute("g members")
        runtime.execute("g kick u2 --yes")
        assert any(call[0] == "kick_game" for call in client.calls)
        runtime.execute("g transfer u2 --yes")
        assert any(call[0] == "transfer_game" for call in client.calls)
        page = runtime.execute("g create --name 新桌游").page
        assert page.route == "/games/gm9"
        assert any(call[0] == "join_game" and call[1] == "gm9" for call in client.calls)
        assert page.data["room"].get("is_member") is True
        page = runtime.execute("g leave --yes").page
        assert page.route == "/games"
        runtime.execute("g open gm1")
        page = runtime.execute("g delete --yes").page
        assert page.route == "/games"
        assert any(call[0] == "delete_game" for call in client.calls)
    finally:
        runtime.close()


# ---------------------------------------------------------------------------
# Messages
# ---------------------------------------------------------------------------
def test_message_center_tabs_and_request_actions(tmp_path):
    runtime, client, factory = make_runtime(tmp_path)
    try:
        page = runtime.execute("m").page
        assert page.route == "/messages" and page.data["tab"] == "private"
        page = runtime.execute("m friends").page
        assert page.route == "/messages/friends"
        assert page.data["tab_line"] == "消息  私信  [好友]  认证"
        preview = runtime.execute("m remove u2").page
        assert "确认删除好友" in preview.text
        assert not any(call[0] == "delete_friend" for call in client.calls)
        runtime.execute("m remove u2 --yes")
        assert any(call[0] == "delete_friend" for call in client.calls)
        page = runtime.execute("m requests").page
        assert page.route == "/messages/requests"
        assert page.data["tab_line"] == "消息  私信  好友  [认证]"
        runtime.execute("m accept r1")
        assert ("action_request", "friend", "r1", "accept") in [
            tuple(str(part) for part in call) for call in client.calls
        ]
        runtime.execute("m reject r1")
        runtime.execute("m notice read j1")
        assert any(call[0] == "action_request" and call[3] == "read" for call in client.calls)
        assert runtime.execute("m open u2").page.route == "/chat/c1"
    finally:
        runtime.close()


# ---------------------------------------------------------------------------
# Search
# ---------------------------------------------------------------------------
def test_search_query_history_clear_and_open(tmp_path):
    runtime, client, factory = make_runtime(tmp_path)
    try:
        page = runtime.execute("s 天气").page
        assert page.route == "/search"
        assert page.data["query"] == "天气"
        assert page.data["result_index"]
        assert "天气" in page.data["history"]
        assert runtime.execute("s open u2").page.route == "/user/u2"
        runtime.execute("s 天气")
        assert runtime.execute("s open p1").page.route == "/posts/p1"
        page = runtime.execute("s --history").page
        assert page.data["query"] == ""
        page = runtime.execute("s --clear-history").page
        assert page.data["history"] == []
    finally:
        runtime.close()


# ---------------------------------------------------------------------------
# Me / user / favorites
# ---------------------------------------------------------------------------
def test_me_signature_show_content_password_email(tmp_path):
    runtime, client, factory = make_runtime(tmp_path)
    try:
        runtime.execute("me edit --bio 新签名")
        assert any(
            call[0] == "update_profile" and call[1].get("signature") == "新签名"
            and "bio" not in call[1]
            for call in client.calls
        )
        runtime.execute("me show-content on")
        assert any(
            call[0] == "update_profile" and call[1].get("show_content") is True
            for call in client.calls
        )
        runtime.execute("me password --code 123456 --new secret")
        assert any(call[0] == "change_password" for call in client.calls)
        runtime.execute("me email --email a@b.com --code 654321 --current-code 111111")
        assert any(
            call[0] == "change_email"
            and call[1] == {"new_email": "a@b.com", "new_code": "654321", "current_code": "111111"}
            for call in client.calls
        )
        page = runtime.execute("me show-content").page
        assert page.route == "/profile/show-content"
    finally:
        runtime.close()


def test_me_profile_edit_status_privacy(tmp_path):
    runtime, client, factory = make_runtime(tmp_path)
    try:
        assert runtime.execute("me").page.route == "/profile"
        assert runtime.execute("me edit").page.route == "/profile/edit"
        runtime.execute("me edit --nickname 新名字")
        assert any(call[0] == "update_profile" for call in client.calls)
        runtime.execute("me status 忙碌")
        assert any(call[0] == "update_profile" and call[1].get("status") == "忙碌" for call in client.calls)
        runtime.execute("me show-content on")
        assert any(call[0] == "update_profile" and call[1].get("show_content") is True for call in client.calls)
        status_page = runtime.execute("me status").page
        assert status_page.route == "/profile/status"
        assert "当前状态" in status_page.text
        assert "提交：me status" in status_page.text
        assert any(name == "build_profile_status" for name, _ in factory.calls)
        assert runtime.execute("me privacy").page.route == "/profile/privacy"
    finally:
        runtime.close()


def test_user_profile_friend_and_message(tmp_path):
    runtime, client, factory = make_runtime(tmp_path)
    try:
        page = runtime.execute("user u2").page
        assert page.route == "/user/u2"
        runtime.execute("user friend u2")
        assert any(call[0] == "friend_request" for call in client.calls)
        page = runtime.execute("user message u2").page
        assert page.route == "/chat/c1"
    finally:
        runtime.close()


def test_favorites_add_and_current_target_actions(tmp_path):
    runtime, client, factory = make_runtime(tmp_path)
    try:
        assert runtime.execute("fav add post p1").page.route == "/favorites"
        assert any(call[0] == "add_favorite" and call[1] == "post" and call[2] == "p1" for call in client.calls)

        runtime.execute("p")
        runtime.execute("p open p1")
        post_page = runtime.execute("p fav").page
        assert any(call[0] == "add_favorite" and call[1] == "post" for call in client.calls)
        assert "收藏: p fav" in post_page.text

        shared = runtime.execute("p share --to c1").page
        assert shared.route == "/posts/p1"
        assert "已分享到" in shared.text
        edit_page = runtime.execute("p edit").page
        assert edit_page.route == "/posts/p1/edit"
        runtime.execute("b")
        deleted = runtime.execute("p delete --yes").page
        assert deleted.route == "/posts"
        assert client.sent[-1][1]["type"] == "share"
        assert client.sent[-1][1]["share_payload"]["share_type"] == "post"
        assert client.sent[-1][1]["share_payload"]["target_id"] == "p1"
        assert client.sent[-1][1]["share_payload"]["title"] == "第一篇"
    finally:
        runtime.close()


def test_favorites_open_and_remove(tmp_path):
    runtime, client, factory = make_runtime(tmp_path)
    try:
        assert runtime.execute("fav").page.route == "/favorites"
        assert runtime.execute("fav open fav1").page.route == "/chat/c1"
        runtime.execute("fav")
        page = runtime.execute("fav remove fav1").page
        assert page.route == "/favorites"
        assert any(call[0] == "remove_favorite" for call in client.calls)
    finally:
        runtime.close()


def test_latest_and_top_commands(tmp_path):
    client = FakeClient()
    client.messages["c1"] = [
        {"id": str(i), "conversation_id": "c1", "sender_id": "u2", "type": "text", "content": f"私信{i}", "seq": i, "read_by_me": True}
        for i in range(1, 41)
    ]
    runtime, client, factory = make_runtime(tmp_path, client)
    try:
        assert parse("e").name == "latest"
        assert parse("/latest").name == "latest"
        assert parse("t").name == "top"
        assert parse("/top").name == "top"

        runtime.execute("m")
        runtime.execute("m open u2")
        latest = runtime.execute("e").page
        assert [row["seq"] for row in latest.data["messages"]] == list(range(21, 41))
        assert latest.data.get("at_latest") is True

        top = runtime.execute("t").page
        assert [row["seq"] for row in top.data["messages"]] == list(range(1, 21))
        assert top.data.get("at_top") is True
    finally:
        runtime.close()


# ---------------------------------------------------------------------------
# Status / actions / errors / paging
# ---------------------------------------------------------------------------
def test_group_unread_status_reconciles_with_chat_header(tmp_path):
    client = FakeClient()
    client.badges["group_unread"] = 0
    client.groups[0]["unread_count"] = 29
    runtime, client, factory = make_runtime(tmp_path, client)
    try:
        page = runtime.execute("h").page
        assert page.data["conv"]["unread_count"] == 29
        assert page.status.group_unread == 29
        assert "●群 29" in page.status.render()
    finally:
        runtime.close()


def test_actions_are_bare_short_and_capped(tmp_path):
    runtime, client, factory = make_runtime(tmp_path)
    try:
        for command in ("h", "gr", "v", "l", "p", "g", "m", "s 天气", "me", "fav"):
            page = runtime.execute(command).page
            assert len(page.actions) <= 12, (command, page.actions)
            for action in page.actions:
                assert not action.startswith("/")
                assert "逐级叠加" not in action
                assert len(action) <= 32, action
        help_page = runtime.execute("?").page
        assert "命令可逐级叠加" in help_page.text
        assert "Phase 2" in help_page.text
    finally:
        runtime.close()


def test_every_advertised_action_token_is_a_command(tmp_path):
    runtime, client, factory = make_runtime(tmp_path)
    try:
        commands = [
            "h", "gr", "gr open g1 chat", "gr open g1 voice", "gr open g1 info",
            "v", "v open v1", "l", "l open l1", "l studio", "p", "p open p1",
            "p mine", "p user u2", "g", "g open gm1", "m", "m friends",
            "m requests", "s 天气", "me", "me edit", "me status", "fav",
        ]
        for command in commands:
            page = runtime.execute(command).page
            for action in page.actions:
                token = action.split(" ", 1)[0]
                assert token in COMMAND_ALIASES, (command, action)
        for alias in ("e", "latest", "t", "top"):
            assert alias in COMMAND_ALIASES
    finally:
        runtime.close()


def test_unknown_command_keeps_page_and_error_once(tmp_path):
    runtime, client, factory = make_runtime(tmp_path)
    try:
        runtime.execute("h")
        result = runtime.execute("nope")
        assert result.ok is False
        assert result.page.data["error_code"] == "INVALID_COMMAND"
        assert result.page.route == "/home"
        assert result.page.error and "未知命令" in result.page.error
        assert runtime.rev == 1
    finally:
        runtime.close()


def test_missing_builder_is_clean_unsupported_error(tmp_path):
    runtime, client, factory = make_runtime(tmp_path)
    try:
        runtime.execute("h")
        factory.build_voice_hub = None
        result = runtime.execute("v")
        assert result.ok is False
        assert result.page.data["error_code"] == "UNSUPPORTED"
        assert result.page.route == "/home"
        assert "页面尚未实现" in result.error
    finally:
        runtime.close()


def test_refresh_uses_page_refresh_command(tmp_path):
    runtime, client, factory = make_runtime(tmp_path)
    try:
        runtime.execute("v")
        runtime.execute("v open v1")
        before = len(factory.calls)
        page = runtime.execute("r").page
        assert page.route == "/voice/v1"
        assert len(factory.calls) > before
    finally:
        runtime.close()


def test_next_appends_hub_page_items(tmp_path):
    client = FakeClient()
    runtime, client, factory = make_runtime(tmp_path, client)
    try:
        page = runtime.execute("v").page
        page.data["has_more"] = True
        page.data["next_cursor"] = "next"
        runtime._state.current = page
        result = runtime.execute("n").page
        assert result.route == "/voice"
    finally:
        runtime.close()


def test_page_data_never_exposes_stream_keys(tmp_path):
    client = FakeClient()
    client.live_rooms[0].update(
        {
            "stream_key": "sk-live-secret",
            "rtmp": "rtmp://live.example/sk-live-secret",
            "rtmp_url": "rtmp://live.example/sk-live-secret",
            "stream_url": "https://live.example/secret.m3u8",
            "livekit_token": "lk-token",
        }
    )
    runtime, client, factory = make_runtime(tmp_path, client)
    try:
        page = runtime.execute("l").page
        blob = json.dumps(page.data, ensure_ascii=False)
        assert "sk-live-secret" not in blob
        assert "lk-token" not in blob
        assert "stream_key" not in blob
        assert "rtmp" not in blob
        assert "livekit" not in blob
        assert "live.example" not in blob
    finally:
        runtime.close()


# ---------------------------------------------------------------------------
# WS hot updates / listeners
# ---------------------------------------------------------------------------
def test_chat_ws_subscribes_conversations_and_resubscribes(tmp_path):
    fake_ws = FakeChatWs()
    runtime, client, factory = make_runtime(
        tmp_path, ws_factory=lambda on_event: fake_ws
    )
    try:
        runtime.execute("m")
        assert fake_ws.subscribed
        assert "c1" in fake_ws.subscribed[-1]
        runtime.execute("gr open g1 chat")
        assert "g1" in fake_ws.subscribed[-1]
        assert "c1" in fake_ws.subscribed[-1]

        count = len(fake_ws.subscribed)
        runtime.ws_bridge.handle_status("online")
        assert len(fake_ws.subscribed) > count
        assert {"g1", "c1"}.issubset(set(fake_ws.subscribed[-1]))
    finally:
        runtime.close()


def test_chat_ws_resumes_after_reconnect_and_consumes_subscribed_seq(tmp_path):
    fake_ws = FakeChatWs()
    runtime, client, factory = make_runtime(
        tmp_path, ws_factory=lambda on_event: fake_ws
    )
    try:
        runtime.execute("m open u2")
        runtime.ws_bridge.handle_status("online")
        assert not fake_ws.resumed

        runtime._on_ws_event(
            {"type": "chat.subscribed", "conversation_id": "c1", "last_seq": 41}
        )
        runtime.ws_bridge.handle_status("offline")
        runtime.ws_bridge.handle_status("online")

        assert ("c1", 41) in fake_ws.resumed
    finally:
        runtime.close()


def test_home_subscribes_both_group_and_private_conversations(tmp_path):
    fake_ws = FakeChatWs()
    runtime, client, factory = make_runtime(
        tmp_path, ws_factory=lambda on_event: fake_ws
    )
    try:
        runtime.execute("h")
        subscribed = set(fake_ws.subscribed[-1])
        assert "g1" in subscribed
        assert "c1" in subscribed

        before = runtime.read().status.private_unread
        # No conversation_type field: bridge must resolve c1 as private from
        # the primed conversation rows.
        runtime._on_ws_event(
            {
                "type": "message.new",
                "conversation_id": "c1",
                "sender_id": "u2",
                "message_id": "m-private",
                "content": "私信来了",
                "seq": 99,
            }
        )
        assert runtime.read().status.private_unread >= before + 1
    finally:
        runtime.close()


def test_read_refreshes_status_clock_without_command(tmp_path):
    now = ["10:00:00"]
    runtime, client, factory = make_runtime(tmp_path, clock=lambda: now[0])
    try:
        runtime.execute("h")
        before = runtime.read()
        assert before.status.clock == "10:00:00"
        rev = runtime.rev
        now[0] = "10:00:07"
        after = runtime.read()
        assert after.status.clock == "10:00:07"
        assert after.rev == rev
        assert runtime.rev == rev
    finally:
        runtime.close()


def test_ws_bridge_updates_page_and_notifies_listener(tmp_path, capsys):
    runtime, client, factory = make_runtime(tmp_path)
    events: list[dict] = []
    runtime.add_change_listener(events.append)
    try:
        runtime.execute("p")
        runtime._on_ws_event(
            {"type": "post.created", "post": {"id": "p3", "title": "新帖", "content": "正文3"}}
        )
        captured = capsys.readouterr()
        assert captured.out == ""
        page = runtime.read()
        assert any(str(row.get("id")) == "p3" for row in page.data.get("posts") or [])
        assert events and events[-1]["source"] == "ws"
        assert events[-1]["kind"] == "posts.created"
    finally:
        runtime.close()


def test_ws_bridge_favorite_and_live_events(tmp_path, capsys):
    runtime, client, factory = make_runtime(tmp_path)
    payloads: list[dict] = []
    runtime.add_change_listener(lambda payload: payloads.append(payload))
    try:
        runtime.execute("l")
        runtime.execute("l open l1")
        runtime._on_ws_event(
            {"type": "danmaku", "channel_id": "l1", "content": "来了", "id": "d9"}
        )
        page = runtime.read()
        assert any(str(row.get("id")) == "d9" for row in page.data.get("danmaku") or [])
        runtime.execute("fav")
        runtime._on_ws_event(
            {"type": "favorite.changed", "target_type": "post", "target_id": "p2", "action": "added", "favorite_id": "fav9"}
        )
        page = runtime.read()
        assert page.data.get("favorites")
        assert payloads and payloads[-1]["source"] == "ws"
        assert capsys.readouterr().out == ""
    finally:
        runtime.close()


def test_change_listener_zero_arg_and_exception_is_swallowed(tmp_path):
    runtime, client, factory = make_runtime(tmp_path)
    calls = {"zero": 0}

    def zero_arg():
        calls["zero"] += 1

    def boom(payload):
        raise RuntimeError("boom")

    runtime.add_change_listener(zero_arg)
    runtime.add_change_listener(boom)
    try:
        runtime.execute("h")
        assert calls["zero"] == 1
        runtime.remove_change_listener(zero_arg)
        runtime.execute("gr")
        assert calls["zero"] == 1
    finally:
        runtime.close()


def test_self_message_seq_does_not_repeat_nickname(tmp_path):
    runtime, client, factory = make_runtime(tmp_path)
    conv = {"id": "c1", "type": "private", "peer": {"id": "u2", "nickname": "小鹿"}}
    messages = [
        {
            "id": "1",
            "sender_id": "u1",
            "type": "text",
            "content": "我发的",
            "seq": 5,
            "created_at": "2026-12-11T10:00:00+08:00",
        },
        {
            "id": "2",
            "sender_id": "u2",
            "type": "text",
            "content": "对方发的",
            "seq": 6,
            "created_at": "2026-12-11T10:01:00+08:00",
        },
    ]
    page = build_private_chat(conv, messages, {})
    runtime._annotate_message_seqs(page, messages)
    try:
        assert "我 · #5" in page.text
        assert "我 · #5 我" not in page.text
        assert "#6 小鹿" in page.text
    finally:
        runtime.close()
