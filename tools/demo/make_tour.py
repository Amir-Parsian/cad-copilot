"""Make the narrated tour: a film of the real app, with a voice that says what is happening.

The tour has two recordings, both of the real app with a real FreeCAD and a scripted model:

1. the showcase (``record.js``, the same as ``make_demo.py``): a pillow block from one sentence, changed in
   place, checked for CNC milling and fixed by hand, drawn on A3, cut open and downloaded as STEP;
2. the tour's second half (``tour.js`` with ``tour_model.py``): a hand sketch becomes a bracket, the bracket is
   changed from the Properties panel, a STEP file is uploaded and gets countersunk holes on a picked face
   (found with search), Undo, Redo and the version history, and the model providers in Settings.

The narration (``NARRATION`` below) is spoken by macOS's ``say`` with the voice you choose; each line is tied
to a moment of a recording (a caption of record.js or a beat of tour.js). The film is timed to the voice:
a stretch plays at its natural pace (waiting and typing faster), slows a little or holds its last frame
while a line is still being spoken, and plays faster when the picture runs on after the line. The lines
are shown as subtitles too, and written as WebVTT and SRT files.

It writes to ``docs/demo/``: ``openfillet-tour.mp4`` (1920 x 1080, H.264 and AAC), ``openfillet-tour.vtt``,
``openfillet-tour.srt`` and ``openfillet-tour-poster.png``.

Needs: FreeCAD, Node.js with Playwright and its Chromium, Pillow, numpy, ``ffmpeg`` with libx264, and
macOS's ``say`` (install a Premium voice in System Settings > Accessibility > Spoken Content). Run from the
repository root:

    python3 tools/demo/make_tour.py --keep DIR           # record both halves, voice, compose (about 10 min)
    python3 tools/demo/make_tour.py --compose DIR        # voice and compose again from a kept recording
    python3 tools/demo/make_tour.py --rehearse           # the second half once, fast, no film
    python3 tools/demo/make_tour.py --voice "Zoe (Premium)" --compose DIR

Watch the whole film before using it.
"""

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, ROOT)
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(ROOT, "tools", "screenshots"))

import make_demo  # noqa: E402
import tour_model  # noqa: E402

OUT_DEFAULT = os.path.join(ROOT, "docs", "demo")
NODE_DEFAULT = shutil.which("node") or "node"


def log(text):
    print(text, flush=True)


def freecad_python(freecad):
    """FreeCAD's own Python, to make the STEP file the tour uploads."""
    from openfillet.desktop import freecad as discovery

    for engine in discovery.candidates(explicit=freecad):
        for attr in ("python", "program", "path"):
            p = getattr(engine, attr, None)
            if p and os.path.basename(str(p)).lower().startswith("python") and os.path.exists(str(p)):
                return str(p)
    for p in ("/Applications/FreeCAD.app/Contents/Resources/bin/python", shutil.which("freecadcmd") or ""):
        if p and os.path.exists(p):
            return p
    raise SystemExit("FreeCAD's Python was not found: pass --freecad-python")


def record_showcase(freecad, work, node):
    """The first half: record.js, as make_demo.py records it. Keeps work/showcase/raw."""
    folder = os.path.join(work, "showcase")
    os.makedirs(folder, exist_ok=True)
    log("recording the showcase (about 4 minutes)")
    return make_demo.record(freecad, folder, node)


