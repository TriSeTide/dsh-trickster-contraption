"""Ayla CLI entry point.

Usage:
  ayla                 interactive REPL (persistent runtime)
  ayla <命令...>       enter Ayla, run the command once and land on its page,
                       then stay interactive
                       e.g. ayla gr open <群id> chat / ayla gr open <群id> chat text 你好
  ayla mcp             stdio MCP server exposing ayla_exec/ayla_read
  ayla exec "..."      one-shot command (explicit wrapper, same as above)
  ayla login           save credentials to ~/.ayla-cli/session.json
  ayla register        create an account (email verification code)
  ayla logout          clear local session
"""
from __future__ import annotations

import argparse
import copy
import getpass
import re
import sys
import time
from typing import Sequence

from .config import DEFAULT_WIDTH, SESSION_PATH, get_base_url, set_base_url
from .errors import AylaCliError


def _configure_stdio() -> None:
    """Force UTF-8 on stdio so piped Chinese commands decode correctly.

    Windows pipes default to the ANSI code page when PYTHONIOENCODING/unflagged
    UTF-8 mode is absent, which turns `m 私信` into mojibake before the command
    parser ever sees it.  `errors="replace"` keeps a malformed byte from
    crashing the REPL.  Streams may be None (pythonw) or lack reconfigure in
    tests; every case is skipped safely.
    """
    for stream in (sys.stdin, sys.stdout, sys.stderr):
        if stream is None:
            continue
        reconfigure = getattr(stream, "reconfigure", None)
        if not callable(reconfigure):
            continue
        try:
            reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass


def _build_runtime():
    from .api.client import AylaClient
    from .runtime.runtime import Runtime

    client = AylaClient(get_base_url(), SESSION_PATH)
    return Runtime(client, None, width=DEFAULT_WIDTH), client


def _render(page) -> str:
    try:
        from .render.text import render_page

        return render_page(page, plain_commands=True)
    except Exception:
        return page.text or page.title or ""


def _ensure_login(client, *, interactive: bool) -> bool:
    if getattr(client, "is_authenticated", False):
        return True
    if not interactive:
        print("未登录：请先在终端运行 ayla login。", file=sys.stderr)
        return False
    print("未登录，先登录 Ayla。", file=sys.stderr)
    username = input("用户名: ").strip()
    password = getpass.getpass("密码: ")
    try:
        client.login(username, password)
    except AylaCliError as exc:
        print(f"登录失败：{exc}", file=sys.stderr)
        return False
    print("✓ 登录成功", file=sys.stderr)
    return True


def _cmd_login(base_url: str | None = None) -> int:
    from .api.client import AylaClient

    target = base_url or get_base_url()
    client = AylaClient(target, SESSION_PATH)
    try:
        if getattr(client, "is_authenticated", False) and base_url is None:
            print(f"已登录：{client.base_url}", file=sys.stderr)
            return 0
        print(f"服务器：{client.base_url}", file=sys.stderr)
        username = input("用户名: ").strip()
        password = getpass.getpass("密码: ")
        client.login(username, password)
        set_base_url(client.base_url)
        print(f"✓ 登录成功，会话已保存。服务器：{client.base_url}", file=sys.stderr)
        return 0
    except Exception as exc:
        print(f"登录失败：{exc}", file=sys.stderr)
        return 1
    finally:
        client.close()


def _cmd_logout() -> int:
    from .api.client import AylaClient

    client = AylaClient(get_base_url(), SESSION_PATH)
    try:
        client.logout()
    except Exception:
        pass
    finally:
        client.close()
    print("已登出，本地会话已清除。", file=sys.stderr)
    return 0


def _ask(label: str, *, secret: bool = False) -> str:
    if secret:
        return getpass.getpass(f"{label}: ").strip()
    return input(f"{label}: ").strip()


