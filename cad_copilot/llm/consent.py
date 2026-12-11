"""Consent before anything goes to a remote model service.

The FreeCAD Addon Index requires that an AI add-on asks inside the app before any request reaches a
remote AI service (even one that only lists models), names the service and every kind of data it
sends, asks per service, and asks again when the service or the kinds of data change. It must not use
API keys it finds on the system (environment variables) for a service before that consent either.
See ``docs/addon-index.md``.

Here a *service* is the origin of a provider's base URL (``https://api.anthropic.com``). Endpoints on
this computer (``localhost``, ``127.0.0.0/8``, ``::1``) are not remote and need no consent; every other
host does, also one on the local network. Consent is stored per service, together with a fingerprint
of :data:`DATA_KINDS`: if a later version sends new kinds of data, the fingerprint changes and the
user is asked again.

Where it is enforced: every provider adapter sends its requests through ``Provider.http``, which
checks :func:`check` before each request (``base.py``), and ``ProviderConfig.resolved_api_key``
reads a key from the environment only for allowed services. The app, the add-on and the CLI ask
before they start a request, so the user sees a question instead of an error.

Where consent is kept: ``consent.json`` next to the settings file (owner-only permissions), so the
desktop app, the add-on and a CLI run with ``--config`` each have their own. Headless runs (CLI,
benchmark) can consent for one run with ``--allow-remote`` instead, or persistently with
``cad-copilot consent --grant PROFILE``.

Standard library only; nothing here imports FreeCAD or Qt.
"""

from __future__ import annotations

import hashlib
import ipaddress
import json
import os
import threading
import time
import urllib.parse
from typing import Any, Dict, Iterable, List, Optional

# What a model service receives from CAD Copilot. Shown in every consent question; its fingerprint is
# stored with each consent, so changing this list asks every user again.
DATA_KINDS = (
    "your messages and the conversation so far, including the copilot's replies and the tool calls it made",
    "the copilot's instructions (system prompt) with your custom instructions",
    "a summary of the open document and your selection: object names, labels, types, sizes, positions, "
    "dimensions, parameters and materials, and the faces and edges you picked",
    "tool results: measurements and geometry data, object properties, file names and paths, error messages "
    "and FreeCAD output, and the output of Python code you approved (which can include anything that code reads)",
    "the contents of text files the copilot reads with its tools (for example drawings it imports)",
    "screenshots of the 3D view: pictures the copilot renders to check its work, and views you attach",
    "summaries of older turns, when a long conversation is compacted",
    "the API key for this service, to sign in, and the model name; \"Fetch models\" sends only these, "
    "and \"Test connection\" adds one fixed test message",
)
NOT_SENT = ("Your CAD files (FCStd, STEP, STL and so on) are not uploaded as files, and no data goes to "
            "the makers of CAD Copilot.")
DATA_VERSION = hashlib.sha256("\n".join(DATA_KINDS).encode("utf-8")).hexdigest()[:12]

ALLOW_ENV = "CAD_COPILOT_ALLOW_REMOTE"  # headless runs only: service origins allowed for this process

# Base URLs the adapters use when a profile leaves the field empty.
_DEFAULT_URLS = {
    "anthropic": "https://api.anthropic.com",
    "gemini": "https://generativelanguage.googleapis.com/v1beta",
    "google": "https://generativelanguage.googleapis.com/v1beta",
}


def service_url(kind: str, base_url: str) -> str:
    """The base URL a provider of ``kind`` really talks to."""
    return (base_url or "").strip() or _DEFAULT_URLS.get((kind or "").lower(), "")


def origin(url: str) -> str:
    """``scheme://host[:port]`` of ``url``, lower case, default ports dropped; "" if it has no host."""
    try:
        parts = urllib.parse.urlsplit((url or "").strip())
        host = (parts.hostname or "").lower()
        port = parts.port
    except ValueError:
        return ""
    if not host:
        return ""
    scheme = (parts.scheme or "https").lower()
    if ":" in host:
        host = "[%s]" % host
    if port and not ((scheme == "https" and port == 443) or (scheme == "http" and port == 80)):
        return "%s://%s:%d" % (scheme, host, port)
    return "%s://%s" % (scheme, host)


