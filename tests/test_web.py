"""Web app: project store, service and HTTP API, with a fake CAD backend (no FreeCAD needed)."""

import json
import os
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from types import SimpleNamespace

import pytest

from cad_copilot.config import Profile, Settings
from cad_copilot.llm import ChatResponse, Message, ProviderConfig
from cad_copilot.llm.base import Provider
from cad_copilot.llm.http import CancelledError
from cad_copilot.llm.types import STOP_END, STOP_TOOL_USE, StreamEvent, TextBlock, ToolCall, ToolResult
from cad_copilot.tools import ToolContext, ToolError, ToolRegistry
from cad_copilot.tools.io_tools import resolve_path
from cad_copilot.tools.registry import string
from cad_copilot.web.server import content_disposition, make_server
from cad_copilot.web.service import (
    FreeCADWorker,
    ProjectService,
    download_name,
    transcript_entries,
)
from cad_copilot.web.store import Project, ProjectStore, StoreError, safe_filename


# ----------------------------------------------------------------------
# fakes
# ----------------------------------------------------------------------

class FakeCtx(ToolContext):
    def __init__(self, backend, root):
        super().__init__()
        self.backend, self.file_root = backend, root
        self.undo_calls = 0

    def begin_turn(self):
        self.backend.record()

    def undo_turn(self):
        self.backend.record()
        self.undo_calls += 1
        objs = self.backend.docs[self.backend.active]["objects"]
        if objs and objs[-1].startswith("tool:"):
            objs.pop()
            return 1
        return 0


class FakeBackend:
    """Stands in for FreeCAD: a document is a JSON list of object names."""

    def __init__(self):
        self.docs = {}
        self.active = None
        self.threads = set()

    def record(self):
        self.threads.add(threading.current_thread().name)

    def version(self):
        self.record()
        return "9.9.9"

    def open_document(self, path, label):
        self.record()
        objects = []
        if os.path.exists(path):
            with open(path) as fh:
                objects = json.load(fh)
        else:
            with open(path, "w") as fh:
                json.dump([], fh)
        name = "Doc%d" % len(self.docs)
        self.docs[name] = {"path": path, "objects": objects, "label": label}
        return name

    def is_open(self, name):
        return name in self.docs

    def activate(self, name):
        self.record()
        self.active = name

    def close_document(self, name):
        self.docs.pop(name, None)

    def save(self):
        self.record()
        doc = self.docs[self.active]
        with open(doc["path"], "w") as fh:
            json.dump(doc["objects"], fh)

    def tool_context(self, root):
        return FakeCtx(self, root)

    def describe(self, ctx):
        self.record()
        return "<freecad_context>\nobjects: %s\n</freecad_context>" % ", ".join(self.docs[self.active]["objects"])

    def import_file(self, ctx, path):
        self.record()
        with open(path, "rb") as fh:
            if fh.read().startswith(b"corrupt"):
                raise ToolError("cannot read %s" % os.path.basename(path))
        name = os.path.basename(path)
        self.docs[self.active]["objects"].append(name)
        return {"imported": path, "count": 1, "objects": [{"name": "Part__Feature", "label": name}]}

    def export(self, ctx, path):
        self.record()
        objs = self.docs[self.active]["objects"]
        if not objs:
            raise ToolError("the model is empty. Upload a file or ask the copilot to build something first.")
        with open(path, "w") as fh:
            fh.write("%s|%s" % (os.path.splitext(path)[1], "|".join(objs)))
        mesh_format = os.path.splitext(path)[1] in (".stl", ".obj")
        return [] if mesh_format else [o for o in objs if o.endswith(".stl")]


class Scripted(Provider):
    kind = "fake"

    def __init__(self):
        super().__init__(ProviderConfig(kind="fake", model="fake"))
        self.script = []
        self.requests = []

    def generate(self, request, on_event=None, cancel=None):
        self.requests.append(list(request.messages))
        item = self.script.pop(0)
        if callable(item):
            return item(request, on_event, cancel)
        if isinstance(item, str):
            if on_event is not None:  # summary requests do not stream
                on_event(StreamEvent("text", item))
            return ChatResponse(Message("assistant", [TextBlock(item)]), STOP_END)
        return ChatResponse(Message("assistant", list(item)), STOP_TOOL_USE)


