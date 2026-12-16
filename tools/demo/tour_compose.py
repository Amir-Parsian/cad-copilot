"""Voice and compose the narrated tour from the two recordings make_tour.py keeps.

Each narration line is tied to a moment of a recording: a caption of record.js (by its number) or a beat of
tour.js (by its name). A line's stretch of film runs from its moment to the next one. The film is timed to the
voice: a stretch plays at its natural pace (the recordings' waiting and typing already faster), slows by up to
a third and then holds its last frame while the line is still being spoken, or plays up to 1.6 times faster
when the picture runs on long after the line. The lines are the subtitles too.

Spoken text can differ from the subtitle (numbers and names a speech synthesizer reads badly): a line is
``(subtitle, spoken)`` or just one string for both.
"""

import bisect
import json
import os
import re
import shutil
import subprocess
import tempfile
import wave

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))

import make_demo  # noqa: E402  (the pointer, the clicks, the clock that plays waiting faster, the fonts)

FPS = 30
CANVAS = (1920, 1080)
RECORDED = make_demo.WINDOW  # the window as recorded: 1376 x 776 CSS pixels
SCALE = 1600 / RECORDED["width"]  # drawn 1600 pixels wide, to leave room for two lines of subtitles
WINDOW_AT = (160, 16)
RADIUS = 14
SUB_TOP = 16 + round(RECORDED["height"] * SCALE) + 22
INK, MUTED, ACCENT = make_demo.INK, make_demo.MUTED, make_demo.ACCENT
LEAD, TAIL = 0.3, 0.45  # seconds of picture before a line starts and after it ends
MAX_SLOW, MAX_FAST = 1.33, 1.6
SAMPLE_RATE = 48000
URL = "github.com/Amir-Parsian/openfillet"
DISCLOSURE = "Recorded in the real app with a real FreeCAD. The model's replies are a scripted replay."

INTRO = ("OpenFillet: say what the part should be, and it builds real, editable CAD in FreeCAD, with the AI "
         "model you choose. Everything here is the real app and a real FreeCAD; only the model's replies are a "
         "scripted replay, so the film can be made again. Here is a tour.",
         "OpenFillet. Say what the part should be, and it builds real, editable CAD in FreeCAD, with the A.I. "
         "model you choose. Everything here is the real app and a real FreeCAD. Only the model's replies are a "
         "scripted replay, so the film can be made again. Here is a tour.")

# the showcase: record.js's twelve captions, in order
SHOWCASE = [
    ("chapter:From one sentence to a part",
     "It is a desktop app. FreeCAD does the CAD work in the background, unseen. Start a project."),
    ("Describe the part the way you would tell a colleague: a pillow block for a 6204 bearing, the base, the "
     "bolt holes, the shaft height and the material.",
     "Describe the part the way you would tell a colleague: a pillow block for a sixty-two oh four bearing, the "
     "base, the bolt holes, the shaft height, and the material."),
    ("The copilot works through FreeCAD's tools one step at a time: the base, its fillets, M10 clearance holes "
     "from the ISO table, the housing and the bores. Every step is real geometry and its own undo step. Then it "
     "checks the solid and weighs it: 2.1 kg of grey cast iron.",
     "The copilot works through FreeCAD's tools, one step at a time: the base, its fillets, M ten clearance "
     "holes from the I.S.O. table, the housing, and the bores. Every step is real geometry, and its own undo "
     "step. Then it checks the solid and weighs it: two point one kilograms of grey cast iron."),
    ("Change your mind: the shaft is 30 mm now. The model is parametric, so the seat, the bore and the housing "
     "are changed in place. Nothing is rebuilt.",
     "Change your mind: the shaft is thirty millimetres now. The model is parametric, so the seat, the bore, "
     "and the housing are changed in place. Nothing is rebuilt."),
    ("chapter:Check it, fix it by hand",
     "Now check it for three-axis CNC milling, from the ribbon. The check runs on your computer: no model "
     "call, no tokens."),
    "It finds two sharp inside corners that an end mill can't cut, and shows them in orange on the part.",
    ("You don't have to ask for everything. Pick the two edges in the 3D view, turning the part to reach the "
     "hidden one, and fillet them from the ribbon.",
     "You don't have to ask for everything. Pick the two edges in the 3D view, turning the part to reach the "
     "hidden one, and fillet them from the ribbon."),
    "Run the check again: ready to mill.",
    ("chapter:Drawings and STEP", "Ask for an engineering drawing."),
    ("An A3 sheet: four views, a section through the bore, dimensions, the hole callout and a filled-in title "
     "block, exported as PDF and SVG.",
     "An A three sheet: four views, a section through the bore, dimensions, the hole callout, and a filled-in "
     "title block, exported as P.D.F. and S.V.G."),
    "And it is real CAD: cut it open with a section plane, and turn it around.",
    ("Download it as STEP, for any other CAD program.", "Download it as STEP, for any other CAD program."),
]

