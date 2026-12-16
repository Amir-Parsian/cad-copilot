"""Images and PDFs attached to chat messages, kept with their project.

The page uploads an attachment before it sends the message (``POST .../attachments``) and then names it
in the chat request. Each attachment is stored once, under the hash of its bytes, in the project's
``attachments/`` folder (next to ``files/``, so the copilot's file tools never see it)::

    attachments/<id>.<ext>     the image or PDF
    attachments/<id>.json      {"name", "media_type", "size", "width", "height", "pages"}

The conversation itself keeps the attachment data (the model needs it again on every request), so a
transcript can always show its thumbnails: an attachment whose file is missing, for example in a
conversation saved by an older version, is written back from the conversation when it is asked for.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import json
import os
import re
import uuid
from typing import Any, Dict, Iterable, List, Optional, Tuple

from ..llm import attachments as att
from ..llm.types import DocumentBlock, ImageBlock
from .store import NotFound, ProjectStore, StoreError, safe_filename

ATTACHMENTS_DIR = "attachments"
_ID = re.compile(r"^[0-9a-f]{24}$")
MAX_UPLOAD = max(att.MAX_IMAGE_BYTES, att.MAX_PDF_BYTES)


def attachment_id(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()[:24]


def block_bytes(block: Any) -> bytes:
    try:
        return base64.b64decode(block.data)
    except (binascii.Error, ValueError, TypeError):
        return b""


def block_meta(block: Any) -> Dict[str, Any]:
    """What the page needs to show an attachment of a message: its id (the URL), type and name."""
    meta: Dict[str, Any] = {"id": attachment_id(block_bytes(block)), "media_type": block.media_type}
    if isinstance(block, DocumentBlock):
        meta.update(name=block.name, pages=block.pages)
    return meta


class AttachmentStore:
    def __init__(self, store: ProjectStore) -> None:
        self.store = store

    def folder(self, pid: str) -> str:
        return os.path.join(self.store.project_dir(pid), ATTACHMENTS_DIR)

    def add(self, pid: str, filename: str, stream: Any, length: int) -> Dict[str, Any]:
        """Check and store an upload of ``length`` bytes; returns its description (with ``id``)."""
        self.store.get(pid)
        if length > MAX_UPLOAD:
            raise StoreError("the attachment is %.1f MB; images can be at most %.1f MB and PDF documents %.1f MB"
                             % (length / 1048576.0, att.MAX_IMAGE_BYTES / 1048576.0, att.MAX_PDF_BYTES / 1048576.0), 413)
        data = stream.read(length) if length else b""
        if len(data) != length:
            raise StoreError("the upload was interrupted")
        try:
            name = safe_filename(filename or "image")
        except StoreError:
            name = "image"
        try:
            info = att.inspect(data, name)
        except att.AttachmentError as exc:
            raise StoreError(str(exc), 415 if "not a supported" in str(exc) else 400)
        aid = attachment_id(data)
        meta = {"id": aid, "name": name, "media_type": info.media_type, "size": info.size,
                "width": info.width, "height": info.height, "pages": info.pages}
        self._write(pid, aid, info.media_type, data, meta)
        return meta

    def _write(self, pid: str, aid: str, media_type: str, data: bytes, meta: Dict[str, Any]) -> None:
        folder = self.folder(pid)
        os.makedirs(folder, exist_ok=True)
        path = os.path.join(folder, aid + att.MEDIA_EXTENSIONS[media_type])
        if not os.path.isfile(path):
            tmp = "%s.%s.tmp" % (path, uuid.uuid4().hex[:6])
            with open(tmp, "wb") as fh:
                fh.write(data)
            os.replace(tmp, path)
        tmp = os.path.join(folder, "%s.json.%s.tmp" % (aid, uuid.uuid4().hex[:6]))
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(meta, fh)
        os.replace(tmp, os.path.join(folder, aid + ".json"))

    def find(self, pid: str, aid: str) -> Tuple[str, str]:
        """(path, media type) of a stored attachment; NotFound if there is none."""
        if not _ID.match(aid or ""):
            raise NotFound("no attachment %r" % aid)
        folder = self.folder(pid)
        for media_type, ext in att.MEDIA_EXTENSIONS.items():
            path = os.path.join(folder, aid + ext)
            if os.path.isfile(path):
                return path, media_type
        raise NotFound("no attachment %r" % aid)

    def meta(self, pid: str, aid: str) -> Dict[str, Any]:
        path, media_type = self.find(pid, aid)
        try:
            with open(os.path.join(self.folder(pid), aid + ".json"), "r", encoding="utf-8") as fh:
                meta = json.load(fh)
        except (OSError, ValueError):
            meta = {}
        meta.update(id=aid, media_type=media_type)
        return meta

    def blocks(self, pid: str, ids: Any) -> List[Any]:
        """The attachments named in a chat request, as message blocks (checked again)."""
        if ids in (None, ""):
            return []
        if not isinstance(ids, list):
            raise StoreError("attachments must be a list of attachment ids")
        if len(ids) > att.MAX_ATTACHMENTS:
            raise StoreError("A message can carry at most %d attachments (this one has %d)."
                             % (att.MAX_ATTACHMENTS, len(ids)))
        out: List[Any] = []
        seen = set()
        for item in ids:
            aid = item.get("id") if isinstance(item, dict) else item
            if not isinstance(aid, str) or aid in seen:
                continue
            seen.add(aid)
            try:
                path, _ = self.find(pid, aid)
            except NotFound:
                raise StoreError("The attachment %s is gone; attach the file again." % aid, 409)
            meta = self.meta(pid, aid)
            with open(path, "rb") as fh:
                data = fh.read()
            try:
                out.append(att.make_block(data, meta.get("name") or ""))
            except att.AttachmentError as exc:
                raise StoreError(str(exc))
        try:
            att.check_message(out)
        except att.AttachmentError as exc:
            raise StoreError(str(exc), 413)
        return out

    def restore(self, pid: str, aid: str, blocks: Iterable[Any]) -> Optional[Tuple[str, str]]:
        """Write the attachment ``aid`` back from the conversation's blocks; (path, media type) or None."""
        if not _ID.match(aid or ""):
            return None
        for b in blocks:
            if not isinstance(b, (ImageBlock, DocumentBlock)) or b.media_type not in att.MEDIA_EXTENSIONS:
                continue
            data = block_bytes(b)
            if data and attachment_id(data) == aid:
                meta = {"id": aid, "name": getattr(b, "name", "") or "", "media_type": b.media_type,
                        "size": len(data), "pages": getattr(b, "pages", 0)}
                self._write(pid, aid, b.media_type, data, meta)
                return self.find(pid, aid)
        return None
