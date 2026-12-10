"""Phase 2 QA: hermetic acceptance tests for the Ayla CLI full-page replica.

Scope (owned by the QA role, no production edits):
- a page matrix derived from Ayla/web routes (src/App.tsx) and
  docs/plans/Ayla-CLI-全页面复刻实施计划.md;
- every web route maps to a CLI command and/or a page builder;
- home is the recent-group page (empty-state aware), not the group list;
- all group tabs + voice/live/posts/games/info/search/profile/favorites/
  messages pages render a text page with operation hints;
- operation hints shown to users omit the leading slash, while the command
  parser accepts both bare (h) and slashed (/h) forms;
- a page error is rendered once, in the body, before the operation line;
- WS event normalization exists (runtime/ws_bridge) and fake events never
  write to stdout.

The tests are hermetic: fake dict/list fixtures only, no server, no network.
Phase 2 builders are imported lazily. A missing module/function is reported as
a *coverage gap* via pytest.skip (visible with -rs) instead of crashing the
suite; when a builder exists its Page contract is asserted strictly.
"""
from __future__ import annotations

import importlib
import inspect
import json
import re
from pathlib import Path

import pytest

FIXTURE_DIR = Path(__file__).resolve().parent / "fixtures" / "pages"

SCENES = ["chat", "voice", "live", "posts", "games", "info"]

# Group tab labels from Ayla/web/src/components/group/GroupTopTabs.tsx +
# GroupPage's "info" scene.
TAB_KEYWORDS = ("聊天", "语音", "直播", "帖子", "桌游", "群资料")

# Exact App.tsx Route paths, used to keep the page matrix honest.
EXPECTED_WEB_ROUTES = [
    "/login",
    "/register",
    "/",
    "/group",
    "/home",
    "/voice",
    "/voice/:channelId",
    "/live",
    "/live/start/:channelId",
    "/live/:channelId",
    "/posts",
    "/posts/mine",
    "/posts/:postId",
    "/games",
    "/games/:roomId",
    "/messages",
    "/search",
    "/profile",
    "/user/:userId",
    "/user/:userId/posts",
    "/favorites",
    "/group/:id",
    "/group/:id/posts/:postId",
    "/group/:id/voice/:voiceChannelId",
    "/group/:id/live/:liveChannelId",
    "/group/:id/:scene",
    "/chat/:conversationId",
    "*",
]


# ---------------------------------------------------------------------------
# fixtures / loading
# ---------------------------------------------------------------------------
def _load(name: str):
    return json.loads((FIXTURE_DIR / name).read_text(encoding="utf-8"))


@pytest.fixture(scope="session")
def fake() -> dict:
    return _load("fake_data.json")


@pytest.fixture(scope="session")
def matrix() -> list:
    return _load("page_matrix.json")


@pytest.fixture(scope="session")
def ws_events() -> list:
    return _load("ws_events.json")


def _scene_payload(fake: dict, scene: str) -> dict:
    if scene == "chat":
        return {"messages": fake["chat_messages"], "subgroups": fake["group_detail"]["subgroups"]}
    if scene == "voice":
        return {
            "rooms": fake["voice"]["rooms"],
            "members": fake["voice"]["members"],
            "messages": fake["voice"]["messages"],
        }
    if scene == "live":
        return {
            "rooms": fake["live"]["rooms"],
            "status": fake["live"]["status"],
            "viewers": fake["live"]["viewers"],
            "danmaku": fake["live"]["danmaku"],
        }
    if scene == "posts":
        return {"posts": fake["posts"]["posts"]}
    if scene == "games":
        return {"rooms": fake["games"]["rooms"], "members": fake["games"]["members"]}
    if scene == "info":
        return {
            "members": fake["group_detail"]["members"],
            "announcement": fake["group_detail"]["announcement"],
            "settings": fake["group_detail"]["settings"],
        }
    raise ValueError(scene)


# ---------------------------------------------------------------------------
# generic Page assertions
# ---------------------------------------------------------------------------
def _field(page, name, default=None):
    if isinstance(page, dict):
        return page.get(name, default)
    return getattr(page, name, default)


