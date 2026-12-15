"""Images and PDFs the user attaches to a message: checks, provider wire formats, agent, compaction, web."""

import base64
import json
import struct

import pytest

from cad_copilot.agent import Agent
from cad_copilot.agent import compaction
from cad_copilot.agent.compaction import Checkpoint, build_view, estimate_block
from cad_copilot.agent.session import messages_from_json, messages_to_json, transcript_markdown
from cad_copilot.llm import ChatRequest, Message, ProviderConfig, create_provider
from cad_copilot.llm import attachments as att
from cad_copilot.llm.types import STOP_END, DocumentBlock, ImageBlock, TextBlock, ToolResult
from cad_copilot.scene.png import encode_png
from cad_copilot.tools import ToolContext, ToolRegistry

from test_agent import ScriptedProvider
from test_web import new_project, web  # noqa: F401 - the web app fixture

PNG = encode_png(4, 3, b"\x80" * 36)


def jpeg(width, height):
    app0 = b"\xff\xe0" + struct.pack(">H", 16) + b"JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00"
    sof = b"\xff\xc0" + struct.pack(">HBHHB", 17, 8, height, width, 3) + b"\x01\x22\x00\x02\x11\x01\x03\x11\x01"
    return b"\xff\xd8" + app0 + sof + b"\xff\xd9"


def webp_lossless(width, height):
    bits = (width - 1) | ((height - 1) << 14)
    body = b"VP8L" + struct.pack("<I", 5) + b"\x2f" + struct.pack("<I", bits)
    return b"RIFF" + struct.pack("<I", 4 + len(body)) + b"WEBP" + body


def webp_lossy(width, height):
    frame = b"\x00\x00\x00" + b"\x9d\x01\x2a" + struct.pack("<HH", width, height)
    return b"RIFF" + struct.pack("<I", 4 + 8 + len(frame)) + b"WEBP" + b"VP8 " + struct.pack("<I", len(frame)) + frame


def webp_extended(width, height):
    body = b"VP8X" + struct.pack("<I", 10) + b"\x00\x00\x00\x00" + (width - 1).to_bytes(3, "little") + \
        (height - 1).to_bytes(3, "little")
    return b"RIFF" + struct.pack("<I", 4 + len(body)) + b"WEBP" + body


GIF = b"GIF89a" + struct.pack("<HH", 10, 7) + b"\x00\x00\x00;"
PDF = (b"%PDF-1.7\n1 0 obj << /Type /Catalog /Pages 2 0 R >> endobj\n"
       b"2 0 obj << /Type /Pages /Kids [3 0 R 4 0 R] /Count 2 >> endobj\n"
       b"3 0 obj << /Type /Page /Parent 2 0 R >> endobj\n4 0 obj << /Type /Page /Parent 2 0 R >> endobj\n%%EOF\n")


# ----------------------------------------------------------------------
# checking attachments
# ----------------------------------------------------------------------

@pytest.mark.parametrize("data,media_type,size", [
    (PNG, "image/png", (4, 3)),
    (jpeg(640, 480), "image/jpeg", (640, 480)),
    (GIF, "image/gif", (10, 7)),
    (webp_lossless(300, 200), "image/webp", (300, 200)),
    (webp_lossy(1024, 768), "image/webp", (1024, 768)),
    (webp_extended(4000, 3000), "image/webp", (4000, 3000)),
])
def test_images_are_recognised_by_content(data, media_type, size):
    info = att.inspect(data, "whatever.bin")
    assert (info.media_type, (info.width, info.height), info.size) == (media_type, size, len(data))
    block = att.make_block(data, "photo")
    assert isinstance(block, ImageBlock) and block.media_type == media_type
    assert base64.b64decode(block.data) == data


def test_pdf_pages_and_block():
    info = att.inspect(PDF, "bracket.pdf")
    assert info.media_type == "application/pdf" and info.pages == 2
    block = att.make_block(PDF, "drawings/bracket.pdf")
    assert isinstance(block, DocumentBlock) and block.name == "bracket.pdf" and block.pages == 2
    assert att.describe(block) == "bracket.pdf (PDF, 2 pages)" and att.describe(ImageBlock("x")) == "image (PNG)"


