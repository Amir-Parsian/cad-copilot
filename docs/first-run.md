# First run: templates, the sample project and recorded demos

When the app has no projects yet (or when you click **Templates & demos** in the sidebar), it shows a
welcome screen instead of an empty page.

## The sample project and other demos

**Open sample project** creates a project called *Demo: electronics enclosure* and plays a recorded
conversation in it: the request appears in the chat, the copilot's replies stream in, each tool call
runs, and the 3D view updates as the enclosure is built, hollowed, drilled, given a material and weighed.
A second request makes an A4 drawing (PDF and SVG in the file list). Two more demos sit next to it: a
flange with a bolt circle, and changing an uploaded STEP file (a sample L-bracket).

**What is recorded and what is real.** Only the model's replies are recorded. They are replayed into the
same agent loop the app always uses, so every tool call in them runs for real, in the FreeCAD engine on
your computer: the model you get is real geometry. You can orbit it, pick faces and edges, look at their
properties, change it with the toolbar (Fillet, Hole, Material, Measure, ...) and download it in any
format. Nothing is sent to a model provider and no API key is needed.

The page says this wherever a demo appears: the welcome screen, and a banner across every demo project
(*Recorded demo · scripted replies*, which you can fold). The demos that ship with CAD Copilot are
**scripted**: their replies were written as a script (`tests/demo_scripts.py`), not produced by a model,
and recorded by running that script through the app with FreeCAD. A demo recorded from a real model would
say *replies recorded from* and the model's name.

**Continuing a demo project.** It is an ordinary project. Once a model is set up, your next message goes
to your own model, which sees the conversation so far. **Open sample project** reopens the sample if it
still exists; **Watch the demo** on a template card always plays it again in a new project.

## Template cards

Each card (electronics enclosure, mounting bracket, flange with bolt circle, shaft, laser-cut plate from
DXF, engineering drawing of a part, modify an uploaded STEP) creates a project and writes a starter
request into the message box. Nothing is sent: adjust the numbers and press **Send**. Cards that start
from your own file say so (*Starts from your part*); upload it first, or choose **Try it with a sample
file** to start with a sample that comes with CAD Copilot. A new, empty project shows the same requests
as buttons above the message box.

The cards come from `cad_copilot/web/templates.py`. Each names the tools its request needs: a card whose
tools are turned off in **Settings → Behaviour** says so.

## Without a model

Everything except the chat works without a model. If you send a message before a model is set up, the
chat shows a **Connect a model** card instead of an error, and your message stays in the box:

- **A cloud model**: open **Settings** and paste an API key (Anthropic, OpenAI, Gemini, OpenRouter, Groq,
  Mistral and others; **Add** lists the presets).
- **Free and local: Ollama**: install Ollama, pull a model with tool calling (`ollama pull qwen3:14b`)
  and choose **Use Ollama for this project** (or select *Ollama (local)* in the project's model list).
- **Just looking**: watch a recorded demo.

## Demo files

Demos live in `cad_copilot/resources/demos/<id>.json`, sample files in `cad_copilot/resources/samples`.
A demo file is a benchmark cassette (see [docs/benchmark.md](benchmark.md)) with a few more fields:

```json
{"format": 1, "demo": "enclosure", "order": 1, "title": "Electronics enclosure", "summary": "...",
 "project": "Demo: electronics enclosure", "prompts": ["Make an 80 × 60 × 30 mm ...", "Make an A4 drawing ..."],
 "samples": [], "label": "scripted", "source": "Scripted in tests/demo_scripts.py ...",
 "profile": {"kind": "openai", "model": "scripted-demo", "base_url": "https://scripted-demo.invalid/v1", ...},
 "interactions": [{"call": "stream_sse", "url": "...", "messages": 2, "events": [...]}, ...]}
```

`prompts` are your side of the conversation, one per turn; `samples` are uploaded (and imported) before
the first turn. `cad_copilot/web/demos.py` builds the provider the recording was made with and replaces
its HTTP client with a replay that serves the recorded responses in order, with a short pause before
each reply and the text streamed in small steps. Replay checks that each request is the next one in the
recording and has the same number of messages, so a demo always plays in a new project. Scripted demos
carry no token counts, and the page shows none for them.

To re-record the shipped demos after changing a tool they use (the FreeCAD test
`tests/freecad/test_demos_freecad.py` fails when one no longer replays cleanly):

```bash
/path/to/freecad/python tests/demo_scripts.py --record cad_copilot/resources/demos
# or
FREECAD_LIB=/path/to/freecad/lib python tests/demo_scripts.py --record cad_copilot/resources/demos
```

A real model's conversation can be shipped the same way: `record()` in `tests/demo_scripts.py` takes the
model's profile instead of a script (`label="recorded"`), and the page then names that model.
