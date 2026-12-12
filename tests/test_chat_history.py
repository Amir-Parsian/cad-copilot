"""The web chat's history: screenshots as files, errors kept with the conversation, retry and edit.
Fake CAD backend and scripted model, no FreeCAD needed."""

import base64
import json
import os
import threading
import time
from types import SimpleNamespace

import pytest

from cad_copilot.config import Profile, Settings
from cad_copilot.llm.base import ProviderError
from cad_copilot.llm.types import ImageBlock, Message, TextBlock, ToolCall, ToolResult
from cad_copilot.tools.registry import ToolOutput, string
from cad_copilot.web.conversation import (
    IMAGE_REF, clean_notices, externalize_images, image_name, internalize_images, make_notice, notices_before,
    truncate, user_turns,
)
from cad_copilot.web.server import make_server
from cad_copilot.web.service import FreeCADWorker, ProjectService, transcript_entries
from cad_copilot.web.store import ProjectStore

from test_web import Client, FakeBackend, FakeCtx, Scripted, make_registry, new_project

# a 1 x 1 PNG
PNG = base64.b64encode(bytes.fromhex(
    "89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c4890000000d49444154789c6360f8cf"
    "c0f01f0005000201a6a7c35b0000000049454e44ae426082")).decode()


# ----------------------------------------------------------------------
# fakes: a context that keeps the turn's undo steps, a tool that takes a screenshot
# ----------------------------------------------------------------------

class TxCtx(FakeCtx):
    """Like FreeCADContext: records the turn's changes and undoes all of them."""

    def __init__(self, backend, root):
        super().__init__(backend, root)
        self.turn_transactions = []

    def begin_turn(self):
        super().begin_turn()
        self.turn_transactions = []

    def invoke(self, tool, args):
        result = super().invoke(tool, args)
        if tool.mutates:
            self.turn_transactions.append(("Doc", tool.name))
        return result

    def undo_turn(self):
        self.backend.record()
        objs = self.backend.docs[self.backend.active]["objects"]
        count = len(self.turn_transactions)
        del objs[len(objs) - count:]
        self.turn_transactions = []
        return count


class TxBackend(FakeBackend):
    def tool_context(self, root):
        return TxCtx(self, root)


def registry_factory(disabled=()):
    reg = make_registry(disabled)

    @reg.tool("snap", "take a picture", {"view": string("v")})
    def snap(ctx, a):
        return ToolOutput({"captured": a.get("view") or "iso"}, [ImageBlock(PNG, "image/png")])

    return reg


