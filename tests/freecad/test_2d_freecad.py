"""2D drawings with a real FreeCAD (headless): DXF and SVG into sketches, and export_2d out to DXF and SVG."""

import math
import os

import pytest

from cad_copilot.drawing2d import read_drawing
from cad_copilot.drawing2d.dxf import write_dxf
from cad_copilot.drawing2d.geometry import Line

PI = math.pi
FIXTURES = os.path.join(os.path.dirname(__file__), "fixtures")
# plate.dxf: 80 x 50 mm, R5 corners, four 6 mm holes, a 20 mm slot 8 mm wide
PLATE_AREA = 80 * 50 - (4 - PI) * 25 - 4 * PI * 9 - (20 * 8 + PI * 16)
# bracket_inch.dxf: 3 x 2 in, one R0.5 in corner, three 1/4 in holes
BRACKET_AREA = (6 - (0.25 - PI * 0.25 / 4) - 3 * PI * 0.125 ** 2) * 25.4 ** 2
# outline.svg: 50 x 30 mm, R4 corners, two 5 mm holes
OUTLINE_AREA = 50 * 30 - (4 - PI) * 16 - 2 * PI * 2.5 ** 2


def approx(x, rel=1e-6, abs=1e-6):
    return pytest.approx(x, rel=rel, abs=abs)


def fixture(name):
    return os.path.join(FIXTURES, name)


def dxf_tags(path):
    """A minimal standard-library DXF reader: (group code, value) pairs."""
    with open(path, encoding="cp1252") as fh:
        lines = fh.read().splitlines()
    return [(int(lines[i]), lines[i + 1].strip()) for i in range(0, len(lines) - 1, 2)]


def dxf_entities(path):
    tags = dxf_tags(path)
    out, cur = {}, None
    for code, value in tags[tags.index((2, "ENTITIES")) + 1:]:
        if code == 0:
            if value == "ENDSEC":
                break
            cur = {}
            out.setdefault(value, []).append(cur)
        else:
            cur[code] = value
    return out


def dxf_header(path, name):
    tags = dxf_tags(path)
    return tags[tags.index((9, name)) + 1][1]


# ----------------------------------------------------------------------
# import
# ----------------------------------------------------------------------

def test_dxf_plate_becomes_a_closed_sketch_that_pads(run, doc):
    out = run("import_file", path=fixture("plate.dxf"))
    sk = out["objects"][0]
    assert sk["type"] == "Sketcher::SketchObject" and sk["label"] == "plate"
    assert sk["closed_wires"] == 6 and sk["open_wires"] == 0
    assert out["contours"] == {"closed": 6, "open": 0} and out["size"] == [80, 50] and out["bbox_min"] == [0, 0]
    assert out["unit"] == "mm ($INSUNITS = 4)" and out["curves"] == {"lines": 6, "arcs": 6, "circles": 4}
    assert out["layers"] == {"CUT": 12, "HOLES": 4, "CONSTRUCTION": 1}
    assert out["skipped"] == {"text (TEXT)": 1, "POINT": 1}
    assert "CONSTRUCTION" in out["notes"][0] and "warnings" not in out
    sketch = doc.getObject(sk["name"])
    assert len(sketch.Constraints) == 12  # the joints of the outline (8) and the slot (4)
    assert all(c.Type == "Coincident" for c in sketch.Constraints)
    pad = run("extrude", profile=sk["name"], length=3)["created"]
    assert pad["volume"] == approx(3 * PLATE_AREA) and pad["size"] == [80, 50, 3]


def test_dxf_into_a_body_pads_with_partdesign(run, doc):
    body = run("create_body", label="Plate")["created"]["name"]
    out = run("import_file", path=fixture("plate.dxf"), body=body, layers=["cut", "HOLES"], label="Outline")
    sk = out["objects"][0]
    assert sk["body"] == body and sk["label"] == "Outline" and out["layers_imported"] == ["CUT", "HOLES"]
    pad = run("extrude", profile=sk["name"], length=3)["created"]
    assert pad["type"] == "PartDesign::Pad" and pad["volume"] == approx(3 * PLATE_AREA)


def test_inch_dxf_with_blocks_and_a_mirrored_arc(run, doc):
    out = run("import_file", path=fixture("bracket_inch.dxf"), plane="XZ")
    assert out["unit"] == "inch ($INSUNITS = 1)" and out["mm_per_drawing_unit"] == 25.4
    assert out["size"] == [76.2, 50.8] and out["contours"] == {"closed": 4, "open": 0}
    assert out["curves"] == {"lines": 4, "arcs": 1, "circles": 3}
    bb = doc.getObject(out["objects"][0]["name"]).Shape.BoundBox
    assert (bb.XLength, bb.YLength, bb.ZLength) == (approx(76.2), approx(0), approx(50.8))
    ext = run("extrude", profile=out["objects"][0]["name"], length=2)["created"]
    assert ext["volume"] == approx(2 * BRACKET_AREA)


