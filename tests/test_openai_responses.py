import json

import pytest

from cad_copilot.llm import ChatRequest, ContextLengthError, Message, ProviderConfig, ProviderError, ToolSpec, create_provider
from cad_copilot.llm.presets import PRESETS_BY_ID
from cad_copilot.llm.types import ImageBlock, TextBlock, ToolCall, ToolResult

TOOLS = [ToolSpec("make_box", "Make a box", {"type": "object", "properties": {"length": {"type": "number"}}})]

REASONING_ITEM = {"type": "reasoning", "id": "rs_1", "summary": [{"type": "summary_text", "text": "Plan the box."}],
                  "encrypted_content": "ENC"}
MESSAGE_ITEM = {"type": "message", "id": "msg_1", "status": "completed", "role": "assistant",
                "content": [{"type": "output_text", "text": "Let me build it.", "annotations": []}]}
CALL_A = {"type": "function_call", "id": "fc_1", "status": "completed", "call_id": "call_a", "name": "make_box",
          "arguments": '{"length": 5}'}
CALL_B = {"type": "function_call", "id": "fc_2", "status": "completed", "call_id": "call_b", "name": "make_box",
          "arguments": "{}"}
USAGE = {"input_tokens": 100, "input_tokens_details": {"cached_tokens": 60}, "output_tokens": 20}


def provider(http, **options):
    cfg = ProviderConfig(kind="openai_responses", model="gpt-test", base_url="https://api.example.com/v1/",
                         api_key="k", max_tokens=1000, options=options)
    return create_provider(cfg, http)


def ev(kind, **fields):
    return dict(fields, type=kind)


STREAM = [
    ev("response.created", response={"model": "gpt-test", "status": "in_progress", "output": []}),
    ev("response.output_item.added", output_index=0, item=dict(REASONING_ITEM, summary=[])),
    ev("response.reasoning_summary_text.delta", output_index=0, summary_index=0, delta="Plan the box."),
    ev("response.output_item.done", output_index=0, item=REASONING_ITEM),
    ev("response.output_item.added", output_index=1, item=dict(MESSAGE_ITEM, content=[])),
    ev("response.output_text.delta", output_index=1, content_index=0, delta="Let me "),
    ev("response.output_text.delta", output_index=1, content_index=0, delta="build it."),
    ev("response.output_item.done", output_index=1, item=MESSAGE_ITEM),
    ev("response.output_item.added", output_index=2, item=dict(CALL_A, arguments="")),
    ev("response.function_call_arguments.delta", output_index=2, delta='{"len'),
    ev("response.function_call_arguments.delta", output_index=2, delta='gth": 5}'),
    ev("response.output_item.done", output_index=2, item=CALL_A),
    ev("response.output_item.added", output_index=3, item=dict(CALL_B, arguments="")),
    ev("response.output_item.done", output_index=3, item=CALL_B),
    ev("response.completed", response={"model": "gpt-test", "status": "completed", "usage": USAGE,
                                       "output": [REASONING_ITEM, MESSAGE_ITEM, CALL_A, CALL_B]}),
]


def test_body(fake_http):
    http = fake_http(events=STREAM)
    provider(http, reasoning_effort="high", reasoning_summary="auto").generate(
        ChatRequest("sys", [Message.user("hi")], TOOLS))
    req = http.requests[0]
    assert req["url"] == "https://api.example.com/v1/responses"
    assert req["headers"]["Authorization"] == "Bearer k"
    body = req["body"]
    assert body["instructions"] == "sys"
    assert body["input"] == [{"role": "user", "content": "hi"}]
    assert body["max_output_tokens"] == 1000 and body["stream"] is True and body["store"] is False
    assert body["tools"][0] == {"type": "function", "name": "make_box", "description": "Make a box",
                                "parameters": TOOLS[0].parameters, "strict": False}
    assert body["reasoning"] == {"effort": "high", "summary": "auto"}
    assert body["include"] == ["reasoning.encrypted_content"]


def test_no_reasoning_options_sends_none(fake_http):
    http = fake_http(events=STREAM)
    provider(http).generate(ChatRequest("", [Message.user("hi")]))
    body = http.requests[0]["body"]
    assert "reasoning" not in body and "include" not in body and "tools" not in body and "instructions" not in body


