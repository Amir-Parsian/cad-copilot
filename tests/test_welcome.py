"""The first run: template cards, recorded demos and the sample files, with the fake CAD backend.

``tests/freecad/test_demos_freecad.py`` plays the shipped demos on a real FreeCAD;
``tests/test_welcome_browser.py`` looks at the welcome screen in a browser.
"""

import json
import os
import re
import time

import pytest

from cad_copilot.bench.cassette import Cassette, CassetteError
from cad_copilot.tools import build_registry
from cad_copilot.web import demos
from cad_copilot.web.templates import TEMPLATES, templates_public
from scripted_model import sse_chunks
from test_web import web  # noqa: F401  (the fixture)

# ----------------------------------------------------------------------
# a demo for the fake registry (add_object), written like the recorder writes them
# ----------------------------------------------------------------------

PROFILE = {"id": "scripted-demo", "name": "Scripted demo", "kind": "openai", "model": "scripted-demo",
           "base_url": "https://scripted-demo.invalid/v1", "stream": True, "options": {"max_tokens_param": "max_tokens"}}


def _reply(messages, text, calls=()):
    events = [[None, json.dumps(c)] for c in sse_chunks(text, list(calls), 100 * messages) if "usage" not in c]
    return {"call": "stream_sse", "url": PROFILE["base_url"] + "/chat/completions", "messages": messages,
            "events": events + [[None, "[DONE]"]]}


def write_demo(folder, demo_id="test", label="scripted", interactions=None, **meta):
    """Two turns: add a box, then a hole (the fake backend's 'documents' are lists of names)."""
    if interactions is None:
        interactions = [
            _reply(2, "Adding the box.", [("add_object", {"name": "box"})]),
            _reply(4, "Done: a box."),
            _reply(6, "", [("add_object", {"name": "hole"})]),
            _reply(8, "Done: the box has a hole."),
        ]
    data = {"demo": demo_id, "title": "Test demo", "summary": "A box with a hole.", "project": "Demo: test",
            "prompts": ["Make a box", "Add a hole"], "samples": [], "label": label, "profile": dict(PROFILE),
            "interactions": interactions}
    data.update(meta)
    path = os.path.join(str(folder), "%s.json" % demo_id)
    Cassette({k: v for k, v in data.items() if k != "interactions"}, interactions).save(path)
    return path


@pytest.fixture
def demo_web(web, tmp_path):  # noqa: F811
    folder = tmp_path / "demos"
    folder.mkdir()
    write_demo(folder)
    web.service.demo_dir = str(folder)
    web.service.demo_pace = 0
    # no usable model: the default profile needs a key that is not set
    web.settings.active_profile = web.settings.profiles[1].id
    web.demo_dir = folder
    return web


# ----------------------------------------------------------------------
# catalogs
# ----------------------------------------------------------------------

def test_template_catalog():
    tools = {t.name for t in build_registry([])}
    ids = [t.id for t in TEMPLATES]
    assert len(ids) == len(set(ids)) >= 7
    shipped = {d.id for d in demos.list_demos()}
    for t in TEMPLATES:
        assert set(t.tools) <= tools, t.id
        assert t.prompt.strip() and t.summary.strip() and t.title.strip()
        assert t.upload in ("", "step", "dxf")
        if t.sample:
            assert os.path.isfile(demos.sample_path(t.sample))
            assert t.upload, "a sample stands in for the user's own file"
        if t.demo:
            assert t.demo in shipped, t.id
    # the page shows what can be used, and says what is turned off
    public = {t["id"]: t for t in templates_public(tools, ["fillet"])}
    assert set(public) == set(ids)
    assert public["enclosure"]["enabled"] is False and public["enclosure"]["off"] == ["fillet"]
    assert public["flange"]["enabled"] is True
    assert "shaft" not in {t["id"] for t in templates_public(tools - {"revolve"})}


def test_shipped_demos_are_honest_and_complete():
    found = demos.list_demos()
    assert [d.id for d in found] == ["enclosure", "flange", "edit-step"]
    tools = {t.name for t in build_registry([])}
    for d in found:
        meta = d.cassette.meta
        # scripted replies are labelled as such, and say where they came from
        assert d.label == "scripted" and d.model == "scripted"
        assert "not a model's output" in d.source
        assert meta["profile"]["base_url"].endswith(".invalid/v1")  # nothing was ever contacted
        assert "api_key" not in meta["profile"] and "extra_headers" not in meta["profile"]
        text = json.dumps(meta)
        assert not re.search(r"sk-[A-Za-z0-9]{8}|AIza[0-9A-Za-z_\-]{10}", text)
        # every recorded tool call is a real tool, and no request reports made-up token counts
        called = []
        for item in d.cassette.interactions:
            for _, data in item["events"]:
                if data == "[DONE]":
                    continue
                chunk = json.loads(data)
                assert "usage" not in chunk
                for choice in chunk.get("choices") or []:
                    for c in (choice.get("delta") or {}).get("tool_calls") or []:
                        called.append(c["function"]["name"])
        assert called and set(called) <= tools - {"run_python"}, d.id
        public = d.public()
        assert public["prompts"] == d.prompts and public["requests"] == len(d.cassette.interactions)


