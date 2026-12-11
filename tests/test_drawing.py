"""Drawings without FreeCAD: sheets, scales, layout, the SVG / PDF writer, hole callouts and DXF parsing."""

import re
import xml.etree.ElementTree as ET
import zlib

import pytest

from cad_copilot.tools import build_registry
from cad_copilot.tools import drawing_sheet as ds
from cad_copilot.tools.drawing_geometry import (
    dxf_entity_counts,
    group_holes,
    hole_callout,
    parse_copilot_holes,
    thread_label,
    view_axes,
)

SVG = "{http://www.w3.org/2000/svg}"


# ----------------------------------------------------------------------
# sheets and scales
# ----------------------------------------------------------------------

def test_sheet_sizes_and_frame():
    assert ds.sheet_size("A3") == (420.0, 297.0)
    assert ds.sheet_size("a4", "portrait") == (210.0, 297.0)
    assert ds.sheet_size("A0", "portrait") == (841.0, 1189.0)
    f = ds.frame_rect(420, 297)
    assert (f.x0, f.y0, f.x1, f.y1) == (20, 10, 410, 287)
    tb = ds.title_block_rect(210, 297)
    assert tb.w == ds.TB_WIDTH and tb.inside(ds.frame_rect(210, 297))  # fits A4 portrait exactly


@pytest.mark.parametrize("text,value", [("auto", None), ("", None), ("1:2", 0.5), ("2:1", 2.0), ("1/5", 0.2),
                                        ("0.5", 0.5), (" 1 : 10 ", 0.1)])
def test_parse_scale(text, value):
    assert ds.parse_scale(text) == (pytest.approx(value) if value else None)


@pytest.mark.parametrize("bad", ["big", "1:0", "-2", "0"])
def test_parse_scale_rejects_nonsense(bad):
    with pytest.raises((ValueError, ZeroDivisionError)):
        ds.parse_scale(bad)


def test_format_scale_and_numbers():
    assert [ds.format_scale(s) for s in (1.0, 0.5, 2.0, 0.4, 0.1)] == ["1:1", "1:2", "2:1", "1:2.5", "1:10"]
    assert [ds.fmt_num(v) for v in (80.0, 6.5, 3.14159, -0.0001, 12.345)] == ["80", "6.5", "3.14", "0", "12.35"]


# ----------------------------------------------------------------------
# layout
# ----------------------------------------------------------------------

BRACKET = {"front": (80.0, 40.0), "top": (80.0, 50.0), "right": (50.0, 40.0)}
ISO = [("iso", 90.0, 85.0)]


def _check_layout(res, width=420.0, height=297.0):
    frame = ds.frame_rect(width, height)
    tb = ds.title_block_rect(width, height)
    boxes = list(res["boxes"].items())
    for i, (name, box) in enumerate(boxes):
        assert box.inside(frame), name
        assert not box.overlaps(tb), name
        for other, box2 in boxes[i + 1:]:
            assert not box.overlaps(box2), (name, other)


def test_layout_picks_the_largest_standard_scale_that_fits():
    res = ds.layout_views(420, 297, BRACKET, ISO, {}, "first_angle")
    assert res["fits"] and res["scale"] == 1.0
    _check_layout(res)
    big = ds.layout_views(420, 297, {k: (w * 7, h * 7) for k, (w, h) in BRACKET.items()}, [], {}, "first_angle")
    assert big["fits"] and big["scale"] == pytest.approx(0.2)  # 1:2 is too big, 1:5 fits
    _check_layout(big)
    tiny = ds.layout_views(420, 297, {"front": (4.0, 2.0)}, [], {}, "first_angle")
    assert tiny["scale"] == ds.AUTO_MAX_SCALE  # auto never enlarges beyond 10:1


def test_layout_fixed_scale_that_does_not_fit():
    res = ds.layout_views(297, 210, BRACKET, ISO, {}, "first_angle", scale=5.0)
    assert not res["fits"] and res["scale"] == 5.0


@pytest.mark.parametrize("projection", ["first_angle", "third_angle"])
def test_projection_rules_place_the_views(projection):
    six = dict(BRACKET, left=(50.0, 40.0), bottom=(80.0, 50.0), back=(80.0, 40.0))
    res = ds.layout_views(841, 594, six, ISO, {}, projection)
    assert res["fits"]
    _check_layout(res, 841, 594)
    p = res["positions"]
    above = 1 if projection == "third_angle" else -1
    assert (p["top"][1] - p["front"][1]) * above > 0 and (p["bottom"][1] - p["front"][1]) * above < 0
    assert (p["right"][0] - p["front"][0]) * above > 0 and (p["left"][0] - p["front"][0]) * above < 0
    assert p["back"][0] > max(p["right"][0], p["left"][0])
    assert p["top"][0] == pytest.approx(p["front"][0]) and p["right"][1] == pytest.approx(p["front"][1])


