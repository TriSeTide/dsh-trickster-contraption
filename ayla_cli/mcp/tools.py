"""MCP tool implementations: ayla_exec and ayla_read.

The tool layer is deliberately thin. It owns the MCP-facing result shape
(text block + image blocks + structuredContent) and delegates command
execution to the injected runtime. It never implements API/runtime/pages.
"""
from __future__ import annotations

import logging
import re
from typing import Any, Callable

from ..errors import ApiError, AuthError, CommandError, MediaError
from ..models import Page, StatusBar
from ..media.images import ImageAttacher, ImageResult

log = logging.getLogger(__name__)

TOOL_EXEC = "ayla_exec"
TOOL_READ = "ayla_read"

DEFAULT_TIMEOUT_MS = 15000
MIN_TIMEOUT_MS = 100
MAX_TIMEOUT_MS = 60000
# Keep a failed-image placeholder readable inside the page text block.
MAX_IMAGE_ERROR_CHARS = 240

TOOLS: list[dict[str, Any]] = [
    {
        "name": TOOL_EXEC,
        "description": (
            "向 Ayla CLI 常驻 runtime 发送一条命令，等待页面稳定后返回当前完整 Page。"
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "command": {"type": "string"},
                "timeout_ms": {
                    "type": "integer",
                    "minimum": MIN_TIMEOUT_MS,
                    "maximum": MAX_TIMEOUT_MS,
                },
            },
            "required": ["command"],
            "additionalProperties": False,
        },
    },
    {
        "name": TOOL_READ,
        "description": (
            "只读当前 Ayla Page，不执行命令、不导航、不写、不推进已读。"
        ),
        "inputSchema": {
            "type": "object",
            "properties": {},
            "additionalProperties": False,
        },
    },
]

KNOWN_ERROR_CODES = (
    "UNAUTHORIZED",
    "FORBIDDEN",
    "NOT_FOUND",
    "INVALID_COMMAND",
    "UNSUPPORTED",
    "TIMEOUT",
    "API_ERROR",
    "MEDIA_ERROR",
)


class ToolError(ValueError):
    """Bad tool name or bad tool arguments (maps to JSON-RPC invalid params)."""


# ---------------------------------------------------------------------------
# default text renderer
# ---------------------------------------------------------------------------
def _default_render(page: Page) -> str:
    """Use the Pages renderer when available, otherwise fall back to page.text.

    Agent Pages owns ayla_cli/render/text.py. Importing lazily keeps the MCP
    layer runnable (and testable) before that module exists.
    """
    try:
        from ..render.text import render_page as renderer  # type: ignore

        return renderer(page)
    except Exception:  # ImportError or renderer failure
        text = page.text or ""
        if text:
            return text
        return page.title or ""


# ---------------------------------------------------------------------------
# serialisation helpers
# ---------------------------------------------------------------------------
# Defense in depth: structured JSON must never carry live-stream credentials,
# even if a runtime Page object happens to hold them in page.data/descriptor.
SECRET_KEYS = frozenset(
    {
        "stream_key",
        "rtmp_url",
        "rtmp",
        "stream_url",
        "livekit_token",
        "token",
    }
)


def _is_secret_key(key: Any) -> bool:
    return isinstance(key, str) and key.strip().lower() in SECRET_KEYS


def sanitize_secrets(value: Any) -> Any:
    """Recursively drop secret keys from JSON-like data.

    Only mapping keys are removed; string values (including page.text) are
    returned untouched.
    """
    if isinstance(value, dict):
        return {
            key: sanitize_secrets(item)
            for key, item in value.items()
            if not _is_secret_key(key)
        }
    if isinstance(value, (list, tuple)):
        return [sanitize_secrets(item) for item in value]
    return value


def _status_dict(status: StatusBar) -> dict[str, Any]:
    return {
        "private_unread": status.private_unread,
        "group_unread": status.group_unread,
        "mention_unread": status.mention_unread,
        "post_unread": status.post_unread,
        "requests": status.requests,
        "connection": status.connection,
        "clock": status.clock,
        "media": status.media,
    }


def _media_ref_dict(media: Any) -> dict[str, Any]:
    return {
        "ref": media.ref,
        "kind": media.kind,
        "media_id": media.media_id,
        "descriptor": sanitize_secrets(media.descriptor),
        "status": media.status,
        "marker": media.marker,
    }