def _render(page) -> str:
    from ayla_cli.render.text import render_page

    return render_page(page)


_SLASH_TOKEN = re.compile(r"(?<![\w/])/[A-Za-z?][\w-]*")
_ACTION_HEADERS = ("操作:", "操作：")


def _action_lines(rendered: str) -> list:
    lines = rendered.splitlines()
    out: list = []
    active = False
    for line in lines:
        if line.lstrip().startswith(_ACTION_HEADERS):
            active = True
            out.append(line)
            continue
        if active:
            if line.startswith("── 状态"):
                break
            out.append(line)
    return out


def assert_page(page, *, label: str = "", require_actions: bool = True) -> str:
    """Assert the Page contract + text-page requirements and return rendered text."""
    assert page is not None, f"{label}: builder returned None"
    route = str(_field(page, "route", "") or "")
    title = str(_field(page, "title", "") or "")
    actions = list(_field(page, "actions", []) or [])
    status = _field(page, "status", None)
    rev = _field(page, "rev", None)
    assert route, f"{label}: page.route must be non-empty"
    assert title, f"{label}: page.title must be non-empty"
    assert status is not None, f"{label}: page.status is required"
    assert isinstance(rev, int), f"{label}: page.rev must be int, got {type(rev).__name__}"
    rendered = _render(page)
    assert rendered.strip(), f"{label}: rendered page is empty"
    if require_actions:
        assert actions, f"{label}: page.actions must not be empty (operation hints required)"
        hint_lines = _action_lines(rendered)
        assert hint_lines, f"{label}: rendered page has no '操作:' hint line"
        bad = _SLASH_TOKEN.findall("\n".join(hint_lines))
        assert not bad, f"{label}: operation hints use a leading slash: {bad}"
    return rendered


def _import_builder(module: str, func: str):
    """Import a builder or skip with an explicit coverage-gap reason."""
    try:
        mod = importlib.import_module(f"ayla_cli.pages.{module}")
    except Exception as exc:  # noqa: BLE001 - surface any import-time gap
        pytest.skip(
            f"coverage gap: ayla_cli.pages.{module} not importable yet "
            f"({type(exc).__name__}: {exc})"
        )
    fn = getattr(mod, func, None)
    if not callable(fn):
        pytest.skip(f"coverage gap: ayla_cli.pages.{module}.{func} not implemented yet")
    return fn


def _maybe_builder(module: str, func: str):
    try:
        mod = importlib.import_module(f"ayla_cli.pages.{module}")
    except Exception:  # noqa: BLE001
        return None
    fn = getattr(mod, func, None)
    return fn if callable(fn) else None


def _call(fn, **candidates):
    """Call a builder with only the keyword arguments its signature accepts."""
    try:
        sig = inspect.signature(fn)
    except (TypeError, ValueError):
        return fn(**candidates)
    has_var_kw = any(p.kind is inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values())
    if has_var_kw:
        return fn(**candidates)
    kwargs = {name: candidates[name] for name in sig.parameters if name in candidates}
    return fn(**kwargs)


