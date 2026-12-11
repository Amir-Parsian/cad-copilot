"""Standard sizes for metric screws and the holes made for them.

Pure data plus small lookup helpers: no FreeCAD, standard library only, so the tables can be unit
tested and shared (the ``hole`` tool today; standard parts and drawing callouts later).

All dimensions are in millimetres, angles in degrees. Sizes are ISO metric coarse threads M1.6 to
M24 (ISO 261 first and second choice). Fine and inch (UNC/UNF) threads are not covered yet.

Sources:

* Coarse pitch: ISO 261 / ISO 262.
* Tap drill: ISO 2306 for the 6H tolerance class, which for coarse threads is the workshop rule
  "nominal diameter minus pitch" rounded to a stock drill size (M5 -> 4.2, M8 -> 6.8). FreeCAD's
  PartDesign Hole uses the same values.
* Clearance holes: ISO 273, series fine / medium / coarse, called ``close`` / ``normal`` / ``loose``
  here (the names most CAD tools use).
* Counterbores: for socket head cap screws ISO 4762 (M18 and M22: DIN 912, the same head). Diameter
  from DIN 974-1; depth is the maximum head height k (= d for ISO 4762) plus an allowance so the
  head sits just below the surface (0.3 mm up to M3, 0.4 mm M4-M6, 0.6 mm M8-M12, 0.8 mm above).
* Countersinks: for countersunk socket head screws ISO 10642 (90 degrees, M3 to M20). Diameter is
  the theoretical maximum head diameter dk plus 0.2 mm, rounded up to 0.1 mm, so the head sits
  flush or just below the surface.
"""

from __future__ import annotations

from typing import Dict, List, Optional, Tuple

# size: (nominal diameter d, coarse pitch P) - ISO 261 / ISO 262
METRIC_COARSE: Dict[str, Tuple[float, float]] = {
    "M1.6": (1.6, 0.35),
    "M2": (2.0, 0.4),
    "M2.5": (2.5, 0.45),
    "M3": (3.0, 0.5),
    "M3.5": (3.5, 0.6),
    "M4": (4.0, 0.7),
    "M5": (5.0, 0.8),
    "M6": (6.0, 1.0),
    "M8": (8.0, 1.25),
    "M10": (10.0, 1.5),
    "M12": (12.0, 1.75),
    "M14": (14.0, 2.0),
    "M16": (16.0, 2.0),
    "M18": (18.0, 2.5),
    "M20": (20.0, 2.5),
    "M22": (22.0, 2.5),
    "M24": (24.0, 3.0),
}

SIZES: List[str] = list(METRIC_COARSE)

# size: tap drill diameter - ISO 2306 (6H), about d - P rounded to a stock drill
TAP_DRILL: Dict[str, float] = {
    "M1.6": 1.25,
    "M2": 1.6,
    "M2.5": 2.05,
    "M3": 2.5,
    "M3.5": 2.9,
    "M4": 3.3,
    "M5": 4.2,
    "M6": 5.0,
    "M8": 6.8,
    "M10": 8.5,
    "M12": 10.2,
    "M14": 12.0,
    "M16": 14.0,
    "M18": 15.5,
    "M20": 17.5,
    "M22": 19.5,
    "M24": 21.0,
}

FITS: List[str] = ["close", "normal", "loose"]

# size: (close, normal, loose) clearance hole diameter - ISO 273 (fine, medium, coarse)
CLEARANCE: Dict[str, Tuple[float, float, float]] = {
    "M1.6": (1.7, 1.8, 2.0),
    "M2": (2.2, 2.4, 2.6),
    "M2.5": (2.7, 2.9, 3.1),
    "M3": (3.2, 3.4, 3.6),
    "M3.5": (3.7, 3.9, 4.2),
    "M4": (4.3, 4.5, 4.8),
    "M5": (5.3, 5.5, 5.8),
    "M6": (6.4, 6.6, 7.0),
    "M8": (8.4, 9.0, 10.0),
    "M10": (10.5, 11.0, 12.0),
    "M12": (13.0, 13.5, 14.5),
    "M14": (15.0, 15.5, 16.5),
    "M16": (17.0, 17.5, 18.5),
    "M18": (19.0, 20.0, 21.0),
    "M20": (21.0, 22.0, 24.0),
    "M22": (23.0, 24.0, 26.0),
    "M24": (25.0, 26.0, 28.0),
}

