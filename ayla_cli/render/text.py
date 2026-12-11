"""Render a Page object into deterministic, ANSI-free text.

Public entry points:

* :func:`render_page` - the canonical renderer used by MCP tool results and
  the fixed-width goldens.  User-facing action hints never start with "/".
* :func:`render_repl_page` - the human REPL renderer.  It additionally
  normalises command hints (no leading slash), appends the single "commands can
  be layered" sentence, and shows the group tab row.  MCP/pipe users never see
  these presentation-only additions.

`compose_page_text` keeps the raw `[[image:mN]]` markers so page builders can
populate `Page.text`; `render_page` substitutes human friendly
`[图片 mN]` placeholders for terminal/tool display.
"""
from __future__ import annotations

import re
from datetime import datetime
from typing import Any, Iterable

from .. import config
from ..models import Page
from ..pages.common import as_text, display_width, wrap_display

_MEDIA_MARKER_RE = re.compile(r"\[\[image:([A-Za-z0-9_-]+)\]\]")

# Group page tabs, in the same order as the web group container.  Used only by
# the REPL presentation when neither the page nor the runtime supplies its own
# tab row.
GROUP_TABS: tuple[tuple[str, str], ...] = (
    ("chat", "聊天"),
    ("voice", "语音"),
    ("live", "直播"),
    ("posts", "帖子"),
    ("games", "桌游"),
    ("info", "群资料"),
)

LAYER_HINT = "提示：命令可逐级叠加，进入页面后继续输入该页命令。"


def _separator(width: int) -> str:
    return "─" * max(1, width)


def _status_separator(width: int) -> str:
    label = "── 状态 "
    remaining = max(0, width - display_width(label))
    return label + ("─" * remaining)


def _marker_placeholder(media: Any) -> str:
    if media is None:
        return "图片"
    ref = as_text(getattr(media, "ref", "")) or "?"
    status = as_text(getattr(media, "status", "ready"))
    if status == "expired":
        return f"[图片 {ref} · 已过期]"
    if status == "error":
        return f"[图片 {ref} · 加载失败]"
    if status == "loading":
        return f"[图片 {ref} · 加载中]"
    return f"[图片 {ref}]"


def _substitute_markers(line: str, page: Page) -> str:
    refs = {media.ref: media for media in page.media}

    def replace(match: re.Match[str]) -> str:
        ref = match.group(1)
        media = refs.get(ref)
        if media is None:
            return f"[图片 {ref}]"
        return _marker_placeholder(media)

    return _MEDIA_MARKER_RE.sub(replace, line)


def plain_action_hint(action: str) -> str:
    """Drop the leading slash from a user-facing command hint.

    The command parser accepts both `h` and `/h`; the plan only mandates that
    *displayed* hints omit the slash.  Composite hints joined with " · " are
    normalised per segment so "b 返回 · /r 刷新" becomes "b 返回 · r 刷新".
    """
    text = as_text(action)
    if " · " in text:
        return " · ".join(
            part[1:] if part.startswith("/") else part for part in text.split(" · ")
        )
    return text[1:] if text.startswith("/") else text


def plain_hint_line(text: str) -> str:
    """Normalise slash commands inside a free-form hint line.

    Footer hints mix prose with command segments ("已显示 3 个群 · /gr 群列表");
    only the command segments lose their slash.
    """
    return " · ".join(plain_action_hint(part) for part in as_text(text).split(" · "))


def _render_message(
    block: dict[str, Any],
    width: int,
    page: Page,
    substitute_markers: bool,
) -> list[str]:
    lines: list[str] = []
    # Never invent a fake "--:--" clock: an unknown time simply leaves the
    # header as the sender, while cross-day dates are already baked into the
    # time string by the page builder.
    time_text = as_text(block.get("time")).strip()
    sender = as_text(block.get("sender")).strip()
    if block.get("mine") and not sender.startswith("我"):
        sender = f"我 · {sender}" if sender else "我"
    header = f"{time_text}  {sender}".strip()
    lines.extend(wrap_display(header, width))
    indent = as_text(block.get("indent")) or " " * 7
    body_lines = block.get("body_lines") or [""]
    for body_line in body_lines:
        if body_line == "":
            lines.append(indent.rstrip())
            continue
        prepared = _substitute_markers(body_line, page) if substitute_markers else body_line
        lines.extend(
            wrap_display(prepared, width, first_prefix=indent, next_prefix=indent)
        )
    quote = as_text(block.get("quote"))
    if quote:
        if substitute_markers:
            quote = _substitute_markers(quote, page)
        lines.extend(
            wrap_display(
                quote,
                width,
                first_prefix=indent + "↳ ",
                next_prefix=indent + "  ",
            )
        )
    return lines


def _render_block(
    block: dict[str, Any],
    width: int,
    page: Page,
    substitute_markers: bool,
) -> list[str]:
    kind = as_text(block.get("kind"))
    if kind == "message":
        return _render_message(block, width, page, substitute_markers)
    indent = as_text(block.get("indent"))
    text = as_text(block.get("text"))
    if substitute_markers:
        text = _substitute_markers(text, page)
    return wrap_display(text, width, first_prefix=indent, next_prefix=indent)


