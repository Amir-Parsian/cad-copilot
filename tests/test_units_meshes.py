"""Lengths with units, inch callouts and the pure mesh helpers (no FreeCAD needed)."""

import math

import pytest

from cad_copilot.tools import build_registry
from cad_copilot.tools.drawing_geometry import group_holes, hole_callout, thread_label
from cad_copilot.tools.mesh_tools import mesh_mass_properties, open_edges, signed_volume
from cad_copilot.tools.registry import Measured, SchemaError, validate
from cad_copilot.tools.units import fmt_inch, fmt_inch_auto, parse_length, parse_number, parse_quantity

IN = 25.4


@pytest.mark.parametrize("text,value", [
    ("0.25 in", 6.35), ("1/4 in", 6.35), ("1/4in", 6.35), ('1/4"', 6.35), ('1 1/2"', 38.1), ("1-1/2 in", 38.1),
    (".5 inch", 12.7), ("2 inches", 50.8), ("6 mm", 6.0), ("6mm", 6.0), ("2.5 cm", 25.0), ("0.1 m", 100.0),
    ("1 ft", 304.8), ("10 thou", 0.254), ("-3 mm", -3.0),
])
def test_parse_lengths(text, value):
    v, kind = parse_quantity(text)
    assert kind == "length" and v == pytest.approx(value)
    assert parse_length(text) == pytest.approx(value)


def test_parse_quantities_and_errors():
    assert parse_quantity("30 deg") == (30.0, "angle") and parse_quantity("45°") == (45.0, "angle")
    assert parse_quantity("2.5") == (2.5, None)
    assert parse_quantity("1 rad")[0] == pytest.approx(math.degrees(1))
    assert parse_number("1 1/4") == (1.25, True) and parse_number("3") == (3.0, False)
    assert parse_length(0.5, "in") == pytest.approx(12.7) and parse_length("3", "in") == pytest.approx(76.2)
    for bad, msg in (("1/4", "has no unit"), ("5 furlongs", "unknown unit"), ("in", "no number"), ("1/0 in", "zero")):
        with pytest.raises(ValueError, match=msg):
            parse_quantity(bad)
    with pytest.raises(ValueError, match="not a length"):
        parse_length("30 deg")


def test_registry_accepts_lengths_with_units():
    schema = build_registry().get("fillet").parameters
    args = validate(schema, {"object": "Box", "edges": ["Edge1"], "radius": "1/8 in"}, "")
    assert args["radius"] == pytest.approx(3.175) and isinstance(args["radius"], Measured)
    assert args["radius"].unit == "in"
    assert validate({"type": "number"}, "12", "x") == 12.0 and not isinstance(validate({"type": "number"}, "12", "x"),
                                                                              Measured)
    assert validate({"type": "integer"}, "2 mm", "n") == 2
    for bad, msg in (("1/4", "write '1/4 in'"), ("big", "must be a number, got 'big'"), ("4 parsecs", "unknown unit")):
        with pytest.raises(SchemaError, match=msg):
            validate({"type": "number"}, bad, "radius")
    with pytest.raises(SchemaError, match=">= 0"):
        validate({"type": "number", "minimum": 0}, "-1 in", "radius")


def test_inch_formatting():
    assert fmt_inch(0.201) == ".201" and fmt_inch(0.5, 2) == ".50" and fmt_inch(1.03125) == "1.031"
    assert fmt_inch(-0.25, 2) == "-.25"
    assert fmt_inch_auto(0.5) == ".50" and fmt_inch_auto(0.375) == ".375" and fmt_inch_auto(0.38) == ".38"
    assert fmt_inch_auto(12.7 / IN) == ".50" and fmt_inch_auto(1.0) == "1.00"


