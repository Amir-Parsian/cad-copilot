"""Switching projects while the copilot works: each project's turn, conversation and model stay its own.

The server side runs always (fake CAD backend, no FreeCAD needed). The page side drives the real page in
headless Chromium with Playwright (``tests/web_project_switch.js``) and is skipped where Node.js or
Playwright is not installed.
"""

import os
import re
import shutil
import subprocess
import threading
import time

import pytest

from cad_copilot.llm import ChatResponse, Message
from cad_copilot.llm.types import STOP_END, STOP_TOOL_USE, StreamEvent, TextBlock, ToolCall

from test_web import new_project, web  # noqa: F401 - ``web`` is the fixture

HERE = os.path.dirname(os.path.abspath(__file__))


def wait_for(cond, timeout=10.0):
    deadline = time.time() + timeout
    while not cond():
        assert time.time() < deadline, "timed out"
        time.sleep(0.01)


def test_turn_finishes_in_its_own_project_while_another_is_used(web):  # noqa: F811
    c = web.client
    a, b = new_project(c, "Alpha"), new_project(c, "Beta")
    gate = threading.Event()

    def slow_a(request, on_event, cancel):
        on_event(StreamEvent("text", "Working on A"))
        assert gate.wait(10)
        return ChatResponse(Message("assistant", [ToolCall("ta", "add_object", {"name": "a-part"})]), STOP_TOOL_USE)

    # A's first model call blocks; B runs a whole turn meanwhile; then A goes on
    web.provider.script = [slow_a, [ToolCall("tb", "add_object", {"name": "b-part"})], "B done.", "A done."]
    status, data = c.json("POST", "/api/projects/%s/chat" % a, {"message": "build A"})
    assert status == 202
    turn_a = data["turn"]
    wait_for(lambda: web.provider.requests)

    # the page switches to B: B has no turn, A's turn is not B's, and the list says which one works
    pb = c.json("GET", "/api/projects/" + b)[1]
    assert pb["turn"] is None and pb["transcript"] == []
    assert c.request("GET", "/api/projects/%s/events?turn=%s" % (b, turn_a))[0] == 404
    busy = {p["id"]: p["busy"] for p in c.json("GET", "/api/projects")[1]["projects"]}
    assert busy == {a: True, b: False}

    events_b = c.chat(b, "build B")
    assert events_b[-1]["status"] == "done"
    assert "Working on A" not in "".join(e.get("text", "") for e in events_b)

    # back to A while it still works: the page gets the turn again, from its start
    pa = c.json("GET", "/api/projects/" + a)[1]
    assert pa["turn"] == {"id": turn_a} and pa["transcript"] == []
    gate.set()
    events_a = c.stream(a, turn_a)
    assert events_a[0] == {"kind": "user", "text": "build A", "turn": 0, "seq": 0}
    assert "".join(e["text"] for e in events_a if e["kind"] == "text") == "Working on AA done."
    assert [e["args"] for e in events_a if e["kind"] == "tool_start"] == [{"name": "a-part"}]
    assert events_a[-1]["status"] == "done"

    # each reply is saved with its own conversation, each change in its own model
    def texts(pid):
        return [(e["kind"], e.get("text")) for e in c.json("GET", "/api/projects/" + pid)[1]["transcript"]
                if e["kind"] in ("user", "assistant")]

    assert texts(a) == [("user", "build A"), ("assistant", "A done.")]
    assert texts(b) == [("user", "build B"), ("assistant", "B done.")]
    for pid, name in ((a, "tool:a-part"), (b, "tool:b-part")):
        assert [o["name"] for o in c.gzip_json("/api/projects/%s/mesh" % pid)[2]["objects"]] == [name]
        assert [n["name"] for n in c.json("GET", "/api/projects/%s/tree" % pid)[1]["objects"]] == [name]
    busy = {p["id"]: p["busy"] for p in c.json("GET", "/api/projects")[1]["projects"]}
    assert busy == {a: False, b: False}


# ----------------------------------------------------------------------
# the page, in a browser
# ----------------------------------------------------------------------

def _playwright_missing():
    node = shutil.which("node")
    if node is None:
        return "Node.js is not installed"
    probe = subprocess.run([node, "-e", "require('playwright')"], stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    if probe.returncode != 0:
        return "Playwright is not installed for Node.js"
    return ""


@pytest.mark.skipif(bool(_playwright_missing()), reason=_playwright_missing() or "-")
def test_page_keeps_each_projects_conversation_when_switching(web):  # noqa: F811
    """The script sends in project A, switches to B (while the reply streams, while the request is
    still on its way, and back and forth quickly) and checks that A's reply never shows in B and that
    A shows its whole reply when opened again. It prints ``release <word>`` when a reply may finish."""
    c = web.client
    a, b = new_project(c, "Alpha"), new_project(c, "Beta")
    gates = {}
    lock = threading.Lock()

    def gate(word):
        with lock:
            return gates.setdefault(word, threading.Event())

    def reply(request, on_event, cancel):
        text = "".join(getattr(block, "text", "") for block in request.messages[-1].content)
        word = re.findall(r"say (\w+)", text)[-1]
        on_event(StreamEvent("text", "[%s part 1] " % word))
        if not gate(word).wait(30):
            raise AssertionError("never released: %s" % word)
        on_event(StreamEvent("text", "[%s part 2, the end]" % word))
        return ChatResponse(Message("assistant", [TextBlock("[%s part 1] [%s part 2, the end]" % (word, word))]),
                            STOP_END)

    web.provider.script = [reply] * 20
    proc = subprocess.Popen(["node", os.path.join(HERE, "web_project_switch.js"), c.base, a, b],
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, universal_newlines=True)
    out = []
    watchdog = threading.Timer(180, proc.kill)
    watchdog.start()
    try:
        for line in proc.stdout:
            out.append(line)
            if line.startswith("release "):
                gate(line.split()[1]).set()
        code = proc.wait(120)
    finally:
        watchdog.cancel()
        if proc.poll() is None:
            proc.kill()
        for g in list(gates.values()):
            g.set()
    log = "".join(out)
    if code == 77:
        pytest.skip(log.strip().splitlines()[-1])
    assert code == 0, log
    assert "ALL PASSED" in log
