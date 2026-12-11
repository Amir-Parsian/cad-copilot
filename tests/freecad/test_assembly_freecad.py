"""Assembly tools against a real FreeCAD: joints, interference, bill of materials and STEP export."""

import csv
import math
import os
import time

import pytest

TOL = 0.01  # mm: the acceptance tolerance for solved positions


def has_solver(App):
    from cad_copilot.tools import assembly_api

    return assembly_api.solver_available(App.ActiveDocument)


@pytest.fixture
def solver(App, doc):
    if not has_solver(App):
        pytest.skip("this FreeCAD has no Assembly workbench")


def feature(doc, name, shape, placement=None):
    obj = doc.addObject("Part::Feature", name)
    obj.Shape = shape
    if placement is not None:
        obj.Placement = placement
    return obj


@pytest.fixture
def bearing_parts(App, doc):
    """A housing with a 22 mm bore, a 22/10 mm bearing and a 10 mm shaft, scattered and turned."""
    import Part

    feature(doc, "Housing", Part.makeBox(60, 60, 20, App.Vector(-30, -30, 0)).cut(Part.makeCylinder(11, 20)))
    feature(doc, "Bearing", Part.makeCylinder(11, 8).cut(Part.makeCylinder(5, 8)),
            App.Placement(App.Vector(100, 0, 0), App.Rotation(App.Vector(1, 0, 0), 30)))
    feature(doc, "Shaft", Part.makeCylinder(5, 50),
            App.Placement(App.Vector(0, 100, 0), App.Rotation(App.Vector(0, 1, 0), 70)))
    doc.recompute()


def topo(run, obj, kind, **filters):
    return run("get_topology", object=obj, kind=kind, **filters)["elements"]


def local_element(obj, kind, test):
    """Name of the first face/edge of ``obj``'s own (unplaced) shape that passes ``test``."""
    shape = obj.Shape.copy()
    shape.Placement = obj.Placement.inverse().multiply(shape.Placement)
    elements = shape.Faces if kind == "Face" else shape.Edges
    return [kind + str(i) for i, el in enumerate(elements, start=1) if test(el)][0]


def is_top_face(face):
    return type(face.Surface).__name__ == "Plane" and face.normalAt(0, 0).z > 0.999 and abs(face.CenterOfMass.z) > 1e-6


def top_circle(radius):
    return lambda e: type(e.Curve).__name__ == "Circle" and abs(e.Curve.Radius - radius) < 1e-9 and e.BoundBox.ZMin > 1


def bbox(obj):
    from cad_copilot.tools.fc import global_shape

    return global_shape(obj).BoundBox


def close(a, b, tol=TOL):
    return all(abs(x - y) <= tol for x, y in zip(a, b))


def bb_list(bb):
    return [bb.XMin, bb.YMin, bb.ZMin, bb.XMax, bb.YMax, bb.ZMax]