def test_layers_scale_and_shapes(run, doc, tmp_path):
    holes = run("import_file", path=fixture("plate.dxf"), layers=["HOLES"], scale=2, as_sketch=False, label="Holes")
    assert holes["created_as"] == "shape" and holes["curves"] == {"circles": 4}
    assert holes["size"] == [132, 72] and holes["unit"].startswith("2 mm per drawing unit")
    obj = doc.getObject(holes["objects"][0]["name"])
    assert obj.TypeId == "Part::Feature" and len(obj.Shape.Wires) == 4 and obj.Label == "Holes"
    ext = run("extrude", profile=obj.Name, length=1)["created"]
    assert ext["volume"] == approx(4 * PI * 36)

    res = run.raw("import_file", path=fixture("plate.dxf"), layers=["NOPE"])
    assert res.is_error and "CUT (12)" in res.text
    res = run.raw("import_file", path=fixture("plate.dxf"), as_sketch=False, body="Whatever")
    assert res.is_error and "only applies to sketches" in res.text
    import Part

    step = str(tmp_path / "box.step")
    Part.makeBox(1, 1, 1).exportStep(step)
    res = run.raw("import_file", path=step, layers=["CUT"])
    assert res.is_error and "only apply to 2D drawings" in res.text
    bad = tmp_path / "bad.dxf"
    bad.write_text("hello\nworld\n")
    res = run.raw("import_file", path=str(bad))
    assert res.is_error and "could not read bad.dxf" in res.text
    empty = tmp_path / "words.dxf"
    empty.write_text("0\nSECTION\n2\nENTITIES\n0\nTEXT\n8\n0\n1\nhi\n0\nENDSEC\n0\nEOF\n")
    res = run.raw("import_file", path=str(empty))
    assert res.is_error and "no lines or curves" in res.text and "text (TEXT)" in res.text


def test_open_contours_are_reported_with_their_gaps(run, doc, tmp_path):
    path = tmp_path / "gaps.dxf"
    path.write_text(write_dxf([
        # closes: the last line ends 0.005 mm from the start
        Line((0, 0), (20, 0)), Line((20, 0), (20, 10)), Line((20, 10), (0, 10)), Line((0, 10), (0.003, 0.004)),
        # stays open: a 0.2 mm gap
        Line((30, 0), (50, 0)), Line((50, 0), (50, 10)), Line((50, 10), (30, 10)), Line((30, 10), (30, 0.2)),
    ]))
    out = run("import_file", path=str(path))
    name = out["objects"][0]["name"]
    assert out["contours"] == {"closed": 1, "open": 1} and out["objects"][0]["open_wires"] == 1
    assert len(out["gaps"]) == 1 and out["gaps"][0]["size"] == approx(0.2)
    assert sorted([out["gaps"][0]["from"], out["gaps"][0]["to"]]) == [[30, 0], [30, 0.2]]
    assert "open contour" in out["warnings"][0] and "edit_sketch" in out["warnings"][0]
    fixed = run("edit_sketch", sketch=name, add_geometry=[{"type": "line", "start": [30, 0.2], "end": [30, 0]}])
    assert fixed["closed_wires"] == 2 and fixed["open_wires"] == 0
    assert run("extrude", profile=name, length=1)["created"]["volume"] == approx(400)


def test_svg_from_inkscape(run, doc):
    out = run("import_file", path=fixture("outline.svg"))
    assert out["format"] == "SVG" and out["layers"] == {"Cut": 10} and out["skipped"] == {"text": 1}
    assert out["unit"].startswith("1 mm per user unit") and out["bbox_min"] == [5, 5] and out["size"] == [50, 30]
    assert out["contours"] == {"closed": 3, "open": 0} and out["curves"] == {"lines": 4, "arcs": 4, "circles": 2}
    ext = run("extrude", profile=out["objects"][0]["name"], length=4)["created"]
    assert ext["volume"] == approx(4 * OUTLINE_AREA)


# ----------------------------------------------------------------------
# export
# ----------------------------------------------------------------------

