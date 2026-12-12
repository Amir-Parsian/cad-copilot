"""ISO 286 fits and ISO 2768 general tolerances (tools/standards.py), and how drawings write them."""

import pytest

from cad_copilot.tools import drawing_annotations as annot
from cad_copilot.tools import drawing_sheet as ds
from cad_copilot.tools import standards as st


# Limit deviations in mm as printed in ISO 286-2:2010 (tables 2 to 17)
@pytest.mark.parametrize("size,fit,upper,lower", [
    (10, "H7", 0.015, 0.0), (50, "H8", 0.039, 0.0), (120, "H11", 0.220, 0.0), (6, "h9", 0.0, -0.030),
    (20, "g6", -0.007, -0.020), (40, "f7", -0.025, -0.050), (30, "F8", 0.053, 0.020), (10, "G7", 0.020, 0.005),
    (120, "c11", -0.180, -0.400), (25, "s6", 0.048, 0.035), (100, "s6", 0.093, 0.071), (80, "r6", 0.062, 0.043),
    (30, "k6", 0.015, 0.002), (60, "n6", 0.039, 0.020), (170, "n6", 0.052, 0.027), (10, "js7", 0.0075, -0.0075),
    (10, "K7", 0.005, -0.010), (10, "M7", 0.0, -0.015), (10, "N7", -0.004, -0.019), (10, "P7", -0.009, -0.024),
    (25, "S7", -0.027, -0.048), (3, "K7", 0.0, -0.010), (3, "M7", -0.002, -0.012), (3, "N7", -0.004, -0.014),
    (3, "P7", -0.006, -0.016), (50, "D10", 0.180, 0.080), (18, "E9", 0.075, 0.032),
])
def test_iso_286_limit_deviations(size, fit, upper, lower):
    assert st.fit_deviations(size, fit) == (pytest.approx(upper, abs=1e-9), pytest.approx(lower, abs=1e-9))


def test_iso_286_tables():
    assert st.it_tolerance(7, 10) == 15 and st.it_tolerance(6, 10.0001) == 11 and st.it_tolerance(11, 500) == 400
    assert len(st.IT_RANGES) == 13 and all(len(v) == 13 for v in st.IT_GRADES.values())
    assert all(len(v) == 13 for v in st.SHAFT_DEVIATIONS.values())
    assert all(len(v) == len(st.FINE_RANGES) for v in st.SHAFT_DEVIATIONS_FINE.values())
    for grade, row in st.IT_GRADES.items():  # tolerances grow with the size and with the grade
        assert row == sorted(row)
        if grade > 1:
            assert all(a < b for a, b in zip(st.IT_GRADES[grade - 1], row))
    # holes C to H mirror the shafts
    for size in (2, 8, 33, 260):
        for letter in "defgh":
            up, lo = st.fit_deviations(size, letter + "8")
            hup, hlo = st.fit_deviations(size, letter.upper() + "8")
            assert (hup, hlo) == (pytest.approx(-lo), pytest.approx(-up))


@pytest.mark.parametrize("text,parsed", [("H7", ("H", 7)), ("g6", ("g", 6)), (" js 9 ", ("js", 9)),
                                         ("JS7", ("JS", 7)), ("c11", ("c", 11))])
def test_parse_fit(text, parsed):
    assert st.parse_fit(text) == parsed


@pytest.mark.parametrize("size,fit", [(10, "X7"), (10, "H"), (10, "7"), (10, "Hg7"), (10, "H17"), (600, "H7"),
                                      (0, "H7"), (10, "K9")])
def test_fit_errors(size, fit):
    with pytest.raises(ValueError):
        st.fit_deviations(size, fit)


def test_iso_2768_general_tolerances():
    assert st.parse_general_tolerance("ISO 2768-m") == ("m", "")
    assert st.parse_general_tolerance("iso 2768-mK") == ("m", "K")
    assert st.parse_general_tolerance("DIN 7168") is None and st.parse_general_tolerance("ISO 2768-x") is None
    assert st.general_tolerance(10, "m") == 0.2 and st.general_tolerance(50, "m") == 0.3
    assert st.general_tolerance(2, "f") == 0.05 and st.general_tolerance(1000, "c") == 2.0
    assert st.general_tolerance(0.3, "m") is None and st.general_tolerance(2, "v") is None
    assert st.general_tolerance(3000, "f") is None
    with pytest.raises(ValueError):
        st.general_tolerance(10, "x")
    assert annot.general_tolerance_note("ISO 2768-m", 80) == "±0.3 (ISO 2768-m)"
    assert annot.general_tolerance_note("company standard", 80) is None


# ----------------------------------------------------------------------
# tolerances as tool input and as dimension text
# ----------------------------------------------------------------------

def test_format_deviations():
    assert annot.format_deviations(0.2, -0.1) == ("+0.2", "-0.1")
    assert annot.format_deviations(0.015, 0.0) == ("+0.015", "0")
    assert annot.format_deviations(0.0, -0.05) == ("0", "-0.05")
    assert annot.format_deviations(0.25, 0.1) == ("+0.25", "+0.10")  # same number of decimals
    assert annot.format_deviations(-0.009, -0.024) == ("-0.009", "-0.024")