# size: (head diameter dk max, head height k max) - ISO 4762 socket head cap screws (M18, M22: DIN 912)
SOCKET_HEAD: Dict[str, Tuple[float, float]] = {
    "M1.6": (3.0, 1.6),
    "M2": (3.8, 2.0),
    "M2.5": (4.5, 2.5),
    "M3": (5.5, 3.0),
    "M4": (7.0, 4.0),
    "M5": (8.5, 5.0),
    "M6": (10.0, 6.0),
    "M8": (13.0, 8.0),
    "M10": (16.0, 10.0),
    "M12": (18.0, 12.0),
    "M14": (21.0, 14.0),
    "M16": (24.0, 16.0),
    "M18": (27.0, 18.0),
    "M20": (30.0, 20.0),
    "M22": (33.0, 22.0),
    "M24": (36.0, 24.0),
}

COUNTERBORE_STANDARD = "ISO 4762"

# size: (counterbore diameter, counterbore depth) for ISO 4762 screws - DIN 974-1, depth = k + allowance
COUNTERBORE: Dict[str, Tuple[float, float]] = {
    "M1.6": (3.5, 1.9),
    "M2": (4.4, 2.3),
    "M2.5": (5.5, 2.8),
    "M3": (6.5, 3.3),
    "M4": (8.0, 4.4),
    "M5": (10.0, 5.4),
    "M6": (11.0, 6.4),
    "M8": (15.0, 8.6),
    "M10": (18.0, 10.6),
    "M12": (20.0, 12.6),
    "M14": (24.0, 14.8),
    "M16": (26.0, 16.8),
    "M18": (30.0, 18.8),
    "M20": (33.0, 20.8),
    "M22": (36.0, 22.8),
    "M24": (40.0, 24.8),
}

COUNTERSINK_STANDARD = "ISO 10642"
COUNTERSINK_ANGLE = 90.0

# size: theoretical maximum head diameter dk - ISO 10642 countersunk socket head screws
COUNTERSUNK_HEAD: Dict[str, float] = {
    "M3": 6.72,
    "M4": 8.96,
    "M5": 11.2,
    "M6": 13.44,
    "M8": 17.92,
    "M10": 22.4,
    "M12": 26.88,
    "M14": 30.8,
    "M16": 33.6,
    "M20": 40.32,
}

# size: countersink diameter at the surface for ISO 10642 screws (dk + 0.2, rounded up to 0.1)
COUNTERSINK: Dict[str, float] = {
    "M3": 7.0,
    "M4": 9.2,
    "M5": 11.4,
    "M6": 13.7,
    "M8": 18.2,
    "M10": 22.6,
    "M12": 27.1,
    "M14": 31.0,
    "M16": 33.8,
    "M20": 40.6,
}

INTERNAL_THREAD_CLASS = "6H"  # ISO 965-1 default tolerance class for nuts and tapped holes

DRILL_POINT_ANGLE = 118.0  # standard twist drill point angle


def _format_number(value: float) -> str:
    return ("%.3f" % value).rstrip("0").rstrip(".")