def test_top_face_as_dxf_for_laser_cutting(run, doc, tmp_path):
    sk = run("import_file", path=fixture("plate.dxf"))["objects"][0]["name"]
    pad = run("extrude", profile=sk, length=3, label="Plate")["created"]["name"]
    top = run("get_topology", object=pad, kind="faces", at="max_z")["elements"][0]["name"]
    path = str(tmp_path / "laser" / "plate-top.dxf")
    out = run("export_2d", path=path, source="Plate:" + top)
    assert out["mode"] == "face" and out["entities"] == {"LINE": 6, "ARC": 6, "CIRCLE": 4}
    assert out["circles"] == [{"diameter": 6, "count": 4}] and out["size"] == [80, 50]
    assert out["contours"] == {"closed": 6, "open": 0} and out["layers"] == ["CUT"]
    assert out["view"] == {"x_axis": [1, 0, 0], "y_axis": [0, 1, 0], "toward_viewer": [0, 0, 1]}

    # checked with a minimal standard-library reader
    assert dxf_header(path, "$ACADVER") == "AC1009" and dxf_header(path, "$INSUNITS") == "4"
    ents = dxf_entities(path)
    assert sorted(ents) == ["ARC", "CIRCLE", "LINE"]
    assert sorted((float(c[10]), float(c[20]), float(c[40])) for c in ents["CIRCLE"]) == [
        (10, 10, 3), (10, 40, 3), (70, 10, 3), (70, 40, 3)]
    assert all(e[8] == "CUT" for group in ents.values() for e in group)
    assert sorted(float(a[40]) for a in ents["ARC"]) == [4, 4, 5, 5, 5, 5]

    # and it reads back as the drawing it came from
    back = read_drawing(path)
    assert back.layers == {"CUT": 16} and back.unit_from_file
    again = run("import_file", path=path)
    assert again["contours"] == {"closed": 6, "open": 0} and again["size"] == [80, 50]
    res = run.raw("export_2d", path=path, source="Plate:" + top)
    assert res.is_error and "overwrite" in res.text
    assert not run.raw("export_2d", path=path, source="Plate:" + top, overwrite=True).is_error


def test_svg_round_trip_keeps_lines_and_arcs_within_0_01_mm(run, doc, tmp_path):
    import Part

    run("create_primitive", kind="box", length=60, width=40, height=5, label="Blank")
    vertical = [e["name"] for e in run("get_topology", object="Blank", kind="edges", aligned="z")["elements"]]
    run("fillet", object="Blank", edges=vertical, radius=6, label="Rounded")
    run("create_primitive", kind="cylinder", radius=4, height=5, position=[15, 20, 0], label="Hole")
    run("create_primitive", kind="box", length=20, width=8, height=5, position=[30, 16, 0], label="Window")
    run("boolean", operation="cut", base="Rounded", tools=["Hole", "Window"], label="Part")
    part = doc.getObjectsByLabel("Part")[0]
    top = run("get_topology", object="Part", kind="faces", at="max_z")["elements"][0]["name"]
    path = str(tmp_path / "part.svg")
    out = run("export_2d", path=path, source="Part:" + top)
    assert out["entities"] == {"lines": 8, "arcs": 4, "circles": 1} and out["size"] == [60, 40]
    assert '<circle cx="15" cy="-20" r="4"/>' in open(path).read()

    back = run("import_file", path=path)
    assert back["unit"].startswith("1 mm per user unit") and back["curves"] == {"lines": 8, "arcs": 4, "circles": 1}
    imported = doc.getObject(back["objects"][0]["name"]).Shape
    face = part.Shape.getElement(top).copy()
    face.translate(App_vector(0, 0, -5))
    for a, b in ((imported, face), (face, imported)):
        worst = max(b.distToShape(Part.Vertex(p))[0] for e in a.Edges for p in e.discretize(Number=25))
        assert worst < 0.01


def App_vector(x, y, z):
    import FreeCAD

    return FreeCAD.Vector(x, y, z)


