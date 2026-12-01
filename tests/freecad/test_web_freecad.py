"""Web app service with a real FreeCAD: upload CAD files, change them through the copilot, download them.

FreeCAD runs on the test's main thread (as it does in ``cad-copilot serve``); chat turns run in their
own threads and the test pumps the FreeCAD job queue until a turn is done.
"""

import json
import math
import os
import zipfile

import pytest

from cad_copilot.config import Profile, Settings
from cad_copilot.llm import ChatResponse, Message, ProviderConfig
from cad_copilot.llm.base import Provider
from cad_copilot.llm.types import STOP_END, STOP_TOOL_USE, TextBlock, ToolCall
from cad_copilot.web.service import FreeCADBackend, FreeCADWorker, ProjectService
from cad_copilot.web.store import ProjectStore, StoreError

BOX_VOLUME = 40 * 30 * 10
HOLE_VOLUME = math.pi * 5 ** 2 * 10


class Scripted(Provider):
    kind = "fake"

    def __init__(self):
        super().__init__(ProviderConfig(kind="fake", model="fake"))
        self.script = []

    def generate(self, request, on_event=None, cancel=None):
        step = self.script.pop(0)
        if isinstance(step, str):
            return ChatResponse(Message("assistant", [TextBlock(step)]), STOP_END)
        return ChatResponse(Message("assistant", list(step)), STOP_TOOL_USE)


@pytest.fixture
def web(tmp_path, App):
    worker = FreeCADWorker()
    worker.bind()
    settings = Settings(profiles=[Profile.from_preset("ollama")])
    settings.active_profile = settings.profiles[0].id
    provider = Scripted()
    store = ProjectStore(str(tmp_path / "projects"))
    services = []

    def new_service():
        services.append(ProjectService(store, FreeCADBackend(), worker, settings_loader=lambda: settings,
                                       provider_factory=lambda profile: provider))
        return services[-1]

    yield new_service(), worker, provider, new_service
    for svc in services:
        for rt in svc._runtimes.values():
            if rt.doc_name in App.listDocuments():
                App.closeDocument(rt.doc_name)


def chat(svc, worker, pid, text):
    turn = svc.turn(pid, svc.start_turn(pid, text))
    worker.run(until=lambda: turn.done)
    return turn.events


def upload(svc, pid, path, name=None):
    with open(path, "rb") as fh:
        return svc.upload(pid, name or os.path.basename(path), fh, os.path.getsize(path))


def volume_of(path):
    import Part

    shape = Part.Shape()
    shape.read(path)
    return shape.Volume


@pytest.fixture
def plate_step(tmp_path):
    import Part

    path = str(tmp_path / "plate.step")
    Part.makeBox(40, 30, 10).exportStep(path)
    return path