# the tour's second half: tour.js's beats, by name
TOUR = {
    "sketch": ("chapter:From a sketch",
               "There is more than one way to start. Here, a hand sketch, attached to the message with the "
               "paperclip. You can also paste a photo or drop in a PDF drawing."),
    "sketch-prompt": "Ask for the bracket in the sketch.",
    "sketch-build": ("The copilot reads the dimensions from the sketch, and asks when one is missing instead of "
                     "guessing. Then it builds the two legs, the inside radius and the M5 clearance holes.",
                     "The copilot reads the dimensions from the sketch, and asks when one is missing, instead of "
                     "guessing. Then it builds the two legs, the inside radius, and the M five clearance holes."),
    "sketch-done": "The bracket is ready, in aluminium.",
    "properties": ("chapter:Edit anything",
                   "Every feature stays editable. Pick the upright in the design tree, and its properties show "
                   "below."),
    "properties-edit": ("Click the height, type 100, and press Enter. FreeCAD rebuilds everything that depends "
                        "on it.",
                        "Click the height, type a hundred, and press Enter. FreeCAD rebuilds everything that "
                        "depends on it."),
    "step": ("chapter:Your own files",
             "Bring your own files too: STEP, IGES, STL, DXF and more. Here, a motor plate as a STEP file.",
             "Bring your own files, too: STEP, eye-jess, S.T.L., D.X.F., and more. Here, a motor plate as a STEP "
             "file."),
    "search": ("Not sure what to ask? Press Ctrl+K (Cmd+K on a Mac) and search. 'Countersunk' finds the hole "
               "features and puts a starter request in the message box.",
               "Not sure what to ask? Press control K, or command K on a Mac, and search. Countersunk finds the "
               "hole features, and puts a starter request in the message box."),
    "pick-face": "Click the top face in the 3D view, so the copilot knows exactly which face you mean.",
    "holes-prompt": ("Then say what you need: four M3 countersunk holes on the 31 mm square of a NEMA 17 motor.",
                     "Then say what you need: four M three countersunk holes, on the thirty-one millimetre square "
                     "of a nema seventeen motor."),
    "holes-done": ("Hole sizes come from ISO tables, and each hole keeps its intent for drawings and bills of "
                   "materials. The file you uploaded stays as it was.",
                   "Hole sizes come from I.S.O. tables, and each hole keeps its intent, for drawings and bills of "
                   "materials. The file you uploaded stays as it was."),
    "undo": ("chapter:Undo, redo, history", "Every request and every command is a version. Undo steps back,"),
    "redo": "redo steps forward,",
    "history-list": "and the history keeps every version, with a picture, to restore or download.",
    "models": ("chapter:Your model", "And the model is your choice."),
    "models-add": ("Anthropic's Claude, OpenAI, Google Gemini, OpenRouter, Groq, DeepSeek, Mistral, or a local "
                   "model through Ollama or LM Studio, with no API key at all.",
                   "Anthropic's Claude, OpenAI, Google Gemini, OpenRouter, Groq, DeepSeek, Mistral, or a local "
                   "model through Oh-llama or L.M. Studio, with no A.P.I. key at all."),
    "end": None,
}

