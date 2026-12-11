"""Command parsing and small command-related helpers.

Phase 2 syntax (see docs/plans/Ayla-CLI-全页面复刻实施计划.md)::

    h / home                 主页（最近群聊或空态）
    gr / groups              群列表；gr open <群id> chat|voice|live|posts|games|info
                             gr open <群id> chat [text|image] <内容/路径>  直接发言
    v / voice                语音大厅；v [--filter ...] / v open <id> / v create ...
    l / live                 直播大厅；l [--filter ...] / l open <id> / l studio ...
    p / posts                帖子；p [--filter ...] / p open <id> / p create ...
    g / games                桌游；g [--filter ...] / g open <id> / g create ...
    m / messages             消息中心；m / m friends / m requests / m open <用户id>
    s / search               搜索；s <q> [--type ...] / s --history / s --clear-history
    me / profile             我的主页；me edit / me status / user <id> ...
    fav / favorites          收藏；fav [--type ...] / fav open <id> / fav remove <收藏id>
    chats                    私信列表；chats open <用户id> [text|image <内容/路径>]
    open <id>              打开当前页目标
    text / mixed / reply / recall / poke
    b / n / r / st / wait / ? / q

Commands are accepted with or without a leading slash.  The parser is
intentionally dependency-free so it can be unit-tested without any API/page
implementation.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from ..errors import CommandError


COMMAND_ALIASES: dict[str, str] = {
    "h": "home",
    "home": "home",
    "gr": "groups",
    "groups": "groups",
    "chats": "chats",
    "chat": "chats",
    "m": "messages",
    "messages": "messages",
    "mf": "messages",
    "v": "voice",
    "voice": "voice",
    "voices": "voice",
    "l": "live",
    "live": "live",
    "lives": "live",
    "p": "posts",
    "post": "posts",
    "posts": "posts",
    "g": "games",
    "game": "games",
    "games": "games",
    "boardgame": "games",
    "boardgames": "games",
    "s": "search",
    "search": "search",
    "me": "me",
    "profile": "me",
    "fav": "favorites",
    "favorites": "favorites",
    "share": "share",
    "favourite": "favorites",
    "user": "user",
    "friend": "friend",
    "open": "open",
    "text": "text",
    "mixed": "mixed",
    "mention": "mention",
    "reply": "reply",
    "recall": "recall",
    "poke": "poke",
    "tab": "tab",
    "b": "back",
    "back": "back",
    "n": "next",
    "next": "next",
    "e": "latest",
    "latest": "latest",
    "t": "top",
    "top": "top",
    "r": "refresh",
    "refresh": "refresh",
    "st": "status",
    "status": "status",
    "wait": "wait",
    "?": "help",
    "help": "help",
    "q": "quit",
    "quit": "quit",
    "exit": "quit",
}

# Only real media playback / streaming remains unsupported in Phase 2.  The
# page surfaces themselves are implemented as text/metadata pages.
UNSUPPORTED_COMMANDS: dict[str, str] = {
    "video": "视频媒体",
    "file": "文件发送",
    "voicefile": "语音发送",
    "emoji": "表情发送",
    "call": "通话",
    "play": "媒体播放",
    "stream": "推流",
    "publish": "推流",
    "media": "媒体播放",
    "image": "媒体发送（请用 mixed --image）",
}

UNSUPPORTED_MEDIA_FLAGS = {
    "voice": "语音",
    "video": "视频",
    "file": "文件",
    "audio": "语音",
    "live": "直播",
}

VALUE_OPTIONS = {
    "image",
    "text",
    "timeout",
    "limit",
    "subgroup",
    "before_seq",
    "type",
    "filter",
    "title",
    "content",
    "body",
    "name",
    "nickname",
    "bio",
    "avatar",
    "avatar-image",
    "visibility",
    "group",
    "group_id",
    "category",
    "topic",
    "announcement",
    "description",
    "action",
    "reason",
    "kind",
    "mode",
    "cursor",
    "page",
    "query",
    "status",
    "to",
    "member",
    "message",
    "new",
    "code",
    "email",
    "current-code",
}
FLAG_OPTIONS = {"status", "history", "clear-history", "force", "all", "yes"}

# Free-text options consume the rest of the token run up to the next
# ``--flag``.  Without this, an unquoted ``--content 这是 Ayla 测试`` silently
# kept only ``这是`` and dropped the tail.
TEXT_OPTIONS = {
    "content",
    "body",
    "title",
    "description",
    "bio",
    "announcement",
    "reason",
    "text",
    "comment",
}


def make_error(code: str, message: str) -> CommandError:
    """Build a CommandError carrying a machine-readable code."""
    err = CommandError(message)
    setattr(err, "code", code)
    return err


@dataclass(slots=True)
class ParsedCommand:
    raw: str
    name: str
    args: list[str] = field(default_factory=list)
    options: dict[str, str] = field(default_factory=dict)
    flags: set[str] = field(default_factory=set)
    images: list[str] = field(default_factory=list)
    unsupported_media: list[str] = field(default_factory=list)

    @property
    def text_content(self) -> str:
        if "text" in self.options:
            return self.options["text"]
        return " ".join(self.args)

    def option(self, key: str, default: str | None = None) -> str | None:
        value = self.options.get(key)
        return default if value is None else value


def tokenize(text: str) -> list[str]:
    """Split a command line, honouring single/double quotes.

    Backslashes are treated literally so Windows paths survive unchanged.
    """
    tokens: list[str] = []
    buf: list[str] = []
    quote: str | None = None
    for ch in text:
        if quote is not None:
            if ch == quote:
                quote = None
            else:
                buf.append(ch)
        elif ch in ("'", '"'):
            quote = ch
        elif ch.isspace():
            if buf:
                tokens.append("".join(buf))
                buf = []
        else:
            buf.append(ch)
    if quote is not None:
        raise make_error("INVALID_COMMAND", "引号未闭合")
    if buf:
        tokens.append("".join(buf))
    return tokens


def parse(command: str) -> ParsedCommand:
    """Parse one command string into a ParsedCommand.

    Raises CommandError for empty/unknown/unsupported commands and malformed
    options.  Unknown options and missing option values are syntax errors, not
    silent no-ops.
    """
    if not isinstance(command, str):
        raise make_error("INVALID_COMMAND", "命令必须是字符串")
    raw = command.strip()
    if not raw:
        raise make_error("INVALID_COMMAND", "命令不能为空")
    if raw.startswith("//"):
        raise make_error("INVALID_COMMAND", "命令格式错误")

    tokens = tokenize(raw)
    if not tokens:
        raise make_error("INVALID_COMMAND", "命令不能为空")

    head = tokens[0]
    if head.startswith("/"):
        head = head[1:]
    head = head.lower()
    if not head:
        raise make_error("INVALID_COMMAND", "命令不能为空")

    if head in UNSUPPORTED_COMMANDS:
        raise make_error(
            "UNSUPPORTED",
            f"{UNSUPPORTED_COMMANDS[head]} 暂不支持（仅文本/元数据页面）",
        )
    if head not in COMMAND_ALIASES:
        raise make_error("INVALID_COMMAND", f"未知命令：{head}（输入 ? 查看帮助）")
    name = COMMAND_ALIASES[head]

    parsed = ParsedCommand(raw=raw, name=name)
    rest = tokens[1:]
    i = 0
    while i < len(rest):
        token = rest[i]
        if token.startswith("--") and len(token) > 2:
            body = token[2:]
            if "=" in body:
                key, value = body.split("=", 1)
            else:
                key, value = body, None
            key = key.lower()
            if key in UNSUPPORTED_MEDIA_FLAGS:
                parsed.unsupported_media.append(UNSUPPORTED_MEDIA_FLAGS[key])
                if value is None and i + 1 < len(rest) and not rest[i + 1].startswith("--"):
                    i += 1
                i += 1
                continue
            if key in FLAG_OPTIONS:
                if value is not None:
                    raise make_error("INVALID_COMMAND", f"--{key} 不接受值")
                parsed.flags.add(key)
                i += 1
                continue
            if key not in VALUE_OPTIONS:
                raise make_error("INVALID_COMMAND", f"未知选项：--{key}")
            if value is None:
                i += 1
                if i >= len(rest):
                    raise make_error("INVALID_COMMAND", f"--{key} 缺少值")
                if key in TEXT_OPTIONS:
                    parts = [rest[i]]
                    i += 1
                    while i < len(rest) and not rest[i].startswith("--"):
                        parts.append(rest[i])
                        i += 1
                    value = " ".join(parts)
                else:
                    value = rest[i]
                    i += 1
            else:
                i += 1
            if key == "image":
                parsed.images.append(value)
            else:
                parsed.options[key] = value
            continue
        parsed.args.append(token)
        i += 1

    if parsed.unsupported_media:
        kinds = "、".join(dict.fromkeys(parsed.unsupported_media))
        raise make_error("UNSUPPORTED", f"{kinds} 暂不支持（仅文本/元数据页面）")
    return parsed


def parse_duration(value: str | None, default: float = 10.0) -> float:
    """Parse 10s / 500ms / 1m / bare seconds into seconds."""
    if value is None or value == "":
        return default
    text = str(value).strip().lower()
    try:
        if text.endswith("ms"):
            return max(0.0, float(text[:-2]) / 1000.0)
        if text.endswith("s"):
            return max(0.0, float(text[:-1]))
        if text.endswith("m"):
            return max(0.0, float(text[:-1]) * 60.0)
        return max(0.0, float(text))
    except ValueError:
        raise make_error("INVALID_COMMAND", f"无法解析时间：{value}")


def status_from_badges(
    badges: dict[str, Any] | None,
    connection: str = "online",
    clock: str = "",
) -> Any:
    """Map GET /me/badges/ payload onto the shared StatusBar model."""
    from ..models import StatusBar

    badges = badges or {}
    if "requests" in badges:
        requests = int(badges.get("requests") or 0)
    else:
        requests = (
            int(badges.get("friend_requests") or 0)
            + int(badges.get("group_invites") or 0)
            + int(badges.get("join_requests_pending") or 0)
        )
    return StatusBar(
        private_unread=int(badges.get("private_unread") or 0),
        group_unread=int(badges.get("group_unread") or 0),
        mention_unread=int(badges.get("mention_unread") or 0),
        post_unread=int(badges.get("post_unread") or badges.get("post_unread_count") or 0),
        requests=requests,
        connection=str(connection or "online"),
        clock=str(clock or ""),
        media=badges.get("media"),
    )


def normalize_action(action: Any) -> str:
    """Render an action hint without a leading slash (Phase 2 display rule)."""
    text = str(action if action is not None else "").strip()
    if text.startswith("/") and len(text) > 1:
        return text[1:]
    return text


def normalize_actions(actions: Any) -> list[str]:
    out: list[str] = []
    for action in actions or []:
        text = normalize_action(action)
        if text and text not in out:
            out.append(text)
    return out


__all__ = [
    "COMMAND_ALIASES",
    "UNSUPPORTED_COMMANDS",
    "ParsedCommand",
    "make_error",
    "normalize_action",
    "normalize_actions",
    "parse",
    "parse_duration",
    "status_from_badges",
    "tokenize",
]