# ---------------------------------------------------------------------------
# builder registry (mirrors docs/plans/Ayla-CLI-全页面接口.md)
# ---------------------------------------------------------------------------
def _build_specs() -> list:
    specs = [
        {"id": "home_empty", "module": "home", "func": "build_home",
         "kwargs": lambda f: {"groups": [], "badges": f["badges"]}},
        {"id": "home_recent", "module": "home", "func": "build_home",
         "kwargs": lambda f: {"groups": f["groups"], "badges": f["badges"]}},
        {"id": "group_list", "module": "home", "func": "build_groups",
         "kwargs": lambda f: {"groups": f["groups"], "badges": f["badges"]}},
    ]
    for scene in SCENES:
        specs.append({
            "id": f"group_scene_{scene}",
            "module": "group",
            "func": "build_group_scene",
            "kwargs": (lambda s: lambda f: {
                "conv": f["group_detail"],
                "scene": s,
                "payload": _scene_payload(f, s),
                "badges": f["badges"],
            })(scene),
        })
    specs += [
        {"id": "voice_hub", "module": "voice", "func": "build_voice_hub",
         "kwargs": lambda f: {"rooms": f["voice"]["rooms"], "badges": f["badges"],
                              "filter_name": "all", "filter": "all"}},
        {"id": "voice_room", "module": "voice", "func": "build_voice_room",
         "kwargs": lambda f: {"room": f["voice"]["room"], "members": f["voice"]["members"],
                              "messages": f["voice"]["messages"], "badges": f["badges"]}},
        {"id": "live_hub", "module": "live", "func": "build_live_hub",
         "kwargs": lambda f: {"rooms": f["live"]["rooms"], "badges": f["badges"],
                              "filter_name": "all", "filter": "all"}},
        {"id": "live_room", "module": "live", "func": "build_live_room",
         "kwargs": lambda f: {"room": f["live"]["room"], "status": f["live"]["status"],
                              "viewers": f["live"]["viewers"], "danmaku": f["live"]["danmaku"],
                              "badges": f["badges"]}},
        {"id": "live_studio", "module": "live", "func": "build_live_studio",
         "kwargs": lambda f: {"rooms": f["live"]["rooms"], "badges": f["badges"]}},
        {"id": "games_hub", "module": "games", "func": "build_games_hub",
         "kwargs": lambda f: {"rooms": f["games"]["rooms"], "badges": f["badges"],
                              "filter_name": "all", "filter": "all"}},
        {"id": "game_room", "module": "games", "func": "build_game_room",
         "kwargs": lambda f: {"room": f["games"]["room"], "members": f["games"]["members"],
                              "badges": f["badges"]}},
        {"id": "posts_hub", "module": "posts", "func": "build_posts_hub",
         "kwargs": lambda f: {"posts": f["posts"]["posts"], "badges": f["badges"],
                              "filter_name": "all", "filter": "all"}},
        {"id": "post_detail", "module": "posts", "func": "build_post_detail",
         "kwargs": lambda f: {"post": f["posts"]["post"], "comments": f["posts"]["comments"],
                              "badges": f["badges"]}},
        {"id": "search", "module": "search", "func": "build_search",
         "kwargs": lambda f: {"query": "星海", "results": f["search"]["results"],
                              "history": f["search"]["history"], "badges": f["badges"],
                              "type_filter": "all", "filter": "all"}},
        {"id": "profile_me", "module": "profile", "func": "build_profile",
         "kwargs": lambda f: {"user": f["profile"]["me"], "content": f["profile"]["content"],
                              "badges": f["badges"]}},
        {"id": "user_profile", "module": "profile", "func": "build_user_profile",
         "kwargs": lambda f: {"user": f["profile"]["other"],
                              "relationship": f["profile"]["relationship"],
                              "posts": f["profile"]["user_posts"], "badges": f["badges"]}},
        {"id": "favorites", "module": "favorites", "func": "build_favorites",
         "kwargs": lambda f: {"items": f["favorites"]["items"], "badges": f["badges"],
                              "type_filter": "all", "filter": "all"}},
        {"id": "messages", "module": "messages", "func": "build_messages",
         "kwargs": lambda f: {"conversations": f["messages"]["private_conversations"],
                              "badges": f["badges"], "friends": f["messages"]["friends"],
                              "requests": f["messages"]["friend_requests"], "tab": "private"}},
        {"id": "private_chat", "module": "chat", "func": "build_private_chat",
         "kwargs": lambda f: {"conv": f["messages"]["private_conversations"][0],
                              "messages": f["chat_messages"], "badges": f["badges"]}},
    ]
    return specs


BUILDER_SPECS = _build_specs()


