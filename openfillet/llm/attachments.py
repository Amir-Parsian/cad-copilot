"""Images and documents the user attaches to a message (photos, sketches, drawings).

Standard library only, so there is no way to decode and downscale a photo here: front-ends that can
(the web page with a canvas, the FreeCAD panel with Qt) shrink large images before they get this far,
and this module enforces the limits every provider accepts with a clear message instead.

- :func:`inspect` checks bytes: the real type (from the file's signature, not its name), its size in
  bytes and pixels, and the page count of PDFs.
- :func:`make_block` / :func:`load_file` turn checked bytes into an ``ImageBlock`` or ``DocumentBlock``.
- :func:`capabilities` tells whether a model accepts images and PDFs, from its profile, and
  :func:`unsupported_reason` explains to the user why an attachment cannot be sent to it.
"""

from __future__ import annotations

import base64
import os
import re
import struct
from typing import Any, Dict, List, NamedTuple, Optional, Sequence, Tuple, Union

from .types import DocumentBlock, ImageBlock, TextBlock

IMAGE_TYPES = {"image/png": ".png", "image/jpeg": ".jpg", "image/webp": ".webp", "image/gif": ".gif"}
PDF_TYPE = "application/pdf"
MEDIA_EXTENSIONS = dict(IMAGE_TYPES, **{PDF_TYPE: ".pdf"})
# Anthropic accepts images of at most 5 MB once base64 encoded (the strictest provider) and at most
# 8000 pixels on a side; larger images are scaled down by the providers anyway.
MAX_IMAGE_BYTES = 5 * 1024 * 1024 * 3 // 4
MAX_IMAGE_SIDE = 8000
# What front-ends that can scale images aim for: enough to read the dimensions on a drawing.
TARGET_IMAGE_SIDE = 2560
# PDFs: Anthropic requests are at most 32 MB and Gemini's inline data 20 MB; 100 pages at most.
MAX_PDF_BYTES = 10 * 1024 * 1024
MAX_PDF_PAGES = 100
MAX_ATTACHMENTS = 8  # per message
MAX_TOTAL_BYTES = 24 * 1024 * 1024  # per message

IMAGE_OMITTED = "[image omitted: the current model does not accept images]"
DOCUMENT_OMITTED = "[PDF document%s omitted: the current model does not read PDF files]"


class AttachmentError(ValueError):
    """An attachment that cannot be sent; the message says why and what to do instead."""


class AttachmentInfo(NamedTuple):
    media_type: str
    size: int  # bytes
    width: int = 0  # pixels (images)
    height: int = 0
    pages: int = 0  # PDFs, 0 when the count is not known


Attachment = Union[ImageBlock, DocumentBlock]


def limits() -> Dict[str, Any]:
    """The limits, for front-ends that check (or shrink) attachments before uploading them."""
    return {"types": sorted(MEDIA_EXTENSIONS), "max_image_bytes": MAX_IMAGE_BYTES, "max_image_side": MAX_IMAGE_SIDE,
            "target_image_side": TARGET_IMAGE_SIDE, "max_pdf_bytes": MAX_PDF_BYTES, "max_pdf_pages": MAX_PDF_PAGES,
            "max_count": MAX_ATTACHMENTS, "max_total_bytes": MAX_TOTAL_BYTES}


# --------------------------------------------------------------------------
# checking bytes
# --------------------------------------------------------------------------


def sniff(data: bytes) -> Optional[str]:
    """The media type from the file's signature (None if it is not a supported type)."""
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    if data[:6] in (b"GIF87a", b"GIF89a"):
        return "image/gif"
    if data[:1024].lstrip(b"\x00\t\n\r\x0c ").startswith(b"%PDF-"):
        return PDF_TYPE
    return None


def image_size(data: bytes, media_type: str) -> Optional[Tuple[int, int]]:
    """(width, height) in pixels from the image header, None if it cannot be read."""
    try:
        if media_type == "image/png":
            if data[12:16] != b"IHDR":
                return None
            return struct.unpack(">II", data[16:24])
        if media_type == "image/gif":
            return struct.unpack("<HH", data[6:10])
        if media_type == "image/webp":
            return _webp_size(data)
        if media_type == "image/jpeg":
            return _jpeg_size(data)
    except struct.error:
        return None
    return None