def test_shaft_into_bearing_bore_and_bearing_fixed_to_housing(run, doc, solver, bearing_parts):
    """The acceptance scenario: 'Insert the shaft into the bearing bore, flush with its face, and fix the
    bearing to the housing.'"""
    asm = run("create_assembly", label="Spindle")
    assert asm["solver"] is True
    housing = run("add_part", source="Housing")
    assert housing["grounded"] is True and housing["source"] == "Housing"
    assert doc.getObject("Housing").Visibility is False  # the link shows it now
    bearing = run("add_part", source="Bearing")
    shaft = run("add_part", source="Shaft")
    assert bearing["grounded"] is False and shaft["grounded"] is False
    h, b, s = housing["added"]["name"], bearing["added"]["name"], shaft["added"]["name"]

    # top faces: the housing's at z=20 is found in global coordinates; the bearing's is its +Z face locally
    top = topo(run, h, "faces", aligned="+z", at="max_z")
    assert len(top) == 1 and top[0]["center"][2] == pytest.approx(20)
    bearing_top = local_element(doc.getObject("Bearing"), "Face", is_top_face)  # the bearing is turned

    fixed = run("add_joint", type="fixed", a="%s:%s" % (h, top[0]["name"]), b="%s:%s" % (b, bearing_top),
                orientation="aligned")
    assert fixed["orientation"] == "aligned"
    assert [m["part"] for m in fixed["moved"]] == [b]
    assert close(bb_list(bbox(doc.getObject(b))), [-11, -11, 12, 11, 11, 20])

    # the shaft goes into the bore, its top end flush with the bearing's top face
    bore_top = [e for e in topo(run, b, "edges", type_filter="Circle", at="max_z") if e["radius"] == 5][0]["name"]
    shaft_top = local_element(doc.getObject("Shaft"), "Edge", top_circle(5))
    rev = run("add_joint", type="revolute", a="%s:%s" % (b, bore_top), b="%s:%s" % (s, shaft_top),
              orientation="aligned")
    assert rev["orientation"] == "aligned" and close(rev["location"], [0, 0, 20])
    assert close(bb_list(bbox(doc.getObject(s))), [-5, -5, -30, 5, 5, 20])
    assert rev["remaining_dof"] == 1  # the shaft turns in the bearing
    assert "not_connected_to_ground" not in rev

    # measure works on the parts where they are in the assembly
    m = run("measure", a="%s:%s" % (s, shaft_top), b="%s:%s" % (b, bore_top))
    assert m["min_distance"] == pytest.approx(0, abs=1e-6)

    clean = run("check_interference")
    assert clean["ok"] is True and clean["interferences"] == 0 and clean["parts"] == 3
    assert {tuple(sorted(p["labels"])) for p in clean["pairs"] if p["status"] == "contact"} >= {
        ("Bearing_1", "Housing_1"), ("Bearing_1", "Shaft_1")}
    loose = run("check_interference", clearance=7)
    near = [p for p in loose["pairs"] if p["status"] == "clearance"]
    assert len(near) == 1 and near[0]["min_clearance"] == pytest.approx(6) and loose["ok"] is False

    from cad_copilot.agent.context import document_context

    text = document_context(run.ctx)
    assert 'parts: "Housing" (%s, grounded), "Bearing" (%s), "Shaft" (%s)' % (h, b, s) in text
    assert "Fixed(%s, %s)" % (h, b) in text and "Revolute(%s, %s)" % (b, s) in text


def test_offset_angle_and_orientation(App, run, doc, solver):
    import Part

    feature(doc, "Base", Part.makeBox(10, 10, 10))
    feature(doc, "Block", Part.makeBox(10, 10, 10), App.Placement(App.Vector(30, 0, 0), App.Rotation()))
    doc.recompute()
    run("create_assembly")
    base = run("add_part", source="Base")["added"]["name"]
    block = run("add_part", source="Block")["added"]["name"]
    # Face6 is a box's top face, Face5 its bottom face
    out = run("add_joint", type="fixed", a=base + ":Face6", b=block + ":Face5", orientation="opposed", offset=2)
    assert out["orientation"] == "opposed"
    assert close(bb_list(bbox(doc.getObject(block))), [0, 0, 12, 10, 10, 22])  # 2 mm gap above the base
    run("undo")
    out = run("add_joint", type="fixed", a=base + ":Face6", b=block + ":Face6", orientation="aligned", offset=-3,
              angle=90)
    assert out["orientation"] == "aligned"
    # flush top faces 3 mm lower; turned 90 deg about the face center (5, 5)
    assert close(bb_list(bbox(doc.getObject(block))), [0, 0, -3, 10, 10, 7])
    rot = doc.getObject(block).Placement.Rotation
    assert math.degrees(rot.Angle) == pytest.approx(90) and abs(rot.Axis.z) == pytest.approx(1)


def test_failed_solve_rolls_back(App, run, doc, solver):
    import Part

    feature(doc, "A", Part.makeBox(10, 10, 10))
    feature(doc, "B", Part.makeBox(10, 10, 10), App.Placement(App.Vector(30, 0, 0), App.Rotation()))
    doc.recompute()
    run("create_assembly")
    a = run("add_part", source="A")["added"]["name"]
    b = run("add_part", source="B", grounded=True)["added"]["name"]
    before = doc.getObject(b).Placement
    n = len(doc.Objects)
    res = run.raw("add_joint", type="fixed", a=a + ":Face6", b=b + ":Face5")  # both parts are grounded
    assert res.is_error and "not added" in res.text
    assert len(doc.Objects) == n and doc.getObject(b).Placement.isSame(before, 1e-9)
    bad = run.raw("add_joint", type="fixed", a=a + ":Face99", b=b + ":Face5")
    assert bad.is_error and "only 6 faces" in bad.text
    same = run.raw("add_joint", type="revolute", a=a + ":Face1", b=a + ":Face2")
    assert same.is_error and "two different parts" in same.text


