"""HTTP layer, config, session serialisation, markdown rendering and CLI."""

import io
import json
import os
import stat
import urllib.error

import pytest

from cad_copilot.agent.session import messages_from_json, messages_to_json, transcript_markdown
from cad_copilot.config import Profile, Settings, config_warning, load_settings, save_settings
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


def test_stream_cut_mid_chunk_is_a_connection_error():
    import http.client

    class CutResp(FakeResp):
        def __iter__(self):
            yield b"data: 1\n"
            yield b"\n"
            raise http.client.IncompleteRead(b"da")

    gen = HttpClient(opener=lambda req, timeout: CutResp([])).stream_sse("https://x", {}, {})
    assert next(gen) == (None, "1")
    with pytest.raises(ConnectionError, match="IncompleteRead"):
        next(gen)


def test_blank_assistant_turns_are_repaired_on_load():
    blank = Message("assistant", [TextBlock("")], raw={"provider": "anthropic", "content": []})
    loaded = messages_from_json(messages_to_json([Message.user("hi"), blank, Message.user("again")]))
    assert [m.role for m in loaded] == ["user", "assistant", "user"]
    assert loaded[1].text.strip() and loaded[1].raw is None and not loaded[1].is_blank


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


def _keyed_settings(key="sk-keep-me"):
    s = Settings.default()
    s.profiles[0].api_key = key
    s.profiles.append(Profile(id="abcd1234", name="Mine", kind="openai", model="m", api_key="sk-mine"))
    return s


def _damaged(folder, name="config.json"):
    return sorted(n for n in os.listdir(str(folder)) if n.startswith(name + ".damaged-"))


@pytest.mark.parametrize("damage", [
    '{"profiles": [{"id": "a", "name": "A", "kind": "openai", "model": "m", "api_ke',  # truncated
    "",  # emptied
    "[1, 2, 3]",  # not an object
    '{"profiles": "many"}',
    '{"profiles": [{"id": "a", "name": "A", "kind": "openai", "model": 5}]}',
    '{"profiles": [{"id": "a", "name": "A"}]}',
    '{"max_steps": "forty", "profiles": []}',
    '{"auto_approve_python": "yes"}',
])
def test_damaged_settings_restored_from_backup_and_kept(tmp_path, capsys, damage):
    """A damaged settings file is set aside (not lost), the last good version (.bak) is used and put
    back, the user is warned, and the next save keeps every API key."""
    path = str(tmp_path / "config.json")
    save_settings(_keyed_settings(), path)
    assert os.path.isfile(path + ".bak")
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(damage)
    loaded = load_settings(path)
    assert loaded.profiles[0].api_key == "sk-keep-me" and loaded.get_profile("Mine").api_key == "sk-mine"
    kept = _damaged(tmp_path)
    assert len(kept) == 1
    with open(str(tmp_path / kept[0]), encoding="utf-8") as fh:
        assert fh.read() == damage  # byte for byte
    err = capsys.readouterr().err
    assert "could not be read" in err and kept[0] in err and ".bak" in err
    assert kept[0] in config_warning(path)
    # the good version is back in place: later loads are quiet and the next save loses nothing
    assert load_settings(path).get_profile("Mine").api_key == "sk-mine"
    assert capsys.readouterr().err == ""
    loaded.custom_instructions = "changed"
    save_settings(loaded, path)
    again = load_settings(path)
    assert again.custom_instructions == "changed" and again.get_profile("Mine").api_key == "sk-mine"
    assert again.profiles[0].api_key == "sk-keep-me"
    assert config_warning(path) == ""  # saved again by the user: the warning has served its purpose
    assert _damaged(tmp_path) == kept


def test_damaged_settings_without_backup_never_overwritten(tmp_path, capsys):
    path = str(tmp_path / "config.json")
    damaged = '{"profiles": [{"id": "a", "name": "A", "kind": "anthropic", "model": "m", "api_key": "sk-precious"'
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(damaged)
    s = load_settings(path)
    assert s.profiles and all(p.api_key == "" for p in s.profiles)  # defaults
    kept = _damaged(tmp_path)
    assert len(kept) == 1 and "Default settings" in config_warning(path)
    assert "could not be read" in capsys.readouterr().err
    save_settings(s, path)  # the defaults are saved: the damaged file is still there, untouched
    with open(str(tmp_path / kept[0]), encoding="utf-8") as fh:
        assert fh.read() == damaged
    assert load_settings(path).profiles


