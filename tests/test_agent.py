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


def test_blank_replies_are_stored_as_a_note_and_the_conversation_continues():
    agent, provider, _ = make_agent([("", [], STOP_REFUSAL), ("  ", [], STOP_END), ("", [], STOP_MAX_TOKENS),
                                     ("fine", [], STOP_END)])
    events = []
    assert agent.run("one", on_event=events.append).status == "refusal"
    assert agent.run("two", on_event=events.append).status == "error"
    assert agent.run("three", on_event=events.append).status == "truncated"
    errors = [e.data["message"] for e in events if e.kind == "error"]
    assert "declined" in errors[0] and "empty reply" in errors[1] and "cut off" in errors[2]
    assert agent.run("four").status == "done"
    assert [m.role for m in agent.messages] == ["user", "assistant"] * 4
    assert not any(m.is_blank for m in agent.messages)
    assert all(m.raw is None for m in agent.messages[1:6:2])  # the blank replies' raw payloads are not kept
    last = provider.requests[-1]
    assert [m.role for m in last] == ["user", "assistant"] * 3 + ["user"] and not any(m.is_blank for m in last)


def test_saved_blank_turn_is_repaired_when_loaded():
    from cad_copilot.agent.session import load_agent, messages_to_json

    agent, provider, _ = make_agent([("hello", [], STOP_END)])
    saved = messages_to_json([Message.user("x"), Message("assistant", [], raw={"provider": "fake", "content": []})])
    load_agent(agent, saved)
    assert agent.run("again").status == "done"
    sent = provider.requests[0]
    assert [m.role for m in sent] == ["user", "assistant", "user"] and sent[1].text.strip()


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


# ----------------------------------------------------------------------
# context management
# ----------------------------------------------------------------------

import json  # noqa: E402

import pytest  # noqa: E402

from cad_copilot.agent import compaction  # noqa: E402
from cad_copilot.agent.compaction import Checkpoint, build_view, pairing_problems  # noqa: E402
from cad_copilot.agent.session import block_to_dict, transcript_markdown  # noqa: E402
from cad_copilot.llm.base import ContextLengthError  # noqa: E402
from cad_copilot.llm.types import ChatRequest, ImageBlock, ThinkingBlock, ToolResult  # noqa: E402
from cad_copilot.tools import ToolOutput  # noqa: E402

CTX = "<freecad_context>\n" + "Pad001 \"Base\" [PartDesign::Pad] size 60 x 40 x 4 mm\n" * 12 + "</freecad_context>"


def true_tokens(request):
    """The fake provider's tokenizer: 3.5 characters per token, 1100 per image, 300 per replayed reasoning."""
    chars = len(request.system) + sum(len(t.description) + len(json.dumps(t.parameters)) for t in request.tools)
    n = 0
    for m in request.messages:
        for b in m.content:
            blocks = b.content if isinstance(b, ToolResult) else [b]
            for c in blocks:
                if isinstance(c, ImageBlock):
                    n += 1100
                elif isinstance(c, (TextBlock, ThinkingBlock)):
                    chars += len(c.text)
            if isinstance(b, ToolCall):
                chars += len(b.name) + len(json.dumps(b.arguments))
        if m.raw is not None:
            n += 300
    return n + int(chars / 3.5)


def wire(messages):
    return [json.dumps([m.role, [block_to_dict(b) for b in m.content], m.raw]) for m in messages]


