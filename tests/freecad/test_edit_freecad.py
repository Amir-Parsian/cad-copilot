"""Editing a model in place with a real FreeCAD: properties from text, suppressing and reordering
features, re-attaching sketches, trimming and offsetting sketch geometry."""

import math

import pytest

PLATE = 20 * 10 * 5
HOLE = math.pi * 2 ** 2 * 5


def _rectangle(App, Part, Sketcher, sk, w, h):
    pts = [(0, 0), (w, 0), (w, h), (0, h)]
    for i in range(4):
        a, b = pts[i], pts[(i + 1) % 4]
        sk.addGeometry(Part.LineSegment(App.Vector(a[0], a[1], 0), App.Vector(b[0], b[1], 0)))
    for i in range(4):
        sk.addConstraint(Sketcher.Constraint("Coincident", i, 2, (i + 1) % 4, 1))
    sk.addConstraint(Sketcher.Constraint("Horizontal", 0))
    sk.addConstraint(Sketcher.Constraint("Horizontal", 2))
    sk.addConstraint(Sketcher.Constraint("Vertical", 1))
    sk.addConstraint(Sketcher.Constraint("Vertical", 3))
    sk.addConstraint(Sketcher.Constraint("Coincident", 0, 1, -1, 1))
    width = sk.addConstraint(Sketcher.Constraint("DistanceX", 0, 1, 0, 2, float(w)))
    sk.renameConstraint(width, "width")
    sk.addConstraint(Sketcher.Constraint("DistanceY", 1, 1, 1, 2, float(h)))


@pytest.fixture
def plate(doc, App):
    """Body: Sketch (20 x 10, dimension 'width') -> Pad 5 -> Sketch001 (r 2 circle on the top face)
    -> Pocket through all -> Fillet (r 1 on an outer vertical edge)."""
    import Part
    import Sketcher

    body = doc.addObject("PartDesign::Body", "Body")
    sk = body.newObject("Sketcher::SketchObject", "Sketch")
    sk.AttachmentSupport = (doc.getObject("XY_Plane"), [""])
    sk.MapMode = "FlatFace"
    _rectangle(App, Part, Sketcher, sk, 20, 10)
    pad = body.newObject("PartDesign::Pad", "Pad")
    pad.Profile = sk
    pad.Length = 5
    doc.recompute()
    top = next("Face%d" % (i + 1) for i, f in enumerate(pad.Shape.Faces)
               if abs(f.CenterOfMass.z - 5) < 1e-6 and abs(f.normalAt(0, 0).z - 1) < 1e-6)
    sk2 = body.newObject("Sketcher::SketchObject", "Sketch001")
    sk2.AttachmentSupport = (pad, [top])
    sk2.MapMode = "FlatFace"
    sk2.addGeometry(Part.Circle(App.Vector(10, 5, 0), App.Vector(0, 0, 1), 2))
    pocket = body.newObject("PartDesign::Pocket", "Pocket")
    pocket.Profile = sk2
    pocket.Type = "ThroughAll"
    doc.recompute()
    edge = next("Edge%d" % (i + 1) for i, e in enumerate(pocket.Shape.Edges)
                if abs(e.Vertexes[0].X - 20) < 1e-6 and abs(e.Vertexes[0].Y) < 1e-6
                and abs(e.Vertexes[0].X - e.Vertexes[-1].X) < 1e-6 and abs(e.Vertexes[0].Y - e.Vertexes[-1].Y) < 1e-6)
    fillet = body.newObject("PartDesign::Fillet", "Fillet")
    fillet.Base = (pocket, [edge])
    fillet.Radius = 1
    doc.recompute()
    doc.UndoMode = 1
    assert not [o.Name for o in doc.Objects if "Invalid" in o.State]
    return body


def vol(body):
    return body.Shape.Volume


_KEEPS = {}


