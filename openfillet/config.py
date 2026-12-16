"""Persistent settings: provider profiles and copilot behaviour.

Stored as JSON in ``$XDG_CONFIG_HOME/openfillet/config.json`` (``~/.config/...``,
``%APPDATA%`` on Windows) for the desktop app and the CLI, and in
``<FreeCAD user data>/openfillet/config.json`` when running inside FreeCAD
(the add-on). ``OPENFILLET_CONFIG`` overrides the path.

API keys go to the operating system's secure storage (Keychain, Credential
Manager, Secret Service; see ``keystore.py``); the file keeps only a reference.
Without secure storage they stay in the file, which is written with owner-only
permissions. A profile can also name an environment variable (``api_key_env``),
which is read only after the user allowed that model service (``llm/consent.py``).

Saves are atomic and also write ``config.json.bak``. A file that cannot be read
is never overwritten: it is renamed ``config.json.damaged-<time>``, the backup is
used (and put back) if it is good, and the user is warned (stderr and
:func:`config_warning`, which the web app's pages show).
"""

from __future__ import annotations

import copy
import json
import os
import sys
import tempfile
import threading
import time
import uuid
from dataclasses import MISSING, asdict, dataclass, field, fields
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urlsplit

from . import keystore
from .llm import consent
from .llm.base import ProviderConfig
from .llm.presets import PRESETS_BY_ID, known_context_window


@dataclass
class Profile:
    id: str
    name: str
    kind: str
    model: str
    base_url: str = ""
    preset: str = "custom"
    api_key: str = ""
    api_key_env: str = ""
    max_tokens: int = 16000
    stream: bool = True
    timeout: float = 600.0
    options: Dict[str, Any] = field(default_factory=dict)
    extra_headers: Dict[str, str] = field(default_factory=dict)
    # Context window in tokens; 0 = automatic (from the model name or the preset). A smaller value makes
    # the copilot compact long conversations earlier, which keeps each request cheaper.
    context_window: int = 0

    @classmethod
    def from_preset(cls, preset_id: str, name: Optional[str] = None, model: Optional[str] = None) -> "Profile":
        p = PRESETS_BY_ID[preset_id]
        return cls(
            id=uuid.uuid4().hex[:8],
            name=name or p.label,
            kind=p.kind,
            model=model or p.model,
            base_url=p.base_url,
            preset=p.id,
            api_key_env=p.api_key_env,
            max_tokens=p.max_tokens,
            options=copy.deepcopy(p.options),
        )

    def to_provider_config(self) -> ProviderConfig:
        options = dict(self.options)
        if self.preset == "ollama" and "num_ctx" not in options:
            # Ollama ignores the context size on its OpenAI-compatible endpoint and silently cuts what does
            # not fit its default (often 4k tokens); with num_ctx the adapter uses the native API instead.
            options["num_ctx"] = self.effective_context_window
        return ProviderConfig(
            kind=self.kind,
            model=self.model,
            base_url=self.base_url,
            api_key=self.api_key,
            api_key_env=self.api_key_env,
            max_tokens=int(self.max_tokens),
            stream=bool(self.stream),
            timeout=float(self.timeout),
            extra_headers=dict(self.extra_headers),
            options=options,
        )

    @property
    def effective_context_window(self) -> int:
        """The profile's context window: its own setting (and an Ollama ``num_ctx`` option: the smaller of
        the two), else what the model name or preset says; 0 if unknown. For a local server (a preset that
        needs no key and names a window) the preset wins over the model name: the server allocates the
        context, and a model's full window is rarely what it gets."""
        own = [n for n in (_int(self.context_window), _int(self.options.get("num_ctx"))) if n > 0]
        if own:
            return min(own)
        preset = PRESETS_BY_ID.get(self.preset)
        if preset is not None and not preset.needs_key and preset.context_window:
            return preset.context_window
        known = known_context_window(self.model)
        if known:
            return known
        return preset.context_window if preset else 0

    @property
    def service_url(self) -> str:
        """The base URL requests go to (the protocol's default when ``base_url`` is empty)."""
        return consent.service_url(self.kind, self.base_url)

    @property
    def is_remote(self) -> bool:
        """True when requests leave this computer, so the user must allow the service first."""
        return consent.is_remote(self.service_url)

    @property
    def has_key(self) -> bool:
        """A key is saved, or the environment has one and the user allowed this service (the
        environment is not read before that)."""
        if self.api_key:
            return True
        if not self.api_key_env or not consent.allowed(self.service_url):
            return False
        return bool(os.environ.get(self.api_key_env))

    @property
    def env_key_pending(self) -> bool:
        """No saved key, and the environment variable may hold one, but it is not read until the user
        allows this service."""
        return bool(not self.api_key and self.api_key_env and not consent.allowed(self.service_url))

    @property
    def needs_key(self) -> bool:
        preset = PRESETS_BY_ID.get(self.preset)
        return preset.needs_key if preset else self.kind != "openai"


