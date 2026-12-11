"""Standard sizes for metric screws and the holes made for them, ISO 286 fits and ISO 2768 general
tolerances.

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

The second half holds the ISO 286 limits and fits (tolerance classes such as H7 / g6 on drawings) and
the ISO 2768-1 general tolerances, with their sources next to the tables.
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


# ----------------------------------------------------------------------
# ISO 286 limits and fits, ISO 2768 general tolerances
# ----------------------------------------------------------------------
#
# Sources:
#
# * Standard tolerance grades IT1 to IT16: ISO 286-1:2010, Table 1 (nominal sizes up to 500 mm).
# * Fundamental deviations: ISO 286-1:2010, Table 2 (shafts: upper deviation es for c to h, lower
#   deviation ei for k to s) and Table 3 (holes). Holes C to H mirror the shafts (EI = -es). For K, M
#   and N up to IT8 and P to S up to IT7, ES = -ei + delta, where delta = IT(n) - IT(n-1) of the size
#   range (ISO 286-1, 5.3.2.3 "special rule"); for sizes up to 3 mm delta is 0.
# * js / JS: +-IT/2 (ISO 286-1:2010, without the rounding of the 1988 edition).
# * The resulting limit deviations agree with ISO 286-2:2010 (for example 10 H7 = +0.015 / 0,
#   25 s6 = +0.048 / +0.035, 10 K7 = +0.005 / -0.010) and with FreeCAD TechDraw's own ISO 286 table
#   (TechDrawTools/TaskHoleShaftFit.py), which tests/freecad cross-checks.
# * General tolerances for linear sizes: ISO 2768-1:1989, Table 1 (classes f, m, c, v).

# Upper limits (inclusive) of the size ranges of ISO 286-1 Table 1: a size belongs to the first range
# whose limit it does not exceed ("over 3 up to and including 6").
IT_RANGES: List[float] = [3, 6, 10, 18, 30, 50, 80, 120, 180, 250, 315, 400, 500]

# grade: tolerance in micrometres per range of IT_RANGES - ISO 286-1 Table 1
IT_GRADES: Dict[int, List[float]] = {
    1: [0.8, 1, 1, 1.2, 1.5, 1.5, 2, 2.5, 3.5, 4.5, 6, 7, 8],
    2: [1.2, 1.5, 1.5, 2, 2.5, 2.5, 3, 4, 5, 7, 8, 9, 10],
    3: [2, 2.5, 2.5, 3, 4, 4, 5, 6, 8, 10, 12, 13, 15],
    4: [3, 4, 4, 5, 6, 7, 8, 10, 12, 14, 16, 18, 20],
    5: [4, 5, 6, 8, 9, 11, 13, 15, 18, 20, 23, 25, 27],
    6: [6, 8, 9, 11, 13, 16, 19, 22, 25, 29, 32, 36, 40],
    7: [10, 12, 15, 18, 21, 25, 30, 35, 40, 46, 52, 57, 63],
    8: [14, 18, 22, 27, 33, 39, 46, 54, 63, 72, 81, 89, 97],
    9: [25, 30, 36, 43, 52, 62, 74, 87, 100, 115, 130, 140, 155],
    10: [40, 48, 58, 70, 84, 100, 120, 140, 160, 185, 210, 230, 250],
    11: [60, 75, 90, 110, 130, 160, 190, 220, 250, 290, 320, 360, 400],
    12: [100, 120, 150, 180, 210, 250, 300, 350, 400, 460, 520, 570, 630],
    13: [140, 180, 220, 270, 330, 390, 460, 540, 630, 720, 810, 890, 970],
    14: [250, 300, 360, 430, 520, 620, 740, 870, 1000, 1150, 1300, 1400, 1550],
    15: [400, 480, 580, 700, 840, 1000, 1200, 1400, 1600, 1850, 2100, 2300, 2500],
    16: [600, 750, 900, 1100, 1300, 1600, 1900, 2200, 2500, 2900, 3200, 3600, 4000],
}

# Some fundamental deviations change within a range of Table 1 (r and s above 50 mm, c above 30 mm):
# these letters use the finer intermediate ranges of ISO 286-1 Tables 2 and 3.
FINE_RANGES: List[float] = [3, 6, 10, 14, 18, 24, 30, 40, 50, 65, 80, 100, 120, 140, 160, 180, 200, 225, 250, 280,
                            315, 355, 400, 450, 500]

# shaft letter: fundamental deviation in micrometres (es for c-h, ei for k-s), per range - ISO 286-1 Table 2
SHAFT_DEVIATIONS: Dict[str, List[float]] = {  # IT_RANGES
    "d": [-20, -30, -40, -50, -65, -80, -100, -120, -145, -170, -190, -210, -230],
    "e": [-14, -20, -25, -32, -40, -50, -60, -72, -85, -100, -110, -125, -135],
    "f": [-6, -10, -13, -16, -20, -25, -30, -36, -43, -50, -56, -62, -68],
    "g": [-2, -4, -5, -6, -7, -9, -10, -12, -14, -15, -17, -18, -20],
    "h": [0] * 13,
    "k": [0, 1, 1, 1, 2, 2, 2, 3, 3, 4, 4, 4, 5],  # IT4 to IT7; 0 for coarser and finer grades
    "m": [2, 4, 6, 7, 8, 9, 11, 13, 15, 17, 20, 21, 23],
    "n": [4, 8, 10, 12, 15, 17, 20, 23, 27, 31, 34, 37, 40],
    "p": [6, 12, 15, 18, 22, 26, 32, 37, 43, 50, 56, 62, 68],
}
SHAFT_DEVIATIONS_FINE: Dict[str, List[float]] = {  # FINE_RANGES
    "c": [-60, -70, -80, -95, -95, -110, -110, -120, -130, -140, -150, -170, -180, -200, -210, -230, -240, -260,
          -280, -300, -330, -360, -400, -440, -480],
    "r": [10, 15, 19, 23, 23, 28, 28, 34, 34, 41, 43, 51, 54, 63, 65, 68, 77, 80, 84, 94, 98, 108, 114, 126, 132],
    "s": [14, 19, 23, 28, 28, 35, 35, 43, 43, 53, 59, 71, 79, 92, 100, 108, 122, 130, 140, 158, 170, 190, 208, 232,
          252],
}
FIT_LETTERS = sorted(SHAFT_DEVIATIONS) + sorted(SHAFT_DEVIATIONS_FINE) + ["js"]

# ISO 2768-1 Table 1: (upper size limit of the range, {class: permissible deviation +-mm}); sizes from 0.5 mm
GENERAL_TOLERANCES: List[Tuple[float, Dict[str, Optional[float]]]] = [
    (3, {"f": 0.05, "m": 0.1, "c": 0.2, "v": None}),
    (6, {"f": 0.05, "m": 0.1, "c": 0.3, "v": 0.5}),
    (30, {"f": 0.1, "m": 0.2, "c": 0.5, "v": 1.0}),
    (120, {"f": 0.15, "m": 0.3, "c": 0.8, "v": 1.5}),
    (400, {"f": 0.2, "m": 0.5, "c": 1.2, "v": 2.5}),
    (1000, {"f": 0.3, "m": 0.8, "c": 2.0, "v": 4.0}),
    (2000, {"f": 0.5, "m": 1.2, "c": 3.0, "v": 6.0}),
    (4000, {"f": None, "m": 2.0, "c": 4.0, "v": 8.0}),
]
GENERAL_TOLERANCE_CLASSES = {"f": "fine", "m": "medium", "c": "coarse", "v": "very coarse"}


def _range_index(size: float, limits: List[float]) -> int:
    if not 0 < size <= limits[-1]:
        raise ValueError("ISO 286 covers nominal sizes above 0 up to %g mm, not %s mm" % (limits[-1], _format_number(size)))
    for i, limit in enumerate(limits):
        if size <= limit + 1e-9:
            return i
    return len(limits) - 1  # pragma: no cover


def it_tolerance(grade: int, size: float) -> float:
    """Standard tolerance ITgrade for a nominal size, in micrometres (ISO 286-1 Table 1)."""
    if grade not in IT_GRADES:
        raise ValueError("tolerance grade IT%s is not covered; use IT1 to IT16" % grade)
    return IT_GRADES[grade][_range_index(size, IT_RANGES)]


def parse_fit(text: str) -> Tuple[str, int]:
    """'H7' -> ('H', 7), 'g6' -> ('g', 6), 'JS9' -> ('JS', 9). Raises ValueError for unknown classes."""
    s = str(text or "").strip().replace(" ", "")
    letters = s.rstrip("0123456789")
    digits = s[len(letters):]
    if not letters or not digits or letters.lower() not in FIT_LETTERS or not (letters.isupper() or letters.islower()):
        raise ValueError("unknown tolerance class %r; use a hole class such as H7, G7, K7, N7, P7 or a shaft class "
                         "such as g6, h6, k6, p6 (letters %s)" % (text, ", ".join(FIT_LETTERS)))
    if letters.lower() == "js":
        letters = "JS" if letters[0].isupper() else "js"
    return letters, int(digits)


def _shaft_deviation(letter: str, size: float) -> float:
    if letter in SHAFT_DEVIATIONS_FINE:
        return SHAFT_DEVIATIONS_FINE[letter][_range_index(size, FINE_RANGES)]
    return SHAFT_DEVIATIONS[letter][_range_index(size, IT_RANGES)]


def fit_deviations(size: float, fit: str) -> Tuple[float, float]:
    """(upper, lower) limit deviations in millimetres of a size with tolerance class ``fit`` (ISO 286).

    Upper case letters are holes (H7), lower case shafts (h6). Covered: holes C D E F G H JS K M N P R S
    and shafts c d e f g h js k m n p r s, grades IT1 to IT16 (K up to IT8), sizes up to 500 mm.
    """
    letters, grade = parse_fit(fit)
    it = it_tolerance(grade, size)
    hole = letters[0].isupper()
    low = letters.lower()
    if low == "js":
        upper, lower = it / 2.0, -it / 2.0
    elif not hole:
        if low in ("c", "d", "e", "f", "g", "h"):
            upper = _shaft_deviation(low, size)
            lower = upper - it
        else:
            ei = _shaft_deviation(low, size)
            if low == "k" and not 4 <= grade <= 7:
                ei = 0.0
            lower, upper = ei, ei + it
    else:
        if low in ("c", "d", "e", "f", "g", "h"):
            lower = -_shaft_deviation(low, size)
            upper = lower + it
        else:
            if low == "k" and grade > 8:
                raise ValueError("ISO 286 defines K only up to K8")
            # delta = IT(n) - IT(n-1), defined for IT3 to IT8; 0 up to 3 mm (ISO 286-1 Table 3)
            delta = it - it_tolerance(grade - 1, size) if size > 3 and 3 <= grade <= 8 else 0.0
            ei = _shaft_deviation(low, size)
            if low == "k":
                upper = 0.0 if size <= 3 else -ei + delta
            elif low == "m":
                upper = -ei + (delta if grade <= 8 else 0.0)
            elif low == "n":
                upper = -ei + delta if grade <= 8 or size <= 3 else 0.0
            else:  # p, r, s
                upper = -ei + (delta if grade <= 7 else 0.0)
            lower = upper - it
    return round(upper / 1000.0, 6), round(lower / 1000.0, 6)


def parse_general_tolerance(text: str) -> Optional[Tuple[str, str]]:
    """'ISO 2768-m' or 'ISO 2768-mK' -> ('m', 'K'); None if the text names no ISO 2768 class."""
    s = str(text or "").replace(" ", "").upper()
    if not s.startswith("ISO2768-") and not s.startswith("ISO2768"):
        return None
    rest = s[len("ISO2768"):].lstrip("-")
    if not rest or rest[0].lower() not in GENERAL_TOLERANCE_CLASSES:
        return None
    geo = rest[1:]
    if geo and geo not in ("H", "K", "L"):
        return None
    return rest[0].lower(), geo


def general_tolerance(size: float, cls: str = "m") -> Optional[float]:
    """Permissible deviation (+-mm) of a linear size under ISO 2768-1 class f, m, c or v; None if the
    class gives none for that size (below 0.5 mm, or f above 2000 mm, v below 3 mm)."""
    c = str(cls).strip().lower()
    if c not in GENERAL_TOLERANCE_CLASSES:
        raise ValueError("unknown ISO 2768-1 class %r; use f, m, c or v" % cls)
    if size < 0.5:
        return None
    for limit, values in GENERAL_TOLERANCES:
        if size <= limit + 1e-9:
            return values[c]
    return None
