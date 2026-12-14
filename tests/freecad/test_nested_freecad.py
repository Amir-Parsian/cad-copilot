"""Tools on parts nested in moved containers (App::Part, Body), as imported STEP assemblies arrive.

Positions are document coordinates (what get_topology and measure report); features made from a
nested part must stay where that part is in the document.
"""

import math

import pytest

from cad_copilot.tools.fc import global_shape


def _moved_part(App, doc, name="Asm"):
    part = doc.addObject("App::Part", name)
    part.Placement = App.Placement(App.Vector(100, 20, 5), App.Rotation(App.Vector(0, 0, 1), 90))
    return part


def _box_in_part(App, doc):
    """A 10 mm cube in an App::Part moved to (100, 20, 5) and turned 90 deg: it spans x 90..100, y 20..30, z 5..15."""
    part = _moved_part(App, doc)
    box = doc.addObject("Part::Box", "Box")
    box.Length = box.Width = box.Height = 10
    part.addObject(box)
    doc.recompute()
    return part, box


def _bb(shape):
    bb = shape.BoundBox
    return [round(v, 6) for v in (bb.XMin, bb.YMin, bb.ZMin, bb.XMax, bb.YMax, bb.ZMax)]


def _top_face(run, name):
    top = run("get_topology", object=name, kind="faces", at="max_z")
    assert top["count"] == 1
    return top["elements"][0]


def test_cut_part_in_moved_container(App, doc, run):
    part, box = _box_in_part(App, doc)
    cyl = doc.addObject("Part::Cylinder", "Cyl")
    cyl.Radius, cyl.Height = 2, 30
    cyl.Placement.Base = App.Vector(95, 25, -5)  # through the middle of the box, in document coordinates
    doc.recompute()
    out = run("boolean", operation="cut", base="Box", tools=["Cyl"])
    cut = doc.getObject(out["created"]["name"])
    assert out["created"]["volume"] == pytest.approx(1000 - math.pi * 4 * 10, abs=1e-3)
    assert cut.Shape.Volume == pytest.approx(1000 - math.pi * 4 * 10, abs=1e-3)
    assert cut.getParentGeoFeatureGroup() == part  # stays in the assembly, where the box was
    assert _bb(global_shape(cut)) == pytest.approx([90, 20, 5, 100, 30, 15], abs=1e-6)
    assert out["created"]["bbox_min"] == pytest.approx([90, 20, 5])
    assert out["notes"]  # the tool outside the container was used through a placed copy


def test_cut_by_part_in_moved_container(App, doc, run):
    """The other way round: a top-level block cut by a part sitting in a moved container."""
    part, box = _box_in_part(App, doc)
    block = doc.addObject("Part::Box", "Block")
    block.Length, block.Width, block.Height = 20, 20, 8
    block.Placement.Base = App.Vector(85, 15, 0)  # z 0..8: overlaps the box (z 5..15) by 3 mm over its 10 x 10 section
    doc.recompute()
    before = block.Shape.Volume
    out = run("boolean", operation="cut", base="Block", tools=["Box"])
    cut = doc.getObject(out["created"]["name"])
    assert before - cut.Shape.Volume == pytest.approx(10 * 10 * 3, abs=1e-3)
    assert cut.getParentGeoFeatureGroup() is None


def test_hole_in_part_in_moved_container(App, doc, run):
    part, box = _box_in_part(App, doc)
    face = _top_face(run, "Box")
    assert face["center"] == pytest.approx([95, 25, 15])
    out = run("hole", object="Box", face=face["name"], positions=[[95, 25, 15]], diameter=3, through_all=True)
    assert out["removed_volume"] == pytest.approx(math.pi * 1.5 ** 2 * 10, abs=1e-3)
    assert out["positions"] == [[95.0, 25.0, 15.0]]
    cut = doc.getObject(out["created"]["name"])
    assert cut.getParentGeoFeatureGroup() == part
    # the hole is where it was asked for, in document coordinates
    shape = global_shape(cut)
    holes = [f for f in shape.Faces if type(f.Surface).__name__ == "Cylinder"]
    assert len(holes) == 1
    c = holes[0].Surface.Center if hasattr(holes[0].Surface, "Center") else holes[0].Surface.Location
    assert (c.x, c.y) == pytest.approx((95, 25), abs=1e-6)


