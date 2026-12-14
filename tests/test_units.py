"""Exact, schema-independent text for FreeCAD Quantities (cad_copilot/tools/units.py), without FreeCAD."""

import json

from cad_copilot.tools.registry import to_text
from cad_copilot.tools.units import exact_number, quantity_text


class Unit:
    def __init__(self, text, type_):
        self.Type, self.text = type_, text

    def __str__(self):
        return "Unit: %s (1,0,0,0,0,0,0,0) [%s]" % (self.text, self.Type)


class Quantity:
    """A FreeCAD Quantity whose UserString is rounded and imperial, as with an imperial unit schema."""

    def __init__(self, value, unit="mm", type_="Length", scale=None):
        self.Value, self.Unit, self.scale = value, Unit(unit, type_), scale or {}
        self.UserString = "%.2f in" % (value / 25.4)

    def getValueAs(self, unit):
        return self.Value * self.scale[unit]

    def __str__(self):
        return self.UserString


def test_exact_number():
    assert exact_number(3.175) == "3.175"
    assert exact_number(25.0) == "25"
    assert exact_number(1234.5678) == "1234.5678"
    assert exact_number(0.1 + 0.2) == "0.3"
    assert exact_number(3.1750000000000003) == "3.175"
    assert exact_number(-0.0) == "0"
    assert exact_number(1e-7) == "1e-07"


def test_quantity_text_ignores_the_unit_schema():
    assert quantity_text(Quantity(3.175)) == "3.175 mm"
    assert quantity_text(Quantity(1234.5678)) == "1234.5678 mm"
    assert quantity_text(Quantity(45.125, "deg", "Angle")) == "45.125 deg"
    assert quantity_text(Quantity(12.5, "mm^2", "Area")) == "12.5 mm^2"
    assert quantity_text(Quantity(1000.0, "mm^3", "Volume")) == "1000 mm^3"
    assert quantity_text(Quantity(2.5, "kg", "Mass")) == "2.5 kg"


def test_quantity_text_derived_units():
    dens = Quantity(7.85e-06, "kg/mm^3", "Density", {"kg/m^3": 1e9})
    assert quantity_text(dens) == "7850 kg/m^3"
    force = Quantity(3000.0, "mm*kg/s^2", "Force", {"N": 1e-3})
    assert quantity_text(force) == "3 N"
    other = Quantity(2.0, "mm^4", "SecondMomentOfArea")  # not in the table: internal units
    assert quantity_text(other) == "2 mm^4"
    plain = Quantity(3.0, "", "")
    assert quantity_text(plain) == "3"
    broken = Quantity(5.0, "N", "Force")  # getValueAs fails: internal value and unit, never a rounded string
    assert quantity_text(broken) == "5 N"


def test_tool_results_encode_quantities_exactly():
    data = json.loads(to_text({"length": Quantity(3.175), "other": object.__name__}))
    assert data == {"length": "3.175 mm", "other": "object"}
