# Demo video

Tools that make the narrated demo video of CAD Copilot (about 3 minutes, 1080p): the real desktop app
with FreeCAD as its engine, recorded in Chromium, with a voiceover, a music bed and subtitles.

The conversation is driven by `demo_model.py`, a scripted stand-in for a model (like
`tests/scripted_model.py`): it streams fixed replies and tool calls, some built from the previous tool
results (face names, face centres, mass). **The model's side is scripted; everything else is real**: the
app, the 50 tools, FreeCAD's geometry, the drawing, the exports and every number on screen. To record
with a real model instead, point the app at a real profile; `record.js` waits for each turn to finish,
so its timing still works, but the narration may no longer match what the model does.

| File | What it does |
|---|---|
| `narration.json` | The script: per scene, the caption text and the spelling the voice reads |
| `voice.py` | Speaks the narration with [Kokoro](https://github.com/thewh1teagle/kokoro-onnx) (open, runs locally) |
| `demo_model.py` | The scripted model: an OpenAI-compatible server for the demo's six requests |
| `record.sh`, `record.js` | Start the model and the app, drive the app in Chromium, capture frames |
| `cards/`, `cards.js` | Title and closing cards (HTML), rendered frame by frame |
| `music.py` | Synthesizes the quiet music bed (original, nothing to license) |
| `assemble.py` | Puts it together with ffmpeg: cross-fades, voice placement, ducking, loudness, subtitles |

## Making the video

Needs FreeCAD 1.0+, ffmpeg, Node with Playwright and Chromium, and a Python with
`kokoro-onnx soundfile` (it brings numpy). Download `kokoro-v1.0.onnx` and `voices-v1.0.bin` from the
[kokoro-onnx model release](https://github.com/thewh1teagle/kokoro-onnx/releases/tag/model-files-v1.0)
into a folder, then:

```bash
python demo/voice.py --models ~/kokoro --out build/voice
```

```bash
demo/record.sh /path/to/freecadcmd build/voice build/take
```

```bash
python demo/assemble.py --take build/take --voice build/voice --out build/cad-copilot-demo.mp4 \
  --project "$(ls -d /home/demo/.local/share/cad-copilot/projects/*/files)"
```

`record.sh` runs the app with `HOME=/home/demo` (change it with `DEMO_HOME`), so the paths shown in the
app are tidy; it deletes that folder first. Each scene lasts as long as its narration, or longer when the
app needs more time. `assemble.py` also writes the subtitles as an `.srt` next to the video.
