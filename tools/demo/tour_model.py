"""The scripted conversations of the narrated tour's second half, and the files it uses.

Like ``showcase_model.py``: a stand-in for a model that answers with fixed sequences of real tool calls, some
of which read the previous results the way a model would. FreeCAD really builds and changes the parts.
It knows two conversations, each in its own project:

- the bracket: a hand sketch is attached to the message and the copilot builds the bracket it shows;
- the motor plate: a STEP file is uploaded, the user picks its top face, and asks for countersunk holes.

``make_assets(folder, freecad_python)`` draws the sketch (Pillow) and makes the STEP file (FreeCAD).
"""

import json
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, os.path.join(ROOT, "tests"))

import scripted_model  # noqa: E402  (tests/scripted_model.py)

# ---------------------------------------------------------------------- the bracket, from a sketch

BRACKET_PROJECT = "Shelf bracket"
BRACKET_DESCRIPTION = "From a hand sketch"
BRACKET_PROMPT = "Model the bracket in my sketch, in 5 mm aluminium. The holes are for M5 screws."
WIDTH, BASE_LEN, HEIGHT, THICK, INSIDE_R = 40.0, 60.0, 80.0, 5.0, 6.0
BASE_HOLES = [[10.0, 40.0, THICK], [30.0, 40.0, THICK]]
UPRIGHT_HOLES = [[10.0, THICK, 60.0], [30.0, THICK, 60.0]]
NEW_HEIGHT = 100  # the height the user types in the Properties panel

# ---------------------------------------------------------------------- the motor plate, from a STEP file

PLATE_PROJECT = "Motor plate"
PLATE_DESCRIPTION = "Mounting plate for a NEMA 17 stepper"
PLATE_FILE = "motor-plate.step"
PLATE_PROMPT = "Add four M3 countersunk holes on a 31 mm square around the bore, for a NEMA 17 motor."
PLATE_SIZE, PLATE_T, PILOT_D = 70.0, 6.0, 22.5
NEMA = 31.0 / 2

_names = {}


def _json(results, i=0):
    return json.loads(results[i])


def _created(results, i=0, key=None):
    name = _json(results, i)["created"]["name"]
    if key:
        _names[key] = name
    return name


def _first_element(results, i=0):
    return _json(results, i)["elements"][0]["name"]


def _call(name, **args):
    return (name, args)


def _mass_g(results, i=0):
    data = _json(results, i)
    return float((data.get("total") or data)["mass_g"])


BRACKET_STEPS = [
    ("From your sketch: an L-bracket %g mm wide with a %g mm base and an %g mm upright, %g mm thick, a %g mm "
     "inside radius and two M5 clearance holes in each leg. I'll build the two legs first."
     % (WIDTH, BASE_LEN, HEIGHT, THICK, INSIDE_R),
     [_call("create_primitive", kind="box", length=WIDTH, width=BASE_LEN, height=THICK, position=[0, 0, 0],
            label="Base leg"),
      _call("create_primitive", kind="box", length=WIDTH, width=THICK, height=HEIGHT, position=[0, 0, 0],
            label="Upright")]),
    lambda r: ("", [_call("boolean", operation="union", base=_created(r, 0), tools=[_created(r, 1)], label="Legs")]),
    lambda r: ("Now the inside radius where the legs meet.",
               [_call("get_topology", object=_created(r, key="legs"), kind="edges", aligned="x",
                      near=[WIDTH / 2, THICK, THICK], limit=1)]),
    lambda r: ("", [_call("fillet", object=_names["legs"], edges=[_first_element(r)], radius=INSIDE_R,
                          label="Bracket")]),
    lambda r: ("And the screw holes, from the ISO table for M5.",
               [_call("get_topology", object=_created(r, key="bracket"), kind="faces", aligned="+z",
                      near=[WIDTH / 2, 40, THICK], limit=1)]),
    lambda r: ("", [_call("hole", object=_names["bracket"], face=_first_element(r), size="M5", kind="clearance",
                          through_all=True, positions=BASE_HOLES, label="Base holes")]),
    lambda r: ("", [_call("get_topology", object=_created(r, key="base_holes"), kind="faces", aligned="+y",
                          near=[WIDTH / 2, THICK, 60], limit=1)]),
    lambda r: ("", [_call("hole", object=_names["base_holes"], face=_first_element(r), size="M5", kind="clearance",
                          through_all=True, positions=UPRIGHT_HOLES, label="Shelf bracket")]),
    lambda r: ("", [_call("check_geometry", object=_created(r, key="part")),
                    _call("set_material", objects=[_names["part"]], material="aluminium 6061-T6"),
                    _call("mass_properties", objects=[_names["part"]])]),
    lambda r: ("The bracket is ready: %g × %g × %g mm in 5 mm aluminium, a %g mm inside radius and two 5.5 mm "
               "clearance holes for M5 in each leg. The solid is valid and weighs **%.0f g**. The legs are boxes, "
               "so you can change their sizes in the Properties panel." % (WIDTH, BASE_LEN, HEIGHT, INSIDE_R,
                                                                        _mass_g(r, 2)), []),
]


