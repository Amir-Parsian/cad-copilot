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
    assert body["system"] == [{"type": "text", "text": "system prompt"}]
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
