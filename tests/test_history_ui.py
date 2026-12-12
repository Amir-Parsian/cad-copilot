"""The version history and conversations panels in a real browser (Chromium through Playwright for Node,
skipped where either is missing), against the web app with the fake CAD backend of test_web.

Screenshots go to $CAD_COPILOT_SHOTS when set (to look at them), else to the test's temporary folder."""

import json
import os
import shutil
import subprocess

import pytest

from cad_copilot.llm.types import ToolCall
from cad_copilot.scene.png import encode_png

from test_web import new_project, web  # noqa: F401 - the fixture

SCRIPT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "ui", "history_ui.js")


def node_env():
    node = shutil.which("node")
    if node is None:
        return None, None
    env = dict(os.environ)
    try:
        root = subprocess.run(["npm", "root", "-g"], capture_output=True, text=True, timeout=30).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        root = ""
    if root:
        env["NODE_PATH"] = os.pathsep.join(p for p in (env.get("NODE_PATH"), root) if p)
    probe = subprocess.run([node, "-e", "require('playwright')"], env=env, capture_output=True, timeout=60)
    return (node, env) if probe.returncode == 0 else (None, None)


def thumbnail(n):
    """A small picture that differs per version (stands in for the server's rendering)."""
    w, h = 96, 72
    rows = bytearray()
    for y in range(h):
        for x in range(w):
            inside = abs(x - w / 2) < 12 + 6 * n and abs(y - h / 2) < 10 + 4 * n
            rows += bytes((70, 110, 200) if inside else (230, 234, 240))
    return encode_png(w, h, bytes(rows))


def test_history_and_conversations_in_the_browser(web, tmp_path):
    node, env = node_env()
    if node is None:
        pytest.skip("needs Node.js with Playwright and its Chromium")
    c = web.client
    pid = new_project(c)
    web.backend.thumbnail = lambda ctx: thumbnail(len(web.backend.docs[web.backend.active]["objects"]))
    for name in ("base plate", "rib", "boss"):
        web.provider.script = [[ToolCall("t-" + name, "add_object", {"name": name})], "Added the %s." % name]
        c.chat(pid, "add a " + name)

    shots = os.environ.get("CAD_COPILOT_SHOTS") or str(tmp_path)
    os.makedirs(shots, exist_ok=True)
    proc = subprocess.run([node, SCRIPT, c.base, pid, shots], env=env, capture_output=True, text=True, timeout=180)
    lines = [line for line in proc.stdout.splitlines() if line.startswith("{")]
    assert lines, proc.stdout + proc.stderr
    seen = json.loads(lines[-1])
    assert proc.returncode == 0 and "failure" not in seen, seen
    assert seen["errors"] == []

    assert "add a boss" in seen["undoTitle"]
    assert seen["afterUndo"].startswith("Undid “add a boss”") and seen["afterRedo"].startswith("Redid “add a boss”")
    assert [(v["id"], v["title"], v["current"]) for v in seen["versions"]] == [
        (4, "“add a boss”", True), (3, "“add a rib”", False), (2, "“add a base plate”", False),
        (1, "New project", False)]
    assert "Undone" in seen["afterPanelUndo"][0]["badges"] and seen["afterPanelUndo"][1]["current"]
    restored = seen["afterRestore"][0]
    assert restored["id"] == 5 and restored["current"] and restored["title"] == "Restored version 1: New project"
    assert "Restored version 1" in seen["restoreNotice"]
    with open(web.store.model_path(pid)) as fh:
        assert json.load(fh) == []

    assert seen["rowsBefore"] == 3 and seen["rowsAfter"] == 3
    assert "New conversation" in seen["conversations"][0] and "add a base plate" in seen["conversations"][1]
    assert seen["reopenNotice"].startswith("Reopened “add a base plate”")
    titles = [x["title"] for x in web.service.conversations(pid)["conversations"]]
    assert titles == ["Bracket ribs"]  # the empty conversation was dropped when the old one was reopened
