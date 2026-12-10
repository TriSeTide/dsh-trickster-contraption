"""Media upload/sign helpers for Phase 1.

Three-step upload contract:
    POST /api/v1/media/uploads          -> {upload_id, presigned_url, ...}
    PUT  <presigned_url>                -> raw bytes (no Authorization header)
    POST /api/v1/media/uploads/<id>:complete -> {media_id, descriptor}

Signing:
    POST /api/v1/media/<media_id>:sign
      thumb     -> {"variant": "thumb"}
      original  -> no body (backend defaults to original)

This module never decodes or base64-encodes images; Agent MCP owns that.
Signed URLs are returned to the caller and never logged.
"""
from __future__ import annotations

import mimetypes
import os
from pathlib import Path
from typing import Any, TYPE_CHECKING

from ..errors import ApiError, MediaError

if TYPE_CHECKING:  # pragma: no cover
    import httpx


# Kept in sync with backend apps/media/services.py ALLOWED_MIME["image"].
ALLOWED_IMAGE_MIME = {
    "image/png",
    "image/jpeg",
    "image/jpg",
    "image/pjpeg",
    "image/gif",
    "image/webp",
    "image/avif",
    "image/heic",
    "image/heif",
    "image/heix",
    "image/bmp",
    "image/x-ms-bmp",
    "image/tiff",
    "image/x-icon",
    "image/vnd.microsoft.icon",
    "image/x-win-bitmap",
    "image/svg+xml",
}


def sniff_image_mime(data: bytes) -> str | None:
    """Detect common image MIME types from magic bytes."""
    head = data[:32]
    if head.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if head.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if head.startswith((b"GIF87a", b"GIF89a")):
        return "image/gif"
    if head.startswith(b"RIFF") and head[8:12] == b"WEBP":
        return "image/webp"
    if head.startswith(b"BM"):
        return "image/bmp"
    if head.startswith((b"II*\x00", b"MM\x00*")):
        return "image/tiff"
    if head.startswith(b"\x00\x00\x01\x00"):
        return "image/x-icon"
    if head.startswith(b"\x00\x00\x00") and b"ftyp" in head[4:12]:
        brand = head[8:12]
        if brand in (b"avif", b"avis"):
            return "image/avif"
        if brand in (b"heic", b"heix", b"heim", b"heis"):
            return "image/heic"
    stripped = head.lstrip()
    if stripped.startswith(b"<svg") or (
        stripped.startswith(b"<?xml") and b"<svg" in data[:512]
    ):
        return "image/svg+xml"
    return None


def guess_image_mime(data: bytes, filename: str | None = None) -> str:
    mime = sniff_image_mime(data)
    if mime:
        return mime
    if filename:
        guessed, _ = mimetypes.guess_type(filename)
        if guessed:
            if guessed == "image/jpg":
                return "image/jpeg"
            if guessed in ALLOWED_IMAGE_MIME:
                return guessed
    raise MediaError("不支持的图片格式")