OUTRO = ("OpenFillet is open source. It is a desktop app, a FreeCAD add-on, an MCP server and a command-line "
         "tool. Find it on GitHub.",
         "OpenFillet is open source. It is a desktop app, a FreeCAD add-on, an M.C.P. server, and a command line "
         "tool. Find it on GitHub.")


def log(text):
    print(text, flush=True)


def _pil():
    return make_demo._pil()


# ---------------------------------------------------------------------- the voice


def installed_voices():
    out = subprocess.run(["say", "-v", "?"], stdout=subprocess.PIPE, universal_newlines=True).stdout
    voices = []
    for line in out.splitlines():
        m = re.match(r"^(.+?)\s{2,}([a-z]{2}_[A-Z]{2})\s", line)
        if m:
            voices.append((m.group(1).strip(), m.group(2)))
    return voices


def pick_voice(wanted=None):
    voices = installed_voices()
    names = [v for v, _lang in voices]
    if wanted:
        if wanted not in names:
            raise SystemExit("the voice %r is not installed; these are: %s" % (wanted, ", ".join(names)))
        return wanted
    english = [(v, lang) for v, lang in voices if lang.startswith("en_")]
    for tier in ("Premium", "Enhanced"):
        for pref in ("Ava", "Zoe", "Evan", "Nathan", "Jamie", "Serena", "Allison", "Tom", "Susan"):
            for v, _lang in english:
                if v.startswith(pref) and tier in v:
                    return v
        for v, _lang in english:
            if tier in v:
                return v
    log("No Premium or Enhanced English voice is installed: using Samantha for a draft. Install one in System "
        "Settings > Accessibility > Spoken Content > System voice > Manage Voices, then compose again.")
    return "Samantha"


def speak(text, voice, path, rate):
    """One line as a 48 kHz mono WAV. Returns its length in seconds."""
    aiff = path[:-4] + ".aiff"
    subprocess.run(["say", "-v", voice, "-r", str(rate), "-o", aiff, text], check=True)
    subprocess.run([shutil.which("ffmpeg") or "ffmpeg", "-y", "-loglevel", "error", "-i", aiff, "-ac", "1", "-ar",
                    str(SAMPLE_RATE), "-af", "silenceremove=start_periods=1:start_threshold=-50dB,areverse,"
                    "silenceremove=start_periods=1:start_threshold=-50dB,areverse", path], check=True)
    os.remove(aiff)
    with wave.open(path) as w:
        return w.getnframes() / float(w.getframerate())


def read_wav(path):
    import numpy as np

    with wave.open(path) as w:
        data = np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16).astype(np.float32) / 32768.0
    return data


# ---------------------------------------------------------------------- the plan


def split(line):
    """(chapter or None, subtitle, spoken) from a NARRATION entry."""
    if line is None:
        return None, "", ""
    if isinstance(line, str):
        return None, line, line
    chapter = None
    if line[0].startswith("chapter:"):
        chapter, line = line[0][len("chapter:"):], line[1:]
    if len(line) == 1:
        return chapter, line[0], line[0]
    return chapter, line[0], line[1]


class Take:
    """One recording: its frames, its clock (waiting plays faster) and its moments."""

    def __init__(self, raw, moments):
        with open(os.path.join(raw, "timeline.json"), encoding="utf-8") as fh:
            self.timeline = json.load(fh)
        self.raw = raw
        self.clock = make_demo.Clock(self.timeline)
        self.shots = self.timeline["frames"]
        self.shot_times = [f["t"] for f in self.shots]
        self.track = self.timeline["mouse"]
        self.track_times = [m["t"] for m in self.track]
        self.clicks = sorted(c["t"] for c in self.timeline["clicks"])
        self.click_at = {c["t"]: (c["x"], c["y"]) for c in self.timeline["clicks"]}
        self.moments = moments  # [(recording time, line)]


