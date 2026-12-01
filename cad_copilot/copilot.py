"""Wiring: build an :class:`Agent` from settings (used by the GUI and the CLI)."""

from __future__ import annotations

from typing import Any, Callable, Optional

from .agent.agent import Agent, AgentSettings, Approver
from .agent.context import document_context, freecad_version
from .agent.prompts import build_system_prompt
from .config import Profile, Settings
from .llm import create_provider
from .llm.base import Provider
from .tools import build_registry
from .tools.fc import FreeCADContext


def make_provider(profile: Profile) -> Provider:
    return create_provider(profile.to_provider_config())


def agent_settings(settings: Settings) -> AgentSettings:
    return AgentSettings(
        max_steps=int(settings.max_steps),
        include_context=bool(settings.include_context),
        auto_approve_risky=bool(settings.auto_approve_python),
        disabled_tools=tuple(settings.disabled_tools),
    )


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
    return Agent(
        make_provider(profile),
        registry,
        ctx,
        system,
        agent_settings(settings),
        executor=executor,
        approver=approver,
        context_builder=builder,
    )


def apply_settings(agent: Agent, settings: Settings, profile: Optional[Profile] = None) -> None:
    """Update a live agent after the settings changed (keeps the conversation)."""
    profile = profile or settings.active()
    if profile is not None:
        agent.provider = make_provider(profile)
    agent.settings = agent_settings(settings)
    agent.system_prompt = build_system_prompt(freecad_version(agent.ctx.App), settings.custom_instructions)
    agent.registry = build_registry(settings.disabled_tools)