class CountingProvider(Provider):
    """A model with a hard context window: counts tokens its own way, rejects oversized requests like a real
    provider, writes summaries when asked (requests without tools) and records how each request relates to
    the previous one."""

    kind = "fake"

    def __init__(self, window, max_tokens=4000):
        super().__init__(ProviderConfig(kind="fake", model="fake-1", max_tokens=max_tokens))
        self.window = window
        self.sizes, self.summaries, self.problems = [], [], []
        self.prefix_breaks = 0
        self.rejected = 0
        self._last = None

    def generate(self, request, on_event=None, cancel=None):
        tokens = true_tokens(request)
        if tokens > self.window:
            self.rejected += 1
            raise ContextLengthError("prompt is too long: %d tokens > %d maximum" % (tokens, self.window), 400)
        if not request.tools:
            self.summaries.append(request.messages[0].text)
            return ChatResponse(Message.assistant("## Goal\nA bracket. Pad001 is the 4 mm base."), STOP_END,
                                usage=Usage(tokens, 50))
        self.sizes.append(tokens)
        self.problems += pairing_problems(request.messages)
        sent = wire(request.messages)
        if self._last is not None and sent[:len(self._last)] != self._last:
            self.prefix_breaks += 1
        self._last = sent
        last = request.messages[-1]
        n = len(self.sizes)
        raw = {"provider": "fake", "content": n}
        if last.tool_results:
            msg = Message("assistant", [ThinkingBlock("checked"), TextBlock("Done %d." % n)], raw=raw)
            return ChatResponse(msg, STOP_END, usage=Usage(tokens, 100))
        msg = Message("assistant", [ThinkingBlock("plan"), TextBlock("Inspecting."), ToolCall("c%d" % n, "inspect", {"n": n})],
                      raw=raw)
        return ChatResponse(msg, STOP_TOOL_USE, usage=Usage(tokens, 100))


def inspect_registry(chars=6000):
    reg = ToolRegistry()
    reg.tool("inspect", "Inspect the model.", {"n": num("n")}, required=["n"])(
        lambda ctx, a: ToolOutput("result %d: " % a["n"] + "x" * chars, [ImageBlock("PNG")]))
    return reg


def counting_agent(window, agent_window=None, **settings):
    provider = CountingProvider(window)
    agent = Agent(provider, inspect_registry(), ToolContext(), "You are a CAD copilot.",
                  AgentSettings(context_window=window if agent_window is None else agent_window, **settings),
                  context_builder=lambda: CTX)
    return agent, provider


def test_long_conversation_stays_within_budget():
    window = 60000
    agent, provider = counting_agent(window)
    events = []
    for i in range(200):
        res = agent.run("Turn %d: check the bracket and report the wall thickness." % i, on_event=events.append)
        assert res.status == "done", (i, res.error)
    compactions = [e.data for e in events if e.kind == "compacted"]
    assert len(provider.sizes) == 400 and provider.rejected == 0
    assert max(provider.sizes) <= window
    assert provider.problems == []  # every request well formed
    assert provider.summaries and compactions and all(c["changed"] for c in compactions)
    # between compaction events every request only appends to the previous one (prompt caches stay valid)
    assert provider.prefix_breaks == len(compactions)
    assert sum(1 for e in events if e.kind == "status" and e.data.get("state") == "compacting") == len(compactions)
    # the log keeps everything
    assert len(agent.messages) == 800 and agent.checkpoint.upto > 0
    assert "Turn 0: check the bracket" in transcript_markdown(agent.messages)


def test_view_trims_old_turns_and_keeps_recent_ones():
    agent, provider = counting_agent(10 ** 6)
    for i in range(5):
        agent.run("turn %d" % i)
    msgs = agent.messages  # 5 turns x (prompt, call, results, answer)
    ck = Checkpoint(images_upto=8, context_upto=16, results_upto=8, raw_from=12)
    view = build_view(msgs, ck)
    assert len(view) == len(msgs)
    old_results, recent_results = view[2].tool_results[0], view[10].tool_results[0]
    assert not old_results.images and compaction.SCREENSHOT_REMOVED in old_results.text
    assert "[shortened: " in old_results.text and len(old_results.text) < 1700
    assert recent_results.images and len(recent_results.text) > 6000
    assert not any(compaction.is_context(b) for m in view[:16] for b in m.content)
    assert compaction.is_context(view[16].content[0])
    assert view[1].raw is None and not any(isinstance(b, ThinkingBlock) for b in view[1].content)  # detached
    assert view[13] is msgs[13] and view[13].raw is not None  # untouched messages are the log's own
    assert view[1].tool_calls[0].id == msgs[1].tool_calls[0].id
    # summary: replaces the first two turns and leads the first kept user message
    view = build_view(msgs, Checkpoint(summary="We made a bracket.", upto=8, raw_from=8))
    assert len(view) == len(msgs) - 8
    assert view[0].content[0].text.startswith("<conversation_summary>") and "We made a bracket." in view[0].content[0].text
    assert view[0].content[-1].text == "turn 2"
    assert pairing_problems(view) == []
    assert msgs[2].tool_results[0].images  # the log itself is never changed


