"""The welcome screen in a real browser (Chromium through Playwright for Node.js), with the fake CAD backend.

Skipped when ``node`` or its ``playwright`` package is not installed. Set ``CAD_COPILOT_SCREENSHOTS`` to a
folder to keep the screenshots it takes.
"""

import json
import os
import shutil
import subprocess

import pytest

from cad_copilot.tools import build_registry
from test_web import make_registry, web  # noqa: F401  (the fixture)
from test_welcome import write_demo

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPT = os.path.join(HERE, "browser", "welcome_check.js")


def _playwright():
    node = shutil.which("node")
    if not node:
        return None
    try:
        subprocess.run([node, "-e", "require('playwright')"], check=True, capture_output=True, timeout=30)
    except (subprocess.SubprocessError, OSError):
        return None
    return node


NODE = _playwright()
pytestmark = pytest.mark.skipif(NODE is None, reason="needs node with the playwright package")


def registry(disabled=()):
    """The real tools (for the template cards) plus the fake backend's add_object (for the test demo)."""
    reg = build_registry(list(disabled))
    fake = make_registry()
    reg.add(fake.get("add_object"))
    return reg


def test_welcome_screen_in_a_browser(web, tmp_path):  # noqa: F811
    folder = tmp_path / "demos"
    folder.mkdir()
    write_demo(folder, "sample", title="Electronics enclosure", project="Demo: electronics enclosure")
    web.service.demo_dir = str(folder)
    web.service.demo_pace = 0.2
    web.service.registry_factory = registry
    web.settings.active_profile = web.settings.profiles[1].id  # Anthropic without a key: no usable model
    shots = os.environ.get("CAD_COPILOT_SCREENSHOTS") or str(tmp_path / "shots")
    os.makedirs(shots, exist_ok=True)

    run = subprocess.run([NODE, SCRIPT, web.client.base + "/", shots], capture_output=True, text=True, timeout=180)
    assert run.returncode == 0, run.stderr[-3000:]
    seen = json.loads(run.stdout)
    assert seen["errors"] == []

    w = seen["welcome"]
    assert w["cards"] == ["Electronics enclosure", "Mounting bracket", "Flange with bolt circle", "Shaft",
                          "Laser-cut plate from DXF", "Engineering drawing of a part", "Modify an uploaded STEP"]
    assert "Recorded demo" in w["demo"] and "no API key needed" in w["demo"] and "Open sample project" in w["demo"]
    assert w["setupBanner"] is True and w["projectHidden"] is True

    t = seen["template"]
    assert t["name"] == "Flange with bolt circle" and t["input"].startswith("Make a flange 120 mm")
    assert t["starters"] == 7

    c = seen["connect"]
    assert "Connect a model to chat" in c["card"] and "Ollama" in c["card"]
    assert "Open Settings" in c["buttons"] and "Use Ollama for this project" in c["buttons"]
    assert c["input"] == t["input"] and c["errors"] == 0
    assert web.provider.requests == []  # nothing was sent to a model
    o = seen["ollama"]
    assert o["model"].startswith("Ollama (local)") and o["input"] == t["input"] and o["card"] == 0

    d = seen["demo"]
    assert d["name"] == "Demo: electronics enclosure"
    assert "Recorded demo · scripted replies" in d["banner"] and "Connect a model" in d["banner"]
    assert d["users"] == ["Make a box", "Add a hole"]
    assert d["replies"][-1] == "Done: the box has a hole." and d["tools"] == ["add_object", "add_object"]
    assert "Tokens" not in d["status"]
    assert seen["reopen"] == "Open sample project" and seen["projectsAfter"] == 2

    wide, narrow = seen["wide"], seen["narrow"]
    assert wide["pane"]["width"] > 800 and narrow["pane"]["width"] <= 800
    assert wide["views"] == ["fit", "iso", "front", "top", "right", "back", "bottom", "left"]
    assert narrow["views"] == ["fit", "iso", "front", "top", "right"]  # the rest stay on the view cube
