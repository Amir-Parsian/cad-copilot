"""Professional drawing features against a real FreeCAD, headless: centre lines and bolt circles,
detail views, tolerances and fits, title block rows and notes, the parts list with balloons, and
the DXF sheet (layers, line types, border and title block), also read back by FreeCAD's importer."""

import ast
import math
import os
import re
import xml.etree.ElementTree as ET
import zlib

import pytest

from cad_copilot.drawing2d.dxf import read_dxf
from cad_copilot.tools import standards as st

SVG = "{http://www.w3.org/2000/svg}"


def approx(x, rel=1e-6):
    return pytest.approx(x, rel=rel, abs=1e-6)


@pytest.fixture
def bracket(doc, App):
    """L bracket: base with four counterbored holes along Z, a wall with two holes along Y."""
    import Part

    shape = Part.makeBox(80, 50, 8).fuse(Part.makeBox(80, 8, 40, App.Vector(0, 42, 0))).removeSplitter()
    for x, y in ((12, 10), (68, 10), (12, 32), (68, 32)):
        shape = shape.cut(Part.makeCylinder(3.3, 8, App.Vector(x, y, 0)))
        shape = shape.cut(Part.makeCylinder(5.5, 4, App.Vector(x, y, 4)))
    for x in (25, 55):
        shape = shape.cut(Part.makeCylinder(2.75, 8, App.Vector(x, 42, 28), App.Vector(0, 1, 0)))
    obj = doc.addObject("Part::Feature", "Bracket")
    obj.Shape = shape
    doc.recompute()
    return obj


@pytest.fixture
def flange(doc, App):
    """Flange: Ø100 x 12 disc, Ø50 hub 40 high, Ø30 bore, six Ø9 holes on a Ø75 bolt circle."""
    import Part

    s = Part.makeCylinder(50, 12).fuse(Part.makeCylinder(25, 40)).removeSplitter()
    s = s.cut(Part.makeCylinder(15, 40))
    for k in range(6):
        a = math.radians(60 * k)
        s = s.cut(Part.makeCylinder(4.5, 12, App.Vector(37.5 * math.cos(a), 37.5 * math.sin(a), 0)))
    obj = doc.addObject("Part::Feature", "Flange")
    obj.Shape = s
    doc.recompute()
    return obj


def dxf_records(path):
    """(entity type, {code: value}) of every entity in ENTITIES and BLOCKS (first value per code)."""
    with open(path, "rb") as fh:
        lines = fh.read().decode("cp1252").splitlines()
    pairs = [(lines[i].strip(), lines[i + 1].strip()) for i in range(0, len(lines) - 1, 2)]
    out, cur = [], None
    for code, value in pairs:
        if code == "0":
            cur = (value, {})
            out.append(cur)
        elif cur is not None and code not in cur[1]:
            cur[1][code] = value
    return out


def svg_texts(path):
    root = ET.parse(path).getroot()
    return [t.text or "" for t in root.iter(SVG + "text")]


def pdf_text(path):
    with open(path, "rb") as fh:
        pdf = fh.read()
    assert pdf.startswith(b"%PDF-")
    out = []
    for m in re.finditer(rb"stream\n(.*?)\nendstream", pdf, re.S):
        try:
            out.append(zlib.decompress(m.group(1)).decode("latin-1"))
        except zlib.error:
            continue
    return "\n".join(out)


def export_all(run, tmp_path, name):
    out = {}
    for ext in ("svg", "pdf", "dxf"):
        res = run("export_drawing", path=str(tmp_path / ("%s.%s" % (name, ext))))
        assert res["renderer"] == "built-in"
        out[ext] = res
    return out


# ----------------------------------------------------------------------
# sheet, title block, notes, centre lines
# ----------------------------------------------------------------------

