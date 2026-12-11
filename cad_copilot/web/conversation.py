"""The web app's conversation around the agent's messages: images on disk, turns, notices.

* **Images.** Screenshots (``capture_view``) and other images in the conversation are kept as files
  in the project's ``images/`` folder, named by a hash of their content, instead of base64 inside
  ``conversation.json``, which is rewritten after every turn. :func:`externalize_images` turns a
  saved conversation's image blocks into ``{"type": "image", "media_type", "file"}``;
  :func:`internalize_images` puts the data back for the agent, or a reference
  (``IMAGE_REF + name``) for the transcript, which only needs the image's address.
* **Turns.** A user turn starts at a position ``(message, block)``: its ``<freecad_context>`` block,
  else its text. Usually that is block 0 of a new message, but after a failed or cancelled step the
  agent appends the next request to the last user message, so a turn can start inside one.
  :func:`user_turns` finds them and :func:`truncate` cuts the log before one (retry and edit).
* **Notices.** Errors (provider, tool engine) and "Stopped." are not messages, so they are kept in the
  conversation's meta data with the position they were shown at, ``at = [message, block]``: the notice
  comes before that block, or after the message when ``block`` is its length.

Nothing here imports FreeCAD.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import json
import os
import re
import uuid
from typing import Any, Dict, Iterator, List, NamedTuple, Optional, Sequence, Tuple

from ..llm.attachments import is_attachment_note
from ..llm.types import DocumentBlock, ImageBlock, Message, TextBlock, ToolCall, ToolResult

IMAGES_DIR = "images"
BRANCHES_DIR = "branches"
IMAGE_REF = "@image:"  # ImageBlock.data of an image loaded as a reference (transcript only)
IMAGE_NAME = re.compile(r"^[0-9a-f]{32}\.(png|jpg|gif|webp)$")
IMAGE_TYPES = {".png": "image/png", ".jpg": "image/jpeg", ".gif": "image/gif", ".webp": "image/webp"}
_EXTENSIONS = {"image/png": ".png", "image/jpeg": ".jpg", "image/jpg": ".jpg", "image/gif": ".gif",
               "image/webp": ".webp"}
CONTEXT_PREFIX = "<freecad_context>"
NOTICE_KINDS = ("error", "notice")
MAX_NOTICES = 500
MAX_NOTICE_CHARS = 2000

Position = Tuple[int, int]


# ----------------------------------------------------------------------
# images
# ----------------------------------------------------------------------

def image_name(data: str, media_type: str = "image/png") -> str:
    """The file name of an image: a hash of its (base64) data and the extension of its type."""
    digest = hashlib.sha256(data.encode("ascii", "replace")).hexdigest()[:32]
    return digest + _EXTENSIONS.get((media_type or "").lower(), ".png")


def write_image(folder: str, data: str, media_type: str = "image/png") -> str:
    """Store a base64 image in ``folder`` (once: files are named by content). Returns its name.
    Raises ValueError for data that is not base64."""
    name = image_name(data, media_type)
    path = os.path.join(folder, name)
    if not os.path.exists(path):
        try:
            raw = base64.b64decode(data, validate=True)
        except (binascii.Error, ValueError):
            raise ValueError("not a base64 image")
        os.makedirs(folder, exist_ok=True)
        tmp = "%s.%s.tmp" % (path, uuid.uuid4().hex[:6])
        with open(tmp, "wb") as fh:
            fh.write(raw)
        os.replace(tmp, path)
    return name


def image_ref(block: ImageBlock) -> str:
    """The file name of an image block loaded with references (or of inline data)."""
    if block.data.startswith(IMAGE_REF):
        return block.data[len(IMAGE_REF):]
    return image_name(block.data, block.media_type)


def _walk_images(blocks: List[Any], fn: Any) -> bool:
    """Call ``fn(blocks, i)`` for every image block, also inside tool results. True if any changed."""
    changed = False
    for i, b in enumerate(blocks):
        if not isinstance(b, dict):
            continue
        if b.get("type") == "image":
            changed = bool(fn(blocks, i)) or changed
        elif b.get("type") == "tool_result" and isinstance(b.get("content"), list):
            changed = _walk_images(b["content"], fn) or changed
    return changed


def _each_message(data: Any) -> Iterator[List[Any]]:
    if isinstance(data, dict) and isinstance(data.get("messages"), list):
        for m in data["messages"]:
            if isinstance(m, dict) and isinstance(m.get("content"), list):
                yield m["content"]


def externalize_images(text: str, folder: str) -> str:
    """A saved conversation with its inline images moved to files in ``folder``."""
    if '"image"' not in text:
        return text
    try:
        data = json.loads(text)
    except ValueError:
        return text

    def move(blocks: List[Any], i: int) -> bool:
        b = blocks[i]
        if not isinstance(b.get("data"), str) or not b["data"] or b["data"].startswith(IMAGE_REF):
            return False
        media_type = str(b.get("media_type") or "image/png")
        try:
            name = write_image(folder, b["data"], media_type)
        except (ValueError, OSError):
            return False
        blocks[i] = {"type": "image", "media_type": media_type, "file": name}
        return True

    changed = False
    for content in _each_message(data):
        changed = _walk_images(content, move) or changed
    return json.dumps(data, ensure_ascii=False, indent=1) if changed else text


def internalize_images(text: str, folder: str, refs: bool = False) -> str:
    """A saved conversation with the data of its image files put back. With ``refs`` the data is a
    reference (``IMAGE_REF + name``) instead, and inline images of older files are moved to files."""
    if '"image"' not in text:
        return text
    try:
        data = json.loads(text)
    except ValueError:
        return text

    def load(blocks: List[Any], i: int) -> bool:
        b = blocks[i]
        name = b.get("file")
        media_type = str(b.get("media_type") or "image/png")
        if not isinstance(name, str) or not IMAGE_NAME.match(name):
            if refs and isinstance(b.get("data"), str) and b["data"] and not b["data"].startswith(IMAGE_REF):
                try:
                    name = write_image(folder, b["data"], media_type)
                except (ValueError, OSError):
                    return False
                blocks[i] = {"type": "image", "media_type": media_type, "data": IMAGE_REF + name}
                return True
            return False
        if refs:
            blocks[i] = {"type": "image", "media_type": media_type, "data": IMAGE_REF + name}
            return True
        try:
            with open(os.path.join(folder, name), "rb") as fh:
                encoded = base64.b64encode(fh.read()).decode("ascii")
        except OSError:
            blocks[i] = {"type": "text", "text": "[image no longer available]"}
            return True
        blocks[i] = {"type": "image", "media_type": media_type, "data": encoded}
        return True

    changed = False
    for content in _each_message(data):
        changed = _walk_images(content, load) or changed
    return json.dumps(data, ensure_ascii=False) if changed else text


# ----------------------------------------------------------------------
# turns
# ----------------------------------------------------------------------

class UserTurn(NamedTuple):
    pos: Position  # where the turn starts: its context block, else its attachments, else its text
    text: str  # what the user wrote
    context: str  # the turn's <freecad_context> block ("" if it had none)
    attachments: Tuple[Any, ...] = ()  # the images and PDFs sent with it (before its text)


def is_context(block: Any) -> bool:
    return isinstance(block, TextBlock) and block.text.startswith(CONTEXT_PREFIX)


def user_turns(messages: Sequence[Message]) -> List[UserTurn]:
    """The user's requests in a conversation, in order (the same ones the transcript shows)."""
    out: List[UserTurn] = []
    for mi, m in enumerate(messages):
        if m.role != "user":
            continue
        context_at: Optional[int] = None
        attached: List[Any] = []
        attached_at: Optional[int] = None
        for bi, b in enumerate(m.content):
            if is_context(b):
                context_at, attached, attached_at = bi, [], None
            elif isinstance(b, (ImageBlock, DocumentBlock)):  # the turn's attachments come before its text
                if attached_at is None:
                    attached_at = bi
                attached.append(b)
            elif is_attachment_note(b):
                continue
            elif isinstance(b, TextBlock):
                start = attached_at if attached_at is not None else bi
                if context_at is not None and context_at == start - 1:
                    out.append(UserTurn((mi, context_at), b.text, m.content[context_at].text, tuple(attached)))
                else:
                    out.append(UserTurn((mi, start), b.text, "", tuple(attached)))
                context_at, attached, attached_at = None, [], None
            else:
                context_at, attached, attached_at = None, [], None
    return out