def showcase_take(raw):
    with open(os.path.join(raw, "timeline.json"), encoding="utf-8") as fh:
        caps = json.load(fh)["captions"]
    if len(caps) != len(SHOWCASE):
        raise SystemExit("record.js gave %d captions, the narration has %d lines" % (len(caps), len(SHOWCASE)))
    return Take(raw, [(c["t"], line) for c, line in zip(caps, SHOWCASE)])


def tour_take(raw):
    with open(os.path.join(raw, "timeline.json"), encoding="utf-8") as fh:
        beats = json.load(fh)["beats"]
    missing = [b["name"] for b in beats if b["name"] not in TOUR]
    if missing:
        raise SystemExit("tour.js has beats the narration does not know: %s" % ", ".join(missing))
    return Take(raw, [(b["t"], TOUR[b["name"]]) for b in beats])


class Segment:
    """A stretch of one take, from one moment to the next, timed to its line."""

    def __init__(self, take, t0, t1, line, audio):
        self.take, self.t0, self.t1 = take, t0, t1
        self.chapter, self.subtitle, self.spoken = split(line)
        self.audio = audio  # (wav path, seconds) or None
        self.f0, self.f1 = take.clock.film(t0), take.clock.film(t1)
        natural = max(0.0, self.f1 - self.f0)
        need = (LEAD + audio[1] + TAIL) if audio else 0.0
        if natural >= need:
            self.length = max(need + 0.8, natural / MAX_FAST) if natural > need + 1.5 else natural
        else:
            self.length = need
        self.natural = natural
        self.slow = min(self.length / natural, MAX_SLOW) if natural and self.length > natural else 1.0

    def recording(self, f):
        """Recording time at film time f (0..length) of this segment."""
        if self.natural <= 0:
            return self.t0
        if self.length <= self.natural:
            local = f * self.natural / self.length
        else:
            local = min(f / self.slow, self.natural)
        return self.take.clock.recording(self.f0 + local)


# ---------------------------------------------------------------------- drawing


