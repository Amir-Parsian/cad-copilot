"""Values read back to the model are exact and in mm/deg/..., whatever FreeCAD's unit preferences are."""

import pytest

UNITS = "User parameter:BaseApp/Preferences/Units"


@pytest.fixture(params=["default", "imperial"])
def schema(request, App):
    """Run the test with FreeCAD's default unit schema, then with the imperial decimal one and one
    decimal; the preferences are restored afterwards."""
    params = App.ParamGet(UNITS)
    saved = {k: params.GetInt(k, -1) for k in ("UserSchema", "Decimals")}
    old_schema = App.Units.getSchema()
    if request.param == "imperial":
        names = [str(n).lower().replace(" ", "") for n in App.Units.listSchemas()]  # 1.0: descriptions
        imperial = next((i for i, n in enumerate(names) if n.startswith("imperialdecimal")), 3)
        params.SetInt("UserSchema", imperial)
        params.SetInt("Decimals", 1)
        App.Units.setSchema(imperial)
        assert App.Units.Quantity("3.175 mm").UserString != "3.175 mm"  # the preference is in effect
    yield request.param
    App.Units.setSchema(old_schema)
    for key, value in saved.items():
        if value == -1:
            params.RemInt(key)
        else:
            params.SetInt(key, value)


def test_properties_are_read_back_exactly(run, doc, schema):
    run("create_primitive", kind="box", length=10, width=10, height=10)
    out = run("set_property", object="Box", property="Length", value="3.175")
    assert out["value"] == "3.175 mm"
    run("set_property", object="Box", property="Width", value="1234.5678 mm")
    props = run("get_object_details", object="Box")["properties"]
    assert props["Length"]["value"] == "3.175 mm"
    assert props["Width"]["value"] == "1234.5678 mm"
    assert props["Height"]["value"] == "10 mm"


def test_pad_and_sketch_values_are_read_back_exactly(run, doc, schema):
    body = run("create_body")["created"]["name"]
    sk = run("create_sketch", body=body, plane="XY",
             geometry=[{"type": "rectangle", "corner": [0, 0], "width": 20, "height": 10}],
             constraints=[{"type": "DistanceX", "args": [0, 1, 0, 2, 3.175]}])
    idx = sk["constraints_added"][0]
    pad = run("extrude", profile=sk["created"], length=3.175)["created"]["name"]
    details = run("get_object_details", object=pad)
    assert details["properties"]["Length"]["value"] == "3.175 mm"
    run("set_property", object=pad, property="Length", value="0.125 in")
    assert run("get_object_details", object=pad)["properties"]["Length"]["value"] == "3.175 mm"
    cons = run("get_object_details", object=sk["created"])["sketch"]["constraints"]
    assert [c["value"] for c in cons if c["index"] == idx] == [3.175]


def test_angles_spreadsheets_and_raw_quantities(run, doc, schema, App):
    from cad_copilot.tools.registry import to_text

    run("create_primitive", kind="cylinder", radius=5, height=10)
    run("set_property", object="Cylinder", property="Angle", value="45.125 deg")
    assert run("get_object_details", object="Cylinder")["properties"]["Angle"]["value"] == "45.125 deg"
    p = run("set_parameters", parameters=[{"name": "wall", "value": "3.175 mm"}, {"name": "d", "value": "7.85 g/cm^3"}])
    assert p["values"] == {"wall": "3.175 mm", "d": "7850 kg/m^3"}
    assert to_text([App.Units.Quantity("3.175 mm"), App.Units.Quantity("12.5 mm^2")]) == '["3.175 mm","12.5 mm^2"]'


def test_properties_panel_keeps_the_users_unit_without_rounding(doc, schema):
    from cad_copilot.scene.properties import display_value

    box = doc.addObject("Part::Box", "Box")
    box.Length = 3.175
    cyl = doc.addObject("Part::Cylinder", "Cylinder")
    cyl.Angle = 45.125
    doc.recompute()
    assert display_value(box.Length) == ("3.175 mm" if schema == "default" else "0.125 in")
    assert display_value(cyl.Angle) == "45.125°"
