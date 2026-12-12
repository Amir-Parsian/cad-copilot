"""Values typed as text (units, vectors, placements, expressions) and which properties the panel edits,
without FreeCAD."""

import math
import os
import re

import pytest

from cad_copilot.tools import property_edit as pe
from cad_copilot.tools import values as V
from cad_copilot.tools.registry import ToolError

STATIC = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "cad_copilot", "web", "static")


def test_lengths_and_angles_with_units():
    assert V.parse_quantity("12") == 12 and V.parse_quantity(12) == 12
    assert V.parse_quantity("12 mm") == 12 and V.parse_quantity("12mm") == 12
    assert V.parse_quantity("0.5 in") == pytest.approx(12.7) and V.parse_quantity('2"') == pytest.approx(50.8)
    assert V.parse_quantity("1.5 cm") == pytest.approx(15) and V.parse_quantity("-2 m") == -2000
    assert V.parse_quantity("1 ft") == pytest.approx(304.8) and V.parse_quantity("2,5") == 2.5
    assert V.parse_quantity("1e2 µm") == pytest.approx(0.1) and V.parse_quantity(" 3 MM ") == 3
    assert V.parse_quantity("30 deg", "angle") == 30 and V.parse_quantity("30°", "angle") == 30
    assert V.parse_quantity("45", "angle") == 45
    assert V.parse_quantity("0.5 rad", "angle") == pytest.approx(math.degrees(0.5))
    with pytest.raises(V.BadValue, match="'30 deg' is an angle, but this property is a length"):
        V.parse_quantity("30 deg")
    with pytest.raises(V.BadValue, match="is a length, but this property is an angle"):
        V.parse_quantity("3 mm", "angle")
    with pytest.raises(V.BadValue, match="unknown unit 'parsec'"):
        V.parse_quantity("3 parsec")
    for bad in ("", "abc", "12 mm mm", "nan", "inf mm", "1/2 in"):
        with pytest.raises(V.BadValue):
            V.parse_quantity(bad)


def test_other_kinds():
    assert V.parse_bool("Yes") is True and V.parse_bool("off") is False and V.parse_bool(True) is True
    with pytest.raises(V.BadValue):
        V.parse_bool("maybe")
    assert V.parse_integer("4") == 4 and V.parse_integer("4.0") == 4
    with pytest.raises(V.BadValue, match="whole number"):
        V.parse_integer("4.5")
    assert V.parse_percent("50 %") == 50 and V.parse_percent("100") == 100
    with pytest.raises(V.BadValue):
        V.parse_percent("120")
    assert V.parse_vector("(1, 2, 3) mm") == (1, 2, 3) and V.parse_vector("[1, 2, 3]") == (1, 2, 3)
    assert V.parse_vector("1 2 3") == (1, 2, 3) and V.parse_vector("(1 in, 0, 2 cm)") == pytest.approx((25.4, 0, 20))
    assert V.parse_vector("(1, 2, 3) in") == pytest.approx((25.4, 50.8, 76.2))
    with pytest.raises(V.BadValue, match="three values"):
        V.parse_vector("(1, 2)")
    assert V.parse_direction("+Z") == (0, 0, 1) and V.parse_direction("-x") == (-1, 0, 0)
    assert V.parse_direction("(0, 1, 1)") == (0, 1, 1)
    with pytest.raises(V.BadValue, match="must not be zero"):
        V.parse_direction("(0, 0, 0)")


def test_placements_round_trip():
    p = V.parse_placement("(10, 0, 5) mm, 30° about +Z")
    assert p == {"position": (10, 0, 5), "axis": (0, 0, 1), "angle": 30}
    assert V.parse_placement("(1, 2, 3)") == {"position": (1, 2, 3), "axis": (0, 0, 1), "angle": 0}
    assert V.parse_placement("1, 2, 3")["position"] == (1, 2, 3)
    p = V.parse_placement("(1, 2, 3) in, 0.5 rad about (0, 1, 0)")
    assert p["position"] == pytest.approx((25.4, 50.8, 76.2)) and p["angle"] == pytest.approx(math.degrees(0.5))
    assert p["axis"] == (0, 1, 0)
    p = V.parse_placement('{"position": [1, 2, 3], "rotation_axis": [1, 0, 0], "rotation_angle": 90}')
    assert p == {"position": (1, 2, 3), "axis": (1, 0, 0), "angle": 90}
    with pytest.raises(V.BadValue, match="30° about"):
        V.parse_placement("(1, 2, 3) mm, sideways")
    # what the panel puts in an editor reads back to the same value
    text = V.placement_text((10.25, -0.0, 1e-13), (0, 0, -1), 12.5)  # rounding noise is 0
    assert text == "(10.25, 0, 0) mm, 12.5° about -Z"
    assert V.parse_placement(text) == {"position": (10.25, 0, 0), "axis": (0, 0, -1), "angle": 12.5}
    assert V.fmt(1 / 3) == "0.333333333333" and V.fmt(1e-15) == "0" and V.fmt(2.5e20) == "2.5e20"
    assert V.parse_quantity(V.fmt(1e-9) + " mm") == 1e-9
    assert V.vector_text((1, 2, 3)) == "(1, 2, 3) mm" and V.direction_text((0, 2, 0)) == "+Y"