def test_sheet_title_block_notes_and_centre_lines(run, doc, bracket, tmp_path):
    page = run("create_drawing", views=["front", "top", "right", "iso"],
               title_block={"drawing_number": "BR-001", "material": "AlMg3", "surface_finish": "Ra 3.2",
                            "approved_by": "A. Smith"},
               notes=["Break all sharp edges.", "Anodise black."])
    assert page["centerlines"] is True and page["notes"] == ["Break all sharp edges.", "Anodise black."]
    tb = page["title_block"]
    assert tb["general_tolerance"] == "ISO 2768-m" and tb["surface_finish"] == "Ra 3.2"
    assert tb["approved_by"] == "A. Smith"
    zones = {v["role"]: v["zone"] for v in page["views"]}
    assert all(re.match(r"^[A-F][1-8]$", z) for z in zones.values()), zones
    run("add_dimensions")
    files = export_all(run, tmp_path, "bracket")

    texts = svg_texts(files["svg"]["exported"])
    for t in ("General tolerances", "ISO 2768-m", "Surface finish", "Ra 3.2", "Approved by", "A. Smith",
              "NOTES", "1. Break all sharp edges.", "2. Anodise black.", "BR-001"):
        assert t in texts, t
    assert texts.count("8") >= 2 and texts.count("F") >= 2  # zone numbers and letters on both sides
    root = ET.parse(files["svg"]["exported"]).getroot()
    chain = [p for p in root.iter(SVG + "path") if p.get("stroke-dasharray", "").count(",") == 3]
    assert len(chain) >= 8  # centre marks of the four holes and two wall holes, axes in side views

    content = pdf_text(files["pdf"]["exported"])
    for t in ("(General tolerances) Tj", "(ISO 2768-m) Tj", "(NOTES) Tj", "(Approved by) Tj"):
        assert t in content, t

    dxf = files["dxf"]
    assert {"BORDER", "TITLE", "VISIBLE", "HIDDEN", "CENTER", "DIMENSIONS", "NOTES"} <= set(dxf["layers"])
    records = dxf_records(dxf["exported"])
    layers = {r[1].get("2"): r[1] for r in records if r[0] == "LAYER"}
    assert layers["CENTER"]["6"] == "CENTER" and layers["HIDDEN"]["6"] == "HIDDEN"
    assert {r[1].get("2") for r in records if r[0] == "LTYPE"} >= {"CONTINUOUS", "HIDDEN", "CENTER"}
    title_texts = {r[1]["1"] for r in records if r[0] == "TEXT" and r[1].get("8") == "TITLE"}
    assert {"BR-001", "AlMg3", "ISO 2768-m", "Ra 3.2", "A. Smith", "Bracket"} <= title_texts
    border = [r for r in records if r[1].get("8") == "BORDER"]
    assert sum(1 for r in border if r[0] == "TEXT") == 2 * (8 + 6)  # zone references on all four sides
    assert sum(1 for r in records if r[1].get("8") == "CENTER" and r[0] in ("LINE", "POLYLINE")) >= 16
    drawing = read_dxf(open(dxf["exported"], "rb").read())  # the repo's own DXF reader
    assert drawing.layers["CENTER"] > 0 and drawing.layers["BORDER"] > 0 and drawing.layers["TITLE"] > 0

    # centre lines off: none drawn; zones off: no zone numbers
    out = run("update_drawing", centerlines=False, zones=False, notes=[])
    assert set(out["changed"]) >= {"centre lines", "zones", "notes"} and out["centerlines"] is False
    res = run("export_drawing", path=str(tmp_path / "plain.dxf"))
    assert "CENTER" not in res["layers"] and "NOTES" not in res["layers"]
    records = dxf_records(res["exported"])
    assert not any(r[0] == "TEXT" and r[1].get("8") == "BORDER" for r in records)


def test_bolt_circle_and_fit_on_a_flange(run, doc, flange, tmp_path):
    page = run("create_drawing", views=["top", "front"], scale="1:1",
               title_block={"general_tolerance": "ISO 2768-f"})
    assert page["title_block"]["general_tolerance"] == "ISO 2768-f"
    dims = run("add_dimensions")
    outer = next(d for d in dims["added"] if d["text"] == "Ø100")
    out = run("set_tolerance", dimensions=[outer["name"]], tolerance={"kind": "fit", "fit": "g6"})
    d = out["dimensions"][0]
    assert d["text"] == "Ø100 g6 (-0.012/-0.034)"
    assert d["tolerance"] == {"kind": "fit", "fit": "g6", "deviations": True, "upper": -0.012, "lower": -0.034}
    obj = doc.getObject(outer["name"])
    assert obj.OverTolerance.Value == approx(-0.012) and obj.UnderTolerance.Value == approx(-0.034)
    files = export_all(run, tmp_path, "flange")

    texts = svg_texts(files["svg"]["exported"])
    assert "Ø100 g6" in texts and "-0.012" in texts and "-0.034" in texts and "ISO 2768-f" in texts
    drawing = read_dxf(open(files["dxf"]["exported"], "rb").read())
    centre = [e for e in drawing.entities if e.layer == "CENTER"]
    pitch = [e for e in centre if type(e).__name__ == "Circle" and abs(e.radius - 37.5) < 1e-3]
    assert pitch, "no bolt circle of Ø75 on the CENTER layer"
    dims = [r for r in dxf_records(files["dxf"]["exported"]) if r[0] == "DIMENSION"]
    assert any(r[1]["1"] == "%%c100 g6 (-0.012/-0.034)" for r in dims)
    # the hub axis in the front view
    vertical = [e for e in centre if type(e).__name__ == "Line" and abs(e.start[0] - e.end[0]) < 1e-6
                and abs(e.start[1] - e.end[1]) > 30]
    assert vertical