def test_demo_files_are_checked(tmp_path):
    assert demos.load_demo(write_demo(tmp_path)).prompts == ["Make a box", "Add a hole"]
    with pytest.raises(CassetteError):
        demos.load_demo(write_demo(tmp_path, "bad-label", label="model"))
    with pytest.raises(CassetteError):
        demos.load_demo(write_demo(tmp_path, "no-prompts", prompts=[]))
    with pytest.raises(CassetteError):
        demos.load_demo(write_demo(tmp_path, "no-sample", samples=["../secret.step"]))
    # unreadable files are left out of the list
    assert [d.id for d in demos.list_demos(str(tmp_path))] == ["test"]
    assert demos.list_demos(str(tmp_path / "missing")) == []
    with pytest.raises(ValueError):
        demos.sample_path("../demos/enclosure.json")


def test_paced_replay_can_be_stopped(tmp_path):
    import threading

    from cad_copilot.llm.http import CancelledError, CancelToken

    replay = demos.PacedReplay(Cassette.load(write_demo(tmp_path)), pace=100)  # a 60 s pause before each reply
    cancel = CancelToken()
    started = time.monotonic()
    threading.Timer(0.2, cancel.cancel).start()
    with pytest.raises(CancelledError):
        list(replay.stream_sse(PROFILE["base_url"] + "/chat/completions", {}, {"messages": [1, 2]}, cancel))
    assert time.monotonic() - started < 5


# ----------------------------------------------------------------------
# the API
# ----------------------------------------------------------------------

def test_welcome_lists_templates_and_demos(demo_web):
    c = demo_web.client
    demo_web.service.registry_factory = build_registry  # the real tools, for the templates
    status, data = c.json("GET", "/api/welcome")
    assert status == 200
    assert [t["id"] for t in data["templates"]] == [t.id for t in TEMPLATES]
    assert data["demos"] == [{"id": "test", "title": "Test demo", "summary": "A box with a hole.",
                              "project": None, "prompts": ["Make a box", "Add a hole"], "samples": [],
                              "label": "scripted", "model": "scripted", "requests": 4}]
    # templates whose tools are turned off say so
    demo_web.settings.disabled_tools = ["hole"]
    flange = next(t for t in c.json("GET", "/api/welcome")[1]["templates"] if t["id"] == "flange")
    assert flange["enabled"] is False and flange["off"] == ["hole"]


def test_template_makes_a_project_with_its_request(demo_web):
    c = demo_web.client
    status, res = c.json("POST", "/api/welcome/template", {"template": "flange"})
    assert status == 201
    assert res["project"]["name"] == "Flange with bolt circle" and res["project"]["files"] == []
    assert res["prompt"].startswith("Make a flange") and res["upload"] == ""
    assert res["project"]["transcript"] == [] and res["project"]["demo"] == ""

    # a template that starts from the user's file says so ...
    status, res = c.json("POST", "/api/welcome/template", {"template": "edit-step"})
    assert status == 201 and res["upload"] == "step" and res["project"]["files"] == []
    # ... or starts with the sample file, added to the model
    status, res = c.json("POST", "/api/welcome/template", {"template": "edit-step", "sample": True})
    assert status == 201 and res["upload"] == ""
    pid = res["project"]["id"]
    assert [f["name"] for f in res["project"]["files"]] == ["l-bracket.step"]
    assert res["project"]["primary_file"] == "l-bracket.step"
    with open(demo_web.store.model_path(pid)) as fh:
        assert json.load(fh) == ["l-bracket.step"]
    assert c.json("POST", "/api/welcome/template", {"template": "nope"})[0] == 404
    assert c.json("POST", "/api/welcome/template", {"template": "flange"}, csrf=False)[0] == 403