def test_margins_push_views_apart():
    tight = ds.layout_views(420, 297, BRACKET, [], {}, "first_angle", scale=1.0)
    roomy = ds.layout_views(420, 297, BRACKET, [], {"front": (10, 10, 40, 10)}, "first_angle", scale=1.0)
    gap = lambda r: r["positions"]["front"][1] - r["positions"]["top"][1]  # noqa: E731
    assert gap(roomy) == pytest.approx(gap(tight) + 30)


# ----------------------------------------------------------------------
# canvas, SVG and PDF
# ----------------------------------------------------------------------

def _sample_canvas():
    c = ds.Canvas(420, 297)
    ds.draw_sheet(c, {"title": "Bracket <A&B>", "material": "AlMg3", "scale": "1:2", "sheet_size": "A3",
                      "sheet": "1 / 1", "date": "2026-12-01", "author": "J. Doe", "drawing_number": "BR-1",
                      "revision": "A"}, "first_angle")
    ds.draw_linear_dimension(c, (100, 100), (180, 100), (140, 90), "80", "x")
    ds.draw_linear_dimension(c, (100, 100), (100, 140), (90, 120), "40", "y")
    ds.draw_linear_dimension(c, (100, 100), (102, 100), (101, 90), "2", "x")  # arrows outside
    ds.draw_linear_dimension(c, (100, 100), (130, 140), (110, 130), "50", "aligned")
    ds.draw_radial_dimension(c, (200, 200), 5, (230, 215), "4× Ø3.4 THRU ⌴ Ø6.5 ↧3.3", "leader")
    ds.draw_radial_dimension(c, (250, 200), 5, (270, 215), "R5", "radius")
    ds.draw_radial_dimension(c, (300, 200), 5, (280, 215), "Ø10", "diameter")
    ds.draw_angle_dimension(c, (300, 100), (1, 0), (0, 1), (310, 110), "90°")
    ds.draw_section_line(c, (50, 150), (150, 150), (0, 1), "A")
    return c


def test_svg_is_valid_and_flips_y():
    svg = ds.to_svg(_sample_canvas(), title="Bracket")
    root = ET.fromstring(svg)
    assert root.get("viewBox") == "0 0 420 297" and root.get("width") == "420mm"
    texts = [t.text for t in root.iter(SVG + "text")]
    assert "Bracket <A&B>" in texts and "80" in texts and "AlMg3" in texts
    assert all(t.get("{http://www.w3.org/XML/1998/namespace}space") == "preserve" for t in root.iter(SVG + "text"))
    # the frame's bottom edge (y = 10 on the sheet) is 287 in SVG coordinates
    assert any(re.search(r"\b287\b", p.get("d")) for p in root.iter(SVG + "path"))


def test_symbols_are_drawn_not_typed():
    c = ds.Canvas(100, 100)
    w = c.text(10, 10, "⌴ Ø6.5 ↧3.3 ⌵", 3.5)
    strings = [it["text"] for it in c.items if it["kind"] == "text"]
    assert strings == [" Ø6.5 ", "3.3 "]
    assert sum(1 for it in c.items if it["kind"] == "path") >= 4  # counterbore, depth (2 + arrow), countersink
    assert w == pytest.approx(ds.text_width("⌴ Ø6.5 ↧3.3 ⌵", 3.5))
    assert ds.text_width("⌀8") == ds.text_width("Ø8")


def test_long_title_block_values_shrink_to_fit():
    c = ds.Canvas(420, 297)
    c.text(0, 0, "A very long title " * 10, 5.0, max_width=50)
    item = [it for it in c.items if it["kind"] == "text"][0]
    assert item["length"] <= 50.001 and item["text"].endswith("…") and item["size"] == pytest.approx(3.0)


def test_pdf_structure():
    pdf = ds.to_pdf(_sample_canvas(), title="Bracket Ø")
    assert pdf.startswith(b"%PDF-1.4") and pdf.rstrip().endswith(b"%%EOF")
    xref = int(re.search(rb"startxref\n(\d+)", pdf).group(1))
    assert pdf[xref:xref + 4] == b"xref"
    offsets = [int(o) for o in re.findall(rb"(\d{10}) 00000 n", pdf)]
    for i, off in enumerate(offsets, start=1):
        assert pdf[off:].startswith(b"%d 0 obj" % i)
    stream = re.search(rb"stream\n(.*?)\nendstream", pdf, re.S).group(1)
    content = zlib.decompress(stream).decode("latin-1")
    assert "/F1" in content and "(Bracket <A&B>) Tj" in content and "\xd8" in content  # Ø in WinAnsi
    assert b"/MediaBox [0 0 1190.551 841.89]" in pdf


def test_template_has_editable_fields():
    svg = ds.template_svg(297, 210, "third_angle")
    root = ET.fromstring(svg)
    ns = "{%s}editable" % ds.FREECAD_NS
    fields = {t.get(ns) for t in root.iter(SVG + "text") if t.get(ns)}
    assert fields == set(ds.FIELDS)
    assert root.get("width") == "297mm"