@pytest.fixture
def keeps_dressups(App):
    """Whether this FreeCAD keeps a fillet's edge when the feature under it changes shape (topological
    naming). FreeCAD 1.0 loses it: the fillet turns invalid, which set_property reports and rolls back."""
    if "v" not in _KEEPS:
        import Part
        import Sketcher

        active = App.ActiveDocument
        doc = App.newDocument("KeepsDressups")
        try:
            body = doc.addObject("PartDesign::Body", "Body")
            sk = body.newObject("Sketcher::SketchObject", "Sketch")
            sk.AttachmentSupport = (doc.getObject("XY_Plane"), [""])
            sk.MapMode = "FlatFace"
            _rectangle(App, Part, Sketcher, sk, 20, 10)
            pad = body.newObject("PartDesign::Pad", "Pad")
            pad.Profile = sk
            pad.Length = 5
            doc.recompute()
            edge = next("Edge%d" % (i + 1) for i, e in enumerate(pad.Shape.Edges)
                        if abs(e.Vertexes[0].X - e.Vertexes[-1].X) < 1e-6 and abs(e.Vertexes[0].Y - e.Vertexes[-1].Y) < 1e-6)
            fillet = body.newObject("PartDesign::Fillet", "Fillet")
            fillet.Base = (pad, [edge])
            fillet.Radius = 1
            doc.recompute()
            pad.Length = 8
            doc.recompute()
            _KEEPS["v"] = "Invalid" not in fillet.State
        finally:
            App.closeDocument(doc.Name)
            if active is not None:
                App.setActiveDocument(active.Name)
    return _KEEPS["v"]


def without_fillet(doc, keeps):
    """Suppress the plate's fillet on a FreeCAD that cannot keep it through the shape changes a test makes;
    the material it removes along an edge of height ``h``."""
    if not keeps:
        doc.getObject("Fillet").Suppressed = True
        doc.recompute()
    return lambda h: (1 - math.pi / 4) * h if keeps else 0.0


FILLET = (1 - math.pi / 4) * 5  # the material a 1 mm fillet removes along a 5 mm edge


# ----------------------------------------------------------------------
# set_property
# ----------------------------------------------------------------------

def test_set_property_with_units_and_undo(plate, run, doc, keeps_dressups):
    assert abs(vol(plate) - (PLATE - HOLE - FILLET)) < 1e-3
    if not keeps_dressups:  # FreeCAD 1.0: the fillet loses its edge; the change is refused and undone
        res = run.raw("set_property", object="Pad", property="Length", value="0.5 in")
        assert res.is_error and "Fillet" in res.text and "rolled back" in res.text, res.text
        assert abs(doc.getObject("Pad").Length.Value - 5) < 1e-9
        assert not [o.Name for o in doc.Objects if "Invalid" in o.State]
    fillet = without_fillet(doc, keeps_dressups)
    res = run("set_property", object="Pad", property="Length", value="0.5 in")
    assert res["value"] == "12.7 mm"
    assert abs(vol(plate) - (20 * 10 * 12.7 - math.pi * 4 * 12.7 - fillet(12.7))) < 1e-3
    assert doc.UndoNames[0] == "Copilot: set_property"
    doc.undo()
    doc.recompute()
    assert abs(doc.getObject("Pad").Length.Value - 5) < 1e-9

    run("set_property", object="Pocket", property="Reversed", value="yes")
    assert doc.getObject("Pocket").Reversed is True
    if "SideType" in doc.getObject("Pad").PropertiesList:
        run("set_property", object="Pad", property="SideType", value="symmetric")
        assert doc.getObject("Pad").SideType == "Symmetric"
    else:  # FreeCAD 1.0: a yes/no instead of the Side Type choice
        run("set_property", object="Pad", property="Midplane", value="yes")
        assert doc.getObject("Pad").Midplane is True
    run("set_property", object="Fillet", property="Radius", value="1.5")
    assert abs(doc.getObject("Fillet").Radius.Value - 1.5) < 1e-9
    cyl = doc.addObject("Part::Cylinder", "Cylinder")
    run("set_property", object="Cylinder", property="Angle", value="1.5 rad")
    assert abs(cyl.Angle.Value - math.degrees(1.5)) < 1e-9


