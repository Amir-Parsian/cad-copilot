"""The scripted conversation of the showcase demo: a pillow-block bearing housing, start to drawing.

A stand-in for a model, like ``tools/screenshots/demo_model.py`` (it reuses the OpenAI-compatible server
of ``tests/scripted_model.py``): fixed sequences of real tool calls, some of which read the previous tool
results the way a model would. FreeCAD really builds, changes, checks and draws the part; nothing here is
a picture. It only knows these three requests, in this order.
"""

import json
import os
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, "tests"))

import scripted_model  # noqa: E402  (tests/scripted_model.py)

PROJECT = "Pillow block"
DESCRIPTION = "Bearing housing for a conveyor idler shaft"

BUILD_PROMPT = ("Make a pillow block for a 6204 bearing (47 mm OD, 14 mm wide): a 170 x 46 x 14 mm base with "
                "two M10 clearance holes 136 mm apart, the shaft 55 mm above the bottom, and a 28 mm bore "
                "behind the bearing seat. Grey cast iron.")
RESIZE_PROMPT = "The shaft is 30 mm now. Change it to a 6206 bearing (62 mm OD, 16 mm wide)."
DRAWING_PROMPT = "Make an A3 drawing with a section through the bore and export it as PDF."
PROMPTS = [BUILD_PROMPT, RESIZE_PROMPT, DRAWING_PROMPT]

# Between the second and the third request the demo's user works without the copilot: the ribbon's
# Machinability check finds the two sharp corners where the pedestal meets the base, and the user picks
# those edges in the 3D view and rounds them with the ribbon's Fillet. The drawing then shows the result.
CORNER_RADIUS = 8.0

# the part, in mm: X along the base, Y along the shaft, Z up
BASE_L, BASE_W, BASE_T = 170.0, 46.0, 14.0
AXIS_Z = 55.0
HOLE_SPAN = 136.0
HOUSING_R, SEAT_R, SEAT_DEPTH, BORE_R = 36.0, 23.5, 14.0, 14.0     # 6204: 47 x 14, shaft 20
HOUSING_R2, SEAT_R2, SEAT_DEPTH2, BORE_R2 = 45.0, 31.0, 16.0, 19.0  # 6206: 62 x 16, shaft 30
FRONT = -BASE_W / 2
ALONG_Y = {"rotation_axis": [1, 0, 0], "rotation_angle": -90}  # a cylinder's +Z turned to +Y
CORNERS = [[-HOUSING_R2, 0, BASE_T], [HOUSING_R2, 0, BASE_T]]  # mid-points of the edges the user fillets

_names = {}


def _json(results, i=0):
    return json.loads(results[i])


def _created(results, i=0, key=None):
    name = _json(results, i)["created"]["name"]
    if key:
        _names[key] = name
    return name


def _elements(results, i=0):
    return [e["name"] for e in _json(results, i)["elements"]]


def _call(name, **args):
    return (name, args)


def _mass_kg(results, i=0):
    data = _json(results, i)
    return float((data.get("total") or data)["mass_g"]) / 1000.0


def _built(results):
    return ("The pillow block is ready: a 170 × 46 × 14 mm base with two M10 clearance holes (11 mm) 136 mm "
            "apart, a 72 mm housing with the shaft axis 55 mm up, a 47 × 14 mm seat for the 6204 and a 28 mm "
            "bore behind it. The solid is valid and weighs **%.2f kg** in grey cast iron." % _mass_kg(results, 2),
            [])


def _resized(results):
    return ("Changed in place, nothing rebuilt: the seat is now 62 × 16 mm for the 6206, the bore behind it "
            "38 mm, and the housing grew to 90 mm to keep a 14 mm wall. The solid is still valid and now weighs "
            "**%.2f kg**." % _mass_kg(results, 1), [])