# ----------------------------------------------------------------------
# tolerances, detail view
# ----------------------------------------------------------------------

def test_tolerances_of_every_kind(run, doc, bracket, tmp_path):
    run("create_drawing", views=["front", "top", "right"], scale="1:1")
    run("add_dimensions")
    out = run("set_tolerance", dimensions=["overall:X"], tolerance={"kind": "symmetric", "value": 0.1})
    assert out["dimensions"][0]["text"] == "80 ±0.1"
    out = run("set_tolerance", dimensions=["overall:Z"], tolerance={"kind": "deviation", "upper": 0.2, "lower": -0.1})
    assert out["dimensions"][0]["text"] == "40 +0.2/-0.1"
    out = run("set_tolerance", dimensions=["overall:Y"], tolerance={"kind": "limits", "upper": 0, "lower": -0.05})
    assert out["dimensions"][0]["text"] == "50.00/49.95"
    callout = [d for d in run("get_drawing_info")["dimensions"] if d["role"].startswith("holes:")
               and "6.6" in d["text"]][0]
    out = run("set_tolerance", dimensions=[callout["name"]], tolerance={"kind": "fit", "fit": "H7"})
    assert out["dimensions"][0]["text"] == "4× Ø6.6 H7 THRU ⌴ Ø11 ↧4"
    assert out["dimensions"][0]["tolerance"]["upper"] == approx(0.015)  # 6.6 H7: +0.015 / 0 (over 6 up to 10)
    pos = [d for d in run("get_drawing_info")["dimensions"] if d["role"].startswith("holepos:")][0]
    out = run("set_tolerance", dimensions=[pos["name"]], tolerance={"kind": "basic"})
    assert out["dimensions"][0]["text"] == "[%s]" % pos["text"]
    assert doc.getObject(pos["name"]).TheoreticalExact is True
    x = doc.getObject(run("get_drawing_info")["dimensions"][0]["name"])
    assert x.EqualTolerance is True and x.OverTolerance.Value == approx(0.1)

    bad = run.raw("set_tolerance", dimensions=["overall:X"], tolerance={"kind": "deviation", "upper": -1, "lower": 1})
    assert bad.is_error and "must not be below" in bad.text
    bad = run.raw("set_tolerance", dimensions=["nope"], tolerance={"kind": "symmetric", "value": 0.1})
    assert bad.is_error and "no dimension" in bad.text

    files = export_all(run, tmp_path, "tol")
    texts = svg_texts(files["svg"]["exported"])
    for t in ("80 ±0.1", "+0.2", "-0.1", "50.00", "49.95", pos["text"]):
        assert t in texts, t
    content = pdf_text(files["pdf"]["exported"])
    assert "(+0.2) Tj" in content and "(49.95) Tj" in content
    dim_texts = {r[1]["1"] for r in dxf_records(files["dxf"]["exported"]) if r[0] == "DIMENSION"}
    assert {"80 %%p0.1", "40 +0.2/-0.1", "50.00/49.95", "[%s]" % pos["text"]} <= dim_texts

    run("set_tolerance", dimensions=["overall:X"], tolerance={"kind": "none"})
    assert run("get_drawing_info")["dimensions"][0]["text"] == "80"


