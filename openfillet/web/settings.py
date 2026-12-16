"""Settings over HTTP: what the page's Settings dialog reads and writes.

The page never receives an API key. A profile says only whether a key is saved
(``has_saved_key``) or comes from the environment (``env_key``; the environment
is read only once the user allowed the profile's service, until then
``env_pending``). When the page sends a profile without ``api_key``, the saved
key stays; an empty string removes it. The saved key stays only while the
profile's base URL points to the same server (scheme, host and port): a profile
moved to another server drops it, so the key is never sent anywhere the user did
not type it for.

Running the copilot's Python without asking (``auto_approve_python``) can be
switched off here but not on: that takes the settings file (or the FreeCAD
add-on's own Settings dialog), so nobody who gets hold of the page or its API
can quietly remove the approval prompt.

Nothing here imports FreeCAD.
"""

from __future__ import annotations

import copy
import json
import re
from dataclasses import fields
from typing import Any, Dict, Iterable, List, Optional

from .. import keystore
from ..config import Profile, Settings, key_follows
from ..llm import PROVIDER_KINDS, consent
from ..llm.presets import PRESETS, PRESETS_BY_ID
from . import consent_api
from .store import StoreError

_PROFILE_ID = re.compile(r"^[0-9a-f]{8}$")
_ENV_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,99}$")
_URL = re.compile(r"^https?://[^\s]+$", re.IGNORECASE)
MAX_PROFILES = 50
MAX_JSON_FIELD = 20000
MAX_INSTRUCTIONS = 20000

# Settings the page edits; the others (the FreeCAD panel's own) keep their values.
_BOOLS = ("include_context", "context_management", "loop_guard")
# Budgets (docs/cost.md): name -> (what the page calls it, largest value, whole number)
_BUDGETS = {
    "budget_turn_usd": ("the budget per request", 100000.0, False),
    "budget_turn_tokens": ("the token budget per request", 1e10, True),
    "budget_day_usd": ("the daily budget", 100000.0, False),
    "budget_day_tokens": ("the daily token budget", 1e11, True),
    "budget_project_usd": ("the project budget", 1000000.0, False),
    "budget_project_tokens": ("the project token budget", 1e12, True),
}
_PROFILE_FIELDS = [f.name for f in fields(Profile) if f.name != "api_key"]


def profile_public(p: Profile) -> Dict[str, Any]:
    preset = PRESETS_BY_ID.get(p.preset)
    data = {name: copy.deepcopy(getattr(p, name)) for name in _PROFILE_FIELDS}
    data.update({
        "has_saved_key": bool(p.api_key),
        "env_key": bool(not p.api_key and p.has_key),  # has_key reads the environment only after consent
        "env_pending": p.env_key_pending,
        "needs_key": p.needs_key,
        "ready": bool(p.has_key or not p.needs_key or p.env_key_pending),
        "note": preset.note if preset else "",
        "remote": p.is_remote,
        "service": consent.origin(p.service_url),
        "allowed": not p.is_remote or consent.allowed(p.service_url),
    })
    return data


def public_settings(settings: Settings, tools: Iterable[Any] = (), path: str = "", writable: bool = True) -> Dict[str, Any]:
    """The settings as the page sees them (no API keys)."""
    active = settings.active()
    threshold = float(settings.compact_threshold or 0.7)
    out = {
        "path": path,
        "writable": writable,
        "active_profile": active.id if active is not None else "",
        "profiles": [profile_public(p) for p in settings.profiles],
        "auto_approve_python": bool(settings.auto_approve_python),
        "include_context": bool(settings.include_context),
        "max_steps": int(settings.max_steps),
        "custom_instructions": settings.custom_instructions,
        "disabled_tools": list(settings.disabled_tools),
        "context_management": bool(settings.context_management),
        "keep_recent_turns": int(settings.keep_recent_turns),
        "compact_threshold": threshold / 100.0 if threshold > 1 else threshold,
        "summary_profile": settings.summary_profile,
        "key_storage": dict(keystore.status(), problems=list(getattr(settings, "key_notes", None) or [])),
        "consent": consent_api.public(),
        "loop_guard": bool(settings.loop_guard),
        "tool_set": settings.tool_set if settings.tool_set in ("full", "lean") else "full",
        "budget_warn_at": float(settings.budget_warn_at or 0.8),
        "kinds": list(PROVIDER_KINDS),
        "presets": [
            {"id": p.id, "label": p.label, "kind": p.kind, "base_url": p.base_url, "model": p.model,
             "api_key_env": p.api_key_env, "needs_key": p.needs_key, "note": p.note, "max_tokens": p.max_tokens,
             "options": copy.deepcopy(p.options), "context_window": p.context_window}
            for p in PRESETS
        ],
        "tools": [
            {"name": t.name, "summary": (t.description.strip().splitlines() or [""])[0], "approval": bool(t.risky)}
            for t in tools
        ],
    }
    for name in _BUDGETS:
        out[name] = getattr(settings, name) or 0
    return out