def _plate_face(results):
    """The face the user picked, from get_selection."""
    picked = _json(results).get("selection") or []
    for item in picked:
        elements = item.get("elements") or item.get("sub_elements") or []
        if isinstance(item.get("element"), str):
            elements = [item["element"]]
        faces = [e for e in elements if str(e).startswith("Face")]
        if faces:
            _names["plate"] = item["object"]
            return item["object"], faces[0]
    raise ValueError("no face is selected: %s" % results[0][:300])


def _plate_holes(results):
    obj, face = _plate_face(results)
    pts = [[x * NEMA, y * NEMA, PLATE_T] for x in (-1, 1) for y in (-1, 1)]
    return ("You picked the top face. Four M3 countersunk holes, 90°, on the 31 mm square of a NEMA 17, centred "
            "on the bore.",
            [_call("hole", object=obj, face=face, size="M3", kind="clearance", head="countersink", through_all=True,
                   positions=pts, label="Motor plate")])


def _plate_check(results):
    _names["hole"] = _json(results)
    return ("", [_call("check_geometry", object=_created(results, key="part"))])


def _plate_done(_results):
    hole = _names.get("hole") or {}
    head = hole.get("head") or {}
    sink = (" countersunk to %g mm at %g°%s" % (head["diameter"], head.get("angle", 90),
                                                 " (%s)" % head["standard"] if head.get("standard") else "")
            if head.get("diameter") else "")
    callout = (" The drawing callout is %s." % hole["callout"]) if hole.get("callout") else ""
    return ("Done: four M3 clearance holes%s on the 31 mm square, through the 6 mm plate, and the solid is "
            "valid.%s The STEP file you uploaded is unchanged; download the new model as STEP from the button at "
            "the top." % (sink, callout), [])


PLATE_STEPS = [
    ("", [_call("get_selection")]),
    _plate_holes,
    _plate_check,
    _plate_done,
]


def install():
    scripted_model.SCRIPTS["tour-bracket"] = (BRACKET_PROMPT[:40], BRACKET_STEPS)
    scripted_model.SCRIPTS["tour-plate"] = (PLATE_PROMPT[:40], PLATE_STEPS)


# ---------------------------------------------------------------------- the files


def _hand_font(size):
    from PIL import ImageFont

    for path in ("/System/Library/Fonts/Supplemental/Bradley Hand Bold.ttf",
                 "/System/Library/Fonts/Supplemental/Chalkboard.ttc", "/Library/Fonts/Bradley Hand Bold.ttf",
                 "/usr/share/fonts/truetype/dejavu/DejaVuSans-Oblique.ttf"):
        try:
            return ImageFont.truetype(path, size)
        except OSError:
            pass
    return ImageFont.load_default(size)


