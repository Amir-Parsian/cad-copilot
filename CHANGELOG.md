# Changelog

All notable changes to OpenFillet are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and this project adheres to
[Semantic Versioning](https://semver.org/spec/v2.0.0.html). Until 1.0, minor versions may change settings,
tool names and the MCP surface; such changes are listed under **Changed** or **Removed**.

## [Unreleased]

Launch-readiness work: fixes for the 15 gaps found in a review of the product.

### Added

- **One-line install**: `install.sh` (Linux, macOS) and `install.ps1` (Windows) install OpenFillet
  without root through pipx, uv or a private venv, and offer to download FreeCAD;
  `openfillet install-freecad` downloads FreeCAD's latest release for this computer and checks its
  SHA-256. Packaged for PyPI as `openfillet`, with a release workflow that publishes through Trusted
  Publishing ([docs/install.md](docs/install.md), [docs/releasing.md](docs/releasing.md)).
- **Benchmark results you can publish**: an advanced tier of tasks next to the 33 basic ones,
  `openfillet bench --table` for a Markdown pass-rate table by model ([docs/results.md](docs/results.md)),
  and a CADGenBench adapter that packages a submission without uploading it
  ([docs/cadgenbench.md](docs/cadgenbench.md)).
- **Demo film**: [`docs/demo/openfillet-demo.mp4`](docs/demo/openfillet-demo.mp4), 1 min 48 s of the
  real app: a pillow block from one sentence, changed in place, checked for milling and fixed by hand,
  drawn with a section and downloaded as STEP. `tools/demo/make_demo.py` records it again
  ([docs/launch.md](docs/launch.md#the-demo-film)).
- **First run**: a welcome screen with template cards (enclosure, bracket, flange, shaft, laser-cut
  plate, drawing, changing a STEP file), and recorded demos that replay through the real tools and
  FreeCAD with no API key ([docs/first-run.md](docs/first-run.md)).
- **Images and drawings in chat**: attach photos, sketches and PDF drawings by paperclip, paste or drop, in
  the app, the add-on (Image...) and the CLI (`--image`, `/image`) ([docs/attachments.md](docs/attachments.md)).
- **Direct editing**: properties are editable (values with units or expressions), and new tools and
  commands suppress, reorder, set the tip, re-attach sketches, and trim and offset sketch geometry
  ([docs/editing.md](docs/editing.md)).
- **Inch holes and meshes**: UNC, UNF and UNEF holes with thread depth; imported STL/OBJ/3MF/PLY meshes
  can be measured, repaired, converted to solids and edited ([docs/holes.md](docs/holes.md),
  [docs/meshes.md](docs/meshes.md)).
- **Printability and manufacturability checks** for FDM/SLA printing, CNC milling, sheet metal and
  injection moulding; the app highlights the faces of each issue ([docs/dfm.md](docs/dfm.md)).
- **Version history**: every request and command is a version of the model, with multi-level Undo and
  Redo, restore, and conversations that are kept rather than deleted ([docs/history.md](docs/history.md)).
  Retry and Edit restore the version from before the request.
- **Viewer**: view cube, grid, perspective/orthographic, section plane, on-screen measuring, and a
  resizable layout.
- **Cost control**: prices per model, a cost bar for the turn, conversation, project and day, budgets
  with a Continue button, a loop guard, prompt caching, an opt-in lean tool set, and `--max-steps` /
  `--budget` in the CLI ([docs/cost.md](docs/cost.md)).
- **Professional drawings**: detail views, centre marks and lines, tolerances and ISO 286 fits, grid
  zones, general tolerance and surface finish in the title block, notes, parts lists with balloons, and a
  layered DXF sheet with border and title block ([docs/drawings.md](docs/drawings.md)).
- **Chat**: the copilot's screenshots show under their step; copy, Retry and Edit on messages; errors are
  kept on reload; Markdown numbered lists render correctly.
- **The add-on catches up with the app**: projects, the command ribbon, an editable properties panel and
  Ctrl+K search in the FreeCAD panel ([docs/addon-panel.md](docs/addon-panel.md)).
- **Launch assets**: README screenshots and a demo animation (made by `tools/screenshots/`), this
  changelog, release notes and a launch guide ([docs/launch.md](docs/launch.md)).

### Changed

- **The project is now called OpenFillet** (it was CAD Copilot): the command is `openfillet`, the Python
  package `openfillet` and the environment variables `OPENFILLET_...`. Settings, projects and saved API keys
  from before the rename stay in use. Uninstall the old `cad-copilot` package or add-on folder yourself, and
  point MCP clients at `openfillet mcp`.
- **Consent before remote requests**: nothing is sent to a remote model service until the user allows it
  in the app; environment API keys are read only after consent, and keys are kept in the OS's secure
  storage. The default profile is a local Ollama model ([docs/addon-index.md](docs/addon-index.md)).
- `export_drawing` uses the built-in writer for PDF, SVG and DXF by default; TechDraw's own export runs
  with `renderer: "freecad"`.
- A project is locked while the app or the add-on has it open.
- Run with `--window none`, the app reports an engine that keeps stopping on standard error only; it no
  longer opens a page in the browser of a computer that nobody may be looking at.

## [0.1.0] - Unreleased

The first public release. Everything merged up to now (pull requests #1 to #18). When the tag is made, replace
"Unreleased" in this heading with the date, and add the launch-readiness work merged alongside it
(see [docs/launch.md](docs/launch.md#release-checklist)).

### Added

- **The copilot and its CAD tools** ([#1]): an agent loop that drives FreeCAD through about 50 tools (inspect,
  sketch, extrude/pad, pocket, revolve, loft, sweep, primitives, booleans, fillet, chamfer, shell,
  patterns, transforms, parameters and expressions, STEP/IGES/BREP/STL/OBJ/3MF import and export,
  screenshots, `run_python` with approval, FreeCAD API lookup). Tools detect Part versus PartDesign and
  create the matching feature. Every change runs in its own undo transaction and is rolled back if the
  feature fails or the shape is invalid; **Undo turn** reverts a whole request.
- **Providers** ([#1]): Anthropic Messages, OpenAI Chat Completions, Google Gemini and any
  OpenAI-compatible API (OpenRouter, Groq, DeepSeek, Mistral, xAI, Together, Azure OpenAI, Ollama, LM
  Studio, vLLM, llama.cpp), standard library HTTP and SSE only. Profiles can be switched mid-conversation.
- **The FreeCAD add-on** ([#1]): a chat panel docked in FreeCAD, with streaming replies, tool calls you can
  expand, settings and transcripts; a headless CLI for `freecadcmd`.
- **The web app** ([#3]): projects, uploads of STEP, IGES, BREP, STL, OBJ, 3MF, PLY and FCStd files, chat
  turns that keep running when the page is closed, and downloads of the changed model in any format
  under the uploaded file's name.
- **3D view in the web app** ([#4]): a WebGL viewer that follows every change, face and edge picking that is
  sent with the next message, standard views, and a server-side `capture_view` that renders the model
  without FreeCAD's GUI for vision models.
- **Hole tool** ([#5]): clearance, tapped, counterbored and countersunk holes for metric screws M1.6 to M24,
  sized from ISO tables ([docs/holes.md](docs/holes.md)).
- **Long conversations** ([#6]): old screenshots and tool results are trimmed and older turns summarized for
  the model as a conversation nears the context window; the transcript keeps everything.
- **Benchmark** ([#7]): 33 CAD tasks with geometric checks, record and replay of provider exchanges
  (cassettes), reports, and a manual GitHub workflow for real models ([docs/benchmark.md](docs/benchmark.md)).
- **Assemblies** ([#9]): parts as links, joints through FreeCAD's Assembly workbench, collision and
  clearance checks, bills of materials ([docs/assemblies.md](docs/assemblies.md)).
- **Materials, mass and inertia** ([#11]): a table of common metals, plastics and woods plus FreeCAD's
  material library, saved in the document; mass, centre of mass and inertia ([docs/materials.md](docs/materials.md)).
- **DXF and SVG** ([#12]): 2D drawings import as sketches; faces, sections and projections export as DXF or
  SVG for laser, waterjet, plasma and CNC-router cutting ([docs/dxf-svg.md](docs/dxf-svg.md)).
- **Engineering drawings** ([#10]): TechDraw pages on ISO sheets with a filled-in title block, first- or
  third-angle views, overall dimensions, hole callouts and positions, section views; PDF, SVG and DXF
  export, also without the GUI ([docs/drawings.md](docs/drawings.md)).
- **MCP server** ([#8]): `openfillet mcp` for Claude Desktop, Claude Code, Cursor and other MCP clients,
  headless, or in an open FreeCAD window through the add-on's MCP listener and a relay.
- **The desktop app** ([#13]): `openfillet` opens OpenFillet's own window and runs FreeCAD in the
  background as its engine; it finds FreeCAD, restarts it after a crash, and keeps the engine private to
  the session with a token.
- **Design tree** ([#15]): the model's features in the sidebar, as in FreeCAD's tree; select, highlight
  and hide objects from it.
- **Collapsible files panel** ([#14]).
- **Search (Ctrl+K)** ([#16]): commands, what the copilot can do, projects, objects and files, with typo
  tolerance.
- **Properties panel** ([#17]): the properties of a picked face, edge or object, including the parameters
  and expressions that drive it.
- **Command ribbon** ([#18]): commands for the selection (fillet, chamfer, hole, shell, extrude, pocket,
  material, colour, mass, measure, delete, view) that run as undoable steps, plus suggested requests.

### Changed

- The chat panel wraps long lines in the transcript ([#2]).

### Security

- The web server listens on `127.0.0.1` by default, checks the `Host` header and the origin of changing
  requests; the desktop app's engine also needs a per-start session token ([#3], [#13]).
- `run_python` asks before running, and file tools are confined to the project folder in the app
  ([#1], [#3]).

## [0.1.0a1] - 2026-12-15

A pre-release of 0.1.0 on PyPI: `main` as it is on this date, with everything listed above. It makes
`openfillet` installable with `pipx` and `uv` before the 0.1.0 release. The add-on's `package.xml` stays
at 0.1.0 ([docs/releasing.md](docs/releasing.md#each-release)).

[Unreleased]: https://github.com/Amir-Parsian/openfillet/compare/v0.1.0...HEAD
[0.1.0]: https://github.com/Amir-Parsian/openfillet/releases/tag/v0.1.0
[0.1.0a1]: https://github.com/Amir-Parsian/openfillet/releases/tag/v0.1.0a1
[#1]: https://github.com/Amir-Parsian/openfillet/pull/1
[#2]: https://github.com/Amir-Parsian/openfillet/pull/2
[#3]: https://github.com/Amir-Parsian/openfillet/pull/3
[#4]: https://github.com/Amir-Parsian/openfillet/pull/4
[#5]: https://github.com/Amir-Parsian/openfillet/pull/5
[#6]: https://github.com/Amir-Parsian/openfillet/pull/6
[#7]: https://github.com/Amir-Parsian/openfillet/pull/7
[#8]: https://github.com/Amir-Parsian/openfillet/pull/8
[#9]: https://github.com/Amir-Parsian/openfillet/pull/9
[#10]: https://github.com/Amir-Parsian/openfillet/pull/10
[#11]: https://github.com/Amir-Parsian/openfillet/pull/11
[#12]: https://github.com/Amir-Parsian/openfillet/pull/12
[#13]: https://github.com/Amir-Parsian/openfillet/pull/13
[#14]: https://github.com/Amir-Parsian/openfillet/pull/14
[#15]: https://github.com/Amir-Parsian/openfillet/pull/15
[#16]: https://github.com/Amir-Parsian/openfillet/pull/16
[#17]: https://github.com/Amir-Parsian/openfillet/pull/17
[#18]: https://github.com/Amir-Parsian/openfillet/pull/18
