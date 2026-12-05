"""A scripted stand-in for a model that drives the demo video's conversation.

An OpenAI-compatible Chat Completions server on localhost, like ``tests/scripted_model.py``, but for the
six requests of the demo. Each step streams some text and real tool calls at a human pace; steps that
depend on earlier results (face names, face centres, mass) read the previous tool results, as a model
would. The CAD work itself is real: the desktop app runs every call on FreeCAD.

    python demo/demo_model.py --port 8799 --config /tmp/demo-config.json

It is not a model: it only knows the demo's requests (see TURNS).
"""

import argparse
import json
import os
import re
import sys
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

MODEL = "scripted-demo"
W, D, H, T = 90, 60, 35, 2.5  # enclosure size and wall thickness (mm)
STANDOFFS = [(12, 12), (W - 12, 12), (12, D - 12), (W - 12, D - 12)]
TOP = T + 8  # standoff top (mm)

THINK = float(os.environ.get("DEMO_THINK", "0.9"))  # seconds before a step starts streaming
CHARS_PER_SECOND = float(os.environ.get("DEMO_CPS", "140"))


def call(name, **args):
    return (name, args)


def data(result):
    try:
        return json.loads(result)
    except (TypeError, ValueError):
        return {}


def first_face(result):
    return data(result)["elements"][0]


def edge_names(result):
    return [e["name"] for e in data(result)["elements"]]


def topology_near(x, y):
    return call("get_topology", object="Enclosure", kind="faces", aligned="+z", type_filter="Plane",
                near=[x, y, TOP], limit=1)


def tap(result, i):
    face = first_face(result)
    return call("hole", object="Enclosure", face=face["name"], positions=[face["center"]], size="M2.5",
                kind="tapped", depth=6, label="Standoff hole %d" % (i + 1))


def fmt(v):
    """2.05 -> '2.05', 17.5 -> '17.5', 45.0 -> '45'."""
    return ("%.2f" % v).rstrip("0").rstrip(".")


# ---------------------------------------------------------------------------------------------- turns
def enclosure_done(r):
    vol = data(r[0]).get("volume", 0) / 1000.0
    return ("Done. The enclosure is **90 × 60 × 35 mm** with **2.5 mm walls**, open at the top, and the four "
            "vertical corners have **5 mm fillets**. The geometry check passes: one closed, valid solid "
            "(%.1f cm³ of material)." % vol, [])


def standoffs_done(r):
    h = data(r[0])
    thread = (h.get("thread") or {}).get("designation", "M2.5")
    drill = h.get("drill_diameter", 2.05)
    std = h.get("drill_standard", "ISO 2306 tap drill").replace(" tap drill", "")
    return ("Added four **Ø7 × 8 mm standoffs**, each with an **%s tapped hole**, 6 mm deep: a Ø%s mm tap drill "
            "(%s) and a cosmetic thread. The body is still one valid solid." % (thread, fmt(drill), std), [])


def selected_face(r):
    m = re.search(r"Face\d+", r[0])
    face = m.group(0) if m else "Face6"
    return ("", [call("measure", a="Enclosure:" + face)])


def gland_hole(r):
    f = data(r[0])
    c = f.get("center", [W / 2, 0, H / 2])
    face = f.get("name", "Face6")
    return ("That is the front wall, centred at (%s, %s, %s). Drilling a Ø12 mm hole through the %s mm wall there."
            % (fmt(c[0]), fmt(c[1]), fmt(c[2]), fmt(T)),
            [call("hole", object="Enclosure", face=face, positions=[c], size="custom", diameter=12, depth=T,
                  label="Cable gland hole"),
             call("set_view", view="iso")])


def mass_done(r):
    m = data(r[0])
    cx, cy, cz = m.get("center_of_mass_mm", [0, 0, 0])
    p = m.get("principal_moments_kg_mm2", [0, 0, 0])
    where = "centred along X and low, because of the floor and the standoffs"
    if cy > D / 2 + 0.05:
        where += "; slightly toward the back, because the cable-gland hole removed material at the front"
    return ("In **ABS** (%s kg/m³) the enclosure weighs **%.1f g** (%.1f cm³ of material).\n\n"
            "- Centre of mass: **(%.1f, %.1f, %.1f) mm**, %s.\n"
            "- Principal moments of inertia: %.1f, %.1f and %.1f kg·mm².\n\n"
            "That is for a solid part; a 3D print with infill weighs less."
            % ("{:,}".format(int(m.get("density_kg_m3", 1040))), m.get("mass_g", 0), m.get("volume_cm3", 0),
               cx, cy, cz, where, p[0], p[1], p[2]), [])