# ---------------------------------------------------------------------------
# page matrix
# ---------------------------------------------------------------------------
def test_page_matrix_covers_every_web_route(matrix):
    """Every Ayla/web route has a CLI command and/or page builder in the matrix."""
    rows = {str(row["web_route"]) for row in matrix}
    for route in EXPECTED_WEB_ROUTES:
        if route == "*":
            continue
        if route == "/group/:id/:scene":
            for scene in SCENES:
                assert f"/group/:id/{scene}" in rows, f"page matrix misses group scene route {scene}"
            continue
        assert route in rows, f"web route {route} has no CLI command / page builder mapping"
    for row in matrix:
        assert row.get("cli") or row.get("builder"), (
            f"matrix row {row['web_route']} maps to neither a command nor a builder"
        )


def test_page_matrix_matches_live_web_routes():
    """Guard against drift between the matrix and src/App.tsx (when Web is present)."""
    app = Path(__file__).resolve().parents[2] / "web" / "src" / "App.tsx"
    if not app.exists():
        pytest.skip("web App.tsx not present; static route expectation only")
    found = set(re.findall(r'path="([^"]+)"', app.read_text(encoding="utf-8")))
    expected = set(EXPECTED_WEB_ROUTES)
    assert found == expected, (
        "web routes changed; update page matrix/EXPECTED_WEB_ROUTES. "
        f"diff={sorted(found ^ expected)}"
    )


def test_builder_registry_covers_checklist():
    """The builder registry contains a builder for every page family in the checklist."""
    have = {f"{s['module']}.{s['func']}" for s in BUILDER_SPECS}
    required = {
        "home.build_home",
        "group.build_group_scene",
        "voice.build_voice_hub",
        "voice.build_voice_room",
        "live.build_live_hub",
        "live.build_live_room",
        "live.build_live_studio",
        "games.build_games_hub",
        "games.build_game_room",
        "posts.build_posts_hub",
        "posts.build_post_detail",
        "search.build_search",
        "profile.build_profile",
        "profile.build_user_profile",
        "favorites.build_favorites",
        "messages.build_messages",
    }
    assert required <= have, f"builder registry missing: {sorted(required - have)}"


# ---------------------------------------------------------------------------
# per-builder Page contract + operation hints + no leading slash
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("spec", BUILDER_SPECS, ids=[s["id"] for s in BUILDER_SPECS])
def test_page_builder_produces_text_page(spec, fake):
    fn = _import_builder(spec["module"], spec["func"])
    page = _call(fn, **spec["kwargs"](fake))
    assert_page(page, label=spec["id"])


def test_report_phase2_builder_coverage(capsys):
    """Print (do not fail on) the current Phase 2 builder coverage snapshot."""
    missing = sorted(
        f"{s['module']}.{s['func']}"
        for s in BUILDER_SPECS
        if _maybe_builder(s["module"], s["func"]) is None
    )
    with capsys.disabled():
        total = len(BUILDER_SPECS)
        print(f"\n[qa] Phase 2 page-builder coverage: {total - len(missing)}/{total} present")
        if missing:
            print("[qa] missing builders (coverage gaps): " + ", ".join(sorted(set(missing))))


# ---------------------------------------------------------------------------
# home: recent groups / empty state, not the group list
# ---------------------------------------------------------------------------
def test_home_is_recent_groups_not_group_list(fake):
    build_home = _import_builder("home", "build_home")

    empty = _call(build_home, groups=[], badges=fake["badges"])
    r_empty = _render(empty)
    assert str(_field(empty, "route")) == "/home", "home route must be /home"
    assert "还没有加入群聊" in r_empty, "home empty state must invite creating/joining a group"

    recent = _call(build_home, groups=fake["groups"], badges=fake["badges"])
    r_recent = _render(recent)
    assert str(_field(recent, "route")) == "/home"
    assert str(_field(recent, "title")) != "群列表", "home must not be the group list page"
    assert fake["groups"][0]["title"] in r_recent, "home must show recent group(s)"

    build_groups = _maybe_builder("home", "build_groups")
    if build_groups is not None:
        groups_page = _call(build_groups, groups=fake["groups"], badges=fake["badges"])
        assert str(_field(groups_page, "route")) in ("/groups", "/gr")
        assert str(_field(groups_page, "title")) == "群列表"


