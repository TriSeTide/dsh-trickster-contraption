"""UX shell / renderer regression tests (hermetic, no server)."""
from __future__ import annotations

import builtins
import contextlib
import io
import os
import re
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from ayla_cli.models import CommandResult, Page, StatusBar
from ayla_cli.render.screen import CLEAR, FullScreen, HotRedraw, fit_lines
from ayla_cli.render.text import (
    GROUP_TABS,
    LAYER_HINT,
    compose_page_text,
    plain_action_hint,
    render_page,
    render_repl_action_block,
    render_repl_chrome,
    render_repl_page,
)


def _page(**kwargs) -> Page:
    base = dict(
        rev=1,
        route="/home",
        title="主页",
        text="主页正文",
        status=StatusBar(clock="14:22:03"),
        actions=["/h 主页", "/chats 消息", "/?"],
    )
    base.update(kwargs)
    return Page(**base)


# ---------------------------------------------------------------------------
# Command hints
# ---------------------------------------------------------------------------


def test_plain_action_hint_strips_leading_slash_only_for_display() -> None:
    assert plain_action_hint("/text <内容>") == "text <内容>"
    assert plain_action_hint("/?") == "?"
    assert plain_action_hint("b 返回") == "b 返回"
    assert plain_action_hint("/b 返回 · /r 刷新") == "b 返回 · r 刷新"


def test_repl_actions_have_no_leading_slash() -> None:
    page = _page(actions=["/text <内容>", "/mixed <文本> --image <路径>", "/b 返回", "/?"])
    rendered = render_repl_page(page, width=80)
    action_line = next(line for line in rendered.splitlines() if line.startswith("操作: "))
    assert action_line.startswith("操作: text <内容>")
    assert "/text" not in rendered
    assert "/b 返回" not in rendered
    assert "/?" not in rendered


def test_render_page_default_is_slash_free() -> None:
    page = _page(actions=["/text <内容>", "/b 返回"])
    rendered = render_page(page, width=80)
    assert "/text" not in rendered
    assert "text <内容>" in rendered


def test_page_text_is_slash_free_too() -> None:
    page = _page(
        actions=["/text <内容>", "/b 返回"],
        data={"_blocks": [{"kind": "line", "text": "正文"}]},
    )
    text = compose_page_text(page, width=80)
    assert "/text" not in text
    assert "text <内容>" in text


def test_layer_hint_sentence_and_tabs_visible() -> None:
    page = _page(
        route="/group/g1/voice",
        actions=["gr open <n> chat", "gr open <n> voice", "b 返回"],
    )
    rendered = render_repl_page(page, width=80)
    assert LAYER_HINT in rendered
    assert rendered.count(LAYER_HINT) == 1
    assert "群页:" in rendered
    assert "[语音]" in rendered
    assert "聊天" in rendered
    # Every group tab name should be offered by the page.
    for _key, label in GROUP_TABS:
        assert label in rendered


def test_explicit_tabs_override_synthetic_group_row() -> None:
    page = _page(
        route="/group/g1/chat",
        actions=["b 返回"],
        data={"tabs": [{"label": "聊天", "active": True}, {"label": "资料"}]},
    )
    rendered = render_repl_page(page, width=80)
    assert "群页: [聊天]  资料" in rendered
    # No duplicate synthetic row.
    assert rendered.count("群页:") == 1


# ---------------------------------------------------------------------------
# Piped UTF-8 commands
# ---------------------------------------------------------------------------


class _ReconfigurableStream:
    def __init__(self) -> None:
        self.calls: list[dict] = []

    def reconfigure(self, **kwargs) -> None:
        self.calls.append(kwargs)


def test_configure_stdio_forces_utf8_and_tolerates_none(monkeypatch) -> None:
    import ayla_cli.__main__ as shell

    fake_in = _ReconfigurableStream()
    fake_out = _ReconfigurableStream()
    fake_err = _ReconfigurableStream()
    monkeypatch.setattr(sys, "stdin", fake_in)
    monkeypatch.setattr(sys, "stdout", fake_out)
    monkeypatch.setattr(sys, "stderr", fake_err)
    shell._configure_stdio()
    for stream in (fake_in, fake_out, fake_err):
        assert stream.calls == [{"encoding": "utf-8", "errors": "replace"}]

    monkeypatch.setattr(sys, "stdin", None)
    shell._configure_stdio()  # must not raise on pythonw/None streams


