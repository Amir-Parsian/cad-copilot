"""The Properties panel's editors and the design tree's feature buttons in a real browser (Chromium via
Playwright for Node), with the app served by ``cad-copilot serve`` on a real FreeCAD.

Skipped when node or its playwright package is missing. Screenshots go to $CAD_COPILOT_SHOTS (or the
test's temporary folder)."""

import json
import os
import shutil
import subprocess
import sys
import time
import urllib.parse
import urllib.request

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))


def _have_playwright():
    node = shutil.which("node")
    if not node:
        return False
    return subprocess.run([node, "-e", "require('playwright')"], cwd=HERE, capture_output=True).returncode == 0


pytestmark = pytest.mark.skipif(not _have_playwright(), reason="node with playwright is not installed")


TOKEN = "edit-test-token"  # serve never runs without a session token; requests carry it as a cookie


def _call(base, method, path, body=None, data=None, ctype="application/json"):
    port = urllib.parse.urlsplit(base).port
    headers = {"X-CAD-Copilot": "1", "Cookie": "cad_copilot_%d=%s" % (port, TOKEN)}
    if body is not None:
        data = json.dumps(body).encode()
    if data is not None:
        headers["Content-Type"] = ctype
    req = urllib.request.Request(base + path, data=data, method=method, headers=headers)
    with urllib.request.urlopen(req, timeout=60) as res:
        return json.loads(res.read() or b"null")


def test_edit_properties_in_the_page(tmp_path, App):
    from test_edit_freecad import _rectangle  # the plate of the FreeCAD tests, saved as a file to upload
    import Part
    import Sketcher

    doc = App.newDocument("PlateFile")
    try:
        body = doc.addObject("PartDesign::Body", "Body")
        sk = body.newObject("Sketcher::SketchObject", "Sketch")
        sk.AttachmentSupport = (doc.getObject("XY_Plane"), [""])
        sk.MapMode = "FlatFace"
        _rectangle(App, Part, Sketcher, sk, 20, 10)
        pad = body.newObject("PartDesign::Pad", "Pad")
        pad.Profile, pad.Length = sk, 5
        doc.recompute()
        sk2 = body.newObject("Sketcher::SketchObject", "Sketch001")
        sk2.AttachmentSupport = (doc.getObject("XY_Plane"), [""])
        sk2.MapMode = "FlatFace"
        sk2.addGeometry(Part.Circle(App.Vector(10, 5, 0), App.Vector(0, 0, 1), 2))
        pocket = body.newObject("PartDesign::Pocket", "Pocket")
        pocket.Profile, pocket.Type, pocket.Reversed = sk2, "ThroughAll", True
        doc.recompute()
        sk3 = body.newObject("Sketcher::SketchObject", "Sketch002")
        sk3.AttachmentSupport = (doc.getObject("XY_Plane"), [""])
        sk3.MapMode = "FlatFace"
        sk3.addGeometry(Part.Circle(App.Vector(4, 5, 0), App.Vector(0, 0, 1), 1))
        second = body.newObject("PartDesign::Pocket", "Pocket001")
        second.Profile, second.Type, second.Reversed = sk3, "ThroughAll", True
        doc.recompute()
        assert not [o.Name for o in doc.Objects if "Invalid" in o.State]
        path = str(tmp_path / "plate.FCStd")
        doc.saveAs(path)
    finally:
        App.closeDocument(doc.Name)

    env = dict(os.environ, PYTHONPATH=ROOT + os.pathsep + os.environ.get("PYTHONPATH", ""), CAD_COPILOT_TOKEN=TOKEN)
    server = subprocess.Popen(
        [sys.executable, "-m", "cad_copilot", "--config", str(tmp_path / "config.json"), "serve", "--port", "0",
         "--data", str(tmp_path / "data")],
        cwd=ROOT, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    try:
        base = login = None
        deadline = time.time() + 120
        lines = []
        while time.time() < deadline:
            line = server.stdout.readline()
            if not line:
                break
            lines.append(line)
            if line.startswith("Open http"):
                login = line.split()[1]  # http://localhost:PORT/login?token=...
                base = login.split("/login?")[0]
                break
        assert base and login.endswith("/login?token=" + TOKEN), "".join(lines)
        pid = _call(base, "POST", "/api/projects", {"name": "Plate"})["id"]
        with open(path, "rb") as fh:
            up = _call(base, "POST", "/api/projects/%s/files?name=plate.FCStd&import=1" % pid, data=fh.read(),
                       ctype="application/octet-stream")
        assert not up.get("import_error"), up
        names = json.dumps(_call(base, "GET", "/api/projects/%s/tree" % pid))
        assert '"Pad"' in names and '"Pocket"' in names, names

        out = os.environ.get("CAD_COPILOT_SHOTS") or str(tmp_path / "shots")
        os.makedirs(out, exist_ok=True)
        run = subprocess.run(["node", os.path.join(HERE, "browser_edit.js")], cwd=HERE, capture_output=True, text=True,
                             timeout=300, env=dict(os.environ, URL=base + "/", LOGIN=login, PID=pid, OUT=out))
        print(run.stdout, run.stderr)
        assert run.returncode == 0, run.stdout + run.stderr
        assert "length after: 12.7 mm" in run.stdout
        assert "an angle, but this property is a length" in run.stdout

        props = _call(base, "GET", "/api/projects/%s/properties?object=Pad" % pid)
        rows = {r["name"]: r for s in props["sections"] for r in s["rows"]}
        assert rows["Length"]["value"] == "12.7 mm" and props["label"] == "Base plate"
        tree = _call(base, "GET", "/api/projects/%s/tree" % pid)
        body_node = next(n for n in tree["objects"] if n["name"] == "Body")
        assert body_node["features"].index("Pocket") > body_node["features"].index("Pocket001")
    finally:
        server.terminate()
        try:
            server.wait(timeout=30)
        except subprocess.TimeoutExpired:  # pragma: no cover
            server.kill()