# ---------------------------------------------------------------------------
# group tabs: chat / voice / live / posts / games / info
# ---------------------------------------------------------------------------
def test_all_group_tabs_have_text_pages_and_hints(fake):
    build_scene = _import_builder("group", "build_group_scene")
    covered = []
    for scene in SCENES:
        page = _call(
            build_scene,
            conv=fake["group_detail"],
            scene=scene,
            payload=_scene_payload(fake, scene),
            badges=fake["badges"],
        )
        rendered = assert_page(page, label=f"group:{scene}")
        hits = [keyword for keyword in TAB_KEYWORDS if keyword in rendered]
        assert len(hits) >= 3, (
            f"group:{scene} must expose the group tab strip "
            f"(keywords found: {hits})"
        )
        covered.append(scene)
    assert set(covered) == set(SCENES), "all six group scenes must build"


# ---------------------------------------------------------------------------
# message center: 私信 / 好友 / 认证 tabs + hints
# ---------------------------------------------------------------------------
def test_messages_center_tabs_and_hints(fake):
    build_messages = _import_builder("messages", "build_messages")
    page = _call(
        build_messages,
        conversations=fake["messages"]["private_conversations"],
        badges=fake["badges"],
        friends=fake["messages"]["friends"],
        requests=fake["messages"]["friend_requests"],
        tab="private",
    )
    rendered = assert_page(page, label="messages")
    for tab in ("私信", "好友", "认证"):
        assert tab in rendered, f"message center must expose the {tab} tab"
    hints = " ".join(str(a) for a in (_field(page, "actions", []) or []))
    hints += "\n" + "\n".join(_action_lines(rendered))
    assert ("m friends" in hints) or ("好友" in hints), "missing 好友 operation hint"
    assert ("m requests" in hints) or ("认证" in hints) or ("申请" in hints), (
        "missing 认证/申请 operation hint"
    )


# ---------------------------------------------------------------------------
# search: all type sections + paging hints
# ---------------------------------------------------------------------------
def test_search_has_type_sections_and_hints(fake):
    build_search = _import_builder("search", "build_search")
    page = _call(
        build_search,
        query="星海",
        results=fake["search"]["results"],
        history=fake["search"]["history"],
        badges=fake["badges"],
        type_filter="all",
        filter="all",
    )
    rendered = assert_page(page, label="search")
    assert "星海" in rendered, "search page must echo the query"
    assert "Aster" in rendered, "search page must list user results"
    assert "星海旅团" in rendered, "search page must list group results"
    hints = " ".join(str(a) for a in (_field(page, "actions", []) or []))
    hints += "\n" + "\n".join(_action_lines(rendered))
    assert ("next" in hints.lower()) or ("下一页" in hints) or ("更多" in hints), (
        "search page needs a paging hint"
    )


# ---------------------------------------------------------------------------
# profile: self + other
# ---------------------------------------------------------------------------
def test_profile_pages_have_text_and_hints(fake):
    build_profile = _import_builder("profile", "build_profile")
    me_page = _call(
        build_profile,
        user=fake["profile"]["me"],
        content=fake["profile"]["content"],
        badges=fake["badges"],
    )
    r_me = assert_page(me_page, label="profile:me")
    assert "爱莉" in r_me
    hints_me = " ".join(str(a) for a in (_field(me_page, "actions", []) or []))
    hints_me += "\n" + "\n".join(_action_lines(r_me))
    assert ("me edit" in hints_me) or ("编辑" in hints_me), "profile needs an edit hint"

    build_user = _import_builder("profile", "build_user_profile")
    other_page = _call(
        build_user,
        user=fake["profile"]["other"],
        relationship=fake["profile"]["relationship"],
        posts=fake["profile"]["user_posts"],
        badges=fake["badges"],
    )
    r_other = assert_page(other_page, label="profile:user")
    assert "Aster" in r_other
    assert "星海杂记" in r_other, "user profile must list the user's posts"


