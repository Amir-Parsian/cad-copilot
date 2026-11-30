from cad_copilot.llm import ChatRequest, Message, ProviderConfig, ToolSpec, create_provider
from cad_copilot.llm.gemini import to_gemini_schema
from cad_copilot.llm.types import ImageBlock, TextBlock, ToolResult

TOOLS = [ToolSpec("make_box", "Make a box", {"type": "object", "properties": {"length": {"type": "number", "default": 1}},
                                              "required": ["length"], "additionalProperties": False})]


def provider(http, **options):
    cfg = ProviderConfig(kind="gemini", model="gemini-test", api_key="g", max_tokens=500, options=options)
    return create_provider(cfg, http)


def cand(parts, finish=None, usage=None):
    c = {"candidates": [{"content": {"role": "model", "parts": parts}}], "modelVersion": "gemini-test"}
    if finish:
        c["candidates"][0]["finishReason"] = finish
    if usage:
        c["usageMetadata"] = usage
    return c


def test_schema_sanitizer():
    out = to_gemini_schema({
        "type": "object",
        "additionalProperties": False,
        "properties": {
            "a": {"type": ["number", "null"], "default": 2},
            "b": {"type": "array", "items": {"type": "integer", "minimum": 0}},
            "c": {"type": "object", "properties": {}},
            "d": {"type": "string", "enum": ["x", "y"]},
        },
    })
    assert "additionalProperties" not in out
    assert out["properties"]["a"] == {"type": "number", "nullable": True}
    assert out["properties"]["b"]["items"] == {"type": "integer", "minimum": 0}
    assert out["properties"]["c"]["type"] == "string"
    assert out["properties"]["d"]["enum"] == ["x", "y"]


def test_body_and_stream(fake_http):
    events = [
        cand([{"text": "Thinking about it", "thought": True}]),
        cand([{"text": "Here "}]),
        cand([{"text": "goes."}]),
        cand([{"functionCall": {"name": "make_box", "args": {"length": 3}}, "thoughtSignature": "SIG"}], finish="STOP",
             usage={"promptTokenCount": 50, "candidatesTokenCount": 10, "thoughtsTokenCount": 5, "cachedContentTokenCount": 20}),
    ]
    http = fake_http(events=events)
    p = provider(http, include_thoughts=True)
    resp = p.generate(ChatRequest("sys", [Message.user("hi")], TOOLS))
    req = http.requests[0]
    assert req["url"].endswith("/models/gemini-test:streamGenerateContent?alt=sse")
    assert req["headers"]["x-goog-api-key"] == "g"
    body = req["body"]
    assert body["systemInstruction"] == {"parts": [{"text": "sys"}]}
    assert body["generationConfig"] == {"maxOutputTokens": 500, "thinkingConfig": {"includeThoughts": True}}
    decl = body["tools"][0]["functionDeclarations"][0]
    assert "additionalProperties" not in decl["parameters"]

    assert resp.stop_reason == "tool_use"
    assert resp.message.text == "Here goes."
    call = resp.message.tool_calls[0]
    assert call.name == "make_box" and call.arguments == {"length": 3} and call.id.startswith("gcall_")
    assert resp.usage.input_tokens == 30 and resp.usage.cache_read_tokens == 20 and resp.usage.output_tokens == 15
    parts = resp.message.raw["content"]
    assert parts[1] == {"text": "Here goes."}  # streamed fragments merged
    assert parts[2]["thoughtSignature"] == "SIG"  # signature preserved for replay

    # replay + function response without a native id
    history = [Message.user("hi"), resp.message,
               Message("user", [ToolResult(call.id, "make_box", [TextBlock("made"), ImageBlock("IMG")])])]
    contents = p.convert_messages(history)
    assert contents[1] == {"role": "model", "parts": parts}
    fr = contents[2]["parts"][0]["functionResponse"]
    assert fr == {"name": "make_box", "response": {"result": "made"}}
    assert contents[2]["parts"][1] == {"inlineData": {"mimeType": "image/png", "data": "IMG"}}


def test_native_ids_are_echoed(fake_http):
    events = [cand([{"functionCall": {"id": "fc-1", "name": "make_box", "args": {}}}], finish="STOP")]
    p = provider(fake_http(events=events))
    resp = p.generate(ChatRequest("", [Message.user("x")], TOOLS))
    assert resp.message.tool_calls[0].id == "fc-1"
    out = p.convert_messages([Message.user("x"), resp.message, Message("user", [ToolResult("fc-1", "make_box", [], True)])])
    assert out[2]["parts"][0]["functionResponse"] == {"name": "make_box", "response": {"error": "(no output)"}, "id": "fc-1"}


def test_safety_block(fake_http):
    events = [{"promptFeedback": {"blockReason": "SAFETY"}}]
    resp = provider(fake_http(events=events)).generate(ChatRequest("", [Message.user("x")]))
    assert resp.stop_reason == "refusal"
