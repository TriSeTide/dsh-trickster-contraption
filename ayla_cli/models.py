"""Page/tool data contracts shared by runtime, pages, media and MCP."""
from __future__ import annotations
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any


@dataclass(slots=True)
class MediaRef:
    ref: str
    kind: str
    media_id: str | None = None
    descriptor: dict[str, Any] | None = None
    status: str = "ready"
    marker: str | None = None


@dataclass(slots=True)
class MediaAttachment:
    ref: str
    mime_type: str
    data_b64: str
    width: int | None = None
    height: int | None = None
    bytes_size: int = 0


@dataclass(slots=True)
class StatusBar:
    private_unread: int = 0
    group_unread: int = 0
    mention_unread: int = 0
    post_unread: int = 0
    requests: int = 0
    connection: str = "online"
    clock: str = ""
    media: str | None = None
    # Optional account presence (backend), distinct from `connection`, which is
    # the CLI<->server socket state.  None keeps the historical one-state bar.
    account_status: str | None = None

    def render(self) -> str:
        clock = self.clock or datetime.now().strftime("%H:%M")
        conn = {"online": "在线", "connecting": "重连中", "offline": "离线"}.get(self.connection, self.connection)
        parts = [
            f"●私信 {self.private_unread}",
            f"●群 {self.group_unread}(@{self.mention_unread})",
            f"●帖子 {self.post_unread}",
            f"●申请 {self.requests}",
        ]
        if self.media:
            parts.append(self.media)
        if self.account_status:
            account = {"online": "在线", "offline": "离线", "auto": "自动"}.get(
                self.account_status, self.account_status
            )
            # Both states carry an explicit label so "连接 在线 / 账号 离线"
            # can never read as a contradiction.
            parts.append(f"{clock} 连接 {conn} · 账号 {account}")
        else:
            parts.append(f"{clock} {conn}")
        return "   ".join(parts)


@dataclass(slots=True)
class Page:
    rev: int = 0
    route: str = ""
    title: str = ""
    text: str = ""
    media: list[MediaRef] = field(default_factory=list)
    status: StatusBar = field(default_factory=StatusBar)
    actions: list[str] = field(default_factory=list)
    loading: bool = False
    error: str | None = None
    data: dict[str, Any] = field(default_factory=dict)


@dataclass(slots=True)
class CommandResult:
    ok: bool
    command: str
    page: Page
    error: str | None = None
    pending: bool = False


@dataclass(slots=True)
class MediaSession:
    ref: str | None = None
    kind: str | None = None
    state: str = "idle"
    position: float = 0.0
    duration: float | None = None
    muted: bool = False
    volume: int = 100
    viewer: str | None = None
    error: str | None = None