# ---------------------------------------------------------------------------
# favorites
# ---------------------------------------------------------------------------
def test_favorites_page_has_text_and_hints(fake):
    build_favorites = _import_builder("favorites", "build_favorites")
    page = _call(
        build_favorites,
        items=fake["favorites"]["items"],
        badges=fake["badges"],
        type_filter="all",
        filter="all",
    )
    rendered = assert_page(page, label="favorites")
    assert ("星海杂记" in rendered) or ("晚上好" in rendered) or ("深夜电台" in rendered), (
        "favorites page must show saved targets"
    )
    hints = " ".join(str(a) for a in (_field(page, "actions", []) or []))
    hints += "\n" + "\n".join(_action_lines(rendered))
    assert ("fav open" in hints) or ("打开" in hints), "favorites needs an open hint"
    assert ("fav remove" in hints) or ("取消收藏" in hints) or ("移除" in hints), (
        "favorites needs a remove hint"
    )


# ---------------------------------------------------------------------------
# voice / live / games / posts rooms
# ---------------------------------------------------------------------------
def _hints(page, rendered):
    text = " ".join(str(a) for a in (_field(page, "actions", []) or []))
    return text + "\n" + "\n".join(_action_lines(rendered))


def test_voice_pages_have_text_and_hints(fake):
    hub = _import_builder("voice", "build_voice_hub")
    r_hub = assert_page(
        _call(hub, rooms=fake["voice"]["rooms"], badges=fake["badges"],
              filter_name="all", filter="all"),
        label="voice:hub",
    )
    assert "深夜电台" in r_hub
    assert ("v open" in _hints(_call(hub, rooms=fake["voice"]["rooms"], badges=fake["badges"]),
                               r_hub)) or ("进入" in r_hub) or ("open" in r_hub.lower())

    room = _import_builder("voice", "build_voice_room")
    page = _call(room, room=fake["voice"]["room"], members=fake["voice"]["members"],
                 messages=fake["voice"]["messages"], badges=fake["badges"])
    r_room = assert_page(page, label="voice:room")
    assert "深夜电台" in r_room
    hints = _hints(page, r_room)
    assert ("v text" in hints) or ("发送" in r_room) or ("聊天" in r_room), (
        "voice room needs a text/send hint"
    )


def test_live_pages_have_text_and_hints(fake):
    hub = _import_builder("live", "build_live_hub")
    r_hub = assert_page(
        _call(hub, rooms=fake["live"]["rooms"], badges=fake["badges"],
              filter_name="all", filter="all"),
        label="live:hub",
    )
    assert "星海夜航直播" in r_hub

    room = _import_builder("live", "build_live_room")
    page = _call(room, room=fake["live"]["room"], status=fake["live"]["status"],
                 viewers=fake["live"]["viewers"], danmaku=fake["live"]["danmaku"],
                 badges=fake["badges"])
    r_room = assert_page(page, label="live:room")
    assert "星海夜航直播" in r_room
    assert "来了来了" in r_room, "live room must show danmaku text"
    # A viewer room must never expose the stream key / rtmp address.
    assert "sk_should_not_leak" not in r_room, "live room leaked stream_key"
    assert "rtmp://" not in r_room, "live room leaked rtmp_url"

    studio = _import_builder("live", "build_live_studio")
    r_studio = assert_page(
        _call(studio, rooms=fake["live"]["rooms"], badges=fake["badges"]),
        label="live:studio",
    )
    assert "星海夜航直播" in r_studio


def test_games_pages_have_text_and_hints(fake):
    hub = _import_builder("games", "build_games_hub")
    r_hub = assert_page(
        _call(hub, rooms=fake["games"]["rooms"], badges=fake["badges"],
              filter_name="all", filter="all"),
        label="games:hub",
    )
    assert "星海狼人杀" in r_hub

    room = _import_builder("games", "build_game_room")
    page = _call(room, room=fake["games"]["room"], members=fake["games"]["members"],
                 badges=fake["badges"])
    r_room = assert_page(page, label="games:room")
    assert "星海狼人杀" in r_room