def _cmd_register(args) -> int:
    """Create an account with email verification, then log in.

    Uses the same auth endpoints as the web register page:
    POST /auth/send-email-code/ and POST /auth/register/.  Passwords, codes and
    tokens are never printed.  `--send-code` only requests the 6-digit code.
    """
    from .api.client import AylaClient

    target = getattr(args, "base_url", None) or get_base_url()
    client = AylaClient(target, SESSION_PATH)
    try:
        email = (getattr(args, "email", None) or "").strip()

        if getattr(args, "send_code", False):
            if not email:
                email = _ask("邮箱")
            if not email:
                print("注册失败：邮箱不能为空", file=sys.stderr)
                return 2
            try:
                result = client.post("/auth/send-email-code/", json={"email": email})
            except Exception as exc:
                print(f"验证码发送失败：{exc}", file=sys.stderr)
                return 1
            payload = result if isinstance(result, dict) else {}
            print(str(payload.get("detail") or "验证码已发送，请查收邮箱。"))
            return 1 if payload.get("code") == "email_code_failed" else 0

        username = (getattr(args, "username", None) or "").strip() or _ask("用户名")
        if not email:
            email = _ask("邮箱")
        nickname = (getattr(args, "nickname", None) or "").strip()
        password = getattr(args, "password", None) or getpass.getpass("密码（至少 8 位）: ")
        confirm = password if getattr(args, "password", None) else getpass.getpass("确认密码: ")
        code = (getattr(args, "code", None) or "").strip() or _ask(
            "邮箱验证码（6 位，未收到可先运行 ayla register --send-code）"
        )
        if not nickname and not getattr(args, "username", None):
            nickname = _ask("昵称（可选，直接回车跳过）")

        problems: list[str] = []
        if not username:
            problems.append("用户名不能为空")
        if not email:
            problems.append("邮箱不能为空")
        if len(password or "") < 8:
            problems.append("密码至少 8 位")
        if password != confirm:
            problems.append("两次输入的密码不一致")
        if not re.fullmatch(r"\d{6}", code or ""):
            problems.append("邮箱验证码应为 6 位数字")
        if problems:
            for problem in problems:
                print(f"注册失败：{problem}", file=sys.stderr)
            return 2

        payload = {
            "username": username,
            "email": email,
            "password": password,
            "code": code,
        }
        if nickname:
            payload["nickname"] = nickname
        try:
            client.post("/auth/register/", json=payload)
        except Exception as exc:
            print(f"注册失败：{exc}", file=sys.stderr)
            return 1

        # Persist the new session through the public auth path.
        try:
            client.login(username, password)
        except Exception:
            print("✓ 注册成功，但自动登录失败；请运行 ayla login。", file=sys.stderr)
            return 0
        try:
            set_base_url(client.base_url)
        except Exception:
            pass
        print(f"✓ 注册成功，已登录。服务器：{client.base_url}")
        return 0
    finally:
        client.close()


def _strip_ayla_prefix(command: str) -> str:
    """Allow "ayla gr open ..." inside the REPL exactly like "gr open ..."."""
    text = command.strip()
    if text.lower() == "ayla":
        return "h"
    if text[:5].lower() == "ayla ":
        return text[5:].strip()
    return text


def _repl(screen_mode: str = "auto", initial_command: str | None = None) -> int:
    runtime, client = _build_runtime()
    from .render.screen import FullScreen, HotRedraw

    use_screen = screen_mode == "screen" or (
        screen_mode == "auto" and sys.stdout.isatty() and sys.stdin.isatty()
    )
    screen = FullScreen(force=use_screen)
    hot: HotRedraw | None = None
    # An error page is sticky: the one-second clock tick must not replace it
    # with the previous page before the user has read the message.
    pinned: dict[str, object] = {"page": None}

    def _current_page():
        page = pinned.get("page")
        if page is not None:
            page = copy.deepcopy(page)
            status = getattr(page, "status", None)
            if status is not None:
                status.clock = time.strftime("%H:%M:%S")
            return page
        return runtime.read()

    try:
        if not _ensure_login(client, interactive=True):
            return 2
        screen.enter()
        # Full-screen REPL repaints the current Page after WS/state changes,
        # coalescing bursts over ~200ms. Line/pipe mode is inert and never
        # auto-appends.
        hot = HotRedraw(runtime, screen, interval=0.2, read_page=_current_page).start()
        # A fresh Runtime has rev=0 even though its blank page route is "/".
        # Always load the home page once after login so the first screen is useful.
        initial = runtime.read()
        if initial.rev == 0 or initial.route in ("", "/"):
            first = runtime.execute("/h", timeout=15)
            screen.draw(first.page)
        else:
            screen.draw(initial)
        if initial_command:
            first = runtime.execute(_strip_ayla_prefix(initial_command), timeout=15)
            screen.draw(first.page)
            if (first.page.data or {}).get("quit"):
                return 0
        while True:
            try:
                if hot is not None:
                    hot.set_awaiting_input(True)
                line = input("> ")
            except EOFError:
                break
            except KeyboardInterrupt:
                # Ctrl+C is the explicit exit gesture for the CLI REPL.
                break
            finally:
                if hot is not None:
                    hot.set_awaiting_input(False)
            command = _strip_ayla_prefix(line)
            if not command:
                screen.draw(runtime.read())
                continue
            if command.lstrip("/").lower() in ("q", "quit"):
                break
            pinned["page"] = None
            result = runtime.execute(command, timeout=15)
            # Keep failures on screen until the next command instead of letting
            # the next clock tick restore the old page.
            pinned["page"] = None if result.ok else result.page
            # The error block already lives in the Page body and is rendered
            # exactly once by the renderer. Do NOT mirror it to stderr: that
            # produced the duplicated "[错误]" seen in the REPL.
            screen.draw(result.page)
        return 0
    finally:
        if hot is not None:
            hot.stop()
        screen.leave()
        try:
            runtime.close()
        except Exception:
            pass
        client.close()