def truncate(messages: Sequence[Message], pos: Position) -> List[Message]:
    """The messages before ``pos``. Earlier messages stay the same objects (their raw payloads replay)."""
    m, b = pos
    out = list(messages[:m])
    if 0 < b and m < len(messages):
        out.append(Message(messages[m].role, list(messages[m].content[:b]), messages[m].raw))
    return out


def blocks_between(messages: Sequence[Message], start: Position,
                   end: Optional[Position] = None) -> Iterator[Tuple[Message, Any]]:
    """Every (message, block) from ``start`` up to (not including) ``end``."""
    for mi in range(start[0], len(messages)):
        m = messages[mi]
        for bi, b in enumerate(m.content):
            if (mi, bi) < start:
                continue
            if end is not None and (mi, bi) >= end:
                return
            yield m, b


def changed_model(messages: Sequence[Message], start: Position, end: Optional[Position],
                  mutates: Any) -> List[str]:
    """Tools that changed the model between two positions: calls of tools for which ``mutates(name)``
    is true and whose result was not an error."""
    calls: Dict[str, str] = {}
    out: List[str] = []
    for _, b in blocks_between(messages, start, end):
        if isinstance(b, ToolCall):
            calls[b.id] = b.name
        elif isinstance(b, ToolResult) and not b.is_error:
            name = calls.get(b.tool_call_id, b.name)
            if name and mutates(name):
                out.append(name)
    return out


# ----------------------------------------------------------------------
# notices
# ----------------------------------------------------------------------

def notice_position(messages: Sequence[Message]) -> List[int]:
    """Where a notice shown now goes: after the last block of the last message."""
    if not messages:
        return [0, 0]
    return [len(messages) - 1, len(messages[-1].content)]


def make_notice(messages: Sequence[Message], kind: str, text: str) -> Dict[str, Any]:
    return {"at": notice_position(messages), "kind": kind if kind in NOTICE_KINDS else "notice",
            "text": str(text)[:MAX_NOTICE_CHARS]}


def clean_notices(raw: Any) -> List[Dict[str, Any]]:
    """Notices read from a saved conversation; anything malformed is dropped."""
    out: List[Dict[str, Any]] = []
    if not isinstance(raw, list):
        return out
    for n in raw[-MAX_NOTICES:]:
        if not isinstance(n, dict) or not isinstance(n.get("text"), str):
            continue
        at = n.get("at")
        if (not isinstance(at, list) or len(at) != 2
                or not all(isinstance(v, int) and not isinstance(v, bool) and v >= 0 for v in at)):
            continue
        out.append({"at": [at[0], at[1]], "kind": n.get("kind") if n.get("kind") in NOTICE_KINDS else "notice",
                    "text": n["text"][:MAX_NOTICE_CHARS]})
    return out


def notices_before(notices: Sequence[Dict[str, Any]], pos: Position) -> List[Dict[str, Any]]:
    """The notices shown before a turn that starts at ``pos`` (those of earlier turns)."""
    return [n for n in notices if tuple(n["at"]) <= tuple(pos)]