def drawing_done(r):
    return ("The drawing is ready: **A3 landscape, 1:1, first-angle projection**, with front, top, right and "
            "isometric views, overall dimensions, hole callouts and positions, and a filled-in title block.\n\n"
            "- `drawings/enclosure.pdf`\n"
            "- `drawings/enclosure.svg`: click 👁 in the file list to preview it", [])


def exports_done(r):
    dxf = data(r[0])
    closed = (dxf.get("contours") or {}).get("closed", 2)
    return ("Exported to the project folder:\n\n"
            "- `exports/enclosure.step`: the solid, for machining\n"
            "- `exports/enclosure.stl`: a mesh, for 3D printing\n"
            "- `exports/gasket.dxf`: the top rim as %d closed contours in millimetres, on layer CUT, "
            "ready for the laser cutter" % closed, [])


# (phrase in the user's message, steps). A step is (text, [calls]) or a function of the previous
# step's tool results returning that.
TURNS = [
    ("Make an enclosure", [
        ("I'll model it as a PartDesign body: a box, then round the four vertical corners and shell it "
         "from the top face.",
         [call("create_body", label="Enclosure"),
          call("create_primitive", kind="box", length=W, width=D, height=H, body="Enclosure", label="Box")]),
        ("", [call("get_topology", object="Enclosure", kind="edges", aligned="z")]),
        lambda r: ("", [call("fillet", object="Enclosure", edges=edge_names(r[0]), radius=5, label="Corner fillets")]),
        ("", [call("get_topology", object="Enclosure", kind="faces", at="max_z")]),
        lambda r: ("", [call("shell", object="Enclosure", faces=[first_face(r[0])["name"]], thickness=T, label="Shell")]),
        ("Let me check the result.", [call("check_geometry", object="Enclosure"), call("capture_view", view="iso")]),
        enclosure_done,
    ]),
    ("PCB standoffs", [
        ("I'll stand them on the floor (z = 2.5 mm) and then tap each one. Face names change after every "
         "feature, so I'll look up each top face right before drilling it.",
         [call("create_primitive", kind="cylinder", radius=3.5, height=8, position=[x, y, T], body="Enclosure",
               label="Standoff %d" % (i + 1)) for i, (x, y) in enumerate(STANDOFFS)]),
        ("", [topology_near(*STANDOFFS[0])]),
        lambda r: ("", [tap(r[0], 0), topology_near(*STANDOFFS[1])]),
        lambda r: ("", [tap(r[1], 1), topology_near(*STANDOFFS[2])]),
        lambda r: ("", [tap(r[1], 2), topology_near(*STANDOFFS[3])]),
        lambda r: ("", [tap(r[1], 3), call("check_geometry", object="Enclosure")]),
        standoffs_done,
    ]),
    ("cable gland", [
        ("", [call("get_selection")]),
        selected_face,
        gland_hole,
        ("Done: a Ø12 mm hole through the front wall, centred on the face you picked.", []),
    ]),
    ("in ABS", [
        ("", [call("set_material", objects=["Enclosure"], material="ABS")]),
        ("", [call("mass_properties", objects=["Enclosure"])]),
        mass_done,
    ]),
    ("A3 drawing", [
        ("", [call("create_drawing", objects=["Enclosure"], sheet="A3", views=["front", "top", "right", "iso"],
                   title_block={"title": "Sensor enclosure", "drawing_number": "SE-001", "material": "ABS",
                                "author": "CAD Copilot"},
                   label="Enclosure drawing")]),
        ("", [call("add_dimensions")]),
        ("", [call("export_drawing", path="drawings/enclosure.pdf"),
              call("export_drawing", path="drawings/enclosure.svg")]),
        drawing_done,
    ]),
    ("Export a STEP", [
        ("", [call("export_file", path="exports/enclosure.step", objects=["Enclosure"]),
              call("export_file", path="exports/enclosure.stl", objects=["Enclosure"]),
              call("get_topology", object="Enclosure", kind="faces", at="max_z")]),
        lambda r: ("", [call("export_2d", path="exports/gasket.dxf",
                             source="Enclosure:" + first_face(r[2])["name"])]),
        exports_done,
    ]),
]


def _text(content):
    if isinstance(content, str):
        return content
    return "".join(p.get("text", "") for p in content or [] if isinstance(p, dict))


