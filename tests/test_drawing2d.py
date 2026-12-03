"""2D drawings without FreeCAD: geometry, the DXF and SVG writers and readers."""

import math
import os

import pytest

from cad_copilot.drawing2d import read_drawing
from cad_copilot.drawing2d.dxf import DxfError, dxf_counts, read_dxf, write_dxf
from cad_copilot.drawing2d.geometry import (
    TAU,
    _seg_dist,
    Affine,
    Arc,
    Circle,
    Ellipse,
    Line,
    Spline,
    analyze,
    arc_from_bulge,
    bbox,
    bezier,
    bezier_segments,
    chain,
    clamp_spline,
    counts,
    dedupe,
    dist,
    ellipse_axes,
    ellipse_point,
    end_point,
    fit_arcs,
    make_arc,
    make_ellipse,
    mid_point,
    sample,
    snap_endpoints,
    spline_point,
    start_point,
    transform,
)
from cad_copilot.drawing2d.svg import SvgError, parse_path, parse_transform, read_svg, svg_arc, write_svg

FIXTURES = os.path.join(os.path.dirname(__file__), "freecad", "fixtures")
PI = math.pi


def close(a, b, tol=1e-9):
    return abs(a[0] - b[0]) <= tol and abs(a[1] - b[1]) <= tol


def dxf_tags(text):
    """A minimal DXF reader, independent of the one under test: (code, value) pairs."""
    lines = text.splitlines()
    return [(int(lines[i]), lines[i + 1].strip()) for i in range(0, len(lines) - 1, 2)]


def dxf_entities(text):
    """{type: [ {code: value} ]} for the ENTITIES section, using :func:`dxf_tags`."""
    tags = dxf_tags(text)
    start = tags.index((2, "ENTITIES"))
    out, cur = {}, None
    for code, value in tags[start + 1:]:
        if code == 0:
            if value == "ENDSEC":
                break
            cur = {}
            out.setdefault(value, []).append(cur)
        else:
            cur[code] = value
    return out


def ellipse_distance(p, a, b):
    """Distance from ``p`` to the ellipse x^2/a^2 + y^2/b^2 = 1 (Newton on the foot point)."""
    x, y = p
    t = math.atan2(y * a, x * b)
    for _ in range(50):
        f = (b * b - a * a) * math.sin(t) * math.cos(t) + a * x * math.sin(t) - b * y * math.cos(t)
        df = (b * b - a * a) * math.cos(2 * t) + a * x * math.cos(t) + b * y * math.sin(t)
        if df == 0:
            break
        t -= f / df
    return dist(p, (a * math.cos(t), b * math.sin(t)))


def off_curve(p, e, _cache={}):
    """Distance from point ``p`` to entity ``e``."""
    if isinstance(e, Line):
        return _seg_dist(p, e.start, e.end)
    if isinstance(e, Circle):
        return abs(dist(p, e.center) - e.radius)
    if isinstance(e, Arc):
        a = math.atan2(p[1] - e.center[1], p[0] - e.center[0])
        if (a - e.start_angle) % TAU <= e.end_angle - e.start_angle:
            return abs(dist(p, e.center) - e.radius)
        return min(dist(p, start_point(e)), dist(p, end_point(e)))
    if id(e) not in _cache:
        _cache[id(e)] = (e, sample(e, 1e-6))
    pts = _cache[id(e)][1]
    return min(_seg_dist(p, a, b) for a, b in zip(pts, pts[1:]))


def header_var(text, name):
    tags = dxf_tags(text)
    i = tags.index((9, name))
    return tags[i + 1][1]


# ----------------------------------------------------------------------
# geometry
# ----------------------------------------------------------------------

def test_arcs_are_normalised():
    a = make_arc((0, 0), 2, -PI / 2, PI / 2)
    assert isinstance(a, Arc) and a.start_angle == pytest.approx(1.5 * PI) and a.end_angle == pytest.approx(2.5 * PI)
    assert isinstance(make_arc((0, 0), 2, 0, 2 * PI), Circle)
    assert make_arc((0, 0), 2, 1.0, 1.0) is None and make_arc((0, 0), 0, 0, 1) is None
    # positive bulge: counter-clockwise from the start; a semicircle below the chord
    low = arc_from_bulge((0, 0), (10, 0), 1.0)
    assert close(low.center, (5, 0)) and low.radius == pytest.approx(5) and close(mid_point(low), (5, -5))
    high = arc_from_bulge((0, 0), (10, 0), -1.0)
    assert close(mid_point(high), (5, 5))
    quarter = arc_from_bulge((5, 0), (10, 5), math.tan(PI / 8))
    assert close(quarter.center, (5, 5)) and close(start_point(quarter), (5, 0)) and close(end_point(quarter), (10, 5))
    assert isinstance(arc_from_bulge((0, 0), (1, 1), 0.0), Line)


