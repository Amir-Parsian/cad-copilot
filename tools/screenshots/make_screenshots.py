"""Regenerate the README screenshots, the demo animation and the social preview in docs/images/.

Everything shown is the real app with a real FreeCAD; only the model is scripted. The script

1. starts the scripted demo model (``demo_model.py``: fixed tool calls over the OpenAI-compatible
   protocol, served on localhost; no API key, no network),
2. starts the app's engine exactly as the desktop app does (FreeCAD running ``cad-copilot serve
   --managed``, found by the desktop app's own FreeCAD discovery) with a fresh projects folder,
3. drives the app's page in Chromium with Playwright (``capture.js``): a new project, the two requests,
   edges and a face picked in the 3D view with the mouse, the ribbon's Fillet form, search,
4. renders the drawing PDF that FreeCAD made in that conversation (``pdftoppm``),
5. runs the FreeCAD add-on's chat panel in FreeCAD's own window under Xvfb (``addon_panel.py``),
6. writes small, palette-reduced PNGs and an animated WebP.

Needs: FreeCAD (0.21+; the GUI program and ``xvfb-run`` for the add-on shot), Node.js with Playwright's
Chromium (``npm i playwright && npx playwright install chromium``), Pillow for the image work
(``pip install pillow``), and ``pdftoppm`` (poppler-utils) for the drawing. Run from the repository root:

    python3 tools/screenshots/make_screenshots.py [--freecad PATH] [--keep DIR] [--skip-addon]

Look at the results before committing them. Run it again after UI changes so the README stays true.
"""

import argparse
import json
import os
import secrets
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, ROOT)
sys.path.insert(0, HERE)

import demo_model  # noqa: E402

OUT_DEFAULT = os.path.join(ROOT, "docs", "images")
PROFILE_NAME = "Scripted demo"
TAGLINE = ["Describe a part in plain language.", "The copilot builds it in FreeCAD:", "solids, holes, fillets, drawings,",
           "STEP. Each step can be undone."]


def log(text):
    print(text, flush=True)


# ---------------------------------------------------------------------- capture


def start_engine(freecad, config, data, logfile):
    from cad_copilot.desktop import freecad as discovery
    from cad_copilot.desktop.engine import free_port
    from cad_copilot.desktop.launcher import login_url, start_engine as start

    engines = discovery.candidates(explicit=freecad)
    if not engines:
        raise SystemExit(discovery.not_found_message(freecad))
    port, token = free_port(), secrets.token_urlsafe(24)
    proc, failures = start(engines, port, token, config, data, logfile, [])
    if proc is None:
        raise SystemExit("FreeCAD did not start as the engine:\n" + "\n".join("%s: %s" % (e.label, why)
                                                                          for e, why in failures))
    log("engine: %s (FreeCAD %s)" % (proc.engine.label, proc.info.get("freecad")))
    return proc, login_url(port, token)


def find_gui_freecad(freecad):
    """The FreeCAD GUI program for the add-on shot, or None."""
    names = []
    if freecad:
        if os.path.isdir(freecad):
            names += [os.path.join(freecad, "bin", n) for n in ("freecad", "FreeCAD")]
        else:
            folder = os.path.dirname(os.path.abspath(freecad))
            names += [os.path.join(folder, n) for n in ("freecad", "FreeCAD")]
            if "cmd" not in os.path.basename(freecad).lower() and "python" not in os.path.basename(freecad).lower():
                names.insert(0, freecad)
    names += [shutil.which(n) for n in ("freecad", "FreeCAD")]
    for n in names:
        if n and os.path.isfile(n) and os.access(n, os.X_OK):
            return n
    return None


def capture_addon(freecad, config, out):
    program = find_gui_freecad(freecad)
    xvfb = shutil.which("xvfb-run")
    if not program or not xvfb:
        log("skipping the add-on shot: %s not found" % ("xvfb-run" if program else "the FreeCAD GUI program"))
        return None
    env = dict(os.environ, CAD_COPILOT_ROOT=ROOT, CAD_COPILOT_CONFIG=config, SHOT_OUT=out,
               SHOT_PROMPT=demo_model.PLATE_PROMPT, QT_QPA_PLATFORM="xcb", QT_SCALE_FACTOR="2",
               LC_ALL=os.environ.get("LC_ALL") or "C.UTF-8")
    cmd = [xvfb, "-a", "-s", "-screen 0 3200x2000x24", program, os.path.join(HERE, "addon_panel.py")]
    log("add-on: " + " ".join(cmd[-2:]))
    res = subprocess.run(cmd, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=400)
    if res.returncode != 0 or not os.path.exists(out):
        log("the add-on shot failed:\n" + res.stdout.decode("utf-8", "replace")[-3000:])
        return None
    return out