def _render_actions(actions: Iterable[str], width: int, plain_commands: bool = False) -> list[str]:
    """Wrap the action hint on action boundaries, not in the middle of a command."""
    prefix = "操作: "
    lines: list[str] = []
    current = prefix
    for action in actions:
        piece = plain_action_hint(action) if plain_commands else as_text(action)
        separator = "" if current == prefix else " · "
        if display_width(current) + display_width(separator) + display_width(piece) > width:
            if current != prefix:
                lines.append(current.rstrip())
            current = "  " + piece
        else:
            current += separator + piece
    if current.strip():
        lines.append(current.rstrip())
    if lines and display_width(lines[0]) > width:
        expanded: list[str] = []
        for line in lines:
            expanded.extend(wrap_display(line, width))
        return expanded
    return lines


def _active_group_tab(page: Page) -> str | None:
    """Return the group tab key from the route, or None for non-group pages."""
    route = as_text(page.route)
    parts = [part for part in route.split("/") if part]
    if len(parts) >= 2 and parts[0] == "group":
        return parts[2] if len(parts) >= 3 else "chat"
    return None


def _render_tab_row(page: Page, width: int) -> list[str]:
    """Render a group tab row when the page/runtime exposes tab information."""
    data = page.data or {}
    explicit = as_text(data.get("tab_line"))
    if explicit:
        return wrap_display(explicit, width)

    items = data.get("tabs")
    if isinstance(items, (list, tuple)) and items:
        active_tab = as_text(data.get("tab"))
        rendered: list[str] = []
        for item in items:
            if isinstance(item, dict):
                label = as_text(
                    item.get("label")
                    or item.get("name")
                    or item.get("title")
                    or item.get("tab")
                )
                is_active = bool(item.get("active"))
                if item.get("tab") and active_tab and as_text(item.get("tab")) == active_tab:
                    is_active = True
            else:
                label = as_text(item)
                is_active = False
            if not label:
                continue
            rendered.append(f"[{label}]" if is_active else label)
        if rendered:
            lines = wrap_display("群页: " + "  ".join(rendered), width)
            lines.extend(_tab_hint_lines(data, width))
            return lines
        return []

    active = _active_group_tab(page)
    if active is None:
        return []
    known = {key for key, _ in GROUP_TABS}
    rendered = [
        f"[{label}]" if key == active else label for key, label in GROUP_TABS
    ]
    if active not in known:
        # Unknown group tab: keep it visible without inventing a label.
        rendered.append(f"[{active}]")
    lines = wrap_display("群页: " + "  ".join(rendered), width)
    hint = as_text(data.get("tab_hint")) or "gr open <群id> chat|voice|live|posts|games|info"
    lines.extend(wrap_display("切换: " + plain_action_hint(hint), width))
    return lines


def _contains_layer_hint(page: Page, data: dict[str, Any]) -> bool:
    """True when the page already carries the layering sentence.

    Several Phase 2 builders append it to their footer; the renderer must not
    add a second copy.
    """
    sources: list[str] = []
    for key in ("footer", "header", "subheader"):
        value = data.get(key)
        if isinstance(value, (list, tuple)):
            sources.extend(as_text(item) for item in value)
        elif value:
            sources.append(as_text(value))
    sources.extend(as_text(action) for action in (page.actions or []))
    if not data.get("_blocks") and page.text:
        sources.append(page.text)
    return "逐级叠加" in "\n".join(sources)


def _tab_hint_lines(data: dict[str, Any], width: int) -> list[str]:
    hint = as_text(data.get("tab_hint"))
    if not hint:
        return []
    return wrap_display("切换: " + plain_action_hint(hint), width)


def _render_action_block(
    page: Page,
    width: int,
    *,
    plain_commands: bool = False,
    layer_hint: bool = False,
) -> list[str]:
    """Render the one-line layering hint plus the operation hints.

    The full-screen fitter treats this block (and the status bar) as protected:
    at 80x18 the body must be cropped before users lose the 操作 line.
    """
    if not page.actions:
        return []
    data = page.data or {}
    lines: list[str] = []
    if layer_hint and not _contains_layer_hint(page, data):
        lines.extend(wrap_display(LAYER_HINT, width))
    lines.extend(
        _render_actions(
            [as_text(action) for action in page.actions],
            width,
            plain_commands=plain_commands,
        )
    )
    return lines


def _render_chrome(
    page: Page,
    width: int,
    *,
    plain_commands: bool = False,
    show_tabs: bool = False,
) -> list[str]:
    """Render everything above the body.

    This is the region the full-screen fitter must always keep: screen header,
    navigation, page header lines (home's 群切换/子群切换/群页切换), subheader
    and the group tab strip.  It intentionally ends with the separator that
    precedes the body.
    """
    data = page.data or {}
    lines: list[str] = []

    clock = as_text(page.status.clock) or datetime.now().strftime("%H:%M:%S")
    route = as_text(page.route) or "/"
    lines.append(f"=== screen {int(page.rev)} | {clock} | {route} ===")

    nav = as_text(data.get("nav"))
    if nav:
        lines.extend(wrap_display(nav, width))

    for header_line in data.get("header") or []:
        lines.extend(wrap_display(as_text(header_line), width))

    lines.append(_separator(width))

    subheader = data.get("subheader") or []
    if subheader:
        for header_line in subheader:
            lines.extend(wrap_display(as_text(header_line), width))
        lines.append(_separator(width))

    if show_tabs:
        tab_lines = _render_tab_row(page, width)
        if tab_lines:
            lines.extend(tab_lines)
            lines.append(_separator(width))

    return lines