_PIPE_CHILD = r"""
import sys
from ayla_cli.models import CommandResult, Page, StatusBar
import ayla_cli.__main__ as shell

class Runtime:
    def __init__(self):
        self.page = Page(rev=1, route="/home", title="home", text="home",
                         status=StatusBar(clock="14:22:03"), actions=[])
    def read(self):
        return self.page
    def execute(self, command, timeout=15):
        print("CMD:" + command, flush=True)
        return CommandResult(ok=True, command=command, page=self.page)
    def close(self):
        pass

class Client:
    is_authenticated = True
    base_url = "http://127.0.0.1:8100"
    def close(self):
        pass

shell._build_runtime = lambda: (Runtime(), Client())
sys.exit(shell.main(["--plain"]))
"""


_SCREEN_CHILD = r"""
import sys, threading, time
from ayla_cli.models import CommandResult, Page, StatusBar
import ayla_cli.__main__ as shell

class Runtime:
    def __init__(self):
        self.websocket_seen = False
        self.listeners = []
    def read(self):
        text = "WS_TAG_PRESENT" if self.websocket_seen else "idle-screen"
        return Page(rev=1, route="/home", title="home", text=text,
                    status=StatusBar(clock="00:00:00"), actions=["b back"])
    def execute(self, command, timeout=15):
        print("CMD:" + command, flush=True)
        return CommandResult(ok=True, command=command, page=self.read())
    def add_change_listener(self, cb):
        self.listeners.append(cb)
        return cb
    def remove_change_listener(self, cb):
        pass
    def close(self):
        pass

class Client:
    is_authenticated = True
    base_url = "http://127.0.0.1:8100"
    def close(self):
        pass

runtime = Runtime()
shell._build_runtime = lambda: (runtime, Client())

def emit_ws():
    time.sleep(0.6)
    runtime.websocket_seen = True
    for callback in list(runtime.listeners):
        callback({"type": "badges"})

threading.Thread(target=emit_ws, daemon=True).start()
sys.exit(shell.main(["--screen"]))
"""


_TYPED_CHILD = r"""
import os, sys
import ayla_cli.render.screen as screen_mod

_MARKER = os.environ["AYLA_TYPED_MARKER"]
_RealHotRedraw = screen_mod.HotRedraw

class HookedHotRedraw(_RealHotRedraw):
    def __init__(self, *args, **kwargs):
        kwargs["pending_input"] = lambda: os.path.exists(_MARKER)
        super().__init__(*args, **kwargs)

screen_mod.HotRedraw = HookedHotRedraw

from ayla_cli.models import CommandResult, Page, StatusBar
import ayla_cli.__main__ as shell

class Runtime:
    def __init__(self):
        self.listeners = []
    def read(self):
        return Page(rev=1, route="/home", title="home", text="typed-screen",
                    status=StatusBar(clock="00:00:00"), actions=["b back"])
    def execute(self, command, timeout=15):
        print("CMD:" + command, flush=True)
        return CommandResult(ok=True, command=command, page=self.read())
    def add_change_listener(self, cb):
        self.listeners.append(cb)
        return cb
    def remove_change_listener(self, cb):
        pass
    def close(self):
        pass

class Client:
    is_authenticated = True
    base_url = "http://127.0.0.1:8100"
    def close(self):
        pass

shell._build_runtime = lambda: (Runtime(), Client())
sys.exit(shell.main(["--screen"]))
"""


_ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")


def _strip_ansi(text: str) -> str:
    return _ANSI_RE.sub("", text)


def _start_screen_child(script: str, root: Path, env: dict | None = None):
    child_env = dict(os.environ)
    child_env.pop("PYTHONIOENCODING", None)
    if env:
        child_env.update(env)
    proc = subprocess.Popen(
        [sys.executable, "-c", script],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        cwd=str(root),
        env=child_env,
    )
    chunks: list[bytes] = []
    lock = threading.Lock()

    def drain() -> None:
        stream = proc.stdout
        while stream is not None:
            try:
                data = stream.read1(4096)
            except Exception:
                break
            if not data:
                break
            with lock:
                chunks.append(data)

    reader = threading.Thread(target=drain, daemon=True)
    reader.start()

    def snapshot() -> str:
        with lock:
            raw = b"".join(chunks)
        return _strip_ansi(raw.decode("utf-8", "replace"))

    return proc, snapshot


def _finish_screen_child(proc, snapshot, *, timeout: float = 8.0) -> str:
    try:
        proc.stdin.write(b"/q\n")
        proc.stdin.flush()
    except Exception:
        pass
    try:
        proc.stdin.close()
    except Exception:
        pass
    try:
        proc.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait(timeout=timeout)
    return snapshot()