def draw_sketch(path):
    """A pencil sketch of the bracket on squared paper: a side view, a top view and the dimensions."""
    import random

    from PIL import Image, ImageDraw, ImageFilter

    rnd = random.Random(7)
    w, h = 1600, 1150
    img = Image.new("RGB", (w, h), (250, 248, 240))
    d = ImageDraw.Draw(img)
    for x in range(0, w, 40):
        d.line((x, 0, x, h), fill=(214, 226, 238), width=2)
    for y in range(0, h, 40):
        d.line((0, y, w, y), fill=(214, 226, 238), width=2)
    ink = (40, 44, 64)

    def line(x0, y0, x1, y1, width=5):
        # a hand's line: slightly wavy, drawn twice
        for k in range(2):
            pts = []
            for i in range(9):
                u = i / 8
                pts.append((x0 + (x1 - x0) * u + rnd.uniform(-2, 2), y0 + (y1 - y0) * u + rnd.uniform(-2, 2)))
            d.line(pts, fill=ink, width=width - k * 2, joint="curve")

    def circle(cx, cy, r):
        d.ellipse((cx - r + rnd.uniform(-1, 1), cy - r, cx + r, cy + r + rnd.uniform(-1, 1)), outline=ink, width=4)

    def text(x, y, s, size=46, anchor="mm"):
        d.text((x, y), s, font=_hand_font(size), fill=ink, anchor=anchor)

    def dim(x0, y0, x1, y1, label, off):
        line(x0, y0, x1, y1, 3)
        text((x0 + x1) / 2 + off[0], (y0 + y1) / 2 + off[1], label)

    s = 6.0  # px per mm
    # side view: the L, base along x, upright on the left
    ox, oy = 140, 820
    line(ox, oy, ox + BASE_LEN * s, oy)
    line(ox + BASE_LEN * s, oy, ox + BASE_LEN * s, oy - THICK * s)
    line(ox + BASE_LEN * s, oy - THICK * s, ox + (THICK + INSIDE_R) * s, oy - THICK * s)
    d.arc((ox + THICK * s, oy - (THICK + 2 * INSIDE_R) * s, ox + (THICK + 2 * INSIDE_R) * s, oy - THICK * s),
          90, 180, fill=ink, width=5)
    line(ox + THICK * s, oy - (THICK + INSIDE_R) * s, ox + THICK * s, oy - HEIGHT * s)
    line(ox + THICK * s, oy - HEIGHT * s, ox, oy - HEIGHT * s)
    line(ox, oy - HEIGHT * s, ox, oy)
    dim(ox, oy + 50, ox + BASE_LEN * s, oy + 50, "60", (0, 38))
    dim(ox - 50, oy, ox - 50, oy - HEIGHT * s, "80", (-40, 0))
    text(ox + 150, oy - 150, "R6", 40)
    text(ox + 260, oy - 70, "t = 5", 40)
    text(ox + 180, 110, "SIDE", 40)
    # top view of the base, with its holes
    tx, ty = 820, 300
    line(tx, ty, tx + BASE_LEN * s, ty)
    line(tx + BASE_LEN * s, ty, tx + BASE_LEN * s, ty + WIDTH * s)
    line(tx + BASE_LEN * s, ty + WIDTH * s, tx, ty + WIDTH * s)
    line(tx, ty + WIDTH * s, tx, ty)
    line(tx + THICK * s, ty, tx + THICK * s, ty + WIDTH * s, 3)
    for hx, hy in ((40, 10), (40, 30)):
        circle(tx + hx * s, ty + hy * s, 17)
    dim(tx, ty - 50, tx + BASE_LEN * s, ty - 50, "60", (0, -36))
    dim(tx + BASE_LEN * s + 50, ty, tx + BASE_LEN * s + 50, ty + WIDTH * s, "40", (44, 0))
    text(tx + 40 * s, ty + WIDTH * s + 60, "2x M5 each leg", 44)
    text(tx + 40 * s, ty + WIDTH * s + 115, "(upright: 60 up)", 38)
    text(tx + 150, 110, "TOP", 40)
    text(1180, 1060, "bracket - alu", 48)
    img = img.filter(ImageFilter.GaussianBlur(0.6))
    img.save(path)
    return path


PLATE_SCRIPT = r'''
import os, sys
sys.path.append(os.path.join(os.path.dirname(os.path.dirname(sys.executable)), "lib"))  # FreeCAD's own Python
import FreeCAD as App, Part
out, size, t, pilot = sys.argv[-4], float(sys.argv[-3]), float(sys.argv[-2]), float(sys.argv[-1])
plate = Part.makeBox(size, size, t, App.Vector(-size / 2, -size / 2, 0))
plate = plate.makeFillet(5.0, [e for e in plate.Edges if abs(e.tangentAt(0).z) > 0.99])
plate = plate.cut(Part.makeCylinder(pilot / 2, t, App.Vector(0, 0, 0)))
for x in (-1, 1):
    for y in (-1, 1):
        plate = plate.cut(Part.makeCylinder(2.75, t, App.Vector(x * (size / 2 - 8), y * (size / 2 - 8), 0)))
plate.exportStep(out)
print("wrote", out)
'''


def make_plate(path, freecad_python):
    """The STEP file the tour uploads: a plate with a pilot bore and four corner holes, made by FreeCAD."""
    script = os.path.join(os.path.dirname(path), "make_plate.py")
    with open(script, "w", encoding="utf-8") as fh:
        fh.write(PLATE_SCRIPT)
    subprocess.run([freecad_python, script, path, str(PLATE_SIZE), str(PLATE_T), str(PILOT_D)], check=True,
                   timeout=180)
    if not os.path.exists(path):
        raise SystemExit("FreeCAD did not write %s" % path)
    return path


def make_assets(folder, freecad_python):
    os.makedirs(folder, exist_ok=True)
    sketch = draw_sketch(os.path.join(folder, "bracket-sketch.png"))
    plate = make_plate(os.path.join(folder, PLATE_FILE), freecad_python)
    return {"sketch": sketch, "plate": plate}


if __name__ == "__main__":
    print(make_assets(sys.argv[1], sys.argv[2]))
