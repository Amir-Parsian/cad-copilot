"""Wiring: build an :class:`Agent` from settings (used by the GUI, the CLI and the web app)."""

from __future__ import annotations

from typing import Any, Callable, Optional, Tuple

from .agent.agent import Agent, AgentSettings, Approver
from .agent.guard import GuardSettings
from .agent.usage import Budget, CostMeter, UsageLedger
from .agent.context import document_context, freecad_version
from .agent.prompts import build_system_prompt
from .config import Profile, Settings
from .llm import consent, create_provider
from .llm.base import Provider
from .llm.pricing import profile_price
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
        tool_set="lean" if settings.tool_set == "lean" else "full",
        guard=GuardSettings(enabled=bool(settings.loop_guard)),
    )


def budget_from(settings: Settings) -> Budget:
    def num(name: str) -> float:
        try:
            return max(0.0, float(getattr(settings, name) or 0))
        except (TypeError, ValueError):
            return 0.0

    warn = num("budget_warn_at") or 0.8
    return Budget(turn_usd=num("budget_turn_usd"), turn_tokens=int(num("budget_turn_tokens")),
                  day_usd=num("budget_day_usd"), day_tokens=int(num("budget_day_tokens")),
                  project_usd=num("budget_project_usd"), project_tokens=int(num("budget_project_tokens")),
                  warn_at=warn / 100.0 if warn > 1 else warn)


def configure_meter(agent: Agent, settings: Settings, profile: Optional[Profile],
                    ledger: Optional[UsageLedger] = None) -> CostMeter:
    """Set the agent's prices and budgets from the settings (keeping its ledger unless one is given)."""
    meter = agent.meter
    if ledger is not None and meter.ledger is not ledger:
        meter = agent.meter = CostMeter(ledger=ledger)
    meter.price = profile_price(profile) if profile is not None else None
    meter.model = profile.model if profile is not None else ""
    meter.budget = budget_from(settings)
    ref = (settings.summary_profile or "").strip()
    summary = settings.get_profile(ref) if ref else None
    agent.summary_price = profile_price(summary) if summary is not None else "default"
    return meter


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
    ledger: Optional[UsageLedger] = None,
) -> Agent:
    """``environment`` describes where the copilot runs; it is added to the system prompt. ``ledger``
    keeps the usage totals that day and project budgets count (default: in memory only)."""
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
    configure_meter(agent, settings, profile, ledger)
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
    configure_meter(agent, settings, profile)