def test_expressions():
    assert V.expression_of("=Params.thickness * 2") == "Params.thickness * 2"
    assert V.expression_of(" = Box.Length") == "Box.Length" and V.expression_of("12 mm") is None
    with pytest.raises(V.BadValue, match="after '='"):
        V.expression_of("=")
    with pytest.raises(V.BadValue, match="one line"):
        V.expression_of("=a\nb")


def test_editor_kinds():
    assert V.edit_kind("App::PropertyLength") == "length" and V.edit_kind("App::PropertyDistance") == "length"
    assert V.edit_kind("App::PropertyAngle") == "angle" and V.edit_kind("App::PropertyBool") == "bool"
    assert V.edit_kind("App::PropertyEnumeration") == "enum" and V.edit_kind("App::PropertyPlacement") == "placement"
    assert V.edit_kind("App::PropertyArea") == "quantity" and V.edit_kind("App::PropertyFloatConstraint") == "number"
    assert V.edit_kind("App::PropertyLink") is None and V.edit_kind("Part::PropertyPartShape") is None


# ----------------------------------------------------------------------
# property_edit on duck-typed objects
# ----------------------------------------------------------------------

class Q:
    def __init__(self, value):
        self.Value = value


class Vec:
    def __init__(self, x, y, z):
        self.x, self.y, self.z = x, y, z


class Rot:
    def __init__(self, axis, angle_rad):
        self.Axis, self.Angle = axis, angle_rad


class Pl:
    def __init__(self, base, rot):
        self.Base, self.Rotation = base, rot


class Con:
    def __init__(self, type_, value, name="", driving=True):
        self.Type, self.Value, self.Name, self.Driving = type_, value, name, driving


class Obj:
    Name, Label, TypeId = "Pad", "Pad", "PartDesign::Pad"

    def __init__(self, props, expressions=()):
        self._props = props
        self.ExpressionEngine = list(expressions)
        self.MapMode = "Deactivated"

    @property
    def PropertiesList(self):
        return list(self._props) + ["Label", "ExpressionEngine", "Shape"]

    def getTypeIdOfProperty(self, p):
        return {"Label": "App::PropertyString", "ExpressionEngine": "App::PropertyExpressionEngine",
                "Shape": "Part::PropertyPartShape"}.get(p) or self._props[p][0]

    def getEditorMode(self, p):
        return self._props[p][2] if p in self._props and len(self._props[p]) > 2 else []

    def getEnumerationsOfProperty(self, p):
        return ["Length", "UpToLast", "?TwoLengths"]


