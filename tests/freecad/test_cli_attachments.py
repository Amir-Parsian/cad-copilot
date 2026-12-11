"""``cad-copilot chat --image FILE``: the headless runner sends images and PDFs with the first request."""

import pytest

from cad_copilot import cli
from cad_copilot.agent import Agent
from cad_copilot.llm import ChatResponse, Message, ProviderConfig
from cad_copilot.llm.base import Provider
from cad_copilot.llm.types import STOP_END, TextBlock
from cad_copilot.scene.png import encode_png
from cad_copilot.tools import ToolContext, ToolRegistry

PDF = b"%PDF-1.7\n1 0 obj << /Type /Pages /Count 1 >> endobj\n2 0 obj << /Type /Page >> endobj\n%%EOF\n"


class Recording(Provider):
    kind = "fake"

    def __init__(self, model):
        super().__init__(ProviderConfig(kind="anthropic", model=model))
        self.requests = []

    def generate(self, request, on_event=None, cancel=None):
        self.requests.append(request.messages)
        return ChatResponse(Message("assistant", [TextBlock("a plate")]), STOP_END)


@pytest.fixture
def run_chat(tmp_path, monkeypatch, App):
    providers = []

    def fake_agent(settings, profile=None, gui=None, executor=None, approver=None, **kw):
        providers.append(Recording(profile.model))
        return Agent(providers[-1], ToolRegistry(), ToolContext(), "s")

    monkeypatch.setattr("cad_copilot.copilot.create_agent", fake_agent)

    def run(*argv):
        # the default profile is a local text-only model: use the Anthropic preset (it sees images)
        code = cli.main(["--config", str(tmp_path / "config.json"), "chat", "--profile", "anthropic",
                         "--allow-remote"] + list(argv))
        return code, providers[-1] if providers else None

    return run


def test_chat_with_images(run_chat, tmp_path, capsys):
    png, pdf = tmp_path / "sketch.png", tmp_path / "plate.pdf"
    png.write_bytes(encode_png(8, 6, b"\x40" * 144))
    pdf.write_bytes(PDF)
    code, provider = run_chat("--prompt", "model this", "--image", str(png), "--image", str(pdf))
    assert code == 0
    blocks = provider.requests[0][0].content
    assert [type(b).__name__ for b in blocks if not isinstance(b, TextBlock)] == ["ImageBlock", "DocumentBlock"]
    assert isinstance(blocks[-1], TextBlock) and blocks[-1].text == "model this"
    assert "(attached image (PNG))" in capsys.readouterr().out

    (tmp_path / "notes.txt").write_text("hi")
    code, _ = run_chat("--prompt", "x", "--image", str(tmp_path / "notes.txt"))
    assert code == 2 and "not a supported attachment" in capsys.readouterr().err
    code, _ = run_chat("--prompt", "x", "--model", "deepseek-chat", "--image", str(png))
    assert code == 2 and "cannot see images" in capsys.readouterr().err