def host_of(url: str) -> str:
    try:
        return (urllib.parse.urlsplit((url or "").strip()).hostname or "").lower()
    except ValueError:
        return ""


def is_local(url: str) -> bool:
    """True for endpoints on this computer: localhost, *.localhost and loopback addresses."""
    host = host_of(url)
    if not host:
        return False
    if host == "localhost" or host.endswith(".localhost"):
        return True
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return False
    mapped = getattr(ip, "ipv4_mapped", None)
    return bool(ip.is_loopback or (mapped is not None and mapped.is_loopback))


def is_remote(url: str) -> bool:
    """True when a request to ``url`` leaves this computer (and so needs consent). Unparsable URLs count
    as remote."""
    return not is_local(url)


def describe(url: str, label: str = "") -> Dict[str, Any]:
    """What a consent question shows: the service, its host and every kind of data sent."""
    return {
        "service": origin(url) or url,
        "host": host_of(url) or url,
        "label": label,
        "url": url,
        "data": list(DATA_KINDS),
        "not_sent": NOT_SENT,
        "data_version": DATA_VERSION,
    }


def question_text(info: Dict[str, Any]) -> str:
    """The consent question as plain text (CLI, and the add-on's dialog)."""
    who = "%s (%s)" % (info.get("label"), info["host"]) if info.get("label") else info["host"]
    lines = ["CAD Copilot is about to send data to %s, a model service outside this computer." % who,
             "Nothing is sent there until you allow it. It would receive:"]
    lines += ["  - " + d for d in info["data"]]
    lines.append(info["not_sent"])
    lines.append("The service's own terms and privacy policy apply to what it receives. You can withdraw "
                 "this permission in Settings.")
    return "\n".join(lines)


# ----------------------------------------------------------------------
# where consent is kept
# ----------------------------------------------------------------------

def path_for_config(config_file: str) -> str:
    """The consent file that belongs to a settings file."""
    return os.path.join(os.path.dirname(os.path.abspath(config_file)), "consent.json")


