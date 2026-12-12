"""Phase 1 API client tests (httpx.MockTransport, no backend required)."""
from __future__ import annotations

import base64
import json
import os
import stat
from pathlib import Path

import httpx
import pytest

from ayla_cli.api.auth import SessionStore, _jwt_exp
from ayla_cli.api.client import AylaClient
from ayla_cli.api.ws import (
    ChatWsClient,
    PresenceWsClient,
    WsClient,
    ws_url,
)
from ayla_cli.errors import ApiError, AuthError, MediaError


def make_client(tmp_path: Path, handler) -> AylaClient:
    return AylaClient(
        base_url="http://api.test",
        token_path=tmp_path / "session.json",
        transport=httpx.MockTransport(handler),
    )


def seed_session(tmp_path: Path, access="a1", refresh="r1", user=None) -> Path:
    path = tmp_path / "session.json"
    SessionStore(path).save({"access": access, "refresh": refresh, "user": user or {"id": "1"}})
    return path


def body_json(request: httpx.Request):
    raw = request.content or b""
    if not raw:
        return None
    try:
        return json.loads(raw.decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        return None


def make_jwt(exp: float) -> str:
    def enc(data):
        return base64.urlsafe_b64encode(json.dumps(data).encode()).rstrip(b"=").decode()

    return f"{enc({'alg': 'none'})}.{enc({'exp': exp, 'user_id': '1'})}.sig"


# ---------------------------------------------------------------------------
# Login / session / token permissions
# ---------------------------------------------------------------------------
def test_login_saves_session_and_user(tmp_path):
    seen = []

    def handler(request: httpx.Request):
        seen.append(request)
        if request.url.path == "/api/v1/auth/login/":
            assert body_json(request) == {"username": "u", "password": "p"}
            return httpx.Response(200, json={"access": "a1", "refresh": "r1"})
        if request.url.path == "/api/v1/me/":
            assert request.headers.get("authorization") == "Bearer a1"
            return httpx.Response(200, json={"id": "1", "username": "u", "nickname": "N"})
        return httpx.Response(404, json={"detail": "unexpected"})

    with make_client(tmp_path, handler) as client:
        result = client.login("u", "p")
        assert result["access"] == "a1"
        assert client.current_user()["username"] == "u"
        assert client.is_authenticated

    path = tmp_path / "session.json"
    assert path.exists()
    stored = json.loads(path.read_text(encoding="utf-8"))
    assert stored["access"] == "a1"
    assert stored["refresh"] == "r1"
    assert stored["user"]["username"] == "u"
    assert SessionStore.is_private(path)
    if os.name == "posix":
        assert stat.S_IMODE(path.stat().st_mode) == 0o600


def test_session_file_permissions_request_0600(monkeypatch, tmp_path):
    recorded = []
    real_chmod = os.chmod

    def fake_chmod(path, mode):
        recorded.append(int(mode))
        return real_chmod(path, mode)

    monkeypatch.setattr(os, "chmod", fake_chmod)
    path = tmp_path / "session.json"
    SessionStore(path).save({"access": "a", "refresh": "r", "user": {}})
    assert 0o600 in recorded
    assert SessionStore.is_private(path)


def test_login_failure_does_not_write_session(tmp_path):
    def handler(request: httpx.Request):
        assert request.url.path == "/api/v1/auth/login/"
        return httpx.Response(401, json={"detail": "账号或密码错误"})

    with make_client(tmp_path, handler) as client:
        with pytest.raises(AuthError) as exc:
            client.login("u", "wrong")
        assert "账号或密码错误" in str(exc.value)
    assert not (tmp_path / "session.json").exists()


def test_401_refreshes_once_and_replays(tmp_path):
    seed_session(tmp_path, access="old", refresh="r-old")
    state = {"conv_calls": 0, "refresh_calls": 0}
    seen_auth = []

    def handler(request: httpx.Request):
        seen_auth.append(request.headers.get("authorization"))
        if request.url.path == "/api/v1/auth/refresh/":
            state["refresh_calls"] += 1
            assert body_json(request) == {"refresh": "r-old"}
            return httpx.Response(200, json={"access": "new", "refresh": "r-new"})
        if request.url.path == "/api/v1/chat/conversations/":
            state["conv_calls"] += 1
            if state["conv_calls"] == 1:
                return httpx.Response(401, json={"detail": "token expired"})
            assert request.headers.get("authorization") == "Bearer new"
            return httpx.Response(200, json=[{"id": "c1", "type": "group"}])
        return httpx.Response(404, json={"detail": "unexpected"})

    with make_client(tmp_path, handler) as client:
        result = client.list_conversations("group")
        assert result == [{"id": "c1", "type": "group"}]

    assert state["refresh_calls"] == 1
    assert state["conv_calls"] == 2
    assert seen_auth[0] == "Bearer old"
    stored = json.loads((tmp_path / "session.json").read_text(encoding="utf-8"))
    assert stored["access"] == "new"
    assert stored["refresh"] == "r-new"


def test_401_without_refresh_raises_auth_error_and_clears(tmp_path):
    seed_session(tmp_path, access="only-access", refresh=None)

    def handler(request: httpx.Request):
        return httpx.Response(401, json={"detail": "未登录"})

    with make_client(tmp_path, handler) as client:
        with pytest.raises(AuthError):
            client.list_conversations()
        assert not client.is_authenticated
    assert not (tmp_path / "session.json").exists()


def test_refresh_failure_raises_auth_error(tmp_path):
    seed_session(tmp_path, access="old", refresh="bad-refresh")

    def handler(request: httpx.Request):
        if request.url.path == "/api/v1/auth/refresh/":
            return httpx.Response(401, json={"detail": "refresh 过期"})
        return httpx.Response(401, json={"detail": "token expired"})

    with make_client(tmp_path, handler) as client:
        with pytest.raises(AuthError) as exc:
            client.list_conversations()
        assert "refresh 过期" in str(exc.value)
        assert not (tmp_path / "session.json").exists()


def test_refresh_if_needed_refreshes_expiring_token(tmp_path):
    seed_session(tmp_path, access=make_jwt(100), refresh="r1")
    calls = {"refresh": 0}

    def handler(request: httpx.Request):
        if request.url.path == "/api/v1/auth/refresh/":
            calls["refresh"] += 1
            return httpx.Response(200, json={"access": make_jwt(9999999999), "refresh": "r2"})
        return httpx.Response(404, json={"detail": "unexpected"})

    with make_client(tmp_path, handler) as client:
        client.refresh_if_needed()
    assert calls["refresh"] == 1
    assert _jwt_exp(make_jwt(100)) is not None


# ---------------------------------------------------------------------------
# Conversations / messages
# ---------------------------------------------------------------------------
def test_list_and_detail_params(tmp_path):
    seed_session(tmp_path)
    records = []

    def handler(request: httpx.Request):
        records.append(
            (request.method, request.url.path, dict(request.url.params), body_json(request))
        )
        path = request.url.path
        if path == "/api/v1/chat/conversations/":
            return httpx.Response(200, json=[{"id": "g1"}])
        if path == "/api/v1/chat/conversations/g1/":
            return httpx.Response(200, json={"id": "g1", "metadata": True})
        if path == "/api/v1/chat/conversations/g1/messages/":
            return httpx.Response(200, json=[{"id": "m1", "seq": 1}])
        if path == "/api/v1/chat/conversations/g1/subgroups/":
            return httpx.Response(200, json=[{"id": "s1", "name": "默认组"}])
        return httpx.Response(200, json={"detail": "ok"})

    with make_client(tmp_path, handler) as client:
        assert client.list_conversations("group") == [{"id": "g1"}]
        assert client.get_conversation("g1")["metadata"] is True
        assert client.list_messages("g1", before_seq=100, limit=20, subgroup_id=3) == [
            {"id": "m1", "seq": 1}
        ]
        assert client.list_subgroups("g1")[0]["name"] == "默认组"

    assert records[0][1] == "/api/v1/chat/conversations/"
    assert records[0][2] == {"type": "group"}
    assert records[1][2] == {"metadata": "1"}
    assert records[2][2] == {"limit": "20", "before_seq": "100", "subgroup_id": "3"}


def test_send_message_payloads(tmp_path):
    seed_session(tmp_path)
    payloads = []

    def handler(request: httpx.Request):
        payloads.append((request.url.path, body_json(request)))
        return httpx.Response(201, json={"id": "m1", "seq": 2})

    with make_client(tmp_path, handler) as client:
        client.send_text("c1", "你好", reply_to=7, idempotency_key="k1")
        client.send_mixed("c1", text="看图", media_ids=["m1", "m2"], subgroup_id=5)
        client.send_poke("c1", "42")
        client.send_message("c1", {"type": "text", "text": "别名"})

    assert payloads[0][0] == "/api/v1/chat/conversations/c1/messages/"
    assert payloads[0][1] == {
        "type": "text",
        "content": "你好",
        "reply_to": 7,
        "idempotency_key": "k1",
    }
    assert payloads[1][1] == {
        "type": "mixed",
        "segments": [
            {"type": "text", "text": "看图"},
            {"type": "image", "media_id": "m1"},
            {"type": "image", "media_id": "m2"},
        ],
        "subgroup_id": 5,
    }
    assert payloads[2][1] == {"type": "poke", "content": "42"}
    assert payloads[3][1] == {"type": "text", "content": "别名"}


def test_mark_read_recall_pin_hide(tmp_path):
    seed_session(tmp_path)
    records = []

    def handler(request: httpx.Request):
        records.append((request.method, request.url.path, body_json(request)))
        return httpx.Response(200, json={"detail": "ok"})

    with make_client(tmp_path, handler) as client:
        client.mark_read("c1", "m1", exact=True)
        client.recall_message("c1", "m1")
        client.pin_conversation("c1", True)
        client.hide_conversation("c1")

    assert records[0] == (
        "POST",
        "/api/v1/chat/conversations/c1/messages/m1/read/",
        {"exact": True},
    )
    assert records[1] == (
        "POST",
        "/api/v1/chat/conversations/c1/messages/m1/recall/",
        None,
    )
    assert records[2] == (
        "POST",
        "/api/v1/chat/conversations/c1/pin/",
        {"pinned": True},
    )
    assert records[3] == (
        "POST",
        "/api/v1/chat/conversations/c1/hide/",
        None,
    )


def test_badges_and_error_parsing(tmp_path):
    seed_session(tmp_path)

    def handler(request: httpx.Request):
        if request.url.path == "/api/v1/me/badges/":
            return httpx.Response(
                200,
                json={"private_unread": 1, "group_unread": 2, "mention_unread": 0},
            )
        if request.url.path.endswith("/messages/"):
            return httpx.Response(400, json={"segments": ["至少需要一个媒体段"]})
        return httpx.Response(404, json={"detail": "not found"})

    with make_client(tmp_path, handler) as client:
        assert client.get_badges()["group_unread"] == 2
        with pytest.raises(ApiError) as exc:
            client.send_mixed("c1", segments=[{"type": "text", "text": "x"}])
        assert exc.value.status == 400
        assert "segments" in str(exc.value)
        assert "至少需要一个媒体段" in str(exc.value)


# ---------------------------------------------------------------------------
# Media
# ---------------------------------------------------------------------------
def test_sign_media_variants(tmp_path):
    seed_session(tmp_path)
    bodies = []

    def handler(request: httpx.Request):
        bodies.append(body_json(request))
        assert request.url.path == "/api/v1/media/m1:sign"
        return httpx.Response(200, json={"url": "https://signed.example/x", "expires_at": 1})

    with make_client(tmp_path, handler) as client:
        assert client.sign_media("m1") == "https://signed.example/x"
        assert client.sign_media("m1", "thumb") == "https://signed.example/x"
        assert client.sign_media("m1", "original") == "https://signed.example/x"

    assert bodies == [{"variant": "thumb"}, {"variant": "thumb"}, None]


def test_sign_media_returns_string_and_rejects_missing_url(tmp_path):
    seed_session(tmp_path)

    def handler(request: httpx.Request):
        return httpx.Response(200, json={})

    with make_client(tmp_path, handler) as client:
        with pytest.raises(MediaError):
            client.sign_media("m1", "thumb")


def test_upload_image_three_steps(tmp_path):
    seed_session(tmp_path)
    png = b"\x89PNG\r\n\x1a\n" + b"fake-png-body"
    steps = []

    def handler(request: httpx.Request):
        steps.append((request.method, str(request.url), body_json(request), request.headers.get("authorization")))
        if request.method == "POST" and request.url.path == "/api/v1/media/uploads":
            body = body_json(request)
            assert body["kind"] == "image"
            assert body["expected_size"] == len(png)
            assert body["mime_type"] == "image/png"
            return httpx.Response(
                201,
                json={
                    "upload_id": "u1",
                    "kind": "image",
                    "presigned_url": "http://storage.test/tmp/u1",
                },
            )
        if request.method == "PUT" and str(request.url) == "http://storage.test/tmp/u1":
            assert request.content == png
            assert request.headers.get("content-type") == "image/png"
            return httpx.Response(200, json={"detail": "ok"})
        if request.method == "POST" and request.url.path == "/api/v1/media/uploads/u1:complete":
            return httpx.Response(
                201,
                json={
                    "media_id": "m1",
                    "descriptor": {"media_id": "m1", "kind": "image", "status": "ready"},
                },
            )
        return httpx.Response(404, json={"detail": "unexpected"})

    with make_client(tmp_path, handler) as client:
        result = client.upload_image(png, filename="a.png")
    assert result["media_id"] == "m1"
    assert result["descriptor"]["status"] == "ready"
    assert [step[0] for step in steps] == ["POST", "PUT", "POST"]
    # Presigned PUT must not carry a Bearer token.
    assert steps[1][3] is None


def test_upload_image_falls_back_to_direct_backend(tmp_path, monkeypatch):
    seed_session(tmp_path)
    png = b"\x89PNG\r\n\x1a\n" + b"fallback"
    paths = []

    def handler(request: httpx.Request):
        paths.append((request.method, request.url.path))
        if request.method == "POST" and request.url.path == "/api/v1/media/uploads":
            return httpx.Response(
                201,
                json={"upload_id": "u-fb", "presigned_url": "http://127.0.0.1:9000/tmp/u-fb"},
            )
        if request.method == "PUT" and request.url.path == "/api/v1/media/uploads/u-fb":
            assert request.content == png
            return httpx.Response(200, json={"detail": "ok"})
        if request.method == "POST" and request.url.path == "/api/v1/media/uploads/u-fb:complete":
            return httpx.Response(201, json={"media_id": "m-fb", "descriptor": {"media_id": "m-fb"}})
        return httpx.Response(404, json={"detail": "unexpected"})

    with make_client(tmp_path, handler) as client:
        monkeypatch.setattr(client._http, "put", lambda *a, **k: (_ for _ in ()).throw(OSError("storage unreachable")))
        result = client.upload_image(png, filename="a.png")
    assert result["media_id"] == "m-fb"
    assert ("PUT", "/api/v1/media/uploads/u-fb") in paths


def test_upload_image_rejects_non_image(tmp_path):
    seed_session(tmp_path)

    def handler(request: httpx.Request):
        return httpx.Response(500, json={"detail": "should not be called"})

    with make_client(tmp_path, handler) as client:
        with pytest.raises(MediaError):
            client.upload_image(b"not an image", filename="a.txt")


# ---------------------------------------------------------------------------
# Media download
# ---------------------------------------------------------------------------
def test_download_media_uses_authenticated_backend_route(tmp_path):
    seed_session(tmp_path)
    jpeg = b"\xff\xd8\xff" + b"thumbnail-bytes"
    seen = []

    def handler(request: httpx.Request):
        seen.append((request.method, request.url.path, request.headers.get("authorization")))
        if request.method == "GET" and request.url.path == "/api/v1/media/m1/thumbnail":
            return httpx.Response(200, content=jpeg, headers={"content-type": "image/jpeg"})
        return httpx.Response(500, json={"detail": f"unexpected {request.url}"})

    with make_client(tmp_path, handler) as client:
        assert client.download_media("m1", variant="thumb") == jpeg

    assert seen == [("GET", "/api/v1/media/m1/thumbnail", "Bearer a1")]


def test_download_media_falls_back_from_thumbnail_to_content(tmp_path):
    seed_session(tmp_path)
    png = b"\x89PNG\r\n\x1a\n" + b"original-bytes"
    paths = []

    def handler(request: httpx.Request):
        paths.append(request.url.path)
        if request.url.path == "/api/v1/media/m1/thumbnail":
            return httpx.Response(404, json={"detail": "no thumbnail"})
        if request.url.path == "/api/v1/media/m1/content":
            return httpx.Response(200, content=png, headers={"content-type": "image/png"})
        return httpx.Response(500, json={"detail": "unexpected"})

    with make_client(tmp_path, handler) as client:
        assert client.download_media("m1", variant="thumb") == png

    assert paths == ["/api/v1/media/m1/thumbnail", "/api/v1/media/m1/content"]


def test_download_media_original_variant_skips_thumbnail(tmp_path):
    seed_session(tmp_path)
    png = b"\x89PNG\r\n\x1a\n" + b"only-original"
    paths = []

    def handler(request: httpx.Request):
        paths.append(request.url.path)
        if request.url.path == "/api/v1/media/m1/content":
            return httpx.Response(200, content=png)
        return httpx.Response(404, json={"detail": "no thumbnail route"})

    with make_client(tmp_path, handler) as client:
        assert client.download_media("m1", variant="original") == png

    assert paths == ["/api/v1/media/m1/content"]


def test_download_media_falls_back_to_presigned_url(tmp_path):
    seed_session(tmp_path)
    png = b"\x89PNG\r\n\x1a\n" + b"storage-bytes"
    seen = []

    def handler(request: httpx.Request):
        seen.append((request.url.host, request.url.path, request.headers.get("authorization")))
        if request.url.path == "/api/v1/media/m1/thumbnail":
            return httpx.Response(404, json={"detail": "route missing"})
        if request.url.path == "/api/v1/media/m1/content":
            return httpx.Response(404, json={"detail": "route missing"})
        if request.url.path == "/api/v1/media/m1:sign":
            return httpx.Response(200, json={"url": "http://storage.test/bucket/thumb.png"})
        if request.url.host == "storage.test" and request.url.path == "/bucket/thumb.png":
            return httpx.Response(200, content=png, headers={"content-type": "image/png"})
        return httpx.Response(500, json={"detail": "unexpected"})

    with make_client(tmp_path, handler) as client:
        assert client.download_media("m1", variant="thumb") == png

    # Object storage requests must not carry the Ayla Bearer token.
    storage_requests = [item for item in seen if item[0] == "storage.test"]
    assert storage_requests == [("storage.test", "/bucket/thumb.png", None)]


def test_download_media_reports_reason_and_retry_without_leaking_url(tmp_path):
    seed_session(tmp_path)

    def handler(request: httpx.Request):
        if request.url.path == "/api/v1/media/m1/thumbnail":
            return httpx.Response(502, json={"detail": "bad gateway"})
        if request.url.path == "/api/v1/media/m1/content":
            return httpx.Response(502, json={"detail": "bad gateway"})
        if request.url.path == "/api/v1/media/m1:sign":
            return httpx.Response(200, json={"url": "http://127.0.0.1:9000/secret-bucket/x"})
        return httpx.Response(502, content=b"")

    with make_client(tmp_path, handler) as client:
        with pytest.raises(MediaError) as exc:
            client.download_media("m1", variant="thumb")

    message = str(exc.value)
    assert "媒体下载失败" in message
    assert "502" in message
    assert "可重试" in message
    assert "r 刷新" in message
    assert "127.0.0.1" not in message
    assert "secret-bucket" not in message


def test_download_media_expired_login_asks_to_relogin(tmp_path):
    seed_session(tmp_path)

    def handler(request: httpx.Request):
        if request.url.path == "/api/v1/media/m1/thumbnail":
            return httpx.Response(401, json={"detail": "token expired"})
        return httpx.Response(500, json={"detail": "unexpected"})

    with make_client(tmp_path, handler) as client:
        with pytest.raises(MediaError) as exc:
            client.download_media("m1", variant="thumb")

    message = str(exc.value)
    assert "401" in message or "登录" in message
    assert "ayla login" in message
    assert "可重试" in message


# ---------------------------------------------------------------------------
# WebSocket helpers
# ---------------------------------------------------------------------------
def test_ws_url_building():
    assert (
        ws_url("http://127.0.0.1:8100", "/ws/chat/", "tok")
        == "ws://127.0.0.1:8100/ws/chat/?token=tok"
    )
    assert (
        ws_url("https://example.test/api/v1", "/ws/presence/", "a b")
        == "wss://example.test/api/v1/ws/presence/?token=a%20b"
    )
    assert (
        ws_url("https://example.test/ayla/", "/ws/chat/", "tok")
        == "wss://example.test/ayla/ws/chat/?token=tok"
    )


def test_ws_dispatch_and_chat_frames():
    events = []
    client = ChatWsClient("http://x", "tok", on_event=events.append, ping_interval=0)
    assert client.url == "ws://x/ws/chat/?token=tok"
    client.handle_message('{"type": "message.new", "data": {"seq": 1}}')
    client.handle_message(b'{"type":"pong"}')
    assert events == [
        {"type": "message.new", "data": {"seq": 1}},
        {"type": "pong"},
    ]

    class FakeConn:
        def __init__(self):
            self.sent = []

        def send(self, raw):
            self.sent.append(json.loads(raw))

        def close(self):
            pass

    fake = FakeConn()
    client._ws = fake  # test-only injection
    assert client.subscribe([1, "2"]) is True
    assert client.resume("c1", 7) is True
    assert client.ping() is True
    assert fake.sent[0] == {"type": "subscribe", "conversation_ids": ["1", "2"]}
    assert fake.sent[1] == {
        "type": "resume",
        "conversation_id": "c1",
        "last_message_seq": 7,
    }
    assert fake.sent[2]["type"] == "ping"


def test_presence_ws_url():
    client = PresenceWsClient("http://x", "tok", ping_interval=0)
    assert client.url == "ws://x/ws/presence/?token=tok"


def test_ws_send_when_disconnected_returns_false():
    client = WsClient("ws://x/ws/chat/", ping_interval=0)
    assert client.send_json({"type": "ping"}) is False
