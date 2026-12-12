"""The web app's cost display in a real browser: the chat footer, a budget pause with "Continue
anyway", and the "Usage and cost" dialog. Needs node with Playwright and its Chromium; skipped
otherwise. Screenshots go to $CAD_COPILOT_SCREENSHOTS (default: the test's temporary folder)."""

import json
import os
import shutil
import subprocess

import pytest

from cad_copilot.llm.pricing import PRICE_KEYS
from cad_copilot.llm.types import TextBlock, ToolCall, Usage
import test_web
from test_web import new_project
from test_web_cost import billed

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPT = os.path.join(HERE, "browser", "cost_ui.js")

web = test_web.web  # the web app fixture, with its fakes


def node_env():
    node = shutil.which("node")
    if not node:
        return None, None
    env = dict(os.environ)
    paths = [p for p in env.get("NODE_PATH", "").split(os.pathsep) if p]
    try:
        root = subprocess.run(["npm", "root", "-g"], capture_output=True, text=True, timeout=30).stdout.strip()
        if root:
            paths.append(root)
    except (OSError, subprocess.SubprocessError):
        pass
    env["NODE_PATH"] = os.pathsep.join(paths)
    ok = subprocess.run([node, "-e", "require('playwright')"], env=env, capture_output=True, timeout=60)
    return (node, env) if ok.returncode == 0 else (None, None)


def test_cost_display_in_the_browser(web, tmp_path):
    node, env = node_env()
    if node is None:
        pytest.skip("node with Playwright is not available")
    web.settings.profiles[0].options.update({PRICE_KEYS["input"]: 3.0, PRICE_KEYS["output"]: 15.0,
                                             PRICE_KEYS["cached"]: 0.3})
    web.settings.budget_day_tokens = 50000
    web.settings.budget_turn_usd = 0.75
    pid = new_project(web.client)
    web.provider.script = [
        billed([TextBlock("Adding it."), ToolCall("t1", "add_object", {"name": "a"})], Usage(4000, 120, 38000, 2000)),
        billed([TextBlock("Done.")], Usage(300, 80, 40000, 0)),
        billed([TextBlock("Went on.")], Usage(200, 40, 0, 0)),
    ]
    shots = os.environ.get("CAD_COPILOT_SCREENSHOTS") or str(tmp_path)
    os.makedirs(shots, exist_ok=True)
    proc = subprocess.run([node, SCRIPT, web.client.base, pid, shots], env=env, capture_output=True, text=True,
                          timeout=180)
    assert proc.returncode == 0, proc.stderr
    out = json.loads(proc.stdout.strip().splitlines()[-1])
    assert out["errors"] == [], out["errors"]
    # footer: the request's tokens (cached share) and cost, the conversation and the project
    # turn: 4300 in + 78000 cached + 2000 cache writes, 200 out
    cost = (4300 * 3 + 78000 * 0.3 + 2000 * 3 + 200 * 15) / 1e6
    assert "Request: 84.3k in (78.0k cached) / 200 out · $%.3f" % cost in out["bar"]
    assert "Conversation: $%.3f" % cost in out["bar"] and "Project: $%.3f" % cost in out["bar"]
    assert "Budget: 84.5k tokens of 50.0k tokens today" in out["bar"]
    assert "88% of the budget used: 50.0k tokens today" in out["notices"]  # the warning, in the transcript
    # the paused turn and the way on
    assert "Paused: the budget of 50.0k tokens today" in out["paused"] and out["continueLabel"] == "Continue anyway"
    assert out["pausedAfter"] == 0 and "Request: 200 in" in out["barAfter"]
    # the details dialog
    for text in ("This conversation\t4.5k\t78.0k\t2.0k\t240\t3\t$0.046", "All time", "Cache writes", "Est. cost",
                 "$3.00 per million input tokens, $0.300 cached", "(from the profile's options)",
                 "84.7k tokens of 50.0k tokens today"):
        assert text in out["dialog"], (text, out["dialog"])
    assert out["dialogOpenAfterClose"] is False
    assert out["settings"] == {"dayTokens": "50000", "turnUsd": "0.75", "loopGuard": True, "lean": False}
    for name in ("cost-1-footer.png", "cost-2-paused.png", "cost-3-details.png", "cost-4-settings.png"):
        assert os.path.getsize(os.path.join(shots, name)) > 1000
