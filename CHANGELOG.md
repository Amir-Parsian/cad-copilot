# Changelog

All notable changes to CAD Copilot are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and this project adheres to
[Semantic Versioning](https://semver.org/spec/v2.0.0.html). Until 1.0, minor versions may change settings,
tool names and the MCP surface; such changes are listed under **Changed** or **Removed**.

## [Unreleased]

Nothing yet. Changes merged after 0.1.0 is tagged go here.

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
- **MCP server** ([#8]): `cad-copilot mcp` for Claude Desktop, Claude Code, Cursor and other MCP clients,
  headless, or in an open FreeCAD window through the add-on's MCP listener and a relay.
- **The desktop app** ([#13]): `cad-copilot` opens CAD Copilot's own window and runs FreeCAD in the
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

[Unreleased]: https://github.com/Amir-Parsian/cad-copilot/compare/v0.1.0...HEAD
[0.1.0]: https://github.com/Amir-Parsian/cad-copilot/releases/tag/v0.1.0
[#1]: https://github.com/Amir-Parsian/cad-copilot/pull/1
[#2]: https://github.com/Amir-Parsian/cad-copilot/pull/2
[#3]: https://github.com/Amir-Parsian/cad-copilot/pull/3
[#4]: https://github.com/Amir-Parsian/cad-copilot/pull/4
[#5]: https://github.com/Amir-Parsian/cad-copilot/pull/5
[#6]: https://github.com/Amir-Parsian/cad-copilot/pull/6
[#7]: https://github.com/Amir-Parsian/cad-copilot/pull/7
[#8]: https://github.com/Amir-Parsian/cad-copilot/pull/8
[#9]: https://github.com/Amir-Parsian/cad-copilot/pull/9
[#10]: https://github.com/Amir-Parsian/cad-copilot/pull/10
[#11]: https://github.com/Amir-Parsian/cad-copilot/pull/11
[#12]: https://github.com/Amir-Parsian/cad-copilot/pull/12
[#13]: https://github.com/Amir-Parsian/cad-copilot/pull/13
[#14]: https://github.com/Amir-Parsian/cad-copilot/pull/14
[#15]: https://github.com/Amir-Parsian/cad-copilot/pull/15
[#16]: https://github.com/Amir-Parsian/cad-copilot/pull/16
[#17]: https://github.com/Amir-Parsian/cad-copilot/pull/17
[#18]: https://github.com/Amir-Parsian/cad-copilot/pull/18