def test_detail_view(run, doc, bracket, tmp_path):
    page = run("create_drawing", views=["front", "top", "right", "iso"])
    info = run("get_drawing_info", view="top")
    hole = [e for e in info["view"]["edges"] if e["kind"] == "circle" and abs(e["radius"] - 3.3) < 1e-3][0]
    out = run("add_detail_view", base_view="top", element=hole["name"])
    assert out["letter"] == "A" and out["radius"] == approx(8.25) and out["caption"] == "DETAIL A (2:1)"
    created = out["created"]
    assert created["role"] == "detail" and created["detail_of"] == out["base_view"]
    assert created["size_on_sheet"][0] == pytest.approx(2 * 2.02 * 8.25 * page_scale(page), rel=0.05)
    assert "layout_problems" not in out
    det = doc.getObject(created["name"])
    assert det.TypeId == "TechDraw::DrawViewDetail" and det.Reference == "A" and det.Radius == approx(8.25)
    second = run("add_detail_view", base_view="front", anchor=[0, 0], radius=6, scale="5:1")
    assert second["letter"] == "B" and second["caption"] == "DETAIL B (5:1)"
    bad = run.raw("add_detail_view", base_view="top", anchor=[500, 500], radius=5)
    assert bad.is_error and "outside" in bad.text

    files = export_all(run, tmp_path, "detail")
    texts = svg_texts(files["svg"]["exported"])
    assert "DETAIL A (2:1)" in texts and "DETAIL B (5:1)" in texts and "A" in texts and "B" in texts
    records = dxf_records(files["dxf"]["exported"])
    ann = [r for r in records if r[1].get("8") == "ANNOTATION"]
    assert any(r[0] == "TEXT" and r[1]["1"] == "DETAIL A (2:1)" for r in ann)
    circles = [float(r[1]["40"]) for r in ann if r[0] == "CIRCLE"]
    s = page_scale(page)
    assert any(abs(r - 8.25 * s) < 1e-3 for r in circles) and any(abs(r - 6 * s) < 1e-3 for r in circles)


def page_scale(page):
    a, b = page["scale"].split(":")
    return float(a) / float(b)


# ----------------------------------------------------------------------
# parts list and balloons
# ----------------------------------------------------------------------

def test_assembly_parts_list_and_balloons(run, doc, App, tmp_path):
    import Part

    for name, shape in (("Plate", Part.makeBox(80, 40, 8)), ("Block", Part.makeBox(20, 20, 20)),
                        ("Bolt", Part.makeCylinder(3, 16))):
        doc.addObject("Part::Feature", name).Shape = shape
    doc.recompute()
    run("set_material", objects=["Plate"], density=2700)
    run("create_assembly", label="Clamp")
    run("add_part", source="Plate")
    run("add_part", source="Block", position=[30, 10, 8])
    for x in (10, 70):
        for y in (10, 30):
            run("add_part", source="Bolt", position=[x, y, 4])
    page = run("create_drawing", views=["front", "top", "iso"])
    rows = page["parts_list"]
    assert [(r["item"], r["label"], r["quantity"]) for r in rows] == [("1", "Plate", "1"), ("2", "Block", "1"),
                                                                      ("3", "Bolt", "4")]
    assert rows[0]["mass"] == "0.069" and rows[1]["mass"] == ""  # 80 x 40 x 8 mm of 2700 kg/m3
    assert [b["item"] for b in page["balloons"]] == ["1", "2", "3"]
    assert "balloons_missing" not in page
    balloons = [v for v in doc.Objects if v.TypeId == "TechDraw::DrawViewBalloon"]
    assert sorted(b.Text for b in balloons) == ["1", "2", "3"]
    assert "layout_problems" not in page

    files = export_all(run, tmp_path, "asm")
    texts = svg_texts(files["svg"]["exported"])
    for t in ("Item", "Part", "Qty", "Material", "Mass (kg)", "Plate", "Block", "Bolt", "0.069"):
        assert t in texts, t
    records = dxf_records(files["dxf"]["exported"])
    pl = {r[1]["1"] for r in records if r[0] == "TEXT" and r[1].get("8") == "PARTS_LIST"}
    assert {"Item", "Plate", "Bolt", "4"} <= pl
    ann = [r for r in records if r[1].get("8") == "ANNOTATION"]
    assert sorted(r[1]["1"] for r in ann if r[0] == "TEXT") == ["1", "2", "3"]
    assert sum(1 for r in ann if r[0] == "CIRCLE") == 3

    out = run("update_drawing", balloons=False)
    assert not [v for v in doc.Objects if v.TypeId == "TechDraw::DrawViewBalloon"]
    out = run("update_drawing", parts_list=False)
    assert not out.get("parts_list")
    res = run("export_drawing", path=str(tmp_path / "asm2.dxf"))
    assert "PARTS_LIST" not in res["layers"]
    top = next(v["name"] for v in page["views"] if v["role"] == "top")
    out = run("update_drawing", parts_list=True, balloons=True, balloon_view="top")
    assert len(out["parts_list"]) == 3 and set(out["changed"]) == {"parts list", "balloons"}
    assert [b["view"] for b in out["balloons"]] == [top] * 3