def make_registry(disabled=()):
    reg = ToolRegistry()

    @reg.tool("add_object", "add an object", {"name": string("n")}, required=["name"], mutates=True)
    def add_object(ctx, a):
        ctx.backend.record()
        ctx.backend.docs[ctx.backend.active]["objects"].append("tool:" + a["name"])
        return {"created": a["name"]}

    @reg.tool("danger", "needs approval", {"code": string("c"), "description": string("d")}, required=["code"],
              risky=True)
    def danger(ctx, a):
        ctx.backend.docs[ctx.backend.active]["objects"].append("python:" + a["code"])
        return "ran"

    @reg.tool("manage_document", "must be disabled on the web", {})
    def manage_document(ctx, a):
        return "nope"

    for name in disabled:
        reg.remove(name)
    return reg


class Client:
    def __init__(self, base):
        self.base = base
        self.opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    def request(self, method, path, body=None, data=None, headers=None, csrf=True):
        hdrs = dict(headers or {})
        if csrf and method != "GET":
            hdrs["X-CAD-Copilot"] = "1"
        if body is not None:
            data = json.dumps(body).encode()
            hdrs["Content-Type"] = "application/json"
        req = urllib.request.Request(self.base + path, data=data, method=method, headers=hdrs)
        try:
            with self.opener.open(req, timeout=15) as r:
                return r.status, r.headers, r.read()
        except urllib.error.HTTPError as e:
            return e.code, e.headers, e.read()

    def json(self, method, path, body=None, **kw):
        status, _, raw = self.request(method, path, body, **kw)
        return status, (json.loads(raw) if raw else None)

    def upload(self, pid, name, content, add=True):
        from urllib.parse import quote

        return self.json("POST", "/api/projects/%s/files?name=%s&import=%d" % (pid, quote(name), int(add)),
                         data=content, headers={"Content-Type": "application/octet-stream"})

    def stream(self, pid, turn, on_event=None, since=0):
        """Read a turn's Server-Sent Events until 'done'."""
        req = urllib.request.Request("%s/api/projects/%s/events?turn=%s&since=%d" % (self.base, pid, turn, since))
        events = []
        with self.opener.open(req, timeout=15) as r:
            assert r.headers["Content-Type"].startswith("text/event-stream")
            for raw in r:
                line = raw.decode().rstrip("\n")
                if not line.startswith("data: "):
                    continue
                ev = json.loads(line[6:])
                events.append(ev)
                if on_event:
                    on_event(ev)
                if ev["kind"] == "done":
                    break
        return events

    def chat(self, pid, text, on_event=None):
        status, data = self.json("POST", "/api/projects/%s/chat" % pid, {"message": text})
        assert status == 202, data
        return self.stream(pid, data["turn"], on_event)


