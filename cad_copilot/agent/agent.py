"""The agent loop: model <-> tools until the model is done.

The loop is UI-agnostic. It reports progress through ``on_event`` callbacks
and runs every FreeCAD interaction through an *executor*, so the GUI can run
the model in a worker thread while tool calls execute on FreeCAD's main
thread (FreeCAD is not thread-safe).

History is append-only: earlier messages are never edited. That keeps
provider-side prompt caches valid and is required by providers that bind
reasoning state to the exact conversation.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional, Sequence

from ..llm.base import ContextLengthError, Provider, ProviderError
from ..llm.http import CancelledError, CancelToken
from ..llm.types import (
    STOP_MAX_TOKENS,
    STOP_REFUSAL,
    ChatRequest,
    ChatResponse,
    ImageBlock,
    Message,
    StreamEvent,
    TextBlock,
    ToolCall,
    ToolResult,
    Usage,
)
from ..tools.registry import ToolContext, ToolError, ToolRegistry


class DirectExecutor:
    """Runs callables in the calling thread (headless use)."""

    def call(self, fn: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
        return fn(*args, **kwargs)


@dataclass
class AgentSettings:
    max_steps: int = 40  # model calls per user turn
    max_tokens: Optional[int] = None  # override the profile's output limit
    include_context: bool = True  # prepend <freecad_context> to user turns
    auto_approve_risky: bool = False  # run risky tools (run_python) without asking
    provider_retries: int = 2  # extra attempts on retryable provider errors
    disabled_tools: Sequence[str] = ()


@dataclass
class AgentEvent:
    """kind: text | thinking | tool_call_start | tool_start | tool_end | assistant_message |
    usage | retry | status | error | turn_end"""

    kind: str
    data: Dict[str, Any] = field(default_factory=dict)


@dataclass
class TurnResult:
    status: str  # done | cancelled | max_steps | refusal | error
    text: str = ""
    error: Optional[str] = None
    steps: int = 0
    tool_calls: int = 0


EventCallback = Callable[[AgentEvent], None]
Approver = Callable[[str, Dict[str, Any]], bool]


class Agent:
    def __init__(
        self,
        provider: Provider,
        registry: ToolRegistry,
        tool_context: ToolContext,
        system_prompt: str,
        settings: Optional[AgentSettings] = None,
        executor: Any = None,
        approver: Optional[Approver] = None,
        context_builder: Optional[Callable[[], str]] = None,
    ) -> None:
        self.provider = provider
        self.registry = registry
        self.ctx = tool_context
        self.system_prompt = system_prompt
        self.settings = settings or AgentSettings()
        self.executor = executor or DirectExecutor()
        self.approver = approver
        self.context_builder = context_builder
        self.messages: List[Message] = []
        self.usage = Usage()
        self.last_usage = Usage()

    # ------------------------------------------------------------------
    def reset(self) -> None:
        self.messages = []
        self.usage = Usage()
        self.last_usage = Usage()
        if hasattr(self.ctx, "python_namespace"):
            self.ctx.python_namespace = None

    def tool_specs(self):
        specs = self.registry.specs(gui_available=getattr(self.ctx, "view_available", self.ctx.gui_available))
        disabled = set(self.settings.disabled_tools)
        if not self.provider.supports_images:
            disabled.add("capture_view")
        return [s for s in specs if s.name not in disabled]

    # ------------------------------------------------------------------
    def run(
        self,
        user_text: str,
        images: Sequence[ImageBlock] = (),
        on_event: Optional[EventCallback] = None,
        cancel: Optional[CancelToken] = None,
    ) -> TurnResult:
        emit = on_event or (lambda e: None)
        cancel = cancel or CancelToken()
        if hasattr(self.ctx, "begin_turn"):
            self.executor.call(self.ctx.begin_turn)

        blocks: List[Any] = []
        if self.settings.include_context and self.context_builder is not None:
            try:
                blocks.append(TextBlock(self.executor.call(self.context_builder)))
            except Exception as exc:  # context is helpful, not essential
                blocks.append(TextBlock("<freecad_context>unavailable: %s</freecad_context>" % exc))
        blocks.append(TextBlock(user_text))
        if self.provider.supports_images:
            blocks.extend(images)
        self._append_user(blocks)

        tools = self.tool_specs()
        result = TurnResult("done")
        for step in range(self.settings.max_steps):
            if cancel.cancelled:
                result.status = "cancelled"
                break
            result.steps = step + 1
            emit(AgentEvent("status", {"state": "thinking", "step": step + 1}))
            streamed: List[str] = []
            try:
                resp = self._generate(tools, emit, cancel, streamed)
            except CancelledError:
                self._append_interrupted("".join(streamed))
                result.status = "cancelled"
                break
            except ContextLengthError as exc:
                result.status, result.error = "error", "The conversation is too long for this model (%s). Start a new chat." % exc
                emit(AgentEvent("error", {"message": result.error}))
                break
            except ProviderError as exc:
                result.status, result.error = "error", str(exc)
                emit(AgentEvent("error", {"message": str(exc)}))
                break

            self.messages.append(resp.message)
            self.last_usage = resp.usage
            self.usage.add(resp.usage)
            emit(AgentEvent("usage", {"turn": resp.usage, "total": self.usage, "model": resp.model}))
            emit(AgentEvent("assistant_message", {"message": resp.message, "stop_reason": resp.stop_reason}))
            if resp.message.text:
                result.text = resp.message.text

            if resp.stop_reason == STOP_REFUSAL:
                result.status = "refusal"
                result.error = "The model declined this request" + (" (%s)" % resp.refusal_details if resp.refusal_details else "") + "."
                emit(AgentEvent("error", {"message": result.error}))
                break

            calls = resp.message.tool_calls
            if not calls:
                if resp.stop_reason == STOP_MAX_TOKENS:
                    emit(AgentEvent("error", {"message": "The reply was cut off at the output token limit."}))
                break

            results: List[ToolResult] = []
            for call in calls:
                if cancel.cancelled:
                    results.append(_error_result(call, "Cancelled by the user before this tool ran."))
                    continue
                if resp.stop_reason == STOP_MAX_TOKENS:
                    results.append(_error_result(
                        call, "Not executed: your output hit the token limit and this call may be truncated. "
                              "Split the work into smaller tool calls."))
                    continue
                results.append(self._run_tool(call, emit))
                result.tool_calls += 1
            self.messages.append(Message("user", list(results)))
            if cancel.cancelled:
                result.status = "cancelled"
                break
        else:
            result.status = "max_steps"
            result.error = "Stopped after %d model calls (step limit)." % self.settings.max_steps
            emit(AgentEvent("error", {"message": result.error}))

        emit(AgentEvent("turn_end", {"result": result}))
        return result

    # ------------------------------------------------------------------
    def _generate(self, tools, emit: EventCallback, cancel: CancelToken, streamed: List[str]) -> ChatResponse:
        request = ChatRequest(self.system_prompt, self.messages, tools, self.settings.max_tokens)

        def on_stream(ev: StreamEvent) -> None:
            if ev.kind == "text":
                streamed.append(ev.text)
                emit(AgentEvent("text", {"text": ev.text}))
            elif ev.kind == "thinking":
                emit(AgentEvent("thinking", {"text": ev.text}))
            elif ev.kind == "tool_call_start":
                emit(AgentEvent("tool_call_start", {"name": ev.tool_name, "id": ev.tool_call_id}))

        attempt = 0
        while True:
            try:
                return self.provider.generate(request, on_stream, cancel)
            except ProviderError as exc:
                if not exc.retryable or attempt >= self.settings.provider_retries or cancel.cancelled:
                    raise
                attempt += 1
                del streamed[:]
                emit(AgentEvent("retry", {"message": str(exc), "attempt": attempt}))
                if cancel.wait(min(2 ** attempt, 20)):
                    raise CancelledError("cancelled")

    def _run_tool(self, call: ToolCall, emit: EventCallback) -> ToolResult:
        started = time.time()
        tool = self.registry.get(call.name)
        emit(AgentEvent("tool_start", {"call": call, "risky": bool(tool and tool.risky)}))
        try:
            args = self.registry.prepare(call)
        except ToolError as exc:
            res = _error_result(call, "Error: %s" % exc)
            emit(AgentEvent("tool_end", {"call": call, "result": res, "duration": time.time() - started}))
            return res

        if tool is not None and tool.risky and not self.settings.auto_approve_risky:
            approved = False
            if self.approver is not None:
                try:
                    approved = bool(self.executor.call(self.approver, call.name, args))
                except Exception:
                    approved = False
            if not approved:
                res = _error_result(
                    call,
                    "The user did not approve running %s. Do not retry it unchanged; continue another way "
                    "or ask the user." % call.name,
                )
                emit(AgentEvent("tool_end", {"call": call, "result": res, "declined": True, "duration": time.time() - started}))
                return res

        res = self.executor.call(self.registry.execute, call, self.ctx, args)
        if res.images and not self.provider.supports_images:
            res.content = [b for b in res.content if not isinstance(b, ImageBlock)]
            res.content.append(TextBlock("(image omitted: the current model does not accept images)"))
        emit(AgentEvent("tool_end", {"call": call, "result": res, "duration": time.time() - started}))
        return res

    def _append_user(self, blocks: List[Any]) -> None:
        # Consecutive user turns are merged (e.g. after a failed or cancelled step).
        if self.messages and self.messages[-1].role == "user":
            self.messages[-1].content.extend(blocks)
        else:
            self.messages.append(Message("user", blocks))

    def _append_interrupted(self, partial: str) -> None:
        if self.messages and self.messages[-1].role == "user":
            text = (partial.strip() + "\n\n" if partial.strip() else "") + "[interrupted by the user]"
            self.messages.append(Message("assistant", [TextBlock(text)]))


def _error_result(call: ToolCall, text: str) -> ToolResult:
    return ToolResult(call.id, call.name, [TextBlock(text)], is_error=True)
