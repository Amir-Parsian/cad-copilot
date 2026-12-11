"""Drawing annotations without FreeCAD: zones, title block rows, centre lines, bolt circles, details,
balloons, parts list, notes and the DXF sheet writer."""

import math
import re
import xml.etree.ElementTree as ET

import pytest

from cad_copilot.drawing2d.dxf import read_dxf
from cad_copilot.tools import drawing_annotations as annot
from cad_copilot.tools import drawing_sheet as ds
from cad_copilot.tools.drawing_dxf import CAP_HEIGHT, dxf_text, linetype_of, to_dxf

SVG = "{http://www.w3.org/2000/svg}"


def _texts(canvas):
    return [it["text"] for it in canvas.items if it["kind"] == "text"]


# ----------------------------------------------------------------------
# sheet: zones and title block
# ----------------------------------------------------------------------

def test_zones_follow_iso_5457():
    xs, ys = ds.zone_bounds(420, 297)
    assert len(xs) - 1 == 8 and len(ys) - 1 == 6  # A3: 8 columns, 6 rows
    f = ds.frame_rect(420, 297)
    assert (f.x0 + f.x1) / 2 in xs and (f.y0 + f.y1) / 2 in ys  # fields counted from the centring marks
    assert all(b - a <= ds.ZONE_FIELD + 1e-9 for a, b in zip(xs, xs[1:]))
    xs4, ys4 = ds.zone_bounds(297, 210)
    assert (len(xs4) - 1, len(ys4) - 1) == (6, 4)
    assert ds.zone_of(420, 297, 30, 280) == "A1"  # top left
    assert ds.zone_of(420, 297, 400, 20) == "F8"  # bottom right, at the title block
    assert "I" not in ds.ZONE_LETTERS and "O" not in ds.ZONE_LETTERS
    c = ds.Canvas(420, 297)
    ds.draw_zones(c)
    texts = _texts(c)
    assert texts.count("1") == 2 and texts.count("8") == 2 and texts.count("A") == 2 and texts.count("F") == 2


def test_title_block_has_tolerance_finish_and_approval():
    assert {"general_tolerance", "surface_finish", "approved_by"} <= set(ds.FIELDS)
    c = ds.Canvas(420, 297)
    with c.on("BORDER"):
        tb = ds.draw_sheet(c, {"title": "Shaft", "general_tolerance": "ISO 2768-m", "surface_finish": "Ra 1.6",
                               "approved_by": "A. Smith"}, "first_angle")
    assert tb.h == pytest.approx(ds.TB_HEIGHT)
    texts = _texts(c)
    for t in ("General tolerances", "ISO 2768-m", "Surface finish", "Ra 1.6", "Approved by", "A. Smith", "Shaft"):
        assert t in texts
    layers = {it["layer"] for it in c.items}
    assert layers == {"BORDER", "TITLE"}
    # without a surface finish, no symbol; without zones, no zone numbers
    c2 = ds.Canvas(420, 297)
    ds.draw_sheet(c2, {}, "first_angle", zones=False)
    assert "8" not in _texts(c2) and len(c2.items) < len(c.items)
    svg = ds.template_svg(420, 297, finish_symbol=True)
    root = ET.fromstring(svg)
    assert len(list(root.iter(SVG + "path"))) > 20


# ----------------------------------------------------------------------
# centre lines and bolt circles
# ----------------------------------------------------------------------

def test_centre_mark_and_line():
    c = ds.Canvas(100, 100)
    annot.draw_centre_mark(c, (50, 50), 5)
    paths = [it for it in c.items if it["kind"] == "path"]
    assert paths and all(p["width"] == ds.THIN for p in paths)
    xs = [s[1] for p in paths for s in p["segs"] if len(s) == 3]
    assert min(xs) == pytest.approx(50 - 5 - annot.CENTRE_OVERHANG)
    assert max(xs) == pytest.approx(50 + 5 + annot.CENTRE_OVERHANG)
    assert any(p["dash"] for p in paths)  # chain line
    small = ds.Canvas(100, 100)
    annot.draw_centre_mark(small, (50, 50), 0.5)  # tiny holes: continuous thin lines (ISO 128-2)
    assert all(not it["dash"] for it in small.items)
    line = ds.Canvas(100, 100)
    annot.draw_centre_line(line, (10, 50), (90, 50))
    xs = [s[1] for it in line.items for s in it["segs"] if len(s) == 3]
    assert min(xs) == pytest.approx(10 - annot.CENTRE_OVERHANG) and max(xs) == pytest.approx(90 + annot.CENTRE_OVERHANG)