def test_screen_subprocess_idle_receives_ws_and_clock() -> None:
    root = Path(__file__).resolve().parents[1]
    proc, snapshot = _start_screen_child(_SCREEN_CHILD, root)
    try:
        time.sleep(2.6)
        text = snapshot()
        assert "WS_TAG_PRESENT" in text, text[-500:]
        stamps = set(re.findall(r"\d{2}:\d{2}:\d{2}", text))
        assert len(stamps) >= 2, stamps
    finally:
        text = _finish_screen_child(proc, snapshot)
    assert proc.returncode == 0, proc.stderr.read().decode("utf-8", "replace")


def test_screen_subprocess_defers_after_typed_input(tmp_path: Path) -> None:
    root = Path(__file__).resolve().parents[1]
    marker = tmp_path / "typed.marker"
    proc, snapshot = _start_screen_child(
        _TYPED_CHILD, root, {"AYLA_TYPED_MARKER": str(marker)}
    )
    try:
        time.sleep(0.5)
        assert "typed-screen" in snapshot()
        marker.write_text("typed", encoding="utf-8")
        proc.stdin.write(b"gr op")
        proc.stdin.flush()
        time.sleep(0.35)
        frozen = snapshot()
        frozen_len = len(frozen)
        time.sleep(1.6)  # several 1s ticks should update only diffed rows
        later = snapshot()
        delta = later[frozen_len:]
        assert delta  # clock advanced
        assert "\x1b[2J" not in delta  # never clears the screen again
        assert "CMD:gr op" not in later
        marker.unlink()
        proc.stdin.write(b"\n")
        proc.stdin.flush()
        time.sleep(0.4)
    finally:
        text = _finish_screen_child(proc, snapshot)
    assert "CMD:gr op" in text
    assert proc.returncode == 0, proc.stderr.read().decode("utf-8", "replace")


def test_piped_chinese_commands_reach_runtime_as_utf8() -> None:
    cli_root = Path(__file__).resolve().parents[1]
    env = dict(os.environ)
    # Force the problematic locale decoding on the child pipe; _configure_stdio
    # must override it with UTF-8 or the Chinese aliases turn into mojibake.
    env["PYTHONIOENCODING"] = "cp936"
    payload = "m 私信\ngr tab 聊天\n/q\n".encode("utf-8")
    proc = subprocess.run(
        [sys.executable, "-c", _PIPE_CHILD],
        input=payload,
        cwd=str(cli_root),
        env=env,
        capture_output=True,
        timeout=30,
    )
    stderr = proc.stderr.decode("utf-8", "replace")
    assert proc.returncode == 0, stderr
    out = proc.stdout.decode("utf-8")
    assert "CMD:m 私信" in out, out
    assert "CMD:gr tab 聊天" in out, out
    # No replacement characters leaked into the command line.
    assert "CMD:m \uFFFD" not in out


# ---------------------------------------------------------------------------
# Full-screen chrome fitting (home headers + tab strip)
# ---------------------------------------------------------------------------


def test_fit_lines_keeps_all_header_lines_before_first_separator() -> None:
    header = ["=== screen 9 | 14:22:03 | /home ===", "Ayla   主页   语音   直播", "主页 · 最近群「星海旅团」"]
    header += [f"群切换/子群切换/群页切换 hint {index}" for index in range(7)]  # 10 header lines total
    status = ["── 状态 ────────", "●私信 1   ●群 2(@1)"]
    body = [f"消息 {index}" for index in range(1, 21)]
    lines = header + ["─" * 40] + body + status

    fitted = fit_lines(lines, 16)
    joined = "\n".join(fitted)
    # Every header line must survive, even though the body is long.
    for line in header:
        assert line in joined, line
    # Status remains at the bottom, body is cropped.
    assert fitted[-1].startswith("●私信")
    assert len(fitted) <= 16


def _crowded_home_page() -> Page:
    header = ["主页 · 最近群「星海旅团」"] + [
        "群切换 gr",
        "子群切换 gr subgroup <n>",
        "群页切换 gr tab <tab>",
    ] + [f"附加头部 {index}" for index in range(5)]
    return Page(
        rev=1,
        route="/home",
        title="主页",
        status=StatusBar(clock="14:22:03"),
        actions=["text 文本", "n 更早", "b 返回"],
        data={
            "nav": "Ayla   [主页]   语音   直播   帖子   桌游       搜索   我",
            "header": header,
            "subheader": ["聊天 · 默认组 · 成员 3", "子群: [默认组] ●1"],
            "tabs": [
                {"key": "chat", "label": "聊天", "active": True},
                {"key": "voice", "label": "语音"},
                {"key": "live", "label": "直播"},
                {"key": "posts", "label": "帖子"},
                {"key": "games", "label": "桌游"},
                {"key": "info", "label": "群资料"},
            ],
            "tab_hint": "gr tab <chat|voice|live|posts|games|info>",
            "_blocks": [{"kind": "line", "text": f"消息 {i}"} for i in range(1, 30)],
            "footer": ["已显示最新 29 条 · n 更早"],
        },
    )