def normalize_size(text: str) -> str:
    """'m3', ' M3 ', 'M3x0.5', 'M3.0' -> 'M3'. Raises ValueError for unknown sizes or fine pitches."""
    raw = str(text or "").strip()
    s = raw.upper().replace(" ", "").replace("×", "X")
    pitch: Optional[float] = None
    if "X" in s:
        s, _, p = s.partition("X")
        try:
            pitch = float(p)
        except ValueError:
            raise ValueError("bad thread size %r; use a metric size like M3 or M3x0.5" % raw)
    if not s.startswith("M"):
        raise ValueError("unknown size %r; use one of %s" % (raw, ", ".join(SIZES)))
    try:
        size = "M" + _format_number(float(s[1:]))
    except ValueError:
        raise ValueError("unknown size %r; use one of %s" % (raw, ", ".join(SIZES)))
    if size not in METRIC_COARSE:
        raise ValueError("unknown size %r; use one of %s" % (raw, ", ".join(SIZES)))
    coarse = METRIC_COARSE[size][1]
    if pitch is not None and abs(pitch - coarse) > 1e-9:
        raise ValueError(
            "%s has a %s mm pitch; only coarse threads are supported (%sx%s)"
            % (raw, _format_number(pitch), size, _format_number(coarse))
        )
    return size


def nominal_diameter(size: str) -> float:
    return METRIC_COARSE[normalize_size(size)][0]


def pitch(size: str) -> float:
    return METRIC_COARSE[normalize_size(size)][1]


def tap_drill(size: str) -> float:
    return TAP_DRILL[normalize_size(size)]


def clearance(size: str, fit: str = "normal") -> float:
    """ISO 273 clearance hole diameter for ``fit`` in close / normal / loose."""
    f = str(fit or "normal").strip().lower()
    if f not in FITS:
        raise ValueError("unknown fit %r; use one of %s" % (fit, ", ".join(FITS)))
    return CLEARANCE[normalize_size(size)][FITS.index(f)]


def counterbore(size: str) -> Optional[Tuple[float, float]]:
    """(diameter, depth) of the counterbore for an ISO 4762 screw, or None if the size has none."""
    return COUNTERBORE.get(normalize_size(size))


def countersink(size: str) -> Optional[Tuple[float, float]]:
    """(diameter, angle) of the countersink for an ISO 10642 screw, or None if the size has none."""
    d = COUNTERSINK.get(normalize_size(size))
    return None if d is None else (d, COUNTERSINK_ANGLE)


def thread_designation(size: str) -> str:
    """ISO designation of an internal coarse thread, e.g. 'M5-6H' (the coarse pitch is not written)."""
    return "%s-%s" % (normalize_size(size), INTERNAL_THREAD_CLASS)


# Stock twist drills (the metric jobber series of DIN 338 / ISO 235 as commonly stocked): 0.1 mm steps
# from 0.5 to 13 mm, 0.5 mm steps to 20 mm. Larger holes are usually bored or helically milled, so no
# size is "non-standard" above MAX_DRILL.
MAX_DRILL = 20.0
STOCK_DRILLS: List[float] = [round(0.5 + 0.1 * i, 1) for i in range(126)] + [13.5 + 0.5 * i for i in range(14)]


def standard_hole(diameter: float, tol: float = 0.005) -> Optional[str]:
    """What a hole diameter is in the tables: 'M5 tap drill', 'M5 clearance (normal)', 'M5 counterbore',
    '5.5 mm drill', or None if it matches nothing (within ``tol`` mm)."""
    d = float(diameter)
    for size in SIZES:
        if abs(TAP_DRILL[size] - d) <= tol:
            return "%s tap drill" % size
    for size in SIZES:
        for fit, value in zip(FITS, CLEARANCE[size]):
            if abs(value - d) <= tol:
                return "%s clearance (%s)" % (size, fit)
    for size, (cb, _depth) in COUNTERBORE.items():
        if abs(cb - d) <= tol:
            return "%s counterbore" % size
    for x in STOCK_DRILLS:
        if abs(x - d) <= tol:
            return "%s mm drill" % _format_number(x)
    return None


def nearest_drills(diameter: float) -> List[float]:
    """The standard sizes just below and just above ``diameter`` (stock drills and tap drills)."""
    d = float(diameter)
    sizes = sorted(set(STOCK_DRILLS) | set(TAP_DRILL.values()))
    below = [x for x in sizes if x < d]
    above = [x for x in sizes if x > d]
    return ([below[-1]] if below else []) + ([above[0]] if above else [])
