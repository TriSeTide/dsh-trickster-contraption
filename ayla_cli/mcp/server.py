"""Minimal stdio MCP server speaking JSON-RPC 2.0, one JSON object per line.

Supported methods: initialize, notifications/initialized, tools/list,
tools/call, ping. stdout carries protocol messages only; all logging goes to
stderr. The server is deliberately transport-only and delegates tool work to
ToolService.
"""
from __future__ import annotations

import json
import logging
import sys
from typing import Any, Iterable, TextIO

from .. import __version__
from .tools import ToolError, ToolService

log = logging.getLogger("ayla_cli.mcp.server")

SUPPORTED_PROTOCOL_VERSIONS = ("2024-11-05", "2025-03-26", "2025-06-18")
FALLBACK_PROTOCOL_VERSION = "2024-11-05"
SERVER_NAME = "ayla-mcp"

# JSON-RPC 2.0 error codes
PARSE_ERROR = -32700
INVALID_REQUEST = -32600
METHOD_NOT_FOUND = -32601
INVALID_PARAMS = -32602
INTERNAL_ERROR = -32603


def _ensure_utf8(stream: Any) -> None:
    reconfigure = getattr(stream, "reconfigure", None)
    if callable(reconfigure):
        try:
            reconfigure(encoding="utf-8")
        except Exception:  # pragma: no cover - already wrapped or closed
            pass


class JsonRpcError(Exception):
    def __init__(self, code: int, message: str, data: Any = None) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.data = data


def _error_response(msg_id: Any, code: int, message: str, data: Any = None) -> dict[str, Any]:
    error: dict[str, Any] = {"code": code, "message": message}
    if data is not None:
        error["data"] = data
    return {"jsonrpc": "2.0", "id": msg_id, "error": error}


class McpServer:
    """Framework-free MCP stdio server."""

    def __init__(
        self,
        tools: ToolService,
        *,
        stdin: Iterable[Any] | None = None,
        stdout: TextIO | None = None,
    ) -> None:
        self.tools = tools
        self._stdin = stdin
        self._stdout = stdout
        self.initialized = False

    # -- message handling ---------------------------------------------
    def handle_message(self, message: Any) -> Any:
        if isinstance(message, list):
            responses = [r for r in (self._handle_one(m) for m in message) if r is not None]
            return responses or None
        return self._handle_one(message)

    def _handle_one(self, message: Any) -> dict[str, Any] | None:
        if not isinstance(message, dict):
            return _error_response(None, INVALID_REQUEST, "Invalid Request")

        if message.get("jsonrpc") != "2.0":
            # Notifications with a bad envelope are simply dropped.
            if "id" not in message:
                return None
            return _error_response(
                message.get("id"), INVALID_REQUEST, "Invalid Request: jsonrpc must be 2.0"
            )

        method = message.get("method")
        is_notification = "id" not in message
        msg_id = message.get("id")

        if not isinstance(method, str) or not method:
            if is_notification:
                return None
            return _error_response(msg_id, INVALID_REQUEST, "Invalid Request: missing method")

        if is_notification:
            self._handle_notification(method, message.get("params") or {})
            return None

        try:
            result = self._dispatch(method, message.get("params") or {})
        except JsonRpcError as exc:
            return _error_response(msg_id, exc.code, exc.message, exc.data)
        except ToolError as exc:
            return _error_response(msg_id, INVALID_PARAMS, str(exc))
        except Exception as exc:  # pragma: no cover - defensive
            log.exception("internal error handling %s", method)
            return _error_response(msg_id, INTERNAL_ERROR, f"Internal error: {exc}")

        return {"jsonrpc": "2.0", "id": msg_id, "result": result}

    def _handle_notification(self, method: str, params: Any) -> None:
        if method == "notifications/initialized":
            self.initialized = True
            log.debug("client initialized")
        else:
            log.debug("ignoring notification %s", method)

    def _dispatch(self, method: str, params: Any) -> Any:
        if method == "initialize":
            return self._initialize(params if isinstance(params, dict) else {})
        if method == "ping":
            return {}
        if method == "tools/list":
            return self.tools.list_tools()
        if method == "tools/call":
            if not isinstance(params, dict):
                raise JsonRpcError(INVALID_PARAMS, "tools/call params must be an object")
            name = params.get("name")
            arguments = params.get("arguments") or {}
            if not isinstance(name, str) or not name:
                raise JsonRpcError(INVALID_PARAMS, "tools/call requires a tool 'name'")
            if not isinstance(arguments, dict):
                raise JsonRpcError(INVALID_PARAMS, "tools/call 'arguments' must be an object")
            return self.tools.call(name, arguments)
        raise JsonRpcError(METHOD_NOT_FOUND, f"Method not found: {method}")

    def _initialize(self, params: dict[str, Any]) -> dict[str, Any]:
        requested = params.get("protocolVersion")
        if isinstance(requested, str) and requested:
            version = requested  # contract: accept the client version as-is
        else:
            version = FALLBACK_PROTOCOL_VERSION
        return {
            "protocolVersion": version,
            "capabilities": {"tools": {"listChanged": False}},
            "serverInfo": {"name": SERVER_NAME, "version": __version__},
            "instructions": (
                "Ayla CLI tools. Use ayla_exec to run a command and ayla_read to "
                "read the current page. Both return the full Page plus image blocks."
            ),
        }

    # -- stdio loop ----------------------------------------------------
    def serve_forever(self) -> None:
        if self._stdin is None:
            _ensure_utf8(sys.stdin)
        if self._stdout is None:
            _ensure_utf8(sys.stdout)
        stdin = self._stdin if self._stdin is not None else sys.stdin
        stdout = self._stdout if self._stdout is not None else sys.stdout

        for raw in stdin:
            if raw is None:
                break
            if isinstance(raw, bytes):
                try:
                    line = raw.decode("utf-8")
                except UnicodeDecodeError as exc:
                    self._write(stdout, _error_response(None, PARSE_ERROR, f"Parse error: {exc}"))
                    continue
            else:
                line = raw
            line = line.strip()
            if not line:
                continue

            try:
                message = json.loads(line)
            except json.JSONDecodeError as exc:
                self._write(stdout, _error_response(None, PARSE_ERROR, f"Parse error: {exc}"))
                continue

            response = self.handle_message(message)
            if response is not None:
                self._write(stdout, response)

    @staticmethod
    def _write(stdout: TextIO, payload: Any) -> None:
        try:
            # ASCII-only escapes make the protocol immune to the host's
            # locale encoding (Windows pipes default to cp936, not UTF-8).
            stdout.write(json.dumps(payload, ensure_ascii=True, separators=(",", ":")))
            stdout.write("\n")
            stdout.flush()
        except (BrokenPipeError, ValueError):
            # Client went away; stop quietly.
            log.debug("stdout closed; stopping")


