# Architecture

```
            ┌──────────────── FreeCAD GUI thread ────────────────┐
 user ─────▶│ CopilotPanel (Qt dock)                              │
            │   │ send() starts a worker thread                   │
            │   ▼                                                 │
            │ MainThreadExecutor ◀── tool calls / approval ──┐    │
            │   │ runs FreeCAD code here                     │    │
            └───┼────────────────────────────────────────────┼────┘
                ▼                                            │
          FreeCADContext ── transactions, recompute,         │
          (tools/fc.py)     rollback on invalid features     │
                                                             │
            ┌──────────── worker thread ─────────────────────┴───┐
            │ Agent.run()  (agent/agent.py)                      │
            │   loop: provider.generate() ─▶ tool calls ─▶ results│
            │   events ─▶ EventBridge (Qt signal) ─▶ panel        │
            └────────────────────┬───────────────────────────────┘
                                 ▼
                    Provider adapter (llm/)  ── HTTPS/SSE ──▶ LLM API
```

## Layers

| Layer | Depends on | Notes |
|---|---|---|
| `llm` | stdlib | Neutral `Message` model; one adapter per wire protocol |
| `tools` | `llm.types`; FreeCAD imported lazily | Registry, validation, FreeCAD tool modules |
| `agent` | `llm`, `tools` | UI-agnostic loop with event callbacks and an executor hook |
| `gui` | everything; Qt | Panel, settings, commands |
| `web` | `agent`, `tools`; stdlib HTTP | Projects, uploads/downloads, chat over Server-Sent Events, browser UI |
| `cli` | `agent`, `web` | Headless runner, `serve` |

Only `gui` imports Qt, and nothing imports FreeCAD at module import time. So everything except the GUI
can be unit-tested with plain Python.

## Key design decisions

### Zero dependencies
FreeCAD ships its own interpreter (AppImage, Windows installer, macOS bundle), and installing packages
into it is fragile. The HTTP client (`llm/http.py`) uses `urllib` and handles SSE streaming, retries with
back-off (honouring `retry-after` and `x-should-retry`), proxies via the standard environment variables,
custom CA bundles (`CAD_COPILOT_CA_BUNDLE`, or `certifi` if present) and cancellation. Cancelling closes
the socket from the UI thread.

### Append-only history with raw replay
`Agent.messages` is only ever appended to. Each assistant message keeps the provider's raw payload in
`Message.raw`. When the next request goes to the same provider, that payload is sent back unchanged. This
keeps:

- Anthropic thinking blocks and their signatures valid, and prompt caching effective (a top-level
  `cache_control` caches the growing conversation);
- Gemini thought signatures attached to function calls.

If you switch to a different provider mid-conversation, adapters rebuild the turn from the neutral
blocks (text plus tool calls) and drop provider-specific reasoning state.

### Portable tool schemas
Tool schemas use only what every provider accepts: no type unions, no free-form objects (the registry
enforces this). Gemini gets an automatically reduced OpenAPI-subset copy. Arguments are validated and
leniently coerced before a tool runs: numeric strings, JSON-encoded arrays, a single value where a list
was expected, case-insensitive enums. Different models make different small mistakes, so this keeps
tools simple and models on track.

### Transactions and rollback
`FreeCADContext.invoke()` wraps every tool marked `mutates=True`:

1. snapshot invalid objects and visibility;
2. `doc.openTransaction("Copilot: <tool>")`;
3. run the tool and recompute;
4. if new objects are invalid or the tool raised, `abortTransaction()`, restore visibility and report the
   error to the model;
5. otherwise commit, and record the transaction for "Undo turn".

The model can therefore experiment safely, and the user gets one Ctrl+Z step per AI action.

### Threading
FreeCAD isn't thread-safe. The agent runs in a worker thread so the UI stays responsive during network
calls. Every FreeCAD interaction (building the context, running tools, approval dialogs) goes through
`MainThreadExecutor.call()`, which posts the job to the Qt main thread and blocks the worker until it
finishes. UI updates travel the other way through a queued Qt signal (`EventBridge`).

### Safety
- `run_python` is marked `risky`: the user approves each call, unless auto-approve is on or they chose
  "always allow in this chat".