# ----------------------------------------------------------------------
# checking what the page sends
# ----------------------------------------------------------------------

def _text(value: Any, what: str, limit: int, required: bool = False) -> str:
    if value is None:
        value = ""
    if not isinstance(value, str):
        raise StoreError("%s must be text" % what)
    value = value.strip()
    if required and not value:
        raise StoreError("%s is required" % what)
    if len(value) > limit:
        raise StoreError("%s is too long (at most %d characters)" % (what, limit))
    return value


def _number(value: Any, what: str, low: float, high: float, integer: bool = True) -> Any:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise StoreError("%s must be a number" % what)
    if integer and float(value) != int(value):
        raise StoreError("%s must be a whole number" % what)
    if not low <= value <= high:
        raise StoreError("%s must be between %g and %g" % (what, low, high))
    return int(value) if integer else float(value)


def _bool(value: Any, what: str) -> bool:
    if not isinstance(value, bool):
        raise StoreError("%s must be true or false" % what)
    return value


def _json_object(value: Any, what: str, strings_only: bool = False) -> Dict[str, Any]:
    if value is None:
        return {}
    if not isinstance(value, dict):
        raise StoreError("%s must be a JSON object, for example {}" % what)
    if strings_only and not all(isinstance(v, str) for v in value.values()):
        raise StoreError("%s must map names to text values" % what)
    if len(json.dumps(value)) > MAX_JSON_FIELD:
        raise StoreError("%s is too large" % what)
    return copy.deepcopy(value)


def profile_from_json(data: Any, saved: Optional[Profile] = None) -> Profile:
    """A profile sent by the page, checked. ``saved`` is the stored profile with the same id: it
    supplies the API key when the page sent none (unless the profile now points to another server),
    and the fields the page left out."""
    if not isinstance(data, dict):
        raise StoreError("each profile must be an object")
    pid = data.get("id")
    if not isinstance(pid, str) or not _PROFILE_ID.match(pid):
        raise StoreError("a profile id must be 8 hexadecimal characters")
    base = saved if saved is not None else Profile(id=pid, name="", kind="openai", model="")

    def get(name: str) -> Any:
        return data[name] if name in data else getattr(base, name)

    name = _text(get("name"), "the profile name", 80, required=True)
    what = "%s: " % name
    kind = _text(get("kind"), what + "the protocol", 20, required=True).lower()
    if kind not in PROVIDER_KINDS:
        raise StoreError("%sthe protocol must be one of %s" % (what, ", ".join(PROVIDER_KINDS)))
    base_url = _text(get("base_url"), what + "the base URL", 500)
    if base_url and not _URL.match(base_url):
        raise StoreError("%sthe base URL must start with http:// or https://" % what)
    env = _text(get("api_key_env"), what + "the key environment variable", 100)
    if env and not _ENV_NAME.match(env):
        raise StoreError("%sthe key environment variable must be a name such as ANTHROPIC_API_KEY" % what)
    preset = _text(get("preset"), what + "the preset", 40) or "custom"
    profile = Profile(
        id=pid,
        name=name,
        kind=kind,
        model=_text(get("model"), what + "the model", 200, required=True),
        base_url=base_url,
        preset=preset if preset in PRESETS_BY_ID else "custom",
        api_key=base.api_key,
        api_key_env=env,
        max_tokens=_number(get("max_tokens"), what + "max output tokens", 256, 1000000),
        stream=_bool(get("stream"), what + "stream"),
        timeout=_number(get("timeout"), what + "the timeout", 5, 3600, integer=False),
        options=_json_object(get("options"), what + "the options"),
        extra_headers=_json_object(get("extra_headers"), what + "the extra headers", strings_only=True),
        context_window=_number(get("context_window") or 0, what + "the context window", 0, 10000000),
    )
    if saved is not None and not key_follows(saved, kind, base_url):
        profile.api_key = ""  # the saved key was typed for another server: never send it to this one
    if data.get("api_key") is not None:  # absent or null: keep the saved key
        profile.api_key = _text(data["api_key"], what + "the API key", 2000)
    return profile