def test_transforms_keep_circles_and_handle_mirroring():
    arc = make_arc((1, 0), 2, 0, PI / 2, "CUT")
    mirrored = transform(arc, Affine(-1, 0, 0, 1))
    assert isinstance(mirrored, Arc) and mirrored.layer == "CUT"
    ends = {tuple(round(c, 9) for c in p) for p in (start_point(mirrored), end_point(mirrored))}
    assert ends == {(-3.0, 0.0), (-1.0, 2.0)}
    assert mirrored.end_angle - mirrored.start_angle == pytest.approx(PI / 2)
    rotated = transform(Circle((1, 0), 1), Affine.rotate(90) @ Affine.scale(3))
    assert isinstance(rotated, Circle) and close(rotated.center, (0, 3)) and rotated.radius == pytest.approx(3)
    stretched = transform(Circle((0, 0), 1), Affine.scale(2, 1))
    assert isinstance(stretched, Ellipse)
    major, minor, _ = ellipse_axes(transform(Circle((0, 0), 1), Affine.skew_x(30)))
    assert math.hypot(*major) * math.hypot(*minor) == pytest.approx(1.0)  # area is kept by a shear
    assert transform(Circle((0, 0), 1), Affine.scale(0, 1)) is None


def test_ellipses_run_counter_clockwise_and_report_axes():
    e = make_ellipse((0, 0), (0, 2), (-4, 0), 0, PI / 2)  # conjugate diameters, already CCW
    major, minor, shift = ellipse_axes(e)
    assert math.hypot(*major) == pytest.approx(4) and math.hypot(*minor) == pytest.approx(2)
    for t in (0.0, 0.3, PI / 2):
        p = ellipse_point(e, t)
        q = (major[0] * math.cos(t - shift) + minor[0] * math.sin(t - shift),
             major[1] * math.cos(t - shift) + minor[1] * math.sin(t - shift))
        assert close(p, q)
    cw = make_ellipse((0, 0), (4, 0), (0, -2), 0, PI / 2)  # clockwise input is flipped
    assert cw.v[1] > 0 and close(start_point(cw), (0, -2)) and close(end_point(cw), (4, 0))
    assert isinstance(make_ellipse((0, 0), (3, 0), (0, 3), 0, 1), Arc)
    box = bbox([make_ellipse((1, 1), (4, 0), (0, 2))])
    assert box == pytest.approx((-3, -1, 5, 3))


def test_splines_clamp_and_split_into_beziers():
    poles = [(0, 0), (1, 2), (3, 3), (5, 0), (6, 2)]
    uniform = Spline(3, poles, [float(k) for k in range(9)])
    clamped = clamp_spline(3, poles, list(range(9)))
    assert clamped.knots[:4] == [3.0] * 4 and clamped.knots[-4:] == [5.0] * 4
    for t in (3.0, 3.5, 4.0, 4.9, 5.0):
        assert close(spline_point(uniform, t), spline_point(clamped, t))
    assert close(start_point(clamped), spline_point(uniform, 3.0))
    w = math.sqrt(0.5)
    quarter = Spline(2, [(1, 0), (1, 1), (0, 1)], [0, 0, 0, 1, 1, 1], [1, w, 1])
    assert all(math.hypot(*spline_point(quarter, t)) == pytest.approx(1) for t in (0.1, 0.5, 0.8))
    two = Spline(3, poles, [0, 0, 0, 0, 1, 2, 2, 2, 2])
    segs = bezier_segments(two)
    assert len(segs) == 2 and segs[0][0] == (0, 0) and segs[1][-1] == (6, 2)
    for seg, t in ((segs[0], 0.5), (segs[1], 1.5)):
        b = bezier(seg)
        assert close(spline_point(b, 0.5), spline_point(two, t))


def test_fit_arcs_stays_within_tolerance():
    circle_pts = sample(make_arc((1, 1), 10, 0.3, 2.5), 1e-4)
    fitted = fit_arcs(circle_pts, 1e-3)
    assert len(fitted) == 1 and isinstance(fitted[0], Arc) and fitted[0].radius == pytest.approx(10)
    assert fit_arcs([(0, 0), (1, 1e-6), (2, 0), (3, 0)], 1e-3) == [Line((0, 0), (3, 0))]
    ell = make_ellipse((0, 0), (10, 0), (0, 4))
    arcs = fit_arcs(sample(ell, 0.001), 0.01)
    assert set(counts(arcs)) == {"arcs"} and len(arcs) < 40
    for a, b in zip(arcs, arcs[1:] + arcs[:1]):
        assert close(end_point(a), start_point(b), 1e-9)  # pieces join
    worst = max(ellipse_distance(p, 10, 4) for a in arcs for p in sample(a, 1e-4))
    assert worst <= 0.0105