- `export_file` and `export_drawing` refuse to overwrite files unless the model sets `overwrite=true`.
- `delete_objects` refuses to delete objects that others depend on unless asked explicitly.
- A refusal, an output cut off at `max_tokens`, or a cancelled turn always leaves a valid history.
  Tool calls in a truncated response are answered with an error instead of being run.

## Web app

```
 browser ── JSON / uploads / SSE ──▶ ThreadingHTTPServer (web/server.py)   one thread per request
                                          │
                                          ▼
                                    ProjectService (web/service.py)
                                     │ projects ──▶ ProjectStore (web/store.py): folders on disk
                                     │ chat turn ──▶ Agent.run() in a turn thread
                                     ▼
                            FreeCADWorker  ◀── every FreeCAD call, queued
                            (main thread)      opens + activates the project's document first
```

- **One project, one document.** `<data>/<id>/model.FCStd` is the project's model; it is opened on
  first use, saved after every turn, upload and undo, and reopened after a restart. Uploads live in
  `files/`, which is also the copilot's `file_root`: `import_file` and `export_file` resolve paths
  there and refuse anything outside it. `manage_document` is not offered, so the copilot cannot
  switch away from the project's document.
- **One FreeCAD thread.** `serve()` binds the `FreeCADWorker` to the main thread and runs HTTP in a
  background thread. Every FreeCAD job (agent tool calls, the `<freecad_context>` builder, imports,
  exports, saves) is queued to it. Before a project's job runs, its document becomes
  `App.ActiveDocument`, so tools see the right model even with several projects busy at once. The
  approval prompt is the exception: it waits for the browser on the turn's own thread, so a pending
  approval never blocks other projects.
- **Turns are event logs.** `start_turn` returns a turn id at once; the agent's events are recorded in
  a `Turn` and streamed as Server-Sent Events with sequence ids. A browser that reconnects (or
  reloads) replays from where it stopped (`Last-Event-ID`). The saved conversation uses the session
  format from `agent/session.py`, and `transcript_entries` turns it back into the page's rows.
- **Downloads** export the visible top-level shapes to a temporary file (`saveCopy` for FCStd). The
  file keeps the first uploaded file's name and, if the format matches, its extension spelling. CAD
  formats cannot hold meshes; those are listed in the `X-Omitted-Meshes` response header.
- **Drawings** that the copilot exports (`.pdf`, `.svg`, `.dxf`) are project files of kind
  `drawing`: they are listed but never imported, and never become the download's name. The page
  previews SVG drawings through an `<img>`, so a drawing cannot run scripts; file downloads also carry
  a sandboxing Content-Security-Policy.
- **Security.** Changes need an `X-CAD-Copilot` request header, which other web sites cannot send
  without a CORS preflight that the server never grants. On a loopback address the `Host` header must
  be a loopback name (DNS-rebinding guard). Upload names are reduced to a plain file name, and file
  paths are checked against the project folder (symlinks resolved). Pages get a strict
  Content-Security-Policy, and the UI renders model output through an escaping Markdown subset only.

## Drawings (TechDraw)

`create_drawing`, `add_dimensions`, `add_section_view`, `export_drawing` and `get_drawing_info` make
2D drawings with TechDraw ([user guide](drawings.md)). They are split over four modules:

| Module | What it does | Needs FreeCAD |
|---|---|---|
| `drawing_sheet.py` | sheet sizes and scales, title-block template, view layout, dimension drawing, SVG and PDF writer | no |
| `drawing_geometry.py` | view edges and vertices, 3D-to-view mapping, hole detection and callouts, waiting for projections | inside functions |
| `drawing_pages.py` | page settings, layout of a page's views, dimension placement, automatic dimensions, built-in page renderer | inside functions |
| `drawing_tools.py` | the tools | inside functions |

Design decisions, and the TechDraw behaviour behind them (checked on FreeCAD 1.0 and 26.3):

- **Our own template.** TechDraw's bundled templates have different file names, folders and fields
  in every release (1.0 keeps them in one folder, 26.x in `ISO/` and `ASME/`), and there are no A3 to
  A0 portrait sheets. `drawing_sheet.template_svg()` generates the frame and title block for any
  size, orientation and projection, with fixed `freecad:editable` field names. The same code draws
  the title block for the built-in writer, so the panel and the web app produce the same sheet.
