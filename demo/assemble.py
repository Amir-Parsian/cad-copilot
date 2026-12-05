"""Assembles the demo video: title card, the recorded app (scene by scene, with narration), outro card,
a music bed ducked under the voice, and subtitles.

    python demo/assemble.py --take TAKE_DIR --voice VOICE_DIR --project PROJECT_DIR --out demo.mp4

TAKE_DIR is record.sh's output, VOICE_DIR voice.py's, PROJECT_DIR the recorded project's folder (for the
drawing on the title card). Run it with a Python that has numpy and soundfile (voice.py's), with ffmpeg
and Node with Playwright on PATH.
"""

import argparse
import json
import os
import re
import shutil
import subprocess
import sys

import numpy as np
import soundfile as sf

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
FPS = 30
XFADE = 0.7  # seconds of cross-fade between title, app and outro
LEAD = 0.25  # narration starts this long after its scene
TITLE_LEAD, TITLE_TAIL = 0.9, 1.1
OUTRO_LEAD, OUTRO_TAIL = 0.8, 3.2


def run(*cmd, **kw):
    print("+", " ".join(str(c) for c in cmd)[:220], flush=True)
    subprocess.run([str(c) for c in cmd], check=True, **kw)


def ffmpeg(*args):
    run("ffmpeg", "-y", "-hide_banner", "-loglevel", "error", *args)


def node(*args):
    env = dict(os.environ)
    env.setdefault("NODE_PATH", subprocess.run(["npm", "root", "-g"], capture_output=True, text=True).stdout.strip())
    run("node", *args, env=env)


# ------------------------------------------------------------------------------------------ app video
def app_video(take, out, reuse=False):
    """The recorded frames as a constant-rate video; returns (marks relative to the start, length)."""
    frames = json.load(open(os.path.join(take, "frames.json")))
    marks = json.load(open(os.path.join(take, "marks.json")))
    t0, t_end = marks[0]["t"], marks[-1]["t"]
    rel = {m["scene"]: m["t"] - t0 for m in marks}
    if reuse and os.path.exists(out):
        return rel, t_end - t0
    frames.sort(key=lambda f: f["t"])
    first = max((i for i, f in enumerate(frames) if f["t"] <= t0), default=0)
    used = [dict(f) for f in frames[first:] if f["t"] < t_end]
    used[0]["t"] = t0
    lines = []
    for f, nxt in zip(used, used[1:] + [{"t": t_end}]):
        lines.append("file '%s'\nduration %.4f" % (os.path.join(take, f["file"]), max(nxt["t"] - f["t"], 0.001)))
    lines.append("file '%s'" % os.path.join(take, used[-1]["file"]))
    listing = os.path.join(os.path.dirname(out), "app_frames.txt")
    open(listing, "w").write("\n".join(lines) + "\n")
    ffmpeg("-f", "concat", "-safe", "0", "-i", listing,
           "-vf", "scale=1920:1080:flags=lanczos,fps=%d,format=yuv420p" % FPS,
           "-c:v", "libx264", "-preset", "medium", "-crf", "14", "-r", str(FPS), out)
    return rel, t_end - t0


def frame_at(take, t_rel, out):
    frames = json.load(open(os.path.join(take, "frames.json")))
    marks = json.load(open(os.path.join(take, "marks.json")))
    t = marks[0]["t"] + t_rel
    f = max((f for f in frames if f["t"] <= t), key=lambda f: f["t"])
    shutil.copy(os.path.join(take, f["file"]), out)


# ------------------------------------------------------------------------------------------ cards
def render_card(build, name, seconds):
    frames = os.path.join(build, name + "_frames")
    shutil.rmtree(frames, ignore_errors=True)
    node(os.path.join(HERE, "cards.js"), os.path.join(build, "cards", name + ".html"), frames, "%.3f" % seconds, str(FPS))
    out = os.path.join(build, name + ".mp4")
    ffmpeg("-framerate", str(FPS), "-i", os.path.join(frames, "%05d.jpg"), "-vf", "format=yuv420p",
           "-c:v", "libx264", "-preset", "medium", "-crf", "14", "-r", str(FPS), out)
    return out