def _webp_size(data: bytes) -> Optional[Tuple[int, int]]:
    chunk = data[12:16]
    if chunk == b"VP8 " and data[23:26] == b"\x9d\x01\x2a":
        w, h = struct.unpack("<HH", data[26:30])
        return w & 0x3FFF, h & 0x3FFF
    if chunk == b"VP8L" and data[20:21] == b"\x2f":
        bits = struct.unpack("<I", data[21:25])[0]
        return (bits & 0x3FFF) + 1, ((bits >> 14) & 0x3FFF) + 1
    if chunk == b"VP8X":
        w = int.from_bytes(data[24:27], "little") + 1
        h = int.from_bytes(data[27:30], "little") + 1
        return w, h
    return None


def _jpeg_size(data: bytes) -> Optional[Tuple[int, int]]:
    pos, n = 2, len(data)
    while pos + 4 <= n:
        if data[pos] != 0xFF:
            return None
        marker = data[pos + 1]
        if marker == 0xFF:  # padding
            pos += 1
            continue
        if marker in (0x01, 0xD8) or 0xD0 <= marker <= 0xD7:  # markers without a length
            pos += 2
            continue
        length = struct.unpack(">H", data[pos + 2:pos + 4])[0]
        if 0xC0 <= marker <= 0xCF and marker not in (0xC4, 0xC8, 0xCC):  # start of frame
            h, w = struct.unpack(">HH", data[pos + 5:pos + 9])
            return w, h
        pos += 2 + length
    return None


_PAGE = re.compile(rb"/Type\s*/Page(?![a-zA-Z])")
_COUNT = re.compile(rb"/Type\s*/Pages\b[^>]*?/Count\s+(\d+)|/Count\s+(\d+)[^>]*?/Type\s*/Pages\b", re.S)


def pdf_pages(data: bytes) -> int:
    """The page count of a PDF as far as it can be read without a PDF library (0: not known)."""
    counts = [int(a or b) for a, b in _COUNT.findall(data)]
    return max(counts + [len(_PAGE.findall(data))])


def _mb(n: int) -> str:
    return "%.1f MB" % (n / (1024.0 * 1024.0))


def inspect(data: bytes, name: str = "") -> AttachmentInfo:
    """Check an attachment; raises :class:`AttachmentError` with a message for the user."""
    label = name or "The attachment"
    if not data:
        raise AttachmentError("%s is empty." % label)
    media_type = sniff(data)
    if media_type is None:
        ext = os.path.splitext(name)[1].lower()
        what = "%s (%s)" % (label, ext) if ext else label
        raise AttachmentError("%s is not a supported attachment. Attach PNG, JPEG, WebP or GIF images or PDF "
                              "documents." % what)
    size = len(data)
    if media_type == PDF_TYPE:
        if size > MAX_PDF_BYTES:
            raise AttachmentError("%s is %s; PDF documents can be at most %s. Attach only the pages that matter, "
                                  "or an image of the drawing." % (label, _mb(size), _mb(MAX_PDF_BYTES)))
        pages = pdf_pages(data)
        if pages > MAX_PDF_PAGES:
            raise AttachmentError("%s has %d pages; PDF documents can have at most %d. Attach only the pages "
                                  "that matter." % (label, pages, MAX_PDF_PAGES))
        return AttachmentInfo(media_type, size, pages=pages)
    if size > MAX_IMAGE_BYTES:
        raise AttachmentError("%s is %s; images can be at most %s. Make it smaller (for example %d pixels on the "
                              "long side, saved as JPEG) and attach it again."
                              % (label, _mb(size), _mb(MAX_IMAGE_BYTES), TARGET_IMAGE_SIDE))
    dims = image_size(data, media_type)
    if not dims or dims[0] <= 0 or dims[1] <= 0:
        raise AttachmentError("%s could not be read as an image; the file may be damaged." % label)
    if max(dims) > MAX_IMAGE_SIDE:
        raise AttachmentError("%s is %d x %d pixels; images can be at most %d pixels on each side. Scale it down "
                              "(for example to %d pixels on the long side) and attach it again."
                              % (label, dims[0], dims[1], MAX_IMAGE_SIDE, TARGET_IMAGE_SIDE))
    return AttachmentInfo(media_type, size, dims[0], dims[1])


