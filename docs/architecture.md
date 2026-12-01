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
| `mcp` | `agent` (context, prompt), `tools`; stdlib HTTP | MCP protocol, stdio transport, Streamable HTTP endpoint, `--connect` relay |
| `cli` | `agent`, `web`, `mcp` | Headless runner, `serve`, `mcp` |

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
- The MCP server offers `run_python` only when the user turns it on (`--allow-python`, or *Offer
  run_python* in FreeCAD), because MCP clients approve tool calls in their own UI.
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
- **Security.** Changes need an `X-CAD-Copilot` request header, which other web sites cannot send
  without a CORS preflight that the server never grants. On a loopback address the `Host` header must
  be a loopback name (DNS-rebinding guard). Upload names are reduced to a plain file name, and file
  paths are checked against the project folder (symlinks resolved). Pages get a strict
  Content-Security-Policy, and the UI renders model output through an escaping Markdown subset only.

## MCP server

```
 MCP client ── stdio ──▶ cad-copilot mcp ─▶ McpServer ─▶ registry.execute ─▶ FreeCADContext (headless)
                         (FreeCAD in this process, one thread)

 MCP client ── stdio ──▶ cad-copilot mcp --connect ──┐   relay: no FreeCAD needed
                                                     ▼
 MCP client ── Streamable HTTP (127.0.0.1, token) ──▶ McpHandler threads (FreeCAD GUI, mcp/http.py)
                                                     │ McpServer
                                                     ▼
                                    MainThreadExecutor ─▶ registry.execute ─▶ FreeCADContext (GUI)
```

- **One protocol object, several transports.** `McpServer` (`mcp/server.py`) maps JSON-RPC messages to
  the tool registry and knows nothing about transports. `serve_stdio` feeds it newline-delimited
  messages. In the GUI, `mcp/http.py` serves it as Streamable HTTP. Tool calls go through
  `ToolRegistry.execute`, the same path the agent uses, so MCP clients get the same validation and
  coercion, undo transactions, rollback and error texts. A `ToolError` or an unexpected exception
  becomes a result with `isError: true`. An unknown or hidden tool is a JSON-RPC `-32602` error, and its
  message says why the tool is hidden.
- **What is offered.** `tools/list` is `registry.specs(gui_available=...)` without `risky` tools, unless
  `--allow-python` (or the GUI's *Offer run_python*) is set, so the input schemas are the agent's.
  Annotations come from the tool flags: tools without `mutates` are `readOnlyHint`, except a few that
  change state outside an undo transaction (`CHANGES_STATE`). The `freecad://context` resource is
  `document_context()`, because clients don't get it attached to messages. The `cad_copilot` prompt is
  `build_system_prompt()` with an MCP note.
- **Dual-era protocol.** Legacy clients (2024-11-05 to 2025-11-25) open with `initialize`, which
  negotiates the version: the client's if supported, otherwise the newest legacy one. Modern clients
  (2026-07-28) send no handshake. Each request carries `_meta` with its protocol version and client
  capabilities, results carry `resultType` and, for lists, `ttlMs`/`cacheScope`, and `server/discover`
  describes the server. Legacy clients get exactly the legacy result shapes, because the official SDK
  validates some of them strictly (a legacy `ping` result must be `{}`). The server keeps no per-connection state, so both eras are served by the same
  object, and over HTTP no sessions are needed. Modern HTTP requests must mirror the body in the
  `MCP-Protocol-Version`, `Mcp-Method` and `Mcp-Name` headers.
- **Stdout belongs to the protocol.** FreeCAD writes to stdout when it is imported and while it works:
  `freecadcmd` routes its console there, and OpenCascade prints STEP statistics from C++. Before
  FreeCAD is imported, `claim_stdout()` duplicates file descriptor 1 for protocol output, then points
  descriptor 1 (and `sys.stdout`) at stderr. Python prints, the FreeCAD console and C++ output all end
  up in the client's log instead of corrupting the stream.
- **Headless lifecycle.** `cad-copilot mcp` handles one message at a time on the main thread, which is
  also the FreeCAD thread. It exits when stdin closes, or on SIGTERM (raised as a `BaseException`, so a
  tool in progress is rolled back rather than reported as a tool error), and then saves to `--save`.
  `--root` sets `FreeCADContext.file_root`, the web app's sandbox: `import_file`, `export_file` and
  `manage_document` open/save resolve paths inside it.
- **GUI listener.** `gui/mcp_listener.py` starts a `ThreadingHTTPServer` on 127.0.0.1 in a daemon
  thread. Request threads run every tool call and context read through `MainThreadExecutor`, so FreeCAD
  is only touched on the Qt main thread, and calls from several clients (and the chat panel) run one at
  a time. The listener has its own `FreeCADContext(gui=True)`, so the panel's *Undo turn* is unaffected.
  Requests need `Authorization: Bearer <token>`. `Host` must be a loopback name, and an `Origin` header,
  if present, must be a loopback origin. The URL and the token go to
  `<FreeCAD user data>/cad_copilot/mcp.json`, written with mode 0600. The token is reused across
  restarts.
- **Relay.** `cad-copilot mcp --connect` (`mcp/connect.py`) reads that file for every message, so it
  follows FreeCAD restarts. It posts each message with the token and the mirrored headers, and writes
  the replies to stdout. When FreeCAD can't be reached, a request gets a JSON-RPC error that tells the
  user what to do. The relay only sends the token to 127.0.0.1.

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