def test_upload_change_and_download(web, plate_step, tmp_path):
    svc, worker, provider, new_service = web
    pid = svc.create_project("Plate")["id"]
    res = upload(svc, pid, plate_step)
    assert res["import_error"] is None and res["imported"]["count"] >= 1, res
    base = res["imported"]["objects"][0]
    assert base == "plate"  # not FreeCAD's generic "Open CASCADE STEP translator ..." label
    assert svc.project(pid)["default_format"] == "step"

    outside = str(tmp_path / "escape.stl")
    provider.script = [
        [ToolCall("a", "create_primitive",
                  {"kind": "cylinder", "radius": 5, "height": 10, "position": [20, 15, 0], "label": "Hole"})],
        [ToolCall("b", "boolean", {"operation": "cut", "base": base, "tools": ["Hole"], "label": "Plate with hole"})],
        [ToolCall("c", "export_file", {"path": "exports/plate.stl"}),
         ToolCall("d", "export_file", {"path": outside})],
        "Cut a 10 mm hole through the plate.",
    ]
    events = chat(svc, worker, pid, "Drill a 10 mm hole through the middle")
    ends = [e for e in events if e["kind"] == "tool_end"]
    assert [e["state"] for e in ends] == ["ok", "ok", "ok", "error"], [e["result"] for e in ends]
    assert "project folder" in ends[3]["result"] and not os.path.exists(outside)
    assert events[-1]["kind"] == "done" and events[-1]["status"] == "done"
    files = {f["name"]: f for f in events[-1]["files"]}
    assert files["exports/plate.stl"]["source"] == "copilot" and files["exports/plate.stl"]["size"] > 0

    # the changed model downloads under the uploaded file's name, in any format
    path, name, omitted = svc.export_model(pid, "step")
    assert name == "plate.step" and omitted == []
    assert abs(volume_of(path) - (BOX_VOLUME - HOLE_VOLUME)) < 1
    for fmt, ext in (("stl", ".stl"), ("obj", ".obj"), ("3mf", ".3mf"), ("iges", ".iges"), ("brep", ".brep")):
        path, name, _ = svc.export_model(pid, fmt)
        assert name == "plate" + ext and os.path.getsize(path) > 100, fmt
    path, name, _ = svc.export_model(pid, "fcstd")
    assert name == "plate.FCStd" and "Document.xml" in zipfile.ZipFile(path).namelist()

    # the model on disk is saved, and a restarted server reopens it
    assert os.path.getsize(svc.store.model_path(pid)) > 0
    svc.worker.call(svc.backend.close_document, svc._runtimes[pid].doc_name)
    fresh = new_service()
    path = fresh.export_model(pid, "step")[0]
    assert abs(volume_of(path) - (BOX_VOLUME - HOLE_VOLUME)) < 1
    assert [e["kind"] for e in fresh.project(pid)["transcript"]].count("tool") == 4


def test_undo_turn_restores_the_upload(web, plate_step):
    svc, worker, provider, _ = web
    pid = svc.create_project("Plate")["id"]
    base = upload(svc, pid, plate_step)["imported"]["objects"][0]
    provider.script = [
        [ToolCall("a", "fillet", {"object": base, "radius": 2, "edges": ["Edge1", "Edge3"]})],
        "Rounded two edges.",
    ]
    events = chat(svc, worker, pid, "round two edges")
    assert [e["state"] for e in events if e["kind"] == "tool_end"] == ["ok"]
    changed = volume_of(svc.export_model(pid, "brep")[0])
    assert changed < BOX_VOLUME - 1
    assert svc.undo_turn(pid) == 1
    assert abs(volume_of(svc.export_model(pid, "brep")[0]) - BOX_VOLUME) < 1e-6


def test_projects_have_separate_models(web, plate_step):
    svc, worker, provider, _ = web
    a = svc.create_project("A")["id"]
    b = svc.create_project("B")["id"]
    upload(svc, a, plate_step)
    provider.script = [[ToolCall("x", "create_primitive", {"kind": "sphere", "radius": 10})], "A sphere."]
    chat(svc, worker, b, "make a 20 mm ball")
    assert abs(volume_of(svc.export_model(a, "step")[0]) - BOX_VOLUME) < 1
    assert abs(volume_of(svc.export_model(b, "step")[0]) - 4 / 3 * math.pi * 1000) < 1
    assert svc.export_model(b, "step")[1] == "B.step"  # no upload: named after the project