- **Our own layout.** TechDraw's auto-distribution of a projection group does nothing without the
  GUI on FreeCAD 1.0 (every view lands on the group's centre). The group's `AutoDistribute` is
  turned off and `layout_views()` places the views: the orthographic views around the front view
  by first- or third-angle rules, then the isometric and section views in the free space beside the
  title block, at the largest standard scale that fits. Each view has margins for its dimensions.
- **Settings on the page.** The sheet, projection, scale mode and each view's role and margins are
  stored as JSON in a hidden `CopilotDrawing` property of the page, so they are saved in the FCStd
  file and undone with the rest of the transaction.
- **Waiting for projections.** TechDraw runs hidden-line removal in a Qt thread (FreeCAD 1.0, and
  the GUI) and hands the result over through the Qt event loop. Until then a view keeps its old
  edges, rescaled to its new scale. `settle()` therefore creates a `QCoreApplication` in a headless
  FreeCAD that lacks one, pumps events (without user input), and waits until each view's drawn
  size matches the size predicted from the model (or, if it cannot be predicted, until its edges
  stop changing). FreeCAD 26.x computes views synchronously when there is no Qt application.
- **Managed dimensions.** Dimensions reference view edges and vertices (`References2D`), so
  TechDraw, the GUI and the DXF writer all use them. Dimensions the copilot places carry the side
  of the view they belong to (`CopilotPlace`) and what they measure (`CopilotRole`, used to avoid
  duplicates). Each `add_dimensions` call stacks them again by size, recomputes the margins and
  lays the page out again.
- **Exports.** DXF comes from `TechDraw.writeDXFPage`, which works without the GUI. PDF and SVG come
  from `TechDrawGui` when the GUI runs: the page's window is opened first (exporting a page that was
  never opened crashes FreeCAD 26.x), and the previously active window (usually the 3D view, which
  `capture_view` needs) is activated again. Headless, `render_page()` redraws the page from the
  projected edges and `to_svg()` / `to_pdf()` write it. The PDF writer covers what drawings need:
  lines, Bezier curves, filled arrowheads and Helvetica text in WinAnsi encoding. Symbols that
  fonts may lack (⌴ ⌵ ↧) are drawn as lines.
- **Context.** Pages appear in `<freecad_context>` and `get_document_info` as one line each
  ("A3 sheet, 1:1, 4 views, 12 dimensions"); their views, dimensions and templates are left out.

## Adding a tool

Create a module in `cad_copilot/tools/` (or add to an existing one) and register it in
`tools/__init__.py`:

```python
from .fc import FreeCADContext
from .registry import ToolRegistry, num, string


def register(reg: ToolRegistry) -> None:
    @reg.tool(
        "scale_object",
        "Scale an object uniformly into a new static copy.",
        {"object": string("Object name or label."), "factor": num("Scale factor.", minimum=0.0001)},
        required=["object", "factor"],
        mutates=True,          # runs in an undo transaction with rollback
        category="modify",
    )
    def scale_object(ctx: FreeCADContext, a):
        obj = ctx.get_shape_obj(a["object"])
        new = ctx.active_doc().addObject("Part::Feature", obj.Name + "_scaled")
        new.Shape = obj.Shape.scaled(a["factor"])
        return {"created": ctx.describe(new, detail=True)}
```

Guidelines:

- Return compact, factual data (sizes, volumes, names). That is how the model verifies its work.
- Raise `ToolError("...")` for expected problems, with a message that tells the model how to fix the
  call.
- Accept object names *or* labels (`ctx.get`), and sub-elements as `Face3` / `Edge7`.
- Set `risky=True` for anything that can cause harm outside the document; `requires_gui=True` for view
  operations.

## Adding a provider

Subclass `llm.base.Provider` and implement `generate(request, on_event, cancel)` and `list_models()`.
Convert `Message` lists to the wire format (use `Message.raw_for(self.kind)` to replay your own turns
unchanged) and return a `ChatResponse` whose assistant message stores the raw payload. Register the kind
in `llm/__init__.py:create_provider` and, optionally, add presets in `llm/presets.py`. Write tests with
the `FakeHttp` fixture from `tests/conftest.py`.