def test_save_sets_a_damaged_file_aside_first(tmp_path):
    """A file damaged after it was loaded is set aside before the save replaces it."""
    path = str(tmp_path / "config.json")
    save_settings(_keyed_settings(), path)
    s = load_settings(path)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write("{oops")
    save_settings(s, path)
    kept = _damaged(tmp_path)
    assert len(kept) == 1 and "kept as" in config_warning(path)
    assert load_settings(path).get_profile("Mine").api_key == "sk-mine"


def test_settings_backup_used_and_save_is_atomic(tmp_path, monkeypatch):
    from cad_copilot import config as config_module

    path = str(tmp_path / "config.json")
    save_settings(_keyed_settings(), path)
    with open(path + ".bak", encoding="utf-8") as fh:
        assert json.load(fh)["profiles"][0]["api_key"] == "sk-keep-me"
    if os.name != "nt":
        assert stat.S_IMODE(os.stat(path + ".bak").st_mode) == 0o600
    # a failed write (disk full, crash) leaves the old file whole and no temporary file behind
    s = load_settings(path)
    s.custom_instructions = "new"

    def broken_replace(src, dst):
        raise OSError("disk full")

    monkeypatch.setattr(config_module.os, "replace", broken_replace)
    with pytest.raises(OSError):
        save_settings(s, path)
    monkeypatch.undo()
    assert sorted(os.listdir(str(tmp_path))) == ["config.json", "config.json.bak"]
    assert load_settings(path).custom_instructions == ""
    # main file gone missing mid-way is not "damaged": defaults, no warning
    os.remove(path)
    assert load_settings(path).profiles and config_warning(path) == ""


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
    assert "white-space:pre-wrap" in html  # long code lines wrap inside the panel


def test_format_tool_text():
    from cad_copilot.gui.render import format_tool_text

    # one-line JSON results are re-indented so no line runs off the panel
    result = json.dumps({"created": {"name": "Fillet", "label": "Enclosure", "type": "Part::Fillet",
                                     "size": [60, 40, 20], "volume": 46360.52, "valid": True}})
    text = format_tool_text(result)
    assert json.loads(text) == json.loads(result)
    assert len(text.splitlines()) > 5 and max(len(line) for line in text.splitlines()) < 40
    assert '"size": [60, 40, 20],' in text  # short vectors stay on one line
    nested = {"object": "Cut", "edges": [{"name": "Edge1", "center": [0, 0, 10]}, {"name": "Edge3"}], "empty": {}}
    text = format_tool_text(json.dumps(nested))
    assert json.loads(text) == nested and '  "center": [0, 0, 10]' in text
    # arguments (a dict) keep non-ASCII text readable
    assert '"Ø10 hole"' in format_tool_text({"label": "Ø10 hole"})
    # plain text and errors are shown unchanged
    assert format_tool_text("Error: Box has only 12 edges") == "Error: Box has only 12 edges"
    assert format_tool_text("") == ""
    # long text is cut with a visible note
    cut = format_tool_text("x" * 50, limit=20)
    assert cut.startswith("x" * 20) and cut.endswith("(30 more characters)")


def test_cli_lists(capsys, tmp_path, monkeypatch):
    from cad_copilot.cli import join_command_line, main

    cfg = str(tmp_path / "c.json")
    assert main(["--config", cfg, "profiles"]) == 0
    out = capsys.readouterr().out
    assert "Anthropic" in out and "claude-opus-5-5" in out
    assert main(["tools"]) == 0
    assert "create_sketch" in capsys.readouterr().out
    monkeypatch.setenv("CAD_COPILOT_ARGS", join_command_line(["--config", cfg, "config-path"]))
    assert main() == 0
    assert capsys.readouterr().out.strip() == cfg


