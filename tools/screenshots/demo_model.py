"""The scripted conversation the README screenshots show.

A stand-in for a model, like ``tests/scripted_model.py`` (whose OpenAI-compatible server it reuses):
fixed sequences of real tool calls, some of which read the previous tool results the way a model
would. FreeCAD really builds the geometry; nothing here is a picture. It only knows these prompts.
"""

import json
import os
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, "tests"))

import scripted_model  # noqa: E402  (tests/scripted_model.py)

PLATE_PROMPT = ("Make a 120 x 80 x 10 mm aluminium mounting plate with rounded corners, a 40 mm boss "
                "in the middle with a 20 mm bore, and four M6 counterbored holes 12 mm in from the corners.")
DRAWING_PROMPT = "Make a dimensioned A3 drawing of it and export it as PDF and SVG."

L, W, T = 120.0, 80.0, 10.0
CORNERS = [[12, 12, T], [L - 12, 12, T], [12, W - 12, T], [L - 12, W - 12, T]]

_names = {}


def _created(results, i=0, key=None):
    name = json.loads(results[i])["created"]["name"]
    if key:
        _names[key] = name
    return name


def _elements(results):
    return [e["name"] for e in json.loads(results[0])["elements"]]


def _call(name, **args):
    return (name, args)


def _mass(results):
    data = json.loads(results[0])
    mass = data.get("total_mass_kg") or data.get("mass_kg")
    if mass is None:
        parts = data.get("objects") or data.get("parts") or []
        mass = sum(p.get("mass_kg", 0) for p in parts) if parts else None
    tail = " It weighs %.0f g in aluminium 6061-T6." % (mass * 1000) if mass else ""
    return ("The 120 x 80 x 10 mm plate has 10 mm corner radii, a 40 mm boss rising 15 mm with a 20 mm "
            "bore through, and four M6 counterbored holes 12 mm from the corners." + tail, [])


def _boss(_holes):
    return ("Then the boss and its bore.",
            [_call("create_primitive", kind="cylinder", radius=20, height=15, position=[L / 2, W / 2, T],
                   label="Boss"),
             _call("create_primitive", kind="cylinder", radius=10, height=T + 15, position=[L / 2, W / 2, 0],
                   label="Bore")])


def _union(boss, _bore):
    return ("", [_call("boolean", operation="union", base=_names["holes"], tools=[boss], label="Plate with boss")])


STEPS = [
    # turn 1: the plate
    ("I'll start with the plate and round its four vertical corner edges.",
     [_call("create_primitive", kind="box", length=L, width=W, height=T, label="Plate")]),
    lambda r: ("", [_call("get_topology", object=_created(r, key="box"), kind="edges", aligned="z")]),
    lambda r: ("", [_call("fillet", object=_names["box"], edges=_elements(r), radius=10, label="Plate")]),
    lambda r: ("Now the counterbored holes in the top face.",
               [_call("get_topology", object=_created(r, key="fillet"), kind="faces", aligned="+z", at="max_z")]),
    lambda r: ("", [_call("hole", object=_names["fillet"], face=_elements(r)[0], positions=CORNERS, size="M6",
                          head="counterbore", through_all=True)]),
    lambda r: _boss(_created(r, key="holes")),
    lambda r: _union(_created(r, 0), _created(r, 1, key="bore")),
    lambda r: ("", [_call("boolean", operation="cut", base=_created(r), tools=[_names["bore"]],
                          label="Mounting plate")]),
    lambda r: ("", [_call("set_material", objects=[_created(r, key="part")], material="aluminium 6061-T6"),
                    _call("check_geometry", object=_names["part"])]),
    lambda r: ("", [_call("mass_properties", objects=[_names["part"]])]),
    _mass,
    # turn 2: the drawing
    ("", [_call("create_drawing", sheet="A3", views=["front", "top", "right", "iso"],
                title_block={"title": "Mounting plate", "drawing_number": "MP-001"})]),
    ("", [_call("add_dimensions")]),
    ("", [_call("export_drawing", path="drawings/mounting-plate.pdf"),
          _call("export_drawing", path="drawings/mounting-plate.svg")]),
    ("Made an A3 drawing with front, top, right and iso views, overall dimensions and the hole callouts, "
     "and exported it as drawings/mounting-plate.pdf and drawings/mounting-plate.svg.", []),
]


def install():
    """Add the demo to the scripted model's conversations (it matches the first user message)."""
    scripted_model.SCRIPTS["readme-demo"] = (PLATE_PROMPT[:40], STEPS)


def slow_streaming(first_delay=0.5, chunk_delay=0.03):
    """Stream the replies at a readable pace, as a model would, so the animation shows the steps."""
    chunks = scripted_model.sse_chunks

    def paced(text, calls, prompt_tokens):
        time.sleep(first_delay)
        for chunk in chunks(text, calls, prompt_tokens):
            time.sleep(chunk_delay)
            yield chunk

    scripted_model.sse_chunks = paced


ScriptedModelServer = scripted_model.ScriptedModelServer