def test_full_screen_home_keeps_tab_strip_when_body_is_cropped() -> None:
    page = _crowded_home_page()
    lines = render_repl_page(page, width=100).splitlines()
    chrome = render_repl_chrome(page, width=100)
    # 24 rows: tall enough for full home chrome + status, still crops the body.
    fitted = fit_lines(lines, 24, header_count=len(chrome))
    joined = "\n".join(fitted)
    assert "群切换 gr" in joined
    assert "子群切换" in joined
    assert "群页切换" in joined
    assert "群页:" in joined
    assert "[聊天]" in joined
    assert "── 状态" in joined
    assert len(fitted) <= 24


# ---------------------------------------------------------------------------
# Error placement
# ---------------------------------------------------------------------------


def test_error_block_rendered_once_between_body_and_actions() -> None:
    page = _page(
        rev=4,
        error="未知命令：/1",
        actions=["/h 主页", "/b 返回"],
        data={"_blocks": [{"kind": "line", "text": "正文内容"}]},
    )
    rendered = render_repl_page(page, width=80)
    assert rendered.count("[错误] 未知命令：/1") == 1
    error_at = rendered.index("[错误]")
    assert rendered.index("正文内容") < error_at
    assert error_at < rendered.index("操作: ")
    assert error_at < rendered.index("── 状态")
    # Retry hint is slash-free as well.
    assert "r 刷新" in rendered
    assert "/r 刷新" not in rendered


def test_fallback_page_text_does_not_duplicate_error() -> None:
    page = _page(
        text="正文\n[错误] 旧错误",
        error="旧错误",
        actions=[],
        data={},
    )
    rendered = render_page(page, width=80)
    assert rendered.count("[错误] 旧错误") == 1


# ---------------------------------------------------------------------------
# Full-screen hot redraw
# ---------------------------------------------------------------------------


class _RecordingScreen:
    def __init__(self, enabled: bool = True) -> None:
        self.enabled = enabled
        self.pages: list[Page] = []

    def draw(self, page: Page) -> None:
        self.pages.append(page)


class _RecordingFullScreen(FullScreen):
    """Real full-screen renderer that also remembers the pages it drew."""

    def __init__(self, stream) -> None:
        super().__init__(stream=stream, force=True)
        self.drawn: list[Page] = []

    def draw(self, page: Page) -> None:
        self.drawn.append(page)
        super().draw(page)

    def update(self, page: Page) -> None:
        self.drawn.append(page)
        super().update(page)


class _FakeRuntime:
    def __init__(self, pages: list[Page]) -> None:
        self.pages = pages
        self.index = 0
        self.callbacks: list = []
        self.added = 0
        self.closed = False

    def read(self) -> Page:
        return self.pages[min(self.index, len(self.pages) - 1)]

    def execute(self, command: str, timeout: float = 15) -> CommandResult:
        self.index = min(self.index + 1, len(self.pages) - 1)
        return CommandResult(ok=True, command=command, page=self.read())

    def add_change_listener(self, callback) -> object:
        # Mirrors runtime-pages: returns the registered callback itself.
        self.callbacks.append(callback)
        self.added += 1
        return callback

    def remove_change_listener(self, callback) -> None:
        if callback in self.callbacks:
            self.callbacks.remove(callback)

    def emit(self) -> None:
        for callback in list(self.callbacks):
            callback({"type": "badges"})

    def close(self) -> None:
        self.closed = True


def test_bare_ayla_command_enters_repl_on_that_page(monkeypatch) -> None:
    """`ayla gr open <id> <tab>` enters Ayla and stays there."""
    import importlib

    cli_main = importlib.import_module("ayla_cli.__main__")
    seen: list[tuple[str, str | None]] = []

    def fake_repl(mode: str = "auto", initial_command: str | None = None) -> int:
        seen.append((mode, initial_command))
        return 0

    monkeypatch.setattr(cli_main, "_repl", fake_repl)
    assert cli_main.main(["gr", "open", "g1", "voice"]) == 0
    assert seen == [("auto", "gr open g1 voice")]

    seen.clear()
    assert cli_main.main(["--plain", "gr", "open", "g1", "chat", "text", "你好"]) == 0
    assert seen == [("plain", "gr open g1 chat text 你好")]

    # Real subcommands and bare flags must not be swallowed.
    assert cli_main._direct_command([]) is None
    assert cli_main._direct_command(["--screen"]) is None
    assert cli_main._direct_command(["-h"]) is None
    assert cli_main._direct_command(["exec", "h"]) is None
    assert cli_main._direct_command(["login"]) is None
    assert cli_main._direct_command(["config", "show"]) is None