def test_mesh_and_freecad_uploads(web, tmp_path, App):
    import Mesh
    import Part

    svc, worker, provider, _ = web
    stl = str(tmp_path / "bunny.stl")
    Mesh.Mesh(Part.makeBox(10, 10, 10).tessellate(0.1)).write(stl)
    pid = svc.create_project("Mesh")["id"]
    res = upload(svc, pid, stl)
    assert res["imported"]["count"] == 1
    path, name, _ = svc.export_model(pid, "stl")
    assert name == "bunny.stl" and os.path.getsize(path) > 0
    with pytest.raises(StoreError) as exc:
        svc.export_model(pid, "step")
    assert exc.value.status == 409 and "mesh" in str(exc.value)
    # with a solid next to the mesh, CAD downloads hold the solid and say which mesh was left out
    provider.script = [[ToolCall("x", "create_primitive", {"kind": "box", "length": 5, "width": 5, "height": 5})],
                       "A box."]
    chat(svc, worker, pid, "add a 5 mm cube")
    path, name, omitted = svc.export_model(pid, "step")
    assert omitted == ["bunny"] and abs(volume_of(path) - 125) < 1e-6
    assert svc.export_model(pid, "stl")[2] == []

    src = App.newDocument("Source")
    src.addObject("Part::Cylinder", "Shaft")
    src.recompute()
    fcstd = str(tmp_path / "shaft.FCStd")
    src.saveAs(fcstd)
    App.closeDocument(src.Name)
    pid = svc.create_project("FreeCAD file")["id"]
    res = upload(svc, pid, fcstd)
    assert res["import_error"] is None and "Shaft" in res["imported"]["objects"]
    assert svc.project(pid)["default_format"] == "fcstd"
    path, name, _ = svc.export_model(pid, "fcstd")
    assert name == "shaft.FCStd" and os.path.getsize(path) > 0

    bad = str(tmp_path / "broken.step")
    with open(bad, "w") as fh:
        fh.write("this is not STEP")
    res = upload(svc, pid, bad)
    assert res["file"] == "broken.step" and (res["import_error"] or res["imported"]["count"] == 0)


def test_assembly_download_keeps_every_part_in_place(web, plate_step, tmp_path, App):
    import Import
    import Mesh
    import Part

    from cad_copilot.tools.fc import global_shape

    svc, worker, provider, _ = web
    pin_step = str(tmp_path / "pin.step")
    Part.makeCylinder(3, 20).exportStep(pin_step)
    pid = svc.create_project("Fixture")["id"]
    plate = upload(svc, pid, plate_step)["imported"]["objects"][0]
    pin = upload(svc, pid, pin_step)["imported"]["objects"][0]
    provider.script = [
        [ToolCall("a", "create_assembly", {"label": "Fixture"})],
        [ToolCall("b", "add_part", {"source": plate}),
         ToolCall("c", "add_part", {"source": pin, "position": [10, 15, 10]}),
         ToolCall("d", "add_part", {"source": pin, "position": [30, 15, 10]})],
        [ToolCall("e", "check_interference", {}), ToolCall("f", "bill_of_materials", {"path": "bom.csv"})],
        "Two pins on the plate.",
    ]
    events = chat(svc, worker, pid, "Put two pins on the plate")
    ends = [e for e in events if e["kind"] == "tool_end"]
    assert [e["state"] for e in ends] == ["ok"] * 6, [e["result"] for e in ends]
    assert json.loads(ends[4]["result"])["interferences"] == 0
    files = {f["name"]: f for f in events[-1]["files"]}
    assert files["bom.csv"]["source"] == "copilot"
    with open(svc.file_path(pid, "bom.csv")) as fh:
        assert "pin" in fh.read()

    path, name, omitted = svc.export_model(pid, "step")
    assert name == "plate.step" and omitted == []
    expected = sorted([[0, 0, 0, 40, 30, 10], [7, 12, 10, 13, 18, 30], [27, 12, 10, 33, 18, 30]])
    other = App.newDocument("Download")
    try:
        Import.insert(path, other.Name)
        other.recompute()
        boxes = []
        for o in other.Objects:
            if o.TypeId == "Part::Feature":
                bb = global_shape(o).BoundBox  # placed by its container(s)
                boxes.append([round(v, 6) for v in (bb.XMin, bb.YMin, bb.ZMin, bb.XMax, bb.YMax, bb.ZMax)])
        assert sorted(boxes) == expected
        assert any(o.TypeId == "App::Part" for o in other.Objects)  # the assembly's structure
    finally:
        App.closeDocument(other.Name)
    path = svc.export_model(pid, "stl")[0]
    bb = Mesh.Mesh(path).BoundBox
    assert [round(v, 3) for v in (bb.XMin, bb.YMin, bb.ZMin, bb.XMax, bb.YMax, bb.ZMax)] == [0, 0, 0, 40, 30, 30]