def test_snap_closes_small_gaps_and_analyze_reports_large_ones():
    shapes = [Line((0, 0), (10, 0)), make_arc((10, 5), 5, -PI / 2, 0), Line((15, 5.004), (15, 20)),
              Line((15, 20), (0, 20.3)), Line((0, 20), (0, 0)), Circle((5, 5), 1)]
    before = analyze(shapes, 0.01, 1.0)
    assert before["closed"] == 1 and before["open"] == 1
    snapped = snap_endpoints(shapes, 0.01)
    assert end_point(snapped[1]) == snapped[2].start  # the 0.004 mm gap is closed exactly
    info = analyze(snapped, 0.01, 1.0)
    assert info["closed"] == 1 and info["open"] == 1 and len(info["gaps"]) == 1
    a, b, d = info["gaps"][0]
    assert d == pytest.approx(0.3) and {a, b} == {(0, 20.3), (0, 20)}
    branched = analyze([Line((0, 0), (1, 0)), Line((1, 0), (2, 0)), Line((1, 0), (1, 1))], 1e-6, 1.0)
    assert branched["branched"] == 1 and branched["branch_points"] == [(1, 0)]
    runs = chain(snapped, 0.01)
    assert sorted((len(segs), closed) for segs, closed in runs) == [(1, True), (5, False)]


# ----------------------------------------------------------------------
# DXF
# ----------------------------------------------------------------------

def test_dxf_writer_entities_units_and_layers():
    ents = [Line((0, 0), (40, 0), "CUT"), make_arc((35, 30), 5, 0, PI / 2, "CUT"), Circle((20, 15), 3, "CUT"),
            make_arc((0, 0), 2, -PI / 4, PI / 4, "CUT"), make_ellipse((10, 10), (4, 0), (0, 2), 0, PI, "CUT")]
    text = write_dxf(ents, {"CUT": {"color": 1}}, comment="test")
    assert header_var(text, "$ACADVER") == "AC1009" and header_var(text, "$INSUNITS") == "4"
    found = dxf_entities(text)
    assert set(found) == {"LINE", "ARC", "CIRCLE", "POLYLINE", "VERTEX", "SEQEND"}
    assert found["LINE"][0] == {8: "CUT", 10: "0", 20: "0", 30: "0", 11: "40", 21: "0", 31: "0"}
    assert found["CIRCLE"][0] == {8: "CUT", 10: "20", 20: "15", 30: "0", 40: "3"}
    assert [(a[50], a[51]) for a in found["ARC"]] == [("0", "90"), ("315", "45")]  # degrees, counter-clockwise
    assert all(v[8] == "CUT" for v in found["VERTEX"])
    tags = dxf_tags(text)
    layers = [tags[i + 1][1] for i, t in enumerate(tags) if t == (0, "LAYER")]
    assert layers == ["0", "CUT"] and (62, "1") in tags
    assert dxf_counts(ents) == {"LINE": 1, "ARC": 2, "CIRCLE": 1, "POLYLINE": 1}
    hidden = write_dxf([Line((0, 0), (1, 0), "HIDDEN")], {"HIDDEN": {"color": 8, "linetype": "DASHED"}})
    assert (2, "DASHED") in dxf_tags(hidden) and (6, "DASHED") in dxf_tags(hidden)


def test_dxf_round_trip():
    ents = [Line((0, 0), (40, 0), "CUT"), make_arc((35, 30), 5, 0.1, 1.2, "CUT"), Circle((20.123456, 15), 3, "HOLES")]
    d = read_dxf(write_dxf(ents).encode())
    assert d.unit.startswith("mm") and d.unit_from_file and d.layers == {"CUT": 2, "HOLES": 1}
    for a, b in zip(ents, d.entities):
        assert type(a) is type(b) and a.layer == b.layer
        for p, q in ((start_point(a), start_point(b)), (end_point(a), end_point(b)), (mid_point(a), mid_point(b))):
            assert close(p, q, 1e-8)