def _ring(n, pitch, r, start=0.0, center=(0.0, 0.0)):
    return [((center[0] + pitch * math.cos(math.radians(start + 360.0 * k / n)),
              center[1] + pitch * math.sin(math.radians(start + 360.0 * k / n))), r) for k in range(n)]


def test_find_bolt_circles():
    six = _ring(6, 37.5, 4.5)
    found = annot.find_bolt_circles(six + [((0, 0), 15.0), ((0, 0), 50.0)], [(0, 0)])
    assert len(found) == 1
    assert found[0]["radius"] == pytest.approx(37.5) and found[0]["center"] == (pytest.approx(0), pytest.approx(0))
    assert found[0]["members"] == list(range(6)) and found[0]["hub"]
    three = annot.find_bolt_circles(_ring(3, 20, 2, 90, (5, 5)))
    assert len(three) == 1 and not three[0]["hub"]
    # four corner holes of a plate are not a bolt circle, unless something round sits in the middle
    square = [((x, y), 3.3) for x in (12, 68) for y in (10, 50)]
    assert annot.find_bolt_circles(square) == []
    corners = [((x, y), 3.3) for x in (10, 50) for y in (10, 50)]
    assert annot.find_bolt_circles(corners, [(30, 30)])
    uneven = _ring(5, 30, 3)
    uneven[1] = ((30 * math.cos(math.radians(80)), 30 * math.sin(math.radians(80))), 3)
    assert annot.find_bolt_circles(uneven) == []
    assert annot.find_bolt_circles(_ring(2, 30, 3)) == []
    # a counterbore's two circles per hole: each hole counts once, per radius
    cb = _ring(4, 30, 3.3, 45) + _ring(4, 30, 5.5, 45)
    found = annot.find_bolt_circles(cb, [(0, 0)])
    assert len(found) == 2 and all(len(f["members"]) == 4 for f in found)


def test_bolt_circle_drawing():
    c = ds.Canvas(200, 200)
    holes = [(p, r) for p, r in _ring(6, 37.5, 4.5, center=(100, 100))]
    annot.draw_bolt_circle(c, (100, 100), 37.5, holes)
    arcs = [it for it in c.items if it.get("arc")]
    assert any(abs(it["arc"][2] - 37.5) < 1e-9 and it["dash"] for it in arcs)  # chain-line pitch circle
    assert len([it for it in c.items if it["kind"] == "path"]) >= 7


# ----------------------------------------------------------------------
# details and balloons
# ----------------------------------------------------------------------

def test_detail_outline_and_caption():
    assert annot.detail_caption("A", 2.0) == "DETAIL A (2:1)"
    assert annot.detail_caption("B", 5.0) == "DETAIL B (5:1)"
    c = ds.Canvas(100, 100)
    annot.draw_detail_outline(c, (40, 40), 8, "A")
    assert "A" in _texts(c)
    assert any(it.get("arc") and it["arc"][2] == 8 for it in c.items)


def test_place_balloons_keeps_order_and_spacing():
    anchors = [("1", (-20.0, -5.0)), ("2", (-15.0, 0.0)), ("3", (-10.0, 1.0)), ("4", (20.0, 3.0))]
    pos = annot.place_balloons(anchors, (-30, 30, -20, 20))
    assert pos["1"][0] == pos["2"][0] == pos["3"][0] == pytest.approx(-30 - annot.BALLOON_GAP)
    assert pos["4"][0] == pytest.approx(30 + annot.BALLOON_GAP)
    ys = [pos[k][1] for k in ("3", "2", "1")]
    assert ys == sorted(ys, reverse=True)  # same vertical order as the anchors: leaders do not cross
    assert all(a - b >= annot.BALLOON_STEP - 1e-9 for a, b in zip(ys, ys[1:]))
    c = ds.Canvas(100, 100)
    annot.draw_balloon(c, (50, 50), (30, 60), "12")
    assert "12" in _texts(c)
    assert any(it.get("fill") for it in c.items)  # the leader ends in a dot on the part