def test_set_property_refuses_bad_values_and_read_only(plate, run, doc):
    def err(**a):
        res = run.raw("set_property", **a)
        assert res.is_error, res.text
        return res.text

    assert "an angle, but this property is a length" in err(object="Pad", property="Length", value="30 deg")
    assert "cannot be negative" in err(object="Pad", property="Length", value="-3")
    assert "must be one of" in err(object="Pad", property="Type", value="Sideways")
    assert "read-only" in err(object="Pad", property="Length2", value="3")  # one-sided pad
    assert "follows its Body" in err(object="Pad", property="Placement", value="(0, 0, 5)")
    assert "Attachment Offset" in err(object="Sketch", property="Placement", value="(0, 0, 5)")
    assert "no property 'Lenght'" in err(object="Pad", property="Lenght", value="3")
    # a radius too large for the part: FreeCAD fails, the change is rolled back
    assert "rolled back" in err(object="Fillet", property="Radius", value="50")
    assert abs(doc.getObject("Fillet").Radius.Value - 1) < 1e-9
    assert not [o.Name for o in doc.Objects if "Invalid" in o.State]


def test_set_property_paths_expressions_and_labels(plate, run, doc, App, keeps_dressups):
    without_fillet(doc, keeps_dressups)  # the sketch dimensions below change the plate's shape
    box = doc.addObject("Part::Box", "Box")
    doc.recompute()
    run("set_property", object="Box", property="Placement", value="(10, 0, 5) mm, 30° about +Z")
    pl = box.Placement
    assert [round(c, 6) for c in pl.Base] == [10, 0, 5] and abs(math.degrees(pl.Rotation.Angle) - 30) < 1e-9
    run("set_property", object="Box", property="Placement.Base.z", value="1 cm")
    assert abs(box.Placement.Base.z - 10) < 1e-9 and abs(box.Placement.Base.x - 10) < 1e-9
    run("set_property", object="Box", property="Placement.Rotation.Angle", value="45")
    assert abs(math.degrees(box.Placement.Rotation.Angle) - 45) < 1e-9

    # an expression, then a plain value that replaces it
    sheet = doc.addObject("Spreadsheet::Sheet", "Params")
    sheet.set("A1", "=7 mm")
    sheet.setAlias("A1", "thickness")
    doc.recompute()
    res = run("set_property", object="Box", property="Height", value="=Params.thickness * 2")
    assert res["expression"] == "Params.thickness * 2" and abs(box.Height.Value - 14) < 1e-9
    res = run("set_property", object="Box", property="Height", value="3 mm")
    assert res.get("cleared_expressions") == ["Height"] and abs(box.Height.Value - 3) < 1e-9
    assert not [e for e in box.ExpressionEngine if e[0].lstrip(".") == "Height"]
    bad = run.raw("set_property", object="Box", property="Height", value="=Nowhere.x +")
    assert bad.is_error

    # sketch dimensions by name and by index; reference dimensions are read-only
    res = run("set_property", object="Sketch", property="Constraints.width", value="25 mm")
    assert res["value"] == "25 mm" and abs(plate.Shape.BoundBox.XLength - 25) < 1e-6
    res = run("set_property", object="Sketch", property="Constraints[10]", value="1.2 cm")
    assert abs(plate.Shape.BoundBox.YLength - 12) < 1e-6
    sk = doc.getObject("Sketch")
    sk.setDriving(10, False)
    doc.recompute()
    assert "reference dimension" in run.raw("set_property", object="Sketch", property="Constraints[10]", value="9").text
    assert "has no value" in run.raw("set_property", object="Sketch", property="Constraints[0]", value="9").text

    # rename
    res = run("set_property", object="Pad", property="Label", value="Base plate")
    assert res["value"] == "Base plate" and doc.getObject("Pad").Label == "Base plate"
    assert "cannot be empty" in run.raw("set_property", object="Pad", property="Label", value="  ").text
    # the copilot's older forms still work
    run("set_property", object="Box", property="Placement",
        value='{"position": [1, 2, 3], "rotation_axis": [0, 0, 1], "rotation_angle": 0}')
    assert [round(c, 6) for c in box.Placement.Base] == [1, 2, 3]
    run("set_property", object="Box", property="Length", value="25")
    assert abs(box.Length.Value - 25) < 1e-9