# ---------------------------------------------------------------------------
# entry point
# ---------------------------------------------------------------------------
def build_runtime() -> Any:
    """Construct the real runtime. Imported lazily so tests never need it."""
    from ..api.client import AylaClient
    from ..config import SESSION_PATH, get_base_url
    from ..runtime.runtime import Runtime

    try:
        from ..runtime.store import Store

        store = Store()
    except Exception:
        store = None
    client = AylaClient(get_base_url(), SESSION_PATH)
    return Runtime(client, store)


def serve_stdio(
    runtime: Any,
    *,
    image_signer: Any = None,
    stdin: Iterable[Any] | None = None,
    stdout: TextIO | None = None,
) -> int:
    """Serve MCP over stdio for an already-built runtime (root wires this).

    image_signer is only needed when the runtime does not expose a client
    attribute with sign_media.
    """
    service = ToolService(runtime, image_signer=image_signer)
    server = McpServer(service, stdin=stdin, stdout=stdout)
    server.serve_forever()
    return 0


# Backwards-friendly alias.
serve = serve_stdio


def main(
    argv: list[str] | None = None,
    *,
    runtime: Any = None,
    image_signer: Any = None,
    stdin: Iterable[Any] | None = None,
    stdout: TextIO | None = None,
) -> int:
    logging.basicConfig(
        stream=sys.stderr,
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    if runtime is None:
        try:
            runtime = build_runtime()
        except Exception as exc:
            log.error("cannot start Ayla runtime: %s", exc)
            print(f"ayla mcp: cannot start runtime: {exc}", file=sys.stderr)
            return 2

    service = ToolService(runtime, image_signer=image_signer)
    server = McpServer(service, stdin=stdin, stdout=stdout)
    try:
        server.serve_forever()
    finally:
        close = getattr(runtime, "close", None)
        if callable(close):
            try:
                close()
            except Exception:  # pragma: no cover
                log.debug("runtime close failed", exc_info=True)
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
