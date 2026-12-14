"""Record provider HTTP exchanges to a cassette file, and replay them without network or API keys.

Providers talk to their API through an ``HttpClient`` (``post_json``, ``stream_sse``, ``stream_lines``,
``get_json``).
:class:`RecordingHttp` wraps the real client and stores every exchange; :class:`ReplayHttp` stands in
for it and serves the stored responses in order, like the ``FakeHttp`` used by the unit tests.

A cassette holds one run (one task, one profile, one repeat)::

    {"format": 1, "task": "plate-4-holes", "repeat": 1, "profile": {...}, "settings": {...},
     "interactions": [{"call": "stream_sse", "url": "...", "messages": 1, "events": [[null, "{...}"], ...]}]}

Request headers are never stored (they carry the API key), the profile is stored without its key or
extra headers, and URL query parameters that look like credentials are masked. Request bodies are
not stored either: replay is sequential, and each request is only checked for the same call, URL and
number of messages. Tool results may differ slightly between FreeCAD versions; the model's recorded
answers are served all the same.
"""

from __future__ import annotations

import json
import os
import time
import urllib.parse
from typing import Any, Dict, Iterator, List, Optional, Tuple

from ..llm.base import ProviderError
from ..llm.http import CancelledError, CancelToken, HTTPStatusError

FORMAT = 1
_SECRET_PARAMS = ("key", "token", "secret", "sig", "signature", "password", "auth")
_KEEP_HEADERS = ("retry-after", "x-should-retry", "content-type")
PROFILE_FIELDS = ("id", "name", "kind", "model", "base_url", "preset", "api_key_env", "max_tokens", "stream",
                  "timeout", "options", "context_window")


class CassetteError(ProviderError):
    """Replay cannot continue: the cassette is missing, used up or does not match the conversation."""

    def __init__(self, message: str) -> None:
        super().__init__(message, None, retryable=False)


def redact_url(url: str) -> str:
    parts = urllib.parse.urlsplit(url)
    if not parts.query:
        return url
    query = []
    for k, v in urllib.parse.parse_qsl(parts.query, keep_blank_values=True):
        if any(s in k.lower() for s in _SECRET_PARAMS):
            v = "REDACTED"
        query.append((k, v))
    return urllib.parse.urlunsplit(parts._replace(query=urllib.parse.urlencode(query)))


def message_count(body: Optional[Dict[str, Any]]) -> Optional[int]:
    if not isinstance(body, dict):
        return None
    for key in ("messages", "contents", "input"):
        if isinstance(body.get(key), list):
            return len(body[key])
    return None


def sanitize_profile(profile: Dict[str, Any]) -> Dict[str, Any]:
    """The profile without its API key, extra headers or credentials in the base URL."""
    out = {k: profile[k] for k in PROFILE_FIELDS if k in profile}
    if out.get("base_url"):
        parts = urllib.parse.urlsplit(redact_url(out["base_url"]))
        if parts.username or parts.password:
            parts = parts._replace(netloc=parts.hostname + (":%d" % parts.port if parts.port else ""))
        out["base_url"] = urllib.parse.urlunsplit(parts)
    return out


class Cassette:
    def __init__(self, meta: Optional[Dict[str, Any]] = None, interactions: Optional[List[Dict[str, Any]]] = None):
        self.meta: Dict[str, Any] = dict(meta or {})
        self.interactions: List[Dict[str, Any]] = list(interactions or [])

    # ------------------------------------------------------------------
    @classmethod
    def load(cls, path: str) -> "Cassette":
        try:
            with open(path, "r", encoding="utf-8") as fh:
                data = json.load(fh)
        except (OSError, ValueError) as exc:
            raise CassetteError("cannot read cassette %s: %s" % (path, exc))
        if not isinstance(data, dict) or data.get("format") != FORMAT:
            raise CassetteError("%s is not a cassette (format %r)" % (path, data.get("format") if isinstance(data, dict) else None))
        interactions = data.pop("interactions", [])
        data.pop("format", None)
        return cls(data, interactions)

    def to_dict(self) -> Dict[str, Any]:
        data: Dict[str, Any] = {"format": FORMAT}
        data.update(self.meta)
        if "profile" in data:
            data["profile"] = sanitize_profile(data["profile"])
        data["interactions"] = self.interactions
        return data

    def save(self, path: str) -> str:
        folder = os.path.dirname(path)
        if folder:
            os.makedirs(folder, exist_ok=True)
        self.meta.setdefault("recorded", time.strftime("%Y-%m-%dT%H:%M:%S"))
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(self.to_dict(), fh, ensure_ascii=False, indent=1)
            fh.write("\n")
        os.replace(tmp, path)
        return path


def _error_entry(exc: BaseException) -> Dict[str, Any]:
    if isinstance(exc, HTTPStatusError):
        headers = {k: v for k, v in (exc.headers or {}).items() if k.lower() in _KEEP_HEADERS}
        return {"kind": "http", "status": exc.status, "body": exc.body[:20000], "headers": headers}
    if isinstance(exc, CancelledError):
        return {"kind": "cancelled"}
    if isinstance(exc, ProviderError):
        return {"kind": "provider", "message": str(exc), "status": exc.status, "retryable": exc.retryable}
    return {"kind": "connection", "message": "%s: %s" % (type(exc).__name__, exc)}


def _raise_error(err: Optional[Dict[str, Any]]) -> None:
    if not err:
        return
    kind = err.get("kind")
    if kind == "http":
        raise HTTPStatusError(int(err.get("status") or 500), err.get("body", ""), dict(err.get("headers") or {}))
    if kind == "cancelled":
        raise CancelledError("cancelled (as recorded)")
    if kind == "provider":
        raise ProviderError(err.get("message", "provider error"), err.get("status"), bool(err.get("retryable")))
    raise ConnectionError(err.get("message", "connection error (as recorded)"))