# ----------------------------------------------------------------------
# suppress, reorder, tip
# ----------------------------------------------------------------------

def test_suppress_and_unsuppress(plate, run, doc):
    res = run("suppress_feature", features=["Pocket"])
    assert res["features"][0]["suppressed"] is True and res["changed"] == ["Pocket"]
    assert abs(vol(plate) - (PLATE - FILLET)) < 1e-3
    assert doc.UndoNames[0] == "Copilot: suppress_feature"
    run("suppress_feature", features=["Pocket"], suppress=False)
    assert abs(vol(plate) - (PLATE - HOLE - FILLET)) < 1e-3
    # the Suppressed property is also an ordinary property
    run("set_property", object="Fillet", property="Suppressed", value="Yes")
    assert abs(vol(plate) - (PLATE - HOLE)) < 1e-3

    for name, words in (("Sketch", "is a sketch"), ("Body", "only PartDesign features")):
        res = run.raw("suppress_feature", features=[name])
        assert res.is_error and words in res.text, res.text
    doc.addObject("Part::Box", "Box")
    res = run.raw("suppress_feature", features=["Box"])
    assert res.is_error and "Hide it, or delete it" in res.text


def test_reorder_features(plate, run, doc):
    order = lambda: [o.Name for o in plate.Group]  # noqa: E731
    assert order() == ["Sketch", "Pad", "Sketch001", "Pocket", "Fillet"]
    # the pocket after the fillet: its sketch goes with it, the fillet follows the pad
    res = run("reorder_feature", feature="Pocket", after="Fillet")
    assert order() == ["Sketch", "Pad", "Fillet", "Sketch001", "Pocket"], res
    assert res["moved"] == ["Sketch001", "Pocket"] and res["tip"] == "Pocket"
    assert res.get("relinked_dressups", ["Fillet"]) == ["Fillet"]  # (FreeCAD 26 relinks it itself)
    assert doc.getObject("Fillet").Base[0].Name == "Pad"
    assert abs(vol(plate) - (PLATE - HOLE - FILLET)) < 1e-3
    assert doc.UndoNames[0] == "Copilot: reorder_feature"
    doc.undo()
    doc.recompute()
    assert order() == ["Sketch", "Pad", "Sketch001", "Pocket", "Fillet"]
    assert abs(vol(plate) - (PLATE - HOLE - FILLET)) < 1e-3 and plate.Tip.Name == "Fillet"

    # a feature cannot come before what it is built on
    res = run.raw("reorder_feature", feature="Pocket", before="Pad")
    assert res.is_error and "Sketch001 uses Pad, which would come after it" in res.text, res.text
    res = run.raw("reorder_feature", feature="Pocket", before="Pad", with_inputs=False)
    assert res.is_error and "Pocket uses Sketch001" in res.text, res.text
    assert order() == ["Sketch", "Pad", "Sketch001", "Pocket", "Fillet"]
    assert "give either" in run.raw("reorder_feature", feature="Pocket").text
    assert "not in a PartDesign Body" in run.raw("reorder_feature", feature=doc.addObject("Part::Box", "Box").Name,
                                                 before="Pad").text

    # set the tip: later features are rolled back, and come back with the tip
    res = run("set_tip", feature="Pad")
    assert res["rolled_back"] == ["Pocket", "Fillet"] and abs(vol(plate) - PLATE) < 1e-3
    assert "not a solid feature" in run.raw("set_tip", feature="Sketch").text
    run("set_tip", feature="Fillet")
    assert abs(vol(plate) - (PLATE - HOLE - FILLET)) < 1e-3
    # moving with make_tip
    res = run("reorder_feature", feature="Fillet", before="Pocket", make_tip=True)
    assert res["tip"] == "Fillet" and order() == ["Sketch", "Pad", "Sketch001", "Fillet", "Pocket"]
    assert abs(vol(plate) - (PLATE - FILLET)) < 1e-3  # the pocket comes after the tip