def record_tour(freecad, work, node, fc_python, quick=False):
    """The second half: tour.js. Keeps work/tour/raw."""
    import make_screenshots
    import showcase_model as demo

    folder = os.path.join(work, "tour")
    raw, data = os.path.join(folder, "raw"), os.path.join(folder, "projects")
    for d in (raw, data):
        shutil.rmtree(d, ignore_errors=True)
        os.makedirs(d)
    assets = tour_model.make_assets(os.path.join(folder, "assets"), fc_python)
    script = os.path.join(folder, "script.json")
    with open(script, "w", encoding="utf-8") as fh:
        json.dump({"window": make_demo.WINDOW, "quick": quick,
                   "bracket": {"project": tour_model.BRACKET_PROJECT, "description": tour_model.BRACKET_DESCRIPTION,
                               "prompt": tour_model.BRACKET_PROMPT, "sketch": assets["sketch"],
                               "new_height": tour_model.NEW_HEIGHT},
                   "plate": {"project": tour_model.PLATE_PROJECT, "description": tour_model.PLATE_DESCRIPTION,
                             "prompt": tour_model.PLATE_PROMPT, "file": assets["plate"],
                             "thickness": tour_model.PLATE_T}}, fh)
    tour_model.install()
    if not quick:
        demo.paced_streaming()
    config = os.path.join(folder, "config.json")
    log("recording the tour's second half%s" % (" (rehearsal)" if quick else ""))
    with demo.ScriptedModelServer() as model:
        model.write_config(config, name=make_demo.PROFILE_NAME)
        engine, url = make_screenshots.start_engine(freecad, config, data, os.path.join(folder, "engine.log"))
        try:
            subprocess.run([node, os.path.join(HERE, "tour.js"), url, raw, script], check=True, timeout=1500)
        finally:
            engine.stop(timeout=15)
    with open(os.path.join(raw, "timeline.json"), encoding="utf-8") as fh:
        timeline = json.load(fh)
    check_tour(timeline)
    return timeline


def check_tour(timeline):
    seen = timeline.get("seen") or {}
    wrong = []

    def expect(key, *needles):
        text = str(seen.get(key, ""))
        for n in needles:
            if n not in text:
                wrong.append("%s: %r is missing from %r" % (key, n, text[-300:]))

    expect("bracket", "bracket is ready", "weighs")
    expect("upright", "Height")
    expect("taller", str(tour_model.NEW_HEIGHT))
    expect("files", tour_model.PLATE_FILE)
    expect("search", "Holes")
    expect("picked", "Face")
    expect("plate", "Done:", "countersunk to")
    expect("history", "Current")
    if wrong:
        raise SystemExit("The tour did not go as the film says:\n  " + "\n  ".join(wrong))
    log("checked: %s" % ", ".join(sorted(seen)))


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--freecad", help="FreeCAD program, installation folder or lib folder (default: as the app finds it)")
    ap.add_argument("--freecad-python", help="FreeCAD's Python, to make the STEP file (default: found)")
    ap.add_argument("--node", default=NODE_DEFAULT, help="Node.js (default: node on PATH)")
    ap.add_argument("--out", default=OUT_DEFAULT, help="where to write the film (default: docs/demo)")
    ap.add_argument("--keep", metavar="DIR", help="keep the recordings, voice and logs here")
    ap.add_argument("--compose", metavar="DIR", help="voice and compose again from the recordings kept in DIR")
    ap.add_argument("--only", choices=["showcase", "tour"], help="record only this half (into --keep)")
    ap.add_argument("--rehearse", action="store_true", help="run the second half once, fast, and check it; no film")
    ap.add_argument("--voice", help="the say voice (default: the first Premium or Enhanced English voice)")
    args = ap.parse_args(argv)

    if args.rehearse:
        work = args.keep or tempfile.mkdtemp(prefix="tour-rehearsal-")
        record_tour(args.freecad, work, args.node, args.freecad_python or freecad_python(args.freecad), quick=True)
        log("the rehearsal went through: %s" % work)
        return 0
    if args.compose:
        import tour_compose

        tour_compose.compose(args.compose, args.out, args.voice)
        return 0
    work = args.keep or tempfile.mkdtemp(prefix="tour-")
    if args.only != "tour":
        record_showcase(args.freecad, work, args.node)
    if args.only != "showcase":
        record_tour(args.freecad, work, args.node, args.freecad_python or freecad_python(args.freecad))
    if args.only:
        log("recorded into %s" % work)
        return 0
    import tour_compose

    tour_compose.compose(work, args.out, args.voice)
    if not args.keep:
        shutil.rmtree(work, ignore_errors=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