class MediaAPI:
    """Mixin with sign_media / upload_image (host supplies HTTP helpers)."""

    def sign_media(self, media_id: str, variant: str = "thumb") -> str:
        """Return a short-lived signed URL for thumb/original variants."""
        normalized = (variant or "original").strip().lower()
        if normalized in ("", "original", "full"):
            body = None
        elif normalized in ("thumb", "thumbnail"):
            body = {"variant": "thumb"}
        else:
            body = {"variant": normalized}
        try:
            data = self.post(f"/media/{media_id}:sign", json=body)  # type: ignore[attr-defined]
        except MediaError:
            raise
        except ApiError as exc:
            if exc.status == 410:
                raise MediaError("图片已过期") from exc
            raise MediaError(str(exc) or "图片签名失败") from exc
        except Exception as exc:
            # Never echo the media id or any URL in the error text.
            raise MediaError("图片签名失败") from exc
        if not isinstance(data, dict) or not data.get("url"):
            raise MediaError("图片签名失败")
        return str(data["url"])

    def upload_image(
        self,
        source: str | os.PathLike[str] | bytes,
        *,
        mime_type: str | None = None,
        filename: str | None = None,
    ) -> dict[str, Any]:
        """Upload an image and return {media_id, descriptor}."""
        if isinstance(source, (bytes, bytearray)):
            data = bytes(source)
            name = filename
        else:
            path = Path(source)
            try:
                data = path.read_bytes()
            except OSError as exc:
                raise MediaError("无法读取图片文件") from exc
            name = filename or path.name
        if not data:
            raise MediaError("图片文件为空")
        mime = mime_type or guess_image_mime(data, name)
        if mime == "image/jpg":
            mime = "image/jpeg"
        if mime not in ALLOWED_IMAGE_MIME:
            raise MediaError("不支持的图片格式")

        try:
            created = self.post(  # type: ignore[attr-defined]
                "/media/uploads",
                json={
                    "kind": "image",
                    "expected_size": len(data),
                    "mime_type": mime,
                },
            )
        except MediaError:
            raise
        except ApiError as exc:
            raise MediaError(str(exc) or "创建图片上传会话失败") from exc
        except Exception as exc:
            raise MediaError("创建图片上传会话失败") from exc
        if not isinstance(created, dict) or not created.get("upload_id"):
            raise MediaError("创建图片上传会话失败")
        upload_id = str(created["upload_id"])
        presigned = created.get("presigned_url")

        self._put_bytes(presigned, upload_id, data, mime)

        try:
            completed = self.post(  # type: ignore[attr-defined]
                f"/media/uploads/{upload_id}:complete"
            )
        except ApiError as exc:
            raise MediaError(str(exc) or "图片上传完成校验失败") from exc
        except Exception as exc:
            raise MediaError("图片上传完成校验失败") from exc
        if not isinstance(completed, dict) or not completed.get("media_id"):
            raise MediaError("图片上传完成校验失败")
        descriptor = completed.get("descriptor")
        if isinstance(descriptor, dict):
            descriptor.setdefault("media_id", completed["media_id"])
        return completed

    def upload_file(
        self,
        source: str | os.PathLike[str] | bytes,
        *,
        kind: str = "file",
        mime_type: str | None = None,
        filename: str | None = None,
    ) -> dict[str, Any]:
        """Upload a generic file/voice attachment and return its descriptor."""
        if isinstance(source, (bytes, bytearray)):
            data = bytes(source)
            name = filename
        else:
            path = Path(source)
            try:
                data = path.read_bytes()
            except OSError as exc:
                raise MediaError("无法读取文件") from exc
            name = filename or path.name
        if not data:
            raise MediaError("文件为空")
        mime = mime_type or mimetypes.guess_type(name or "")[0] or "application/octet-stream"
        if kind == "image":
            if mime == "image/jpg":
                mime = "image/jpeg"
            if mime not in ALLOWED_IMAGE_MIME:
                raise MediaError("不支持的图片格式")
        try:
            created = self.post(  # type: ignore[attr-defined]
                "/media/uploads",
                json={
                    "kind": str(kind),
                    "expected_size": len(data),
                    "mime_type": mime,
                },
            )
        except MediaError:
            raise
        except ApiError as exc:
            raise MediaError(str(exc) or "创建文件上传会话失败") from exc
        except Exception as exc:
            raise MediaError("创建文件上传会话失败") from exc
        if not isinstance(created, dict) or not created.get("upload_id"):
            raise MediaError("创建文件上传会话失败")
        upload_id = str(created["upload_id"])
        self._put_bytes(created.get("presigned_url"), upload_id, data, mime)
        try:
            completed = self.post(  # type: ignore[attr-defined]
                f"/media/uploads/{upload_id}:complete"
            )
        except ApiError as exc:
            raise MediaError(str(exc) or "文件上传完成校验失败") from exc
        except Exception as exc:
            raise MediaError("文件上传完成校验失败") from exc
        if not isinstance(completed, dict) or not completed.get("media_id"):
            raise MediaError("文件上传完成校验失败")
        descriptor = completed.get("descriptor")
        if isinstance(descriptor, dict):
            descriptor.setdefault("media_id", completed["media_id"])
        return completed

    def upload_voice(
        self,
        source: str | os.PathLike[str] | bytes,
        *,
        mime_type: str | None = None,
        filename: str | None = None,
    ) -> dict[str, Any]:
        return self.upload_file(source, kind="voice", mime_type=mime_type, filename=filename)

    def _put_bytes(
        self,
        presigned: Any,
        upload_id: str,
        data: bytes,
        mime: str,
    ) -> None:
        headers = {"Content-Type": mime}

        def direct_put():
            # Backend also accepts the binary directly; this path works when
            # object storage is not publicly reachable from the CLI host.
            return self._request(  # type: ignore[attr-defined]
                "PUT",
                f"/media/uploads/{upload_id}",
                content=data,
                headers=headers,
            )

        try:
            if isinstance(presigned, str) and presigned:
                url = self._url(presigned) if not presigned.startswith(("http://", "https://")) else presigned  # type: ignore[attr-defined]
                # Presigned object-storage PUT: do NOT attach a Bearer token.
                try:
                    resp = self._http.put(url, content=data, headers=headers)  # type: ignore[attr-defined]
                    status = int(getattr(resp, "status_code", 200))
                except Exception:
                    resp = direct_put()
                    status = int(getattr(resp, "status_code", 200))
                if status >= 400:
                    resp = direct_put()
            else:
                resp = direct_put()
            status = int(getattr(resp, "status_code", 200))
        except ApiError as exc:
            raise MediaError(str(exc) or "图片上传失败") from exc
        except Exception as exc:
            raise MediaError("图片上传失败") from exc
        if status >= 400:
            raise MediaError(f"图片上传失败（HTTP {status}）")