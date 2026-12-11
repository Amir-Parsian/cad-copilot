"""Template cards for the welcome screen and for empty projects.

Each template is a typical first request: choosing one makes a project with the template's name and puts
its starter request in the message box, for the user to adjust and send (nothing is sent by itself).
Templates that start from the user's own file (a STEP model, a DXF outline) say which kind, and can start
with a sample file that ships with CAD Copilot (``resources/samples``) instead. A template can point to a
recorded demo (``resources/demos``) that shows the same kind of request being worked through.

Like the search's feature catalog (:mod:`.features`), each template names the tools its request needs: one
whose tools are not offered here is left out, and one whose tools are turned off in Settings says so.
"""

from __future__ import annotations

from typing import Any, Dict, Iterable, List, NamedTuple, Tuple


class Template(NamedTuple):
    id: str
    title: str
    summary: str
    icon: str  # a name the page draws (welcome.js)
    tools: Tuple[str, ...]  # tools the request needs
    prompt: str
    upload: str = ""  # "" or the kind of file the user adds first: "step" or "dxf"
    sample: str = ""  # a file in resources/samples to start with instead
    demo: str = ""  # a demo that shows this kind of request


def _t(id: str, title: str, summary: str, icon: str, tools: str, prompt: str, upload: str = "", sample: str = "",
       demo: str = "") -> Template:
    return Template(id, title, summary, icon, tuple(tools.split()), prompt, upload, sample, demo)


TEMPLATES: Tuple[Template, ...] = (
    _t("enclosure", "Electronics enclosure",
       "A box with walls, an open top, rounded corners and screw holes in the floor.", "enclosure",
       "create_primitive fillet shell hole",
       "Make an 80 × 60 × 30 mm electronics enclosure with 2 mm walls, open at the top, 3 mm fillets on the "
       "outside vertical edges and four M3 countersunk mounting holes in the floor, 6 mm from the corners.",
       demo="enclosure"),
    _t("bracket", "Mounting bracket",
       "An L-bracket with holes in both legs, ready to bolt to a wall.", "bracket",
       "create_primitive boolean fillet hole",
       "Make an L-shaped mounting bracket: 50 mm legs, 40 mm wide, 5 mm thick, a 4 mm fillet in the inside "
       "corner and two M5 clearance holes in each leg."),
    _t("flange", "Flange with bolt circle",
       "A round flange with a centre bore and bolt holes on a pitch circle.", "flange",
       "create_primitive boolean hole",
       "Make a flange 120 mm in diameter and 12 mm thick with a 40 mm centre bore and six M10 clearance holes "
       "on a 90 mm bolt circle.",
       demo="flange"),
    _t("shaft", "Shaft",
       "A stepped, turned shaft from a revolved profile, with chamfered ends.", "shaft",
       "create_sketch revolve chamfer",
       "Make a stepped shaft by revolving a profile: 20 mm diameter for 40 mm, 25 mm for 60 mm, then 20 mm for "
       "30 mm, with 1 mm chamfers on both ends."),
    _t("laser-plate", "Laser-cut plate from DXF",
       "Turn a DXF outline into a plate, then export the cutting file.", "laser",
       "import_file extrude export_2d",
       "Pad the imported DXF outline 3 mm into a plate, then export the top face as DXF for laser cutting.",
       upload="dxf", sample="plate.dxf"),
    _t("drawing", "Engineering drawing of a part",
       "A dimensioned drawing with standard views and a title block, as PDF and SVG.", "drawing",
       "create_drawing add_dimensions export_drawing",
       "Make an A4 drawing of the part with front, top, right and iso views, the overall dimensions and hole "
       "callouts, and export it as PDF and SVG.",
       upload="step", sample="l-bracket.step", demo="enclosure"),
    _t("edit-step", "Modify an uploaded STEP",
       "Change a part you already have: round edges, add holes, resize.", "step",
       "import_file get_topology fillet hole",
       "Round the inside corner of the bracket with a 5 mm fillet and add two M5 clearance holes in each leg.",
       upload="step", sample="l-bracket.step", demo="edit-step"),
)


def templates_public(available: Iterable[str], disabled: Iterable[str] = ()) -> List[Dict[str, Any]]:
    """The templates as the page sees them (see :func:`.features.features_public` for the arguments)."""
    have = set(available)
    off = set(disabled)
    out = []
    for t in TEMPLATES:
        if not set(t.tools) <= have:
            continue
        out.append({
            "id": t.id, "title": t.title, "summary": t.summary, "icon": t.icon, "prompt": t.prompt,
            "upload": t.upload, "sample": t.sample, "demo": t.demo,
            "enabled": not (set(t.tools) & off), "off": [n for n in t.tools if n in off],
        })
    return out


def find_template(template_id: str) -> Template:
    for t in TEMPLATES:
        if t.id == template_id:
            return t
    raise KeyError(template_id)