@pytest.fixture
def chat(tmp_path, monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    backend = TxBackend()
    worker = FreeCADWorker()
    worker.start()
    store = ProjectStore(str(tmp_path / "projects"))
    provider = Scripted()
    settings = Settings(profiles=[Profile.from_preset("ollama")])
    settings.active_profile = settings.profiles[0].id

    def service_factory():
        return ProjectService(store, backend, worker, settings_loader=lambda: settings,
                              provider_factory=lambda profile: provider, registry_factory=registry_factory)

    service = service_factory()
    httpd = make_server(service, "127.0.0.1", 0)
    httpd.app.keepalive = 0.2
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    client = Client("http://127.0.0.1:%d" % httpd.server_address[1])
    yield SimpleNamespace(client=client, backend=backend, store=store, provider=provider, service=service,
                          httpd=httpd, new_service=service_factory)
    service.shutdown()
    httpd.shutdown()
    httpd.server_close()
    worker.stop()


def objects(env, pid):
    with open(env.store.model_path(pid)) as fh:
        return json.load(fh)


def transcript(env, pid):
    return env.client.json("GET", "/api/projects/" + pid)[1]["transcript"]


def rerun(env, pid, action, body=None):
    status, data = env.client.json("POST", "/api/projects/%s/%s" % (pid, action), body or {})
    if status == 202:
        data["events"] = env.client.stream(pid, data["turn"])
    return status, data


def fail(message="overloaded"):
    def raise_error(request, on_event, cancel):
        raise ProviderError(message)

    return raise_error


# ----------------------------------------------------------------------
# conversation helpers
# ----------------------------------------------------------------------

def test_images_move_to_files_and_back(tmp_path):
    folder = str(tmp_path / "images")
    saved = json.dumps({"format": 2, "meta": {}, "messages": [
        {"role": "user", "content": [{"type": "text", "text": "look"}, {"type": "image", "media_type": "image/png",
                                                                       "data": PNG}]},
        {"role": "user", "content": [{"type": "tool_result", "tool_call_id": "a", "name": "snap", "is_error": False,
                                      "content": [{"type": "text", "text": "{}"},
                                                  {"type": "image", "media_type": "image/png", "data": PNG}]}]}]})
    out = externalize_images(saved, folder)
    name = image_name(PNG)
    assert PNG not in out and os.listdir(folder) == [name]
    with open(os.path.join(folder, name), "rb") as fh:
        assert fh.read() == base64.b64decode(PNG)
    data = json.loads(out)
    assert data["messages"][1]["content"][0]["content"][1] == {"type": "image", "media_type": "image/png", "file": name}

    assert json.loads(internalize_images(out, folder)) == json.loads(saved)
    refs = json.loads(internalize_images(out, folder, refs=True))
    assert refs["messages"][0]["content"][1]["data"] == IMAGE_REF + name
    # an older file with inline images: the transcript's references write the files
    os.remove(os.path.join(folder, name))
    assert json.loads(internalize_images(saved, folder, refs=True)) == refs and os.listdir(folder) == [name]
    # a lost file becomes a note for the model instead of an empty image
    os.remove(os.path.join(folder, name))
    lost = json.loads(internalize_images(out, folder))
    assert lost["messages"][0]["content"][1] == {"type": "text", "text": "[image no longer available]"}
    # text without images, or broken data, passes unchanged
    assert externalize_images('{"messages": []}', folder) == '{"messages": []}'
    bad = saved.replace(PNG, "not base64!")
    assert externalize_images(bad, folder) == bad


def test_turns_truncate_and_notices():
    ctx = TextBlock("<freecad_context>\nUser selection: Box: Face1\n</freecad_context>")
    msgs = [
        Message("user", [ctx, TextBlock("first")]),
        Message("assistant", [TextBlock("ok"), ToolCall("a", "add_object", {"name": "x"})]),
        Message("user", [ToolResult("a", "add_object", [TextBlock("{}")])]),
        Message("assistant", [TextBlock("done")]),
        # a failed request, and the next one appended to the same message
        Message("user", [TextBlock("<freecad_context>\n</freecad_context>"), TextBlock("second"),
                         TextBlock("<freecad_context>\n</freecad_context>"), TextBlock("third")]),
        Message("assistant", [TextBlock("third answer")]),
    ]
    turns = user_turns(msgs)
    assert [(t.pos, t.text) for t in turns] == [((0, 0), "first"), ((4, 0), "second"), ((4, 2), "third")]
    assert "Face1" in turns[0].context
    cut = truncate(msgs, turns[2].pos)
    assert len(cut) == 5 and [b.text for b in cut[4].content][-1] == "second" and cut[0] is msgs[0]
    assert truncate(msgs, turns[1].pos) == msgs[:4]

    error = make_notice(cut, "error", "overloaded")  # the second request failed
    assert error["at"] == [4, 2]
    stopped = make_notice(msgs, "notice", "Stopped.")
    assert stopped["at"] == [5, 1]
    entries = transcript_entries(msgs, [error, stopped])
    assert [(e["kind"], e.get("turn")) for e in entries] == [
        ("user", 0), ("assistant", None), ("tool", None), ("assistant", None), ("user", 1), ("error", None),
        ("user", 2), ("assistant", None), ("notice", None)]
    assert notices_before([error, stopped], turns[2].pos) == [error]
    assert notices_before([error, stopped], turns[1].pos) == []
    assert clean_notices([error, {"at": [1]}, {"at": [1, True], "text": "x"}, {"at": [0, 0], "text": "y",
                                                                               "kind": "bad"}, "z"]) == [
        error, {"at": [0, 0], "kind": "notice", "text": "y"}]


# ----------------------------------------------------------------------
# screenshots
# ----------------------------------------------------------------------

def test_screenshots_show_live_and_after_reload(chat):
    c = chat.client
    pid = new_project(c)
    chat.provider.script = [[ToolCall("s1", "snap", {"view": "iso"})], "It looks right."]
    events = c.chat(pid, "check it")
    end = next(e for e in events if e["kind"] == "tool_end")
    name = image_name(PNG)
    assert end["images"] == [name]
    status, headers, body = c.request("GET", "/api/projects/%s/images/%s" % (pid, name))
    assert status == 200 and headers["Content-Type"] == "image/png" and body == base64.b64decode(PNG)
    assert "immutable" in headers["Cache-Control"]
    assert c.request("GET", "/api/projects/%s/images/%s" % (pid, "0" * 32 + ".png"))[0] == 404
    assert c.request("GET", "/api/projects/%s/images/..%%2Fproject.json" % pid)[0] == 404

    # saved as a file, not inside the conversation
    with open(chat.store.conversation_path(pid)) as fh:
        raw = fh.read()
    assert PNG not in raw and name in raw
    tool = next(e for e in transcript(chat, pid) if e["kind"] == "tool")
    assert tool["images"] == [name] and tool["state"] == "ok"

    # after a restart the model still gets the picture
    chat.httpd.app.service = chat.new_service()
    chat.provider.script = ["Yes."]
    chat.provider.requests.clear()
    c.chat(pid, "and now?")
    result = chat.provider.requests[0][2].content[0]
    assert isinstance(result, ToolResult) and result.images[0].data == PNG


# ----------------------------------------------------------------------
# errors
# ----------------------------------------------------------------------

def test_errors_and_stops_are_kept_and_retry_runs_the_request_again(chat):
    c = chat.client
    pid = new_project(c)
    chat.provider.script = [fail("the provider is overloaded")]
    events = c.chat(pid, "make a box")
    assert any(e["kind"] == "error" and "overloaded" in e["message"] for e in events)
    assert [(e["kind"], e.get("text")) for e in transcript(chat, pid)] == [
        ("user", "make a box"), ("error", "the provider is overloaded")]
    # ... also after a restart
    chat.httpd.app.service = chat.new_service()
    assert [e["kind"] for e in transcript(chat, pid)] == ["user", "error"]

    chat.provider.script = [[ToolCall("t1", "add_object", {"name": "box"})], "Made a box."]
    chat.provider.requests.clear()
    status, data = rerun(chat, pid, "retry")
    assert status == 202 and data["index"] == 0 and data["discarded"] == 0
    assert data["events"][0] == {"kind": "user", "text": "make a box", "turn": 0, "seq": 0}
    # the model got the request once, not twice
    sent = [b.text for b in chat.provider.requests[0][0].content if isinstance(b, TextBlock)]
    assert sent[-1] == "make a box" and sum(t == "make a box" for t in sent) == 1
    assert [e["kind"] for e in transcript(chat, pid)] == ["user", "tool", "assistant"]
    assert objects(chat, pid) == ["tool:box"]
    # the replaced conversation is kept
    branches = os.listdir(os.path.join(chat.store.project_dir(pid), "branches"))
    assert len(branches) == 1

    # Stop is kept as a notice
    def slow(request, on_event, cancel):
        while not cancel.cancelled:
            time.sleep(0.01)
        from cad_copilot.llm.http import CancelledError
        raise CancelledError()

    chat.provider.script = [slow]
    status, data = c.json("POST", "/api/projects/%s/chat" % pid, {"message": "wait"})
    deadline = time.time() + 5
    while not chat.provider.script == [] and time.time() < deadline:
        time.sleep(0.01)
    c.json("POST", "/api/projects/%s/stop" % pid)
    c.stream(pid, data["turn"])
    assert [(e["kind"], e.get("text")) for e in transcript(chat, pid)][-3:] == [
        ("user", "wait"), ("assistant", "[interrupted by the user]"), ("notice", "Stopped.")]


# ----------------------------------------------------------------------
# retry and edit
# ----------------------------------------------------------------------

def test_retry_undoes_the_turn_and_runs_it_again(chat):
    c = chat.client
    pid = new_project(c)
    chat.provider.script = [[ToolCall("t1", "add_object", {"name": "rib"})], "Added a rib."]
    c.chat(pid, "add a rib")
    assert objects(chat, pid) == ["tool:rib"]
    chat.provider.script = [[ToolCall("t2", "add_object", {"name": "rib2"})], "Added a better rib."]
    status, data = rerun(chat, pid, "retry")
    assert status == 202 and data["reverted"] == 1
    assert objects(chat, pid) == ["tool:rib2"]
    entries = transcript(chat, pid)
    assert [(e["kind"], e.get("text")) for e in entries] == [
        ("user", "add a rib"), ("tool", None), ("assistant", "Added a better rib.")]

    # the restore is a version of its own: Undo steps back to the model the retry started from
    status, data = c.json("POST", "/api/projects/%s/undo" % pid)
    assert status == 200 and data["undone"] == 1 and objects(chat, pid) == []
    # the model already is the one from before the request: nothing to restore
    chat.provider.script = ["Nothing to add."]
    status, data = rerun(chat, pid, "retry")
    assert status == 202 and data["reverted"] == 0 and objects(chat, pid) == []


def test_edit_the_last_message(chat):
    c = chat.client
    pid = new_project(c)
    c.upload(pid, "part.step", b"ISO-10303")
    chat.provider.script = ["Hi."]
    c.chat(pid, "hello")
    chat.provider.script = [[ToolCall("t1", "add_object", {"name": "hole"})], "Drilled."]
    c.chat(pid, "drill a hole", selection=[{"object": "part.step", "elements": ["Face2"]}])
    assert objects(chat, pid) == ["part.step", "tool:hole"]

    chat.provider.script = [[ToolCall("t2", "add_object", {"name": "pocket"})], "Pocketed."]
    chat.provider.requests.clear()
    status, data = rerun(chat, pid, "edit", {"turn": 1, "message": "cut a pocket"})
    assert status == 202 and data["index"] == 1 and data["discarded"] == 0 and data["reverted"] == 1
    user = data["events"][0]
    assert user["text"] == "cut a pocket" and user["turn"] == 1 and user["selection"][0]["elements"] == ["Face2"]
    assert objects(chat, pid) == ["part.step", "tool:pocket"]
    # the copilot sees the edited request with its selection, after the first turn only
    first = chat.provider.requests[0]
    assert len(first) == 3 and first[2].content[-1].text == "cut a pocket"
    assert "User selection: part.step" in first[2].content[0].text
    assert [e.get("text") for e in transcript(chat, pid) if e["kind"] == "user"] == ["hello", "cut a pocket"]

    assert c.json("POST", "/api/projects/%s/edit" % pid, {"turn": 1, "message": "  "})[0] == 400
    assert c.json("POST", "/api/projects/%s/edit" % pid, {"turn": 5, "message": "x"})[0] == 404
    assert c.json("POST", "/api/projects/%s/edit" % pid, {"turn": 0})[0] == 400


def test_edit_an_earlier_message(chat):
    c = chat.client
    pid = new_project(c)
    chat.provider.script = ["A box is a cuboid.", "Yes, any size."]
    c.chat(pid, "what is a box?")
    c.chat(pid, "can it be big?")
    # no request changed the model: an earlier one can be edited, dropping the later ones
    chat.provider.script = ["A cylinder is round."]
    status, data = rerun(chat, pid, "edit", {"turn": 0, "message": "what is a cylinder?"})
    assert status == 202 and data["discarded"] == 1 and data["reverted"] == 0
    assert [e.get("text") for e in transcript(chat, pid)] == ["what is a cylinder?", "A cylinder is round."]

    # a later request changed the model: editing the earlier one restores the version from before it
    chat.provider.script = [[ToolCall("t1", "add_object", {"name": "cyl"})], "Made one."]
    c.chat(pid, "make one")
    assert objects(chat, pid) == ["tool:cyl"]
    chat.provider.script = ["A cone is pointed."]
    status, data = rerun(chat, pid, "edit", {"turn": 0, "message": "what is a cone?"})
    assert status == 202 and data["discarded"] == 1 and data["reverted"] == 1
    assert objects(chat, pid) == []
    # and Undo brings the later model back
    assert c.json("POST", "/api/projects/%s/undo" % pid)[1]["undone"] == 1
    assert objects(chat, pid) == ["tool:cyl"]


def test_retry_after_a_restart_uses_the_saved_versions(chat):
    c = chat.client
    pid = new_project(c)
    chat.provider.script = [[ToolCall("t1", "add_object", {"name": "rib"})], "Added."]
    c.chat(pid, "add a rib")
    chat.httpd.app.service = chat.new_service()  # the version history is on disk
    chat.provider.script = ["Added again."]
    status, data = rerun(chat, pid, "retry")
    assert status == 202 and data["reverted"] == 1 and objects(chat, pid) == []


def test_retry_without_the_version_asks_first(chat):
    import shutil
    c = chat.client
    pid = new_project(c)
    chat.provider.script = [[ToolCall("t1", "add_object", {"name": "rib"})], "Added."]
    c.chat(pid, "add a rib")
    service = chat.httpd.app.service
    chat.httpd.app.service = chat.new_service()
    shutil.rmtree(os.path.join(service.store.project_dir(pid), "history"))  # e.g. a project from before versions
    status, data = rerun(chat, pid, "retry")
    assert status == 200 and "no longer in the version history" in data["confirm"]
    chat.provider.script = ["Added again."]
    status, data = rerun(chat, pid, "retry", {"force": True})
    assert status == 202 and data["reverted"] == 0 and objects(chat, pid) == ["tool:rib"]

    # a request that changed nothing needs no undo
    chat.provider.script = ["Fine."]
    c.chat(pid, "how is it?")
    chat.httpd.app.service = chat.new_service()
    chat.provider.script = ["Still fine."]
    assert rerun(chat, pid, "retry")[0] == 202


def test_retry_needs_a_request_and_an_idle_project(chat):
    c = chat.client
    pid = new_project(c)
    assert c.json("POST", "/api/projects/%s/retry" % pid, {})[0] == 404
    gate = threading.Event()

    def wait(request, on_event, cancel):
        gate.wait(5)
        return fail()(request, on_event, cancel)

    chat.provider.script = ["one"]
    c.chat(pid, "first")
    chat.provider.script = [wait]
    status, data = c.json("POST", "/api/projects/%s/chat" % pid, {"message": "second"})
    assert c.json("POST", "/api/projects/%s/retry" % pid, {})[0] == 409
    gate.set()
    c.stream(pid, data["turn"])
