"""The loop guard, driven by the scripted model (tests/scripted_model.py, LOOP_SCRIPTS) over the real
OpenAI-compatible adapter and HTTP client, with a small test registry in place of FreeCAD's tools."""

import pytest

from cad_copilot.agent import Agent, AgentSettings
from cad_copilot.agent.guard import NUDGE_PREFIX, GuardSettings, LoopGuard, call_signature, guard_from
from cad_copilot.copilot import agent_settings
from cad_copilot.config import Profile, Settings
from cad_copilot.llm import ProviderConfig, create_provider
from cad_copilot.llm.types import TextBlock, ToolCall, ToolResult
from cad_copilot.tools import ToolContext, ToolRegistry
from cad_copilot.tools.registry import ToolError, boolean, num, string
from scripted_model import MODEL, ScriptedModelServer


class Doc(ToolContext):
    """A 'document' holding one value, with an undo stack and (optionally) a fingerprint."""

    def __init__(self):
        super().__init__()
        self.value = None
        self.undo_stack, self.redo_stack = [], []

    def document_fingerprint(self):
        return ("value", self.value)


class NoFingerprint(Doc):
    document_fingerprint = None


def registry():
    reg = ToolRegistry()

    @reg.tool("get_value", "read a value", {"key": string("key")}, required=["key"])
    def get_value(ctx, a):
        return {"key": a["key"], "value": ctx.value}

    @reg.tool("set_value", "set the value", {"value": num("value")}, required=["value"], mutates=True)
    def set_value(ctx, a):
        ctx.undo_stack.append(ctx.value)
        ctx.redo_stack = []
        ctx.value = a["value"]
        return {"value": ctx.value}

    @reg.tool("undo", "undo or redo", {"redo": boolean("redo")}, mutates=True)
    def undo(ctx, a):
        src, dst = (ctx.redo_stack, ctx.undo_stack) if a.get("redo") else (ctx.undo_stack, ctx.redo_stack)
        if not src:
            raise ToolError("nothing to undo")
        dst.append(ctx.value)
        ctx.value = src.pop()
        return {"value": ctx.value}

    @reg.tool("fail_tool", "always fails", {"attempt": num("attempt")})
    def fail_tool(ctx, a):
        raise ToolError("the operation failed (attempt %s)" % a.get("attempt"))

    return reg


@pytest.fixture(scope="module")
def server():
    with ScriptedModelServer() as s:
        yield s


def run(server, prompt, ctx=None, **settings):
    cfg = ProviderConfig(kind="openai", model=MODEL, base_url=server.base_url, api_key="test",
                         options={"max_tokens_param": "max_tokens"})
    agent = Agent(create_provider(cfg), registry(), ctx if ctx is not None else Doc(), "system",
                  AgentSettings(**settings))
    events = []
    res = agent.run(prompt, on_event=events.append)
    guard = [e.data for e in events if e.kind == "loop_guard"]
    return agent, res, guard


def nudges(agent):
    return [b.text for m in agent.messages if m.role == "user" for b in m.content
            if isinstance(b, TextBlock) and b.text.startswith(NUDGE_PREFIX)]


def test_repeated_identical_calls(server):
    agent, res, guard = run(server, "Loop test: repeat")
    assert [(g["kind"], g["action"]) for g in guard] == [("repeat", "nudge"), ("repeat", "stop")]
    assert res.status == "loop" and res.steps == 5
    assert "get_value with the same arguments 5 times" in res.error and "send a message to continue" in res.error
    # the nudge reached the model, after the third step's tool results
    texts = nudges(agent)
    assert len(texts) == 1 and "called get_value with the same arguments 3 times" in texts[0]
    third = [m for m in agent.messages if m.role == "user"][3]
    assert isinstance(third.content[0], ToolResult) and third.content[-1].text == texts[0]


def test_nudge_lets_the_model_recover(server):
    agent, res, guard = run(server, "Loop test: recover")
    assert [g["action"] for g in guard] == ["nudge"]
    assert res.status == "done" and res.text == "The value of a is 1." and res.steps == 4


def test_repeated_failures(server):
    agent, res, guard = run(server, "Loop test: fail")
    assert [(g["kind"], g["action"]) for g in guard] == [("failures", "nudge"), ("failures", "stop")]
    assert res.status == "loop" and res.steps == 5 and "fail_tool failed 5 times in a row" in res.error


def test_no_change_over_many_steps(server):
    agent, res, guard = run(server, "Loop test: idle")
    assert [(g["kind"], g["action"]) for g in guard] == [("idle", "nudge"), ("idle", "stop")]
    assert res.status == "loop" and res.steps == 20
    assert "20 model calls in a row did not change the model" in res.error


def test_oscillation_between_two_states(server):
    agent, res, guard = run(server, "Loop test: oscillate")
    assert [(g["kind"], g["action"]) for g in guard] == [("oscillation", "nudge"), ("oscillation", "stop")]
    assert res.status == "loop" and res.steps == 6


def test_undo_redo_oscillation(server):
    agent, res, guard = run(server, "Loop test: undo")
    assert [(g["kind"], g["action"]) for g in guard] == [("oscillation", "nudge"), ("oscillation", "stop")]
    assert res.status == "loop" and res.steps == 5


def test_oscillation_without_a_fingerprint(server):
    """Without document fingerprints, the same two steps alternating count as oscillation."""
    agent, res, guard = run(server, "Loop test: oscillate", ctx=NoFingerprint())
    assert [(g["kind"], g["action"]) for g in guard] == [("oscillation", "nudge"), ("oscillation", "stop")]
    assert res.status == "loop" and res.steps == 7


def test_steady_progress_is_not_a_loop(server):
    agent, res, guard = run(server, "Loop test: progress")
    assert guard == [] and res.status == "done" and res.steps == 31
    agent, res, guard = run(server, "Loop test: progress", ctx=NoFingerprint())
    assert guard == [] and res.status == "done"


def test_max_steps_is_configurable(server):
    agent, res, guard = run(server, "Loop test: progress", max_steps=10)
    assert res.status == "max_steps" and res.steps == 10 and "after 10 model calls" in res.error
    settings = Settings(profiles=[Profile.from_preset("anthropic")], max_steps=12, loop_guard=False)
    s = agent_settings(settings, settings.profiles[0])
    assert s.max_steps == 12 and s.guard.enabled is False


def test_guard_can_be_disabled_and_tuned(server):
    agent, res, guard = run(server, "Loop test: repeat", guard=GuardSettings(enabled=False), max_steps=8)
    assert guard == [] and res.status == "max_steps"
    agent, res, guard = run(server, "Loop test: repeat", guard=GuardSettings(repeat_nudge=2, repeat_stop=3))
    assert res.status == "loop" and res.steps == 3


def test_guard_unit_rules():
    g = LoopGuard(GuardSettings())
    g.begin_turn(None)
    a = ToolCall("1", "export_step", {"path": "x.step"})
    ok = [ToolResult("1", "export_step", [TextBlock("ok")])]
    for _ in range(6):  # a successful export is progress: neither idle nor a pointless repeat
        assert g.observe([a], ok, set(), None) is None
    assert call_signature(ToolCall("1", "t", {"b": 1, "a": 2})) == call_signature(ToolCall("2", "t", {"a": 2, "b": 1}))
    assert g.observe([], [], set(), None) is None
    tuned = guard_from({"enabled": True, "repeat_nudge": 4, "idle_stop": "x", "nope": 1, "failure_stop": 0})
    assert tuned.repeat_nudge == 4 and tuned.idle_stop == 20 and tuned.failure_stop == 5
    assert guard_from({"enabled": False}).enabled is False