def test_blind_hole_in_part_in_moved_rotated_container(App, doc, run):
    """A container turned about X: the box's top face in the document is one of its side faces."""
    part = doc.addObject("App::Part", "Asm")
    part.Placement = App.Placement(App.Vector(0, 50, 0), App.Rotation(App.Vector(1, 0, 0), 90))
    box = doc.addObject("Part::Box", "Plate")
    box.Length, box.Width, box.Height = 40, 30, 10
    part.addObject(box)
    doc.recompute()
    face = _top_face(run, "Plate")  # document z max: the plate's local y = 30 face
    assert face["normal"] == pytest.approx([0, 0, 1])
    x, y, z = 20, face["center"][1], face["center"][2]
    out = run("hole", object="Plate", face=face["name"], positions=[[x, y, z]], diameter=4, depth=6)
    assert out["removed_volume"] == pytest.approx(math.pi * 4 * 6, abs=1e-3)
    assert out["axis"] == [0.0, 0.0, -1.0]


def test_hole_in_body_in_moved_container(App, doc, run):
    part = _moved_part(App, doc)
    body = doc.addObject("PartDesign::Body", "Body")
    part.addObject(body)
    body.Placement.Base = App.Vector(0, 0, 3)  # moved inside the container too
    feat = body.newObject("PartDesign::AdditiveBox", "Cube")
    feat.Length = feat.Width = feat.Height = 10
    doc.recompute()
    assert _bb(global_shape(body)) == pytest.approx([90, 20, 8, 100, 30, 18], abs=1e-6)
    face = _top_face(run, "Body")
    assert face["center"] == pytest.approx([95, 25, 18])
    out = run("hole", object="Body", face=face["name"], positions=[[93, 24, 18]], diameter=3, depth=5)
    assert out["workflow"] == "PartDesign"
    assert out["removed_volume"] == pytest.approx(math.pi * 1.5 ** 2 * 5, abs=1e-3)
    hole = doc.getObject(out["created"]["name"])
    holes = [f for f in global_shape(hole).Faces if type(f.Surface).__name__ == "Cylinder"]
    assert len(holes) == 1
    c = holes[0].Surface.Center if hasattr(holes[0].Surface, "Center") else holes[0].Surface.Location
    assert (c.x, c.y) == pytest.approx((93, 24), abs=1e-6)
    assert holes[0].BoundBox.ZMin == pytest.approx(13, abs=1e-6)  # 5 mm down from the top face


def test_fillet_and_chamfer_stay_in_place(App, doc, run):
    part, box = _box_in_part(App, doc)
    out = run("fillet", object="Box", edges=["Edge1"], radius=1)
    fil = doc.getObject(out["created"]["name"])
    assert fil.getParentGeoFeatureGroup() == part
    assert _bb(global_shape(fil)) == pytest.approx([90, 20, 5, 100, 30, 15], abs=1e-6)
    assert out["created"]["bbox_min"] == pytest.approx([90, 20, 5])
    assert fil.Shape.Volume == pytest.approx(1000 - (1 - math.pi / 4) * 10, abs=1e-3)
    edge = run("get_topology", object=fil.Name, kind="edges", type_filter="Line", near=[90, 25, 15], limit=1)
    assert edge["elements"][0]["distance"] == pytest.approx(0, abs=1e-6)  # found in document coordinates
    out = run("chamfer", object=fil.Name, edges=[edge["elements"][0]["name"]], size=1)
    cham = doc.getObject(out["created"]["name"])
    assert cham.getParentGeoFeatureGroup() == part
    assert _bb(global_shape(cham)) == pytest.approx([90, 20, 5, 100, 30, 15], abs=1e-6)


def test_shell_stays_in_place(App, doc, run):
    part, box = _box_in_part(App, doc)
    face = _top_face(run, "Box")
    out = run("shell", object="Box", faces=[face["name"]], thickness=1)
    sh = doc.getObject(out["created"]["name"])
    assert sh.getParentGeoFeatureGroup() == part
    assert _bb(global_shape(sh)) == pytest.approx([90, 20, 5, 100, 30, 15], abs=1e-4)
    assert sh.Shape.Volume == pytest.approx(1000 - 8 * 8 * 9, abs=1e-2)