def test_bare_ayla_command_quits_repl_after_q(monkeypatch) -> None:
    import importlib

    cli_main = importlib.import_module("ayla_cli.__main__")
    seen: list[tuple[str, str | None]] = []
    monkeypatch.setattr(
        cli_main,
        "_repl",
        lambda mode="auto", initial_command=None: (seen.append((mode, initial_command)) or 1),
    )
    assert cli_main.main(["gr", "open", "missing-group", "chat"]) == 1
    assert seen == [("auto", "gr open missing-group chat")]

def test_full_screen_update_rewrites_only_changed_page_rows(monkeypatch) -> None:
    import io
    import ayla_cli.render.screen as screen_mod

    real_size = screen_mod.shutil.get_terminal_size
    monkeypatch.setattr(screen_mod.shutil, "get_terminal_size", lambda *a, **k: (100, 20))
    stream = io.StringIO()
    try:
        screen = screen_mod.FullScreen(stream=stream, force=True)
        screen.draw(_page(text="正文", status=StatusBar(clock="10:00:01")))
        stream.seek(0)
        stream.truncate(0)
        screen.update(_page(text="正文", status=StatusBar(clock="10:00:02")))
        delta = stream.getvalue()
    finally:
        screen_mod.shutil.get_terminal_size = real_size  # type: ignore[assignment]
    assert "\x1b[2J" not in delta
    assert "10:00:02" in delta
    assert delta.count("\x1b[2K") == 2  # header clock + status clock
    assert "\x1b[20;1H" not in delta  # bottom input row is reserved


def test_full_screen_draw_paints_home_tabs_and_switches() -> None:
    import io

    import ayla_cli.render.screen as screen_mod

    page = _crowded_home_page()
    real_size = screen_mod.shutil.get_terminal_size
    try:
        screen_mod.shutil.get_terminal_size = lambda fallback=(100, 30): (100, 20)  # type: ignore[assignment]
        buf = io.StringIO()
        screen = screen_mod.FullScreen(stream=buf, force=True)
        screen.draw(page)
        out = buf.getvalue()
    finally:
        screen_mod.shutil.get_terminal_size = real_size  # type: ignore[assignment]
    assert "\x1b" in out
    assert "群切换 gr" in out
    assert "子群切换" in out
    assert "群页切换" in out
    assert "群页:" in out
    assert "[聊天]" in out
    assert "── 状态" in out


def test_short_terminal_keeps_operation_hints_80x18_and_100x18() -> None:
    import ayla_cli.render.screen as screen_mod

    page = _crowded_home_page()
    real_size = screen_mod.shutil.get_terminal_size
    try:
        for columns, rows in ((80, 18), (100, 18)):
            screen_mod.shutil.get_terminal_size = (  # type: ignore[assignment]
                lambda fallback=(100, 30), c=columns, r=rows: (c, r)
            )
            buf = io.StringIO()
            screen = screen_mod.FullScreen(stream=buf, force=True)
            screen.draw(page)
            out = buf.getvalue()
            assert "提示：命令可逐级叠加" in out, (columns, rows)
            assert "操作:" in out, (columns, rows)
            assert "── 状态" in out, (columns, rows)
            assert "群页:" in out, (columns, rows)
    finally:
        screen_mod.shutil.get_terminal_size = real_size  # type: ignore[assignment]


def test_short_terminal_keeps_long_live_room_actions() -> None:
    import ayla_cli.render.screen as screen_mod

    page = _crowded_home_page()
    page.actions = [
        "l next",
        "l prev",
        "l viewers",
        "l danmaku",
        "l addresses",
        "l edit",
        "l stop",
        "b 返回",
        "? 帮助",
    ]
    real_size = screen_mod.shutil.get_terminal_size
    try:
        screen_mod.shutil.get_terminal_size = lambda fallback=(100, 30): (80, 18)  # type: ignore[assignment]
        buf = io.StringIO()
        screen = screen_mod.FullScreen(stream=buf, force=True)
        screen.draw(page)
        out = buf.getvalue()
    finally:
        screen_mod.shutil.get_terminal_size = real_size  # type: ignore[assignment]
    assert "操作:" in out
    assert "l stop" in out
    assert "? 帮助" in out
    assert "── 状态" in out