def test_demo_plays_without_an_api_key(demo_web):
    c = demo_web.client
    status, res = c.json("POST", "/api/welcome/demo", {"demo": "test"})
    assert status == 202, res
    pid = res["project"]["id"]
    assert res["project"]["name"] == "Demo: test" and res["project"]["demo"] == "test"
    assert res["project"]["turn"] == {"id": res["turn"]}
    events = c.stream(pid, res["turn"])
    assert [e["text"] for e in events if e["kind"] == "user"] == ["Make a box", "Add a hole"]
    assert [e["state"] for e in events if e["kind"] == "tool_end"] == ["ok", "ok"]
    assert [e["status"] for e in events if e["kind"] == "turn_end"] == ["done", "done"]
    assert "".join(e["text"] for e in events if e["kind"] == "text").endswith("Done: the box has a hole.")
    assert not [e for e in events if e["kind"] in ("error", "usage")]  # scripted replies show no token counts
    assert events[-1] == dict(events[-1], kind="done", status="done")
    # the tools ran on the CAD side, and the project was saved like after a chat turn
    with open(demo_web.store.model_path(pid)) as fh:
        assert json.load(fh) == ["tool:box", "tool:hole"]
    assert demo_web.provider.requests == []  # the user's model was never asked
    p = c.json("GET", "/api/projects/" + pid)[1]
    assert [e["kind"] for e in p["transcript"]] == ["user", "assistant", "tool", "assistant", "user", "tool", "assistant"]
    assert p["demo"] == "test" and p["turn"] is None
    listed = c.json("GET", "/api/projects")[1]["projects"]
    assert [x["demo"] for x in listed] == ["test"]
    # the welcome screen offers to reopen it
    assert c.json("GET", "/api/welcome")[1]["demos"][0]["project"] == pid

    # chatting now needs a model: the page shows how to connect one
    status, err = c.json("POST", "/api/projects/%s/chat" % pid, {"message": "make it bigger"})
    assert status == 400 and "API key" in err["error"]
    # with a model, the conversation continues with the user's own model and settings
    demo_web.settings.active_profile = demo_web.settings.profiles[0].id
    demo_web.provider.script = ["Sure."]
    events = c.chat(pid, "make it bigger")
    assert events[-1]["status"] == "done"
    sent = demo_web.provider.requests[0]  # the model hears the whole conversation, the demo included
    assert len(sent) == 9 and sent[0].content[-1].text == "Make a box" and sent[-1].content[-1].text == "make it bigger"


def test_demo_errors(demo_web):
    c = demo_web.client
    assert c.json("POST", "/api/welcome/demo", {"demo": "nope"})[0] == 404
    assert c.json("POST", "/api/welcome/demo", {})[0] == 404
    # a recording that ends early: the turn says so, and the project stays usable
    write_demo(demo_web.demo_dir, "short", interactions=[_reply(2, "", [("add_object", {"name": "box"})])])
    status, res = c.json("POST", "/api/welcome/demo", {"demo": "short"})
    assert status == 202
    events = c.stream(res["project"]["id"], res["turn"])
    errors = [e["message"] for e in events if e["kind"] == "error"]
    assert errors and "went further than the recording" in errors[0]
    assert events[-1]["kind"] == "done" and events[-1]["status"] == "error"
    assert c.json("GET", "/api/projects/" + res["project"]["id"])[1]["turn"] is None


def test_demo_can_be_stopped(demo_web):
    c = demo_web.client
    demo_web.service.demo_pace = 100  # a minute's pause before each reply
    status, res = c.json("POST", "/api/welcome/demo", {"demo": "test"})
    pid = res["project"]["id"]
    time.sleep(0.3)
    assert c.json("POST", "/api/projects/%s/stop" % pid)[1] == {"stopping": True}
    started = time.monotonic()
    events = c.stream(pid, res["turn"])
    assert time.monotonic() - started < 5
    assert events[-1]["kind"] == "done" and events[-1]["status"] == "cancelled"


def test_page_loads_the_welcome_screen(web):  # noqa: F811
    status, headers, body = web.client.request("GET", "/")
    assert b'src="/static/welcome.js"' in body and b'href="/static/welcome.css"' in body
    assert b'id="welcome-open"' in body
    # welcome.js is there before app.js starts it
    assert body.index(b"/static/welcome.js") < body.index(b"/static/app.js")
    status, headers, js = web.client.request("GET", "/static/welcome.js")
    assert status == 200 and b"window.CopilotWelcome" in js
    assert set(re.findall(rb"https?://[^\"' ]+", js)) == {b"http://www.w3.org/2000/svg"}  # nothing remote
    status, headers, css = web.client.request("GET", "/static/welcome.css")
    assert status == 200 and headers["Content-Type"].startswith("text/css")
    # the endpoints the page uses are the ones the server has
    assert {u.decode() for u in re.findall(rb'"(/api/welcome[a-z/]*)"', js)} == {
        "/api/welcome", "/api/welcome/template", "/api/welcome/demo"}
