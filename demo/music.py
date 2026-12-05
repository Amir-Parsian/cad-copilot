"""Synthesizes a quiet ambient music bed for the demo: slow pad chords, a soft plucked arpeggio and a
reverb tail. Original, so there is nothing to license.

    python demo/music.py SECONDS OUT.wav
"""

import sys

import numpy as np
import soundfile as sf

SR = 48000
CHORD_SECONDS = 6.0
# Dmaj9, Bm9, Gmaj9, Asus2 (MIDI note numbers)
CHORDS = [[50, 57, 61, 64, 66], [47, 54, 57, 61, 62], [43, 50, 54, 57, 59], [45, 52, 59, 61, 64]]


def hz(note):
    return 440.0 * 2 ** ((note - 69) / 12)


def pad_note(freq, n, rng):
    """A warm, slightly detuned saw-like tone: a few harmonics rolling off fast, three voices."""
    t = np.arange(n) / SR
    out = np.zeros(n, np.float64)
    for detune in (-0.0025, 0.0, 0.0028):
        f = freq * (1 + detune)
        phase = rng.uniform(0, 2 * np.pi)
        for h in range(1, 7):
            out += np.sin(2 * np.pi * f * h * t + phase * h) / h ** 1.6
    return out / 3


def pluck(freq, seconds, rng):
    n = int(seconds * SR)
    t = np.arange(n) / SR
    env = np.exp(-t / 0.55) * np.minimum(1, t / 0.004)
    tone = np.sin(2 * np.pi * freq * t) + 0.25 * np.sin(4 * np.pi * freq * t) + 0.06 * np.sin(6 * np.pi * freq * t)
    return tone * env


def reverb(x, seconds=2.8, mix=0.35, seed=7):
    """Convolution with exponentially decaying noise: a smooth, diffuse tail."""
    rng = np.random.default_rng(seed)
    n = int(seconds * SR)
    t = np.arange(n) / SR
    out = np.empty_like(x)
    for ch in range(x.shape[1]):
        ir = rng.standard_normal(n) * np.exp(-t / (seconds / 6.9))
        ir[: int(0.012 * SR)] = 0  # pre-delay
        ir /= np.sqrt((ir ** 2).sum())
        size = 1 << int(np.ceil(np.log2(len(x) + n)))
        wet = np.fft.irfft(np.fft.rfft(x[:, ch], size) * np.fft.rfft(ir, size), size)[: len(x)]
        out[:, ch] = (1 - mix) * x[:, ch] + mix * wet
    return out


def main():
    seconds, path = float(sys.argv[1]), sys.argv[2]
    rng = np.random.default_rng(3)
    n = int(seconds * SR)
    mix = np.zeros((n, 2), np.float64)

    # pad: chords with long raised-cosine crossfades
    step = int(CHORD_SECONDS * SR)
    fade = int(2.5 * SR)
    for k, start in enumerate(range(-fade, n, step)):
        length = step + 2 * fade
        a, b = max(start, 0), min(start + length, n)
        if b <= a:
            continue
        env = np.ones(length)
        ramp = 0.5 - 0.5 * np.cos(np.linspace(0, np.pi, fade))
        env[:fade], env[-fade:] = ramp, ramp[::-1]
        chord = CHORDS[k % len(CHORDS)]
        voice = sum(pad_note(hz(note), length, rng) * (0.8 if note < 50 else 1.0) for note in chord) * env
        wobble = 1 + 0.08 * np.sin(2 * np.pi * 0.11 * np.arange(length) / SR + k)
        seg = (voice * wobble)[a - start: b - start]
        mix[a:b, 0] += seg * (0.9 + 0.1 * np.sin(k))
        mix[a:b, 1] += seg * (0.9 - 0.1 * np.sin(k))

    # arpeggio: chord tones an octave or two up, one every 0.6 s, softly, panned left and right
    beat = 0.6
    pattern = [0, 2, 3, 4, 3, 2]
    for i in range(int(seconds / beat)):
        at = i * beat
        chord = CHORDS[int(at // CHORD_SECONDS) % len(CHORDS)]
        note = sorted(chord)[pattern[i % len(pattern)]] + 12
        tone = pluck(hz(note), 2.5, rng) * rng.uniform(0.55, 0.9) * 0.55
        s = int(at * SR)
        e = min(n, s + len(tone))
        pan = 0.5 + 0.3 * (1 if i % 2 else -1)
        mix[s:e, 0] += tone[: e - s] * (1 - pan)
        mix[s:e, 1] += tone[: e - s] * pan

    # gentle one-pole low-pass (4.5 kHz) applied in the frequency domain, and no rumble below 50 Hz
    freqs = np.fft.rfftfreq(n, 1 / SR)
    response = 1 / (1 + 1j * freqs / 4500) * (1 - 1 / (1 + 1j * freqs / 50))
    for ch in range(2):
        mix[:, ch] = np.fft.irfft(np.fft.rfft(mix[:, ch]) * response, n)

    mix = reverb(mix)
    fade_in, fade_out = int(3 * SR), int(5 * SR)
    mix[:fade_in] *= np.linspace(0, 1, fade_in)[:, None]
    mix[-fade_out:] *= np.linspace(1, 0, fade_out)[:, None] ** 2
    mix *= 0.5 / np.abs(mix).max()  # peak at -6 dBFS
    sf.write(path, mix.astype(np.float32), SR)
    print("%s: %.1f s" % (path, seconds))


if __name__ == "__main__":
    main()
