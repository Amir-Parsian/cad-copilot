"""The hole tool's argument rules (no FreeCAD needed)."""

import math

import pytest

from cad_copilot.tools import ToolError, build_registry
from cad_copilot.tools.hole_tools import analytic_volume, resolve_spec
from cad_copilot.tools.registry import SchemaError, validate

PI = math.pi


def spec(**args):
    return resolve_spec(args)


def test_registered_as_modifying_tool():
    tool = build_registry().get("hole")
    assert tool.mutates and not tool.risky and tool.category == "modify"
    props = tool.parameters["properties"]
    assert tool.parameters["required"] == ["object", "face", "positions"]
    assert props["size"]["enum"][0] == "M1.6" and props["size"]["enum"][-1] == "custom"
    assert props["positions"]["items"]["minItems"] == 3


def test_schema_coerces_and_validates():
    schema = build_registry().get("hole").parameters
    args = validate(schema, {"object": "Body", "face": "Face6", "positions": "[[1, 2, 3]]", "size": "m3",
                             "head": "Counterbore", "through_all": "true"}, "")
    assert args["size"] == "M3" and args["head"] == "counterbore" and args["fit"] == "normal"
    assert args["positions"] == [[1, 2, 3]] and args["through_all"] is True
    with pytest.raises(SchemaError) as exc:
        validate(schema, {"object": "B", "face": "Face1", "positions": [[1, 2, 3]], "size": "M7"}, "")
    assert "must be one of" in str(exc.value)
    with pytest.raises(SchemaError):
        validate(schema, {"object": "B", "face": "Face1", "positions": [[1, 2]]}, "")


def test_clearance_defaults():
    s = spec(size="M3", through_all=True)
    assert (s.kind, s.fit, s.drill, s.head, s.drill_point) == ("clearance", "normal", 3.4, "none", "flat")
    assert spec(size="M3", fit="close", depth=5).drill == 3.2
    assert spec(size="M3", fit="loose", depth=5).drill == 3.6
    assert spec(size="M3", depth=5, diameter=3.4).drill == 3.4  # a matching diameter is accepted
    assert spec(size="m3x0.5", depth=5).size == "M3"


def test_tapped():
    s = spec(size="M5", kind="tapped", depth=10)
    assert s.drill == 4.2 and s.threaded and not s.model_thread and s.fit is None
    summary = s.summary()
    assert summary["thread"] == {"designation": "M5-6H", "pitch": 0.8, "modeled": False}
    assert summary["drill_standard"] == "ISO 2306 tap drill" and "fit" not in summary
    assert spec(size="M5", kind="tapped", depth=10, model_thread=True).model_thread


def test_plain_and_custom():
    assert spec(diameter=4.0, depth=6).kind == "plain"
    s = spec(size="custom", kind="clearance", diameter=7.5, through_all=True)
    assert s.size is None and s.drill == 7.5 and s.fit is None
    s = spec(size="M4", kind="plain", diameter=4.2, depth=8, head="counterbore")
    assert s.drill == 4.2 and s.head_diameter == 8.0 and s.head_standard == "ISO 4762"


def test_counterbore_and_countersink():
    s = spec(size="M3", head="counterbore", depth=10)
    assert (s.head_diameter, s.head_depth, s.head_standard) == (6.5, 3.3, "ISO 4762")
    s = spec(size="M3", head="counterbore", head_depth=4, depth=10)
    assert (s.head_diameter, s.head_depth, s.head_standard) == (6.5, 4.0, None)
    s = spec(size="M6", head="countersink", through_all=True)
    assert s.head_diameter == 13.7 and s.countersink_angle == 90 and s.head_standard == "ISO 10642"
    assert s.head_depth == pytest.approx((13.7 - 6.6) / 2)
    s = spec(diameter=4, head="countersink", head_diameter=8, countersink_angle=120, depth=10)
    assert s.head_depth == pytest.approx(2 / math.tan(math.radians(60)))
    s = spec(size="M5", kind="tapped", depth=10, head="countersink", head_diameter=6)
    assert s.head_diameter == 6 and s.head_standard is None


@pytest.mark.parametrize("args,msg", [
    (dict(size="M3"), "give a depth"),
    (dict(size="M3", depth=0), "depth must be positive"),
    (dict(size="M7", depth=5), "unknown size 'M7'"),
    (dict(size="M8x1", depth=5), "only coarse threads"),
    (dict(depth=5), "give 'diameter'"),
    (dict(size="custom", depth=5), "give 'diameter'"),
    (dict(kind="tapped", diameter=4, depth=5), "need a metric size"),
    (dict(size="custom", kind="tapped", diameter=4, depth=5), "need a metric size"),
    (dict(size="M3", depth=5, diameter=3.0), "Use fit (close 3.2 / normal 3.4 / loose 3.6 mm)"),
    (dict(size="M5", kind="tapped", depth=5, diameter=5), "drilled at 4.2 mm"),
    (dict(size="M3", fit="snug", depth=5), "unknown fit"),
    (dict(size="M3", depth=5, model_thread=True), "model_thread only applies"),
    (dict(size="M3", depth=5, head_diameter=6), "needs head='counterbore'"),
    (dict(size="M3.5", depth=5, head="counterbore"), "no standard counterbore for M3.5"),
    (dict(size="M2", depth=5, head="countersink"), "no standard countersink for M2"),
    (dict(size="M5", kind="tapped", depth=8, head="counterbore"), "for tapped holes"),
    (dict(diameter=4, depth=8, head="counterbore", head_diameter=7), "give head_diameter and head_depth"),
    (dict(size="M3", depth=5, head="counterbore", head_diameter=3), "must be larger than the drill"),
    (dict(size="M3", depth=3, head="counterbore"), "only 3 mm deep"),
    (dict(size="M6", depth=3, head="countersink"), "only 3 mm deep"),
    (dict(size="M3", depth=5, head="countersink", head_depth=2), "does not apply to countersinks"),
    (dict(size="M3", depth=5, head="countersink", countersink_angle=180), "between 0 and 180"),
    (dict(size="M3", depth=5, head="counterbore", countersink_angle=90), "only applies to head='countersink'"),
])
def test_argument_errors(args, msg):
    with pytest.raises(ToolError) as exc:
        resolve_spec(args)
    assert msg in str(exc.value)


def test_through_all_ignores_drill_point_and_depth():
    s = spec(size="M4", through_all=True, depth=3, drill_point="angled")
    assert s.through_all and s.depth is None and s.drill_point == "flat" and s.point_height == 0
    assert s.summary()["depth"] == "through_all"


def test_analytic_volume():
    rad = 2.1
    assert analytic_volume(spec(size="M5", kind="tapped", depth=10)) == pytest.approx(PI * rad * rad * 10)
    cone = rad / math.tan(math.radians(59))
    s = spec(size="M5", kind="tapped", depth=10, drill_point="angled")
    assert s.point_height == pytest.approx(cone)
    assert analytic_volume(s) == pytest.approx(PI * rad * rad * (10 + cone / 3))
    s = spec(size="M3", head="counterbore", through_all=True)
    assert analytic_volume(s, 8) == pytest.approx(PI * 3.25 ** 2 * 3.3 + PI * 1.7 ** 2 * 4.7)
    s = spec(size="M4", head="countersink", through_all=True)
    R, r, h = 4.6, 2.25, 2.35
    assert analytic_volume(s, 8) == pytest.approx(PI * h / 3 * (R * R + R * r + r * r) + PI * r * r * (8 - h))