def test_cuts_never_split_tool_calls_from_results():
    m = [
        Message.user("a"),
        Message.assistant(ToolCall("c1", "inspect", {})),
        # cancelled after the tool ran; the next request was merged into the results message
        Message("user", [ToolResult("c1", "inspect", [TextBlock("r")]), TextBlock("b")]),
        Message.assistant("ok"),
        Message.user("c"),
    ]
    assert compaction.turn_starts(m) == [0, 2, 4]
    assert not compaction.is_cut(m, 2) and compaction.is_cut(m, 4) and not compaction.is_cut(m, 5)
    assert compaction.summary_cut(m, 2) == 0  # the turn starting at 2 cannot be cut from its call
    assert compaction.summary_cut(m, 1) == 4
    assert compaction.summary_cut(m[:4], 0) == 4  # everything, after a finished turn


def test_pairing_repair():
    m = [Message.user("a"), Message.assistant(ToolCall("c1", "x", {})), Message.user("b"),
         Message("user", [ToolResult("zz", "x", [TextBlock("orphan")])])]
    view = compaction.pair_tool_calls(m)
    assert pairing_problems(view) == []
    assert view[2].tool_results[0].tool_call_id == "c1" and view[2].tool_results[0].is_error
    assert "orphan" not in json.dumps([block_to_dict(b) for b in view[3].content])


def test_context_length_error_compacts_and_retries_once():
    agent, provider = counting_agent(30000, agent_window=500000)  # the agent thinks the window is larger
    for i in range(30):
        events = []
        res = agent.run("turn %d" % i, on_event=events.append)
        assert res.status == "done", res.error
        if provider.rejected:
            break
    assert provider.rejected == 1  # rejected once, compacted, and the retry went through
    compacted = [e.data for e in events if e.kind == "compacted"]
    assert len(compacted) == 1 and compacted[0]["mode"] == "reactive" and compacted[0]["changed"]
    assert not any(e.kind == "error" for e in events)
    assert agent.context_window() == 30000  # learned from the error message
    assert len(agent.messages) == 4 * (i + 1)  # nothing lost from the log
    for j in range(i + 1, i + 10):  # from now on compaction happens before the limit
        assert agent.run("turn %d" % j).status == "done"
    assert provider.rejected == 1 and max(provider.sizes) <= 30000


def test_context_length_error_twice_reports_it():
    agent, provider = counting_agent(3000, agent_window=10 ** 6)
    old = []
    for i in range(3):
        old += [Message.user("turn %d" % i), Message.assistant(ToolCall("c%d" % i, "inspect", {"n": i})),
                Message("user", [ToolResult("c%d" % i, "inspect", [TextBlock("x" * 6000), ImageBlock("PNG")])]),
                Message.assistant("done")]
    agent.restore(old)
    events = []
    res = agent.run("a very long request " + "y" * 20000, on_event=events.append)
    assert res.status == "error" and "too long" in res.error and provider.rejected == 2
    assert [e.data["mode"] for e in events if e.kind == "compacted"] == ["reactive"]


def test_context_length_error_with_nothing_to_compact():
    agent, provider = agent_with([ContextLengthError("prompt is too long", 400)])
    res = agent.run("new")
    assert res.status == "error" and "too long" in res.error and len(provider.requests) == 1


def agent_with(script, **settings):
    return make_agent([(s, [], STOP_END) if isinstance(s, str) else s for s in script], **settings)[:2]


def test_context_length_error_without_compaction_setting():
    agent, provider = counting_agent(3000, agent_window=10 ** 6, context_management=False)
    res = agent.run("a very long request " + "y" * 20000)
    assert res.status == "error" and provider.rejected == 1 and agent.checkpoint.empty