STEPS = [
    # 1: build
    ("I'll make the base with its bolt holes first, then the housing on a pedestal, then bore it.",
     [_call("create_primitive", kind="box", length=BASE_L, width=BASE_W, height=BASE_T,
            position=[-BASE_L / 2, FRONT, 0], label="Base")]),
    lambda r: ("", [_call("get_topology", object=_created(r, key="base"), kind="edges", aligned="z")]),
    lambda r: ("", [_call("fillet", object=_names["base"], edges=_elements(r), radius=8, label="Base")]),
    lambda r: ("", [_call("get_topology", object=_created(r, key="base_fillet"), kind="faces", aligned="+z",
                          at="max_z")]),
    lambda r: ("", [_call("hole", object=_names["base_fillet"], face=_elements(r)[0], size="M10",
                          kind="clearance", through_all=True, label="Bolt holes",
                          positions=[[-HOLE_SPAN / 2, 0, BASE_T], [HOLE_SPAN / 2, 0, BASE_T]])]),
    lambda r: ("Now the housing: a pedestal and a cylinder along the shaft axis.",
               [_call("create_primitive", kind="box", length=2 * HOUSING_R, width=BASE_W, height=AXIS_Z - BASE_T,
                      position=[-HOUSING_R, FRONT, BASE_T], label="Pedestal"),
                _call("create_primitive", kind="cylinder", radius=HOUSING_R, height=BASE_W,
                      position=[0, FRONT, AXIS_Z], label="Housing", **ALONG_Y)]),
    lambda r: ("", [_call("boolean", operation="union", base="Bolt holes", tools=[_created(r, 0), _created(r, 1)],
                          label="Block")]),
    lambda r: ("And the bores: the bearing seat from the front, the shaft bore right through.",
               [_call("create_primitive", kind="cylinder", radius=SEAT_R, height=SEAT_DEPTH,
                      position=[0, FRONT, AXIS_Z], label="Bearing seat", **ALONG_Y),
                _call("create_primitive", kind="cylinder", radius=BORE_R, height=BASE_W,
                      position=[0, FRONT, AXIS_Z], label="Shaft bore", **ALONG_Y)]),
    lambda r: ("", [_call("boolean", operation="cut", base="Block", tools=[_created(r, 0), _created(r, 1)],
                          label="Pillow block")]),
    lambda r: ("", [_call("check_geometry", object=_created(r, key="part")),
                    _call("set_material", objects=[_names["part"]], material="grey cast iron EN-GJL-250"),
                    _call("mass_properties", objects=[_names["part"]])]),
    _built,
    # 2: another bearing, changed in place
    ("The seat, the bore and the housing around them are parameters of the model, so I'll change those.",
     [_call("set_property", object="Bearing seat", property="Radius", value="%g mm" % SEAT_R2),
      _call("set_property", object="Bearing seat", property="Height", value="%g mm" % SEAT_DEPTH2),
      _call("set_property", object="Shaft bore", property="Radius", value="%g mm" % BORE_R2)]),
    ("", [_call("set_property", object="Housing", property="Radius", value="%g mm" % HOUSING_R2),
          _call("set_property", object="Pedestal", property="Length", value="%g mm" % (2 * HOUSING_R2)),
          _call("set_property", object="Pedestal", property="Placement.Base.x", value="%g mm" % -HOUSING_R2)]),
    lambda r: ("", [_call("check_geometry", object=PROJECT), _call("mass_properties", objects=[PROJECT])]),
    _resized,
    # 3: the drawing
    ("", [_call("create_drawing", sheet="A3", views=["front", "top", "right", "iso"],
                title_block={"title": "Pillow block 6206", "drawing_number": "PB-6206-01"},
                notes=["Break all sharp edges 0.5 × 45°.", "Bearing seat Ø62 H7."])]),
    ("", [_call("add_section_view", base_view="front", point=[0, 0, AXIS_Z], normal=[1, 0, 0])]),
    ("", [_call("add_dimensions", mode="auto")]),
    ("", [_call("export_drawing", path="drawings/pillow-block.pdf"),
          _call("export_drawing", path="drawings/pillow-block.svg")]),
    ("The A3 drawing has front, top, right and iso views, section A–A through the bore, the overall "
     "dimensions and the hole callout. It is in the file list as `drawings/pillow-block.pdf` (and an SVG "
     "you can preview).", []),
]


def install():
    """Add the showcase to the scripted model's conversations (it matches the first user message)."""
    scripted_model.SCRIPTS["showcase-demo"] = (BUILD_PROMPT[:40], STEPS)


def paced_streaming(first_delay=0.35, chunk_delay=0.025, call_delay=0.25):
    """Stream the replies at a pace a viewer can follow, so the video shows each step."""
    chunks = scripted_model.sse_chunks

    def paced(text, calls, prompt_tokens):
        time.sleep(first_delay)
        for chunk in chunks(text, calls, prompt_tokens):
            delta = (chunk.get("choices") or [{}])[0].get("delta") or {}
            time.sleep(call_delay if delta.get("tool_calls") else chunk_delay)
            yield chunk

    scripted_model.sse_chunks = paced


ScriptedModelServer = scripted_model.ScriptedModelServer