def apply_update(settings: Settings, data: Any, tool_names: Iterable[str] = ()) -> Settings:
    """``settings`` changed by what the page sent, as a new object. Raises StoreError (400) on bad input."""
    if not isinstance(data, dict):
        raise StoreError("expected a JSON object")
    new = copy.deepcopy(settings)

    if "profiles" in data:
        raw = data["profiles"]
        if not isinstance(raw, list) or not raw:
            raise StoreError("keep at least one model profile")
        if len(raw) > MAX_PROFILES:
            raise StoreError("at most %d model profiles" % MAX_PROFILES)
        saved = {p.id: p for p in settings.profiles}
        profiles: List[Profile] = []
        for item in raw:
            p = profile_from_json(item, saved.get(item.get("id")) if isinstance(item, dict) else None)
            if any(p.id == q.id for q in profiles):
                raise StoreError("two profiles share the id %s" % p.id)
            profiles.append(p)
        new.profiles = profiles
    ids = {p.id for p in new.profiles}

    if "active_profile" in data:
        new.active_profile = _text(data["active_profile"], "the default profile", 40)
    if new.active_profile not in ids:
        new.active_profile = new.profiles[0].id
    if "summary_profile" in data:
        new.summary_profile = _text(data["summary_profile"], "the summary profile", 80)
    if new.summary_profile and new.get_profile(new.summary_profile) is None:
        new.summary_profile = ""

    for name in _BOOLS:
        if name in data:
            setattr(new, name, _bool(data[name], name))
    if "auto_approve_python" in data:
        value = _bool(data["auto_approve_python"], "auto_approve_python")
        if value and not settings.auto_approve_python:
            raise StoreError("Running Python without asking cannot be switched on here. Set "
                             "\"auto_approve_python\": true in the settings file instead.", 403)
        new.auto_approve_python = value
    if "max_steps" in data:
        new.max_steps = _number(data["max_steps"], "max model calls per request", 1, 500)
    if "keep_recent_turns" in data:
        new.keep_recent_turns = _number(data["keep_recent_turns"], "recent turns kept", 1, 50)
    if "compact_threshold" in data:
        value = _number(data["compact_threshold"], "the compaction threshold", 0.2, 95, integer=False)
        value = value / 100.0 if value > 1 else value
        if not 0.2 <= value <= 0.95:
            raise StoreError("the compaction threshold must be between 20% and 95%")
        new.compact_threshold = value
    for name, (what, high, integer) in _BUDGETS.items():
        if name in data:
            setattr(new, name, _number(data[name] or 0, what, 0, high, integer=integer))
    if "budget_warn_at" in data:
        value = _number(data["budget_warn_at"], "the budget warning level", 0.1, 100, integer=False)
        value = value / 100.0 if value > 1 else value
        new.budget_warn_at = min(max(value, 0.1), 1.0)
    if "tool_set" in data:
        if data["tool_set"] not in ("full", "lean"):
            raise StoreError("the tool set must be full or lean")
        new.tool_set = data["tool_set"]
    if "custom_instructions" in data:
        value = data["custom_instructions"]
        if not isinstance(value, str) or len(value) > MAX_INSTRUCTIONS:
            raise StoreError("custom instructions must be text of at most %d characters" % MAX_INSTRUCTIONS)
        new.custom_instructions = value
    if "disabled_tools" in data:
        value = data["disabled_tools"]
        if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
            raise StoreError("disabled_tools must be a list of tool names")
        known = set(tool_names)
        new.disabled_tools = sorted({v for v in value if not known or v in known})
    return new
