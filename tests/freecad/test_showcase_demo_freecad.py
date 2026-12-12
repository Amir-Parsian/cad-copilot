"""The conversation of the demo film (tools/demo/showcase_model.py) still works, with the user's own
ribbon commands between its requests.

The film's scripted model answers over the OpenAI-compatible protocol; the app's provider, agent loop,
ribbon commands and FreeCAD tools do the rest. If a tool changes so that the demo breaks, this fails before
anyone records the film again with tools/demo/make_demo.py.
"""

import json
import os
import sys
import threading

import pytest

from cad_copilot.config import load_settings
from cad_copilot.web.service import FreeCADBackend, FreeCADWorker, ProjectService
from cad_copilot.web.store import ProjectStore

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


@pytest.fixture
def demo():
    sys.path.insert(0, os.path.join(ROOT, "tools", "demo"))
    try:
        import showcase_model
    finally:
        sys.path.pop(0)
    showcase_model.install()
    return showcase_model


def test_the_demo_film_builds_resizes_checks_and_draws(tmp_path, App, demo):
    worker = FreeCADWorker()
    worker.bind()

    with demo.ScriptedModelServer() as model:
        config = model.write_config(str(tmp_path / "config.json"), name="Scripted demo")
        svc = ProjectService(ProjectStore(str(tmp_path / "projects")), FreeCADBackend(), worker,
                             settings_loader=lambda: load_settings(config))
        pid = svc.create_project(demo.PROJECT)["id"]

        def command(tool, args):
            """A ribbon command, run as the page runs it (off the FreeCAD thread)."""
            out = {}

            def run():
                try:
                    out["result"] = svc.run_command(pid, tool, args)
                except Exception as exc:  # reported below
                    out["error"] = exc

            t = threading.Thread(target=run)
            t.start()
            worker.run(until=lambda: not t.is_alive())
            assert "error" not in out, out.get("error")
            return out["result"]

        try:
            events, checks = [], []
            for n, prompt in enumerate(demo.PROMPTS):
                if n == 2:  # between the resize and the drawing: the user's check and fillet
                    checks.append(command("check_manufacturability", {"object": demo.PROJECT,
                                                                      "process": "cnc_milling"})["result"])
                    corner = checks[0]["issues"][0]
                    fillet = command("fillet", {"object": demo.PROJECT, "edges": corner["edges"],
                                                "radius": demo.CORNER_RADIUS})["result"]["created"]["name"]
                    checks.append(command("check_manufacturability", {"object": fillet,
                                                                      "process": "cnc_milling"})["result"])
                turn = svc.turn(pid, svc.start_turn(pid, prompt))
                worker.run(until=lambda: turn.done)
                events += turn.events
                assert turn.events[-1]["kind"] == "done" and turn.events[-1]["status"] == "done", turn.events[-1]
        finally:
            rt = svc._runtimes.get(pid)
            if rt is not None and rt.doc_name in App.listDocuments():
                App.closeDocument(rt.doc_name)
        transcript = svc.project(pid)["transcript"]
        pdf = svc.store.file_path(pid, "drawings/pillow-block.pdf")

    ends = [e for e in events if e["kind"] == "tool_end"]
    assert ends and all(e["state"] == "ok" for e in ends), [(e["name"], e["result"][:300]) for e in ends
                                                            if e["state"] != "ok"]
    said = " ".join(e["text"] for e in transcript if e["kind"] == "assistant")
    assert "**2.10 kg**" in said and "**2.45 kg**" in said, said  # from mass_properties' results
    # the check finds the two sharp corners at the foot of the pedestal; after the fillet it passes
    assert checks[0]["verdict"] == "warn" and "2 sharp internal corners" in checks[0]["issues"][0]["message"]
    assert len(checks[0]["issues"][0]["edges"]) == 2
    assert checks[1]["verdict"] == "pass" and not checks[1]["issues"], checks[1]
    section = json.loads(next(e["result"] for e in ends if e["name"] == "add_section_view"))
    assert section["created"]["label"] == "Section A-A"
    files = {f["name"] for f in events[-1]["files"]}
    assert {"drawings/pillow-block.pdf", "drawings/pillow-block.svg"} <= files, files
    with open(pdf, "rb") as fh:
        assert fh.read(5) == b"%PDF-"