def test_grounding_and_repeated_sources(App, run, doc, solver):
    import Part

    feature(doc, "Pin", Part.makeCylinder(2, 10))
    doc.recompute()
    run("create_assembly")
    first = run("add_part", source="Pin", grounded=False)
    second = run("add_part", source="Pin", position=[10, 0, 0], label="Pin B")
    assert first["grounded"] is False and second["grounded"] is True  # the first part grounded by default
    assert second["instances_of_source"] == 2 and second["added"]["linked_object"] == "Pin"
    # the hidden source stands for its link when it is used only once ...
    res = run.raw("add_joint", type="grounded", a="Pin")
    assert res.is_error and "2 times" in res.text
    out = run("add_joint", type="grounded", a=first["added"]["name"])
    assert out["grounded"] == first["added"]["name"] and out["remaining_dof"] == 0


def test_check_interference_overlap_volume(App, run, doc):
    import Part

    feature(doc, "Left", Part.makeBox(10, 10, 10))
    feature(doc, "Right", Part.makeBox(10, 10, 10, App.Vector(9, 0, 0)))  # 1 mm overlap
    feature(doc, "Away", Part.makeBox(10, 10, 10, App.Vector(50, 0, 0)))
    doc.recompute()
    run("create_assembly")
    for name in ("Left", "Right", "Away"):
        run("add_part", source=name)
    out = run("check_interference")
    assert out["interferences"] == 1 and out["ok"] is False
    pair = out["pairs"][0]
    assert pair["status"] == "interference" and pair["overlap_volume"] == pytest.approx(100)
    assert pair["overlap_location"] == [pytest.approx(9.5), pytest.approx(5), pytest.approx(5)]
    assert pair["overlap_size"] == [pytest.approx(1), pytest.approx(10), pytest.approx(10)]
    # explicit objects, also without an assembly
    out = run("check_interference", objects=["Left", "Away"])
    assert out["pairs"] == [] and out["ok"] is True


