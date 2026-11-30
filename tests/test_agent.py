import threading

from cad_copilot.agent import Agent, AgentSettings
from cad_copilot.llm import ChatResponse, Message, ProviderConfig, ProviderError
from cad_copilot.llm.base import Provider
from cad_copilot.llm.http import CancelledError, CancelToken
from cad_copilot.llm.types import STOP_END, STOP_MAX_TOKENS, STOP_REFUSAL, STOP_TOOL_USE, StreamEvent, TextBlock, ToolCall, Usage
from cad_copilot.tools import ToolContext, ToolRegistry
from cad_copilot.tools.registry import num, string


class ScriptedProvider(Provider):
    """Returns pre-scripted responses and records every request."""

    kind = "fake"

    def __init__(self, script, vision=True):
        super().__init__(ProviderConfig(kind="fake", model="fake", options={"vision": vision}))
        self.script = list(script)
        self.requests = []

    def generate(self, request, on_event=None, cancel=None):
        self.requests.append([m for m in request.messages])
        self.last_tools = [t.name for t in request.tools]
        item = self.script.pop(0)
        if isinstance(item, Exception):
            raise item
        if callable(item):
            return item(request, on_event, cancel)
        text, calls, stop = item
        if on_event and text:
            on_event(StreamEvent("text", text))
        blocks = ([TextBlock(text)] if text else []) + list(calls)
        return ChatResponse(Message("assistant", blocks, raw={"provider": "fake", "content": None}), stop,
                            usage=Usage(10, 5))


def make_registry(log):
    reg = ToolRegistry()

    @reg.tool("add", "add numbers", {"a": num("a"), "b": num("b")}, required=["a", "b"])
    def add(ctx, a):
        log.append(("add", a))
        return {"sum": a["a"] + a["b"]}

    @reg.tool("danger", "needs approval", {"code": string("c")}, required=["code"], risky=True)
    def danger(ctx, a):
        log.append(("danger", a))
        return "ran"

    return reg


def make_agent(script, log=None, approver=None, **settings):
    log = log if log is not None else []
    provider = ScriptedProvider(script)
    agent = Agent(provider, make_registry(log), ToolContext(), "system", AgentSettings(**settings), approver=approver,
                  context_builder=lambda: "<freecad_context>doc</freecad_context>")
    return agent, provider, log


def test_tool_loop():
    agent, provider, log = make_agent([
        ("Adding.", [ToolCall("c1", "add", {"a": 1, "b": "2"}), ToolCall("c2", "add", {"a": 3})], STOP_TOOL_USE),
        ("The sum is 3.", [], STOP_END),
    ])
    events = []
    res = agent.run("add 1 and 2", on_event=events.append)
    assert res.status == "done" and res.text == "The sum is 3." and res.steps == 2 and res.tool_calls == 2
    assert log == [("add", {"a": 1, "b": 2.0})]
    # history: user(context+text), assistant, user(results), assistant
    roles = [m.role for m in agent.messages]
    assert roles == ["user", "assistant", "user", "assistant"]
    first = agent.messages[0].content
    assert first[0].text.startswith("<freecad_context>") and first[1].text == "add 1 and 2"
    results = agent.messages[2].tool_results
    assert [r.tool_call_id for r in results] == ["c1", "c2"]  # all results in one message
    assert not results[0].is_error and results[1].is_error and "missing required" in results[1].text
    kinds = [e.kind for e in events]
    assert kinds.count("tool_start") == 2 and kinds.count("tool_end") == 2 and kinds[-1] == "turn_end"
    assert agent.usage.input_tokens == 20


def test_risky_tool_needs_approval():
    seen = []

    def deny(name, args):
        seen.append(name)
        return False

    agent, _, log = make_agent([
        ("", [ToolCall("c1", "danger", {"code": "print(1)"})], STOP_TOOL_USE),
        ("ok", [], STOP_END),
    ], approver=deny)
    agent.run("do it")
    assert seen == ["danger"] and log == []
    assert "did not approve" in agent.messages[2].tool_results[0].text

    agent, _, log = make_agent([
        ("", [ToolCall("c1", "danger", {"code": "x"})], STOP_TOOL_USE),
        ("ok", [], STOP_END),
    ], auto_approve_risky=True)
    agent.run("do it")
    assert log == [("danger", {"code": "x"})]


