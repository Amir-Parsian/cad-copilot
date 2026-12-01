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
| `drawing2d` | stdlib | 2D geometry, DXF and SVG readers and writers (no FreeCAD) |
| `tools` | `llm.types`, `drawing2d`; FreeCAD imported lazily | Registry, validation, FreeCAD tool modules |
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

### 2D drawings (DXF, SVG)
`drawing2d/` reads and writes DXF and SVG with the standard library, into one neutral entity model
(lines, counter-clockwise arcs, circles, elliptical arcs as conjugate diameters, clamped B-splines) in
millimetres with y up. `tools/io2d.py` converts between those entities and FreeCAD geometry. We don't use
FreeCAD's importers because they behave differently between versions: on FreeCAD 1.0 the C++
`Import.readDXF` fails headless, on newer versions it adds Draft layer objects to the document, and
Draft's `importSVG` places drawings differently on 1.0 and later. None of them give us layers, units
and sketch geometry consistently. Our own readers make the import identical in the panel, the CLI and
the web app, and the whole format layer is unit-tested without FreeCAD.

- **Import** joins end points within 0.01 mm exactly (lines move, arcs are refitted through the joined
  end points, spline end poles move), adds coincident constraints (up to 1000 curves; the solver is
  checked and the constraints dropped if it fails), and reports contours, gaps and the unit assumed.
  SVG parsing accepts only plain text entities (Illustrator declares some), never nested, parameter
  or external ones, so a hostile upload can't expand entities or read files. Both readers also bound
  their work: self-referencing blocks and `<use>` elements are skipped, and block and `<use>`
  expansion stops at a fixed limit, so an upload cannot stall the shared FreeCAD worker.
- **Export** maps edges into a view frame (z toward the viewer, y up) by projecting points on its
  axes, so circles stay circles. Projections rotate the shape so that frame is global XY, then use
  `TechDraw.projectEx` along +Z, whose output frame is fixed for that direction. DXF output is R12
  (`AC1009`) with `$INSUNITS = 4` because cutting software reads it most reliably; R12 has no ellipses
  or splines, so those become arcs (default) or polylines.

### Safety
- `run_python` is marked `risky`: the user approves each call, unless auto-approve is on or they chose
  "always allow in this chat".
- `export_file` and `export_2d` refuse to overwrite files unless the model sets `overwrite=true`.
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
  file keeps the first uploaded 3D file's name and, if the format matches, its extension spelling
  (DXF and SVG uploads, file kind `2d`, never become this primary file). CAD formats cannot hold
  meshes; those are listed in the `X-Omitted-Meshes` response header.
- **Security.** Changes need an `X-CAD-Copilot` request header, which other web sites cannot send
  without a CORS preflight that the server never grants. On a loopback address the `Host` header must
  be a loopback name (DNS-rebinding guard). Upload names are reduced to a plain file name, and file
  paths are checked against the project folder (symlinks resolved). Pages get a strict
  Content-Security-Policy, and the UI renders model output through an escaping Markdown subset only.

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
