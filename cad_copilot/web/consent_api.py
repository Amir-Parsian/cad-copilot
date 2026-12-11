"""Consent for remote model services in the app and the web server (see ``llm/consent.py``).

The server refuses to start anything that would reach a remote service the user has not allowed
(chat turns, compaction, "Fetch models", "Test connection") with HTTP 428 and a ``consent`` object:
which service and what it would receive. The page asks (``static/consent.js``), records the answer
with ``POST /api/consent`` and repeats the request. The check is here, on the server, and again in
every provider (``llm/base.py``), so a page that skips the question still sends nothing.

Nothing here imports FreeCAD.
"""

from __future__ import annotations

from typing import Any, Dict

from ..llm import consent
from .store import StoreError


class ConsentNeeded(StoreError):
    """HTTP 428: the user has to allow this service first; ``payload`` goes into the JSON reply."""

    status = 428

    def __init__(self, info: Dict[str, Any]) -> None:
        who = "%s (%s)" % (info.get("label"), info["host"]) if info.get("label") else info["host"]
        super().__init__("Allow CAD Copilot to send data to %s first. Nothing was sent." % who, 428)
        self.payload = {"consent": info}


def require(profile: Any) -> None:
    """Raise :class:`ConsentNeeded` unless ``profile``'s service is local or allowed."""
    if profile is not None and consent.profile_needs_consent(profile):
        raise ConsentNeeded(consent.profile_question(profile))


def public() -> Dict[str, Any]:
    """The allowed services and what any service receives, for Settings."""
    return {"services": consent.store().entries(), "data": list(consent.DATA_KINDS),
            "not_sent": consent.NOT_SENT, "data_version": consent.DATA_VERSION}


def grant(data: Any) -> Dict[str, Any]:
    """The user allowed a service in the page: ``{url, label, data_version}``."""
    if not isinstance(data, dict):
        raise StoreError("expected {url, data_version}")
    url = data.get("url")
    if not isinstance(url, str) or not consent.origin(url):
        raise StoreError("the service URL is missing or not valid")
    if data.get("data_version") != consent.DATA_VERSION:
        raise StoreError("What CAD Copilot sends has changed since the question was shown; please answer it again.",
                         409)
    label = data.get("label") if isinstance(data.get("label"), str) else ""
    if consent.is_remote(url):
        consent.store().grant(url, label[:80])
    return public()


def revoke(data: Any) -> Dict[str, Any]:
    service = data.get("service") if isinstance(data, dict) else None
    if not isinstance(service, str) or not service:
        raise StoreError("expected {service}")
    consent.store().revoke(service)
    return public()