DXF_FEATURES = """\
0\nSECTION\n2\nHEADER\n9\n$INSUNITS\n70\n1\n0\nENDSEC
0\nSECTION\n2\nTABLES\n0\nTABLE\n2\nLAYER\n70\n3
0\nLAYER\n2\nOFF\n70\n0\n62\n-7\n0\nLAYER\n2\nFROZEN\n70\n1\n62\n7\n0\nENDTAB\n0\nENDSEC
0\nSECTION\n2\nBLOCKS
0\nBLOCK\n8\n0\n2\nINNER\n70\n0\n10\n0\n20\n0\n30\n0
0\nLINE\n8\n0\n10\n0\n20\n0\n30\n0\n11\n1\n21\n0\n31\n0
0\nENDBLK\n8\n0
0\nBLOCK\n8\n0\n2\nOUTER\n70\n0\n10\n0\n20\n0\n30\n0
0\nINSERT\n8\n0\n2\nINNER\n10\n0\n20\n1\n30\n0
0\nCIRCLE\n8\nKEEP\n10\n0\n20\n0\n30\n0\n40\n0.5
0\nENDBLK\n8\n0
0\nENDSEC
0\nSECTION\n2\nENTITIES
0\nLWPOLYLINE\n8\nPOLY\n90\n3\n70\n1\n10\n0\n20\n0\n42\n1.0\n10\n2\n20\n0\n10\n2\n20\n2
0\nPOLYLINE\n8\nOLD\n66\n1\n10\n0\n20\n0\n30\n0\n70\n1
0\nVERTEX\n8\nOLD\n10\n10\n20\n0\n30\n0
0\nVERTEX\n8\nOLD\n10\n12\n20\n0\n30\n0\n42\n-1.0
0\nVERTEX\n8\nOLD\n10\n12\n20\n2\n30\n0
0\nVERTEX\n8\nOLD\n10\n99\n20\n99\n30\n0\n70\n16
0\nSEQEND\n8\nOLD
0\nARC\n8\nMIRROR\n10\n-5\n20\n0\n30\n0\n40\n1\n50\n0\n51\n90\n210\n0\n220\n0\n230\n-1
0\nELLIPSE\n8\nELL\n10\n0\n20\n10\n30\n0\n11\n2\n21\n0\n31\n0\n40\n0.5\n41\n0\n42\n3.141592653589793
0\nSPLINE\n8\nSPL\n70\n8\n71\n3\n72\n9\n73\n5\n40\n0\n40\n1\n40\n2\n40\n3\n40\n4\n40\n5\n40\n6\n40\n7\n40\n8
10\n0\n20\n0\n30\n0\n10\n1\n20\n2\n30\n0\n10\n3\n20\n3\n30\n0\n10\n5\n20\n0\n30\n0\n10\n6\n20\n2\n30\n0
0\nINSERT\n8\nBLK\n2\nOUTER\n10\n20\n20\n0\n30\n0\n41\n2\n42\n2\n50\n90\n70\n2\n71\n1\n44\n5\n45\n0
0\nLINE\n8\nOFF\n10\n0\n20\n0\n30\n0\n11\n1\n21\n1\n31\n0
0\nLINE\n8\nFROZEN\n10\n0\n20\n0\n30\n0\n11\n1\n21\n1\n31\n0
0\nLINE\n8\nPAPER\n67\n1\n10\n0\n20\n0\n30\n0\n11\n1\n21\n1\n31\n0
0\nMTEXT\n8\nNOTE\n10\n0\n20\n0\n30\n0\n1\nhello
0\nHATCH\n8\nNOTE
0\nENDSEC\n0\nEOF
"""