def test_normalize_tolerance():
    assert annot.normalize_tolerance(None) is None
    assert annot.normalize_tolerance({"kind": "none"}) is None
    assert annot.normalize_tolerance({"value": -0.1}) == {"kind": "symmetric", "value": 0.1}
    assert annot.normalize_tolerance({"upper": 0.2, "lower": -0.1}) == {"kind": "deviation", "upper": 0.2,
                                                                         "lower": -0.1}
    assert annot.normalize_tolerance({"kind": "Basic"}) == {"kind": "basic"}
    fit = annot.normalize_tolerance({"fit": " h7 "}, 10.0)
    assert fit == {"kind": "fit", "fit": "h7", "deviations": True, "upper": 0.0, "lower": -0.015}
    assert "upper" not in annot.normalize_tolerance({"kind": "fit", "fit": "H7"})
    for bad, msg in (({"kind": "wide"}, "kind must be"), ({"kind": "symmetric", "value": 0}, "above 0"),
                     ({"kind": "deviation", "upper": -0.1, "lower": 0.1}, "must not be below"),
                     ({"kind": "limits", "upper": 0.1, "lower": 0.1}, "equal"),
                     ({"kind": "symmetric", "value": "abc"}, "must be a number"),
                     ({"kind": "fit", "fit": "Q7"}, "unknown tolerance class")):
        with pytest.raises(ValueError, match=msg):
            annot.normalize_tolerance(bad, 10.0)
    with pytest.raises(ValueError, match="angles"):
        annot.normalize_tolerance({"fit": "H7"}, 90.0, angular=True)


def test_tolerance_labels():
    assert annot.tolerance_label("80", 80, None) == "80"
    sym = annot.tolerance_label("80", 80, {"kind": "symmetric", "value": 0.1})
    assert str(sym) == "80 ±0.1" and not sym.stacked
    assert str(annot.tolerance_label("30", 30, {"kind": "symmetric", "value": 0.05})) == "30 ±0.05"
    dev = annot.tolerance_label("40", 40, {"kind": "deviation", "upper": 0.2, "lower": -0.1})
    assert (dev.text, dev.upper, dev.lower, str(dev)) == ("40", "+0.2", "-0.1", "40 +0.2/-0.1")
    ang = annot.tolerance_label("90°", 90, {"kind": "deviation", "upper": 0.5, "lower": 0}, unit="°")
    assert (ang.upper, ang.lower) == ("+0.5°", "0")
    lim = annot.tolerance_label("Ø50", 50, {"kind": "limits", "upper": 0, "lower": -0.05})
    assert (lim.text, lim.upper, lim.lower, str(lim)) == ("Ø", "50.00", "49.95", "Ø50.00/49.95")
    assert lim.scale > ds.STACK_SCALE  # limit sizes are written larger than deviations
    fit = annot.tolerance_label("Ø10", 10, annot.normalize_tolerance({"fit": "H7"}, 10))
    assert (fit.text, fit.upper, fit.lower, fit.brackets, str(fit)) == ("Ø10 H7", "+0.015", "0", True,
                                                                         "Ø10 H7 (+0.015/0)")
    short = annot.tolerance_label("Ø10", 10, annot.normalize_tolerance({"fit": "g6", "deviations": False}, 10))
    assert str(short) == "Ø10 g6" and not short.stacked
    callout = annot.tolerance_label("4× Ø6.6 THRU ⌴ Ø11 ↧4", 6.6, annot.normalize_tolerance({"fit": "H7"}, 6.6),
                                    arbitrary=True)
    assert str(callout) == "4× Ø6.6 H7 THRU ⌴ Ø11 ↧4"
    basic = annot.tolerance_label("25", 25, {"kind": "basic"})
    assert basic.framed and str(basic) == "[25]"
    tb = annot.describe_tolerance({"kind": "fit", "fit": "H7", "upper": 0.0150000001, "lower": 0.0})
    assert tb["upper"] == 0.015


def test_label_drawing_and_width():
    c = ds.Canvas(100, 100)
    plain = ds.label_width("40")
    dev = ds.Label("40", "+0.2", "-0.1")
    w = ds.draw_label(c, 10, 10, dev)
    assert w == pytest.approx(ds.label_width(dev)) and w > plain
    texts = [(it["text"], round(it["size"], 3)) for it in c.items if it["kind"] == "text"]
    assert texts == [("40", ds.TEXT), ("+0.2", round(ds.TEXT * ds.STACK_SCALE, 3)),
                     ("-0.1", round(ds.TEXT * ds.STACK_SCALE, 3))]
    up = next(it for it in c.items if it.get("text") == "+0.2")
    lo = next(it for it in c.items if it.get("text") == "-0.1")
    assert up["y"] > lo["y"] == pytest.approx(10)  # upper deviation above, lower on the baseline
    c2 = ds.Canvas(100, 100)
    ds.draw_label(c2, 10, 10, ds.Label("Ø10 H7", "+0.015", "0", brackets=True))
    assert sum(1 for it in c2.items if it["kind"] == "path") == 2  # the two brackets
    c3 = ds.Canvas(100, 100)
    ds.draw_label(c3, 50, 10, ds.Label("25", framed=True), anchor="middle")
    assert any(it["kind"] == "path" and it["segs"][-1] == ("Z",) for it in c3.items)  # the frame
    # vertical text: the stack moves along the text direction
    c4 = ds.Canvas(100, 100)
    ds.draw_label(c4, 10, 10, dev, angle=90)
    up = next(it for it in c4.items if it.get("text") == "+0.2")
    assert up["y"] > 10 + ds.text_width("40") and up["x"] < 10
