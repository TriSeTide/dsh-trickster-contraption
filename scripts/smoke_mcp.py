"""Manual MCP stdio smoke test: initialize -> tools/list -> ayla_read."""
from __future__ import annotations
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def main() -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass
    proc = subprocess.Popen(
        [sys.executable, "-m", "ayla_cli", "mcp"],
        cwd=str(ROOT),
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
    )
    assert proc.stdin and proc.stdout

    def send(payload: dict) -> None:
        proc.stdin.write(json.dumps(payload, ensure_ascii=False) + "\n")
        proc.stdin.flush()

    def recv() -> dict:
        line = proc.stdout.readline()
        if not line:
            raise RuntimeError("MCP server closed stdout")
        return json.loads(line)

    send({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
        "protocolVersion": "2024-11-05",
        "capabilities": {},
        "clientInfo": {"name": "ayla-smoke", "version": "0.1"},
    }})
    init = recv()
    print("initialize:", json.dumps(init, ensure_ascii=False)[:400])
    send({"jsonrpc": "2.0", "method": "notifications/initialized", "params": {}})
    send({"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}})
    tools = recv()
    print("tools:", json.dumps(tools, ensure_ascii=False)[:800])
    send({"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "ayla_read", "arguments": {}}})
    read = recv()
    print("read:", json.dumps(read, ensure_ascii=False)[:1200])
    send({"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {"name": "ayla_exec", "arguments": {"command": "/st", "timeout_ms": 5000}}})
    executed = recv()
    print("exec:", json.dumps(executed, ensure_ascii=False)[:1200])
    proc.terminate()
    try:
        proc.wait(timeout=5)
    except subprocess.TimeoutExpired:
        proc.kill()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