def test_stream(fake_http):
    events = []
    resp = provider(fake_http(events=STREAM)).generate(ChatRequest("", [Message.user("hi")], TOOLS), events.append)
    assert resp.stop_reason == "tool_use"
    assert resp.message.text == "Let me build it."
    assert resp.message.content[0].type == "thinking" and resp.message.content[0].text == "Plan the box."
    calls = resp.message.tool_calls
    assert [c.id for c in calls] == ["call_a", "call_b"]
    assert calls[0].arguments == {"length": 5} and calls[1].arguments == {}
    assert resp.usage.input_tokens == 40 and resp.usage.cache_read_tokens == 60 and resp.usage.output_tokens == 20
    assert resp.model == "gpt-test"
    kinds = [e.kind for e in events]
    assert kinds[0] == "thinking" and kinds.count("text") == 2 and kinds.count("tool_call_start") == 2
    deltas = [e for e in events if e.kind == "tool_call_delta"]
    assert "".join(e.text for e in deltas) == '{"length": 5}'
    assert {(e.tool_name, e.tool_call_id) for e in deltas} == {("make_box", "call_a")}


def test_stream_without_final_output_uses_finished_items(fake_http):
    events = STREAM[:-1] + [ev("response.completed", response={"status": "completed", "usage": USAGE})]
    resp = provider(fake_http(events=events)).generate(ChatRequest("", [Message.user("hi")], TOOLS))
    assert resp.message.text == "Let me build it." and len(resp.message.tool_calls) == 2
    assert resp.model == "gpt-test"


def test_raw_replay_keeps_reasoning_and_drops_store_ids(fake_http):
    p = provider(fake_http(events=STREAM))
    resp = p.generate(ChatRequest("", [Message.user("hi")], TOOLS))
    results = Message("user", [ToolResult("call_a", "make_box", [TextBlock("ok")]),
                               ToolResult("call_b", "make_box", [TextBlock("ok too")], is_error=True)])
    out = p.convert_messages([Message.user("hi"), resp.message, results])
    assert out[1] == {"type": "reasoning", "summary": REASONING_ITEM["summary"], "encrypted_content": "ENC"}
    assert out[2]["type"] == "message" and "id" not in out[2] and "status" not in out[2]
    assert out[3] == {"type": "function_call", "call_id": "call_a", "name": "make_box", "arguments": '{"length": 5}'}
    assert out[5] == {"type": "function_call_output", "call_id": "call_a", "output": "ok"}
    assert out[6] == {"type": "function_call_output", "call_id": "call_b", "output": "ERROR: ok too"}


def test_store_keeps_ids(fake_http):
    p = provider(fake_http(events=STREAM), store=True, reasoning_effort="low")
    resp = p.generate(ChatRequest("", [Message.user("hi")], TOOLS))
    assert p.convert_messages([resp.message])[0]["id"] == "rs_1"
    body = p.build_body(ChatRequest("", [Message.user("hi")]), True)
    assert body["store"] is True and "include" not in body


def test_messages_from_another_provider(fake_http):
    p = provider(fake_http())
    other = Message("assistant", [TextBlock("x"), ToolCall("c1", "make_box", {"length": 1})],
                    raw={"provider": "anthropic", "content": [{"type": "text", "text": "x"}]})
    out = p.convert_messages([Message.user("go"), other])
    assert out[1] == {"role": "assistant", "content": "x"}
    assert out[2] == {"type": "function_call", "call_id": "c1", "name": "make_box", "arguments": json.dumps({"length": 1})}


def test_tool_images(fake_http):
    results = Message("user", [ToolResult("c1", "make_box", [TextBlock("ok"), ImageBlock("BASE64")])])
    inline = provider(fake_http()).convert_messages([results])
    assert inline == [{"type": "function_call_output", "call_id": "c1", "output": [
        {"type": "input_text", "text": "ok"},
        {"type": "input_image", "image_url": "data:image/png;base64,BASE64"}]}]
    follow = provider(fake_http(), tool_images="user_message").convert_messages([results])
    assert follow[0]["output"] == "ok"
    assert follow[1]["role"] == "user" and follow[1]["content"][1]["image_url"] == "data:image/png;base64,BASE64"
    dropped = provider(fake_http(), tool_images="drop").convert_messages([results])
    assert dropped == [{"type": "function_call_output", "call_id": "c1", "output": "ok"}]
    blind = provider(fake_http(), vision=False).convert_messages(
        [Message("user", [ToolResult("c1", "make_box", [ImageBlock("X")]), TextBlock("look"), ImageBlock("Y")])])
    # the user's own image is replaced by a note, so the model can say it did not see it
    assert blind == [{"type": "function_call_output", "call_id": "c1", "output": "(image omitted)"},
                     {"role": "user", "content": "look\n\n[image omitted: the current model does not accept images]"}]


def test_user_images(fake_http):
    out = provider(fake_http()).convert_messages([Message("user", [TextBlock("look"), ImageBlock("X", "image/jpeg")])])
    assert out == [{"role": "user", "content": [{"type": "input_text", "text": "look"},
                                                {"type": "input_image", "image_url": "data:image/jpeg;base64,X"}]}]