def endpoint_origin(kind: str, base_url: str) -> str:
    """The server a profile's requests (and its API key) go to: scheme, host and port of the base URL,
    or the protocol's default server when the URL is empty. Two profiles with the same origin may share
    a key; changing only the URL's path keeps it."""
    url = (base_url or "").strip()
    if not url:
        return "default:%s" % (kind or "").strip().lower()
    try:
        parts = urlsplit(url)
        scheme = parts.scheme.lower()
        port = parts.port or {"http": 80, "https": 443}.get(scheme)
        return "%s://%s:%s" % (scheme, (parts.hostname or "").lower(), port)
    except ValueError:  # e.g. a port that is not a number
        return url.lower()


def key_follows(old: Profile, kind: str, base_url: str) -> bool:
    """Whether ``old``'s saved API key may stay when the profile now uses ``kind`` and ``base_url``:
    only if the requests still go to the same server. A key typed for one server is never sent to another."""
    return endpoint_origin(old.kind, old.base_url) == endpoint_origin(kind, base_url)


def _int(value: Any) -> int:
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return 0


@dataclass
class Settings:
    profiles: List[Profile] = field(default_factory=list)
    active_profile: str = ""
    auto_approve_python: bool = False
    include_context: bool = True
    max_steps: int = 40
    custom_instructions: str = ""
    disabled_tools: List[str] = field(default_factory=list)
    show_thinking: bool = True
    open_panel_on_start: bool = False
    # Long conversations: compact automatically, keeping this many recent turns verbatim, when a request
    # would pass this share of the model's context window. Summaries use summary_profile ("" = the model
    # in use), which can be a cheaper model.
    context_management: bool = True
    keep_recent_turns: int = 6
    compact_threshold: float = 0.7
    summary_profile: str = ""
    # Cost control (docs/cost.md): budgets per request (turn), per day and per project, in US dollars
    # or tokens (0 = no limit), a warning at budget_warn_at of a limit; the loop guard; and the tool set
    # ("lean" sends the specialised tool groups only when the model asks for them).
    budget_turn_usd: float = 0.0
    budget_turn_tokens: int = 0
    budget_day_usd: float = 0.0
    budget_day_tokens: int = 0
    budget_project_usd: float = 0.0
    budget_project_tokens: int = 0
    budget_warn_at: float = 0.8
    loop_guard: bool = True
    tool_set: str = "full"
    # MCP server in the FreeCAD GUI (OpenFillet > MCP server)
    mcp_on_start: bool = False
    mcp_port: int = 8766
    mcp_allow_python: bool = False
    # Version history of each web/desktop project's model (undo, redo, restore): the oldest versions are
    # pruned past this many versions or this total size of the saved models (identical models are stored once).
    history_max_versions: int = 100
    history_max_mb: int = 1024

    # ------------------------------------------------------------------
    def active(self) -> Optional[Profile]:
        for p in self.profiles:
            if p.id == self.active_profile:
                return p
        return self.profiles[0] if self.profiles else None

    def get_profile(self, ref: str) -> Optional[Profile]:
        for p in self.profiles:
            if ref in (p.id, p.name):
                return p
        lowered = ref.lower()
        for p in self.profiles:
            if p.name.lower() == lowered or p.preset == lowered:
                return p
        return None

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "Settings":
        known = {f.name for f in fields(cls)}
        prof_fields = {f.name for f in fields(Profile)}
        kwargs = {k: v for k, v in data.items() if k in known and k != "profiles"}
        s = cls(**kwargs)
        for p in data.get("profiles", []):
            try:
                s.profiles.append(Profile(**{k: v for k, v in p.items() if k in prof_fields}))
            except TypeError:
                continue
        return s

    @classmethod
    def default(cls) -> "Settings":
        s = cls()
        for preset in ("anthropic", "openai", "gemini", "ollama"):
            s.profiles.append(Profile.from_preset(preset))
        # No remote service is chosen for the user: the default is the local one (Ollama).
        s.active_profile = s.profiles[-1].id
        return s


