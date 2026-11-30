"""HTTP layer, config, session serialisation, markdown rendering and CLI."""

import io
import json
import os
import stat
import urllib.error

import pytest

from cad_copilot.agent.session import messages_from_json, messages_to_json, transcript_markdown
from cad_copilot.config import Profile, Settings, load_settings, save_settings
from cad_copilot.llm.http import CancelledError, CancelToken, HttpClient, HTTPStatusError, iter_sse
from cad_copilot.llm.types import ImageBlock, Message, TextBlock, ToolCall, ToolResult


def test_iter_sse():
    lines = ["event: a", "data: 1", "", ": keepalive", "data: x", "data: y", "", "data: tail"]
    assert list(iter_sse(iter(lines))) == [("a", "1"), (None, "x\ny"), (None, "tail")]


class FakeResp:
    def __init__(self, lines):
        self._lines = [l.encode() + b"\n" for l in lines]
        self.closed = False

    def __iter__(self):
        return iter(self._lines)

    def read(self):
        return b"".join(self._lines)

    def close(self):
        self.closed = True

    def __enter__(self):
        return self

    def __exit__(self, *a):
        self.close()


def http_error(code, body, headers=None):
    return urllib.error.HTTPError("http://x", code, "err", headers or {}, io.BytesIO(body.encode()))


def test_retries_then_succeeds(monkeypatch):
    attempts = []

    def opener(req, timeout):
        attempts.append(json.loads(req.data))
        if len(attempts) < 3:
            raise http_error(529, '{"error":{"type":"overloaded_error","message":"busy"}}', {"retry-after": "0"})
        return FakeResp(["data: {\"ok\": 1}", ""])

    client = HttpClient(max_retries=3, opener=opener)
    out = list(client.stream_sse("https://x", {}, {"q": 1}))
    assert out == [(None, '{"ok": 1}')] and len(attempts) == 3


def test_non_retryable_error_message():
    def opener(req, timeout):
        raise http_error(400, '{"type":"error","error":{"type":"invalid_request_error","message":"bad field"}}')

    with pytest.raises(HTTPStatusError) as exc:
        HttpClient(opener=opener).post_json("https://x", {}, {})
    assert exc.value.status == 400 and not exc.value.retryable
    assert exc.value.error_message() == "invalid_request_error: bad field"


def test_x_should_retry_false():
    err = HTTPStatusError(529, "{}", {"x-should-retry": "false"})
    assert not err.retryable


def test_cancel_token_closes_resources():
    tok = CancelToken()
    resp = FakeResp([])
    tok.register(resp)
    tok.cancel()
    assert resp.closed and tok.cancelled
    with pytest.raises(CancelledError):
        tok.raise_if_cancelled()
    late = FakeResp([])
    tok.register(late)  # registering after cancel closes immediately
    assert late.closed


def test_stream_cancelled_mid_way():
    tok = CancelToken()

    def opener(req, timeout):
        return FakeResp(["data: 1", "", "data: 2", ""])

    gen = HttpClient(opener=opener).stream_sse("https://x", {}, {}, tok)
    assert next(gen) == (None, "1")
    tok.cancel()
    with pytest.raises(CancelledError):
        next(gen)


def test_settings_roundtrip(tmp_path):
    path = str(tmp_path / "sub" / "config.json")
    s = Settings.default()
    s.profiles[0].api_key = "secret"
    s.custom_instructions = "Use PartDesign."
    save_settings(s, path)
    if os.name != "nt":
        assert stat.S_IMODE(os.stat(path).st_mode) == 0o600
    loaded = load_settings(path)
    assert loaded.profiles[0].api_key == "secret"
    assert loaded.custom_instructions == "Use PartDesign."
    assert loaded.active().id == s.active().id
    assert loaded.get_profile("ollama").kind == "openai"


def test_settings_tolerate_unknown_and_bad_files(tmp_path):
    path = tmp_path / "c.json"
    path.write_text(json.dumps({"profiles": [{"id": "a", "name": "A", "kind": "openai", "model": "m", "future": 1}],
                                "new_setting": True}))
    s = load_settings(str(path))
    assert s.profiles[0].name == "A"
    path.write_text("{broken")
    assert load_settings(str(path)).profiles  # falls back to defaults


def test_profile_key_resolution(monkeypatch):
    p = Profile.from_preset("anthropic")
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    assert not p.has_key and p.needs_key
    monkeypatch.setenv("ANTHROPIC_API_KEY", "from-env")
    assert p.has_key and p.to_provider_config().resolved_api_key() == "from-env"
    assert not Profile.from_preset("ollama").needs_key


def test_session_roundtrip():
    msgs = [
        Message("user", [TextBlock("<freecad_context>x</freecad_context>"), TextBlock("make a box"), ImageBlock("I")]),
        Message("assistant", [TextBlock("ok"), ToolCall("t1", "create_primitive", {"kind": "box"})],
                raw={"provider": "anthropic", "content": [{"type": "text", "text": "ok"}]}),
        Message("user", [ToolResult("t1", "create_primitive", [TextBlock("{}")], False)]),
    ]
    back = messages_from_json(messages_to_json(msgs))
    assert back[1].raw == msgs[1].raw
    assert back[1].tool_calls[0].arguments == {"kind": "box"}
    assert back[2].tool_results[0].tool_call_id == "t1"
    md = transcript_markdown(back)
    assert "make a box" in md and "freecad_context" not in md and "create_primitive" in md


def test_markdown_render():
    from cad_copilot.gui.render import markdown_to_html

    html = markdown_to_html("# Title\nSome **bold** and `code` <tag>\n\n- a\n- b\n\n```\nx < 1\n```\n1. one")
    assert "<h3>Title</h3>" in html
    assert "<b>bold</b>" in html and "&lt;tag&gt;" in html
    assert "<ul>" in html and "<li>a</li>" in html
    assert "<pre" in html and "x &lt; 1" in html
    assert "<ol>" in html


def test_cli_lists(capsys, tmp_path, monkeypatch):
    from cad_copilot.cli import main

    cfg = str(tmp_path / "c.json")
    assert main(["--config", cfg, "profiles"]) == 0
    out = capsys.readouterr().out
    assert "Anthropic" in out and "claude-opus-5-5" in out
    assert main(["tools"]) == 0
    assert "create_sketch" in capsys.readouterr().out
    monkeypatch.setenv("CAD_COPILOT_ARGS", "--config %s config-path" % cfg)
    assert main() == 0
    assert capsys.readouterr().out.strip() == cfg