@pytest.fixture
def web(tmp_path, monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    backend = FakeBackend()
    worker = FreeCADWorker()
    worker.start()
    store = ProjectStore(str(tmp_path / "projects"))
    provider = Scripted()
    settings = Settings(profiles=[Profile.from_preset("ollama"), Profile.from_preset("anthropic")])
    settings.active_profile = settings.profiles[0].id

    def service_factory():
        return ProjectService(store, backend, worker, settings_loader=lambda: settings,
                              provider_factory=lambda profile: provider, registry_factory=make_registry)

    service = service_factory()
    httpd = make_server(service, "127.0.0.1", 0, max_upload=64 * 1024)
    httpd.app.keepalive = 0.2
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    client = Client("http://127.0.0.1:%d" % httpd.server_address[1])
    yield SimpleNamespace(client=client, backend=backend, store=store, provider=provider, settings=settings,
                          service=service, httpd=httpd, new_service=service_factory, worker=worker)
    service.shutdown()
    httpd.shutdown()
    httpd.server_close()
    worker.stop()


def new_project(c, name="Bracket"):
    status, p = c.json("POST", "/api/projects", {"name": name, "description": "a test"})
    assert status == 201, p
    return p["id"]


# ----------------------------------------------------------------------
# projects
# ----------------------------------------------------------------------

def test_project_crud(web):
    c = web.client
    assert c.json("POST", "/api/projects", {"name": "  "}) == (400, {"error": "the project needs a name"})
    status, p = c.json("POST", "/api/projects", {"name": "  Gear\n box ", "description": "spur gears"})
    assert status == 201 and p["name"] == "Gear box" and p["files"] == [] and p["transcript"] == []
    pid = p["id"]
    second = new_project(c, "Second")
    status, data = c.json("GET", "/api/projects")
    assert [x["id"] for x in data["projects"]] == [second, pid]  # most recently changed first
    status, p = c.json("PATCH", "/api/projects/" + pid, {"name": "Gearbox", "description": ""})
    assert status == 200 and p["name"] == "Gearbox" and p["description"] == ""
    assert c.json("PATCH", "/api/projects/" + pid, {"profile": "nope"})[0] == 400
    profile = web.settings.profiles[1].id
    assert c.json("PATCH", "/api/projects/" + pid, {"profile": profile})[1]["profile"] == profile
    assert c.json("DELETE", "/api/projects/" + pid) == (200, {"deleted": pid})
    assert c.json("GET", "/api/projects/" + pid)[0] == 404
    assert c.json("GET", "/api/projects/zzz")[0] == 404
    assert c.json("PUT", "/api/projects")[0] == 405


def test_profiles_hide_keys(web):
    web.settings.profiles[1].api_key = "secret-key"
    status, data = web.client.json("GET", "/api/profiles")
    assert status == 200 and data["default"] == web.settings.profiles[0].id
    assert "secret-key" not in json.dumps(data)
    assert [p["ready"] for p in data["profiles"]] == [True, True]


# ----------------------------------------------------------------------
# files
# ----------------------------------------------------------------------

def test_upload_import_and_file_downloads(web):
    c = web.client
    pid = new_project(c)
    status, res = c.upload(pid, "../../etc/bracket.step", b"STEP DATA")
    assert status == 201, res
    assert res["file"] == "bracket.step" and res["imported"]["count"] == 1 and res["import_error"] is None
    assert web.backend.docs["Doc0"]["objects"] == ["bracket.step"]
    # the model was saved after the import
    with open(web.store.model_path(pid)) as fh:
        assert json.load(fh) == ["bracket.step"]
    status, res = c.upload(pid, "bracket.step", b"v2", add=False)
    assert res["file"] == "bracket (2).step" and res["imported"] is None
    files = {f["name"]: f for f in res["files"]}
    assert files["bracket.step"]["imported"] and not files["bracket (2).step"]["imported"]
    assert files["bracket.step"]["source"] == "upload" and files["bracket.step"]["kind"] == "cad"

    status, headers, body = c.request("GET", "/api/projects/%s/files/bracket%%20(2).step" % pid)
    assert status == 200 and body == b"v2"
    assert "attachment" in headers["Content-Disposition"]
    for bad in ("..%2Fproject.json", "../project.json", ".hidden", "missing.step"):
        assert c.request("GET", "/api/projects/%s/files/%s" % (pid, bad))[0] == 404, bad

    status, res = c.json("POST", "/api/projects/%s/import?name=bracket%%20(2).step" % pid)
    assert status == 200 and res["imported"]["objects"] == ["bracket (2).step"]
    status, res = c.json("DELETE", "/api/projects/%s/files/bracket%%20(2).step" % pid)
    assert status == 200 and [f["name"] for f in res["files"]] == ["bracket.step"]


def test_upload_rejections(web):
    c = web.client
    pid = new_project(c)
    status, res = c.upload(pid, "notes.exe", b"x")
    assert status == 415 and ".step" in res["error"]
    assert c.upload(pid, "big.stl", b"x" * (64 * 1024 + 1))[0] == 413
    status, res = c.upload(pid, "broken.step", b"corrupt!")
    assert status == 201 and "cannot read broken.step" in res["import_error"]
    assert [f["name"] for f in res["files"]] == ["broken.step"]  # kept so the user can retry


def test_download_model(web):
    c = web.client
    pid = new_project(c, "My Bracket")
    status, res = c.json("GET", "/api/projects/%s/model?format=step" % pid)
    assert status == 409 and "empty" in res["error"]
    c.upload(pid, "flange.stp", b"STEP")
    assert c.json("GET", "/api/projects/" + pid)[1]["default_format"] == "step"
    status, headers, body = c.request("GET", "/api/projects/%s/model?format=step" % pid)
    assert status == 200 and body == b".step|flange.stp"
    assert headers["Content-Disposition"].startswith('attachment; filename="flange.stp"')  # keeps the uploaded name
    status, headers, body = c.request("GET", "/api/projects/%s/model?format=stl" % pid)
    assert body == b".stl|flange.stp" and 'filename="flange.stl"' in headers["Content-Disposition"]
    status, headers, body = c.request("GET", "/api/projects/%s/model?format=fcstd" % pid)
    assert 'filename="flange.FCStd"' in headers["Content-Disposition"]
    assert headers["X-Omitted-Meshes"] is None
    c.upload(pid, "scan ü.stl", b"solid")
    status, headers, body = c.request("GET", "/api/projects/%s/model?format=step" % pid)
    assert json.loads(urllib.parse.unquote(headers["X-Omitted-Meshes"])) == ["scan ü.stl"]
    assert c.json("GET", "/api/projects/%s/model?format=dwg" % pid)[0] == 400


def test_download_names():
    p = Project("a" * 12, "Bracket v2 / final")
    assert download_name(p, "step") == "Bracket-v2-final.step"
    p.primary_file = "parts/Halter.IGS"
    assert download_name(p, "iges") == "Halter.IGS" and download_name(p, "3mf") == "Halter.3mf"
    assert content_disposition("Ø20 flange.step") == (
        "attachment; filename=\"_20 flange.step\"; filename*=UTF-8''%C3%9820%20flange.step")


def test_safe_filename():
    assert safe_filename("C:\\Users\\me\\part.step") == "part.step"
    assert safe_filename("../.././.bashrc.stl") == "bashrc.stl"
    assert safe_filename('a<b>:"c|?*.stl') == "a_b___c___.stl"
    assert safe_filename("Ø20 flange.step") == "Ø20 flange.step"
    assert len(safe_filename("x" * 300 + ".step")) == 120 and safe_filename("x" * 300 + ".step").endswith(".step")
    with pytest.raises(StoreError):
        safe_filename("...")


def test_tool_paths_stay_in_project_folder(tmp_path):
    root = tmp_path / "files"
    (root / "sub").mkdir(parents=True)
    ctx = SimpleNamespace(file_root=str(root))
    real = os.path.realpath(str(root))
    assert resolve_path(ctx, "out/part.stl") == os.path.join(real, "out", "part.stl")
    assert resolve_path(ctx, os.path.join(str(root), "a.step")) == os.path.join(real, "a.step")
    for bad in ("../x.step", "/etc/passwd", "~/x.step", "sub/../../x.step", ".", ""):
        with pytest.raises(ToolError):
            resolve_path(ctx, bad)
    if hasattr(os, "symlink"):
        os.symlink(str(tmp_path), str(root / "escape"))
        with pytest.raises(ToolError):
            resolve_path(ctx, "escape/x.step")


# ----------------------------------------------------------------------
# security
# ----------------------------------------------------------------------

def test_mutations_need_header_and_known_host(web):
    c = web.client
    assert c.json("POST", "/api/projects", {"name": "x"}, csrf=False) == (403, {"error": "missing X-CAD-Copilot header"})
    status, res = c.json("GET", "/api/projects", headers={"Host": "evil.example:8765"})
    assert status == 403 and "host" in res["error"]
    assert c.json("GET", "/api/projects", headers={"Host": "localhost:1234"})[0] == 200


def test_static_files(web):
    c = web.client
    status, headers, body = c.request("GET", "/")
    assert status == 200 and b"CAD Copilot" in body
    assert "script-src 'self'" in headers["Content-Security-Policy"]
    assert c.request("GET", "/static/app.js")[0] == 200
    assert c.request("GET", "/static/app.css")[2].startswith(b":root")
    assert c.request("GET", "/favicon.svg")[1]["Content-Type"] == "image/svg+xml"
    assert c.request("GET", "/static/..%2Fserver.py")[0] == 404
    assert c.request("GET", "/static/missing.js")[0] == 404


# ----------------------------------------------------------------------
# chat
# ----------------------------------------------------------------------

def test_chat_turn_runs_tools_on_freecad_thread_and_persists(web):
    c = web.client
    pid = new_project(c)
    c.upload(pid, "base.step", b"STEP")
    web.provider.script = [[ToolCall("t1", "add_object", {"name": "hole"})], "Added a **hole**."]
    events = c.chat(pid, "add a hole")
    kinds = [e["kind"] for e in events]
    assert kinds[0] == "user" and kinds[-1] == "done" and "turn_end" in kinds
    assert [e["seq"] for e in events] == list(range(len(events)))
    end = next(e for e in events if e["kind"] == "tool_end")
    assert end["state"] == "ok" and json.loads(end["result"]) == {"created": "hole"}
    assert "".join(e["text"] for e in events if e["kind"] == "text") == "Added a **hole**."
    assert events[-1]["status"] == "done" and [f["name"] for f in events[-1]["files"]] == ["base.step"]

    # FreeCAD work only ever ran on the worker thread
    assert web.backend.threads == {"cad-copilot-freecad"}
    # the model saw the document and the project files; manage_document is not offered on the web
    first = web.provider.requests[0][0].content[0].text
    assert "objects: base.step" in first and "Project files (relative paths" in first and "base.step" in first
    with open(web.store.model_path(pid)) as fh:
        assert json.load(fh) == ["base.step", "tool:hole"]

    p = c.json("GET", "/api/projects/" + pid)[1]
    assert [e["kind"] for e in p["transcript"]] == ["user", "tool", "assistant"]
    assert p["transcript"][1]["state"] == "ok" and p["turn"] is None

    # replay: a reconnecting browser gets the remaining events again
    turn = web.service._runtimes[pid].turn
    replay = c.stream(pid, turn.id, since=3)
    assert replay[0]["seq"] == 3 and replay[-1]["kind"] == "done"
    assert c.request("GET", "/api/projects/%s/events?turn=nope" % pid)[0] == 404


def test_manage_document_is_disabled(web):
    pid = new_project(web.client)
    web.provider.script = [[ToolCall("t1", "manage_document", {})], "ok"]
    events = web.client.chat(pid, "open another file")
    end = next(e for e in events if e["kind"] == "tool_end")
    assert end["state"] == "error" and "unknown tool" in end["result"]


def test_python_approval_flow(web):
    c = web.client
    pid = new_project(c)
    answers = iter(["deny", "run", "always"])

    def answer(ev):
        if ev["kind"] == "approval_request":
            assert ev["code"] == "print(1)" and ev["description"] == "prints"
            status, _ = c.json("POST", "/api/projects/%s/approve" % pid, {"id": ev["id"], "decision": next(answers)})
            assert status == 200

    call = ToolCall("p", "danger", {"code": "print(1)", "description": "prints"})
    web.provider.script = [[call], "skipped", [call], "ran", [call], "ran", [call], "ran again"]
    states = []
    for _ in range(4):
        events = c.chat(pid, "go", on_event=answer)
        states.append(next(e for e in events if e["kind"] == "tool_end")["state"])
        requests = [e for e in events if e["kind"] == "approval_request"]
        assert len(requests) == (1 if len(states) <= 3 else 0)  # "always" skips the question afterwards
    assert states == ["declined", "ok", "ok", "ok"]
    assert c.json("POST", "/api/projects/%s/approve" % pid, {"id": "x", "decision": "run"})[0] == 404
    assert c.json("POST", "/api/projects/%s/approve" % pid, {"id": "x", "decision": "maybe"})[0] == 400


def blocking(request, on_event, cancel):
    cancel.wait(10)
    raise CancelledError("cancelled")


def test_stop_busy_and_upload_during_turn(web):
    c = web.client
    pid = new_project(c)
    web.provider.script = [blocking]
    status, data = c.json("POST", "/api/projects/%s/chat" % pid, {"message": "long job"})
    assert status == 202
    deadline = time.time() + 5
    while not web.provider.requests and time.time() < deadline:
        time.sleep(0.01)
    assert c.json("GET", "/api/projects/" + pid)[1]["turn"] == {"id": data["turn"]}
    assert c.json("GET", "/api/projects")[1]["projects"][0]["busy"] is True
    assert c.json("POST", "/api/projects/%s/chat" % pid, {"message": "again"})[0] == 409
    assert c.json("POST", "/api/projects/%s/undo" % pid)[0] == 409
    assert c.json("DELETE", "/api/projects/" + pid)[0] == 409
    status, res = c.upload(pid, "late.stl", b"solid")
    assert status == 201 and "working on this project" in res["import_error"]
    assert c.json("POST", "/api/projects/%s/stop" % pid) == (200, {"stopping": True})
    events = c.stream(pid, data["turn"])
    assert next(e for e in events if e["kind"] == "turn_end")["status"] == "cancelled"
    assert events[-1]["status"] == "cancelled"
    assert c.json("POST", "/api/projects/%s/stop" % pid) == (200, {"stopping": False})


def test_undo_reset_and_restart(web):
    c = web.client
    pid = new_project(c)
    web.provider.script = [[ToolCall("t1", "add_object", {"name": "rib"})], "done"]
    c.chat(pid, "add a rib")
    assert c.json("POST", "/api/projects/%s/undo" % pid) == (200, {"undone": 1})
    with open(web.store.model_path(pid)) as fh:
        assert json.load(fh) == []  # saved after the undo

    # a restarted server continues the saved conversation
    service = web.new_service()
    assert [e["kind"] for e in service.transcript(pid)] == ["user", "tool", "assistant"]
    web.httpd.app.service = service
    web.provider.script = ["hello again"]
    web.provider.requests.clear()
    c.chat(pid, "still there?")
    history = web.provider.requests[0]
    assert len(history) == 5 and history[1].tool_calls[0].name == "add_object"

    assert c.json("POST", "/api/projects/%s/reset" % pid) == (200, {"reset": True})
    assert c.json("GET", "/api/projects/" + pid)[1]["transcript"] == []
    assert not os.path.exists(web.store.conversation_path(pid))


def test_compact_conversation(web):
    c = web.client
    pid = new_project(c)
    web.provider.script = [[ToolCall("t1", "add_object", {"name": "rib"})], "done", "second answer"]
    c.chat(pid, "add a rib")
    c.chat(pid, "anything else?")
    web.provider.script = ["## Goal\nA bracket with a rib (tool:rib)."]
    status, data = c.json("POST", "/api/projects/%s/compact" % pid)
    assert status == 202
    events = c.stream(pid, data["turn"])
    assert events[0]["kind"] == "status" and events[0]["state"] == "compacting"
    compacted = next(e for e in events if e["kind"] == "compacted")
    assert compacted["changed"] and compacted["summarized_turns"] == 2 and compacted["error"] is None
    assert events[-1]["kind"] == "done" and events[-1]["status"] == "done"

    # saved in format 2 with the checkpoint; the transcript still shows the whole conversation
    with open(web.store.conversation_path(pid)) as fh:
        saved = json.load(fh)
    assert saved["format"] == 2 and saved["meta"]["checkpoint"]["upto"] == 6 and len(saved["messages"]) == 6
    transcript = c.json("GET", "/api/projects/" + pid)[1]["transcript"]
    assert [e["kind"] for e in transcript] == ["user", "tool", "assistant", "user", "assistant"]

    # the model now sees the summary instead of the earlier turns, also after a restart
    for service in (web.service, web.new_service()):
        web.httpd.app.service = service
        web.provider.script = ["ok"]
        web.provider.requests.clear()
        c.chat(pid, "next")
        first = web.provider.requests[0][0]
        assert first.content[0].text.startswith("<conversation_summary>") and "tool:rib" in first.content[0].text
        assert first.content[-1].text == "next"


def test_compact_with_nothing_to_compact(web):
    c = web.client
    pid = new_project(c)
    status, data = c.json("POST", "/api/projects/%s/compact" % pid)
    events = c.stream(pid, data["turn"])
    assert [e["kind"] for e in events] == ["compacted", "done"] and not events[0]["changed"]
    assert not os.path.exists(web.store.conversation_path(pid))


def test_missing_api_key_is_reported(web):
    c = web.client
    pid = new_project(c)
    c.json("PATCH", "/api/projects/" + pid, {"profile": web.settings.profiles[1].id})
    status, res = c.json("POST", "/api/projects/%s/chat" % pid, {"message": "hi"})
    assert status == 400 and "ANTHROPIC_API_KEY" in res["error"]
    assert c.json("POST", "/api/projects/%s/chat" % pid, {"message": "  "})[0] == 400


def test_transcript_entries():
    msgs = [
        Message("user", [TextBlock("<freecad_context>x</freecad_context>"), TextBlock("make it")]),
        Message("assistant", [TextBlock("Sure."), ToolCall("a", "add_object", {"name": "x"}),
                              ToolCall("b", "danger", {"code": "1"})]),
        Message("user", [ToolResult("a", "add_object", [TextBlock("{}")]),
                         ToolResult("b", "danger", [TextBlock("The user did not approve running danger.")], True)]),
        Message("assistant", [TextBlock("Done.")]),
    ]
    entries = transcript_entries(msgs)
    assert [(e["kind"], e.get("state")) for e in entries] == [
        ("user", None), ("assistant", None), ("tool", "ok"), ("tool", "declined"), ("assistant", None)]
    assert entries[0]["text"] == "make it"


def test_cli_serve_needs_freecad(monkeypatch, capsys):
    import cad_copilot.cli as cli

    monkeypatch.setattr(cli, "find_freecad", lambda: False)
    assert cli.main(["serve", "--port", "0"]) == 2
    assert "FreeCAD could not be imported" in capsys.readouterr().err