def test_posts_pages_have_text_and_hints(fake):
    hub = _import_builder("posts", "build_posts_hub")
    r_hub = assert_page(
        _call(hub, posts=fake["posts"]["posts"], badges=fake["badges"],
              filter_name="all", filter="all"),
        label="posts:hub",
    )
    assert "星海杂记" in r_hub

    detail = _import_builder("posts", "build_post_detail")
    page = _call(detail, post=fake["posts"]["post"], comments=fake["posts"]["comments"],
                 badges=fake["badges"])
    r_detail = assert_page(page, label="posts:detail")
    assert "星海杂记" in r_detail
    assert "好美" in r_detail, "post detail must show comments"


# ---------------------------------------------------------------------------
# errors: rendered once, in body, before the operation hint
# ---------------------------------------------------------------------------
def test_error_block_appears_once_before_actions(fake):
    build_home = _import_builder("home", "build_home")
    page = _call(build_home, groups=fake["groups"], badges=fake["badges"])
    page.error = "无法连接服务器"
    rendered = _render(page)
    assert rendered.count("无法连接服务器") == 1, "page error must be rendered exactly once"
    assert rendered.count("[错误]") == 1, "only one [错误] block is allowed"
    err_idx = rendered.find("[错误]")
    action_idx = rendered.find("操作:")
    assert err_idx != -1, "error block missing from page body"
    assert action_idx != -1, "operation hint line missing"
    assert err_idx < action_idx, "error block must appear before the operation hint"


def test_exec_path_prints_business_error_once(fake, monkeypatch, capsys):
    """The non-interactive exec path must not duplicate the page error on stderr."""
    main = importlib.import_module("ayla_cli.__main__")
    exec_fn = getattr(main, "_exec", None)
    if not callable(exec_fn) or not hasattr(main, "_build_runtime"):
        pytest.skip("coverage gap: __main__._exec/_build_runtime unavailable for stderr check")

    from ayla_cli.models import CommandResult

    build_home = _import_builder("home", "build_home")
    page = _call(build_home, groups=fake["groups"], badges=fake["badges"])
    page.error = "无法连接服务器"

    class FakeRuntime:
        def execute(self, command, timeout=30):
            return CommandResult(ok=False, command=command, page=page, error="无法连接服务器")

        def close(self):
            return None

    class FakeClient:
        def close(self):
            return None

    monkeypatch.setattr(main, "_build_runtime", lambda *a, **k: (FakeRuntime(), FakeClient()))
    monkeypatch.setattr(main, "_ensure_login", lambda *a, **k: True)

    try:
        exec_fn("h")
    except SystemExit:
        pass
    captured = capsys.readouterr()
    combined = captured.out + captured.err
    count = combined.count("无法连接服务器")
    assert count == 1, f"business error must be shown once, found {count} occurrences"


# ---------------------------------------------------------------------------
# command parser: bare + slash both accepted
# ---------------------------------------------------------------------------
def test_command_parser_accepts_bare_and_slash_forms():
    from ayla_cli.runtime.commands import parse

    assert parse("h").name == parse("/h").name == "home"
    for token in ("gr", "v", "l", "p", "g", "m", "s", "me", "fav"):
        bare = parse(token)
        slashed = parse("/" + token)
        assert bare.name == slashed.name, f"'{token}' and '/{token}' must parse identically"


def test_group_open_command_parses():
    from ayla_cli.runtime.commands import parse

    parsed = parse("gr open g1 chat")
    assert parsed.name == "groups"
    assert "open" in parsed.args
    assert "chat" in parsed.args


# ---------------------------------------------------------------------------
# WS event normalization (runtime/ws_bridge) + runtime integration
# ---------------------------------------------------------------------------
_NORM_TYPE_KEYS = ("type", "kind", "event", "category", "topic", "name")


def _normalized_type(out):
    if isinstance(out, dict):
        for key in _NORM_TYPE_KEYS:
            if out.get(key):
                return out.get(key)
        return None
    for key in _NORM_TYPE_KEYS:
        value = getattr(out, key, None)
        if value:
            return value
    return None