def _user_base(kind: str) -> str:
    """The per-user folder for ``kind`` ("config" or "data"), independent of FreeCAD."""
    home = os.path.expanduser("~")
    if os.name == "nt":
        if kind == "config":
            return os.environ.get("APPDATA") or os.path.join(home, ".config")
        return os.environ.get("LOCALAPPDATA") or os.environ.get("APPDATA") or home
    if kind == "config":
        return os.environ.get("XDG_CONFIG_HOME") or os.path.join(home, ".config")
    return os.environ.get("XDG_DATA_HOME") or os.path.join(home, ".local", "share")


def _freecad_user_dir() -> Optional[str]:
    try:
        import FreeCAD  # type: ignore

        return FreeCAD.getUserAppDataDir()
    except Exception:
        return None


# Until 0.1.0 the project was called CAD Copilot: these were its folders, in the same places.
OLD_APP_DIR, OLD_ADDON_DIR = "cad-copilot", "cad_copilot"


def _kept(new: str, old: str) -> str:
    """``new``, or ``old`` (the same file or folder under the project's former name) when only that exists:
    settings and projects made before the rename stay in use where they are."""
    return old if os.path.exists(old) and not os.path.exists(new) else new


def config_path(standalone: bool = False) -> str:
    """The settings file. ``standalone`` ignores FreeCAD's user data folder: the desktop app keeps
    its settings in its own folder, so they survive a FreeCAD upgrade."""
    env = os.environ.get("OPENFILLET_CONFIG")
    if env:
        return os.path.expanduser(env)
    base = None if standalone else _freecad_user_dir()
    if base:
        return _kept(os.path.join(base, "openfillet", "config.json"), os.path.join(base, OLD_ADDON_DIR, "config.json"))
    base = _user_base("config")
    return _kept(os.path.join(base, "openfillet", "config.json"), os.path.join(base, OLD_APP_DIR, "config.json"))


def data_dir(standalone: bool = False) -> str:
    """Where the web app keeps its projects.

    ``OPENFILLET_DATA`` overrides it. Otherwise ``<FreeCAD user data>/openfillet/projects`` when
    running inside FreeCAD, else ``$XDG_DATA_HOME/openfillet/projects`` (``~/.local/share/...``).
    ``standalone`` always picks the latter (the desktop app).
    """
    env = os.environ.get("OPENFILLET_DATA")
    if env:
        return os.path.abspath(os.path.expanduser(env))
    base = None if standalone else _freecad_user_dir()
    if base:
        return _kept(os.path.join(base, "openfillet", "projects"), os.path.join(base, OLD_ADDON_DIR, "projects"))
    base = _user_base("data")
    return _kept(os.path.join(base, "openfillet", "projects"), os.path.join(base, OLD_APP_DIR, "projects"))


def usage_path(app: str, standalone: bool = False) -> str:
    """The usage ledger (tokens and cost, for budgets) of the FreeCAD add-on (``app`` "freecad") or the
    CLI ("cli"), next to the settings file. The web app keeps one per project instead."""
    return os.path.join(os.path.dirname(os.path.abspath(config_path(standalone))), "usage-%s.json" % app)


def import_addon_settings(path: str) -> Optional[str]:
    """First start of the desktop app: copy the FreeCAD add-on's settings (model profiles, keys) to
    ``path`` if there are none there yet. Returns the file copied from, or None."""
    if os.path.exists(path):
        return None
    base = _freecad_user_dir()
    source = _kept(os.path.join(base, "openfillet", "config.json"),
                   os.path.join(base, OLD_ADDON_DIR, "config.json")) if base else ""
    if not source or not os.path.isfile(source) or os.path.abspath(source) == os.path.abspath(path):
        return None
    try:
        with open(source, "r", encoding="utf-8") as fh:
            data = json.load(fh)
        settings = Settings.from_dict(data)
    except (OSError, ValueError, TypeError, AttributeError):
        return None
    if not settings.profiles:
        return None
    keystore.fill_keys(settings.profiles, data, source)  # keys the add-on keeps in secure storage
    save_settings(settings, path)
    return source


# A damaged settings file is never overwritten: it is set aside as ``config.json.damaged-<time>`` and
# the last good version (``config.json.bak``, written by every save) is used instead, or the defaults.
BACKUP_SUFFIX = ".bak"
_io_lock = threading.RLock()
_warnings: Dict[str, str] = {}