class Painter:
    def __init__(self):
        Image, _chops, ImageDraw, ImageFilter, _font = _pil()
        w, h = CANVAS
        top, bottom = (238, 242, 248), (221, 228, 239)
        column = Image.new("RGB", (1, h))
        column.putdata([tuple(round(top[i] + (bottom[i] - top[i]) * y / (h - 1)) for i in range(3)) for y in range(h)])
        self.plain = column.resize((w, h))
        self.canvas = self.plain.copy()
        x, y = WINDOW_AT
        self.ww, self.wh = round(RECORDED["width"] * SCALE), round(RECORDED["height"] * SCALE)
        shadow = Image.new("L", (w, h), 0)
        ImageDraw.Draw(shadow).rounded_rectangle((x - 2, y + 8, x + self.ww + 2, y + self.wh + 16), RADIUS + 4, fill=110)
        self.canvas.paste(Image.new("RGB", (w, h), (30, 41, 59)), (0, 0), shadow.filter(ImageFilter.GaussianBlur(18)))
        mask = Image.new("L", (self.ww * 2, self.wh * 2), 0)
        ImageDraw.Draw(mask).rounded_rectangle((0, 0, self.ww * 2 - 1, self.wh * 2 - 1), RADIUS * 2, fill=255)
        self.mask = mask.resize((self.ww, self.wh), Image.LANCZOS)
        self.arrow = make_demo.pointer()
        self.rings = [make_demo.ripple(i / 13.0) for i in range(14)]
        self.sub_font = make_demo.font("medium", 33)
        self.chip_font = make_demo.font("bold", 24)
        self._subs = {}
        self._loaded = (None, None)
        self._window = None

    def subtitle(self, text, chapter):
        key = (text, chapter)
        if key in self._subs:
            return self._subs[key]
        Image, _chops, ImageDraw, _filter, _font = _pil()
        w, h = CANVAS[0], CANVAS[1] - SUB_TOP
        layer = Image.new("RGBA", (w, h), (0, 0, 0, 0))
        d = ImageDraw.Draw(layer)
        words, lines, line = text.split(), [], ""
        for word in words:
            test = (line + " " + word).strip()
            if line and d.textlength(test, font=self.sub_font) > 1560:
                lines.append(line)
                line = word
            else:
                line = test
        if line:
            lines.append(line)
        if len(lines) > 2:  # three lines would run off: make the font a little smaller
            f = make_demo.font("medium", 28)
            lines, line = [], ""
            for word in words:
                test = (line + " " + word).strip()
                if line and d.textlength(test, font=f) > 1600:
                    lines.append(line)
                    line = word
                else:
                    line = test
            lines.append(line)
        else:
            f = self.sub_font
        step = f.size * 1.3
        y = (h - step * len(lines)) / 2 + 2
        for ln in lines:
            d.text((w / 2, y), ln, font=f, fill=INK, anchor="ma")
            y += step
        self._subs[key] = layer
        return layer

    def chip(self, img, chapter, age):
        """The chapter's name on a pill over the bottom of the window, for its first seconds."""
        if not chapter or age > 3.2:
            return
        Image, _chops, ImageDraw, _filter, _font = _pil()
        alpha = min(1.0, age / 0.3, (3.2 - age) / 0.4)
        layer = Image.new("RGBA", CANVAS, (0, 0, 0, 0))
        d = ImageDraw.Draw(layer)
        tw = d.textlength(chapter, font=self.chip_font)
        x, y = CANVAS[0] / 2 - (tw + 36) / 2, WINDOW_AT[1] + self.wh - 70
        d.rounded_rectangle((x, y, x + tw + 36, y + 44), 22, fill=ACCENT + (round(235 * alpha),))
        d.text((x + 18, y + 22), chapter, font=self.chip_font, fill=(255, 255, 255, round(255 * alpha)), anchor="lm")
        img.paste(layer, (0, 0), layer)

    def app(self, take, t, film_t, clicks_film):
        Image = _pil()[0]
        i = max(bisect.bisect_right(take.shot_times, t) - 1, 0)
        if self._loaded != (take.raw, i):
            self._window = Image.open(os.path.join(take.raw, "frames", take.shots[i]["file"])).convert("RGB")
            if self._window.size != (self.ww, self.wh):
                self._window = self._window.resize((self.ww, self.wh), Image.LANCZOS)
            self._loaded = (take.raw, i)
        img = self.canvas.copy()
        wx, wy = WINDOW_AT
        img.paste(self._window, (wx, wy), self.mask)
        for when, x, y in clicks_film:
            age = (film_t - when) / 0.45
            if 0 <= age < 1:
                ring = self.rings[min(13, int(age * 14))]
                img.paste(ring, (round(wx + x * SCALE - ring.width / 2), round(wy + y * SCALE - ring.height / 2)), ring)
        mx, my = make_demo.mouse_at(take.track, take.track_times, t)
        img.paste(self.arrow, (round(wx + mx * SCALE) - 3, round(wy + my * SCALE) - 3), self.arrow)
        return img

    def card(self, lines):
        return make_demo.card(lines, self.plain)


# ---------------------------------------------------------------------- composing


def fmt_ts(t, sep):
    h, rem = divmod(max(0.0, t), 3600)
    m, s = divmod(rem, 60)
    return "%02d:%02d:%02d%s%03d" % (h, m, int(s), sep, int(round((s - int(s)) * 1000)) % 1000)