def test_section_and_projection(run, doc, tmp_path):
    run("create_primitive", kind="box", length=40, width=30, height=10, label="Block")
    run("create_primitive", kind="cylinder", radius=3, height=10, position=[10, 10, 0], label="Bore")
    run("boolean", operation="cut", base="Block", tools=["Bore"], label="Drilled")

    sec = run("export_2d", path=str(tmp_path / "section.dxf"), source="Drilled", mode="section",
              origin=[0, 10, 0], normal=[0, -1, 0])
    assert sec["contours"] == {"closed": 2, "open": 0} and sec["entities"] == {"LINE": 8} and sec["size"] == [40, 10]
    assert sec["view"]["y_axis"] == [0, 0, 1]
    res = run.raw("export_2d", path=str(tmp_path / "miss.dxf"), source="Drilled", mode="section", origin=[0, 99, 0],
                  normal=[0, 1, 0])
    assert res.is_error and "does not cut" in res.text and "0 to 30" in res.text.replace(".0", "")

    top = run("export_2d", path=str(tmp_path / "top.svg"), source="Drilled")  # a solid: projection from the top
    assert top["mode"] == "projection" and top["circles"] == [{"diameter": 6, "count": 1}]
    assert top["entities"] == {"lines": 4, "circles": 1} and top["size"] == [40, 30]

    front = run("export_2d", path=str(tmp_path / "front.dxf"), source="Drilled", direction=[0, -1, 0],
                hidden_lines=True)
    assert front["layers"] == ["CUT", "HIDDEN"] and front["size"] == [40, 10]
    ents = dxf_entities(str(tmp_path / "front.dxf"))
    hidden = [e for group in ents.values() for e in group if e.get(8) == "HIDDEN"]
    visible = [e for group in ents.values() for e in group if e.get(8) == "CUT"]
    assert len(visible) == 4 and hidden and all(float(e[10]) == approx(7) or float(e[10]) == approx(13)
                                                 for e in hidden if 11 in e and e[10] == e[11])
    assert (2, "DASHED") in dxf_tags(str(tmp_path / "front.dxf"))

    face = run("get_topology", object="Drilled", kind="faces", type_filter="Cylinder")["elements"][0]["name"]
    res = run.raw("export_2d", path=str(tmp_path / "curved.dxf"), source="Drilled:" + face, mode="face")
    assert res.is_error and "not planar" in res.text
    res = run.raw("export_2d", path=str(tmp_path / "top.step"), source="Drilled")
    assert res.is_error and ".dxf or .svg" in res.text
    res = run.raw("export_2d", path=str(tmp_path / "x.dxf"), source="Drilled", layer="bad name")
    assert res.is_error and "layer" in res.text


def test_sketch_export_keeps_its_own_coordinates(run, doc, tmp_path):
    sk = run("create_sketch", body="none", plane="XZ", offset=5, geometry=[
        {"type": "rectangle", "corner": [0, 0], "width": 30, "height": 40},
        {"type": "circle", "center": [10, 20], "radius": 4}])["created"]
    path = str(tmp_path / "sketch.dxf")
    out = run("export_2d", path=path, source=sk, move_to_origin=False)
    assert out["mode"] == "face" and out["origin"] == "plane coordinates"
    circle = dxf_entities(path)["CIRCLE"][0]
    assert (float(circle[10]), float(circle[20]), float(circle[40])) == (10, 20, 4)
    assert sorted((float(e[10]), float(e[20])) for e in dxf_entities(path)["LINE"]) == [(0, 0), (0, 40), (30, 0),
                                                                                          (30, 40)]


def test_splines_become_arcs_or_stay_curves(run, doc, tmp_path):
    run("run_python", code="\n".join([
        "import Part",
        "from FreeCAD import Vector as V",
        "bs = Part.BSplineCurve()",
        "bs.interpolate([V(0, 0, 0), V(10, 5, 0), V(20, -3, 0), V(30, 0, 0)])",
        "edges = [bs.toShape(), Part.makeLine(V(30, 0, 0), V(30, -10, 0)), Part.makeLine(V(30, -10, 0), V(0, -10, 0)),",
        "         Part.makeLine(V(0, -10, 0), V(0, 0, 0))]",
        "wavy = doc.addObject('Part::Feature', 'Wavy')",
        "wavy.Shape = Part.Face(Part.Wire(edges))",
    ]))
    area = doc.getObject("Wavy").Shape.Area
    arcs = run("export_2d", path=str(tmp_path / "arcs.svg"), source="Wavy", tolerance=0.005)
    assert set(arcs["entities"]) == {"lines", "arcs"} and "1 curve(s)" in arcs["approximated_curves"]
    kept = run("export_2d", path=str(tmp_path / "kept.svg"), source="Wavy", approximate_splines=False)
    assert kept["entities"] == {"lines": 3, "splines": 1} and " C " in open(str(tmp_path / "kept.svg")).read()
    dxf = run("export_2d", path=str(tmp_path / "kept.dxf"), source="Wavy", approximate_splines=False)
    assert dxf["entities"] == {"LINE": 3, "POLYLINE": 1}

    for name, tol in (("kept.svg", 0.0), ("arcs.svg", 0.01)):
        out = run("import_file", path=str(tmp_path / name))
        assert out["contours"] == {"closed": 1, "open": 0}
        vol = run("extrude", profile=out["objects"][0]["name"], length=1)["created"]["volume"]
        assert vol == pytest.approx(area, abs=0.001 + 60 * tol)  # 30 mm of curve, off by at most tol
    sketch = [o for o in doc.Objects if o.TypeId == "Sketcher::SketchObject"][0]
    assert "BSplineCurve" in [type(g).__name__ for g in sketch.Geometry]
