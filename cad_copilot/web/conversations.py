"""A project's conversations: the open one and the archived ones.

The open conversation stays where it always was, ``<project>/conversation.json``. "New conversation"
archives it instead of deleting it::

    <project>/conversations.json        {"active": {id, title, ...}, "archived": [{id, title, ...}]}
    <project>/conversations/<id>.json   archived conversations (same format as conversation.json)

Reopening an archived conversation swaps it with the open one (which is archived in turn, unless it
is empty). A conversation file holds the chat history and its compaction checkpoint; the model is the
project's and does not change when conversations are switched.

Projects made before conversations were archived have no conversations.json: it is created the first
time it is needed, with the existing conversation.json as the open conversation.

Nothing here imports FreeCAD.
"""

from __future__ import annotations

import json
import os
import re
import threading
import time
import uuid
from typing import Any, Dict, List, Optional

from ..agent.session import read_session
from ..llm.attachments import is_attachment_note
from ..llm.types import TextBlock
from .store import StoreError

INDEX_FILE = "conversations.json"
ARCHIVE_DIR = "conversations"
MAX_TITLE = 120
_CID = re.compile(r"^[0-9a-f]{10}$")
CONTEXT_PREFIX = "<freecad_context>"


class ConversationError(StoreError):
    pass


def user_texts(messages: List[Any]) -> List[str]:
    """The user's requests in a conversation, in order (what the transcript shows as user rows)."""
    out = []
    for m in messages:
        if m.role != "user":
            continue
        for b in m.content:
            if isinstance(b, TextBlock) and not b.text.startswith(CONTEXT_PREFIX) and not is_attachment_note(b):
                out.append(b.text)
    return out


def _title_from(text: str) -> str:
    text = " ".join((text or "").split())
    return text if len(text) <= 60 else text[:59].rstrip() + "…"


def _clean_title(title: Any) -> str:
    text = "" if title is None else str(title)
    text = "".join(ch if ch.isprintable() else " " for ch in text)
    return " ".join(text.split())[:MAX_TITLE]