class RecordingHttp:
    """Wraps an ``HttpClient`` and appends every exchange to a :class:`Cassette`."""

    def __init__(self, inner: Any, cassette: Cassette) -> None:
        self.inner = inner
        self.cassette = cassette

    def _entry(self, call: str, url: str, body: Optional[Dict[str, Any]]) -> Dict[str, Any]:
        entry: Dict[str, Any] = {"call": call, "url": redact_url(url)}
        n = message_count(body)
        if n is not None:
            entry["messages"] = n
        self.cassette.interactions.append(entry)
        return entry

    def stream_sse(self, url: str, headers: Dict[str, str], body: Dict[str, Any],
                   cancel: Optional[CancelToken] = None) -> Iterator[Tuple[Optional[str], str]]:
        entry = self._entry("stream_sse", url, body)
        events: List[List[Any]] = []
        entry["events"] = events
        try:
            for event, data in self.inner.stream_sse(url, headers, body, cancel):
                events.append([event, data])
                yield event, data
        except BaseException as exc:
            if not isinstance(exc, GeneratorExit):
                entry["error"] = _error_entry(exc)
            raise

    def stream_lines(self, url: str, headers: Dict[str, str], body: Dict[str, Any],
                     cancel: Optional[CancelToken] = None) -> Iterator[str]:
        entry = self._entry("stream_lines", url, body)
        lines: List[str] = []
        entry["lines"] = lines
        try:
            for line in self.inner.stream_lines(url, headers, body, cancel):
                lines.append(line)
                yield line
        except BaseException as exc:
            if not isinstance(exc, GeneratorExit):
                entry["error"] = _error_entry(exc)
            raise

    def post_json(self, url: str, headers: Dict[str, str], body: Dict[str, Any], cancel: Optional[CancelToken] = None) -> Any:
        entry = self._entry("post_json", url, body)
        try:
            entry["response"] = self.inner.post_json(url, headers, body, cancel)
        except BaseException as exc:
            entry["error"] = _error_entry(exc)
            raise
        return entry["response"]

    def get_json(self, url: str, headers: Dict[str, str], cancel: Optional[CancelToken] = None) -> Any:
        entry = self._entry("get_json", url, None)
        try:
            entry["response"] = self.inner.get_json(url, headers, cancel)
        except BaseException as exc:
            entry["error"] = _error_entry(exc)
            raise
        return entry["response"]


class ReplayHttp:
    """Serves a cassette's responses in order. Raises :class:`CassetteError` when the run diverges."""

    offline = True  # sends nothing anywhere, so it needs no consent (see llm/consent.py)

    def __init__(self, cassette: Cassette) -> None:
        self.cassette = cassette
        self.position = 0

    @property
    def remaining(self) -> int:
        return len(self.cassette.interactions) - self.position

    def _next(self, call: str, url: str, body: Optional[Dict[str, Any]]) -> Dict[str, Any]:
        items = self.cassette.interactions
        n = self.position + 1
        if self.position >= len(items):
            raise CassetteError("the cassette has no response for request %d: the run went further than the "
                                "recording (%d requests)" % (n, len(items)))
        entry = items[self.position]
        self.position += 1
        if entry.get("call") != call or entry.get("url") != redact_url(url):
            raise CassetteError("request %d does not match the cassette: %s %s, recorded %s %s"
                                % (n, call, redact_url(url), entry.get("call"), entry.get("url")))
        count = message_count(body)
        if entry.get("messages") is not None and count is not None and count != entry["messages"]:
            raise CassetteError("request %d has %d messages but the recording had %d: the conversation went "
                                "differently" % (n, count, entry["messages"]))
        return entry

    def stream_sse(self, url: str, headers: Dict[str, str], body: Dict[str, Any],
                   cancel: Optional[CancelToken] = None) -> Iterator[Tuple[Optional[str], str]]:
        entry = self._next("stream_sse", url, body)
        for event, data in entry.get("events") or []:
            if cancel is not None:
                cancel.raise_if_cancelled()
            yield event, data
        _raise_error(entry.get("error"))

    def stream_lines(self, url: str, headers: Dict[str, str], body: Dict[str, Any],
                     cancel: Optional[CancelToken] = None) -> Iterator[str]:
        entry = self._next("stream_lines", url, body)
        for line in entry.get("lines") or []:
            if cancel is not None:
                cancel.raise_if_cancelled()
            yield line
        _raise_error(entry.get("error"))

    def post_json(self, url: str, headers: Dict[str, str], body: Dict[str, Any], cancel: Optional[CancelToken] = None) -> Any:
        entry = self._next("post_json", url, body)
        _raise_error(entry.get("error"))
        return entry.get("response")

    def get_json(self, url: str, headers: Dict[str, str], cancel: Optional[CancelToken] = None) -> Any:
        entry = self._next("get_json", url, None)
        _raise_error(entry.get("error"))
        return entry.get("response")


def cassette_path(folder: str, profile_slug: str, task_id: str, repeat: int) -> str:
    return os.path.join(folder, profile_slug, "%s-%d.json" % (task_id, repeat))


def find_cassettes(folder: str) -> List[str]:
    """Every cassette file below ``folder``, sorted."""
    out = []
    for dirpath, _dirs, names in os.walk(folder):
        for n in names:
            if n.endswith(".json"):
                out.append(os.path.join(dirpath, n))
    return sorted(out)
