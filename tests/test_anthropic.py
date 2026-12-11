import json

import pytest

from cad_copilot.llm import ChatRequest, Message, ProviderConfig, ProviderError, ToolSpec, create_provider
from cad_copilot.llm.types import ImageBlock, TextBlock, ToolCall, ToolResult

TOOLS = [ToolSpec("make_box", "Make a box", {"type": "object", "properties": {"length": {"type": "number"}}})]


def provider(http, model="claude-opus-5-5", **options):
    cfg = ProviderConfig(kind="anthropic", model=model, api_key="sk-test", max_tokens=64000, options=options)
    return create_provider(cfg, http)


def sse(*events):
    return [(e["type"], json.dumps(e)) for e in events]


STREAM = sse(
    {"type": "message_start", "message": {"id": "msg_1", "model": "claude-opus-5-5",
                                          "usage": {"input_tokens": 120, "cache_read_input_tokens": 900,
                                                    "cache_creation_input_tokens": 30, "output_tokens": 1}}},
    {"type": "content_block_start", "index": 0, "content_block": {"type": "thinking", "thinking": "", "signature": ""}},
    {"type": "content_block_delta", "index": 0, "delta": {"type": "thinking_delta", "thinking": "Need a box."}},
    {"type": "content_block_delta", "index": 0, "delta": {"type": "signature_delta", "signature": "sig-abc"}},
    {"type": "content_block_stop", "index": 0},
    {"type": "content_block_start", "index": 1, "content_block": {"type": "text", "text": ""}},
    {"type": "content_block_delta", "index": 1, "delta": {"type": "text_delta", "text": "Creating "}},
    {"type": "content_block_delta", "index": 1, "delta": {"type": "text_delta", "text": "it."}},
    {"type": "content_block_stop", "index": 1},
    {"type": "content_block_start", "index": 2, "content_block": {"type": "tool_use", "id": "toolu_1", "name": "make_box", "input": {}}},
    {"type": "content_block_delta", "index": 2, "delta": {"type": "input_json_delta", "partial_json": '{"leng'}},
    {"type": "content_block_delta", "index": 2, "delta": {"type": "input_json_delta", "partial_json": 'th": 20}'}},
    {"type": "content_block_stop", "index": 2},
    {"type": "message_delta", "delta": {"stop_reason": "tool_use"}, "usage": {"output_tokens": 55}},
    {"type": "message_stop"},
)


def test_request_body_and_headers(fake_http):
    http = fake_http(events=STREAM)
    p = provider(http, effort="high", fallbacks="default")
    p.generate(ChatRequest("system prompt", [Message.user("hi")], TOOLS))
    req = http.requests[0]
    assert req["url"] == "https://api.anthropic.com/v1/messages"
    assert req["headers"]["x-api-key"] == "sk-test"
    assert req["headers"]["anthropic-version"] == "2026-10-21"
    assert "server-side-fallback-2026-07-01" in req["headers"]["anthropic-beta"]
    body = req["body"]
    assert body["model"] == "claude-opus-5-5"
    assert body["max_tokens"] == 64000
    assert body["stream"] is True
    assert body["system"] == [{"type": "text", "text": "system prompt", "cache_control": {"type": "ephemeral"}}]
    assert body["cache_control"] == {"type": "ephemeral"}
    assert body["output_config"] == {"effort": "high"}
    assert body["fallbacks"] == "default"
    assert body["tools"][0]["eager_input_streaming"] is True
    assert body["tools"][0]["input_schema"] == TOOLS[0].parameters
    # sampling parameters were removed in API version 2026-10-21
    for key in ("temperature", "top_p", "top_k"):
        assert key not in body
    assert "thinking" not in body


def test_fallbacks_only_for_supported_models(fake_http):
    http = fake_http(events=STREAM)
    provider(http, model="claude-haiku-4-5", fallbacks="default").generate(ChatRequest("", [Message.user("hi")]))
    req = http.requests[0]
    assert "fallbacks" not in req["body"]
    assert "anthropic-beta" not in req["headers"]


