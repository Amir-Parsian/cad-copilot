**Say what the part should be; the copilot builds it in FreeCAD as real, editable CAD, one undo step at a
time, with the model of your choice.**

![A sentence becomes a pillow-block bearing housing, which is changed, checked for milling, filleted by hand, drawn and exported](https://raw.githubusercontent.com/Amir-Parsian/openfillet/v0.1.0/docs/demo/preview.webp)

<sub>Recorded in the real app with a real FreeCAD; the model's replies are a scripted replay.
[The whole film (1 min 48 s)](https://github.com/Amir-Parsian/openfillet/blob/v0.1.0/docs/demo/openfillet-demo.mp4)</sub>

This is the first public release. OpenFillet is an AI copilot for mechanical CAD with FreeCAD as its
engine. You describe a part ("a 120 × 80 × 10 mm aluminium plate with a 40 mm boss and four M6
counterbored holes"), and it sketches, pads, pockets, fillets, drills, assigns materials, measures and
exports through 64 CAD tools. A step that fails is rolled back and the model sees the error. The result is
an ordinary FreeCAD model with its feature tree, not a mesh.

## Install

Linux and macOS:

```bash
curl -LsSf https://raw.githubusercontent.com/Amir-Parsian/openfillet/main/install.sh | sh
```

Windows (PowerShell):

```powershell
powershell -ExecutionPolicy ByPass -c "irm https://raw.githubusercontent.com/Amir-Parsian/openfillet/main/install.ps1 | iex"
```

Or with pipx or uv: `pipx install openfillet`, `uv tool install openfillet`. Then run `openfillet`.

It needs Python 3.8+ and [FreeCAD](https://www.freecad.org/downloads.php) 0.21 or newer (1.0+ recommended);
the installer offers to download FreeCAD if you don't have it. **Open sample project** on the first screen
replays a recorded demo, so you can look around without an API key.

To use it inside FreeCAD instead, add `https://github.com/Amir-Parsian/openfillet` (branch `main`) as a custom
repository in the Addon Manager. All options are in the
[README](https://github.com/Amir-Parsian/openfillet#install-and-start).

## Highlights

- **A desktop app with FreeCAD in the background**: projects, the chat, a 3D view where you pick faces and
  edges, a design tree, editable properties, a command ribbon for the selection and search (Ctrl+K).
- **Every change is a version**: undo, redo, and a history you can restore from.
- **Bring your own model**: Anthropic Claude, OpenAI, Google Gemini, OpenRouter, Groq, DeepSeek, Mistral, xAI,
  Together, Azure OpenAI, or a local model through Ollama, LM Studio, vLLM or llama.cpp. Nothing goes to a
  remote service until you allow it, and API keys are kept in your system's secure storage.
- **Photos, sketches and PDF drawings in**: attach them to a message and ask for the part.
- **Engineering output**: dimensioned drawings with sections, tolerances and hole callouts (PDF, SVG, DXF),
  DXF and SVG for laser and CNC cutting, STEP, IGES, BREP, STL, OBJ and 3MF.
- **Manufacturing checks** for 3D printing, CNC milling, sheet metal and injection moulding, shown on the
  part's faces.
- **Metric and inch holes, materials, mass and inertia, and assemblies** with joints, collision checks and
  bills of materials.
- **Also a FreeCAD add-on, an MCP server** (Claude Desktop, Claude Code, Cursor and others) **and a CLI**.
- **A benchmark** of 47 CAD tasks with geometric checks, to see which models build correct parts.
- **Python's standard library only**: no other packages are installed.

## Good to know

- This is a 0.x release: settings, tool names and the MCP surface may still change, and the
  [changelog](https://github.com/Amir-Parsian/openfillet/blob/main/CHANGELOG.md) will say so.
- How well it works depends on the model. Models with tool calling and vision do best. No benchmark results
  for real models are published yet.
- Check dimensions and manufacturability yourself before you make a part. The manufacturing checks are
  heuristics and catch common mistakes only.
- `run_python` runs code with your user's rights after you approve it.
- The project was called CAD Copilot before this release. Settings, projects and saved keys from then stay in
  use; the [changelog](https://github.com/Amir-Parsian/openfillet/blob/v0.1.0/CHANGELOG.md) says what to change.

OpenFillet is built on [FreeCAD](https://www.freecad.org) and Open CASCADE, and is not affiliated with or
endorsed by the FreeCAD project. Bug reports and benchmark results from other models are very welcome.
