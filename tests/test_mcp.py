"""Tests for the MCP server, tool service and image attachments.

All tests use fakes; no backend, network or real runtime is required.
"""
from __future__ import annotations

import base64
import io
import json

import pytest
from PIL import Image

from ayla_cli.errors import ApiError, CommandError, MediaError
from ayla_cli.mcp.server import (
    INVALID_PARAMS,
    METHOD_NOT_FOUND,
    PARSE_ERROR,
    McpServer,
)
from ayla_cli.mcp.tools import (
    SECRET_KEYS,
    TOOL_EXEC,
    TOOL_READ,
    TOOLS,
    ToolError,
    ToolService,
    sanitize_secrets,
)
from ayla_cli.media.images import ImageAttacher
from ayla_cli.models import CommandResult, MediaRef, Page, StatusBar


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------
def make_png(size=(64, 48), color=(200, 30, 60)) -> bytes:
    image = Image.new("RGB", size, color)
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


def make_page(with_image=True, *, rev=3, media_count=1) -> Page:
    media = []
    if with_image:
        for i in range(media_count):
            media.append(
                MediaRef(
                    ref=f"m{i + 1}",
                    kind="image",
                    media_id=f"mid-{i + 1}",
                    status="ready",
                    marker=f"[[image:m{i + 1}]]",
                )
            )
    return Page(
        rev=rev,
        route="/chat/c1",
        title="私信 · 小鹿",
        text="=== screen 3 | 14:22:03 | /chat/c1 ===\n小鹿: 看这个 [[image:m1]]",
        media=media,
        status=StatusBar(
            private_unread=3,
            group_unread=17,
            mention_unread=2,
            post_unread=5,
            requests=4,
            connection="online",
            clock="14:22:03",
        ),
        actions=["/text <内容>", "/b 返回"],
        loading=False,
    )


class FakeClient:
    def __init__(self, *, fail=False):
        self.fail = fail
        self.calls = []

    def sign_media(self, media_id, variant="thumb"):
        self.calls.append((media_id, variant))
        if self.fail:
            raise MediaError("MEDIA_ERROR: sign failed")
        return f"https://media.example/{media_id}/{variant}"


class FakeRuntime:
    """Duck-typed Runtime: execute/read only."""

    def __init__(self, *, page=None, result=None, exc=None, read_page=None):
        self.page = page or make_page()
        self.result = result
        self.exc = exc
        self.read_page = read_page if read_page is not None else self.page
        self.exec_calls = []
        self.read_calls = 0
        self.closed = False

    def execute(self, command, timeout=15):
        self.exec_calls.append((command, timeout))
        if self.exc is not None:
            raise self.exc
        if self.result is not None:
            return self.result
        return CommandResult(ok=True, command=command, page=self.page)

    def read(self):
        self.read_calls += 1
        return self.read_page

    def close(self):
        self.closed = True


def fake_fetch(url):
    return make_png()


def build_service(runtime, *, fail_images=False, dedupe=False, max_images=None):
    client = FakeClient(fail=fail_images)
    attacher = ImageAttacher(
        client,
        fetch_bytes=fake_fetch,
        dedupe=dedupe,
        max_images=max_images,
    )
    return ToolService(runtime, render_page=lambda page: page.text, images=attacher)


# ---------------------------------------------------------------------------
# tools/list
# ---------------------------------------------------------------------------
def test_tools_list_is_exactly_two():
    service = build_service(FakeRuntime())
    result = service.list_tools()
    names = [tool["name"] for tool in result["tools"]]
    assert names == [TOOL_EXEC, TOOL_READ]
    assert len(result["tools"]) == 2
    assert len(TOOLS) == 2

    exec_tool = result["tools"][0]
    assert exec_tool["inputSchema"]["required"] == ["command"]
    assert exec_tool["inputSchema"]["properties"]["timeout_ms"]["maximum"] == 60000

    read_tool = result["tools"][1]
    assert read_tool["inputSchema"]["properties"] == {}
    assert read_tool["inputSchema"]["additionalProperties"] is False