# ----------------------------------------------------------------------
# parts list and notes
# ----------------------------------------------------------------------

def test_parts_list():
    rows = [annot.parts_list_cells(r) for r in (
        {"item": 1, "label": "Plate", "quantity": 1, "material": "Aluminium 6061", "mass_g": 69.12},
        {"item": 2, "label": "Bolt", "quantity": 4, "material": None},
    )]
    assert rows[0] == {"item": "1", "label": "Plate", "quantity": "1", "material": "Aluminium 6061",
                       "mass": "0.069"}
    assert rows[1]["mass"] == "" and rows[1]["material"] == ""
    assert sum(w for _k, _t, w in annot.PARTS_COLUMNS) == pytest.approx(ds.TB_WIDTH)
    blocks = annot.reserved_blocks(420, 297, rows, ["Deburr all edges."])
    tb = ds.title_block_rect(420, 297)
    pl, notes = blocks["parts_list"], blocks["notes"]
    assert pl.y0 == pytest.approx(tb.y1) and pl.h == pytest.approx(3 * annot.PARTS_ROW)
    assert (pl.x0, pl.x1) == (tb.x0, tb.x1) and notes.y0 > pl.y1
    c = ds.Canvas(420, 297)
    annot.draw_parts_list(c, pl, rows)
    texts = [it for it in c.items if it["kind"] == "text"]
    header = {it["text"]: it["y"] for it in texts if it["text"] in ("Item", "Part", "Qty", "Material", "Mass (kg)")}
    assert len(header) == 5
    y_plate = next(it["y"] for it in texts if it["text"] == "Plate")
    y_bolt = next(it["y"] for it in texts if it["text"] == "Bolt")
    assert header["Part"] < y_plate < y_bolt  # ISO 7573: header at the bottom, item 1 directly above it
    assert annot.reserved_blocks(420, 297) == {}


def test_notes_wrap_and_number():
    long = "Holes marked * to be drilled and reamed together with the base plate during final assembly."
    lines = annot.notes_lines(["Break all sharp edges.", long], 80)
    assert lines[0] == "1. Break all sharp edges." and lines[1].startswith("2. Holes")
    assert len(lines) > 2 and all(ln.startswith("   ") for ln in lines[2:])
    assert all(ds.text_width(ln, annot.NOTES_TEXT) <= 80 + 1e-6 for ln in lines)
    assert annot.notes_lines(["Only one note."], 80) == ["Only one note."]
    c = ds.Canvas(420, 297)
    annot.draw_notes(c, ds.Rect(235, 60, 410, 90), ["Deburr."])
    assert _texts(c) == ["NOTES", "Deburr."]


# ----------------------------------------------------------------------
# DXF
# ----------------------------------------------------------------------

def _sheet_canvas():
    c = ds.Canvas(420, 297)
    ds.draw_sheet(c, {"title": "Flange Ø100", "material": "S235", "general_tolerance": "ISO 2768-m",
                      "surface_finish": "Ra 3.2"}, "first_angle")
    with c.on("VISIBLE"):
        c.circle(100, 150, 30, ds.THICK)
        c.line(60, 100, 140, 100, ds.THICK)
    with c.on("HIDDEN"):
        c.line(60, 110, 140, 110, ds.THIN, ds.HIDDEN_DASH)
    with c.on("CENTER"):
        annot.draw_centre_mark(c, (100, 150), 30)
    with c.on("ANNOTATION"):
        annot.draw_detail_outline(c, (120, 150), 10, "A")
        c.text(300, 200, annot.detail_caption("A", 2.0), 5.0, "middle")
    with c.on("DIMENSIONS"):
        label = annot.tolerance_label("80", 80, {"kind": "deviation", "upper": 0.2, "lower": -0.1})
        with c.grouped({"type": "dimension", "name": "D1", "text": str(label)}) as gid:
            info = ds.draw_linear_dimension(c, (60, 100), (140, 100), (100, 85), label, "x")
        c.groups[gid].update(info)
        with c.grouped({"type": "dimension", "name": "D2", "text": "Ø60"}) as gid:
            info = ds.draw_radial_dimension(c, (100, 150), 30, (150, 190), "Ø60", "diameter")
        c.groups[gid].update(info)
    return c