def respond(body):
    """(text, tool calls) for a Chat Completions request body."""
    messages = body.get("messages") or []
    # The request is the latest user message with a known phrase: screenshots from capture_view come
    # back as user messages of their own.
    last_user, steps = -1, None
    for i, m in enumerate(messages):
        if m.get("role") == "user":
            text = _text(m.get("content"))
            found = next((s for phrase, s in TURNS if phrase in text), None)
            if found is not None:
                last_user, steps = i, found
    if steps is None:
        return "This demo model only knows the demo's requests.", []
    index = sum(1 for m in messages[last_user:] if m.get("role") == "assistant")
    if index >= len(steps):
        return "Done.", []
    # the previous step's tool results: the tool messages after the last assistant message (a
    # screenshot from capture_view follows them as a user message of its own)
    last_assistant = max((i for i, m in enumerate(messages) if m.get("role") == "assistant"), default=-1)
    results = [_text(m.get("content")) for m in messages[max(last_assistant, last_user) + 1:]
               if m.get("role") == "tool"]
    step = steps[index]
    return step(results) if callable(step) else step


def chunk(delta=None, finish=None):
    return {"model": MODEL, "choices": [{"index": 0, "delta": delta or {}, "finish_reason": finish}]}


_last_prompt = [0]


def estimate_tokens(raw):
    """Prompt tokens as a provider would count them (about 4 characters a token, 1.5k an image) and
    how many of them a provider with prompt caching would have cached (the previous request)."""
    images = len(re.findall(rb"data:image/[a-z]+;base64,", raw))
    text = re.sub(rb"data:image/[a-z]+;base64,[A-Za-z0-9+/=]+", b"", raw)
    prompt = len(text) // 4 + 1500 * images
    cached = _last_prompt[0] if _last_prompt[0] <= prompt else 0
    _last_prompt[0] = prompt
    return prompt, cached


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def send(self, obj):
        self.wfile.write(("data: %s\n\n" % (obj if isinstance(obj, str) else json.dumps(obj))).encode())
        self.wfile.flush()

    def do_GET(self):  # GET /v1/models, for "Fetch models" and "Test connection"
        body = json.dumps({"object": "list", "data": [{"id": MODEL, "object": "model"}]}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length) or b"{}"
        body = json.loads(raw)
        prompt, cached = estimate_tokens(raw)
        try:
            text, calls = respond(body)
        except Exception as exc:  # a broken step must show up, not hang the app
            text, calls = "Demo script error: %s" % exc, []
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        time.sleep(THINK)
        self.send(chunk({"role": "assistant"}))
        for piece in re.findall(r".{1,5}", text, re.S):
            self.send(chunk({"content": piece}))
            time.sleep(len(piece) / CHARS_PER_SECOND)
        for i, (name, args) in enumerate(calls):
            self.send(chunk({"tool_calls": [{"index": i, "id": "call_%d_%d" % (length, i), "type": "function",
                                             "function": {"name": name, "arguments": json.dumps(args)}}]}))
            time.sleep(0.25)
        self.send(chunk(finish="tool_calls" if calls else "stop"))
        out = max(1, (len(text) + len(json.dumps(calls))) // 4)
        self.send({"model": MODEL, "choices": [], "usage": {"prompt_tokens": prompt, "completion_tokens": out,
                                                             "prompt_tokens_details": {"cached_tokens": cached}}})
        self.send("[DONE]")


def write_config(path, base_url):
    """Settings with the demo profile first and the app's default providers after it."""
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    from cad_copilot.config import Profile, Settings

    s = Settings.default()
    demo = Profile(id="demo", name="Demo model", kind="openai", model=MODEL, base_url=base_url, preset="custom",
                   max_tokens=4000, options={"max_tokens_param": "max_tokens"})
    s.profiles.insert(0, demo)
    s.active_profile = demo.id
    s.auto_approve_python = False
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(s.to_dict(), fh, indent=1)


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--port", type=int, default=8799)
    ap.add_argument("--config", help="write an app settings file that uses this server")
    args = ap.parse_args()
    httpd = ThreadingHTTPServer(("127.0.0.1", args.port), Handler)
    if args.config:
        write_config(args.config, "http://127.0.0.1:%d/v1" % args.port)
    print("demo model on http://127.0.0.1:%d/v1" % args.port, flush=True)
    httpd.serve_forever()


if __name__ == "__main__":
    main()