def test_check_interference_50_parts_is_fast(App, run, doc):
    import Part

    for i in range(25):
        x, y = (i % 5) * 30, (i // 5) * 30
        plate = Part.makeBox(20, 20, 5, App.Vector(x, y, 0)).cut(Part.makeCylinder(3, 5, App.Vector(x + 10, y + 10, 0)))
        bolt = Part.makeCylinder(3.5 if i == 7 else 3, 20, App.Vector(x + 10, y + 10, -5)).fuse(
            Part.makeCylinder(5, 3, App.Vector(x + 10, y + 10, 5)))
        feature(doc, "Plate%d" % i, plate)
        feature(doc, "Bolt%d" % i, bolt)
    doc.recompute()
    run("create_assembly")
    for i in range(25):
        run("add_part", source="Plate%d" % i)
        run("add_part", source="Bolt%d" % i)
    started = time.time()
    out = run("check_interference")
    assert time.time() - started < 2.0, out["seconds"]
    assert out["parts"] == 50 and out["interferences"] == 1
    assert sorted(out["pairs"][0]["labels"]) == ["Bolt7_1", "Plate7_1"]


def test_bill_of_materials(App, run, doc, tmp_path):
    import Part

    feature(doc, "Plate", Part.makeBox(40, 20, 5))
    feature(doc, "Bolt", Part.makeCylinder(2, 10))
    doc.recompute()
    run("set_material", objects=["Bolt"], density=7850)
    run("create_assembly", label="Bracket")
    run("add_part", source="Plate")
    for x in (5, 15, 25, 35):
        run("add_part", source="Bolt", position=[x, 10, 0])
    path = str(tmp_path / "bom.csv")
    out = run("bill_of_materials", path=path)
    rows = {row["label"]: row for row in out["rows"]}
    assert rows["Plate"]["quantity"] == 1 and rows["Bolt"]["quantity"] == 4
    assert rows["Plate"]["size"] == [40, 20, 5] and "material" not in rows["Plate"]
    bolt_mass = math.pi * 4 * 10 * 7850 * 1e-6
    assert rows["Bolt"]["material"].startswith("Custom") and rows["Bolt"]["mass_g"] == pytest.approx(bolt_mass, rel=1e-3)
    assert out["totals"]["parts"] == 5 and out["totals"]["distinct_parts"] == 2 and "mass_g" not in out["totals"]
    run("set_material", objects=["Plate"], density=2700)
    assert run("bill_of_materials")["totals"]["mass_g"] == pytest.approx(40 * 20 * 5 * 2700e-6 + 4 * bolt_mass,
                                                                         rel=1e-3)
    mass = run("mass_properties", objects=["Bracket"])  # the materials tool counts each link once too
    assert mass["mass_g"] == pytest.approx(40 * 20 * 5 * 2700e-6 + 4 * bolt_mass, rel=1e-3)
    with open(path) as fh:
        table = list(csv.DictReader(fh))
    assert [(t["Part"], t["Qty"]) for t in table] == [("Plate", "1"), ("Bolt", "4")]
    assert run.raw("bill_of_materials", path=path).is_error  # no silent overwrite
    md = str(tmp_path / "bom.md")
    run("bill_of_materials", path=md)
    assert "| 2 | 4 | Bolt | Bolt | %s |" % rows["Bolt"]["material"] in open(md).read()


def test_step_export_keeps_structure_and_placements(App, run, doc, solver, bearing_parts, tmp_path):
    import Import

    run("create_assembly", label="Spindle")
    h = run("add_part", source="Housing")["added"]["name"]
    b = run("add_part", source="Bearing", position=[0, 0, 12], rotation_angle=0)["added"]["name"]
    s1 = run("add_part", source="Shaft", position=[0, 0, -30], rotation_angle=0)["added"]["name"]
    s2 = run("add_part", source="Shaft", position=[100, 0, 0], label="Spare shaft")["added"]["name"]
    run("transform_object", object="Spindle", translate=[0, 0, 100])  # the whole assembly moved
    expected = {doc.getObject(n).Label: bb_list(bbox(doc.getObject(n))) for n in (h, b, s1, s2)}
    assert expected["Housing_1"][2] == pytest.approx(100)

    from cad_copilot.tools.io_tools import exportable_objects

    objs = exportable_objects(run.ctx)
    assert [o.Label for o in objs] == ["Spindle"]  # the sources are hidden; the assembly holds the parts
    path = str(tmp_path / "spindle.step")
    run("export_file", path=path)
    assert not [o for o in doc.Objects if o.Name.startswith("CopilotExport")]
    assert len(doc.getObjectsByLabel("Spindle")) == 1

    other = App.newDocument("Reimport")
    try:
        Import.insert(path, other.Name)
        other.recompute()
        from cad_copilot.tools.fc import global_shape

        found = {}
        for o in other.Objects:
            if o.TypeId == "Part::Feature":
                found.setdefault(o.Label.rstrip("0123456789"), []).append(bb_list(global_shape(o).BoundBox))
        got = sorted(sum(found.values(), []), key=lambda b: [round(x, 3) for x in b])
        want = sorted(expected.values(), key=lambda b: [round(x, 3) for x in b])
        assert len(got) == len(want) and all(close(g, w, 1e-3) for g, w in zip(got, want)), (got, want)
        assert any(o.TypeId == "App::Part" for o in other.Objects)  # the assembly structure survives
    finally:
        App.closeDocument(other.Name)
        App.setActiveDocument(doc.Name)

    # mesh export places every part as well
    import Mesh

    stl = str(tmp_path / "spindle.stl")
    run("export_file", path=stl)
    mesh = Mesh.Mesh(stl)
    whole = [min(v[i] for v in expected.values()) for i in range(3)] + [max(v[i] for v in expected.values())
                                                                       for i in range(3, 6)]
    assert close(bb_list(mesh.BoundBox), whole, 0.1)


def test_without_solver_falls_back_to_app_part(App, run, doc, monkeypatch):
    import Part

    from cad_copilot.tools import assembly_api

    monkeypatch.setattr(assembly_api, "solver_available", lambda d: False)
    feature(doc, "A", Part.makeBox(10, 10, 10))
    feature(doc, "B", Part.makeBox(10, 10, 10, App.Vector(5, 0, 0)))
    doc.recompute()
    out = run("create_assembly", label="Rig")
    assert out["solver"] is False and out["type"] == "App::Part" and "no Assembly workbench" in out["note"]
    a = run("add_part", source="A", grounded=True)
    assert "grounded" not in a and "ignored" in a["note"]
    b = run("add_part", source="B", position=[20, 0, 0])
    res = run.raw("add_joint", type="fixed", a=a["added"]["name"] + ":Face6", b=b["added"]["name"] + ":Face5")
    assert res.is_error and "cannot have joints" in res.text
    assert run("check_interference")["ok"] is True
    assert [row["quantity"] for row in run("bill_of_materials")["rows"]] == [1, 1]


def test_add_part_from_file_is_imported_once(App, run, doc, tmp_path):
    import Part

    path = str(tmp_path / "washer.step")
    Part.makeCylinder(6, 1).cut(Part.makeCylinder(3, 1)).exportStep(path)
    run.ctx.file_root = str(tmp_path)
    run("create_assembly")
    first = run("add_part", source="washer.step")
    second = run("add_part", source="washer.step", position=[20, 0, 0])
    assert first["imported_from"] == "washer.step" and first["source"] == second["source"]
    assert second["instances_of_source"] == 2
    rows = run("bill_of_materials")["rows"]
    assert len(rows) == 1 and rows[0]["quantity"] == 2 and rows[0]["source_file"] == "washer.step"
    assert os.path.basename(rows[0]["label"]) == "washer"


@pytest.mark.parametrize("split", [True, False])
def test_undo_and_undo_turn(App, run, doc, solver, split):
    """Undo of assembly steps leaves a sound document (FreeCAD 1.0 needs the linked objects created in an
    undo step of their own, which undo and undo_turn treat as part of the tool's step)."""
    import Part

    if not split and run.ctx.split_link_steps:
        pytest.skip("this FreeCAD cannot undo the creation of linked objects in one step")
    run.ctx.split_link_steps = split
    feature(doc, "Base", Part.makeBox(10, 10, 10))
    feature(doc, "Block", Part.makeBox(10, 10, 10), App.Placement(App.Vector(30, 0, 0), App.Rotation()))
    doc.recompute()
    run("create_assembly")
    base = run("add_part", source="Base")["added"]["name"]
    block = run("add_part", source="Block")["added"]["name"]
    run.ctx.begin_turn()
    run("add_joint", type="fixed", a=base + ":Face6", b=block + ":Face5")
    assert doc.getObject(block).Placement.Base.z == pytest.approx(10)

    undone = run("undo")
    assert undone["undone"][0] == "Copilot: add_joint" and len(undone["undone"]) == (2 if split else 1)
    assert not [o for o in doc.Objects if o is None or o.Name.startswith("Joint0")]
    assert doc.getObject(block).Placement.Base.x == pytest.approx(30)
    assert run("undo", redo=True)["redone"][-1] == "Copilot: add_joint"
    assert doc.getObject(block).Placement.Base.z == pytest.approx(10)
    run("undo")

    # a new joint after the undo (FreeCAD 1.0 used to crash here), then the whole turn undone
    run("add_joint", type="fixed", a=base + ":Face6", b=block + ":Face6", orientation="aligned")
    steps, objects = list(doc.UndoNames), len(doc.Objects)
    bad = run.raw("add_joint", type="fixed", a=base + ":Face1", b=block + ":Face2")  # over-constrains Block
    assert bad.is_error and "not added" in bad.text
    assert list(doc.UndoNames) == steps and len(doc.Objects) == objects  # its prepare step was undone too
    run("add_part", source="Block", position=[0, 40, 0])
    assert run.ctx.undo_turn() == (4 if split else 2)
    assert [o for o in doc.Objects if o is None] == []
    assert len(doc.getObject("Assembly").Group) == 4  # origin, joints, two parts
    doc.openTransaction("next")
    doc.addObject("Part::Box", "After")
    doc.recompute()
    doc.commitTransaction()