def with_image_placeholders(
    text: str,
    page: Page,
    failed_refs: set[str],
    errors: dict[str, str] | None = None,
) -> str:
    """Replace image markers for failed/expired media with readable placeholders.

    Only applies to the text block; page.text keeps the original markers so the
    structured media map still lines up with the text. ``errors`` (page ref ->
    reason) is folded into the placeholder so the model sees why an image is
    missing and what to do next instead of a bare "加载失败".
    """
    labels: dict[str, str] = {}
    for media in page.media:
        if media.kind != "image":
            continue
        if media.status == "expired":
            labels[media.ref] = "已过期"
        elif media.ref in failed_refs:
            reason = (errors or {}).get(media.ref, "").strip()
            if len(reason) > MAX_IMAGE_ERROR_CHARS:
                reason = reason[:MAX_IMAGE_ERROR_CHARS] + "…"
            labels[media.ref] = f"加载失败：{reason}" if reason else "加载失败"
        elif (errors or {}).get(media.ref) == "already delivered":
            labels[media.ref] = "已发送过"
    if not labels:
        return text
    for ref, label in labels.items():
        text = text.replace(f"[[image:{ref}]]", f"[图片 {ref} · {label}]")
        text = text.replace(f"[图片 {ref}]", f"[图片 {ref} · {label}]")
    return text


def page_to_dict(page: Page) -> dict[str, Any]:
    return {
        "rev": page.rev,
        "route": page.route,
        "title": page.title,
        "text": page.text,
        "media": [_media_ref_dict(m) for m in page.media],
        "status": _status_dict(page.status),
        "actions": list(page.actions),
        "loading": bool(page.loading),
        "error": page.error,
        "data": sanitize_secrets(page.data or {}),
    }


def _code_from_exception(exc: BaseException) -> str:
    if isinstance(exc, AuthError):
        return "UNAUTHORIZED"
    if isinstance(exc, MediaError):
        return "MEDIA_ERROR"
    if isinstance(exc, CommandError):
        return "INVALID_COMMAND"
    if isinstance(exc, ApiError):
        status = int(getattr(exc, "status", 0) or 0)
        return {401: "UNAUTHORIZED", 403: "FORBIDDEN", 404: "NOT_FOUND"}.get(
            status, "API_ERROR"
        )
    return "API_ERROR"


def error_payload(error: Any) -> dict[str, str] | None:
    """Normalise runtime errors (str, dict or exception) into {code, message}."""
    if not error:
        return None
    if isinstance(error, dict):
        code = str(error.get("code") or "API_ERROR").upper()
        message = error.get("message") or error.get("detail") or str(error)
        return {"code": code, "message": str(message)}
    text = str(error)
    match = re.match(r"^\s*([A-Z][A-Z_]{2,})\s*:\s*(.*)$", text)
    if match and match.group(1) in KNOWN_ERROR_CODES:
        return {"code": match.group(1), "message": match.group(2).strip()}

    if isinstance(error, BaseException):
        return {"code": _code_from_exception(error), "message": text}

    code = "TIMEOUT" if "timeout" in text.lower() else "API_ERROR"
    return {"code": code, "message": text}


