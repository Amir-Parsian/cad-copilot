"""The conversation the README screenshots show (tools/screenshots/demo_model.py) still works.

The demo's scripted model answers over the OpenAI-compatible protocol; the app's own provider, agent
loop and FreeCAD tools do the rest. If a tool changes so that the demo breaks, this fails before
anyone regenerates the screenshots with tools/screenshots/make_screenshots.py.
"""

import json
import os
import sys

import pytest

from cad_copilot.config import load_settings
from cad_copilot.web.service import FreeCADBackend, FreeCADWorker, ProjectService
from cad_copilot.web.store import ProjectStore

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


@pytest.fixture
def demo():
    sys.path.insert(0, os.path.join(ROOT, "tools", "screenshots"))
    try:
        import demo_model
    finally:
        sys.path.pop(0)
    demo_model.install()
    return demo_model


def test_the_readme_demo_builds_the_plate_and_its_drawing(tmp_path, App, demo):
    worker = FreeCADWorker()
    worker.bind()
    with demo.ScriptedModelServer() as model:
        config = model.write_config(str(tmp_path / "config.json"), name="Scripted demo")
        svc = ProjectService(ProjectStore(str(tmp_path / "projects")), FreeCADBackend(), worker,
                             settings_loader=lambda: load_settings(config))
        pid = svc.create_project("Mounting plate")["id"]
        try:
            events = []
            for prompt in (demo.PLATE_PROMPT, demo.DRAWING_PROMPT):
                turn = svc.turn(pid, svc.start_turn(pid, prompt))
                worker.run(until=lambda: turn.done)
                events += turn.events
                assert turn.events[-1]["kind"] == "done" and turn.events[-1]["status"] == "done", turn.events[-1]
        finally:
            rt = svc._runtimes.get(pid)
            if rt is not None and rt.doc_name in App.listDocuments():
                App.closeDocument(rt.doc_name)

        transcript = svc.project(pid)["transcript"]
        model_file = svc.store.model_path(pid)
        pdf = svc.store.file_path(pid, "drawings/mounting-plate.pdf")

    ends = [e for e in events if e["kind"] == "tool_end"]
    assert len(ends) == 16 and all(e["state"] == "ok" for e in ends), [(e["name"], e["result"][:300]) for e in ends]
    geometry = json.loads(next(e["result"] for e in ends if e["name"] == "check_geometry"))
    assert geometry["valid"], geometry
    said = " ".join(e["text"] for e in transcript if e["kind"] == "assistant")
    assert "It weighs 279 g in aluminium 6061-T6." in said, said  # from mass_properties' result
    files = {f["name"] for f in events[-1]["files"]}
    assert {"drawings/mounting-plate.pdf", "drawings/mounting-plate.svg"} <= files, files
    with open(pdf, "rb") as fh:
        assert fh.read(5) == b"%PDF-"
    assert os.path.getsize(model_file) > 0