class ConsentStore:
    """Consent per service origin, kept in a JSON file (or only in memory when ``path`` is None).

    ``session`` holds services allowed for this process only (``--allow-remote``); ``assume_all``
    allows every service (tests only)."""

    def __init__(self, path: Optional[str] = None, session: Iterable[str] = (), assume_all: bool = False) -> None:
        self.path = path
        self.session = {origin(s) or s for s in session}
        self.assume_all = assume_all
        self._lock = threading.Lock()
        self._memory: Dict[str, Dict[str, Any]] = {}
        self._cache: Optional[Dict[str, Dict[str, Any]]] = None
        self._stamp: Any = None

    # -- file ---------------------------------------------------------------
    def _read(self) -> Dict[str, Dict[str, Any]]:
        if self.path is None:
            return self._memory
        try:
            st = os.stat(self.path)
            stamp = (st.st_mtime_ns, st.st_size)
        except OSError:
            self._cache, self._stamp = {}, None
            return {}
        if self._cache is not None and stamp == self._stamp:
            return self._cache
        try:
            with open(self.path, "r", encoding="utf-8") as fh:
                data = json.load(fh)
            services = data.get("services") if isinstance(data, dict) else None
            services = {k: v for k, v in (services or {}).items() if isinstance(v, dict)}
        except (OSError, ValueError):
            services = {}
        self._cache, self._stamp = services, stamp
        return services

    def _write(self, services: Dict[str, Dict[str, Any]]) -> None:
        if self.path is None:
            self._memory = services
            return
        folder = os.path.dirname(self.path)
        if folder:
            os.makedirs(folder, exist_ok=True)
        tmp = self.path + ".tmp"
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump({"version": 1, "services": services}, fh, indent=2)
        os.replace(tmp, self.path)
        try:
            os.chmod(self.path, 0o600)
        except OSError:  # pragma: no cover - e.g. Windows
            pass
        self._cache = None

    # -- queries ------------------------------------------------------------
    def allowed(self, url: str) -> bool:
        """True if requests to ``url`` may be made: a local endpoint, or a service the user allowed for
        the current kinds of data."""
        if not is_remote(url):
            return True
        if self.assume_all:
            return True
        key = origin(url)
        if not key:
            return False
        if key in self.session:
            return True
        with self._lock:
            entry = self._read().get(key)
        return bool(entry and entry.get("data") == DATA_VERSION)

    def grant(self, url: str, label: str = "") -> str:
        key = origin(url)
        if not key:
            raise ValueError("not a service URL: %r" % url)
        with self._lock:
            services = dict(self._read())
            services[key] = {"data": DATA_VERSION, "label": label or (services.get(key) or {}).get("label", ""),
                             "granted": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
            self._write(services)
        return key

    def revoke(self, service: str) -> bool:
        key = origin(service) or service
        with self._lock:
            services = dict(self._read())
            found = services.pop(key, None) is not None
            if found:
                self._write(services)
        self.session.discard(key)
        return found

    def entries(self) -> List[Dict[str, Any]]:
        """The services allowed in the file, for Settings (``current``: for the data sent now)."""
        with self._lock:
            services = dict(self._read())
        return [{"service": k, "host": host_of(k), "label": v.get("label", ""), "granted": v.get("granted", ""),
                 "current": v.get("data") == DATA_VERSION} for k, v in sorted(services.items())]


_store: Optional[ConsentStore] = None
_store_lock = threading.Lock()


def configure(config_file: Optional[str] = None, session: Iterable[str] = ()) -> ConsentStore:
    """Use the consent file that belongs to ``config_file`` (default: the settings file in use) in this
    process. ``session``: services allowed for this process only."""
    global _store
    if not config_file:
        from ..config import config_path

        config_file = config_path()
    store = ConsentStore(path_for_config(config_file), session)
    with _store_lock:
        if _store is not None:  # keep what this process was allowed already
            store.session |= _store.session
            store.assume_all = _store.assume_all
        _store = store
    return store


def set_store(store: Optional[ConsentStore]) -> Optional[ConsentStore]:
    """Replace the process's store (tests); returns the previous one."""
    global _store
    with _store_lock:
        previous, _store = _store, store
    return previous


def store() -> ConsentStore:
    with _store_lock:
        current = _store
    return current if current is not None else configure()


def allow_for_process(urls: Iterable[str]) -> List[str]:
    """Allow these services for this process only (headless ``--allow-remote``)."""
    s = store()
    keys = [origin(u) for u in urls if origin(u)]
    s.session.update(keys)
    return keys


def allow_from_environment() -> List[str]:
    """Headless worker processes (benchmark runs) inherit ``--allow-remote`` through ``ALLOW_ENV``."""
    value = os.environ.get(ALLOW_ENV, "")
    return allow_for_process(value.split()) if value.strip() else []


def allowed(url: str) -> bool:
    return store().allowed(url)


def check(url: str, label: str = "") -> None:
    """Raise :class:`~cad_copilot.llm.base.ConsentRequired` unless a request to ``url`` is allowed."""
    if not allowed(url):
        from .base import ConsentRequired

        raise ConsentRequired(describe(url, label))


def profile_service(profile: Any) -> str:
    """The URL a :class:`~cad_copilot.config.Profile` (or ProviderConfig) talks to."""
    return service_url(getattr(profile, "kind", ""), getattr(profile, "base_url", ""))


def profile_needs_consent(profile: Any) -> bool:
    return not allowed(profile_service(profile))


def profile_question(profile: Any) -> Dict[str, Any]:
    return describe(profile_service(profile), getattr(profile, "name", "") or "")