class ConversationArchive:
    def __init__(self, project_dir: str, active_file: str = "conversation.json") -> None:
        self.project_dir = project_dir
        self.active_path = os.path.join(project_dir, active_file)
        self.index_path = os.path.join(project_dir, INDEX_FILE)
        self.archive_dir = os.path.join(project_dir, ARCHIVE_DIR)
        self.lock = threading.RLock()

    # ------------------------------------------------------------------
    # index
    # ------------------------------------------------------------------
    def _load(self) -> Dict[str, Any]:
        data: Dict[str, Any] = {}
        try:
            with open(self.index_path, "r", encoding="utf-8") as fh:
                data = json.load(fh)
        except (OSError, ValueError):
            data = {}
        if not isinstance(data, dict):
            data = {}
        active = data.get("active")
        if not isinstance(active, dict) or not _CID.match(str(active.get("id", ""))):
            created = os.path.getmtime(self.active_path) if os.path.isfile(self.active_path) else time.time()
            data["active"] = {"id": uuid.uuid4().hex[:10], "title": "", "created": created}
            data.setdefault("archived", [])
            self._write(data)
        archived = data.get("archived")
        data["archived"] = [a for a in archived if isinstance(a, dict) and _CID.match(str(a.get("id", "")))
                            and os.path.isfile(self._archived_path(a["id"]))] if isinstance(archived, list) else []
        return data

    def _write(self, data: Dict[str, Any]) -> None:
        tmp = "%s.%s.tmp" % (self.index_path, uuid.uuid4().hex[:6])
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(data, fh, ensure_ascii=False, indent=1)
        os.replace(tmp, self.index_path)

    def _archived_path(self, cid: str) -> str:
        if not _CID.match(cid or ""):
            raise ConversationError("no conversation %r" % cid, 404)
        return os.path.join(self.archive_dir, cid + ".json")

    def active_id(self) -> str:
        with self.lock:
            return self._load()["active"]["id"]

    # ------------------------------------------------------------------
    # listing
    # ------------------------------------------------------------------
    @staticmethod
    def _describe(path: str) -> Dict[str, Any]:
        """Turns, first request and last change of a saved conversation file."""
        info: Dict[str, Any] = {"turns": 0, "first": "", "updated": 0.0}
        try:
            info["updated"] = os.path.getmtime(path)
            with open(path, "r", encoding="utf-8") as fh:
                texts = user_texts(read_session(fh.read()).messages)
        except (OSError, ValueError, KeyError, TypeError):
            return info
        info["turns"] = len(texts)
        info["first"] = _title_from(texts[0]) if texts else ""
        return info

    def _item(self, meta: Dict[str, Any], path: str, active: bool) -> Dict[str, Any]:
        info = self._describe(path) if os.path.isfile(path) else {"turns": 0, "first": "", "updated": 0.0}
        title = meta.get("title") or info["first"] or ("New conversation" if active else "Untitled conversation")
        return {"id": meta["id"], "title": title, "renamed": bool(meta.get("title")), "active": active,
                "created": float(meta.get("created") or 0.0), "updated": info["updated"] or meta.get("created") or 0.0,
                "turns": info["turns"]}

    def listing(self) -> List[Dict[str, Any]]:
        """The open conversation first, then the archived ones, most recently used first."""
        with self.lock:
            data = self._load()
            out = [self._item(data["active"], self.active_path, True)]
            rest = [self._item(a, self._archived_path(a["id"]), False) for a in data["archived"]]
            rest.sort(key=lambda c: c["updated"], reverse=True)
            return out + rest

    def active(self) -> Dict[str, Any]:
        with self.lock:
            return self._item(self._load()["active"], self.active_path, True)

    # ------------------------------------------------------------------
    # changes
    # ------------------------------------------------------------------
    def _has_turns(self) -> bool:
        return os.path.isfile(self.active_path) and self._describe(self.active_path)["turns"] > 0

    def _archive_active(self, data: Dict[str, Any]) -> Optional[str]:
        """Move the open conversation into the archive (when it has anything in it)."""
        meta = data["active"]
        if self._has_turns():
            os.makedirs(self.archive_dir, exist_ok=True)
            os.replace(self.active_path, self._archived_path(meta["id"]))
            data["archived"].append(meta)
            return meta["id"]
        if os.path.exists(self.active_path):
            os.remove(self.active_path)
        return None

    def start_new(self) -> Optional[str]:
        """Archive the open conversation and start an empty one. Returns the archived id (None when
        the open conversation was empty and was dropped)."""
        with self.lock:
            data = self._load()
            archived = self._archive_active(data)
            data["active"] = {"id": uuid.uuid4().hex[:10], "title": "", "created": time.time()}
            self._write(data)
            return archived

    def open(self, cid: str) -> Dict[str, Any]:
        """Make an archived conversation the open one; the open one is archived."""
        with self.lock:
            data = self._load()
            if data["active"]["id"] == cid:
                return self.active()
            meta = next((a for a in data["archived"] if a["id"] == cid), None)
            if meta is None:
                raise ConversationError("no conversation %r in this project" % cid, 404)
            path = self._archived_path(cid)
            self._archive_active(data)
            data["archived"] = [a for a in data["archived"] if a["id"] != cid]
            os.replace(path, self.active_path)
            data["active"] = meta
            self._write(data)
            return self.active()

    def rename(self, cid: str, title: Any) -> Dict[str, Any]:
        title = _clean_title(title)
        with self.lock:
            data = self._load()
            for meta in [data["active"]] + data["archived"]:
                if meta["id"] == cid:
                    meta["title"] = title
                    self._write(data)
                    active = meta is data["active"]
                    return self._item(meta, self.active_path if active else self._archived_path(cid), active)
            raise ConversationError("no conversation %r in this project" % cid, 404)

    def delete(self, cid: str) -> bool:
        """Delete a conversation. Deleting the open one leaves an empty one open. Returns whether it was open."""
        with self.lock:
            data = self._load()
            if data["active"]["id"] == cid:
                if os.path.exists(self.active_path):
                    os.remove(self.active_path)
                data["active"] = {"id": uuid.uuid4().hex[:10], "title": "", "created": time.time()}
                self._write(data)
                return True
            if not any(a["id"] == cid for a in data["archived"]):
                raise ConversationError("no conversation %r in this project" % cid, 404)
            os.remove(self._archived_path(cid))
            data["archived"] = [a for a in data["archived"] if a["id"] != cid]
            self._write(data)
            return False