def test_fit_lines_protects_action_block_from_body_crop() -> None:
    page = _crowded_home_page()
    lines = render_repl_page(page, width=80).splitlines()
    chrome = render_repl_chrome(page, width=80)
    tail = render_repl_action_block(page, width=80)
    assert tail  # one layering hint + wrapped operation lines
    fitted = fit_lines(
        lines,
        17,
        header_count=len(chrome),
        tail_count=len(tail),
    )
    joined = "\n".join(fitted)
    assert "操作:" in joined
    assert "提示：命令可逐级叠加" in joined
    assert "── 状态" in joined
    assert len(fitted) <= 17


def test_fit_lines_auto_detects_action_block_without_tail_count() -> None:
    """QA drives fit_lines with only header_count; hints must still survive."""
    page = _crowded_home_page()
    page.actions = [
        "l next",
        "l prev",
        "l viewers",
        "l danmaku",
        "l addresses",
        "l edit",
        "l stop",
        "b 返回",
        "? 帮助",
    ]
    lines = render_repl_page(page, width=80).splitlines()
    chrome_count = len(render_repl_chrome(page, width=80))
    for budget in (10, 12, 14, 18, 20):
        fitted = fit_lines(lines, budget, header_count=chrome_count)
        joined = "\n".join(fitted)
        assert any(line.startswith("操作:") for line in fitted), (budget, fitted)
        assert "l stop" in joined, budget
        assert "── 状态" in joined, budget
        assert len(fitted) <= budget


def test_full_screen_hot_redraw_coalesces_bursts() -> None:
    runtime = _FakeRuntime(
        [
            Page(rev=1, route="/home", text="P1", status=StatusBar(clock="14:22:03")),
            Page(rev=2, route="/home", text="P2", status=StatusBar(clock="14:22:04")),
        ]
    )
    screen = _RecordingScreen(enabled=True)
    hot = HotRedraw(runtime, screen, interval=0.05).start()
    try:
        assert hot.active
        runtime.index = 1
        for _ in range(6):
            runtime.emit()
        time.sleep(0.3)
        assert hot.draw_count == 1
        assert len(screen.pages) == 1
        assert screen.pages[-1].rev == 2  # draws the *current* page
    finally:
        hot.stop()
    assert not hot.active
    assert runtime.callbacks == []
    runtime.emit()
    time.sleep(0.1)
    assert hot.draw_count == 1


def test_hot_redraw_defers_repaint_while_user_is_typing() -> None:
    ticks = iter(["10:00:01", "10:00:02", "10:00:03", "10:00:04"])
    clock = lambda: next(ticks, "10:00:09")
    runtime = _FakeRuntime(
        [Page(rev=1, route="/home", text="P1", status=StatusBar(clock="10:00:00"))]
    )
    stream = io.StringIO()
    screen = _RecordingFullScreen(stream)
    hot = HotRedraw(
        runtime,
        screen,
        interval=0.01,
        tick_interval=0.05,
        clock=clock,
        pending_input=lambda: True,
    )
    # Simulates: the user has typed "gr op" and the line editor owns the cursor.
    hot.set_awaiting_input(True)
    hot.start()
    try:
        runtime.emit()
        time.sleep(0.2)
        # The page region is diffed while the bottom input row is reserved, so
        # the typed buffer is untouched even though the clock updates.
        assert hot.draw_count >= 1
        assert screen.drawn
        assert stream.getvalue().count(CLEAR) == 1
        assert "> " not in stream.getvalue()
        assert screen.drawn[-1].status.clock != "10:00:00"
    finally:
        hot.stop()


def test_pending_input_detection_uses_msvcrt_only_for_tty(monkeypatch) -> None:
    import types

    import ayla_cli.render.screen as screen_mod

    class _TTY:
        def isatty(self) -> bool:
            return True

        def fileno(self) -> int:
            return 0

    class _Pipe:
        def isatty(self) -> bool:
            return False

    fake_msvcrt = types.SimpleNamespace(kbhit=lambda: True)
    monkeypatch.setitem(sys.modules, "msvcrt", fake_msvcrt)
    monkeypatch.setattr(screen_mod.os, "name", "nt")

    runtime = _FakeRuntime([_page()])
    tty_hot = HotRedraw(runtime, _RecordingScreen(True), stdin=_TTY())
    tty_hot.set_awaiting_input(True)
    assert tty_hot._has_pending_input() is True
    fake_msvcrt.kbhit = lambda: False
    assert tty_hot._has_pending_input() is False

    pipe_hot = HotRedraw(runtime, _RecordingScreen(True), stdin=_Pipe())
    pipe_hot.set_awaiting_input(True)
    assert pipe_hot._has_pending_input() is False  # idle pipes keep ticking

    tty_hot.set_awaiting_input(False)
    assert tty_hot._has_pending_input() is False  # only meaningful during input()