def test_inch_hole_callouts():
    assert hole_callout(1, 0.201 * IN, "1/4-20 UNC-2B", False, 12.7, None, 0.38 * IN, inch=True) == \
        "Ø.201 ↧.50, 1/4-20 UNC-2B ↧.38"
    assert hole_callout(2, 0.201 * IN, "1/4-20 UNC-2B", False, 12.7, None, None, inch=True) == \
        "2× Ø.201 ↧.50, 1/4-20 UNC-2B ↧.50"
    assert hole_callout(1, 0.201 * IN, "1/4-20 UNC-2B", True, None, None, None, inch=True) == "1/4-20 UNC-2B THRU"
    head = {"kind": "counterbore", "diameter": 0.438 * IN, "depth": 0.266 * IN}
    assert hole_callout(4, 0.281 * IN, None, True, None, head, inch=True) == "4× Ø.281 THRU ⌴ Ø.438 ↧.266"
    head = {"kind": "countersink", "diameter": 0.541 * IN, "angle": 82.0}
    assert hole_callout(1, 0.281 * IN, None, False, 0.5 * IN, head, inch=True) == "Ø.281 ↧.50 ⌵ Ø.541 × 82°"
    # metric callouts are unchanged
    assert hole_callout(4, 3.4, None, True, None, {"kind": "counterbore", "diameter": 6.5, "depth": 3.3}) == \
        "4× Ø3.4 THRU ⌴ Ø6.5 ↧3.3"
    assert thread_label("1/4", "UNC") == "1/4-20 UNC" and thread_label("#10", "UNF") == "#10-32 UNF"


def test_inch_and_metric_holes_group_apart():
    base = {"axis": (0.0, 0.0, 1.0), "diameter": 7.137, "through": True}
    holes = [dict(base), dict(base), dict(base, inch=True)]
    groups = group_holes(holes)
    assert sorted(g["callout"] for g in groups) == ["2× Ø7.14 THRU", "Ø.281 THRU"]


# ----------------------------------------------------------------------
# triangle meshes
# ----------------------------------------------------------------------

def box(lx, ly, lz, x0=0.0, y0=0.0, z0=0.0, inward=False):
    """A closed box mesh: 8 points, 12 outward triangles (inward when asked)."""
    pts = [(x0 + i * lx, y0 + j * ly, z0 + k * lz) for k in (0, 1) for j in (0, 1) for i in (0, 1)]
    quads = [(0, 2, 3, 1), (4, 5, 7, 6), (0, 1, 5, 4), (2, 6, 7, 3), (0, 4, 6, 2), (1, 3, 7, 5)]
    tris = []
    for a, b, c, d in quads:
        tris += [(a, b, c), (a, c, d)]
    if inward:
        tris = [(a, c, b) for a, b, c in tris]
    return pts, tris


def test_signed_volume_and_open_edges():
    pts, tris = box(20, 10, 5)
    assert signed_volume(pts, tris) == pytest.approx(1000)
    assert signed_volume(*box(20, 10, 5, inward=True)) == pytest.approx(-1000)
    assert open_edges(tris) == (0, 0)
    assert open_edges(tris[2:]) == (4, 0)  # one missing face: a hole with four edges
    assert open_edges(tris + [tris[0]])[1] == 3  # a doubled triangle: its edges are used three times


def test_mesh_mass_properties_of_a_box():
    lx, ly, lz, rho = 20.0, 10.0, 5.0, 2700.0
    pts, tris = box(lx, ly, lz, 5, -3, 2)
    vol, mass, com, inertia = mesh_mass_properties(pts, tris, rho)
    assert vol == pytest.approx(1000) and mass == pytest.approx(1000 * rho * 1e-9)
    assert com == pytest.approx([15, 2, 4.5])
    m = mass
    assert inertia[0][0] == pytest.approx(m * (ly ** 2 + lz ** 2) / 12)
    assert inertia[1][1] == pytest.approx(m * (lx ** 2 + lz ** 2) / 12)
    assert inertia[2][2] == pytest.approx(m * (lx ** 2 + ly ** 2) / 12)
    assert inertia[0][1] == pytest.approx(0, abs=1e-12) and inertia[1][2] == pytest.approx(0, abs=1e-12)
    # inward normals give the same solid
    vol2, _m, com2, inertia2 = mesh_mass_properties(*box(lx, ly, lz, 5, -3, 2, inward=True), rho)
    assert vol2 == pytest.approx(vol) and com2 == pytest.approx(com) and inertia2[2][2] == pytest.approx(inertia[2][2])
    with pytest.raises(ValueError, match="no volume"):
        mesh_mass_properties(pts, [], rho)


def test_mesh_tools_are_registered():
    reg = build_registry()
    for name in ("repair_mesh", "mesh_to_solid", "edit_mesh"):
        tool = reg.get(name)
        assert tool is not None and tool.mutates and tool.category == "modify"
    assert reg.get("edit_mesh").parameters["properties"]["operation"]["enum"] == ["scale", "boolean", "decimate"]