def test_reattach_sketch(plate, run, doc, App):
    pad = doc.getObject("Pad")
    side = next("Face%d" % (i + 1) for i, f in enumerate(pad.Shape.Faces)
                if abs(f.CenterOfMass.x - 20) < 1e-6)
    # the circle (at 10, 5 in sketch coordinates) moves to the middle of the side face: a 20 mm long hole
    res = run("reattach_sketch", sketch="Sketch001", support="Pad", face=side, offset=[-5, -2.5, 0])
    assert res["support"] == "Pad." + side and res["map_mode"] == "FlatFace"
    assert [round(c, 6) for c in res["normal"]] == [1, 0, 0]
    assert abs(vol(plate) - (PLATE - math.pi * 4 * 20 - FILLET)) < 1e-3
    doc.undo()
    doc.recompute()
    # origin planes, offsets and map modes
    res = run("reattach_sketch", sketch="Sketch001", support="XY", offset=[0, 0, 5])
    assert abs(res["placement"]["position"][2] - 5) < 1e-6
    assert abs(vol(plate) - (PLATE - HOLE - FILLET)) < 1e-3

    def err(**a):
        r = run.raw("reattach_sketch", sketch="Sketch001", **a)
        assert r.is_error, r.text
        return r.text

    assert "has no Face99 (it has" in err(support="Pad", face="Face99")
    curved = next("Face%d" % (i + 1) for i, f in enumerate(doc.getObject("Pocket").Shape.Faces)
                  if type(f.Surface).__name__ == "Cylinder")
    assert "is not flat" in err(support="Pocket", face=curved)
    assert "is built from Sketch001" in err(support="Pocket", face="Face1")
    assert "Pad is built from Sketch" in run.raw("reattach_sketch", sketch="Sketch", support="Pad", face=side).text
    early = doc.addObject("Sketcher::SketchObject", "Early")
    plate.insertObject(early, doc.getObject("Pad"), False)  # before the Pad
    assert "Pad comes after Early" in run.raw("reattach_sketch", sketch="Early", support="Pad", face=side).text
    assert "no object named 'Nothing'" in err(support="Nothing", face="Face1")
    assert doc.getObject("Sketch001").MapMode == "FlatFace"
    # detach where it is
    res = run("reattach_sketch", sketch="Sketch001", map_mode="Deactivated")
    assert doc.getObject("Sketch001").MapMode == "Deactivated"


# ----------------------------------------------------------------------
# sketch geometry: trim, split, offset
# ----------------------------------------------------------------------

def _free_sketch(doc, App):
    import Part
    import Sketcher

    sk = doc.addObject("Sketcher::SketchObject", "Free")
    _rectangle(App, Part, Sketcher, sk, 20, 10)
    doc.recompute()
    return sk


def test_trim_and_split(doc, run, App):
    import Part

    sk = _free_sketch(doc, App)
    # a line across the rectangle: trimming its middle leaves the two ends outside
    cross = sk.addGeometry(Part.LineSegment(App.Vector(-5, 5, 0), App.Vector(25, 5, 0)))
    doc.recompute()
    res = run("trim_sketch", sketch="Free", point=[10, 5], geometry=cross)
    assert res["geometry_count"] == [5, 6], res
    lengths = sorted(round(sk.Geometry[i].toShape().Length, 6) for i in (4, 5))
    assert lengths == [5, 5]
    assert doc.UndoNames[0] == "Copilot: trim_sketch"
    # the nearest curve when no index is given; the rectangle's constraints stay solvable
    res = run("trim_sketch", sketch="Free", point=[-3, 5])
    assert res["geometry_count"] == [6, 5]
    # split the bottom edge at x = 5
    res = run("trim_sketch", sketch="Free", point=[5, 0], geometry=0, mode="split")
    assert res["geometry_count"] == [5, 6]
    assert sorted(round(g.toShape().Length, 6) for g in sk.Geometry if abs(g.StartPoint.y) < 1e-9
                  and abs(g.EndPoint.y) < 1e-9) == [5, 15]
    assert sk.solve() == 0
    bad = run.raw("trim_sketch", sketch="Free", point=[10, 30], geometry=0)
    assert bad.is_error and "give a point on the curve" in bad.text
    assert "no geometry 99" in run.raw("trim_sketch", sketch="Free", point=[0, 0], geometry=99).text
    assert "not a sketch" in run.raw("trim_sketch", sketch=doc.addObject("Part::Box", "Box").Name, point=[0, 0]).text