def test_truncated_tool_calls_are_not_executed():
    agent, _, log = make_agent([
        ("", [ToolCall("c1", "add", {"a": 1, "b": 2})], STOP_MAX_TOKENS),
        ("ok", [], STOP_END),
    ])
    agent.run("x")
    assert log == []
    assert "token limit" in agent.messages[2].tool_results[0].text


def test_refusal_stops():
    agent, _, _ = make_agent([("", [], STOP_REFUSAL)])
    res = agent.run("x")
    assert res.status == "refusal"


def test_retry_on_retryable_error(monkeypatch):
    agent, provider, _ = make_agent([ProviderError("overloaded", 529, retryable=True), ("fine", [], STOP_END)])
    monkeypatch.setattr(CancelToken, "wait", lambda self, s: False)
    events = []
    res = agent.run("x", on_event=events.append)
    assert res.status == "done" and res.text == "fine"
    assert any(e.kind == "retry" for e in events)


def test_fatal_error_then_next_turn_merges_user_messages():
    agent, provider, _ = make_agent([ProviderError("bad request", 400), ("hello", [], STOP_END)])
    res = agent.run("first")
    assert res.status == "error"
    res = agent.run("second")
    assert res.status == "done"
    assert [m.role for m in agent.messages] == ["user", "assistant"]
    texts = [b.text for b in agent.messages[0].content]
    assert "first" in texts and "second" in texts


def test_cancel_during_stream_keeps_history_valid():
    def streaming_then_cancel(request, on_event, cancel):
        on_event(StreamEvent("text", "partial answer"))
        cancel.cancel()
        raise CancelledError("cancelled")

    agent, _, _ = make_agent([streaming_then_cancel, ("next", [], STOP_END)])
    cancel = CancelToken()
    res = agent.run("x", cancel=cancel)
    assert res.status == "cancelled"
    assert [m.role for m in agent.messages] == ["user", "assistant"]
    assert "partial answer" in agent.messages[1].text and "interrupted" in agent.messages[1].text
    assert agent.run("continue").status == "done"


def test_cancel_between_tools():
    cancel = CancelToken()
    log = []

    reg_calls = [ToolCall("c1", "add", {"a": 1, "b": 1}), ToolCall("c2", "add", {"a": 2, "b": 2})]
    agent, _, log = make_agent([("", reg_calls, STOP_TOOL_USE)], log=log)
    original = agent.registry.execute

    def execute_then_cancel(call, ctx, args=None):
        res = original(call, ctx, args)
        cancel.cancel()
        return res

    agent.registry.execute = execute_then_cancel
    res = agent.run("x", cancel=cancel)
    assert res.status == "cancelled"
    results = agent.messages[-1].tool_results
    assert len(results) == 2 and not results[0].is_error and results[1].is_error  # every call answered


def test_max_steps():
    agent, _, _ = make_agent([("", [ToolCall("c%d" % i, "add", {"a": 1, "b": 1})], STOP_TOOL_USE) for i in range(3)],
                             max_steps=3)
    res = agent.run("loop")
    assert res.status == "max_steps"


def test_images_stripped_for_text_only_models():
    from cad_copilot.llm.types import ImageBlock
    from cad_copilot.tools import ToolOutput

    provider = ScriptedProvider([("", [ToolCall("c1", "shot", {})], STOP_TOOL_USE), ("ok", [], STOP_END)], vision=False)
    reg = ToolRegistry()
    reg.tool("shot", "image", {})(lambda ctx, a: ToolOutput("img", [ImageBlock("X")]))
    reg.tool("capture_view", "gui image", {})(lambda ctx, a: None)
    agent = Agent(provider, reg, ToolContext(), "s")
    agent.run("look", images=[ImageBlock("USER")])
    assert "capture_view" not in provider.last_tools
    assert not any(isinstance(b, ImageBlock) for b in agent.messages[0].content)
    res = agent.messages[2].tool_results[0]
    assert not res.images and "image omitted" in res.text


def test_executor_is_used_for_tools_and_approval():
    calls = []

    class RecordingExecutor:
        def call(self, fn, *a, **k):
            calls.append(threading.current_thread().name)
            return fn(*a, **k)

    agent, _, _ = make_agent([("", [ToolCall("c1", "add", {"a": 1, "b": 1})], STOP_TOOL_USE), ("ok", [], STOP_END)])
    agent.executor = RecordingExecutor()
    agent.run("x")
    assert len(calls) == 2  # context builder + tool
