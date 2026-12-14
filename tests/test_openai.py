import json

import pytest

from cad_copilot.llm import ChatRequest, Message, ProviderConfig, ToolSpec, create_provider
from cad_copilot.llm.types import ImageBlock, TextBlock, ToolCall, ToolResult

TOOLS = [ToolSpec("make_box", "Make a box", {"type": "object", "properties": {"length": {"type": "number"}}})]


def provider(http, **options):
    cfg = ProviderConfig(kind="openai", model="gpt-test", base_url="https://api.example.com/v1/", api_key="k",
                         max_tokens=1000, options=options)
    return create_provider(cfg, http)


def chunk(**delta):
    finish = delta.pop("finish", None)
    return {"model": "gpt-test", "choices": [{"index": 0, "delta": delta, "finish_reason": finish}]}


STREAM = [
    chunk(role="assistant", content="Let me "),
    chunk(content="build it."),
    chunk(tool_calls=[{"index": 0, "id": "call_a", "type": "function", "function": {"name": "make_box", "arguments": ""}}]),
    chunk(tool_calls=[{"index": 0, "function": {"arguments": '{"len'}}]),
    chunk(tool_calls=[{"index": 0, "function": {"arguments": 'gth": 5}'}}]),
    chunk(tool_calls=[{"index": 1, "id": "call_b", "type": "function", "function": {"name": "make_box", "arguments": "{}"}}]),
    chunk(finish="tool_calls"),
    {"model": "gpt-test", "choices": [], "usage": {"prompt_tokens": 100, "completion_tokens": 20,
                                                   "prompt_tokens_details": {"cached_tokens": 60}}},
    "[DONE]",
]


def test_body(fake_http):
    http = fake_http(events=STREAM)
    provider(http, max_tokens_param="max_completion_tokens", reasoning_effort="low").generate(
        ChatRequest("sys", [Message.user("hi")], TOOLS))
    req = http.requests[0]
    assert req["url"] == "https://api.example.com/v1/chat/completions"
    assert req["headers"]["Authorization"] == "Bearer k"
    body = req["body"]
    assert body["messages"][0] == {"role": "system", "content": "sys"}
    assert body["messages"][1] == {"role": "user", "content": "hi"}
    assert body["max_completion_tokens"] == 1000 and "max_tokens" not in body
    assert body["tools"][0] == {"type": "function", "function": {"name": "make_box", "description": "Make a box",
                                                                  "parameters": TOOLS[0].parameters}}
    assert body["stream_options"] == {"include_usage": True}
    assert body["reasoning_effort"] == "low"


def test_stream(fake_http):
    resp = provider(fake_http(events=STREAM)).generate(ChatRequest("", [Message.user("hi")], TOOLS))
    assert resp.stop_reason == "tool_use"
    assert resp.message.text == "Let me build it."
    calls = resp.message.tool_calls
    assert [c.id for c in calls] == ["call_a", "call_b"]
    assert calls[0].arguments == {"length": 5} and calls[1].arguments == {}
    assert resp.usage.input_tokens == 40 and resp.usage.cache_read_tokens == 60 and resp.usage.output_tokens == 20
    raw = resp.message.raw["content"]
    assert raw["tool_calls"][0]["function"]["arguments"] == '{"length": 5}'


def test_tool_results_and_images(fake_http):
    p = provider(fake_http())
    assistant = Message("assistant", [TextBlock("x"), ToolCall("c1", "make_box", {"length": 1})])
    results = Message("user", [ToolResult("c1", "make_box", [TextBlock("ok"), ImageBlock("BASE64")])])
    out = p.convert_messages([Message.user("go"), assistant, results])
    assert out[1]["tool_calls"][0]["function"]["arguments"] == json.dumps({"length": 1})
    assert out[2] == {"role": "tool", "tool_call_id": "c1", "content": "ok"}
    # images cannot go in tool messages: they follow in a user message
    assert out[3]["role"] == "user"
    assert out[3]["content"][1]["image_url"]["url"] == "data:image/png;base64,BASE64"


def test_no_vision_drops_images(fake_http):
    p = provider(fake_http(), vision=False)
    out = p.convert_messages([Message("user", [TextBlock("look"), ImageBlock("X")])])
    # the model hears that an image was there (e.g. after switching to a text-only model)
    assert out == [{"role": "user", "content": "look\n\n[image omitted: the current model does not accept images]"}]


def test_raw_replay(fake_http):
    p = provider(fake_http(events=STREAM))
    resp = p.generate(ChatRequest("", [Message.user("hi")], TOOLS))
    out = p.convert_messages([resp.message])
    assert out[0] == resp.message.raw["content"]


def test_api_key_header_variant(fake_http):
    http = fake_http(events=STREAM)
    provider(http, auth="api-key").generate(ChatRequest("", [Message.user("hi")]))
    assert http.requests[0]["headers"] == {"api-key": "k"}


def test_non_streaming_with_reasoning(fake_http):
    data = {"model": "m", "choices": [{"message": {"role": "assistant", "content": "done", "reasoning_content": "hmm"},
                                       "finish_reason": "stop"}], "usage": {"prompt_tokens": 3, "completion_tokens": 1}}
    cfg = ProviderConfig(kind="openai", model="m", base_url="http://localhost:11434/v1", stream=False)
    resp = create_provider(cfg, fake_http(json_response=data)).generate(ChatRequest("", [Message.user("x")]))
    assert resp.stop_reason == "end_turn"
    assert resp.message.text == "done"
    assert resp.message.content[0].type == "thinking"


# ----------------------------------------------------------------------
# compacted conversations
# ----------------------------------------------------------------------