def test_manual_compact_summarizes_everything():
    agent, provider = counting_agent(10 ** 6)
    assert agent.compact() is None  # nothing yet
    for i in range(3):
        agent.run("turn %d" % i)
    events = []
    info = agent.compact(on_event=events.append)
    assert info["changed"] and info["summarized_turns"] == 3 and info["after"] < info["before"]
    assert [e.kind for e in events] == ["status", "usage", "compacted"]
    assert agent.checkpoint.upto == len(agent.messages) == 12
    assert "turn 2" in provider.summaries[0] and "<conversation_summary>" not in provider.summaries[0]
    agent.run("turn 3")
    view = build_view(agent.messages, agent.checkpoint)
    assert len(view) == 4 and view[0].content[0].text.startswith("<conversation_summary>")
    assert compaction.describe(info).startswith("Compacted the conversation")
    events = []
    assert agent.compact(on_event=events.append)["summarized_turns"] == 1  # the summary is updated
    assert "<previous_summary>" in provider.summaries[-1]
    assert agent.compact() is None and len(agent.messages) == 16


def test_summary_failure_falls_back_to_trimming():
    agent, provider = counting_agent(10 ** 6)
    for i in range(8):
        agent.run("turn %d" % i)

    class Failing(Provider):
        kind = "fake"

        def generate(self, request, on_event=None, cancel=None):
            raise ProviderError("summary model unavailable")

    agent.summary_provider = Failing(ProviderConfig(kind="fake", model="cheap"))
    events = []
    info = agent.compact(on_event=events.append)
    assert info["changed"] and info["error"] == "summary model unavailable" and info["summarized_turns"] == 0
    assert agent.checkpoint.upto == 0 and agent.checkpoint.results_upto > 0
    assert "summary failed" in compaction.describe(info)


def test_compaction_respects_the_threshold_setting():
    agent, provider = counting_agent(60000, context_management=False)
    for i in range(12):
        agent.run("turn %d" % i)
    assert agent.checkpoint.empty and max(provider.sizes) > 40000
    agent, provider = counting_agent(60000, compact_threshold=0.4, keep_recent_turns=2)
    for i in range(12):
        agent.run("turn %d" % i)
    assert not agent.checkpoint.empty and max(provider.sizes) < 30000


def test_context_estimate_uses_reported_usage():
    agent, provider = counting_agent(10 ** 6)
    agent.run("turn 0")
    size, window = agent.context_estimate()
    exact = true_tokens(ChatRequest(agent.system_prompt, build_view(agent.messages, agent.checkpoint), agent.tool_specs()))
    assert window == 10 ** 6 and abs(size - exact) < 0.1 * exact


def test_parse_context_error():
    parse = compaction.parse_context_error
    assert parse("invalid_request_error: prompt is too long: 215,000 tokens > 200000 maximum") == (215000, 200000)
    assert parse("This model's maximum context length is 128000 tokens. However, your messages resulted in "
                 "130500 tokens. Please reduce the length of the messages.") == (130500, 128000)
    assert parse("The input token count (1100000) exceeds the maximum number of tokens allowed (1048576).") == (
        1100000, 1048576)
    assert parse("request (5000 tokens) exceeds the available context size (4096 tokens)") == (5000, 4096)
    assert parse("Input tokens exceed the configured limit of 272000 tokens.") == (None, 272000)
    assert parse("context length exceeded") == (None, None)


@pytest.mark.parametrize("message", [
    "prompt is too long: 1 tokens > 0 maximum",
    "The input token count (1100000) exceeds the maximum number of tokens allowed (1048576).",
    "Input tokens exceed the configured limit of 272000 tokens.",
    "request (5000 tokens) exceeds the available context size (4096 tokens)",
])
def test_too_long_errors_are_recognised(message):
    from cad_copilot.llm.http import HTTPStatusError

    p = ScriptedProvider([])
    assert isinstance(p._wrap_http_error(HTTPStatusError(400, json.dumps({"error": {"message": message}}))),
                      ContextLengthError)
