"""The 3D view's measuring and section plane in a browser, with a real FreeCAD behind the web app.

The web server runs in a thread; FreeCAD runs on the test's main thread, which pumps its job queue while
tests/js/viewer_browser.js drives Chromium (Playwright for node). Skipped when those are not installed.
"""

import json
import os
import shutil
import subprocess
import sys
import threading

import pytest

from cad_copilot.config import Profile, Settings
from cad_copilot.web.server import make_server
from cad_copilot.web.service import FreeCADBackend, FreeCADWorker, ProjectService
from cad_copilot.web.store import ProjectStore

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, "tests"))
from test_web_viewer import have_playwright, node_env  # noqa: E402

NODE = shutil.which("node")

pytestmark = pytest.mark.skipif(not have_playwright(), reason="Playwright for node is not installed")


@pytest.fixture
def server(tmp_path, App):
    worker = FreeCADWorker()
    worker.bind()
    settings = Settings(profiles=[Profile.from_preset("ollama")])
    settings.active_profile = settings.profiles[0].id
    service = ProjectService(ProjectStore(str(tmp_path / "projects")), FreeCADBackend(), worker,
                             settings_loader=lambda: settings)
    httpd = make_server(service, "127.0.0.1", 0)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield service, worker, "http://127.0.0.1:%d" % httpd.server_address[1]
    httpd.shutdown()
    httpd.server_close()
    for rt in service._runtimes.values():
        if rt.doc_name in App.listDocuments():
            App.closeDocument(rt.doc_name)


def test_measure_and_section_in_the_browser(server, tmp_path):
    import Part

    service, worker, base = server
    step = str(tmp_path / "block.step")
    Part.makeBox(40, 30, 10).exportStep(step)
    pid = service.create_project("Block")["id"]
    with open(step, "rb") as fh:
        res = service.upload(pid, "block.step", fh, os.path.getsize(step))
    assert res["import_error"] is None, res
    out = tmp_path / "shots"
    out.mkdir()
    proc = subprocess.Popen([NODE, os.path.join(ROOT, "tests", "js", "viewer_browser.js"), base, pid, str(out), "freecad"],
                            env=node_env(), stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    try:
        worker.run(until=lambda: proc.poll() is not None)  # FreeCAD answers the page from this thread
        stdout, stderr = proc.communicate(timeout=60)
    finally:
        if proc.poll() is None:
            proc.kill()
    lines = [ln for ln in stdout.splitlines() if ln.startswith("{")]
    assert lines, stdout[-3000:] + stderr[-3000:]
    r = json.loads(lines[-1])
    if "skip" in r:
        pytest.skip(r["skip"])
    assert not r["errors"], r["errors"]

    assert r["closed"] == [True]  # FreeCAD's solid is closed: its section cut gets a cap
    # an edge: FreeCAD's exact length
    assert "Length\t40 mm" in r["edge"] and "Exact values from FreeCAD." in r["edge"], r["edge"]
    # two vertices: the distance from their positions, with its components
    assert "Distance\t50 mm" in r["diagonal"] and "ΔX\t40 mm" in r["diagonal"] and "ΔY\t30 mm" in r["diagonal"]
    # two faces: FreeCAD's angle
    assert "Angle\t90°" in r["faces"] and "Exact values from FreeCAD." in r["faces"], r["faces"]
    # cut at z = 5: the top face is gone and a darker, hatched cap shows the cut
    assert r["pickCut"] is None  # the cap hides the inside and picks nothing
    off, cut = r["capColor"]["off"], r["capColor"]["cut"]
    assert sum(cut) < sum(off) - 30, (off, cut)  # a grey solid: less contrast than the stand-in's blue