def test_thinking_display_option(fake_http):
    http = fake_http(events=STREAM)
    provider(http, thinking_display="summarized").generate(ChatRequest("", [Message.user("hi")]))
    assert http.requests[0]["body"]["thinking"] == {"type": "adaptive", "display": "summarized"}


def test_stream_parsing(fake_http):
    http = fake_http(events=STREAM)
    events = []
    resp = provider(http).generate(ChatRequest("", [Message.user("box")], TOOLS), on_event=events.append)
    assert resp.stop_reason == "tool_use"
    assert resp.message.text == "Creating it."
    calls = resp.message.tool_calls
    assert len(calls) == 1 and calls[0].id == "toolu_1" and calls[0].arguments == {"length": 20}
    assert calls[0].parse_error is None
    assert resp.usage.input_tokens == 120 and resp.usage.cache_read_tokens == 900
    assert resp.usage.cache_write_tokens == 30 and resp.usage.output_tokens == 55
    # raw blocks keep the thinking signature for exact replay
    raw = resp.message.raw["content"]
    assert raw[0] == {"type": "thinking", "thinking": "Need a box.", "signature": "sig-abc"}
    assert raw[2]["input"] == {"length": 20}
    kinds = [e.kind for e in events]
    assert "thinking" in kinds and "text" in kinds and "tool_call_start" in kinds


def test_raw_replay_and_tool_result_order(fake_http):
    http = fake_http(events=STREAM)
    p = provider(http)
    resp = p.generate(ChatRequest("", [Message.user("box")], TOOLS))
    result = ToolResult("toolu_1", "make_box", [TextBlock("done"), ImageBlock("AAAA")])
    history = [Message.user("box"), resp.message, Message("user", [TextBlock("also this"), result])]
    converted = p.convert_messages(history)
    assert converted[1]["content"] == resp.message.raw["content"]  # unchanged replay
    user = converted[2]["content"]
    assert user[0]["type"] == "tool_result"  # tool results must lead the turn
    assert user[0]["tool_use_id"] == "toolu_1"
    assert user[0]["content"][1]["type"] == "image"
    assert user[1] == {"type": "text", "text": "also this"}


def test_foreign_assistant_message_is_converted(fake_http):
    p = provider(fake_http())
    msg = Message("assistant", [TextBlock("ok"), ToolCall("call.1:x", "make_box", {"length": 1})],
                  raw={"provider": "openai", "content": {"role": "assistant"}})
    out = p.convert_messages([Message.user("a"), msg, Message("user", [ToolResult("call.1:x", "make_box", [TextBlock("r")])])])
    assert out[1]["content"][1] == {"type": "tool_use", "id": "call_1_x", "name": "make_box", "input": {"length": 1}}
    assert out[2]["content"][0]["tool_use_id"] == "call_1_x"


def test_invalid_tool_json_is_reported(fake_http):
    events = sse(
        {"type": "message_start", "message": {"model": "m", "usage": {"input_tokens": 1}}},
        {"type": "content_block_start", "index": 0, "content_block": {"type": "tool_use", "id": "t", "name": "make_box", "input": {}}},
        {"type": "content_block_delta", "index": 0, "delta": {"type": "input_json_delta", "partial_json": '{"length": 2'}},
        {"type": "content_block_stop", "index": 0},
        {"type": "message_delta", "delta": {"stop_reason": "max_tokens"}, "usage": {"output_tokens": 5}},
    )
    resp = provider(fake_http(events=events)).generate(ChatRequest("", [Message.user("x")], TOOLS))
    assert resp.stop_reason == "max_tokens"
    call = resp.message.tool_calls[0]
    assert call.parse_error and call.raw_arguments == '{"length": 2'
    assert resp.message.raw["content"][0]["input"] == {}


def test_stream_error_event(fake_http):
    events = sse({"type": "error", "error": {"type": "overloaded_error", "message": "Overloaded"}})
    with pytest.raises(ProviderError) as exc:
        provider(fake_http(events=events)).generate(ChatRequest("", [Message.user("x")]))
    assert exc.value.retryable