def test_dxf_reader_entities_blocks_and_units():
    d = read_dxf(DXF_FEATURES.replace("\n", "\r\n").encode())
    assert d.unit == "inch ($INSUNITS = 1)" and d.scale == 25.4
    assert sorted(d.hidden_layers) == ["FROZEN", "OFF"]
    assert d.skipped == {"paper space": 1, "text (MTEXT)": 1, "HATCH": 1}
    by_layer = {}
    for e in d.entities:
        by_layer.setdefault(e.layer, []).append(e)
    mm = 25.4
    poly = by_layer["POLY"]
    assert [type(e).__name__ for e in poly] == ["Arc", "Line", "Line"]
    assert close(poly[0].center, (mm, 0)) and close(mid_point(poly[0]), (mm, -mm))
    old = by_layer["OLD"]  # the frame control point (vertex flag 16) is not part of the curve
    assert [type(e).__name__ for e in old] == ["Line", "Arc", "Line"]
    assert close(mid_point(old[1]), (11 * mm, mm))  # negative bulge: clockwise from (12, 0) to (12, 2)
    mirror = by_layer["MIRROR"][0]  # extrusion (0, 0, -1): OCS x is world -x
    assert close(mirror.center, (5 * mm, 0)) and {tuple(round(c, 6) for c in p) for p in
                                                   (start_point(mirror), end_point(mirror))} == {(4 * mm, 0), (5 * mm, mm)}
    ell = by_layer["ELL"][0]
    assert isinstance(ell, Ellipse) and close(start_point(ell), (2 * mm, 10 * mm)) and close(mid_point(ell), (0, 11 * mm))
    spl = by_layer["SPL"][0]  # uniform knots: clamped to the same curve
    assert isinstance(spl, Spline) and spl.knots[:4] == [3.0] * 4
    assert close(start_point(spl), (7 / 6 * mm, 11 / 6 * mm))
    # MINSERT: 2 columns 5 in apart (spacing is not scaled), block scaled 2 and rotated 90 degrees;
    # entities on layer 0 take the INSERT's layer
    blk = by_layer["BLK"]
    assert sorted(type(e).__name__ for e in blk) == ["Line", "Line"] and len(by_layer["KEEP"]) == 2
    lines = sorted((tuple(round(c / mm, 6) for c in e.start), tuple(round(c / mm, 6) for c in e.end)) for e in blk)
    assert lines == [((18.0, 0.0), (18.0, 2.0)), ((18.0, 5.0), (18.0, 7.0))]
    circles = sorted(tuple(round(c / mm, 6) for c in e.center) for e in by_layer["KEEP"])
    assert circles == [(20.0, 0.0), (20.0, 5.0)] and by_layer["KEEP"][0].radius == pytest.approx(mm)
    assert d.layers["OFF"] == 1 and d.layers["FROZEN"] == 1


def test_dxf_reader_rejects_other_files():
    with pytest.raises(DxfError, match="binary"):
        read_dxf(b"AutoCAD Binary DXF\r\n\x1a\x00rest")
    with pytest.raises(DxfError, match="group code"):
        read_dxf(b"<svg></svg>\nmore\n")
    with pytest.raises(DxfError, match="ENTITIES"):
        read_dxf(b"0\nSECTION\n2\nHEADER\n0\nENDSEC\n0\nEOF\n")
    d = read_dxf(b"0\nSECTION\n2\nENTITIES\n0\nLINE\n8\n0\n10\n0\n20\n0\n11\n1\n21\n0\n0\nENDSEC\n0\nEOF\n")
    assert not d.unit_from_file and d.scale == 1.0 and "assumed" in d.unit


def test_dxf_fixtures():
    plate = read_drawing(os.path.join(FIXTURES, "plate.dxf"))
    assert plate.layers == {"CUT": 12, "HOLES": 4, "CONSTRUCTION": 1} and plate.hidden_layers == ["CONSTRUCTION"]
    assert plate.skipped == {"text (TEXT)": 1, "POINT": 1}
    visible = [e for e in plate.entities if e.layer != "CONSTRUCTION"]
    assert counts(visible) == {"lines": 6, "arcs": 6, "circles": 4}
    assert analyze(visible, 0.01, 1.0)["closed"] == 6
    bracket = read_drawing(os.path.join(FIXTURES, "bracket_inch.dxf"))
    assert bracket.scale == 25.4 and bbox(bracket.entities) == pytest.approx((0, 0, 76.2, 50.8))
    holes = sorted(tuple(round(c, 6) for c in e.center) for e in bracket.entities if isinstance(e, Circle))
    assert holes == [(12.7, 12.7), (12.7, 38.1), (63.5, 12.7)]
    assert analyze(bracket.entities, 0.01, 1.0)["closed"] == 4


# ----------------------------------------------------------------------
# SVG
# ----------------------------------------------------------------------

def test_svg_writer():
    ents = [Line((0, 0), (40, 0), "CUT"), Line((40, 0), (40, 25), "CUT"), make_arc((35, 25), 5, 0, PI / 2, "CUT"),
            Line((35, 30), (0, 30), "CUT"), Line((0, 30), (0, 0), "CUT"), Circle((20, 15), 3, "CUT"),
            Line((5, 5), (10, 5), "HIDDEN")]
    svg = write_svg(ents, {"CUT": {"color": "#ff0000"}, "HIDDEN": {"color": "#808080", "dashed": True}})
    assert 'width="40mm" height="30mm" viewBox="0 -30 40 30"' in svg
    assert '<circle cx="20" cy="-15" r="3"/>' in svg
    assert 'inkscape:label="CUT"' in svg and 'stroke="#ff0000"' in svg and "stroke-dasharray" in svg
    assert svg.count("<path") == 2 and " Z" in svg  # the outline is one closed path
    assert "A 5 5 0 0 0 35 -30" in svg or "A 5 5 0 0 1 40 -25" in svg


