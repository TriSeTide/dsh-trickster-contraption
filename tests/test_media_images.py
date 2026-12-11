"""Image attachment tests: download -> decode -> JPEG -> base64 block.

Fakes only; no backend, network or real runtime is required.
"""
from __future__ import annotations

import base64
import io

import pytest
from PIL import Image

from ayla_cli.errors import MediaError
from ayla_cli.media.images import ImageAttacher
from ayla_cli.models import MediaRef, Page


def make_png(size=(40, 30), color=(20, 120, 200)) -> bytes:
    image = Image.new("RGB", size, color)
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


def make_page(*, ref="m1", media_id="mid-1") -> Page:
    return Page(
        rev=3,
        route="/posts/10",
        title="帖子",
        text="看这个 [[image:%s]]" % ref,
        media=[
            MediaRef(
                ref=ref,
                kind="image",
                media_id=media_id,
                status="ready",
                marker=f"[[image:{ref}]]",
            )
        ],
    )


class BatchSigner:
    """Signer exposing download_media: variant -> bytes|Exception."""

    def __init__(self, results):
        self.results = dict(results)
        self.download_calls = []
        self.sign_calls = []

    def download_media(self, media_id, variant="thumb"):
        self.download_calls.append((media_id, variant))
        result = self.results[variant]
        if isinstance(result, Exception):
            raise result
        return result


class LegacySigner:
    """Old-style signer without download_media."""

    def __init__(self, urls=None):
        self.urls = dict(urls or {"thumb": "https://signed.example/thumb?sig=SECRET"})
        self.sign_calls = []

    def sign_media(self, media_id, variant="thumb"):
        self.sign_calls.append((media_id, variant))
        return self.urls.get(variant, "")


def test_download_media_path_attaches_thumbnail():
    attacher = ImageAttacher(BatchSigner({"thumb": make_png()}))
    result = attacher.collect(make_page())

    assert result.failed_refs == set()
    assert result.attached_refs == {"m1": 0}
    assert len(result.attachments) == 1
    attachment = result.attachments[0]
    assert attachment.ref == "m1"
    assert attachment.mime_type == "image/jpeg"
    assert attachment.width == 40 and attachment.height == 30
    assert base64.b64decode(attachment.data_b64)[:2] == b"\xff\xd8"


def test_download_media_falls_back_to_original_variant():
    signer = BatchSigner(
        {"thumb": MediaError("缩略图不存在"), "original": make_png(size=(8, 8))}
    )
    result = ImageAttacher(signer).collect(make_page())

    assert signer.download_calls == [("mid-1", "thumb"), ("mid-1", "original")]
    assert result.failed_refs == set()
    assert result.attached_refs == {"m1": 0}


def test_undecodable_thumbnail_falls_back_to_original():
    signer = BatchSigner({"thumb": b"<html>not an image</html>", "original": make_png()})
    result = ImageAttacher(signer).collect(make_page())

    assert result.failed_refs == set()
    assert len(result.attachments) == 1
    assert signer.download_calls == [("mid-1", "thumb"), ("mid-1", "original")]


def test_failure_reason_and_retry_hint_reach_the_result():
    signer = BatchSigner(
        {
            "thumb": MediaError("媒体下载失败：缩略图接口返回 HTTP 502；可重试：r 刷新"),
            "original": MediaError("媒体下载失败：原图接口返回 HTTP 502；可重试：r 刷新"),
        }
    )
    result = ImageAttacher(signer).collect(make_page())

    assert result.failed_refs == {"m1"}
    assert result.attachments == []
    reason = result.errors["m1"]
    # The ref is already shown by the placeholder label; do not prefix it twice.
    assert "图片 m1 加载失败" not in reason
    assert "媒体下载失败" in reason
    assert "502" in reason
    assert "可重试" in reason
    # download_media was available: no fallback to URL signing.
    assert signer.sign_calls == []


def test_legacy_signer_still_works():
    seen = []

    def fetch(url):
        seen.append(url)
        return make_png()

    result = ImageAttacher(LegacySigner(), fetch_bytes=fetch).collect(make_page())

    assert result.attached_refs == {"m1": 0}
    assert seen == ["https://signed.example/thumb?sig=SECRET"]


def test_legacy_fetch_failure_never_echoes_url():
    def fetch(url):
        raise OSError("unreachable")

    result = ImageAttacher(LegacySigner(), fetch_bytes=fetch).collect(make_page())

    assert result.failed_refs == {"m1"}
    reason = result.errors["m1"]
    assert "签名链接不可访问" in reason
    assert "可重试" in reason
    assert "signed.example" not in reason
    assert "SECRET" not in reason


def test_missing_media_id_is_reported_without_download():
    page = make_page()
    page.media[0].media_id = None
    signer = BatchSigner({"thumb": make_png()})

    result = ImageAttacher(signer).collect(page)

    assert result.failed_refs == {"m1"}
    assert signer.download_calls == []


def test_expired_and_non_image_refs_are_skipped():
    page = make_page()
    page.media.append(MediaRef(ref="m2", kind="image", media_id="mid-2", status="expired"))
    page.media.append(MediaRef(ref="v1", kind="video", media_id="vid-1", status="ready"))
    signer = BatchSigner({"thumb": make_png()})

    result = ImageAttacher(signer).collect(page)

    assert set(result.attached_refs) == {"m1"}
    assert signer.download_calls == [("mid-1", "thumb")]
def test_loading_media_with_id_is_still_downloaded():
    page = make_page()
    page.media[0].status = "loading"
    result = ImageAttacher(BatchSigner({"thumb": make_png()})).collect(page)
    assert result.failed_refs == set()
    assert result.attached_refs == {"m1": 0}


def test_expired_media_is_not_downloaded():
    page = make_page()
    page.media[0].status = "expired"
    signer = BatchSigner({"thumb": make_png()})
    result = ImageAttacher(signer).collect(page)
    assert result.attachments == []
    assert signer.download_calls == []