def test_non_streaming(fake_http):
    data = {"model": "m", "status": "completed", "output": [MESSAGE_ITEM], "usage": {"input_tokens": 3, "output_tokens": 1}}
    cfg = ProviderConfig(kind="openai_responses", model="m", base_url="https://api.example.com/v1", stream=False)
    http = fake_http(json_response=data)
    resp = create_provider(cfg, http).generate(ChatRequest("", [Message.user("x")]))
    assert "stream" not in http.requests[0]["body"]
    assert resp.stop_reason == "end_turn" and resp.message.text == "Let me build it." and resp.usage.input_tokens == 3


@pytest.mark.parametrize("response, stop", [
    ({"status": "incomplete", "incomplete_details": {"reason": "max_output_tokens"}, "output": [MESSAGE_ITEM]}, "max_tokens"),
    ({"status": "incomplete", "incomplete_details": {"reason": "content_filter"}, "output": []}, "refusal"),
    ({"status": "completed", "output": [{"type": "message", "role": "assistant",
                                         "content": [{"type": "refusal", "refusal": "No."}]}]}, "refusal"),
])
def test_stop_reasons(fake_http, response, stop):
    cfg = ProviderConfig(kind="openai_responses", model="m", base_url="https://x/v1", stream=False)
    resp = create_provider(cfg, fake_http(json_response=response)).generate(ChatRequest("", [Message.user("x")]))
    assert resp.stop_reason == stop


def test_refusal_details(fake_http):
    data = {"status": "completed", "output": [{"type": "message", "role": "assistant",
                                               "content": [{"type": "refusal", "refusal": "No."}]}]}
    cfg = ProviderConfig(kind="openai_responses", model="m", base_url="https://x/v1", stream=False)
    assert create_provider(cfg, fake_http(json_response=data)).generate(
        ChatRequest("", [Message.user("x")])).refusal_details == "No."


def test_stream_errors(fake_http):
    too_long = [ev("response.created", response={}),
                ev("response.failed", response={"status": "failed", "error": {
                    "code": "context_length_exceeded", "message": "Your input exceeds the context window of this model."}})]
    with pytest.raises(ContextLengthError):
        provider(fake_http(events=too_long)).generate(ChatRequest("", [Message.user("x")]))
    overloaded = [ev("error", code="server_error", message="The server had an error.")]
    with pytest.raises(ProviderError) as exc:
        provider(fake_http(events=overloaded)).generate(ChatRequest("", [Message.user("x")]))
    assert exc.value.retryable and not isinstance(exc.value, ContextLengthError)


def test_api_key_header_variant(fake_http):
    http = fake_http(events=STREAM)
    provider(http, auth="api-key").generate(ChatRequest("", [Message.user("hi")]))
    assert http.requests[0]["headers"] == {"api-key": "k"}


def test_openai_preset_uses_responses():
    preset = PRESETS_BY_ID["openai"]
    assert preset.kind == "openai_responses" and preset.model.startswith("gpt-6.2")


# ----------------------------------------------------------------------
# compacted conversations
# ----------------------------------------------------------------------

def check_pairing(body):
    """Every function call answered right after it, every output by a call before it."""
    items = body["input"]
    assert items[0].get("role") == "user"
    pending = []
    for item in items:
        if item.get("type") == "function_call":
            pending.append(item["call_id"])
        elif item.get("type") == "function_call_output":
            assert pending and item["call_id"] == pending.pop(0)
        else:
            assert not pending, "function calls not answered before %r" % item
    assert not pending


class FakeOpenAI:
    def __init__(self):
        self.count = self.summaries = 0

    def respond(self, body, tokens):
        check_pairing(body)
        self.count += 1
        usage = {"input_tokens": tokens, "output_tokens": 20}
        last = body["input"][-1]

        def done(*items):
            return [ev("response.completed", response={"model": "gpt-test", "status": "completed",
                                                       "usage": usage, "output": list(items)})]

        def text(t):
            return {"type": "message", "id": "msg_%d" % self.count, "role": "assistant",
                    "content": [{"type": "output_text", "text": t}]}

        if not body.get("tools"):
            self.summaries += 1
            return done(text("## Goal\nInspect the bracket."))
        if last.get("type") == "function_call_output":
            return done(text("Checked."))
        call = {"type": "function_call", "id": "fc_%d" % self.count, "call_id": "call_%d" % self.count,
                "name": "inspect", "arguments": json.dumps({"n": self.count})}
        return done({"type": "reasoning", "id": "rs_%d" % self.count, "summary": [], "encrypted_content": "E"},
                    text("Inspecting."), call)


def test_compacted_conversation_requests_are_well_formed(scripted_http, long_conversation):
    fake = FakeOpenAI()
    http = scripted_http(fake.respond, window=24000)
    agent = long_conversation(provider(http), turns=30, window=24000, compact_every=11)
    assert fake.summaries >= 2 and not agent.checkpoint.empty
    assert max(r["tokens"] for r in http.requests) <= 24000
    assert len(agent.messages) == 120