def test_refusal(fake_http):
    events = sse(
        {"type": "message_start", "message": {"model": "m", "usage": {}}},
        {"type": "message_delta", "delta": {"stop_reason": "refusal", "stop_details": {"type": "refusal", "category": "cyber"}},
         "usage": {"output_tokens": 0}},
    )
    resp = provider(fake_http(events=events)).generate(ChatRequest("", [Message.user("x")]))
    assert resp.stop_reason == "refusal"
    assert resp.refusal_details == "cyber"


def test_non_streaming_parse(fake_http):
    data = {
        "model": "claude-opus-5-5",
        "content": [{"type": "text", "text": "hi"}, {"type": "tool_use", "id": "t1", "name": "make_box", "input": {"length": 3}}],
        "stop_reason": "tool_use",
        "usage": {"input_tokens": 10, "output_tokens": 4},
    }
    http = fake_http(json_response=data)
    cfg = ProviderConfig(kind="anthropic", model="claude-opus-5-5", api_key="k", stream=False)
    resp = create_provider(cfg, http).generate(ChatRequest("", [Message.user("x")], TOOLS))
    assert "stream" not in http.requests[0]["body"]
    assert "eager_input_streaming" not in http.requests[0]["body"]["tools"][0]
    assert resp.message.tool_calls[0].arguments == {"length": 3}


def test_missing_key():
    cfg = ProviderConfig(kind="anthropic", model="claude-opus-5-5", api_key_env="CAD_COPILOT_TEST_UNSET_KEY")
    with pytest.raises(ProviderError):
        create_provider(cfg).generate(ChatRequest("", [Message.user("x")]))


# ----------------------------------------------------------------------
# compacted conversations
# ----------------------------------------------------------------------

def _stream(blocks, stop, tokens, model="claude-opus-5-5"):
    """SSE events of a recorded response with these content blocks."""
    events = [{"type": "message_start", "message": {"model": model, "usage": {"input_tokens": tokens, "output_tokens": 1}}}]
    for i, b in enumerate(blocks):
        if b["type"] == "thinking":
            events += [{"type": "content_block_start", "index": i, "content_block": {"type": "thinking", "thinking": "", "signature": ""}},
                       {"type": "content_block_delta", "index": i, "delta": {"type": "thinking_delta", "thinking": b["thinking"]}},
                       {"type": "content_block_delta", "index": i, "delta": {"type": "signature_delta", "signature": b["signature"]}}]
        elif b["type"] == "text":
            events += [{"type": "content_block_start", "index": i, "content_block": {"type": "text", "text": ""}},
                       {"type": "content_block_delta", "index": i, "delta": {"type": "text_delta", "text": b["text"]}}]
        else:
            events += [{"type": "content_block_start", "index": i,
                        "content_block": {"type": "tool_use", "id": b["id"], "name": b["name"], "input": {}}},
                       {"type": "content_block_delta", "index": i,
                        "delta": {"type": "input_json_delta", "partial_json": json.dumps(b["input"])}}]
        events.append({"type": "content_block_stop", "index": i})
    events += [{"type": "message_delta", "delta": {"stop_reason": stop}, "usage": {"output_tokens": 40}},
               {"type": "message_stop"}]
    return sse(*events)


def _without_thinking(messages):
    return [{"role": m["role"], "content": [b for b in m["content"] if b.get("type") not in ("thinking", "redacted_thinking")]}
            for m in messages]