def test_offset_outline(doc, run, App):
    sk = _free_sketch(doc, App)
    res = run("offset_sketch", sketch="Free", distance=2)  # rounded corners
    assert len(res["added_geometry"]) == 8 and res["join_constraints"] == 8, res
    assert sk.solve() == 0
    wires = sorted(sk.Shape.Wires, key=lambda w: w.Length)
    assert len(wires) == 2 and all(w.isClosed() for w in wires)
    bb = wires[1].BoundBox
    assert abs(bb.XLength - 24) < 1e-6 and abs(bb.YLength - 14) < 1e-6
    assert abs(Part_face_area(wires[1]) - (24 * 14 - (4 - math.pi) * 4)) < 1e-3
    doc.undo()
    doc.recompute()
    assert len(sk.Geometry) == 4

    res = run("offset_sketch", sketch="Free", distance=1, direction="inward", join="intersection", keep_original=False)
    assert res["deleted_geometry"] == [0, 1, 2, 3] and len(sk.Geometry) == 4
    bb = sk.Shape.BoundBox
    assert abs(bb.XLength - 18) < 1e-6 and abs(bb.YLength - 8) < 1e-6 and abs(bb.XMin - 1) < 1e-6
    assert sk.solve() == 0

    # an open path goes to one side
    import Part

    path = doc.addObject("Sketcher::SketchObject", "Path")
    path.addGeometry(Part.LineSegment(App.Vector(0, 0, 0), App.Vector(10, 0, 0)))
    doc.recompute()
    assert "open path" in run.raw("offset_sketch", sketch="Path", distance=1).text
    run("offset_sketch", sketch="Path", distance=1, direction="left")
    ys = sorted(round(g.StartPoint.y, 6) for g in path.Geometry)
    assert len(path.Geometry) == 2 and ys[0] == 0 and abs(abs(ys[1]) - 1) < 1e-6
    corner = doc.addObject("Sketcher::SketchObject", "Corner")
    corner.addGeometry(Part.LineSegment(App.Vector(0, 0, 0), App.Vector(10, 0, 0)))
    corner.addGeometry(Part.LineSegment(App.Vector(10, 0, 0), App.Vector(10, 10, 0)))
    doc.recompute()
    run("offset_sketch", sketch="Corner", distance=1, direction="left", join="intersection")
    new = corner.Shape.Wires
    inner = [w for w in new if abs(w.BoundBox.XMax - 9) < 1e-6]
    assert inner and abs(inner[0].BoundBox.YMin - 1) < 1e-6  # inside the turn, on the left
    too_far = run.raw("offset_sketch", sketch="Free", distance=50, direction="inward")
    assert too_far.is_error


def Part_face_area(wire):
    import Part

    return Part.Face(wire).Area


# ----------------------------------------------------------------------
# the web app: the Properties panel's edits and the feature commands
# ----------------------------------------------------------------------