def test_attachment_errors_say_what_to_do():
    with pytest.raises(att.AttachmentError, match="empty"):
        att.inspect(b"", "a.png")
    with pytest.raises(att.AttachmentError, match=r"photo.heic \(.heic\) is not a supported attachment.*PNG, JPEG"):
        att.inspect(b"\x00\x00\x00\x18ftypheic", "photo.heic")
    with pytest.raises(att.AttachmentError, match="images can be at most 3.8 MB.*long side"):
        att.inspect(jpeg(100, 100) + b"\x00" * att.MAX_IMAGE_BYTES, "big.jpg")
    with pytest.raises(att.AttachmentError, match="9000 x 100 pixels; images can be at most 8000"):
        att.inspect(jpeg(9000, 100), "wide.jpg")
    with pytest.raises(att.AttachmentError, match="damaged"):
        att.inspect(b"\x89PNG\r\n\x1a\n" + b"\x00" * 30, "broken.png")
    many = PDF.replace(b"/Count 2", b"/Count 250")
    with pytest.raises(att.AttachmentError, match="250 pages"):
        att.inspect(many, "book.pdf")
    blocks = [ImageBlock("AAAA")] * (att.MAX_ATTACHMENTS + 1)
    with pytest.raises(att.AttachmentError, match="at most %d attachments" % att.MAX_ATTACHMENTS):
        att.check_message(blocks)


def test_load_file(tmp_path):
    path = tmp_path / "sketch.png"
    path.write_bytes(PNG)
    assert att.load_file(str(path)).media_type == "image/png"
    with pytest.raises(att.AttachmentError, match="cannot read"):
        att.load_file(str(tmp_path / "missing.png"))


def test_capabilities():
    caps = att.capabilities
    assert caps("anthropic", "claude-opus-5-5") == {"images": True, "pdf": True}
    assert caps("gemini", "gemini-2.5-pro") == {"images": True, "pdf": True}
    assert caps("openai", "gpt-5", "https://api.openai.com/v1") == {"images": True, "pdf": True}
    assert caps("openai", "anthropic/claude-opus-5-5", "https://openrouter.ai/api/v1") == {"images": True, "pdf": True}
    # other OpenAI-compatible servers: images by model name, PDFs only when the profile says so
    assert caps("openai", "llava:13b", "http://localhost:11434/v1") == {"images": True, "pdf": False}
    assert caps("openai", "qwen3:14b", "http://localhost:11434/v1") == {"images": False, "pdf": False}
    assert caps("openai", "qwen3-vl:8b", "http://localhost:11434/v1")["images"] is True
    assert caps("openai", "qwen2.5vl:7b", "http://localhost:11434/v1")["images"] is True
    assert caps("openai", "openai/gpt-oss-120b", "https://api.groq.com/openai/v1")["images"] is False
    assert caps("openai", "deepseek-chat", "https://api.deepseek.com/v1")["images"] is False
    # explicit options win
    assert caps("openai", "qwen3:14b", "", {"vision": True}) == {"images": True, "pdf": False}
    assert caps("openai", "my-model", "http://x", {"pdf": True}) == {"images": True, "pdf": True}
    assert caps("anthropic", "claude-opus-5-5", "", {"vision": False}) == {"images": False, "pdf": False}
    assert caps("openai", "gpt-5", "https://api.openai.com/v1", {"pdf": "false"})["pdf"] is False


def test_unsupported_reason():
    img, doc = ImageBlock("AAAA"), DocumentBlock("AAAA", name="d.pdf")
    assert att.unsupported_reason([img, doc], True, True) is None
    text = att.unsupported_reason([img], False, False, "deepseek-chat")
    assert "(deepseek-chat) cannot see images" in text and "vision" in text
    text = att.unsupported_reason([doc], True, False)
    assert "cannot read PDF files" in text and "PNG or JPEG" in text


# ----------------------------------------------------------------------
# provider wire formats
# ----------------------------------------------------------------------