def _expected_type(f: Any) -> Any:
    if f.default is not MISSING:
        return type(f.default)
    if f.default_factory is not MISSING:  # type: ignore[misc]
        return type(f.default_factory())  # type: ignore[misc]
    return str  # Profile's required fields (id, name, kind, model)


def _check_fields(cls: Any, data: Any, where: str) -> Dict[str, Any]:
    """``data`` without nulls; ValueError if it is not an object or a known field has the wrong type."""
    if not isinstance(data, dict):
        raise ValueError("%s is %s, not an object" % (where, type(data).__name__))
    out = {}
    for f in fields(cls):
        if f.name not in data or f.name == "profiles":
            continue
        value = data[f.name]
        if value is None:  # treated as "not set"
            continue
        expected = _expected_type(f)
        if expected is bool:
            ok = isinstance(value, bool)
        elif expected in (int, float):
            ok = isinstance(value, int if expected is int else (int, float)) and not isinstance(value, bool)
        else:
            ok = isinstance(value, expected)
        if not ok:
            raise ValueError("%s: %r should be %s, not %s" % (where, f.name, expected.__name__, type(value).__name__))
        out[f.name] = value
    for k, v in data.items():
        out.setdefault(k, v)
    return {k: v for k, v in out.items() if v is not None}


def settings_from_json(data: Any) -> Settings:
    """Settings from a parsed settings file; ValueError if the file's structure or types are wrong."""
    clean = _check_fields(Settings, data, "the settings")
    profiles = data.get("profiles", [])
    if profiles is None:
        profiles = []
    if not isinstance(profiles, list):
        raise ValueError("'profiles' should be a list, not %s" % type(profiles).__name__)
    clean["profiles"] = []
    for i, p in enumerate(profiles):
        p = _check_fields(Profile, p, "profile %d" % (i + 1))
        missing = [f.name for f in fields(Profile) if f.name not in p and f.default is MISSING
                   and f.default_factory is MISSING]  # type: ignore[misc]
        if missing:
            raise ValueError("profile %d has no %s" % (i + 1, ", ".join(missing)))
        clean["profiles"].append(p)
    return Settings.from_dict(clean)


def _read_settings_data(path: str) -> Tuple[Settings, Dict[str, Any]]:
    """The settings in ``path`` and the file as parsed (it holds the references to keys in secure storage);
    OSError or ValueError (with the reason) if it cannot be read."""
    with open(path, "r", encoding="utf-8") as fh:
        text = fh.read()
    if not text.strip():
        raise ValueError("the file is empty")
    data = json.loads(text)
    return settings_from_json(data), data


def _read_settings(path: str) -> Settings:
    """The settings in ``path`` (API keys as written in the file, not filled in from secure storage);
    OSError or ValueError (with the reason) if it cannot be read."""
    return _read_settings_data(path)[0]


