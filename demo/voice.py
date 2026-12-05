"""Speaks the narration with Kokoro (an open, local text-to-speech model): one WAV per scene.

    python demo/voice.py --models DIR --out OUT [--voice af_heart] [--speed 1.0]

DIR holds kokoro-v1.0.onnx and voices-v1.0.bin (from the kokoro-onnx releases on GitHub); needs
``pip install kokoro-onnx soundfile``. Writes OUT/<scene>.wav and OUT/durations.json (seconds).
"""

import argparse
import json
import os

import numpy as np
import soundfile as sf
from kokoro_onnx import Kokoro

HERE = os.path.dirname(os.path.abspath(__file__))


def trim(samples, sr, threshold=0.002, pad=0.15, fade=0.015):
    """Cut leading and trailing silence, keeping some padding, with short fades against clicks."""
    loud = np.flatnonzero(np.abs(samples) > threshold)
    if not len(loud):
        return samples
    a = max(0, loud[0] - int(0.05 * sr))
    b = min(len(samples), loud[-1] + int(pad * sr))
    out = samples[a:b].copy()
    n = int(fade * sr)
    out[:n] *= np.linspace(0, 1, n)
    out[-n:] *= np.linspace(1, 0, n)
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--models", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--voice", default="af_heart")
    ap.add_argument("--speed", type=float, default=1.0)
    ap.add_argument("--narration", default=os.path.join(HERE, "narration.json"))
    args = ap.parse_args()

    kokoro = Kokoro(os.path.join(args.models, "kokoro-v1.0.onnx"), os.path.join(args.models, "voices-v1.0.bin"))
    os.makedirs(args.out, exist_ok=True)
    durations = {}
    for item in json.load(open(args.narration, encoding="utf-8")):
        samples, sr = kokoro.create(item["say"], voice=args.voice, speed=args.speed, lang="en-us")
        samples = trim(np.asarray(samples, dtype=np.float32), sr)
        sf.write(os.path.join(args.out, item["scene"] + ".wav"), samples, sr)
        durations[item["scene"]] = round(len(samples) / sr, 3)
        print("%-10s %5.1f s" % (item["scene"], durations[item["scene"]]), flush=True)
    with open(os.path.join(args.out, "durations.json"), "w") as fh:
        json.dump(durations, fh, indent=1)


if __name__ == "__main__":
    main()
