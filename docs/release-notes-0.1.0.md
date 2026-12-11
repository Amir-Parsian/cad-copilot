<!-- Draft release notes for the first public release. Paste into the GitHub release
     (gh release create v0.1.0 --notes-file docs/release-notes-0.1.0.md) after checking every line against
     what is actually merged at tag time, and add the launch-readiness work merged alongside it.
     Images use absolute URLs so they also show on PyPI and in the release page. -->

# CAD Copilot 0.1.0

**Say what the part should be; the copilot builds it in FreeCAD as real, editable CAD, one undo step at a
time, with the model of your choice.**

![CAD Copilot: the chat, a mounting plate in the 3D view and the commands for two picked edges](https://raw.githubusercontent.com/Amir-Parsian/cad-copilot/v0.1.0/docs/images/hero.png)

This is the first public release. CAD Copilot is an AI copilot for mechanical CAD with FreeCAD as its
engine. You describe a part ("a 120 × 80 × 10 mm aluminium plate with a 40 mm boss and four M6
counterbored holes"), and it sketches, pads, pockets, fillets, drills, assigns materials, measures and
exports through about 50 FreeCAD tools. Every step is a FreeCAD transaction: a failed feature is rolled
back and the model sees the error, and **Undo turn** reverts a whole request. The result is an ordinary
FreeCAD model with its feature tree, not a mesh.

## Highlights

- **A desktop app with FreeCAD in the background.** `cad-copilot` opens a window with projects, the chat, a
  3D view where you pick faces and edges, a design tree, a properties panel, a command ribbon for the
  selection and search (Ctrl+K). FreeCAD runs headless behind it and is restarted if it crashes.
- **Also a FreeCAD add-on**, an **MCP server** (Claude Desktop, Claude Code, Cursor, ...) and a **CLI**.
- **Bring your own model**: Anthropic Claude, OpenAI, Google Gemini, OpenRouter, Groq, DeepSeek, Mistral,
  xAI, Together, Azure OpenAI, or a local model through Ollama, LM Studio, vLLM or llama.cpp. API keys are
  kept in your settings and sent only to the provider you choose.
- **Engineering output**: dimensioned TechDraw drawings with hole callouts (PDF, SVG, DXF), DXF/SVG for
  laser and CNC cutting, STEP/IGES/BREP/STL/OBJ/3MF, ISO hole sizes M1.6 to M24, materials, mass and
  inertia, assemblies with joints, collision checks and bills of materials.
- **A benchmark** of 33 CAD tasks with geometric checks, to see which models actually build correct parts.
- **Standard library only**: it runs in FreeCAD's bundled Python (3.8+) without installing anything else.

![The drawing CAD Copilot made for that plate](https://raw.githubusercontent.com/Amir-Parsian/cad-copilot/v0.1.0/docs/images/drawing.png)

## Install

You need [FreeCAD](https://www.freecad.org/downloads.php) 0.21 or newer (1.0+ recommended) and Python 3.8+.

```bash
pip install cad-copilot       # from PyPI once it is published; until then:
pip install git+https://github.com/Amir-Parsian/cad-copilot@v0.1.0
cad-copilot                   # finds FreeCAD, starts it in the background and opens the app
```

On first start, add a model under **Settings**. `cad-copilot --check` shows which FreeCAD it found.

Inside FreeCAD, add `https://github.com/Amir-Parsian/cad-copilot` (branch `main`) as a custom repository in
the Addon Manager. See the [README](https://github.com/Amir-Parsian/cad-copilot#install-and-start) for all
options.

## Good to know

- This is a 0.x release: settings, tool names and the MCP surface may still change; the
  [changelog](https://github.com/Amir-Parsian/cad-copilot/blob/main/CHANGELOG.md) will say so.
- How well it works depends on the model. Tool-calling models with vision do best; the benchmark lets you
  compare. Check dimensions and manufacturability yourself before you make parts.
- The web server mode has no login: keep it on `127.0.0.1` or put an authenticating proxy in front of it.
- `run_python` runs code with your user's rights after you approve it.

## Thanks

Built on [FreeCAD](https://www.freecad.org) and Open CASCADE. Bug reports and benchmark results from other
models are very welcome.

**Full changelog**: [CHANGELOG.md](https://github.com/Amir-Parsian/cad-copilot/blob/v0.1.0/CHANGELOG.md)
