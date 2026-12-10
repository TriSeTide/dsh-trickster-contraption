"""Full-screen text repaint tests (root-owned)."""
from __future__ import annotations

import io

from ayla_cli.models import Page
from ayla_cli.render.screen import CLEAR, ENTER_ALT, LEAVE_ALT, FullScreen, fit_lines


def test_fit_lines_keeps_header_and_status() -> None:
    lines = [
        "=== screen 3 ===",
        "Ayla 主页",
        "────────",
        "msg1",
        "msg2",
        "msg3",
        "msg4",
        "── 状态 ────────",
        "●私信 1   ●群 2(@1)",
    ]
    fitted = fit_lines(lines, 6)
    assert len(fitted) <= 6
    assert fitted[0].startswith("=== screen")
    assert any(line.startswith("── 状态") for line in fitted)
    assert "●私信 1" in fitted[-1]


def test_forced_full_screen_writes_alt_screen_and_restores() -> None:
    buf = io.StringIO()
    screen = FullScreen(stream=buf, force=True)
    screen.enter()
    screen.draw(Page(rev=1, route="/home", text="HOME\n── 状态 ─\n●私信 1"))
    screen.leave()
    out = buf.getvalue()
    assert ENTER_ALT in out
    assert CLEAR in out
    assert "HOME" in out
    assert LEAVE_ALT in out


def test_line_mode_has_no_ansi() -> None:
    buf = io.StringIO()
    screen = FullScreen(stream=buf, force=False)
    screen.draw(Page(rev=1, route="/home", text="HOME"))
    out = buf.getvalue()
    assert "HOME" in out
    assert "\x1b" not in out
