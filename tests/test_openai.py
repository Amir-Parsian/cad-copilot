import json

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
    assert out == [{"role": "user", "content": "look"}]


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