def test_pocket_top_level_sketch_into_part_in_moved_container(App, doc, run):
    part, box = _box_in_part(App, doc)
    sk = run("create_sketch", plane="XY", offset=15, body="none",
             geometry=[{"type": "circle", "center": [95, 25], "radius": 2}])
    out = run("pocket", profile=sk["created"], target="Box", depth=4)
    cut = doc.getObject(out["created"]["name"])
    assert cut.getParentGeoFeatureGroup() == part
    assert cut.Shape.Volume == pytest.approx(1000 - math.pi * 4 * 4, abs=1e-3)
    assert "warning" not in out["created"]


def test_extrude_sketch_in_moved_container(App, doc, run):
    part = _moved_part(App, doc)
    sk = doc.addObject("Sketcher::SketchObject", "Sketch")
    part.addObject(sk)
    import Part

    sk.addGeometry(Part.Circle(App.Vector(0, 0, 0), App.Vector(0, 0, 1), 2), False)
    doc.recompute()
    out = run("extrude", profile="Sketch", length=5)
    ext = doc.getObject(out["created"]["name"])
    assert ext.getParentGeoFeatureGroup() == part
    assert _bb(global_shape(ext)) == pytest.approx([98, 18, 5, 102, 22, 10], abs=1e-6)


def test_measure_and_describe_part_in_moved_body(App, doc, run):
    """Features of a moved Body report document coordinates, like the Body itself."""
    body = doc.addObject("PartDesign::Body", "Body")
    body.Placement.Base = App.Vector(50, 0, 0)
    feat = body.newObject("PartDesign::AdditiveBox", "Cube")
    doc.recompute()
    assert run("measure", a="Cube")["bbox_min"] == pytest.approx([50, 0, 0])
    assert run("measure", a="Body")["bbox_min"] == pytest.approx([50, 0, 0])
    info = run("get_object_details", object="Cube", include_properties=False)
    assert info["bbox_min"] == pytest.approx([50, 0, 0])
    assert info["global_placement"]["position"] == pytest.approx([50, 0, 0])
    assert feat.Shape.BoundBox.XMin == pytest.approx(0)  # FreeCAD keeps feature shapes in Body coordinates


def test_transform_and_copy_part_in_moved_container(App, doc, run):
    part, box = _box_in_part(App, doc)
    out = run("copy_object", object="Box")
    copy = doc.getObject(out["created"]["name"])
    assert _bb(global_shape(copy)) == pytest.approx([90, 20, 5, 100, 30, 15], abs=1e-6)
    out = run("copy_object", object="Box", mode="parametric")
    copy = doc.getObject(out["created"]["name"])
    assert copy.getParentGeoFeatureGroup() == part
    assert _bb(global_shape(copy)) == pytest.approx([90, 20, 5, 100, 30, 15], abs=1e-6)
    out = run("transform_object", object="Box", position=[0, 0, 0])
    assert out["placement"]["position"] == [0.0, 0.0, 0.0]
    assert box.getParentGeoFeatureGroup() == part
    assert global_shape(box).BoundBox.XMin == pytest.approx(-10, abs=1e-6)  # turned 90 deg by the container
    assert global_shape(box).BoundBox.YMin == pytest.approx(0, abs=1e-6)
    assert global_shape(box).BoundBox.ZMin == pytest.approx(0, abs=1e-6)