def _exec(command: str) -> int:
    runtime, client = _build_runtime()
    try:
        if not _ensure_login(client, interactive=False):
            return 2
        result = runtime.execute(command, timeout=30)
        # Errors are rendered in the Page body once; no stderr duplicate.
        print(_render(result.page))
        return 0 if result.ok else 1
    finally:
        try:
            runtime.close()
        except Exception:
            pass
        client.close()


def _cmd_config(config_cmd: str | None, key: str | None = None, value: str | None = None) -> int:
    if config_cmd == "set" and key == "base-url" and value:
        try:
            normalized = set_base_url(value)
        except ValueError as exc:
            print(f"配置失败：{exc}", file=sys.stderr)
            return 1
        print(f"base-url = {normalized}", file=sys.stderr)
        print("服务器已切换；请重新执行 ayla login。", file=sys.stderr)
        return 0
    print(f"base-url: {get_base_url()}", file=sys.stderr)
    print(f"config:   {SESSION_PATH.parent / 'config.json'}", file=sys.stderr)
    print(f"session:  {SESSION_PATH}", file=sys.stderr)
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="ayla", description="Ayla persistent text runtime")
    view = parser.add_mutually_exclusive_group()
    view.add_argument("--screen", action="store_true", help="force full-screen text repaint")
    view.add_argument("--plain", action="store_true", help="force line-by-line output")
    sub = parser.add_subparsers(dest="cmd")
    sub.add_parser("mcp", help="stdio MCP server")
    p_exec = sub.add_parser("exec", help="run one command and print the page")
    p_exec.add_argument("command", nargs=argparse.REMAINDER)
    p_login = sub.add_parser("login", help="login and save session")
    p_login.add_argument("--base-url", help="Ayla backend root URL, e.g. https://ayla.example.com")
    sub.add_parser("logout", help="clear local session")
    p_register = sub.add_parser("register", help="create an account (email verification code)")
    p_register.add_argument("--base-url", help="Ayla backend root URL")
    p_register.add_argument("--send-code", action="store_true", help="only send the email verification code")
    p_register.add_argument("--username", help="account username")
    p_register.add_argument("--email", help="account email (receives the verification code)")
    p_register.add_argument("--password", help="account password (at least 8 characters)")
    p_register.add_argument("--nickname", help="optional display name")
    p_register.add_argument("--code", help="6-digit email verification code")
    p_config = sub.add_parser("config", help="show/set client config")
    cfg = p_config.add_subparsers(dest="config_cmd")
    cfg.add_parser("show", help="show base URL and paths")
    p_set = cfg.add_parser("set", help="set a config value")
    p_set.add_argument("key", choices=["base-url"])
    p_set.add_argument("value")
    return parser


# Subcommands that own their argv.  Anything else is treated as an Ayla
# command so an agent can run e.g. "ayla gr open <群id> chat text 你好"
# directly from a shell without the "exec" wrapper or a REPL session.
SUBCOMMANDS = {"mcp", "exec", "login", "logout", "register", "config"}


def _direct_command(argv: Sequence[str] | None) -> str | None:
    """Return the one-shot command when argv is a bare command, else None."""
    raw = list(sys.argv[1:] if argv is None else argv)
    while raw and raw[0] in ("--plain", "--screen"):
        raw.pop(0)
    if not raw:
        return None
    first = raw[0]
    if first.startswith("-") or first in SUBCOMMANDS:
        return None
    return " ".join(raw).strip() or None


def main(argv: Sequence[str] | None = None) -> int:
    # Keep pipes/logs (and piped commands) UTF-8 on Windows.
    _configure_stdio()

    direct = _direct_command(argv)
    if direct is not None:
        # Stay inside Ayla: run the command once, land on its page, then keep
        # the interactive REPL alive (the previous behaviour exited immediately).
        raw = list(sys.argv[1:] if argv is None else argv)
        mode = "plain" if "--plain" in raw else ("screen" if "--screen" in raw else "auto")
        return _repl(mode, initial_command=direct)

    args = build_parser().parse_args(argv)
    if args.cmd == "mcp":
        from .mcp.server import main as mcp_main

        return mcp_main()
    if args.cmd == "exec":
        command = " ".join(args.command).strip()
        if not command:
            print("ayla exec: 缺少命令", file=sys.stderr)
            return 2
        return _exec(command)
    if args.cmd == "register":
        return _cmd_register(args)
    if args.cmd == "login":
        return _cmd_login(args.base_url)
    if args.cmd == "logout":
        return _cmd_logout()
    if args.cmd == "config":
        return _cmd_config(args.config_cmd, getattr(args, "key", None), getattr(args, "value", None))
    screen_mode = "screen" if args.screen else ("plain" if args.plain else "auto")
    return _repl(screen_mode)


if __name__ == "__main__":
    raise SystemExit(main())