def test_hatch_skips_holes():
    c = ds.Canvas(100, 100)
    outer = [(0, 0), (40, 0), (40, 40), (0, 40)]
    inner = [(10, 10), (30, 10), (30, 30), (10, 30)]
    n_full = ds.hatch(ds.Canvas(100, 100), [outer])
    n_holed = ds.hatch(c, [outer, inner])
    assert n_holed > n_full  # lines are split around the hole
    for it in c.items:
        (_, x1, y1), (_, x2, y2) = it["segs"]
        mx, my = (x1 + x2) / 2, (y1 + y2) / 2
        assert not (10.5 < mx < 29.5 and 10.5 < my < 29.5)


# ----------------------------------------------------------------------
# holes and DXF
# ----------------------------------------------------------------------

def test_hole_callouts():
    assert hole_callout(4, 3.4, through=True, head={"kind": "counterbore", "diameter": 6.5, "depth": 3.3}) == \
        "4× Ø3.4 THRU ⌴ Ø6.5 ↧3.3"
    assert hole_callout(1, 6.6, through=True) == "Ø6.6 THRU"
    assert hole_callout(2, 5.0, depth=10) == "2× Ø5 ↧10"
    assert hole_callout(2, 4.2, thread="M5", depth=10, thread_depth=8) == "2× M5 ↧8"
    assert hole_callout(3, 3.4, through=True, head={"kind": "countersink", "diameter": 6.3, "angle": 90}) == \
        "3× Ø3.4 THRU ⌵ Ø6.3 × 90°"
    assert thread_label("M5x0.8", "ISOMetricProfile") == "M5"
    assert thread_label("M8x1", "ISOMetricFineProfile") == "M8×1"
    assert thread_label("None") == "" and thread_label("1/4-20 UNC") == "1/4-20 UNC"


def test_group_holes():
    z, y = (0.0, 0.0, -1.0), (0.0, 1.0, 0.0)
    holes = [{"axis": z, "point": (x, 10.0, 8.0), "diameter": 6.6, "through": True,
              "head": {"kind": "counterbore", "diameter": 11.0, "depth": 4.0}} for x in (12, 68)]
    holes += [{"axis": (0.0, 0.0, 1.0), "point": (40.0, 30.0, 0.0), "diameter": 6.6, "through": True,
               "head": {"kind": "counterbore", "diameter": 11.0, "depth": 4.0}}]
    holes += [{"axis": y, "point": (x, 42.0, 28.0), "diameter": 5.5, "through": True} for x in (25, 55)]
    holes += [{"axis": z, "point": (40.0, 10.0, 8.0), "diameter": 5.5, "depth": 10.0, "through": False}]
    groups = group_holes(holes)
    assert [g["callout"] for g in groups] == ["3× Ø6.6 THRU ⌴ Ø11 ↧4", "2× Ø5.5 THRU", "Ø5.5 ↧10"]
    assert groups[0]["axis"] == (0.0, 0.0, 1.0)  # opposite directions are one axis


def test_copilot_holes_metadata():
    text = '[{"positions": [[1, 2, 3], [4, 5, 6]], "size": "M3", "kind": "tapped"}, {"kind": "plain"}, 7]'
    entries = parse_copilot_holes(text)
    assert len(entries) == 1 and entries[0]["positions"] == [(1.0, 2.0, 3.0), (4.0, 5.0, 6.0)]
    assert parse_copilot_holes("not json") == [] and parse_copilot_holes('{"position": [0, 0, 0]}')


def test_dxf_entity_counts():
    dxf = "\n".join(["0", "SECTION", "2", "HEADER", "0", "ENDSEC", "0", "SECTION", "2", "ENTITIES",
                     "0", "LINE", "8", "0", "10", "0.0", "0", "ARC", "40", "5.0", "0", "LINE", "8", "0",
                     "0", "DIMENSION", "1", "4× Ø3.4", "0", "ENDSEC", "0", "EOF"])
    assert dxf_entity_counts(dxf) == {"LINE": 2, "ARC": 1, "DIMENSION": 1}
    assert dxf_entity_counts("") == {}


def test_view_axes():
    x, y, d = view_axes((0, -1, 0), (1, 0, 0))
    assert y == pytest.approx((0, 0, 1))  # front view: Z up
    x, y, d = view_axes((1, -1, 1), (1, 1, 0))
    assert y[2] > 0.8 and abs(x[2]) < 1e-12  # isometric: Z up, X horizontal


def test_drawing_tools_are_registered():
    reg = build_registry()
    for name in ("create_drawing", "add_dimensions", "add_section_view", "add_detail_view", "set_tolerance",
                 "update_drawing", "export_drawing", "get_drawing_info"):
        assert name in reg
    assert reg.get("create_drawing").mutates and reg.get("add_dimensions").mutates
    assert reg.get("add_section_view").mutates and reg.get("add_detail_view").mutates
    assert reg.get("set_tolerance").mutates and reg.get("update_drawing").mutates
    assert not reg.get("export_drawing").mutates and not reg.get("get_drawing_info").mutates
    assert not any(reg.get(n).requires_gui for n in ("create_drawing", "export_drawing"))