def test_tools_on_imported_step_assembly(App, doc, run, tmp_path):
    """A STEP assembly imports as parts nested in placed App::Part containers."""
    import Import

    src = App.newDocument("StepSource")
    try:
        top = src.addObject("App::Part", "Top")
        asm = src.addObject("App::Part", "Asm")
        top.addObject(asm)
        asm.Placement = App.Placement(App.Vector(100, 20, 5), App.Rotation(App.Vector(0, 0, 1), 90))
        sub = src.addObject("App::Part", "Sub")
        asm.addObject(sub)
        sub.Placement = App.Placement(App.Vector(0, 50, 0), App.Rotation(App.Vector(1, 0, 0), 90))
        plate = src.addObject("Part::Box", "Plate")
        plate.Length, plate.Width, plate.Height = 40, 30, 10
        sub.addObject(plate)
        src.recompute()
        expected = _bb(global_shape(plate))
        path = str(tmp_path / "asm.step")
        Import.export([top], path)
    finally:
        App.closeDocument(src.Name)
    App.setActiveDocument(doc.Name)

    run("import_file", path=path)
    plates = [o for o in doc.Objects if o.TypeId == "Part::Feature" and o.Shape.Solids]
    assert len(plates) == 1
    plate = plates[0]
    assert plate.getParentGeoFeatureGroup() is not None
    assert _bb(global_shape(plate)) == pytest.approx(expected, abs=1e-4)
    volume = plate.Shape.Volume

    face = _top_face(run, plate.Name)
    cx, cy, cz = face["center"]
    out = run("hole", object=plate.Name, face=face["name"], positions=[[cx, cy, cz]], diameter=5, through_all=True)
    holes = doc.getObject(out["created"]["name"])
    assert out["removed_volume"] > 0
    assert holes.getParentGeoFeatureGroup() == plate.getParentGeoFeatureGroup()
    assert _bb(global_shape(holes)) == pytest.approx(expected, abs=1e-4)

    out = run("fillet", object=holes.Name, edges=["Edge1"], radius=1)
    fil = doc.getObject(out["created"]["name"])
    assert _bb(global_shape(fil)) == pytest.approx(expected, abs=1e-4)
    assert fil.Shape.Volume < holes.Shape.Volume < volume

    # a cutter placed in document coordinates through the middle of the plate
    cyl = doc.addObject("Part::Cylinder", "Cutter")
    cyl.Radius, cyl.Height = 2, 200
    d = face["normal"]
    cyl.Placement = App.Placement(App.Vector(cx, cy + 10, cz - 100), App.Rotation(App.Vector(0, 0, 1), App.Vector(*d)))
    doc.recompute()
    before = fil.Shape.Volume
    out = run("boolean", operation="cut", base=fil.Name, tools=["Cutter"])
    cut = doc.getObject(out["created"]["name"])
    assert before - cut.Shape.Volume == pytest.approx(math.pi * 4 * 30, abs=1e-3)  # the plate stands 30 mm tall
    assert _bb(global_shape(cut)) == pytest.approx(expected, abs=1e-4)


def test_pattern_part_in_moved_container(App, doc, run):
    part, box = _box_in_part(App, doc)
    out = run("pattern", object="Box", kind="linear", direction="x", spacing=20, count=2)
    arr = doc.getObject(out["created"]["name"])
    assert _bb(global_shape(arr)) == pytest.approx([90, 20, 5, 120, 30, 15], abs=1e-6)  # along document x
    out = run("pattern", object="Box", kind="mirror", plane="YZ", center=[80, 0, 0])
    mir = doc.getObject(out["created"]["name"])
    assert _bb(global_shape(mir)) == pytest.approx([60, 20, 5, 70, 30, 15], abs=1e-6)


def test_revolve_sketch_in_moved_container(App, doc, run):
    import Part

    part = _moved_part(App, doc)
    sk = doc.addObject("Sketcher::SketchObject", "Sketch")
    part.addObject(sk)
    sk.Placement = App.Placement(App.Vector(0, 0, 0), App.Rotation(App.Vector(1, 0, 0), 90))  # on the part's XZ plane
    pts = [App.Vector(2, 0, 0), App.Vector(4, 0, 0), App.Vector(4, 6, 0), App.Vector(2, 6, 0)]
    for i in range(4):
        sk.addGeometry(Part.LineSegment(pts[i], pts[(i + 1) % 4]), False)
    doc.recompute()
    out = run("revolve", profile="Sketch", axis="sketch_v")
    rev = doc.getObject(out["created"]["name"])
    assert rev.Shape.Volume == pytest.approx(math.pi * (16 - 4) * 6, abs=1e-3)
    # a tube around the part's z axis, which the container puts at document (100, 20), from z 5 up
    assert _bb(global_shape(rev)) == pytest.approx([96, 16, 5, 104, 24, 11], abs=1e-6)


def test_undo_and_rollback_in_moved_container(App, doc, run, ctx):
    part, box = _box_in_part(App, doc)
    names = sorted(o.Name for o in doc.Objects)
    group = [o.Name for o in part.Group]
    ctx.begin_turn()
    run("fillet", object="Box", edges=["Edge1"], radius=1)
    assert len(part.Group) > len(group)
    assert ctx.undo_turn() == 1
    assert sorted(o.Name for o in doc.Objects) == names
    assert [o.Name for o in part.Group] == group
    # a failing step (radius too large) leaves the container as it was
    res = run.raw("fillet", object="Box", edges=["Edge1"], radius=20)
    assert res.is_error
    assert sorted(o.Name for o in doc.Objects) == names
    assert [o.Name for o in part.Group] == group
    assert box.Visibility