def test_which_properties_get_an_editor():
    pad = Obj({"Length": ("App::PropertyLength", Q(5.0)), "Length2": ("App::PropertyLength", Q(10.0), ["ReadOnly"]),
               "Type": ("App::PropertyEnumeration", "Length"), "Profile": ("App::PropertyLinkSub", None),
               "Placement": ("App::PropertyPlacement", None, ["ReadOnly", "Hidden"])})
    assert pe.edit_info(pad, "Length", "App::PropertyLength", Q(12.7)) == {"kind": "length", "value": "12.7 mm"}
    assert pe.edit_info(pad, "Length2", "App::PropertyLength", Q(10.0)) is None  # read-only
    assert pe.edit_info(pad, "Profile", "App::PropertyLinkSub", None) is None  # a link
    assert pe.edit_info(pad, "Type", "App::PropertyEnumeration", "Length") == {
        "kind": "enum", "value": "Length", "options": ["Length", "UpToLast"]}  # without obsolete choices
    pl = Pl(Vec(10, 0, 5), Rot(Vec(0, 0, 1), math.radians(30)))
    assert pe.value_text("placement", pl) == "(10, 0, 5) mm, 30° about +Z"
    assert pe.value_text("angle", Q(30.0)) == "30°" and pe.value_text("bool", True) == "Yes"
    assert pe.value_text("vector", Vec(1, 2, 3)) == "(1, 2, 3) mm" and pe.value_text("direction", Vec(0, 0, -1)) == "-Z"

    assert pe.resolve(pad, "length") == ("Length", "") and pe.resolve(pad, ".Placement.Base.x") == ("Placement", "Base.x")
    with pytest.raises(ToolError, match="has no property 'Lenght'. Properties: Length"):
        pe.resolve(pad, "Lenght")
    with pytest.raises(ToolError, match="Placement of Pad is read-only: a feature's placement follows its Body"):
        pe.check_settable(pad, "Placement")
    with pytest.raises(ToolError, match="Length2 of Pad is read-only"):
        pe.check_settable(pad, "Length2")
    with pytest.raises(ToolError, match="cannot be set as a value"):
        pe.check_settable(pad, "Shape")
    assert pe.check_settable(pad, "Length") == "App::PropertyLength"


def test_sketch_dimensions_and_expressions():
    sk = Obj({"Constraints": ("Sketcher::PropertyConstraintList", None)},
             expressions=[(".Constraints.width", "Params.w"), ("Constraints[3]", "2 * Params.w")])
    sk.TypeId = "Sketcher::SketchObject"
    sk.Constraints = [Con("Coincident", 0), Con("DistanceX", 20.0, "width"), Con("Angle", math.radians(30)),
                      Con("Radius", 4.0, driving=False)]
    rows = pe.constraint_rows(sk)
    assert [(r["path"], r["kind"], round(r["value"], 9), r["driving"]) for r in rows] == [
        ("Constraints.width", "length", 20.0, True), ("Constraints[2]", "angle", 30.0, True),
        ("Constraints[3]", "length", 4.0, False)]
    assert pe.expression_for(sk, ["Constraints.width"]) == "Params.w"
    assert pe.expression_for(sk, ["Constraints[3]"]) == "2 * Params.w"
    assert pe.expression_for(sk, ["Constraints[2]"]) is None
    assert pe._constraint(sk, "width")[0] == 1 and pe._constraint(sk, "[2]")[0] == 2
    with pytest.raises(ToolError, match="no constraint named 'depth' \\(named ones: width\\)"):
        pe._constraint(sk, "depth")
    with pytest.raises(ToolError, match="is Coincident, which has no value"):
        pe._constraint(sk, "[0]")
    with pytest.raises(ToolError, match="has no constraint 9"):
        pe._constraint(sk, "[9]")


def test_the_page_runs_only_command_tools():
    from cad_copilot.web.service import COMMAND_TOOLS

    with open(os.path.join(STATIC, "propedit.js"), encoding="utf-8") as fh:
        js = fh.read()
    used = set(re.findall(r'tool: "([a-z_]+)"|treeCommand\("([a-z_]+)"', js))
    names = {a or b for a, b in used}
    assert names == {"set_property", "reorder_feature", "suppress_feature"} and names <= set(COMMAND_TOOLS)
    assert not re.findall(r"https?://(?!www\.w3\.org/2000/svg)", js)  # nothing remote
    with open(os.path.join(STATIC, "index.html"), encoding="utf-8") as fh:
        page = fh.read()
    assert page.index("/static/propedit.js") < page.index("/static/app.js") and "/static/propedit.css" in page


def test_the_panel_marks_editable_rows():
    from test_properties import box

    from cad_copilot.scene.properties import object_properties

    data = object_properties(box(), shape_of=lambda o: o.Shape)
    rows = {r["name"]: r for s in data["sections"] for r in s["rows"]}
    assert rows["Length"]["prop"] == "Length" and rows["Length"]["edit"] == {"kind": "length", "value": "40 mm"}
    assert rows["Height"]["edit"] == {"kind": "length", "value": "10 mm", "expression": "Spreadsheet.H"}
    assert rows["Placement"]["edit"]["value"] == "(10, 0, 5) mm, 30° about +Z"
    assert "edit" not in rows["Copilot Density"]  # read-only
    assert "edit" not in rows["Map Mode"]  # an enumeration whose choices are unknown
    assert data["rename"] is True and data["feature"] == {"attached": False}  # (it has a MapMode)