def user_message():
    return Message("user", [TextBlock("<freecad_context>doc</freecad_context>"), ImageBlock("SU1H", "image/jpeg"),
                            DocumentBlock("UERG", name="part.pdf", pages=1), TextBlock("model this")])


class Recorder:
    def __init__(self, response):
        self.response = response
        self.requests = []

    def post_json(self, url, headers, body, cancel=None):
        self.requests.append(json.loads(json.dumps(body)))
        return self.response


def anthropic(**options):
    http = Recorder({"content": [{"type": "text", "text": "ok"}], "stop_reason": "end_turn", "usage": {}})
    cfg = ProviderConfig(kind="anthropic", model="claude-opus-5-5", api_key="k", stream=False, options=options)
    return create_provider(cfg, http), http


def test_anthropic_sends_images_and_pdfs():
    p, http = anthropic()
    p.generate(ChatRequest("sys", [user_message()]))
    content = http.requests[0]["messages"][0]["content"]
    assert content[1] == {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg", "data": "SU1H"}}
    assert content[2] == {"type": "document", "title": "part.pdf",
                          "source": {"type": "base64", "media_type": "application/pdf", "data": "UERG"}}
    assert content[3] == {"type": "text", "text": "model this"}
    # a profile that turned vision off gets notes instead (e.g. a conversation continued on another model)
    p, http = anthropic(vision=False)
    p.generate(ChatRequest("sys", [user_message()]))
    texts = [b["text"] for b in http.requests[0]["messages"][0]["content"]]
    assert texts[1] == att.IMAGE_OMITTED and "part.pdf omitted" in texts[2]


def openai(base_url="https://api.openai.com/v1", **options):
    http = Recorder({"choices": [{"message": {"content": "ok"}, "finish_reason": "stop"}]})
    cfg = ProviderConfig(kind="openai", model="gpt-5", base_url=base_url, api_key="k", stream=False, options=options)
    return create_provider(cfg, http), http


def test_openai_sends_images_and_pdfs():
    p, http = openai()
    p.generate(ChatRequest("sys", [user_message()]))
    parts = http.requests[0]["messages"][1]["content"]
    assert parts[1] == {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64,SU1H"}}
    assert parts[2] == {"type": "file", "file": {"filename": "part.pdf", "file_data": "data:application/pdf;base64,UERG"}}
    # a server that is not known to read PDFs gets a note in place of the document
    p, http = openai("http://localhost:11434/v1")
    p.generate(ChatRequest("sys", [user_message()]))
    parts = http.requests[0]["messages"][1]["content"]
    assert parts[1]["type"] == "image_url" and parts[2] == {"type": "text", "text": att.omitted_note(user_message().content[2])}
    p, http = openai("http://localhost:11434/v1", pdf=True)
    p.generate(ChatRequest("sys", [user_message()]))
    assert http.requests[0]["messages"][1]["content"][2]["type"] == "file"


def test_gemini_sends_images_and_pdfs():
    http = Recorder({"candidates": [{"content": {"role": "model", "parts": [{"text": "ok"}]}, "finishReason": "STOP"}]})
    cfg = ProviderConfig(kind="gemini", model="gemini-2.5-pro", api_key="k", stream=False)
    create_provider(cfg, http).generate(ChatRequest("sys", [user_message()]))
    parts = http.requests[0]["contents"][0]["parts"]
    assert parts[1] == {"inlineData": {"mimeType": "image/jpeg", "data": "SU1H"}}
    assert parts[2] == {"inlineData": {"mimeType": "application/pdf", "data": "UERG"}}
    assert parts[3] == {"text": "model this"}


# ----------------------------------------------------------------------
# agent, compaction, sessions
# ----------------------------------------------------------------------

def test_agent_puts_attachments_before_the_request():
    provider = ScriptedProvider([("ok", [], STOP_END)])
    agent = Agent(provider, ToolRegistry(), ToolContext(), "s", context_builder=lambda: "<freecad_context>c</freecad_context>")
    agent.run("what is this?", images=[ImageBlock("AAAA"), DocumentBlock("BBBB", name="d.pdf")])
    blocks = agent.messages[0].content
    # the fake provider reads no PDFs: the image goes, the PDF becomes a note for the model
    assert [type(b).__name__ for b in blocks] == ["TextBlock", "ImageBlock", "TextBlock", "TextBlock"]
    assert blocks[2].text == "what is this?" and "a PDF document (d.pdf)" in blocks[3].text
    assert agent.messages[0].attachments == [blocks[1]]

    # an image without words
    provider = ScriptedProvider([("ok", [], STOP_END)])
    agent = Agent(provider, ToolRegistry(), ToolContext(), "s")
    agent.run("", images=[ImageBlock("AAAA")])
    assert [type(b).__name__ for b in agent.messages[0].content] == ["ImageBlock"]


def test_compaction_drops_old_user_images_and_pdfs():
    doc = DocumentBlock("QUJD" * 1000, name="plan.pdf", pages=3)
    old = Message("user", [ImageBlock("AAAA"), doc, TextBlock("make this")])
    messages = [old, Message.assistant("done"), Message.user("next"), Message.assistant("ok")]
    assert estimate_block(doc) == 3 * compaction.PAGE_TOKENS
    assert estimate_block(DocumentBlock("QUJD" * 100000)) == 3 * compaction.PAGE_TOKENS  # ~300 kB, pages unknown
    view = build_view(messages, Checkpoint(images_upto=2))
    assert [b.text for b in view[0].content] == [compaction.IMAGE_REMOVED, "[PDF document plan.pdf removed to save context]",
                                                 "make this"]
    assert build_view(messages, Checkpoint())[0] is old  # untouched without a checkpoint
    # automatic compaction drops them first, like screenshots
    first = compaction.candidates(messages + [Message.user("a"), Message.assistant("b")], Checkpoint(), 1, "auto")[0]
    assert first.images_upto > 0
    text = compaction.render_message(old)
    assert "[1 image(s) attached]" in text and "[PDF attached: plan.pdf]" in text


def test_session_round_trip_and_markdown():
    messages = [Message("user", [ImageBlock("AAAA", "image/webp"), DocumentBlock("BBBB", name="d.pdf", pages=2),
                                 TextBlock("hi")]), Message.assistant("ok")]
    back = messages_from_json(messages_to_json(messages))
    assert back[0].content[0] == messages[0].content[0]
    assert back[0].content[1] == DocumentBlock("BBBB", "application/pdf", "d.pdf", 2)
    md = transcript_markdown(back)
    assert "*[image (WEBP) attached]*" in md and "*[d.pdf (PDF, 2 pages) attached]*" in md


# ----------------------------------------------------------------------
# web app
# ----------------------------------------------------------------------

def attach(c, pid, name, data):
    from urllib.parse import quote

    return c.json("POST", "/api/projects/%s/attachments?name=%s" % (pid, quote(name)), data=data,
                  headers={"Content-Type": "application/octet-stream"})


def test_web_attachments_reach_the_model_and_stay_in_the_transcript(web):  # noqa: F811
    c = web.client
    pid = new_project(c)
    status, meta = attach(c, pid, "sketch.png", PNG)
    assert status == 201, meta
    assert meta["media_type"] == "image/png" and (meta["width"], meta["height"]) == (4, 3) and len(meta["id"]) == 24
    assert attach(c, pid, "again.png", PNG)[1]["id"] == meta["id"]  # stored once, by content

    web.provider.script = ["A 4 x 3 px grey image."]
    events = c.chat(pid, "what is this?", attachments=[meta["id"]])
    user = events[0]
    assert user["kind"] == "user" and user["attachments"] == [{"id": meta["id"], "media_type": "image/png"}]
    sent = web.provider.requests[0][0].content
    image = next(b for b in sent if isinstance(b, ImageBlock))
    assert base64.b64decode(image.data) == PNG

    # the transcript shows the thumbnail after a reload, and the image is served from the project
    p = c.json("GET", "/api/projects/" + pid)[1]
    assert p["transcript"][0]["attachments"] == [{"id": meta["id"], "media_type": "image/png"}]
    status, headers, body = c.request("GET", "/api/projects/%s/attachments/%s" % (pid, meta["id"]))
    assert status == 200 and body == PNG and headers["Content-Type"] == "image/png"
    assert "sandbox" in headers["Content-Security-Policy"] and "immutable" in headers["Cache-Control"]

    # a missing file (an older conversation, a copied project) is written back from the conversation
    path, _ = web.service.attachments.find(pid, meta["id"])
    import os
    import time
    for attempt in range(50):  # Windows: the server may still be closing the file it has just sent
        try:
            os.remove(path)
            break
        except PermissionError:
            time.sleep(0.1)
    assert not os.path.exists(path)
    assert c.request("GET", "/api/projects/%s/attachments/%s" % (pid, meta["id"]))[2] == PNG
    assert c.request("GET", "/api/projects/%s/attachments/%s" % (pid, "0" * 24))[0] == 404

    # an image alone is a message too
    web.provider.script = ["ok"]
    events = c.chat(pid, "", attachments=[meta["id"]])
    assert events[0]["text"] == "" and events[0]["attachments"]
    assert c.json("GET", "/api/projects/" + pid)[1]["transcript"][-2]["attachments"]


def test_web_attachment_limits_and_capabilities(web):  # noqa: F811
    c = web.client
    pid = new_project(c)
    status, data = attach(c, pid, "notes.txt", b"hello")
    assert status == 415 and "not a supported attachment" in data["error"]
    status, data = attach(c, pid, "huge.jpg", jpeg(10, 10) + b"\x00" * 70000)  # over the test server's 64 kB
    assert status == 413
    status, data = attach(c, pid, "wide.jpg", jpeg(9000, 10))
    assert status == 400 and "8000 pixels" in data["error"]
    assert c.json("POST", "/api/projects/%s/chat" % pid, {"message": ""})[0] == 400
    status, data = c.json("POST", "/api/projects/%s/chat" % pid, {"message": "x", "attachments": ["f" * 24]})
    assert status == 409 and "attach the file again" in data["error"]

    # the fake model reads no PDFs: the user hears why before the turn starts
    status, doc = attach(c, pid, "plan.pdf", PDF)
    assert status == 201 and doc["pages"] == 2
    status, data = c.json("POST", "/api/projects/%s/chat" % pid, {"message": "build it", "attachments": [doc["id"]]})
    assert status == 422 and "cannot read PDF files" in data["error"]
    status, img = attach(c, pid, "photo.jpg", jpeg(20, 10))
    web.provider.config.options["vision"] = False
    status, data = c.json("POST", "/api/projects/%s/chat" % pid, {"message": "build it", "attachments": [img["id"]]})
    assert status == 422 and "cannot see images" in data["error"]
    web.provider.config.options["vision"] = True

    # the page learns the limits and what each profile's model accepts
    info = c.json("GET", "/api/info")[1]
    assert info["attachments"]["max_image_bytes"] == att.MAX_IMAGE_BYTES and "application/pdf" in info["attachments"]["types"]
    listed = c.json("GET", "/api/profiles")[1]["profiles"]
    profiles = {p["kind"]: p for p in listed}
    assert (profiles["anthropic"]["images"], profiles["anthropic"]["pdf"]) == (True, True)
    for p in listed:  # every profile says what its model takes, by the same rules as the server
        prof = web.settings.get_profile(p["id"])
        assert {"images": p["images"], "pdf": p["pdf"]} == att.capabilities(prof.kind, prof.model, prof.base_url,
                                                                             prof.options), p["name"]


def test_tool_results_keep_their_images():
    # attachments in tool results are not user attachments
    m = Message("user", [ToolResult("c", "shot", [ImageBlock("AAAA")])])
    assert m.attachments == []


def test_page_loads_the_attachments_script(web):  # noqa: F811
    c = web.client
    page = c.request("GET", "/")[2].decode()
    assert "/static/attachments.js" in page and "/static/attachments.css" in page
    for name in ("attachments.js", "attachments.css"):
        status, _, body = c.request("GET", "/static/" + name)
        assert status == 200 and body