# ---------------------------------------------------------------------------
# ayla_exec
# ---------------------------------------------------------------------------
def test_exec_returns_text_and_structured_page():
    runtime = FakeRuntime()
    service = build_service(runtime)

    result = service.call(TOOL_EXEC, {"command": "/text hi", "timeout_ms": 15000})

    assert result["content"][0]["type"] == "text"
    assert "screen 3" in result["content"][0]["text"]

    structured = result["structuredContent"]
    assert structured["ok"] is True
    assert structured["pending"] is False
    assert structured["rev"] == 3
    assert structured["route"] == "/chat/c1"
    assert structured["page"]["title"] == "私信 · 小鹿"
    assert structured["page"]["status"]["private_unread"] == 3
    assert structured["page"]["actions"] == ["/text <内容>", "/b 返回"]
    assert structured["error"] is None
    # runtime received the command and a timeout in seconds
    assert runtime.exec_calls == [("/text hi", 15.0)]


def test_text_block_contains_no_base64():
    runtime = FakeRuntime()
    service = build_service(runtime)
    result = service.call(TOOL_EXEC, {"command": "/r"})

    text = result["content"][0]["text"]
    image_blocks = [block for block in result["content"] if block["type"] == "image"]
    assert len(image_blocks) == 1
    b64 = image_blocks[0]["data"]

    assert "data:image" not in text
    assert b64 not in text
    assert b64 not in result["structuredContent"]["page"]["text"]
    # structured content must not carry the base64 either
    assert b64 not in json.dumps(result["structuredContent"], ensure_ascii=False)


def test_image_block_is_jpeg_and_within_limits():
    runtime = FakeRuntime()
    service = build_service(runtime)
    result = service.call(TOOL_EXEC, {"command": "/r"})

    image_blocks = [block for block in result["content"] if block["type"] == "image"]
    assert len(image_blocks) == 1
    block = image_blocks[0]
    assert block["mimeType"] == "image/jpeg"
    raw = base64.b64decode(block["data"])
    assert len(raw) > 0
    image = Image.open(io.BytesIO(raw))
    assert image.format == "JPEG"
    assert max(image.size) <= 1024

    media = result["structuredContent"]["media"]
    assert media[0]["ref"] == "m1"
    assert media[0]["media_id"] == "mid-1"
    assert media[0]["attachment"] == 0
    assert media[0]["bytes"] > 0


# ---------------------------------------------------------------------------
# ayla_read
# ---------------------------------------------------------------------------
def test_read_does_not_execute_and_keeps_rev():
    runtime = FakeRuntime()
    service = build_service(runtime)

    result = service.call(TOOL_READ, {})

    assert runtime.exec_calls == []
    assert runtime.read_calls == 1
    structured = result["structuredContent"]
    assert structured["ok"] is True
    assert structured["rev"] == 3
    assert structured["pending"] is False


def test_read_ignores_extra_arguments():
    runtime = FakeRuntime()
    service = build_service(runtime)
    result = service.call(TOOL_READ, {"unexpected": True})
    assert result["structuredContent"]["ok"] is True
    assert runtime.exec_calls == []


# ---------------------------------------------------------------------------
# errors
# ---------------------------------------------------------------------------
def test_business_error_shape_preserves_page():
    runtime = FakeRuntime(exc=CommandError("NOT_FOUND: 目标不存在"))
    service = build_service(runtime)

    result = service.call(TOOL_EXEC, {"command": "/open 99"})

    structured = result["structuredContent"]
    assert structured["ok"] is False
    assert structured["pending"] is False
    assert structured["error"] == {"code": "NOT_FOUND", "message": "目标不存在"}
    assert structured["page"] is not None
    assert structured["rev"] == 3
    assert result.get("isError") is not True


def test_api_error_maps_to_api_error_code():
    runtime = FakeRuntime(exc=ApiError(500, "boom"))
    service = build_service(runtime)
    result = service.call(TOOL_EXEC, {"command": "/r"})
    assert result["structuredContent"]["error"]["code"] == "API_ERROR"


def test_timeout_result_is_pending():
    page = make_page(with_image=False)
    runtime = FakeRuntime(
        result=CommandResult(ok=False, command="/wait", page=page, error="TIMEOUT: page not stable")
    )
    service = build_service(runtime)

    result = service.call(TOOL_EXEC, {"command": "/wait", "timeout_ms": 100})

    structured = result["structuredContent"]
    assert structured["pending"] is True
    assert structured["ok"] is False
    assert structured["error"]["code"] == "TIMEOUT"
    assert structured["rev"] == page.rev