def test_session_format_1_still_loads():
    from cad_copilot.agent.session import read_session

    v1 = json.dumps({"format": 1, "saved": "2026-01-01T00:00:00", "meta": {"project": "x"}, "messages": [
        {"role": "user", "content": [{"type": "text", "text": "make a box"}], "raw": None},
        {"role": "assistant", "content": [{"type": "text", "text": "ok"}],
         "raw": {"provider": "anthropic", "content": [{"type": "text", "text": "ok"}]}},
    ]})
    session = read_session(v1)
    assert [m.role for m in session.messages] == ["user", "assistant"]
    assert session.messages[1].raw["provider"] == "anthropic"
    assert session.checkpoint.empty and session.meta == {"project": "x"}
    assert messages_from_json(v1)[0].text == "make a box"


def test_session_saves_the_compaction_checkpoint():
    from cad_copilot.agent.compaction import Checkpoint
    from cad_copilot.agent.session import FORMAT_VERSION, read_session

    msgs = [Message.user("a"), Message.assistant("b"), Message.user("c"), Message.assistant("d")]
    ck = Checkpoint(summary="We talked about a.", upto=2, images_upto=2, context_upto=2, results_upto=2, raw_from=3)
    data = json.loads(messages_to_json(msgs, {"project": "p1"}, ck))
    assert data["format"] == FORMAT_VERSION == 2 and data["meta"]["project"] == "p1"
    session = read_session(json.dumps(data))
    assert session.checkpoint == ck and len(session.messages) == 4  # the full history is kept
    assert "checkpoint" not in json.loads(messages_to_json(msgs, None, Checkpoint()))["meta"]
    # a checkpoint that does not fit the messages is not trusted
    data["meta"]["checkpoint"].update(upto=1, raw_from=99)
    bad = read_session(json.dumps(data)).checkpoint
    assert bad.upto == 0 and bad.summary == "" and bad.raw_from == 4
    data["meta"]["checkpoint"] = "nonsense"
    assert read_session(json.dumps(data)).checkpoint.empty
    data["format"] = 3
    with pytest.raises(ValueError):
        read_session(json.dumps(data))


def test_context_window_settings(tmp_path):
    from cad_copilot.copilot import agent_settings, summary_provider
    from cad_copilot.llm.presets import known_context_window

    assert known_context_window("claude-opus-5-5") == 1000000
    assert known_context_window("anthropic/claude-sonnet-5-5") == 1000000
    assert known_context_window("us.anthropic.claude-haiku-4-5") == 200000
    assert known_context_window("models/gemini-2.5-pro") == 1048576
    assert known_context_window("gpt-5-mini") == 272000 and known_context_window("gpt-5-chat-latest") == 128000
    assert known_context_window("gpt-6-sol") == 922000 and known_context_window("grok-4.7") == 500000
    assert known_context_window("deepseek-v4-pro") == 1000000 and known_context_window("deepseek-chat") == 128000
    assert known_context_window("my-deployment") == 0
    p = Profile.from_preset("ollama")
    assert p.context_window == 0 and p.effective_context_window == 32768  # from the preset
    p.context_window = 8192
    assert p.effective_context_window == 8192
    assert Profile.from_preset("custom").effective_context_window == 0  # unknown: the agent's default

    s = Settings.default()
    s.keep_recent_turns, s.compact_threshold, s.context_management = 3, 0.5, False
    s.summary_profile = s.profiles[3].name  # Ollama needs no key
    path = str(tmp_path / "c.json")
    save_settings(s, path)
    back = load_settings(path)
    a = agent_settings(back, back.profiles[0])
    assert (a.keep_recent_turns, a.compact_threshold, a.context_management, a.context_window) == (3, 0.5, False, 1000000)
    back.compact_threshold = 80  # a percentage works too
    assert agent_settings(back).compact_threshold == 0.8 and agent_settings(back).context_window == 0
    provider, window = summary_provider(back)
    assert provider is not None and provider.config.model == "qwen3.8:27b" and window == 32768
    back.summary_profile = ""
    assert summary_provider(back) == (None, 0)
