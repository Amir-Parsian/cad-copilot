"""The add-on's consent dialog in a real FreeCAD GUI, under Xvfb (skipped without freecad or xvfb-run)."""

import json
import os
import shutil
import subprocess
import sys

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))


def _freecad_gui():
    near = os.path.join(os.path.dirname(sys.executable), "freecad")
    return near if os.path.exists(near) else shutil.which("freecad")


@pytest.mark.skipif(not (_freecad_gui() and shutil.which("xvfb-run")), reason="needs the FreeCAD GUI and xvfb-run")
def test_consent_dialog_and_privacy_tab(tmp_path):
    env = dict(os.environ, CAD_COPILOT_ROOT=ROOT, SMOKE_OUT=str(tmp_path), QT_QPA_PLATFORM="xcb")
    proc = subprocess.run(["xvfb-run", "-a", _freecad_gui(), os.path.join(HERE, "gui_consent_smoke.py")], env=env,
                          stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=300)
    result = json.loads((tmp_path / "result.json").read_text())
    assert result["ok"], (result, proc.stdout[-3000:])
    assert result["dialogs"][0] == "CAD Copilot - send data to api.anthropic.com?"
    assert result["panel_default_profile"] == "Ollama (local)"
    assert (tmp_path / "consent_dialog.png").exists() and (tmp_path / "privacy_tab.png").exists()
