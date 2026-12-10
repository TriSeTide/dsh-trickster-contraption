"""Image attachment pipeline: sign -> download -> resize -> JPEG -> base64.

Phase 1 only needs small thumbnails for the current Page. Nothing here writes to
disk: bytes are decoded in memory and re-encoded to JPEG before being base64
encoded for an MCP image content block.
"""
from __future__ import annotations

import base64
import io
import logging
from dataclasses import dataclass, field
from typing import Callable, Protocol

from ..config import IMAGE_MAX_BYTES, IMAGE_MAX_DIM, MAX_PAGE_IMAGES
from ..errors import MediaError
from ..models import MediaAttachment, MediaRef, Page

log = logging.getLogger(__name__)

FETCH_TIMEOUT = 10.0
JPEG_QUALITY = 85
MIN_JPEG_QUALITY = 45


class MediaSigner(Protocol):
    """The subset of AylaClient that image attachments need."""

    def sign_media(self, media_id: str, variant: str = "thumb") -> str: ...


def http_fetch_bytes(url: str) -> bytes:
    """Default byte fetcher (injectable for tests)."""
    import httpx

    with httpx.Client(timeout=FETCH_TIMEOUT, follow_redirects=True) as client:
        response = client.get(url)
        response.raise_for_status()
        return response.content


@dataclass
class ImageResult:
    """Outcome of collecting the image attachments for one Page."""

    attachments: list[MediaAttachment] = field(default_factory=list)
    # page MediaRef.ref -> index into the attachments list
    attached_refs: dict[str, int] = field(default_factory=dict)
    # page MediaRef.ref -> human readable failure reason
    errors: dict[str, str] = field(default_factory=dict)
    # subset of refs whose bytes could not be decoded/fetched (true failures,
    # as opposed to "limit reached" or "already delivered")
    failed_refs: set[str] = field(default_factory=set)


def encode_jpeg(data: bytes, max_dim: int, max_bytes: int) -> tuple[bytes, int, int]:
    """Decode arbitrary image bytes and return (jpeg bytes, width, height)."""
    from PIL import Image

    try:
        image = Image.open(io.BytesIO(data))
        image.load()
    except Exception as exc:  # pragma: no cover - Pillow raises many types
        raise MediaError(f"MEDIA_ERROR: cannot decode image: {exc}") from exc

    if image.mode != "RGB":
        try:
            image = image.convert("RGB")
        except Exception as exc:  # pragma: no cover
            raise MediaError(f"MEDIA_ERROR: cannot convert image: {exc}") from exc

    max_dim = max(16, int(max_dim))
    if max(image.size) > max_dim:
        image.thumbnail((max_dim, max_dim), Image.LANCZOS)

    quality = JPEG_QUALITY
    encoded = b""
    while True:
        buffer = io.BytesIO()
        image.save(buffer, format="JPEG", quality=quality, optimize=True)
        encoded = buffer.getvalue()
        if len(encoded) <= max_bytes or quality <= MIN_JPEG_QUALITY:
            break
        quality -= 10

    if not encoded:
        raise MediaError("MEDIA_ERROR: empty jpeg")
    return encoded, image.width, image.height


class ImageAttacher:
    """Turn a Page's ready image MediaRefs into base64 JPEG attachments."""

    def __init__(
        self,
        signer: MediaSigner | None = None,
        *,
        fetch_bytes: Callable[[str], bytes] | None = None,
        max_images: int | None = None,
        max_dim: int | None = None,
        max_bytes: int | None = None,
        dedupe: bool = True,
    ) -> None:
        self._signer = signer
        self._fetch = fetch_bytes or http_fetch_bytes
        self.max_images = MAX_PAGE_IMAGES if max_images is None else int(max_images)
        self.max_dim = IMAGE_MAX_DIM if max_dim is None else int(max_dim)
        self.max_bytes = IMAGE_MAX_BYTES if max_bytes is None else int(max_bytes)
        self.dedupe = dedupe
        # media ids already delivered in this session (contract section 5)
        self._seen: set[str] = set()

    def reset(self) -> None:
        self._seen.clear()

    def collect(self, page: Page) -> ImageResult:
        result = ImageResult()
        if self._signer is None:
            return result

        limit = max(0, int(self.max_images))
        index_by_media: dict[str, int] = {}

        for media in page.media:
            if media.kind != "image" or media.status != "ready":
                continue
            media_id = media.media_id
            if not media_id:
                result.errors[media.ref] = "missing media_id"
                result.failed_refs.add(media.ref)
                continue

            # Same media referenced twice on one page -> reuse the block.
            if media_id in index_by_media:
                result.attached_refs[media.ref] = index_by_media[media_id]
                continue

            # Already sent earlier in this session -> keep metadata only.
            if self.dedupe and media_id in self._seen:
                result.errors[media.ref] = "already delivered"
                continue

            if len(result.attachments) >= limit:
                result.errors[media.ref] = "attachment limit reached"
                continue

            try:
                attachment = self._load(media)
            except MediaError as exc:
                result.errors[media.ref] = str(exc)
                result.failed_refs.add(media.ref)
                log.warning("image %s unavailable: %s", media.ref, exc)
                continue

            index = len(result.attachments)
            result.attachments.append(attachment)
            result.attached_refs[media.ref] = index
            index_by_media[media_id] = index
            if self.dedupe:
                self._seen.add(media_id)

        return result

    # -- internals -----------------------------------------------------
    def _load(self, media: MediaRef) -> MediaAttachment:
        assert media.media_id is not None
        last_error: Exception | None = None

        # Prefer the thumbnail variant, then fall back to the original.
        for variant in ("thumb", "original"):
            try:
                url = self._signer.sign_media(media.media_id, variant=variant)  # type: ignore[union-attr]
            except Exception as exc:
                last_error = exc
                continue
            if not url:
                continue

            try:
                data = self._fetch(url)
            except Exception as exc:
                last_error = exc
                continue
            if not data:
                continue

            jpeg, width, height = encode_jpeg(data, self.max_dim, self.max_bytes)
            return MediaAttachment(
                ref=media.ref,
                mime_type="image/jpeg",
                data_b64=base64.b64encode(jpeg).decode("ascii"),
                width=width,
                height=height,
                bytes_size=len(jpeg),
            )

        reason = str(last_error) if last_error else "no image data"
        # Never echo a signed URL in the error surfaced to the model.
        raise MediaError(f"MEDIA_ERROR: {media.media_id or media.ref}: {reason}")