def test_exec_rejects_bad_arguments():
    service = build_service(FakeRuntime())
    with pytest.raises(ToolError):
        service.call(TOOL_EXEC, {})
    with pytest.raises(ToolError):
        service.call(TOOL_EXEC, {"command": "  "})
    with pytest.raises(ToolError):
        service.call(TOOL_EXEC, {"command": "/r", "timeout_ms": 5})
    with pytest.raises(ToolError):
        service.call("ayla_nope", {})


# ---------------------------------------------------------------------------
# image fallbacks / limits / dedupe
# ---------------------------------------------------------------------------
def test_image_failure_returns_no_block_and_keeps_text():
    runtime = FakeRuntime()
    service = build_service(runtime, fail_images=True)

    result = service.call(TOOL_EXEC, {"command": "/r"})

    assert [block["type"] for block in result["content"]] == ["text"]
    structured = result["structuredContent"]
    assert structured["ok"] is True  # tool itself succeeded
    # media metadata is still present, just no attachment
    assert structured["media"][0]["ref"] == "m1"
    assert "attachment" not in structured["media"][0]
    assert "[[image:m1]]" in structured["page"]["text"]
    assert "加载失败" in result["content"][0]["text"]


def test_image_failure_placeholder_names_reason_and_retry():
    runtime = FakeRuntime()
    service = build_service(runtime, fail_images=True)

    result = service.call(TOOL_EXEC, {"command": "/r"})

    text = result["content"][0]["text"]
    assert "[图片 m1 · 加载失败：" in text
    assert "可重试" in text
    # structuredContent carries the same reason for programmatic callers
    entry = result["structuredContent"]["media"][0]
    assert entry["ref"] == "m1"
    assert "error" in entry
    # The ref label is not duplicated inside the structured reason.
    assert "加载失败" not in entry["error"]
    assert "MEDIA_ERROR: sign failed" in entry["error"]
    assert "可重试" in entry["error"]


def test_media_limit_caps_attachments():
    runtime = FakeRuntime(page=make_page(media_count=6))
    service = build_service(runtime, max_images=4)

    result = service.call(TOOL_EXEC, {"command": "/r"})

    image_blocks = [block for block in result["content"] if block["type"] == "image"]
    assert len(image_blocks) == 4
    media = result["structuredContent"]["media"]
    assert len(media) == 6
    attached = [m for m in media if "attachment" in m]
    assert len(attached) == 4


def test_dedupe_same_media_across_reads():
    runtime = FakeRuntime()
    service = build_service(runtime, dedupe=True)

    first = service.call(TOOL_EXEC, {"command": "/r"})
    second = service.call(TOOL_READ, {})

    first_images = [b for b in first["content"] if b["type"] == "image"]
    second_images = [b for b in second["content"] if b["type"] == "image"]
    assert len(first_images) == 1
    assert second_images == []
    assert second["structuredContent"]["media"][0]["ref"] == "m1"


def test_duplicate_media_ref_on_same_page_reuses_block():
    page = make_page(media_count=0)
    page.media = [
        MediaRef(ref="m1", kind="image", media_id="same", status="ready"),
        MediaRef(ref="m2", kind="image", media_id="same", status="ready"),
    ]
    runtime = FakeRuntime(page=page)
    service = build_service(runtime)

    result = service.call(TOOL_EXEC, {"command": "/r"})
    image_blocks = [b for b in result["content"] if b["type"] == "image"]
    assert len(image_blocks) == 1
    media = result["structuredContent"]["media"]
    assert media[0]["attachment"] == 0
    assert media[1]["attachment"] == 0


def test_expired_media_is_not_attached():
    page = make_page(media_count=0)
    page.media = [
        MediaRef(ref="m1", kind="image", media_id="gone", status="expired"),
    ]
    runtime = FakeRuntime(page=page)
    service = build_service(runtime)

    result = service.call(TOOL_EXEC, {"command": "/r"})
    assert [b["type"] for b in result["content"]] == ["text"]
    assert result["structuredContent"]["media"][0]["status"] == "expired"
    assert "已过期" in result["content"][0]["text"]


