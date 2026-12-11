"""Wiring: build an :class:`Agent` from settings (used by the GUI, the CLI and the web app)."""

from __future__ import annotations

from typing import Any, Callable, Optional, Tuple

from .agent.agent import Agent, AgentSettings, Approver
from .agent.context import document_context, freecad_version
from .agent.prompts import build_system_prompt
from .config import Profile, Settings
from .llm import consent, create_provider
from .llm.base import Provider
from .tools import build_registry
from .tools.fc import FreeCADContext


def make_provider(profile: Profile) -> Provider:
    return create_provider(profile.to_provider_config())


def agent_settings(settings: Settings, profile: Optional[Profile] = None) -> AgentSettings:
    threshold = float(settings.compact_threshold or 0.7)
    if threshold > 1:  # written as a percentage
        threshold /= 100.0
    return AgentSettings(
        max_steps=int(settings.max_steps),
        include_context=bool(settings.include_context),
        auto_approve_risky=bool(settings.auto_approve_python),
        disabled_tools=tuple(settings.disabled_tools),
        context_management=bool(settings.context_management),
        context_window=profile.effective_context_window if profile is not None else 0,
        compact_threshold=threshold,
        keep_recent_turns=max(1, int(settings.keep_recent_turns or 1)),
    )


def summary_provider(settings: Settings, factory: Callable[[Profile], Provider] = make_provider
                     ) -> Tuple[Optional[Provider], int]:
    """The provider for conversation summaries and its context window, if the settings name a usable one
    (None: summaries use the model in use). A summary model on a service the user has not allowed is
    not used: the summaries then go to the model in use."""
    ref = (settings.summary_profile or "").strip()
    profile = settings.get_profile(ref) if ref else None
    if profile is None or consent.profile_needs_consent(profile) or (profile.needs_key and not profile.has_key):
        return None, 0  # summaries never go to a service the user has not allowed
    return factory(profile), profile.effective_context_window


def create_agent(
    settings: Settings,
    profile: Optional[Profile] = None,
    gui: Optional[bool] = None,
    executor: Any = None,
    approver: Optional[Approver] = None,
    tool_context: Optional[FreeCADContext] = None,
    environment: str = "",
) -> Agent:
    """``environment`` describes where the copilot runs; it is added to the system prompt."""
    profile = profile or settings.active()
    if profile is None:
        raise ValueError("no provider profile configured")
    ctx = tool_context or FreeCADContext(gui)
    registry = build_registry(settings.disabled_tools)
    system = build_system_prompt(freecad_version(ctx.App), settings.custom_instructions, environment)
    builder: Callable[[], str] = lambda: document_context(ctx)
    agent = Agent(
        make_provider(profile),
        registry,
        ctx,
        system,
        agent_settings(settings, profile),
        executor=executor,
        approver=approver,
        context_builder=builder,
    )
    agent.summary_provider, agent.summary_window = summary_provider(settings)
    return agent


def apply_settings(agent: Agent, settings: Settings, profile: Optional[Profile] = None) -> None:
    """Update a live agent after the settings changed (keeps the conversation)."""
    profile = profile or settings.active()
    if profile is not None:
        agent.provider = make_provider(profile)
    agent.settings = agent_settings(settings, profile)
    agent.system_prompt = build_system_prompt(freecad_version(agent.ctx.App), settings.custom_instructions)
    agent.registry = build_registry(settings.disabled_tools)
    agent.summary_provider, agent.summary_window = summary_provider(settings)