def render_pdf(pdf, out_png):
    tool = shutil.which("pdftoppm")
    if not tool:
        log("skipping the drawing render: pdftoppm not found")
        return None
    stem = out_png[:-4]
    subprocess.run([tool, "-png", "-r", "110", "-singlefile", pdf, stem], check=True)
    return out_png


# ---------------------------------------------------------------------- images


def _pil():
    try:
        from PIL import Image, ImageDraw, ImageFont
    except ImportError:
        raise SystemExit("Pillow is needed for the image work: pip install pillow")
    return Image, ImageDraw, ImageFont


def save_png(img, path, colors=256):
    """A palette PNG: UI screenshots keep their look with 256 colours at a fraction of the size."""
    Image = _pil()[0]
    img = img.convert("RGB").quantize(colors=colors, method=Image.Quantize.MEDIANCUT, dither=Image.Dither.NONE)
    img.save(path, optimize=True)
    log("wrote %s (%dx%d, %d KB)" % (os.path.relpath(path, ROOT), img.width, img.height, os.path.getsize(path) // 1024))


def crop_css(img, box, scale, pad=0):
    x0 = max(0, int((box["x"] - pad) * scale))
    y0 = max(0, int((box["y"] - pad) * scale))
    x1 = min(img.width, int((box["x"] + box["width"] + pad) * scale))
    y1 = min(img.height, int((box["y"] + box["height"] + pad) * scale))
    return img.crop((x0, y0, x1, y1))


def union(*boxes):
    x0 = min(b["x"] for b in boxes)
    y0 = min(b["y"] for b in boxes)
    x1 = max(b["x"] + b["width"] for b in boxes)
    y1 = max(b["y"] + b["height"] for b in boxes)
    return {"x": x0, "y": y0, "width": x1 - x0, "height": y1 - y0}


def make_animation(raw, report, path, width=960):
    """An animated WebP of the first request: typing, the tool calls streaming in, the model appearing."""
    Image = _pil()[0]
    box = report["boxes"]["animation"]
    frames, durations = [], []
    previous = None
    for f in report["frames"]:
        img = Image.open(os.path.join(raw, "frames", f["file"])).convert("RGB")
        img = crop_css(img, box, 1.0)
        img = img.resize((width, round(img.height * width / img.width)), Image.LANCZOS)
        if previous is not None and img.tobytes() == previous.tobytes():
            durations[-1] += 250
            continue
        frames.append(img)
        durations.append(f["hold"] or 250)
        previous = img
    durations[-1] = max(durations[-1], 3500)
    frames[0].save(path, save_all=True, append_images=frames[1:], duration=durations, loop=0,
                   quality=72, method=6, minimize_size=True)
    log("wrote %s (%d frames, %d KB)" % (os.path.relpath(path, ROOT), len(frames), os.path.getsize(path) // 1024))


def make_social(hero, region, path):
    """GitHub's social preview: 1280x640, the name and tagline beside the chat and 3D view of the hero shot."""
    Image, ImageDraw, ImageFont = _pil()
    W, H = 1280, 640
    canvas = Image.new("RGB", (W, H), (245, 247, 250))

    def font(names, size):
        for n in names:
            for folder in ("/usr/share/fonts/opentype/inter", "/usr/share/fonts/truetype/dejavu",
                           "/Library/Fonts", "C:\\Windows\\Fonts"):
                try:
                    return ImageFont.truetype(os.path.join(folder, n), size)
                except OSError:
                    pass
        return ImageFont.load_default(size)

    crop = crop_css(hero.convert("RGB"), region, 2.0)
    height = H - 64
    crop = crop.resize((round(crop.width * height / crop.height), height), Image.LANCZOS)
    x, y = W - crop.width - 32, 32
    canvas.paste(Image.new("RGB", (crop.width + 2, crop.height + 2), (203, 213, 225)), (x - 1, y - 1))
    canvas.paste(crop, (x, y))
    d = ImageDraw.Draw(canvas)
    title = font(["Inter-Bold.otf", "DejaVuSans-Bold.ttf", "Arial Bold.ttf", "arialbd.ttf"], 52)
    body = font(["Inter-Regular.otf", "DejaVuSans.ttf", "Arial.ttf", "arial.ttf"], 25)
    small = font(["Inter-Medium.otf", "DejaVuSans.ttf", "Arial.ttf", "arial.ttf"], 19)
    left = 44
    d.text((left, 176), "CAD Copilot", font=title, fill=(17, 24, 39))
    for i, line in enumerate(TAGLINE):
        d.text((left, 258 + i * 36), line, font=body, fill=(55, 65, 81))
    d.text((left, 430), "Open source · your choice of model", font=small, fill=(37, 99, 235))
    save_png(canvas, path)


def build(raw, out, addon_png, drawing_png):
    Image = _pil()[0]
    report = json.load(open(os.path.join(raw, "capture.json"), encoding="utf-8"))
    scale = 2.0  # deviceScaleFactor of the captures
    os.makedirs(out, exist_ok=True)
    b = report["boxes"]
    hero = Image.open(os.path.join(raw, "hero.png"))
    save_png(hero, os.path.join(out, "hero.png"))
    fillet = Image.open(os.path.join(raw, "ribbon-fillet.png"))
    region = union(b["ribbon"], b["popover"], b["viewer"])
    region["height"] = b["popover"]["y"] + b["popover"]["height"] + 300 - region["y"]
    save_png(crop_css(fillet, region, scale), os.path.join(out, "ribbon.png"))
    props = Image.open(os.path.join(raw, "properties.png"))
    save_png(crop_css(props, union(b["sidebar"], b["viewer"]), scale), os.path.join(out, "properties.png"))
    search = Image.open(os.path.join(raw, "search.png"))
    save_png(crop_css(search, b["search"], scale, pad=12), os.path.join(out, "search.png"))
    make_animation(raw, report, os.path.join(out, "demo.webp"))
    if drawing_png:
        save_png(Image.open(drawing_png), os.path.join(out, "drawing.png"), colors=16)
    if addon_png:
        save_png(Image.open(addon_png), os.path.join(out, "freecad-addon.png"))
    social = union(b["chat"], b["viewer"])
    social["y"] = 0  # with the project's title and the ribbon
    social["height"] = b["viewer"]["y"] + b["viewer"]["height"] - 60
    make_social(hero, social, os.path.join(out, "social-preview.png"))


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--freecad", help="FreeCAD program, installation folder or lib folder (default: as the app finds it)")
    ap.add_argument("--out", default=OUT_DEFAULT, help="where to write the images (default: docs/images)")
    ap.add_argument("--keep", metavar="DIR", help="keep the raw captures, the project and the logs here")
    ap.add_argument("--skip-addon", action="store_true", help="no FreeCAD add-on shot (needs the GUI and xvfb-run)")
    ap.add_argument("--node", default=shutil.which("node") or "node", help="Node.js (default: node on PATH)")
    args = ap.parse_args(argv)

    work = args.keep or tempfile.mkdtemp(prefix="cad-copilot-shots-")
    raw, data = os.path.join(work, "raw"), os.path.join(work, "projects")
    for d in (raw, data):
        shutil.rmtree(d, ignore_errors=True)
        os.makedirs(d)
    config = os.path.join(work, "config.json")
    demo_model.install()
    demo_model.slow_streaming()
    with demo_model.ScriptedModelServer() as model:
        model.write_config(config, name=PROFILE_NAME)
        engine, url = start_engine(args.freecad, config, data, os.path.join(work, "engine.log"))
        try:
            subprocess.run([args.node, os.path.join(HERE, "capture.js"), url, raw, demo_model.PLATE_PROMPT,
                            demo_model.DRAWING_PROMPT], check=True, timeout=900)
        finally:
            engine.stop(timeout=15)
        pdfs = [os.path.join(dp, f) for dp, _dn, fs in os.walk(data) for f in fs if f == "mounting-plate.pdf"]
        drawing = render_pdf(pdfs[0], os.path.join(raw, "drawing.png")) if pdfs else None
        addon = None if args.skip_addon else capture_addon(args.freecad, config, os.path.join(raw, "addon.png"))
    report = json.load(open(os.path.join(raw, "capture.json"), encoding="utf-8"))
    log("picked %s; the face's properties start: %s" % (report["selection"].split("\n")[0],
                                                       " ".join(report["properties"].split("\n")[:8])))
    build(raw, args.out, addon, drawing)
    if not args.keep:
        shutil.rmtree(work, ignore_errors=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
