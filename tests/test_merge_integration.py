"""How the features of separate branches work together: attachments (images, PDFs) with Retry/Edit
and the version history's turn numbers."""

from cad_copilot.llm.attachments import ATTACHMENT_NOTE_PREFIX
from cad_copilot.llm.types import DocumentBlock, ImageBlock, Message, TextBlock
from cad_copilot.web.conversation import user_turns
from cad_copilot.web.conversations import user_texts
from cad_copilot.web.service import transcript_entries

from test_attachments import PNG, attach
from test_web import new_project, web  # noqa: F401 - the web app fixture


def _png_b64():
    import base64

    return base64.b64encode(PNG).decode("ascii")


def test_attachments_belong_to_their_request_and_the_model_note_is_not_one():
    ctx = TextBlock("<freecad_context>\nUser selection: Box: Face1\n</freecad_context>")
    img = ImageBlock(_png_b64(), "image/png")
    pdf = DocumentBlock("JVBERi0=", "application/pdf", name="d.pdf", pages=1)
    note = TextBlock(ATTACHMENT_NOTE_PREFIX + "a PDF document, but the current model cannot take it.]")
    messages = [Message("user", [ctx, img, pdf, TextBlock("model this"), note]),
                Message("assistant", [TextBlock("Done.")]),
                Message("user", [TextBlock("thanks")])]
    turns = user_turns(messages)
    assert [t.text for t in turns] == ["model this", "thanks"]
    assert turns[0].pos == (0, 0) and turns[0].context == ctx.text and turns[0].attachments == (img, pdf)
    assert user_texts(messages) == ["model this", "thanks"]
    entries = transcript_entries(messages)
    users = [e for e in entries if e["kind"] == "user"]
    assert [(e["text"], e["turn"]) for e in users] == [("model this", 0), ("thanks", 1)]
    assert len(users[0]["attachments"]) == 2


def test_retry_sends_the_attachments_again(web):  # noqa: F811
    c = web.client
    pid = new_project(c)
    meta = attach(c, pid, "sketch.png", PNG)[1]
    web.provider.script = ["A grey image."]
    c.chat(pid, "what is this?", attachments=[meta["id"]])
    web.provider.requests.clear()
    web.provider.script = ["Still a grey image."]
    status, data = c.json("POST", "/api/projects/%s/retry" % pid, {})
    assert status == 202, data
    events = c.stream(pid, data["turn"])
    assert events[0]["kind"] == "user" and events[0]["attachments"] == [{"id": meta["id"], "media_type": "image/png"}]
    sent = web.provider.requests[0][-1].content
    assert any(isinstance(b, ImageBlock) for b in sent) and sent[-1].text == "what is this?"
    users = [e for e in c.json("GET", "/api/projects/" + pid)[1]["transcript"] if e["kind"] == "user"]
    assert len(users) == 1 and users[0]["attachments"][0]["id"] == meta["id"]


def test_the_loop_guard_note_is_not_a_request():
    from cad_copilot.agent.guard import NUDGE_PREFIX
    from cad_copilot.llm.attachments import LOOP_GUARD_PREFIX
    from cad_copilot.llm.types import ToolCall, ToolResult

    assert LOOP_GUARD_PREFIX == NUDGE_PREFIX
    messages = [Message("user", [TextBlock("make a box")]),
                Message("assistant", [ToolCall("t1", "measure", {})]),
                Message("user", [ToolResult("t1", "measure", "{}"), TextBlock(NUDGE_PREFIX + " Try something else.")]),
                Message("assistant", [TextBlock("Done.")])]
    assert [t.text for t in user_turns(messages)] == ["make a box"]
    assert user_texts(messages) == ["make a box"]
    entries = transcript_entries(messages)
    assert [e["kind"] for e in entries] == ["user", "tool", "notice", "assistant"]


# ----------------------------------------------------------------------
# attachments through the OpenAI Responses API provider (from main)
# ----------------------------------------------------------------------

def _responses_provider(**options):
    from cad_copilot.llm import ProviderConfig, create_provider

    cfg = ProviderConfig(kind="openai_responses", model="gpt-test", base_url="https://api.openai.com/v1",
                         api_key="k", max_tokens=1000, options=options)
    return create_provider(cfg, None)


def test_responses_sends_attached_images_and_pdfs():
    from cad_copilot.llm.types import DocumentBlock, ImageBlock, Message, TextBlock

    msg = Message("user", [ImageBlock("aW1n", "image/png"), DocumentBlock("cGRm", "application/pdf", "plate.pdf"),
                           TextBlock("model this")])
    parts = _responses_provider().convert_messages([msg])[0]["content"]
    assert parts[0] == {"type": "input_image", "image_url": "data:image/png;base64,aW1n"}
    assert parts[1] == {"type": "input_file", "filename": "plate.pdf",
                        "file_data": "data:application/pdf;base64,cGRm"}
    assert parts[2] == {"type": "input_text", "text": "model this"}


def test_responses_says_what_a_text_only_model_was_not_sent():
    from cad_copilot.llm.types import DocumentBlock, ImageBlock, Message, TextBlock

    msg = Message("user", [ImageBlock("aW1n", "image/png"), DocumentBlock("cGRm", "application/pdf", "plate.pdf"),
                           TextBlock("model this")])
    content = _responses_provider(vision=False, pdf=False).convert_messages([msg])[0]["content"]
    assert isinstance(content, str) and "model this" in content
    assert "aW1n" not in content and "cGRm" not in content and content.count("[") >= 2
