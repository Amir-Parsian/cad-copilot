"""Persistent settings: provider profiles and copilot behaviour.

Stored as JSON in ``$XDG_CONFIG_HOME/cad-copilot/config.json`` (``~/.config/...``,
``%APPDATA%`` on Windows) for the desktop app and the CLI, and in
``<FreeCAD user data>/cad_copilot/config.json`` when running inside FreeCAD
(the add-on). ``CAD_COPILOT_CONFIG`` overrides the path.

API keys can be stored in the file (it is written with owner-only
permissions) or, preferably, read from an environment variable named in the
profile (``api_key_env``).
"""

from __future__ import annotations

import copy
import json
import os
import uuid
from dataclasses import asdict, dataclass, field, fields
from typing import Any, Dict, List, Optional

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
            options=dict(self.options),
        )

    @property
    def effective_context_window(self) -> int:
        """The profile's context window: its own setting, else what the model name or preset says; 0 if unknown."""
        try:
            own = int(self.context_window or 0)
        except (TypeError, ValueError):
            own = 0
        if own > 0:
            return own
        known = known_context_window(self.model)
        if known:
            return known
        preset = PRESETS_BY_ID.get(self.preset)
        return preset.context_window if preset else 0

    @property
    def has_key(self) -> bool:
        return bool(self.api_key or (self.api_key_env and os.environ.get(self.api_key_env)))

    @property
    def needs_key(self) -> bool:
        preset = PRESETS_BY_ID.get(self.preset)
        return preset.needs_key if preset else self.kind != "openai"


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
    # MCP server in the FreeCAD GUI (CAD Copilot > MCP server)
    mcp_on_start: bool = False
    mcp_port: int = 8766
    mcp_allow_python: bool = False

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
        s.active_profile = s.profiles[0].id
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


def config_path(standalone: bool = False) -> str:
    """The settings file. ``standalone`` ignores FreeCAD's user data folder: the desktop app keeps
    its settings in its own folder, so they survive a FreeCAD upgrade."""
    env = os.environ.get("CAD_COPILOT_CONFIG")
    if env:
        return os.path.expanduser(env)
    base = None if standalone else _freecad_user_dir()
    if base:
        return os.path.join(base, "cad_copilot", "config.json")
    return os.path.join(_user_base("config"), "cad-copilot", "config.json")


def data_dir(standalone: bool = False) -> str:
    """Where the web app keeps its projects.

    ``CAD_COPILOT_DATA`` overrides it. Otherwise ``<FreeCAD user data>/cad_copilot/projects`` when
    running inside FreeCAD, else ``$XDG_DATA_HOME/cad-copilot/projects`` (``~/.local/share/...``).
    ``standalone`` always picks the latter (the desktop app).
    """
    env = os.environ.get("CAD_COPILOT_DATA")
    if env:
        return os.path.abspath(os.path.expanduser(env))
    base = None if standalone else _freecad_user_dir()
    if base:
        return os.path.join(base, "cad_copilot", "projects")
    return os.path.join(_user_base("data"), "cad-copilot", "projects")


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
    source = os.path.join(base, "cad_copilot", "config.json") if base else ""
    if not source or not os.path.isfile(source) or os.path.abspath(source) == os.path.abspath(path):
        return None
    try:
        with open(source, "r", encoding="utf-8") as fh:
            settings = Settings.from_dict(json.load(fh))
    except (OSError, ValueError, TypeError):
        return None
    if not settings.profiles:
        return None
    save_settings(settings, path)
    return source


def load_settings(path: Optional[str] = None) -> Settings:
    path = path or config_path()
    if not os.path.exists(path):
        return Settings.default()
    try:
        with open(path, "r", encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError):
        return Settings.default()
    s = Settings.from_dict(data)
    if not s.profiles:
        s = Settings.default()
    return s


def save_settings(settings: Settings, path: Optional[str] = None) -> str:
    path = path or config_path()
    folder = os.path.dirname(path)
    if folder:
        os.makedirs(folder, exist_ok=True)
    tmp = path + ".tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        json.dump(settings.to_dict(), fh, indent=2)
    os.replace(tmp, path)
    try:
        os.chmod(path, 0o600)
    except OSError:  # pragma: no cover - e.g. Windows
        pass
    return path