def test_web_edits_are_commands(tmp_path, App):
    import Part
    import Sketcher

    from test_web_freecad import Scripted, chat  # noqa: F401 (the web fixture's helpers)

    from cad_copilot.config import Profile, Settings
    from cad_copilot.web.service import FreeCADBackend, FreeCADWorker, ProjectService
    from cad_copilot.web.store import ProjectStore, StoreError

    # a plate with a hole, saved to upload
    doc = App.newDocument("Upload")
    body = doc.addObject("PartDesign::Body", "Body")
    sk = body.newObject("Sketcher::SketchObject", "Sketch")
    sk.AttachmentSupport = (doc.getObject("XY_Plane"), [""])
    sk.MapMode = "FlatFace"
    _rectangle(App, Part, Sketcher, sk, 20, 10)
    pad = body.newObject("PartDesign::Pad", "Pad")
    pad.Profile, pad.Length = sk, 5
    doc.recompute()
    path = str(tmp_path / "plate.FCStd")
    doc.saveAs(path)
    App.closeDocument(doc.Name)

    worker = FreeCADWorker()
    worker.bind()
    settings = Settings(profiles=[Profile.from_preset("ollama")])
    settings.active_profile = settings.profiles[0].id
    provider = Scripted()
    svc = ProjectService(ProjectStore(str(tmp_path / "projects")), FreeCADBackend(), worker,
                         settings_loader=lambda: settings, provider_factory=lambda profile: provider)
    pid = svc.create_project("Plate")["id"]
    try:
        import os

        with open(path, "rb") as fh:
            svc.upload(pid, "plate.FCStd", fh, os.path.getsize(path))
        props = svc.properties(pid, "Pad")
        rows = {r["name"]: r for s in props["sections"] for r in s["rows"]}
        assert rows["Length"]["prop"] == "Length" and rows["Length"]["edit"] == {"kind": "length", "value": "5 mm"}
        assert rows["Reversed"]["edit"]["kind"] == "bool"
        if "Side Type" in rows:
            assert "Symmetric" in rows["Side Type"]["edit"]["options"]
        else:  # FreeCAD 1.0
            assert rows["Midplane"]["edit"]["kind"] == "bool"
        assert "edit" not in rows["Length2"] and "edit" not in rows["Profile"]  # read-only, a link
        assert props["rename"] is True and props["feature"] == {"suppressed": False, "body": "Body", "tip": True}
        dims = {r["name"]: r for s in svc.properties(pid, "Sketch")["sections"] if s["id"] == "dimensions"
                for r in s["rows"]}
        assert dims["width"]["prop"] == "Constraints.width" and dims["width"]["edit"]["value"] == "20 mm"
        assert dims["Constraint11"]["prop"] == "Constraints[10]"

        res = svc.run_command(pid, "set_property", {"object": "Pad", "property": "Length", "value": "0.5 in"})
        assert res["changed"] and res["result"]["value"] == "12.7 mm"
        svc.run_command(pid, "set_property", {"object": "Sketch", "property": "Constraints.width", "value": "3 cm"})
        size = svc.properties(pid, "Pad")["sections"][0]["rows"][0]["value"]
        assert size == "30 × 10 × 12.7 mm", size
        # refused: read-only, wrong unit, unknown property (422, nothing changes)
        for args, words in ((("Length2", "3"), "read-only"), (("Length", "30 deg"), "is an angle"),
                            (("Lenght", "3"), "has no property")):
            with pytest.raises(StoreError) as exc:
                svc.run_command(pid, "set_property", {"object": "Pad", "property": args[0], "value": args[1]})
            assert exc.value.status == 422 and words in str(exc.value)
        # Undo turn takes back the last edit only
        assert svc.undo_turn(pid) == 1
        assert svc.properties(pid, "Pad")["sections"][0]["rows"][0]["value"] == "20 × 10 × 12.7 mm"
        with pytest.raises(StoreError) as exc:  # the only feature
            svc.run_command(pid, "suppress_feature", {"features": ["Pad"]})
        assert exc.value.status == 422 and "without a solid" in str(exc.value)
        svc.run_command(pid, "set_property", {"object": "Pad", "property": "Label", "value": "Base"})
        tree = svc.tree(pid)
        pad_node = next(n for n in tree["objects"][0]["children"] if n["name"] == "Pad")
        assert pad_node["label"] == "Base" and tree["objects"][0]["tip"] == "Pad"
        assert tree["objects"][0]["features"] == ["Sketch", "Pad"]
        # the copilot hears of the edits in its next turn
        provider.script = ["Noted."]
        chat(svc, worker, pid, "what changed?")
        text = provider.requests[-1][-1].content[0].text
        assert "set_property(object=Pad, property=Length, value=0.5 in)" in text
        assert "set_property(object=Pad, property=Label, value=Base)" in text
        assert "Constraints.width" not in text  # undone before the copilot heard of it
    finally:
        for rt in svc._runtimes.values():
            if rt.doc_name in App.listDocuments():
                App.closeDocument(rt.doc_name)