def check_pairing(body):
    """Every assistant tool call answered by tool messages right after it, every tool message by a call."""
    msgs = body["messages"]
    assert msgs[0]["role"] == "system" and msgs[1]["role"] == "user"
    for i, m in enumerate(msgs):
        if i:
            assert not (m["role"] == "assistant" == msgs[i - 1]["role"])
        if m["role"] == "assistant" and m.get("tool_calls"):
            answered, j = [], i + 1
            while j < len(msgs) and msgs[j]["role"] == "tool":
                answered.append(msgs[j]["tool_call_id"])
                j += 1
            assert answered == [c["id"] for c in m["tool_calls"]]
        if m["role"] == "tool":
            j = i - 1
            while msgs[j]["role"] == "tool":
                j -= 1
            assert msgs[j]["role"] == "assistant"
            assert m["tool_call_id"] in [c["id"] for c in msgs[j].get("tool_calls") or []]


class FakeOpenAI:
    def __init__(self):
        self.count = self.summaries = 0

    def respond(self, body, tokens):
        check_pairing(body)
        self.count += 1
        usage = {"model": "gpt-test", "choices": [], "usage": {"prompt_tokens": tokens, "completion_tokens": 20}}
        msgs = body["messages"]
        if not body.get("tools"):
            self.summaries += 1
            return [chunk(content="## Goal\nInspect the bracket."), chunk(finish="stop"), usage, "[DONE]"]
        images_follow = isinstance(msgs[-1]["content"], list) and msgs[-2]["role"] == "tool"
        if msgs[-1]["role"] == "tool" or images_follow:
            return [chunk(content="Checked."), chunk(finish="stop"), usage, "[DONE]"]
        call = {"index": 0, "id": "call_%d" % self.count, "type": "function",
                "function": {"name": "inspect", "arguments": json.dumps({"n": self.count})}}
        return [chunk(content="Inspecting."), chunk(tool_calls=[call]), chunk(finish="tool_calls"), usage, "[DONE]"]


def test_compacted_conversation_requests_are_well_formed(scripted_http, long_conversation):
    fake = FakeOpenAI()
    http = scripted_http(fake.respond, window=24000)
    agent = long_conversation(provider(http), turns=30, window=24000, compact_every=11)
    assert fake.summaries >= 2 and not agent.checkpoint.empty
    assert max(r["tokens"] for r in http.requests) <= 24000
    assert len(agent.messages) == 120  # the full history


# -- refusals, empty replies and interrupted streams ---------------------------------------------


def plain_agent(p):
    from cad_copilot.agent import Agent, AgentSettings
    from cad_copilot.tools import ToolContext, ToolRegistry

    return Agent(p, ToolRegistry(), ToolContext(), "sys", AgentSettings(provider_retries=0))


def reply(text, finish="stop"):
    return ([chunk(role="assistant", content=text)] if text else [chunk(role="assistant")]) + [chunk(finish=finish), "[DONE]"]


def check_alternation(body):
    msgs = body["messages"][1:]  # after the system message
    assert [m["role"] for m in msgs] == ["user", "assistant"] * (len(msgs) // 2) + ["user"]
    assert all(m["content"] and m["content"].strip() for m in msgs if m["role"] == "assistant")


@pytest.mark.parametrize("text, finish", [("", "content_filter"), ("", "stop")])
def test_blank_reply_is_not_stored_and_the_next_request_is_valid(scripted_http, text, finish):
    replies = [reply(text, finish), reply("Sure.")]
    http = scripted_http(lambda body, tokens: replies.pop(0))
    agent = plain_agent(provider(http))
    res = agent.run("first")
    assert res.status == ("refusal" if finish == "content_filter" else "error") and res.error
    assert agent.messages[1].text.strip() and agent.messages[1].raw is None
    assert agent.run("second").status == "done"
    check_alternation(http.requests[1]["body"])


def test_blank_raw_turn_from_an_old_log_is_replaced_when_sent(fake_http):
    blank = Message("assistant", [], raw={"provider": "openai", "content": {"role": "assistant", "content": ""}})
    out = provider(fake_http()).convert_messages([Message.user("a"), blank, Message.user("b")])
    assert out[1] == {"role": "assistant", "content": "(no output)"}


@pytest.mark.parametrize("events", [
    [chunk(role="assistant", content="Half a sent")],  # connection closed: no finish_reason, no [DONE]
    [chunk(role="assistant", content="Half"), chunk(content=" a sent")],
])
def test_truncated_stream_is_an_incomplete_reply(fake_http, events):
    from cad_copilot.llm.base import IncompleteReplyError

    with pytest.raises(IncompleteReplyError) as exc:
        provider(fake_http(events=events)).generate(ChatRequest("", [Message.user("x")]))
    assert exc.value.retryable


def test_finish_reason_without_done_is_complete(fake_http):
    resp = provider(fake_http(events=[chunk(content="All."), chunk(finish="stop")])).generate(ChatRequest("", [Message.user("x")]))
    assert resp.message.text == "All." and resp.stop_reason == "end_turn"


def test_agent_reports_incomplete_and_truncated_replies(scripted_http):
    replies = [[chunk(content="Half a sent")], reply("The answer is", "length")]
    http = scripted_http(lambda body, tokens: replies.pop(0))
    agent = plain_agent(provider(http))
    res = agent.run("first")
    assert res.status == "error" and "incomplete" in res.error
    assert [m.role for m in agent.messages] == ["user"]
    res = agent.run("second")
    assert res.status == "truncated" and "cut off" in res.error
    check_alternation(http.requests[1]["body"])
