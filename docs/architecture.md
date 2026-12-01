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
- `export_file` refuses to overwrite files unless the model sets `overwrite=true`.
- `delete_objects` refuses to delete objects that others depend on unless asked explicitly.
- A refusal, an output cut off at `max_tokens`, or a cancelled turn always leaves a valid history.
  Tool calls in a truncated response are answered with an error instead of being run.

### Holes and standard sizes
- `tools/standards.py` holds the size tables as plain data, with their sources: coarse pitch, tap drills,
  ISO 273 clearance fits, ISO 4762 counterbores and ISO 10642 countersinks. Tools look sizes up there
  instead of letting the model guess them. Other fastener features (standard parts, drawing callouts) are
  meant to share it.
- `hole` (`tools/hole_tools.py`) follows its target's workflow. Inside a Body it adds a sketch on the face
  with one fully constrained circle per position, plus a `PartDesign::Hole`. For a Part solid it revolves
  one tool solid per hole, fuses them into a hidden `HoleTools` feature and cuts that with `Part::Cut`. Both
  record the design intent as JSON in a `CopilotHoles` string property. `resolve_spec()` turns the
  arguments into dimensions without FreeCAD, so the rules are unit-tested.
- PartDesign Hole properties differ between releases: FreeCAD 1.0 says `ThreadSize = "M3"` with fits
  `Standard/Close/Wide`, later releases `"M3x0.5"` with `Medium/Fine/Coarse`. The tool sets each
  enumeration to the first matching value from `getEnumerationsOfProperty`, and optional properties
  through `_set_if`, so one code path covers 0.21, 1.0 and later.
- Positions must lie on the face, within 0.05 mm of its plane. Face names change after every feature,
  and projecting points onto whatever face a stale name now means would drill the wrong place silently.
- Results are checked. A hole that removes no material is an error (rolled back). The tool warns when it
  finds fewer new cylindrical faces of the drill radius than holes, when a head breaks out of the face,
  or when holes overlap.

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