def _read_json(path: str) -> Dict[str, Any]:
    """The file as parsed, or {} if it cannot be read (for the key references of the file being replaced)."""
    try:
        with open(path, "r", encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _write_atomic(path: str, data: bytes) -> None:
    """Write ``path`` (owner-only) through a temporary file in the same folder, so a crash or a full
    disk leaves either the old file or the new one, never half of one."""
    folder = os.path.dirname(os.path.abspath(path))
    fd, tmp = tempfile.mkstemp(prefix="." + os.path.basename(path) + ".", suffix=".tmp", dir=folder)
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        try:
            os.chmod(tmp, 0o600)
        except OSError:  # pragma: no cover - e.g. Windows
            pass
        os.replace(tmp, path)
    except BaseException:
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise
    if os.name != "nt":
        try:  # make the rename itself durable
            dfd = os.open(folder, os.O_RDONLY)
            try:
                os.fsync(dfd)
            finally:
                os.close(dfd)
        except OSError:  # pragma: no cover - file systems without directory fsync
            pass


def _set_aside(path: str) -> str:
    """Rename a damaged settings file to ``<path>.damaged-<time>`` (never overwriting); returns the new path."""
    stamp = time.strftime("%Y%m%d-%H%M%S")
    target = "%s.damaged-%s" % (path, stamp)
    n = 2
    while os.path.exists(target):
        target = "%s.damaged-%s-%d" % (path, stamp, n)
        n += 1
    os.rename(path, target)
    return target


def _warn(path: str, message: str) -> None:
    key = os.path.abspath(path)
    if _warnings.get(key) == message:  # e.g. a file that cannot be set aside, read again
        return
    _warnings[key] = message
    try:
        print("OpenFillet: WARNING: %s" % message, file=sys.stderr)
    except Exception:  # pragma: no cover - no usable stderr (e.g. pythonw)
        pass


def config_warning(path: Optional[str] = None) -> str:
    """What went wrong reading the settings file in this process ("" if nothing), for the user to see."""
    return _warnings.get(os.path.abspath(path or config_path()), "")


def _recover(path: str, error: Exception) -> Tuple[Settings, Dict[str, Any]]:
    """``path`` could not be read: set it aside and use the backup (restored in its place) or the defaults.
    Returns the settings and the backup file as parsed ({} when the defaults are used)."""
    reason = str(error) or type(error).__name__
    try:
        kept: Optional[str] = _set_aside(path)
    except OSError as exc:
        kept = None
        reason += "; it could not be set aside either (%s)" % exc
    backup = path + BACKUP_SUFFIX
    settings: Optional[Settings] = None
    data: Dict[str, Any] = {}
    if os.path.isfile(backup):
        try:
            settings, data = _read_settings_data(backup)
        except (OSError, ValueError, TypeError) as exc:
            reason += "; the backup %s could not be used either (%s)" % (backup, exc)
    if settings is not None and kept is not None:
        try:  # put the good version back in place, so the next start reads it
            with open(backup, "rb") as fh:
                _write_atomic(path, fh.read())
        except OSError:
            pass
    message = "The settings file %s could not be read (%s)." % (path, reason)
    if kept is not None:
        message += " It was kept as %s, so nothing in it is lost." % kept
    else:
        message += " It will not be overwritten until it can be read or set aside."
    if settings is not None:
        message += " The last good settings were restored from %s." % backup
    else:
        message += " Default settings are used: your model profiles and API keys may need to be restored from it."
    _warn(path, message)
    if settings is None or not settings.profiles:
        return Settings.default(), {}
    return settings, data


def load_settings(path: Optional[str] = None) -> Settings:
    """The settings in ``path``, with API keys from secure storage. Keys still written in the file
    are moved to secure storage (when there is one) and removed from the file. A file that cannot be
    read is set aside and the last good version is used (see :func:`_recover`)."""
    path = path or config_path()
    with _io_lock:
        if not os.path.exists(path):
            return Settings.default()
        try:
            s, data = _read_settings_data(path)
        except (OSError, ValueError, TypeError) as exc:
            s, data = _recover(path, exc)
    if not s.profiles:
        return Settings.default()
    notes = keystore.fill_keys(s.profiles, data, path)
    if keystore.has_plaintext_keys(data) and keystore.backend() is not None:
        try:
            notes += save_settings(s, path).key_notes  # type: ignore[attr-defined]
        except OSError as exc:  # read-only settings: keep using them as they are
            notes.append("could not move the API keys out of the settings file: %s" % exc)
    s.key_notes = notes  # type: ignore[attr-defined]
    return s


class _Saved(str):
    """The path ``save_settings`` wrote, with ``key_notes``: problems with secure key storage."""

    key_notes: List[str] = []


def save_settings(settings: Settings, path: Optional[str] = None) -> str:
    """Write the settings atomically, and a copy as ``<path>.bak`` (used if the file gets damaged). A file
    that cannot be read is set aside as ``<path>.damaged-<time>`` first: it is never silently overwritten."""
    path = path or config_path()
    folder = os.path.dirname(path)
    if folder:
        os.makedirs(folder, exist_ok=True)
    data = settings.to_dict()
    with _io_lock:
        warning = ""
        if os.path.exists(path):
            try:
                _read_settings(path)
            except (OSError, ValueError, TypeError) as exc:
                try:
                    kept = _set_aside(path)
                except OSError as err:
                    raise OSError("The settings file %s cannot be read (%s) and could not be set aside (%s); "
                                  "not overwriting it." % (path, exc, err))
                warning = ("The settings file %s could not be read (%s). It was kept as %s before saving "
                           "the new settings." % (path, exc, kept))
        notes = keystore.store_keys(data, _read_json(path), path)  # keys move to secure storage, if there is one
        text = json.dumps(data, indent=2).encode("utf-8")
        _write_atomic(path, text)
        _write_atomic(path + BACKUP_SUFFIX, text)
        if warning:
            _warn(path, warning)
        else:  # saved by the user after the warning (if any): it has served its purpose
            _warnings.pop(os.path.abspath(path), None)
    saved = _Saved(path)
    saved.key_notes = notes
    return saved