def _load_normalizer():
    try:
        mod = importlib.import_module("ayla_cli.runtime.ws_bridge")
    except Exception as exc:  # noqa: BLE001
        pytest.skip(
            f"coverage gap: ayla_cli.runtime.ws_bridge not importable yet "
            f"({type(exc).__name__}: {exc})"
        )
    for name in (
        "normalize_event",
        "normalize",
        "normalize_ws_event",
        "normalise_event",
        "normalize_frame",
    ):
        fn = getattr(mod, name, None)
        if callable(fn):
            return fn
    for name in sorted(dir(mod)):
        if "normal" in name.lower():
            fn = getattr(mod, name, None)
            if callable(fn):
                return fn
    pytest.skip("coverage gap: ws_bridge exposes no normalizer function")


def test_ws_bridge_normalizes_fake_events(ws_events):
    normalize = _load_normalizer()
    assert ws_events, "ws_events fixture must not be empty"
    for event in ws_events:
        out = normalize(event)
        assert out is not None, f"normalize({event!r}) returned None for a known family"
        assert _normalized_type(out), (
            f"normalized event lacks a type-like field: {out!r}"
        )


def test_ws_normalizer_tolerates_malformed_input():
    normalize = _load_normalizer()
    for bad in (None, {}, {"foo": "bar"}, "not-a-dict", 42, [], {"type": None}):
        normalize(bad)  # must not raise


class _FakeStore:
    def load_drafts(self):
        return {}

    def save_draft(self, scope, text):
        return None

    def delete_draft(self, scope):
        return None

    def load_stack(self):
        return []

    def save_stack(self, pages):
        return None

    def load_seen_media(self):
        return set()

    def add_seen_media(self, media_id):
        return True

    def clear_seen_media(self):
        return None

    def close(self):
        return None


class _FakeClient:
    access_token = None
    base_url = None

    def close(self):
        return None


def test_runtime_applies_fake_ws_events_without_stdout(ws_events, capsys):
    from ayla_cli.runtime.runtime import Runtime

    captured: dict = {}

    class Handle:
        def close(self):
            return None

    def ws_factory(callback):
        captured["callback"] = callback
        return Handle()

    runtime = Runtime(_FakeClient(), store=_FakeStore(), ws_factory=ws_factory, width=80)
    try:
        assert "callback" in captured, "Runtime must register the WS event callback via ws_factory"
        before = dict(getattr(runtime._state, "badges", {}) or {})
        for event in ws_events:
            captured["callback"](event)
        after = dict(getattr(runtime._state, "badges", {}) or {})
        connection = getattr(runtime._state, "connection", None)
        assert after != before or connection in ("online", "connecting", "offline"), (
            "fake WS events did not update in-memory state/badges"
        )
        assert capsys.readouterr().out == "", "WS event handling must never write to stdout"
    finally:
        runtime.close()


# ---------------------------------------------------------------------------
# matrix -> builder resolution + no media/secrets leakage
# ---------------------------------------------------------------------------
def test_matrix_builder_targets_all_resolve(matrix):
    """Every builder referenced by the page matrix must exist."""
    missing = []
    for row in matrix:
        target = row.get("builder")
        if not target:
            continue
        module, _, func = str(target).partition(".")
        if _maybe_builder(module, func) is None:
            missing.append(target)
    assert not missing, f"page matrix references missing builders: {sorted(set(missing))}"


FORBIDDEN_PAGE_TOKENS = ("rtmp://", "stream_key", "sk_should_not_leak", "LiveKit", "livekit")


def test_pages_do_not_leak_stream_credentials(fake):
    """Text/metadata pages must never render stream keys or rtmp addresses."""
    violations = []
    for spec in BUILDER_SPECS:
        fn = _maybe_builder(spec["module"], spec["func"])
        if fn is None:
            continue
        try:
            page = _call(fn, **spec["kwargs"](fake))
            rendered = _render(page)
        except Exception:  # noqa: BLE001 - builder-specific failure is covered elsewhere
            continue
        for token in FORBIDDEN_PAGE_TOKENS:
            if token in rendered:
                violations.append(f"{spec['id']}:{token}")
    assert not violations, f"sensitive media/stream tokens leaked into pages: {violations}"
