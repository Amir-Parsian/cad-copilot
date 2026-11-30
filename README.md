# CAD Copilot for FreeCAD

An AI copilot harness for [FreeCAD](https://www.freecad.org). Describe a part in plain language, and the
copilot builds or changes it in your open document through FreeCAD tools. It sketches, extrudes,
pockets, fillets, applies booleans, measures and exports. Every step is one undo step, and it can check
its own work by measuring the geometry and looking at the 3D view.

You choose the model. Any of these work through their HTTP APIs:

| Provider | Protocol | Notes |
|---|---|---|
| Anthropic Claude | Anthropic Messages API | prompt caching, adaptive thinking, effort control |
| OpenAI | Chat Completions | `max_completion_tokens`, `reasoning_effort` |
| Google Gemini | Generative Language API | thought signatures preserved, schema auto-converted |
| OpenRouter, Groq, DeepSeek, Mistral, xAI, Together, Azure OpenAI | OpenAI-compatible | presets included |
| Ollama, LM Studio, vLLM, llama.cpp (local) | OpenAI-compatible | no API key; pick a model that supports tool calling |

The add-on uses **only the Python standard library**, so it runs inside FreeCAD's bundled Python without
installing anything.

## Features

- **Chat panel inside FreeCAD.** It docks beside the 3D view and streams the model's replies. Each tool
  call shows as a line you can click to expand, and Stop cancels mid-reply.
- **36 CAD tools**:
  - inspect: document overview, object details, topology with geometric filters (for example "top
    edges"), selection, measure, geometry check
  - create: primitives, sketches with constraints, extrude/pad, pocket, revolve/groove, loft, sweep,
    PartDesign bodies
  - modify: booleans, fillet, chamfer, shell, linear/polar/mirror patterns, move/rotate, copy, delete
  - parametric: parameter spreadsheets and expressions
  - files: STEP, IGES, BREP, STL, OBJ and 3MF import/export
  - view: screenshots for vision models
  - escape hatch: `run_python` (asks for your approval) and `inspect_api` for FreeCAD API lookup
- **Works with both FreeCAD workflows.** Tools detect Part (CSG) versus PartDesign (Body and feature
  chain) and create the right feature type.
- **Safe by construction.** Each change runs in its own undo transaction ("Copilot: fillet"). If a
  feature fails or ends up invalid, the change is **rolled back** and the model sees the error, so it
  can retry. "Undo turn" reverts everything from the last request.
- **Context-aware.** Each message carries a compact summary of the document and your current selection,
  so "fillet the selected edges by 2 mm" works.
- **Multiple model profiles.** Switch models mid-conversation; the history converts between providers.
- **Headless CLI** for scripting and batch generation with `freecadcmd`.

## Install

### Option 1: Addon Manager (custom repository)

1. In FreeCAD, open **Edit → Preferences → Addon Manager**.
2. Under *Custom repositories*, add `https://github.com/Amir-Parsian/cad-copilot` with branch `main`.
3. Open **Tools → Addon manager**, install **CAD Copilot**, and restart FreeCAD.

### Option 2: git clone into your Mod folder

```bash
git clone https://github.com/Amir-Parsian/cad-copilot ~/.local/share/FreeCAD/Mod/cad-copilot
```

| OS | Mod folder |
|---|---|
| Linux | `~/.local/share/FreeCAD/Mod/` (FreeCAD 1.1+: `~/.local/share/FreeCAD/v1-1/Mod/`) |
| macOS | `~/Library/Application Support/FreeCAD/Mod/` |
| Windows | `%APPDATA%\FreeCAD\Mod\` |

If you're unsure, run `App.getUserAppDataDir()` in FreeCAD's Python console to see the base folder. Requires
FreeCAD 0.21 or newer (1.0+ recommended).

## Set up a model

1. Open the panel: **Tools → CAD Copilot** (in any workbench), or switch to the **CAD Copilot** workbench.
2. Open **☰ → Settings… → Models**. The defaults include Anthropic, OpenAI, Gemini and Ollama. Use **Add**
   for other presets.
3. Enter an API key. The key is saved in the settings file with owner-only permissions. Alternatively,
   leave the field empty and set the named environment variable before starting FreeCAD (for example
   `ANTHROPIC_API_KEY`, `OPENAI_API_KEY`, `GEMINI_API_KEY`).
4. Click **Fetch** to list the models your account can use, then **Test connection**.
5. Choose the active profile from the drop-down at the top of the panel.

For a local model, start Ollama (`ollama serve`), pull a model with tool-calling support, and select the
*Ollama (local)* profile. Small local models often struggle with 30+ tools. In **Behaviour → Enabled
tools**, you can disable tools you don't need.

Settings live in `<FreeCAD user data>/cad_copilot/config.json` (inside FreeCAD) or
`~/.config/cad-copilot/config.json` (CLI). Set `CAD_COPILOT_CONFIG` to use another file.

## Use it

Type a request and press **Enter**. Some examples:

- *"Make a 60 × 40 × 20 mm enclosure with 2 mm walls, open at the top, and 3 mm fillets on the outside
  vertical edges."*
- *"Add four M3 mounting holes 5 mm from each corner of the base."*
- *"Fillet the selected edges with 1.5 mm."* (select edges in the 3D view first)
- *"Make the wall thickness a parameter so I can change it later."*
- *"What is the volume and mass of this part in aluminium?"*
- *"Export the body as STEP and STL to ~/exports."*

Tips:

- Check **Attach view** to send a screenshot of the 3D view with your message (vision models only).
  The copilot can also take its own screenshots to verify results.
- **Undo turn** reverts every change from the last request. **Ctrl+Z** undoes one copilot step at a time.
- `run_python` asks for approval before running. Choose *Always allow in this chat* or enable
  auto-approve in **Behaviour**.
- **Behaviour → Custom instructions** adds house rules to the system prompt, for example *"Always use
  PartDesign. Default fillet 0.5 mm."*
- From the **☰** menu you can export a transcript to Markdown, or save and load conversations as JSON.

### What is sent to the model provider

Your messages, a short summary of the active document (object names, types and sizes) and your
selection, plus tool results (geometry data and, if used, screenshots). Your FCStd files are not
uploaded. Switch off the document summary under **Behaviour** if you prefer.

## Headless / CLI

The core runs without the GUI, which is handy for scripting, batch generation and CI:

```bash
# list profiles and tools (any Python 3.8+)
python -m cad_copilot profiles
python -m cad_copilot tools

# one-shot request with FreeCAD's interpreter, saving the result
CAD_COPILOT_ARGS='chat --prompt "a 30 mm cube with a 10 mm through hole on top" --save cube.FCStd' \
  freecadcmd -c "import cad_copilot.cli as c; c.main()"

# interactive session with a Python matching FreeCAD's version
FREECAD_LIB=/usr/lib/freecad/lib python -m cad_copilot chat --profile Ollama
```

Interactive commands: `/new`, `/undo`, `/usage`, `/save file.FCStd`, `/export file.md|file.json`, `/quit`.
`--yes` auto-approves `run_python`. `--resume conversation.json` continues a saved chat.

## Architecture

```
cad_copilot/
  llm/        provider-neutral messages + adapters (anthropic, openai_compat, gemini), stdlib HTTP/SSE
  tools/      registry + schema validation, FreeCAD context (transactions/rollback), tool modules
  agent/      agent loop, system prompt, <freecad_context> builder, session save/load
  gui/        Qt dock panel, settings dialog, main-thread executor, FreeCAD commands
  cli.py      headless runner
InitGui.py    FreeCAD add-on entry point
```

See [docs/architecture.md](docs/architecture.md) for the design (threading, history replay,
transactions) and how to add tools or providers.

## Development

```bash
python -m pytest tests --ignore=tests/freecad      # unit tests, no FreeCAD needed
python -m pytest tests/freecad                      # integration tests, run with FreeCAD's Python
```

CI (`.github/workflows/ci.yml`) runs the unit tests on Python 3.8 to 3.13. It also installs FreeCAD from
conda-forge to run the headless integration suite and a GUI smoke test. The smoke test drives the real
chat panel under Xvfb and uploads screenshots as artifacts.

## License

MIT. See [LICENSE](LICENSE).
