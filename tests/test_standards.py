import math

import pytest

from cad_copilot.tools import standards as st


def test_lookups():
    assert st.SIZES[0] == "M1.6" and st.SIZES[-1] == "M24"
    assert [st.clearance("M3", f) for f in st.FITS] == [3.2, 3.4, 3.6]
    assert st.clearance("M3") == 3.4
    assert st.tap_drill("M5") == 4.2 and st.pitch("M5") == 0.8 and st.nominal_diameter("M5") == 5.0
    assert st.counterbore("M3") == (6.5, 3.3)
    assert st.countersink("M6") == (13.7, 90.0)
    assert st.countersink("M2") is None and st.counterbore("M3.5") is None
    assert st.thread_designation("m8") == "M8-6H"


@pytest.mark.parametrize("text,size", [
    ("M3", "M3"), ("m3", "M3"), (" M 3 ", "M3"), ("M3.0", "M3"), ("M3x0.5", "M3"), ("m2.5 x 0.45", "M2.5"),
    ("M1.6", "M1.6"), ("M24X3", "M24"),
])
def test_normalize_size(text, size):
    assert st.normalize_size(text) == size


@pytest.mark.parametrize("text,msg", [
    ("M7", "unknown size"), ("M30", "unknown size"), ("3", "unknown size"), ("#10-32", "unknown size"),
    ("M8x1", "only coarse threads"), ("M3xabc", "bad thread size"), ("", "unknown size"),
])
def test_normalize_size_errors(text, msg):
    with pytest.raises(ValueError) as exc:
        st.normalize_size(text)
    assert msg in str(exc.value)


def test_clearance_rejects_unknown_fit():
    with pytest.raises(ValueError) as exc:
        st.clearance("M3", "medium")
    assert "close, normal, loose" in str(exc.value)


def test_tables_cover_every_size():
    for table in (st.TAP_DRILL, st.CLEARANCE):
        assert list(table) == st.SIZES
    assert set(st.COUNTERBORE) == set(st.SOCKET_HEAD) <= set(st.SIZES)
    assert set(st.COUNTERSINK) == set(st.COUNTERSUNK_HEAD) <= set(st.SIZES)


@pytest.mark.parametrize("size", st.SIZES)
def test_tables_are_consistent(size):
    d, p = st.METRIC_COARSE[size]
    assert size == "M" + ("%g" % d)
    tap = st.TAP_DRILL[size]
    assert abs(tap - (d - p)) <= 0.05 + 1e-9  # ISO 2306: about d - P, rounded to a stock drill
    close, normal, loose = st.CLEARANCE[size]
    assert tap < d < close < normal < loose
    if size in st.COUNTERBORE:
        dk, k = st.SOCKET_HEAD[size]
        cb_d, cb_depth = st.COUNTERBORE[size]
        assert loose < dk < cb_d  # the head fits in the counterbore
        assert k == d and 0.25 <= cb_depth - k <= 0.85  # head sits just below the surface
    if size in st.COUNTERSINK:
        dk = st.COUNTERSUNK_HEAD[size]
        assert st.COUNTERSINK[size] == pytest.approx(math.ceil(round((dk + 0.2) * 10, 6)) / 10)


def test_sizes_are_sorted():
    assert [st.METRIC_COARSE[s][0] for s in st.SIZES] == sorted(st.METRIC_COARSE[s][0] for s in st.SIZES)


def test_user_docs_table_matches_the_data():
    import os

    path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "docs", "holes.md")
    rows = {}
    for line in open(path, encoding="utf-8"):
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if cells and cells[0] in st.SIZES:
            rows[cells[0]] = cells
    assert list(rows) == st.SIZES

    def nums(text):
        return [float(x) for x in text.replace("×", "/").split("/")] if text != "–" else None

    for size, (_, p, tap, clear, cbore, csink) in rows.items():
        assert float(p) == st.pitch(size) and float(tap) == st.tap_drill(size)
        assert tuple(nums(clear)) == st.CLEARANCE[size]
        assert (tuple(nums(cbore)) if nums(cbore) else None) == st.counterbore(size)
        assert (float(csink) if csink != "–" else None) == st.COUNTERSINK.get(size)