def card_assets(build, take, rel, project):
    cards = os.path.join(build, "cards")
    shutil.rmtree(cards, ignore_errors=True)
    shutil.copytree(os.path.join(HERE, "cards"), cards)
    shutil.copy(os.path.join(ROOT, "cad_copilot", "resources", "icons", "copilot.svg"), cards)
    # hero: the finished model in the 3D view, while the cursor is in the message box (export scene)
    still = os.path.join(build, "hero_full.jpg")
    frame_at(take, rel["export"] + 2.5, still)
    # the 3D view below its toolbar, in layout pixels (1600 x 900), scaled to the frame
    ffmpeg("-i", still, "-vf", "crop=iw*625/1600:ih*560/900:iw*705/1600:ih*205/900", os.path.join(cards, "hero.png"))
    # the drawing the copilot made, rendered from its SVG
    svg = os.path.join(project, "drawings", "enclosure.svg")
    wrapper = os.path.join(build, "drawing.html")
    open(wrapper, "w").write('<html><body style="margin:0;background:#fff"><img src="file://%s" '
                             'style="width:1400px;height:990px;display:block"></body></html>' % svg)
    snap = os.path.join(build, "snap.js")
    open(snap, "w").write(
        "const { chromium } = require('playwright');\n(async () => {\n"
        "  const b = await chromium.launch(); const p = await b.newPage({ viewport: { width: 1400, height: 990 } });\n"
        "  await p.goto('file://%s'); await p.waitForTimeout(300);\n"
        "  await p.screenshot({ path: '%s' }); await b.close();\n})();\n" % (wrapper, os.path.join(cards, "drawing.png")))
    node(snap)


# ------------------------------------------------------------------------------------------ audio
def voice_track(voice, placements, total, path):
    """Narration clips placed at their start times, as one mono track."""
    sr = sf.info(os.path.join(voice, placements[0][0] + ".wav")).samplerate
    track = np.zeros(int(total * sr) + sr, np.float32)
    for scene, start in placements:
        clip, _ = sf.read(os.path.join(voice, scene + ".wav"), dtype="float32")
        a = int(start * sr)
        track[a:a + len(clip)] += clip[: len(track) - a]
    sf.write(path, track[: int(total * sr)], sr)


def sentences(text):
    parts = re.split(r"(?<=[.!?])\s+", text.strip())
    out = []
    for p in parts:  # keep cues short enough for two lines
        while len(p) > 90:
            cut = p.rfind(", ", 30, 90)
            cut = cut + 1 if cut > 0 else p.rfind(" ", 30, 90)
            out.append(p[:cut].strip())
            p = p[cut:].strip()
        out.append(p)
    return [p for p in out if p]