class RecordedClaude:
    """Answers like Claude with thinking (a signed block per response) and checks every request the way
    the API does: tool_use / tool_result pairing, and each replayed thinking block unchanged and preceded
    by the exact history (and earlier thinking blocks) that produced it."""

    def __init__(self):
        self.produced = {}  # signature -> (block, history without thinking, previous signature, system, tools)
        self.count = 0
        self.replayed = 0
        self.summaries = 0

    def respond(self, body, tokens):
        self.check(body)
        self.count += 1
        if not body.get("tools"):
            self.summaries += 1
            return _stream([{"type": "text", "text": "## Goal\nInspect the bracket each turn."}], "end_turn", tokens)
        sig = "sig-%d" % self.count
        thinking = {"type": "thinking", "thinking": "step %d" % self.count, "signature": sig}
        previous = [b["signature"] for m in body["messages"] for b in m["content"] if b.get("type") == "thinking"]
        self.produced[sig] = (thinking, _without_thinking(body["messages"]), previous[-1] if previous else None,
                              body.get("system"), body["tools"])
        if any(b.get("type") == "tool_result" for b in body["messages"][-1]["content"]):
            return _stream([thinking, {"type": "text", "text": "Checked (%d)." % self.count}], "end_turn", tokens)
        call = {"type": "tool_use", "id": "toolu_%d" % self.count, "name": "inspect", "input": {"n": self.count}}
        return _stream([thinking, {"type": "text", "text": "Inspecting."}, call], "tool_use", tokens)

    def check(self, body):
        messages = body["messages"]
        assert messages[0]["role"] == "user"
        for i, m in enumerate(messages):
            uses = [b["id"] for b in m["content"] if b.get("type") == "tool_use"] if m["role"] == "assistant" else []
            results = [b["tool_use_id"] for b in m["content"] if b.get("type") == "tool_result"] if m["role"] == "user" else []
            if uses:  # every tool_use is answered at the start of the next message
                nxt = messages[i + 1]["content"]
                assert [b.get("tool_use_id") for b in nxt[:len(uses)]] == uses
            if results:
                prev = messages[i - 1]
                assert prev["role"] == "assistant"
                assert results == [b["id"] for b in prev["content"] if b.get("type") == "tool_use"]
            if i:
                assert not (m["role"] == "assistant" == messages[i - 1]["role"])
        present = []
        for i, m in enumerate(messages):
            for b in m["content"]:
                if b.get("type") != "thinking":
                    continue
                block, history, previous, system, tools = self.produced[b["signature"]]
                assert b == block, "thinking block altered"
                assert _without_thinking(messages[:i]) == history, "history before %s changed" % b["signature"]
                assert (body.get("system"), body["tools"]) == (system, tools)
                # earlier blocks may only be removed from the front: the one before must still precede it
                assert not present or present[-1] == previous, "thinking removed from the middle"
                present.append(b["signature"])
                self.replayed += 1


def test_compacted_conversation_keeps_thinking_valid(scripted_http, long_conversation):
    claude = RecordedClaude()
    http = scripted_http(claude.respond, window=24000)
    agent = long_conversation(provider(http, thinking_display="summarized"), turns=30, window=24000, compact_every=11)
    assert claude.summaries >= 2 and claude.replayed > 30
    assert not agent.checkpoint.empty and max(r["tokens"] for r in http.requests) <= 24000
    # within a tool loop the thinking block of the call is replayed unchanged
    last = http.requests[-1]["body"]["messages"]
    assert last[-2]["role"] == "assistant" and last[-2]["content"][0]["type"] == "thinking"
    # assistant turns from before the last compaction were sent without their thinking
    first_kept = http.requests[-1]["body"]["messages"][1]
    assert first_kept["role"] == "assistant" and all(b["type"] != "thinking" for b in first_kept["content"])


def test_reactive_compaction_mid_tool_loop_drops_stale_thinking(scripted_http, long_conversation):
    claude = RecordedClaude()
    http = scripted_http(claude.respond, window=24000)
    p = provider(http)
    # the agent assumes a large window, so the provider's "too long" errors drive every compaction
    agent = long_conversation(p, turns=4, window=10 ** 6)
    agent.settings.context_window = 10 ** 6
    mid_loop = 0
    for i in range(4, 20):
        events = []
        assert agent.run("turn %d" % i, on_event=events.append).status == "done"
        step = 0
        for e in events:
            if e.kind == "status" and e.data.get("step"):
                step = e.data["step"]
            elif e.kind == "compacted" and e.data["mode"] == "reactive" and step > 1:
                mid_loop += 1  # compacted between a tool call and the next step
    assert mid_loop >= 1
    errors = [r for r in http.requests if r["tokens"] > 24000]
    assert errors and agent.context_window() == 24000 and not agent.checkpoint.empty