# ---------------------------------------------------------------------------
# secret redaction (defense in depth)
# ---------------------------------------------------------------------------
def all_dict_keys(value):
    if isinstance(value, dict):
        for key, item in value.items():
            yield key
            yield from all_dict_keys(item)
    elif isinstance(value, (list, tuple)):
        for item in value:
            yield from all_dict_keys(item)


def test_page_data_secret_keys_removed_but_text_untouched():
    page = make_page(with_image=False)
    page.text = "stream_key=sk-live-123 消息正文 token=legacy"
    page.data = {
        "conv_id": "g1",
        "stream_key": "sk-live-123",
        "rtmp_url": "rtmp://secret/live",
        "token": "bearer-abc",
        "nested": {
            "rtmp": "rtmp://nested",
            "stream_url": "https://stream.example/x",
            "livekit_token": "lk-token",
            "safe": 1,
        },
        "items": [{"stream_key": "inner"}, {"safe": 2}],
    }
    runtime = FakeRuntime(page=page)
    service = build_service(runtime)

    result = service.call(TOOL_EXEC, {"command": "/r"})
    structured = result["structuredContent"]
    data = structured["page"]["data"]

    assert data == {
        "conv_id": "g1",
        "nested": {"safe": 1},
        "items": [{}, {"safe": 2}],
    }
    assert set(all_dict_keys(structured)).isdisjoint(SECRET_KEYS)

    # Page content is not altered: the text block still has the original text.
    assert result["content"][0]["text"] == page.text
    assert "stream_key=sk-live-123" in result["content"][0]["text"]


def test_media_descriptor_secret_keys_removed():
    page = make_page(with_image=True)
    page.media[0].descriptor = {
        "thumb": "https://media.example/thumb.jpg",
        "width": 64,
        "rtmp_url": "rtmp://secret/live",
        "stream_key": "sk-live-123",
        "nested": {"token": "abc", "keep": True},
    }
    runtime = FakeRuntime(page=page)
    service = build_service(runtime)

    result = service.call(TOOL_EXEC, {"command": "/r"})
    media = result["structuredContent"]["page"]["media"][0]
    assert media["descriptor"] == {
        "thumb": "https://media.example/thumb.jpg",
        "width": 64,
        "nested": {"keep": True},
    }
    assert set(all_dict_keys(result["structuredContent"])).isdisjoint(SECRET_KEYS)


def test_sanitize_secrets_is_recursive_and_pure():
    original = {
        "token": "x",
        "keep": {"stream_key": "y", "ok": 1},
        "list": [{"rtmp": "z"}, {"safe": 2}],
    }
    cleaned = sanitize_secrets(original)
    assert cleaned == {"keep": {"ok": 1}, "list": [{}, {"safe": 2}]}
    # input object is not mutated
    assert original["token"] == "x"
    assert original["keep"]["stream_key"] == "y"


# ---------------------------------------------------------------------------
# server protocol
# ---------------------------------------------------------------------------
def make_server(runtime=None):
    service = build_service(runtime or FakeRuntime())
    return McpServer(service)


def test_initialize_response():
    server = make_server()
    response = server.handle_message(
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {
                "protocolVersion": "2024-11-05",
                "capabilities": {},
                "clientInfo": {"name": "test", "version": "0"},
            },
        }
    )
    result = response["result"]
    assert result["protocolVersion"] == "2024-11-05"
    assert result["serverInfo"]["name"] == "ayla-mcp"
    assert "tools" in result["capabilities"]


def test_initialize_echoes_unknown_client_version():
    server = make_server()
    response = server.handle_message(
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2099-01-01"}}
    )
    assert response["result"]["protocolVersion"] == "2099-01-01"


def test_notifications_initialized_has_no_response():
    server = make_server()
    assert server.handle_message({"jsonrpc": "2.0", "method": "notifications/initialized"}) is None
    assert server.handle_message({"jsonrpc": "2.0", "method": "notifications/cancelled", "params": {}}) is None


def test_ping():
    server = make_server()
    response = server.handle_message({"jsonrpc": "2.0", "id": 9, "method": "ping"})
    assert response == {"jsonrpc": "2.0", "id": 9, "result": {}}