def test_hot_redraw_keeps_ticking_at_idle_prompt() -> None:
    ticks = iter(["10:00:01", "10:00:02", "10:00:03", "10:00:04", "10:00:05"])
    clock = lambda: next(ticks, "10:00:09")
    runtime = _FakeRuntime(
        [Page(rev=1, route="/home", text="P1", status=StatusBar(clock="10:00:00"))]
    )
    stream = io.StringIO()
    screen = _RecordingFullScreen(stream)
    hot = HotRedraw(
        runtime,
        screen,
        interval=0.01,
        tick_interval=0.05,
        clock=clock,
        pending_input=lambda: False,  # prompt is idle: nothing typed
    )
    hot.set_awaiting_input(True)
    hot.start()
    try:
        time.sleep(0.2)
        # Idle prompt updates only the diffed page region; the clock advances
        # and the input row is not cleared or re-prompted.
        assert hot.draw_count >= 2
        assert screen.drawn[-1].status.clock != "10:00:00"
        assert stream.getvalue().count(CLEAR) == 1
        assert not stream.getvalue().endswith("> ")
    finally:
        hot.stop()


def test_hot_redraw_ticks_clock_without_events() -> None:
    ticks = iter(["10:00:01", "10:00:02", "10:00:03", "10:00:04", "10:00:05"])
    runtime = _FakeRuntime(
        [Page(rev=1, route="/home", text="P1", status=StatusBar(clock="10:00:00"))]
    )
    screen = _RecordingScreen(enabled=True)
    hot = HotRedraw(
        runtime,
        screen,
        interval=0.01,
        tick_interval=0.05,
        clock=lambda: next(ticks, "10:00:09"),
    ).start()
    try:
        assert hot.active
        time.sleep(0.24)
        assert hot.draw_count >= 2
        assert screen.pages[-1].status.clock != "10:00:00"
    finally:
        hot.stop()


def test_line_mode_never_auto_appends() -> None:
    runtime = _FakeRuntime([Page(rev=1, route="/home", text="P1")])
    screen = _RecordingScreen(enabled=False)
    hot = HotRedraw(runtime, screen, interval=0.05).start()
    try:
        assert not hot.active
        runtime.emit()
        time.sleep(0.15)
        assert screen.pages == []
    finally:
        hot.stop()


def test_hot_redraw_is_noop_without_runtime_listener() -> None:
    class _Bare:
        def read(self):
            return Page(rev=1, route="/home", text="P1")

    hot = HotRedraw(_Bare(), _RecordingScreen(enabled=True), interval=0.05).start()
    try:
        assert not hot.active
    finally:
        hot.stop()


# ---------------------------------------------------------------------------
# ayla --plain
# ---------------------------------------------------------------------------


class _FakeClient:
    is_authenticated = True
    base_url = "http://127.0.0.1:8100"

    def __init__(self) -> None:
        self.closed = False

    def close(self) -> None:
        self.closed = True


class _ErrorRuntime(_FakeRuntime):
    def execute(self, command: str, timeout: float = 15) -> CommandResult:
        page = Page(
            rev=2,
            route="/home",
            title="主页",
            text="主页正文",
            status=StatusBar(clock="14:22:03"),
            actions=["/h 主页", "/b 返回"],
            error="未知命令：/1",
            data={"_blocks": [{"kind": "line", "text": "正文内容"}]},
        )
        return CommandResult(ok=False, command=command, page=page, error="未知命令：/1")


def _run_mode(monkeypatch, runtime, inputs, flag="--plain"):
    client = _FakeClient()
    monkeypatch.setattr("ayla_cli.__main__._build_runtime", lambda: (runtime, client))

    def fake_input(prompt=""):
        if not inputs:
            raise EOFError
        value = inputs.pop(0)
        if isinstance(value, BaseException):
            raise value
        return value

    monkeypatch.setattr(builtins, "input", fake_input)
    out = io.StringIO()
    err = io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = __import__("ayla_cli.__main__", fromlist=["main"]).main([flag])
    return code, out.getvalue(), err.getvalue()


def _run_plain(monkeypatch, runtime, inputs):
    return _run_mode(monkeypatch, runtime, inputs, "--plain")