def test_svg_round_trip_is_exact():
    spline = clamp_spline(3, [(0, 30), (5, 40), (10, 35), (15, 45), (20, 30)], [0, 0, 0, 0, 0.5, 1, 1, 1, 1])
    ents = [Line((0, 0), (40, 0), "CUT"), make_arc((35, 30), 5, 0.2, 2.0, "CUT"), Circle((20, 15), 5, "CUT"),
            make_ellipse((10, 10), (4, 1), (-0.5, 2), 0.3, 4.0, "CUT"), spline]
    spline.layer = "ENG"
    d = read_svg(write_svg(ents).encode())
    assert d.unit_from_file and d.scale == pytest.approx(1.0) and set(d.layers) == {"CUT", "ENG"}
    for original in ents:
        for p in sample(original, 0.01):  # every point of the original lies on a re-read curve
            assert min(off_curve(p, e) for e in d.entities) < 1e-5
    arc = next(e for e in d.entities if isinstance(e, Arc))
    assert close(arc.center, (35, 30), 1e-6) and arc.radius == pytest.approx(5, abs=1e-6)
    assert next(e for e in d.entities if isinstance(e, Spline)).poles[0] == pytest.approx((0, 30))


def test_svg_path_commands():
    ents, complete = parse_path("M10,10 h20 v5 H10 z m 0 10 l5 5 5-5 "
                                "C 0 0 1 1 2 0 S 4 -1 5 0 Q 6 1 7 0 T 9 0 "
                                "a5 5 0 1010 0 A 3 3 0 0 0 30 20 1e1 1e1 0 0 1 50 20")
    assert complete
    kinds = [type(e).__name__ for e in ents]
    assert kinds == ["Line"] * 4 + ["Line"] * 2 + ["Spline"] * 4 + ["Arc", "Arc", "Arc"]
    assert ents[3].end == (10, 10)  # z closes the subpath
    assert ents[4].start == (10, 20) and ents[5].end == (20, 20)  # relative after m, implicit l
    s_curve = ents[7]  # S reflects the previous control point
    assert s_curve.poles[1] == (3, -1)
    t_curve = ents[9]  # T reflects the previous quadratic control point
    assert t_curve.poles[1] == (8, -1)
    big = ents[10]  # large-arc flag set, flags written without separators
    assert big.end_angle - big.start_angle == pytest.approx(PI)
    bad, complete = parse_path("M 0 0 L 10 0 L 5 x 7")
    assert not complete and len(bad) == 1
    flat = svg_arc((0, 0), (10, 0), 0, 5, 0, False, True)
    assert isinstance(flat, Line)
    scaled = svg_arc((0, 0), (10, 0), 1, 1, 0, False, True)  # radius too small: scaled up to a semicircle
    assert scaled.radius == pytest.approx(5)


def test_svg_transforms_units_and_layers():
    t = parse_transform("translate(10,20) rotate(90) scale(2 3) matrix(1 0 0 1 1 1) skewX(0)")
    assert t.apply((1, 1)) == pytest.approx((10 - 3 * 2, 20 + 2 * 2))
    assert parse_transform("rotate(90, 5, 5)").apply((5, 0)) == pytest.approx((10, 5))
    svg = b"""<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink" width="2in" height="1in">
      <defs><symbol id="s"><line x1="0" y1="0" x2="10" y2="0"/></symbol></defs>
      <g id="parts" transform="translate(96 0)">
        <rect x="0" y="0" width="48" height="24" rx="4"/>
        <polygon points="0,48 10,48 10,58"/>
        <use xlink:href="#s" y="80"/>
        <ellipse cx="20" cy="70" rx="8" ry="4" transform="rotate(30 20 70)"/>
      </g>
      <g id="hidden" style="display:none"><circle r="5"/></g>
      <text>label</text><image href="x.png"/>
    </svg>"""
    d = read_svg(svg)  # no viewBox: user units are CSS px, and the page is 2 x 1 in
    assert d.unit_from_file and d.scale == pytest.approx(25.4 / 96)
    assert d.layers == {"parts": 4 + 4 + 3 + 1 + 1} and d.skipped == {"text": 1, "image": 1}
    box = bbox(d.entities[:8])  # the rounded rectangle: 4 corner arcs and 4 sides
    assert box == pytest.approx((25.4, 25.4 - 24 * 25.4 / 96, 25.4 + 48 * 25.4 / 96, 25.4), abs=1e-9)
    assert sum(isinstance(e, Arc) for e in d.entities) == 4  # rounded corners (rx = ry)
    assert sum(isinstance(e, Ellipse) for e in d.entities) == 1
    inkscape = read_svg(open(os.path.join(FIXTURES, "outline.svg"), "rb").read())
    assert inkscape.unit_from_file and inkscape.layers == {"Cut": 10} and inkscape.skipped == {"text": 1}
    assert bbox(inkscape.entities) == pytest.approx((5, 5, 55, 35))
    holes = sorted(e.center for e in inkscape.entities if isinstance(e, Circle))
    assert holes == [pytest.approx((15, 20)), pytest.approx((45, 20))]