def _render_layout(
    page: Page,
    width: int,
    substitute_markers: bool,
    *,
    plain_commands: bool = False,
    layer_hint: bool = False,
    show_tabs: bool = False,
) -> str:
    width = max(20, int(width))
    data = page.data or {}
    if data.get("status_only"):
        # `st` is a status-bar query, not a page: return the bar alone so the
        # caller never has to parse the whole (possibly stale) page again.
        return page.status.render()
    lines = _render_chrome(
        page, width, plain_commands=plain_commands, show_tabs=show_tabs
    )

    blocks = data.get("_blocks")
    from_text_fallback = blocks is None and bool(page.text)
    if blocks is None and page.text:
        blocks = [{"kind": "line", "text": line} for line in page.text.splitlines()]

    if blocks:
        for block in blocks:
            lines.extend(_render_block(dict(block or {}), width, page, substitute_markers))

    if page.loading:
        lines.append("正在加载…")

    error_text = as_text(page.error)
    error_already_rendered = from_text_fallback and (
        "[错误]" in (page.text or "")
        or (error_text and error_text in (page.text or ""))
    )
    if page.error and not error_already_rendered:
        if blocks or page.loading:
            lines.append("")
        lines.append(f"[错误] {as_text(page.error)}")
        lines.append("可重试：r 刷新，或 b 返回")

    if not blocks and not page.loading and not page.error:
        lines.append("（空页面）")

    footer = data.get("footer") or []
    if footer:
        lines.append(_separator(width))
        for footer_line in footer:
            hint = as_text(footer_line)
            if plain_commands:
                hint = plain_hint_line(hint)
            lines.extend(wrap_display(hint, width))

    if page.actions:
        lines.extend(
            _render_action_block(
                page,
                width,
                plain_commands=plain_commands,
                layer_hint=layer_hint,
            )
        )

    lines.append(_status_separator(width))
    lines.extend(wrap_display(page.status.render(), width, next_prefix="  "))

    location = as_text(data.get("location"))
    if location:
        lines.extend(wrap_display(location, width))

    if substitute_markers:
        lines = [_substitute_markers(line, page) for line in lines]
    return "\n".join(lines)


def _resolve_width(page: Page, width: int | None) -> int:
    if width is not None:
        return max(20, int(width))
    stored = (page.data or {}).get("_width")
    if stored:
        try:
            return max(20, int(stored))
        except (TypeError, ValueError):
            pass
    return max(20, int(config.DEFAULT_WIDTH))


def compose_page_text(page: Page, width: int | None = None) -> str:
    """Full page text with raw [[image:mN]] markers preserved (used for Page.text).

    Command hints are slash-free here too, so `Page.text` and the rendered
    view never disagree about the Phase 2 display rule.
    """
    return _render_layout(
        page,
        _resolve_width(page, width),
        substitute_markers=False,
        plain_commands=True,
    )


def render_page(page: Page, width: int | None = None, *, plain_commands: bool = True) -> str:
    """Render a Page for display: pure text, no ANSI, marker placeholders resolved.

    Operation hints displayed to users never start with "/" (the command parser
    still accepts both `h` and `/h`).  Pass `plain_commands=False` only for
    diagnostics that need the literal hint strings.
    """
    return _render_layout(
        page,
        _resolve_width(page, width),
        substitute_markers=True,
        plain_commands=plain_commands,
    )


def render_repl_chrome(page: Page, width: int | None = None) -> list[str]:
    """The full-screen chrome prefix (header + nav + headers + subheader + tabs)."""
    return _render_chrome(
        page,
        _resolve_width(page, width),
        plain_commands=True,
        show_tabs=True,
    )


def render_repl_action_block(page: Page, width: int | None = None) -> list[str]:
    """The REPL action block (layering hint + operation lines)."""
    return _render_action_block(
        page,
        _resolve_width(page, width),
        plain_commands=True,
        layer_hint=True,
    )


def render_repl_page(page: Page, width: int | None = None) -> str:
    """Render a Page for the human REPL.

    Adds presentation-only affordances that must never reach MCP/pipe output:
    slash-free command hints, one sentence about layered commands, and the group
    tab row.
    """
    return _render_layout(
        page,
        _resolve_width(page, width),
        substitute_markers=True,
        plain_commands=True,
        layer_hint=True,
        show_tabs=True,
    )


__all__ = [
    "compose_page_text",
    "render_page",
    "render_repl_page",
    "render_repl_chrome",
    "render_repl_action_block",
    "plain_action_hint",
    "plain_hint_line",
    "GROUP_TABS",
    "LAYER_HINT",
]