def test_plain_mode_output_has_no_ansi(monkeypatch) -> None:
    runtime = _FakeRuntime(
        [_page(rev=1, route="/home", text="主页正文", actions=["/h 主页"])]
    )
    code, out, err = _run_plain(monkeypatch, runtime, ["/h", EOFError()])
    assert code == 0
    assert "主页正文" in out
    assert "\x1b" not in out
    assert "\x1b" not in err
    assert runtime.closed


def test_screen_mode_wires_and_unwires_hot_redraw(monkeypatch) -> None:
    runtime = _FakeRuntime([_page(rev=1, route="/home", text="主页正文")])
    code, out, err = _run_mode(monkeypatch, runtime, [EOFError()], "--screen")
    assert code == 0
    assert "\x1b" in out  # full-screen renderer used
    assert runtime.added == 1  # listener installed for full-screen mode
    assert runtime.callbacks == []  # and removed on exit


def test_screen_mode_does_not_mirror_command_error_to_stderr(monkeypatch) -> None:
    runtime = _ErrorRuntime([_page(rev=1, route="/home", text="主页正文")])
    code, out, err = _run_mode(monkeypatch, runtime, ["/1", EOFError()], "--screen")
    assert code == 0
    assert out.count("[错误] 未知命令：/1") == 1
    assert "[错误]" not in err


def test_page_footer_layer_hint_is_not_duplicated() -> None:
    page = _page(
        route="/favorites",
        actions=["b 返回"],
        data={"footer": ["命令可逐级叠加，例如进入页面后继续输入该页命令。"],
              "_blocks": [{"kind": "line", "text": "收藏列表"}]},
    )
    rendered = render_repl_page(page, width=80)
    assert rendered.count("逐级叠加") == 1


def test_repl_does_not_mirror_command_error_to_stderr(monkeypatch) -> None:
    runtime = _ErrorRuntime([_page(rev=1, route="/home", text="主页正文")])
    code, out, err = _run_plain(monkeypatch, runtime, ["/1", EOFError()])
    assert code == 0
    assert out.count("[错误] 未知命令：/1") == 1
    assert "[错误]" not in err


# ---------------------------------------------------------------------------
# ayla register
# ---------------------------------------------------------------------------


class _FakeRegisterClient:
    instances: list["_FakeRegisterClient"] = []

    def __init__(self, *args, **kwargs) -> None:
        self.base_url = "http://example.test"
        self.posts: list[tuple[str, dict | None]] = []
        self.logins: list[tuple[str, str]] = []
        self.closed = False
        type(self).instances.append(self)

    def post(self, path, json=None):
        self.posts.append((path, json))
        if path.endswith("send-email-code/"):
            return {"detail": "验证码已发送", "code": "email_code_sent"}
        return {"access": "a", "refresh": "r", "user": {"id": "u1"}}

    def login(self, username, password):
        self.logins.append((username, password))
        return {"access": "a"}

    def close(self):
        self.closed = True


def test_register_send_code(monkeypatch) -> None:
    import ayla_cli.api.client as client_mod

    _FakeRegisterClient.instances.clear()
    monkeypatch.setattr(client_mod, "AylaClient", _FakeRegisterClient)
    import ayla_cli.__main__ as main_mod

    monkeypatch.setattr(main_mod, "set_base_url", lambda value: value)
    out = io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
        code = main_mod.main(
            ["register", "--send-code", "--email", "a@b.c", "--base-url", "http://example.test"]
        )
    assert code == 0
    assert "验证码已发送" in out.getvalue()
    fake = _FakeRegisterClient.instances[-1]
    assert fake.posts == [("/auth/send-email-code/", {"email": "a@b.c"})]
    assert fake.closed


def test_register_submits_verification_payload(monkeypatch) -> None:
    import ayla_cli.api.client as client_mod

    _FakeRegisterClient.instances.clear()
    monkeypatch.setattr(client_mod, "AylaClient", _FakeRegisterClient)
    import ayla_cli.__main__ as main_mod

    monkeypatch.setattr(main_mod, "set_base_url", lambda value: value)
    out = io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
        code = main_mod.main(
            [
                "register",
                "--username", "alice",
                "--email", "a@b.c",
                "--password", "password1",
                "--nickname", "Alice",
                "--code", "123456",
                "--base-url", "http://example.test",
            ]
        )
    assert code == 0
    fake = _FakeRegisterClient.instances[-1]
    assert fake.posts[0][0] == "/auth/register/"
    payload = fake.posts[0][1]
    assert payload["username"] == "alice"
    assert payload["email"] == "a@b.c"
    assert payload["password"] == "password1"
    assert payload["code"] == "123456"
    assert payload["nickname"] == "Alice"
    assert fake.logins == [("alice", "password1")]
    assert "注册成功" in out.getvalue()