def _tables(text):
    tags = text.split("\n")
    return [(tags[i].strip(), tags[i + 1].strip()) for i in range(0, len(tags) - 1, 2)]


def test_dxf_sheet_structure():
    data, counts = to_dxf(_sheet_canvas(), title="Flange")
    text = data.decode("cp1252")
    pairs = _tables(text)
    assert pairs[0] == ("999", "Flange") and pairs[-1] == ("0", "EOF")
    assert next(p for p in pairs if p[0] != "999") == ("0", "SECTION")
    assert ("9", "$ACADVER") in pairs and ("1", "AC1009") in pairs and ("9", "$INSUNITS") in pairs
    layer_names = [pairs[i + 1][1] for i, p in enumerate(pairs[:-1]) if p == ("0", "LAYER") and pairs[i + 1][0] == "2"]
    for name in ("BORDER", "TITLE", "VISIBLE", "HIDDEN", "CENTER", "DIMENSIONS", "ANNOTATION"):
        assert name in layer_names
    ltypes = [pairs[i + 1][1] for i, p in enumerate(pairs[:-1]) if p == ("0", "LTYPE") and pairs[i + 1][0] == "2"]
    assert {"CONTINUOUS", "HIDDEN", "CENTER"} <= set(ltypes)
    assert counts["DIMENSION"] == 2 and counts["CIRCLE"] >= 2 and counts["TEXT"] > 20
    # each dimension refers to its own anonymous block with the drawn lines, arrows and text
    blocks = re.findall(r"\n  2\n(\*D\d+)\n", text) or re.findall(r"\n2\n(\*D\d+)\n", text)
    assert len(set(blocks)) == 2
    assert "%%c60" in text and "80 +0.2/-0.1" in text and "DETAIL A (2:1)" in text
    assert "Flange %%c100" in text and "ISO 2768-m" in text and "General tolerances" in text


def test_dxf_reads_back():
    data, counts = to_dxf(_sheet_canvas())
    drawing = read_dxf(data)
    assert drawing.unit.startswith("mm")
    assert {"BORDER", "TITLE", "VISIBLE", "HIDDEN", "CENTER", "ANNOTATION"} <= set(drawing.layers)
    circles = [e for e in drawing.entities if type(e).__name__ == "Circle"]
    assert any(abs(e.radius - 30) < 1e-6 for e in circles) and any(abs(e.radius - 10) < 1e-6 for e in circles)


def test_dxf_text_and_linetypes():
    assert dxf_text("Ø10 ±0.1 90°") == "%%c10 %%p0.1 90%%d"
    assert dxf_text("4× Ø6.6") == "4× %%c6.6"  # × is in Windows-1252
    assert dxf_text("⌴ Ø11") == "\\U+2334 %%c11"
    assert linetype_of(ds.HIDDEN_DASH) == "HIDDEN" and linetype_of(ds.CHAIN_DASH) == "CENTER"
    assert linetype_of(None) is None
    data, _ = to_dxf(_sheet_canvas())
    pairs = _tables(data.decode("cp1252"))
    heights = {}
    for i, p in enumerate(pairs):
        if p == ("0", "TEXT"):
            fields = dict(pairs[i + 1:i + 14])
            heights[fields.get("1")] = float(fields["40"])
    # DXF text heights are capital heights: the caption is as large as in the PDF / SVG
    assert heights["DETAIL A (2:1)"] == pytest.approx(5.0 * CAP_HEIGHT, abs=1e-3)