# ---------------------------------------------------------------------------
# tool service
# ---------------------------------------------------------------------------
class ToolService:
    """Implements tools/list and tools/call against a Runtime-like object."""

    def __init__(
        self,
        runtime: Any,
        *,
        render_page: Callable[[Page], str] | None = None,
        images: ImageAttacher | None = None,
        image_signer: Any | None = None,
    ) -> None:
        self.runtime = runtime
        self.render_page = render_page or _default_render
        if images is None:
            signer = image_signer
            if signer is None:
                signer = getattr(runtime, "client", None) or getattr(runtime, "_client", None)
            if signer is None:
                log.warning("runtime exposes no media signer; image attachments disabled")
            # Every tool result is a fresh page for the model: an image that was
            # attached to an earlier result must still be visible on this one.
            images = ImageAttacher(signer, dedupe=False)
        self.images = images

    # -- public MCP surface -------------------------------------------
    def list_tools(self) -> dict[str, Any]:
        return {"tools": TOOLS}

    def call(self, name: str, arguments: dict[str, Any] | None = None) -> dict[str, Any]:
        args = arguments if isinstance(arguments, dict) else {}
        if name == TOOL_EXEC:
            return self._call_exec(args)
        if name == TOOL_READ:
            return self._call_read(args)
        raise ToolError(f"unknown tool: {name}")

    # -- ayla_exec ----------------------------------------------------
    def _call_exec(self, args: dict[str, Any]) -> dict[str, Any]:
        command = args.get("command")
        if not isinstance(command, str) or not command.strip():
            raise ToolError("ayla_exec requires a non-empty string 'command'")

        timeout_ms = args.get("timeout_ms", DEFAULT_TIMEOUT_MS)
        if timeout_ms is None:
            timeout_ms = DEFAULT_TIMEOUT_MS
        if isinstance(timeout_ms, bool) or not isinstance(timeout_ms, (int, float)):
            raise ToolError("ayla_exec 'timeout_ms' must be an integer")
        timeout_ms = int(timeout_ms)
        if not (MIN_TIMEOUT_MS <= timeout_ms <= MAX_TIMEOUT_MS):
            raise ToolError(
                f"ayla_exec 'timeout_ms' must be between {MIN_TIMEOUT_MS} and {MAX_TIMEOUT_MS}"
            )

        try:
            result = self.runtime.execute(command, timeout=timeout_ms / 1000.0)
        except Exception as exc:  # business errors keep the current page
            log.warning("ayla_exec failed: %s", exc)
            return self._build_result(
                page=self._safe_read(),
                ok=False,
                error=error_payload(exc),
                pending=False,
            )

        page, ok, error, pending = self._normalise_result(result)
        return self._build_result(page=page, ok=ok, error=error, pending=pending)

    # -- ayla_read ----------------------------------------------------
    def _call_read(self, args: dict[str, Any]) -> dict[str, Any]:
        try:
            page = self.runtime.read()
        except Exception as exc:
            log.warning("ayla_read failed: %s", exc)
            return self._build_result(
                page=None, ok=False, error=error_payload(exc), pending=False
            )
        if page is None:
            return self._build_result(
                page=None,
                ok=False,
                error={"code": "API_ERROR", "message": "runtime returned no page"},
                pending=False,
            )
        return self._build_result(page=page, ok=True, error=None, pending=False)

    # -- helpers ------------------------------------------------------
    def _safe_read(self) -> Page | None:
        try:
            return self.runtime.read()
        except Exception:
            return None

    def _normalise_result(
        self, result: Any
    ) -> tuple[Page | None, bool, dict[str, str] | None, bool]:
        if isinstance(result, Page):
            return result, True, None, False
        if isinstance(result, dict):
            page = result.get("page")
            if not isinstance(page, Page):
                page = self._safe_read()
            error = error_payload(result.get("error"))
            ok = bool(result.get("ok", True))
            pending = bool(result.get("pending", False))
            if error is not None:
                ok = False
                if error["code"] == "TIMEOUT":
                    pending = True
            return page, ok, error, pending

        page = getattr(result, "page", None)
        if page is None:
            page = self._safe_read()

        error = error_payload(getattr(result, "error", None))
        ok = bool(getattr(result, "ok", True))
        pending = bool(getattr(result, "pending", False))
        if error is not None:
            ok = False
            if error["code"] == "TIMEOUT":
                pending = True
        return page, ok, error, pending

    def _build_result(
        self,
        *,
        page: Page | None,
        ok: bool,
        error: dict[str, str] | None,
        pending: bool,
    ) -> dict[str, Any]:
        if page is None:
            structured = {
                "ok": False,
                "pending": bool(pending),
                "rev": 0,
                "route": "",
                "page": None,
                "media": [],
                "error": error or {"code": "API_ERROR", "message": "no page"},
            }
            return {
                "content": [{"type": "text", "text": "Ayla runtime returned no page."}],
                "structuredContent": sanitize_secrets(structured),
            }

        image_result = self.images.collect(page) if self.images is not None else ImageResult()
        text = self.render_page(page)
        text = with_image_placeholders(
            text, page, image_result.failed_refs, image_result.errors
        )

        content: list[dict[str, Any]] = [{"type": "text", "text": text}]
        for attachment in image_result.attachments:
            content.append(
                {
                    "type": "image",
                    "mimeType": attachment.mime_type,
                    "data": attachment.data_b64,
                }
            )

        media_entries: list[dict[str, Any]] = []
        for media in page.media:
            if media.kind != "image":
                continue
            entry: dict[str, Any] = {
                "ref": media.ref,
                "kind": media.kind,
                "media_id": media.media_id,
                "status": media.status,
            }
            index = image_result.attached_refs.get(media.ref)
            if index is not None:
                attachment = image_result.attachments[index]
                entry.update(
                    {
                        "attachment": index,
                        "mime_type": attachment.mime_type,
                        "width": attachment.width,
                        "height": attachment.height,
                        "bytes": attachment.bytes_size,
                    }
                )
            elif media.ref in image_result.failed_refs:
                reason = image_result.errors.get(media.ref)
                if reason:
                    entry["error"] = reason
            media_entries.append(entry)

        structured = sanitize_secrets(
            {
                "ok": bool(ok) and error is None,
                "pending": bool(pending),
                "rev": page.rev,
                "route": page.route,
                "page": page_to_dict(page),
                "media": media_entries,
                "error": error,
            }
        )
        return {"content": content, "structuredContent": structured}