def test_parts_list_needs_an_assembly(run, doc, bracket):
    bad = run.raw("create_drawing", views=["front"], parts_list=True)
    assert bad.is_error and "assembly" in bad.text


# ----------------------------------------------------------------------
# readers: FreeCAD's DXF importer, TechDraw's own ISO 286 table
# ----------------------------------------------------------------------

def test_freecad_imports_the_dxf_sheet(run, doc, bracket, tmp_path, App):
    import Import

    run("create_drawing", views=["front", "top"], notes=["Deburr."])
    run("add_dimensions")
    path = str(tmp_path / "sheet.dxf")
    run("export_drawing", path=path)
    target = App.newDocument("DxfImport")
    try:
        Import.readDXF(path, target.Name)
        target.recompute()
        shapes = [o for o in target.Objects if o.TypeId == "Part::Feature"]
        assert sum(len(o.Shape.Edges) for o in shapes) > 200
        labels = {o.Label.rstrip("0123456789") for o in target.Objects}
        assert {"BORDER", "TITLE", "VISIBLE", "HIDDEN", "CENTER"} <= labels  # layers come across
        if sum(len(o.Shape.Edges) <= 1 for o in shapes) > len(shapes) / 2:
            # one object per entity (FreeCAD 26): the dimensions come across too. FreeCAD 1.0's importer
            # merges each layer into one shape and leaves the DIMENSION entities out by default.
            assert len(shapes) > 50 and "DIMENSIONS" in labels
    finally:
        App.closeDocument(target.Name)


def _techdraw_iso286(App):
    path = os.path.join(App.getHomePath(), "Mod", "TechDraw", "TechDrawTools", "TaskHoleShaftFit.py")
    if not os.path.exists(path):
        pytest.skip("TechDraw's hole/shaft fit table is not installed")
    tree = ast.parse(open(path, encoding="utf-8").read())
    cls = [n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == "ISO286"]
    if not cls:
        pytest.skip("TechDraw's ISO286 class is not where it used to be")
    ns = {}
    exec(compile(ast.Module(body=cls, type_ignores=[]), path, "exec"), ns)
    return ns["ISO286"]()


def test_iso_286_agrees_with_techdraw(App):
    iso = _techdraw_iso286(App)
    fits = ["D10", "E9", "F8", "G7", "H11", "H8", "H7", "K7", "N7", "R7", "S7",
            "c11", "f7", "h6", "h7", "h9", "k6", "n6", "r6", "s6"]  # what TechDraw's fit dialog offers
    sizes = [1, 3, 4, 6, 8, 10, 12, 16, 18, 20, 25, 30, 35, 45, 50, 55, 70, 80, 90, 110, 120, 130, 150, 170, 200,
             240, 260, 300, 330, 380, 420, 480, 500]
    checked = 0
    for fit in fits:
        for size in sizes:
            if fit == "n6" and size > 140:
                continue  # TechDraw's n table lacks two size ranges and is shifted above 140 mm (see below)
            iso.calculate(size, fit[0], int(fit[1:]))
            ref = tuple(round(v, 6) for v in iso.getValues())
            assert st.fit_deviations(size, fit) == (approx(ref[0]), approx(ref[1])), (fit, size, ref)
            checked += 1
    assert checked > 600
    # ISO 286-2 Table 10: n6 over 120 up to 180 mm is +0.052 / +0.027 (TechDraw gives +0.060 / +0.035 at 170)
    assert st.fit_deviations(170, "n6") == (approx(0.052), approx(0.027))