ILLUSTRATOR = b"""<?xml version="1.0" encoding="utf-8"?>
<!-- Generator: Adobe Illustrator 27.0.0, SVG Export Plug-In . SVG Version: 6.00 Build 0)  -->
<!DOCTYPE svg PUBLIC "-//W3C//DTD SVG 1.1//EN" "http://www.w3.org/Graphics/SVG/1.1/DTD/svg11.dtd" [
	<!ENTITY ns_extend "http://ns.adobe.com/Extensibility/1.0/">
	<!ENTITY ns_svg "http://www.w3.org/2000/svg">
	<!ENTITY ns_xlink "http://www.w3.org/1999/xlink">
]>
<svg version="1.1" xmlns="&ns_svg;" xmlns:xlink="&ns_xlink;" x="0px" y="0px" width="283.465px" height="141.732px"
	 viewBox="0 0 283.465 141.732">
<rect x="0" y="0" fill="none" stroke="#000" width="283.465" height="141.732"/>
</svg>
"""


def test_svg_from_illustrator_uses_points():
    d = read_svg(ILLUSTRATOR)  # simple namespace entities are fine; "px" means 1/72 in here
    assert not d.unit_from_file and d.unit.startswith("pt") and d.scale == pytest.approx(25.4 / 72)
    assert bbox(d.entities) == pytest.approx((0, 0, 100, 50), abs=1e-3)


def test_svg_rejects_unsafe_or_invalid_files():
    for bomb in (b'<!DOCTYPE svg [<!ENTITY a "aaaa"><!ENTITY b "&a;&a;&a;">]><svg xmlns="http://www.w3.org/2000/svg">&b;</svg>',
                 b'<!DOCTYPE svg [<!ENTITY x SYSTEM "file:///etc/passwd">]><svg xmlns="http://www.w3.org/2000/svg">&x;</svg>',
                 b'<!DOCTYPE svg [<!ENTITY % p "x">]><svg xmlns="http://www.w3.org/2000/svg"/>'):
        with pytest.raises(SvgError, match="entities"):
            read_svg(bomb)
    with pytest.raises(SvgError, match="not a valid SVG"):
        read_svg(b"<svg")
    with pytest.raises(SvgError, match="root element"):
        read_svg(b"<html></html>")


def test_damaged_files_are_read_safely():
    import time

    d = read_dxf(b"0\nSECTION\n2\nENTITIES\n0\nCIRCLE\n8\n0\n10\ninf\n20\n0\n40\n1\n"
                 b"0\nLINE\n8\n0\n10\n0\n20\n1e300\n11\n1\n21\n0\n0\nLINE\n8\n0\n10\n0\n20\n0\n11\n1\n21\n0\n"
                 b"0\nINSERT\n8\n0\n2\nNONE\n70\ninf\n0\nENDSEC\n0\nEOF\n")
    assert len(d.entities) == 1 and d.skipped["curve with invalid numbers"] == 2
    blocks = (b"0\nSECTION\n2\nBLOCKS\n0\nBLOCK\n2\nB\n10\n0\n20\n0\n0\nLINE\n8\n0\n10\n0\n20\n0\n11\n1\n21\n0\n"
              b"0\nENDBLK\n0\nENDSEC\n")
    start = time.time()  # a billion x billion array stops at the entity limit
    d = read_dxf(blocks + b"0\nSECTION\n2\nENTITIES\n0\nINSERT\n8\n0\n2\nB\n70\n1000000000\n71\n1000000000\n"
                 b"44\n2\n45\n2\n0\nENDSEC\n0\nEOF\n")
    assert len(d.entities) == 200000 and "more than 200000" in d.notes[0] and time.time() - start < 30
    assert len(sample(Circle((0, 0), 1e14), 1e-3)) <= 100001
    with pytest.raises(SvgError):
        read_svg(b'<?xml version="1.0" encoding="UTF-0"?><svg xmlns="http://www.w3.org/2000/svg"/>')
    d = read_svg(b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 10 10"><path d="M0 0 A 1e-200 1e-200 0 0 1 5 5"/>'
                 b'<circle cx="1e400" cy="0" r="1"/></svg>')
    assert [type(e).__name__ for e in d.entities] == ["Line"] and d.skipped == {"curve with invalid numbers": 1}