def test_unknown_method_returns_method_not_found():
    server = make_server()
    response = server.handle_message({"jsonrpc": "2.0", "id": 2, "method": "tools/nope"})
    assert response["error"]["code"] == METHOD_NOT_FOUND


def test_unknown_tool_returns_invalid_params():
    server = make_server()
    response = server.handle_message(
        {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "nope"}}
    )
    assert response["error"]["code"] == INVALID_PARAMS


def test_stdio_end_to_end_stdout_is_protocol_only():
    runtime = FakeRuntime()
    server = make_server(runtime)

    lines = [
        json.dumps(
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {"protocolVersion": "2024-11-05", "capabilities": {}},
            }
        ),
        json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}),
        json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/list"}),
        json.dumps(
            {
                "jsonrpc": "2.0",
                "id": 3,
                "method": "tools/call",
                "params": {"name": "ayla_exec", "arguments": {"command": "/r"}},
            }
        ),
        json.dumps({"jsonrpc": "2.0", "id": 4, "method": "ping"}),
        json.dumps({"jsonrpc": "2.0", "id": 5, "method": "tools/call", "params": {"name": "nope"}}),
        "this is not json",
    ]
    stdin = io.StringIO("\n".join(lines) + "\n")
    stdout = io.StringIO()

    McpServer(server.tools, stdin=stdin, stdout=stdout).serve_forever()

    raw_output = stdout.getvalue()
    assert raw_output.strip()
    responses = [json.loads(line) for line in raw_output.splitlines()]
    # every stdout line must be a JSON-RPC message
    for response in responses:
        assert response["jsonrpc"] == "2.0"

    ids = [response["id"] for response in responses]
    assert ids == [1, 2, 3, 4, 5, None]

    exec_result = responses[2]["result"]
    assert exec_result["content"][0]["type"] == "text"
    assert any(block["type"] == "image" for block in exec_result["content"])
    assert exec_result["structuredContent"]["ok"] is True

    assert responses[-1]["error"]["code"] == PARSE_ERROR
    assert responses[4]["error"]["code"] == INVALID_PARAMS


def test_main_accepts_injected_runtime():
    from ayla_cli.mcp.server import main, serve_stdio

    runtime = FakeRuntime()
    stdin = io.StringIO(
        json.dumps(
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {"protocolVersion": "2024-11-05", "capabilities": {}},
            }
        )
        + "\n"
    )
    stdout = io.StringIO()

    code = main(runtime=runtime, stdin=stdin, stdout=stdout)

    assert code == 0
    assert runtime.closed is True
    response = json.loads(stdout.getvalue().strip())
    assert response["result"]["serverInfo"]["name"] == "ayla-mcp"
    assert callable(serve_stdio)


def test_media_images_importable_without_runtime():
    # media/images.py must not require a running runtime on import
    from ayla_cli.media.images import ImageAttacher as Imported

    assert Imported is ImageAttacher
def test_already_delivered_image_is_labelled_in_text() -> None:
    from ayla_cli.mcp.tools import with_image_placeholders

    page = Page(
        rev=1,
        route="/chat/c1",
        title="聊天",
        text="看 [[image:m1]]",
        media=[MediaRef(ref="m1", kind="image", media_id="mid-1", status="ready", marker="[[image:m1]]")],
    )
    page.text = page.text.replace("[[image:m1]]", "[图片 m1]")
    rendered = with_image_placeholders(page.text, page, set(), {"m1": "already delivered"})
    assert rendered == "看 [图片 m1 · 已发送过]"

def test_default_service_attaches_image_on_every_read():
    class DownloadingSigner:
        def sign_media(self, media_id, variant="thumb"):
            return f"https://media.example/{media_id}/{variant}"

        def download_media(self, media_id, variant="thumb"):
            return make_png()

    service = ToolService(
        FakeRuntime(),
        render_page=lambda page: page.text,
        image_signer=DownloadingSigner(),
    )

    first = service.call(TOOL_EXEC, {"command": "/r"})
    second = service.call(TOOL_READ, {})

    assert any(block["type"] == "image" for block in first["content"])
    assert any(block["type"] == "image" for block in second["content"])