def compose(work, out, voice=None, rate=182):
    import numpy as np

    Image = _pil()[0]
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        raise SystemExit("ffmpeg is needed")
    voice = pick_voice(voice)
    log("voice: %s" % voice)
    takes = [showcase_take(os.path.join(work, "showcase", "raw")), tour_take(os.path.join(work, "tour", "raw"))]
    make_demo.check(takes[0].timeline)

    # the voice, one file per line
    vdir = os.path.join(work, "voice")
    os.makedirs(vdir, exist_ok=True)
    counter = [0]

    def voiced(spoken):
        if not spoken:
            return None
        counter[0] += 1
        path = os.path.join(vdir, "%03d.wav" % counter[0])
        return path, speak(spoken, voice, path, rate)

    intro_audio = voiced(INTRO[1])
    segments = []
    for take in takes:
        moments = take.moments
        for k, (t, line) in enumerate(moments):
            t0 = take.clock.t0 if k == 0 else t
            t1 = moments[k + 1][0] if k + 1 < len(moments) else take.clock.t1
            segments.append(Segment(take, t0, t1, line, voiced(split(line)[2])))
    outro_audio = voiced(OUTRO[1])

    # the plan in film time
    intro_len = LEAD + intro_audio[1] + 1.2
    fade = 0.45
    plan, t, cues, chapters = [], intro_len, [(LEAD, intro_audio, INTRO[0])], [(0.0, "Introduction")]
    chapter = None
    for seg in segments:
        if seg.chapter:
            chapter = seg.chapter
            chapters.append((t, chapter))
        if seg.audio:
            cues.append((t + LEAD, seg.audio, seg.subtitle))
        plan.append((t, seg, chapter))
        t += seg.length
    outro_at = t
    cues.append((outro_at + 0.6, outro_audio, OUTRO[0]))
    chapters.append((outro_at, "Open source"))
    total = outro_at + 0.6 + outro_audio[1] + 2.0
    log("film: %d:%02d, %d lines" % (total // 60, total % 60, len(cues)))

    # the audio track
    track = np.zeros(int((total + 1) * SAMPLE_RATE), dtype=np.float32)
    for when, (path, _secs), _text in cues:
        data = read_wav(path)
        a = int(when * SAMPLE_RATE)
        track[a:a + len(data)] += data[: len(track) - a]
    peak = float(np.max(np.abs(track))) or 1.0
    track *= 0.89 / peak  # about -1 dBFS
    wav = os.path.join(work, "narration.wav")
    with wave.open(wav, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(SAMPLE_RATE)
        w.writeframes((track * 32767).astype(np.int16).tobytes())

    # subtitles: the cue's text from its start to the next cue (or its own end)
    subs = []
    for k, (when, (_p, secs), text) in enumerate(cues):
        end = min(when + secs + 1.2, cues[k + 1][0] - 0.05) if k + 1 < len(cues) else when + secs + 1.5
        subs.append((when, end, text))
    os.makedirs(out, exist_ok=True)
    stem = os.path.join(out, "openfillet-tour")
    with open(stem + ".vtt", "w", encoding="utf-8") as fh:
        fh.write("WEBVTT\n\n")
        for a, b, text in subs:
            fh.write("%s --> %s\n%s\n\n" % (fmt_ts(a, "."), fmt_ts(b, "."), text))
    with open(stem + ".srt", "w", encoding="utf-8") as fh:
        for k, (a, b, text) in enumerate(subs, 1):
            fh.write("%d\n%s --> %s\n%s\n\n" % (k, fmt_ts(a, ","), fmt_ts(b, ","), text))
    with open(stem + "-chapters.txt", "w", encoding="utf-8") as fh:
        for when, name in chapters:
            fh.write("%d:%02d %s\n" % (when // 60, when % 60, name))

    # the picture
    painter = Painter()
    intro_card = painter.card([("bold", 104, INK, "OpenFillet", 26),
                               ("medium", 40, MUTED, "Say what the part should be. It builds real, editable CAD in FreeCAD.", 70),
                               ("regular", 26, MUTED, DISCLOSURE, 0)])
    outro_card = painter.card([("bold", 92, INK, "OpenFillet", 24),
                               ("medium", 38, MUTED, "Say what the part should be. It builds real, editable CAD in FreeCAD.", 54),
                               ("regular", 30, MUTED, "Open source  ·  Claude, GPT, Gemini or a local model", 18),
                               ("mono", 30, ACCENT, URL, 0)])
    sub_at = [a for a, _b, _t in subs]
    clicks = []  # (film time, x, y) per take, for the ripples
    for start, seg, _ch in plan:
        for ct in seg.take.clicks:
            if seg.t0 <= ct < seg.t1:
                # film time of the click within this segment
                local = seg.take.clock.film(ct) - seg.f0
                if seg.length <= seg.natural and seg.natural:
                    local *= seg.length / seg.natural
                else:
                    local *= seg.slow
                x, y = seg.take.click_at[ct]
                clicks.append((start + local, x, y, seg.take.raw))

    def subtitle_at(ft):
        k = bisect.bisect_right(sub_at, ft) - 1
        if k < 0:
            return None
        a, b, text = subs[k]
        return text if ft <= b else None

    mp4 = stem + ".mp4"
    enc = subprocess.Popen(
        [ffmpeg, "-y", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", "%dx%d" % CANVAS,
         "-r", str(FPS), "-i", "-", "-i", wav, "-c:v", "libx264", "-preset", "slow", "-crf", "22",
         "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "128k", "-shortest", "-movflags", "+faststart", mp4],
        stdin=subprocess.PIPE)
    starts = [p[0] for p in plan]
    chapter_at = [c[0] for c in chapters]
    poster = None
    first_app = None
    n = int(total * FPS)
    for k in range(n):
        ft = k / FPS
        if ft < intro_len or k == 0:
            if first_app is None:
                s0 = plan[0][1]
                first_app = painter.app(s0.take, s0.recording(0), intro_len, [])
            left = intro_len - ft
            img = Image.blend(intro_card, first_app, 1 - left / fade) if left <= fade else intro_card.copy()
            chapter = None
        elif ft < outro_at:
            i = bisect.bisect_right(starts, ft) - 1
            start, seg, chapter = plan[i]
            rec = seg.recording(ft - start)
            near = [(w, x, y) for w, x, y, raw in clicks if raw == seg.take.raw and 0 <= ft - w < 0.5]
            img = painter.app(seg.take, rec, ft, near)
            # between the two recordings: a short cross-fade
            if i > 0 and plan[i - 1][1].take is not seg.take and ft - start < fade:
                prev_start, prev, _c = plan[i - 1]
                before = painter.app(prev.take, prev.recording(prev.length), ft, [])
                painter._loaded = (None, None)
                img = Image.blend(before, img, (ft - start) / fade)
            last_app = img
        else:
            u = (ft - outro_at) / fade
            img = Image.blend(last_app, outro_card, min(1.0, u)) if u < 1 else outro_card.copy()
            chapter = None
        if intro_len <= ft < outro_at and chapter:
            c = bisect.bisect_right(chapter_at, ft) - 1
            painter.chip(img, chapter, ft - chapter_at[c])
        text = subtitle_at(ft)
        if text:
            layer = painter.subtitle(text, chapter)
            img.paste(layer, (0, SUB_TOP), layer)
        if poster is None and intro_len <= ft < outro_at and seg.subtitle.startswith("And it is real CAD") \
                and ft - start > 2.5:
            poster = img.copy()
        enc.stdin.write(img.tobytes())
    enc.stdin.close()
    if enc.wait() != 0:
        raise SystemExit("ffmpeg could not write the film")
    log("wrote %s (%d KB)" % (os.path.relpath(mp4, ROOT), os.path.getsize(mp4) // 1024))
    if poster is not None:
        poster.resize((1280, 720), Image.LANCZOS).save(stem + "-poster.png", optimize=True)
    for ext in (".vtt", ".srt", "-chapters.txt"):
        log("wrote %s" % os.path.relpath(stem + ext, ROOT))
    return mp4