def test_self_referencing_svg_and_dxf_files_stop():
    import time

    start = time.time()
    loop = read_svg(b'<svg xmlns="http://www.w3.org/2000/svg"><g id="g"><line x1="0" y1="0" x2="1" y2="0"/>'
                    b'<use href="#g"/><use href="#g"/></g></svg>')
    assert loop.skipped == {"use that refers to itself": 2} and len(loop.entities) == 1
    fan = b"".join(b'<g id="g%d"><use href="#g%d"/><use href="#g%d"/><use href="#g%d"/></g>' % (i + 1, i, i, i)
                   for i in range(20))  # 3^20 copies without a cycle: stops at the curve limit
    deep = read_svg(b'<svg xmlns="http://www.w3.org/2000/svg"><defs><line id="g0" x1="0" y1="0" x2="1" y2="0"/>' + fan
                    + b'</defs><use href="#g20"/></svg>')
    assert len(deep.entities) == 200000 and "more than 200000 curves" in deep.notes[0]
    head = b"0\nSECTION\n2\nBLOCKS\n0\nBLOCK\n2\nA\n10\n0\n20\n0\n"
    tail = b"0\nENDBLK\n0\nENDSEC\n0\nSECTION\n2\nENTITIES\n0\nINSERT\n2\nA\n%s0\nENDSEC\n0\nEOF\n"
    nested = read_dxf(head + b"0\nINSERT\n2\nA\n" * 10 + tail % b"")
    assert nested.skipped == {"block that contains itself": 10} and nested.entities == []
    empty = read_dxf(head + tail % b"70\n30000\n71\n30000\n")  # 9e8 copies of nothing
    assert empty.entities == [] and empty.notes == []
    text = read_dxf(head + b"0\nTEXT\n8\n0\n1\nx\n" + tail % b"70\n30000\n71\n30000\n")
    assert "too many copies" in text.notes[0]
    assert time.time() - start < 30


def test_svg_writer_draws_rational_and_high_degree_splines():
    quarter = Spline(2, [(0, 10), (10, 10), (10, 0)], [0, 0, 0, 1, 1, 1], [1, math.sqrt(0.5), 1])  # clockwise
    s_curve = Spline(4, [(0, 0), (10, 20), (20, 0), (30, -20), (40, 0)], [0] * 5 + [1] * 5)
    for curve in (quarter, s_curve):
        box = bbox([curve])
        curve = transform(curve, Affine.translate(-box[0], -box[1]))  # the page starts at the bounding box
        back = read_svg(write_svg([curve]).encode()).entities
        assert set(counts(back)) == {"arcs"}
        assert max(min(off_curve(p, e) for e in back) for p in sample(curve, 0.002)) < 0.011


def test_ellipse_bbox_dedupe_and_nearly_closed_splines():
    # DXF end parameter below the start: the parameters run past 3 pi
    arc = make_ellipse((0, 0), (-10, 1), (-0.5, -5), 5.5, 4.0 + TAU)
    pts = sample(arc, 1e-5)
    assert bbox([arc]) == pytest.approx((min(p[0] for p in pts), min(p[1] for p in pts),
                                         max(p[0] for p in pts), max(p[1] for p in pts)), abs=1e-4)
    wide, round_ = make_ellipse((50, 50), (40, 0), (0, 20)), make_ellipse((50, 50), (40, 0), (0, 35))
    assert len(dedupe([wide, round_, make_ellipse((50, 50), (-40, 0), (0, -20))])) == 2
    s1 = Spline(2, [(0, 0), (5, 5), (10, 0)], [0, 0, 0, 1, 1, 1])
    s2 = Spline(2, [(0, 0), (5, 9), (10, 0)], [0, 0, 0, 1, 1, 1])
    assert len(dedupe([s1, s2, Spline(2, [(10, 0), (5, 5), (0, 0)], [0, 0, 0, 1, 1, 1])])) == 2
    loop = Spline(3, [(0, 0), (10, 10), (20, 0), (0.003, 0.004)], [0] * 4 + [1] * 4)
    closed = snap_endpoints([loop], 0.01)[0]
    assert closed.poles[-1] == closed.poles[0] and start_point(closed) == end_point(closed)