def make_block(data: bytes, name: str = "") -> Attachment:
    """A checked attachment as a message block."""
    info = inspect(data, name)
    encoded = base64.b64encode(data).decode("ascii")
    if info.media_type == PDF_TYPE:
        return DocumentBlock(encoded, PDF_TYPE, os.path.basename(name), info.pages)
    return ImageBlock(encoded, info.media_type)


def load_file(path: str) -> Attachment:
    """An image or PDF file as a message block (checked like any attachment)."""
    name = os.path.basename(path)
    try:
        size = os.path.getsize(path)
    except OSError as exc:
        raise AttachmentError("cannot read %s: %s" % (path, exc.strerror or exc))
    if size > max(MAX_IMAGE_BYTES, MAX_PDF_BYTES):
        raise AttachmentError("%s is %s; images can be at most %s and PDF documents %s."
                              % (name, _mb(size), _mb(MAX_IMAGE_BYTES), _mb(MAX_PDF_BYTES)))
    with open(path, "rb") as fh:
        return make_block(fh.read(), name)


def check_message(blocks: Sequence[Attachment]) -> None:
    """Limits for all attachments of one message together."""
    if len(blocks) > MAX_ATTACHMENTS:
        raise AttachmentError("A message can carry at most %d attachments (this one has %d)."
                              % (MAX_ATTACHMENTS, len(blocks)))
    total = sum(len(b.data) * 3 // 4 for b in blocks)
    if total > MAX_TOTAL_BYTES:
        raise AttachmentError("The attachments add up to %s; one message can carry at most %s. Send some of them "
                              "with the next message." % (_mb(total), _mb(MAX_TOTAL_BYTES)))


def omitted_note(block: Any) -> str:
    """What adapters send instead of an attachment the model cannot take (e.g. after a model switch)."""
    if isinstance(block, DocumentBlock):
        return DOCUMENT_OMITTED % (" " + block.name if block.name else "")
    return IMAGE_OMITTED


def describe(block: Any) -> str:
    """A short label: "image (PNG)" or "drawing.pdf (PDF, 3 pages)"."""
    if isinstance(block, DocumentBlock):
        pages = ", %d page%s" % (block.pages, "" if block.pages == 1 else "s") if block.pages else ""
        return "%s (PDF%s)" % (block.name or "document", pages)
    if isinstance(block, ImageBlock):
        return "image (%s)" % block.media_type.split("/")[-1].upper()
    return "attachment"


# --------------------------------------------------------------------------
# what a model accepts
# --------------------------------------------------------------------------

# Model names (without a provider prefix) known to take text only; anything with a vision marker wins.
_TEXT_ONLY = ("gpt-3.5", "gpt-oss", "o1-mini", "o3-mini", "deepseek-chat", "deepseek-reasoner", "deepseek-coder",
              "deepseek-r1", "deepseek-v3", "qwen3:", "qwen3-", "qwen2.5:", "qwen2.5-coder", "qwq", "llama3:",
              "llama3.1", "llama3.3", "llama-3.1", "llama-3.3", "codestral", "phi4")
_VISION = re.compile(r"vision|(^|[-_.:\d])vl($|[-_.:\d])|llava|pixtral|moondream|minicpm-v|gemma3|qwen3\.5|qwen3-omni")
# OpenAI-compatible endpoints known to take PDF files in Chat Completions ("file" content parts).
_PDF_HOSTS = ("api.openai.com", "openrouter.ai")


def _flag(options: Dict[str, Any], key: str) -> Optional[bool]:
    value = (options or {}).get(key)
    if value is None or value == "":
        return None
    if isinstance(value, str):
        return value.strip().lower() not in ("0", "false", "no", "off")
    return bool(value)


def model_has_vision(model: str) -> bool:
    """Whether a model name suggests it accepts images (unknown models are assumed to)."""
    name = (model or "").strip().lower().rsplit("/", 1)[-1]
    if _VISION.search(name):
        return True
    return not name.startswith(_TEXT_ONLY)


def capabilities(kind: str, model: str, base_url: str = "", options: Optional[Dict[str, Any]] = None) -> Dict[str, bool]:
    """``{"images": bool, "pdf": bool}`` for a profile. The options ``vision`` and ``pdf`` override the
    defaults, which follow the provider and the model name."""
    options = options or {}
    images = _flag(options, "vision")
    if images is None:
        images = model_has_vision(model)
    pdf = _flag(options, "pdf")
    if pdf is None:
        kind = (kind or "").lower()
        if kind in ("anthropic", "gemini", "google"):
            pdf = images
        else:
            host = re.sub(r"^[a-z]+://", "", (base_url or "").lower()).split("/", 1)[0].split(":", 1)[0]
            pdf = images and any(host == h or host.endswith("." + h) for h in _PDF_HOSTS)
    return {"images": bool(images), "pdf": bool(pdf)}


def unsupported_reason(blocks: Sequence[Any], images: bool, documents: bool, model: str = "") -> Optional[str]:
    """Why these attachments cannot go to a model with these capabilities (None if they can)."""
    which = "The current model%s" % (" (%s)" % model if model else "")
    has_images = any(isinstance(b, ImageBlock) for b in blocks)
    has_docs = any(isinstance(b, DocumentBlock) for b in blocks)
    if has_images and not images:
        return ("%s cannot see images. Switch to a model with vision (for example Claude, GPT-5 or Gemini), or "
                "remove the image and describe it in words. If this model does accept images, set the profile "
                "option \"vision\" to true." % which)
    if has_docs and not documents:
        return ("%s cannot read PDF files. Attach the drawing as an image instead (export the page as PNG or "
                "JPEG, or take a screenshot), or switch to a model that reads PDFs (Claude, Gemini or OpenAI). If "
                "this model does read PDFs, set the profile option \"pdf\" to true." % which)
    return None


def provider_reason(provider: Any, blocks: Sequence[Any]) -> Optional[str]:
    """:func:`unsupported_reason` for a provider adapter."""
    return unsupported_reason(blocks, provider.supports_images, provider.supports_documents,
                              getattr(provider.config, "model", ""))


# The agent's note, after the user's text, about attachments the current model cannot take. It is not
# something the user wrote: transcripts and turn counting skip it (is_attachment_note).
ATTACHMENT_NOTE_PREFIX = "[The user attached "


def is_attachment_note(block: Any) -> bool:
    return isinstance(block, TextBlock) and block.text.startswith(ATTACHMENT_NOTE_PREFIX)


# The loop guard's note to the model (agent/guard.py NUDGE_PREFIX, repeated here so this module does not
# import the agent): like the attachment note, in a user message but not written by the user.
LOOP_GUARD_PREFIX = "[OpenFillet loop guard]"
OLD_LOOP_GUARD_PREFIX = "[CAD Copilot loop guard]"  # in conversations saved under the project's former name


def is_agent_note(block: Any) -> bool:
    """A text block in a user message that the agent added, not the user (see the two prefixes above)."""
    return isinstance(block, TextBlock) and (block.text.startswith(ATTACHMENT_NOTE_PREFIX)
                                             or block.text.startswith((LOOP_GUARD_PREFIX, OLD_LOOP_GUARD_PREFIX)))


def split_supported(blocks: Sequence[Any], images: bool, documents: bool) -> Tuple[List[Any], List[str]]:
    """(the attachments a model accepts, a note for each it does not)."""
    kept: List[Any] = []
    notes: List[str] = []
    for b in blocks:
        if isinstance(b, ImageBlock) and not images:
            notes.append("an image")
        elif isinstance(b, DocumentBlock) and not documents:
            notes.append("a PDF document%s" % (" (%s)" % b.name if b.name else ""))
        else:
            kept.append(b)
    return kept, notes