def srt_time(t):
    ms = int(round(t * 1000))
    return "%02d:%02d:%02d,%03d" % (ms // 3600000, ms // 60000 % 60, ms // 1000 % 60, ms % 1000)


def subtitles(narration, durations, placements, path):
    """Cues per sentence, timed by their share of the characters in the scene's narration."""
    text = {n["scene"]: n["text"] for n in narration}
    cues = []
    for scene, start in placements:
        parts = sentences(text[scene])
        total_chars = sum(len(p) for p in parts)
        t = start
        for p in parts:
            d = durations[scene] * len(p) / total_chars
            cues.append((t, t + d, p))
            t += d
    with open(path, "w", encoding="utf-8") as fh:
        for i, (a, b, p) in enumerate(cues, 1):
            fh.write("%d\n%s --> %s\n%s\n\n" % (i, srt_time(a), srt_time(b - 0.05), p))


# ------------------------------------------------------------------------------------------ main
def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--take", required=True)
    ap.add_argument("--voice", required=True)
    ap.add_argument("--project", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--build", help="work folder (default: next to --out)")
    ap.add_argument("--music-level", type=float, default=0.16, help="music volume under the voice (linear)")
    ap.add_argument("--reuse", action="store_true", help="keep the app video already in the work folder")
    args = ap.parse_args()

    build = args.build or os.path.splitext(args.out)[0] + "_build"
    os.makedirs(build, exist_ok=True)
    durations = json.load(open(os.path.join(args.voice, "durations.json")))
    narration = json.load(open(os.path.join(HERE, "narration.json"), encoding="utf-8"))

    app = os.path.join(build, "app.mp4")
    rel, app_len = app_video(args.take, app, reuse=args.reuse)
    card_assets(build, args.take, rel, args.project)
    title_len = TITLE_LEAD + durations["title"] + TITLE_TAIL
    outro_len = OUTRO_LEAD + durations["outro"] + OUTRO_TAIL
    title = render_card(build, "title", title_len)
    outro = render_card(build, "outro", outro_len)

    # timeline: title, then the app (cross-faded), then the outro (cross-faded)
    app_start = title_len - XFADE
    outro_start = app_start + app_len - XFADE
    total = outro_start + outro_len
    placements = [("title", TITLE_LEAD)]
    placements += [(s, app_start + rel[s] + LEAD) for s in durations if s in rel]
    placements += [("outro", outro_start + OUTRO_LEAD)]
    placements.sort(key=lambda p: p[1])
    for (a, ta), (b, tb) in zip(placements, placements[1:]):
        if ta + durations[a] > tb:
            print("warning: narration of %s overlaps %s by %.2f s" % (a, b, ta + durations[a] - tb), file=sys.stderr)

    voice_wav = os.path.join(build, "voice.wav")
    voice_track(args.voice, placements, total, voice_wav)
    music_wav = os.path.join(build, "music.wav")
    run(sys.executable, os.path.join(HERE, "music.py"), "%.2f" % total, music_wav)
    srt = os.path.splitext(args.out)[0] + ".srt"
    subtitles(narration, durations, placements, srt)

    off2 = title_len + app_len - 2 * XFADE
    video_filter = (
        "[0:v]settb=AVTB,fps=%d[t];[1:v]settb=AVTB,fps=%d[a];[2:v]settb=AVTB,fps=%d[o];"
        "[t][a]xfade=transition=fade:duration=%.3f:offset=%.3f[ta];"
        "[ta][o]xfade=transition=fade:duration=%.3f:offset=%.3f,fade=t=out:st=%.3f:d=1.2,format=yuv420p[v]"
        % (FPS, FPS, FPS, XFADE, title_len - XFADE, XFADE, off2, total - 1.2))
    audio_filter = (
        "[3:a]aresample=48000,pan=stereo|c0=c0|c1=c0,asplit=2[vo][key];"
        "[4:a]aresample=48000,volume=%.3f[mu];"
        "[mu][key]sidechaincompress=threshold=0.015:ratio=5:attack=40:release=700:makeup=1[duck];"
        "[vo][duck]amix=inputs=2:normalize=0:duration=first,"
        "loudnorm=I=-16:TP=-1.5:LRA=11,aresample=48000[aout]" % args.music_level)
    ffmpeg("-i", title, "-i", app, "-i", outro, "-i", voice_wav, "-i", music_wav, "-i", srt,
           "-filter_complex", video_filter + ";" + audio_filter,
           "-map", "[v]", "-map", "[aout]", "-map", "5:s",
           "-c:v", "libx264", "-preset", "slow", "-crf", "18", "-profile:v", "high", "-pix_fmt", "yuv420p",
           "-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-c:s", "mov_text", "-metadata:s:s:0", "language=eng",
           "-movflags", "+faststart", "-t", "%.3f" % total, args.out)
    print("wrote %s (%.1f s) and %s" % (args.out, total, srt))


if __name__ == "__main__":
    main()
