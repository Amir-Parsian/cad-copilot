# Run CAD Copilot as an MCP server

**Branch:** `feature/mcp-server` · **Area:** new `cad_copilot/mcp/`, CLI, GUI · **Size:** medium
(suggested as 2 PRs) · **Related:** `feature/model-benchmark`

## Problem

The 36 CAD tools are only available through the built-in agent loop (FreeCAD panel, CLI and web
app). Many users already work in an MCP client, such as Claude Desktop, Claude Code, Cursor or other
IDE agents, and would like that client to drive FreeCAD. The tool layer is already a good fit: the
registry produces portable JSON schemas, validates and coerces arguments, and wraps every change in
an undo transaction with rollback. The missing piece is a transport.

## Goal

`cad-copilot mcp` exposes the tool registry to any MCP client with the same validation,
transactions, rollback and safety rules. The project stays standard-library only.

## Proposed design

### PR 1: headless stdio server

- New module `cad_copilot/mcp/server.py`: JSON-RPC 2.0 over stdio (newline-delimited messages, per
  the MCP stdio transport).
- Methods:
  - `initialize`: negotiate `protocolVersion` as the current MCP spec describes (accept the client's
    version if supported, otherwise answer with the newest one implemented). Reply with
    `capabilities: {tools: {}, resources: {}}` and `serverInfo` (name and `__version__`).
  - `notifications/initialized` and `ping`.
  - `tools/list`: built from `ToolRegistry.specs(gui_available=ctx.gui_available)`. Add tool
    `annotations`: `readOnlyHint` for tools without `mutates`, `destructiveHint` for
    `delete_objects` and `run_python`, and a `title`.
  - `tools/call`: runs `registry.execute(call, ctx)` through an executor. Map `TextBlock` to
    `{"type": "text"}` and `ImageBlock` to `{"type": "image", "data", "mimeType"}`. Map `is_error`
    to `isError: true`.
  - `resources/list` and `resources/read`: `freecad://context` returns the `<freecad_context>` text
    from `document_context()`, because MCP clients don't get it injected per message.
  - Optional: `prompts/list` with the copilot's system prompt (`build_system_prompt`) as a prompt
    named `cad_copilot`, so clients can load the CAD guidance.
  - Unknown methods return `-32601`. Malformed JSON returns `-32700`.
- **Keep stdout clean.** FreeCAD prints to stdout on import and during operations. Before writing
  any protocol message, keep the real stdout for protocol output and redirect `sys.stdout` and the
  FreeCAD console to stderr. A stray print breaks the client, which makes this the most likely bug.
- Safety:
  - `run_python` is not listed unless `--allow-python` is given. MCP clients have their own approval
    UI, but code runs inside the user's FreeCAD and file system.
  - `--root DIR` sets `ctx.file_root`, so `import_file` and `export_file` stay inside a folder, using
    the same sandbox as the web app (`io_tools.resolve_in_root`).
- CLI (`cad_copilot/cli.py`): a `mcp` subcommand with `--open FILE`, `--save FILE` (save on exit),
  `--root`, `--allow-python` and `--disable TOOL`. It works through `freecadcmd` (`CAD_COPILOT_ARGS`)
  and through `python -m cad_copilot mcp` with `FREECAD_LIB`, like `chat`.

### PR 2: connect to the running FreeCAD GUI

Users often want to watch the changes in their open FreeCAD window.

- The add-on can start a loopback-only listener from the GUI (a menu item, off by default), using
  Streamable HTTP or a simple line protocol. Tool calls run on the Qt main thread through
  `MainThreadExecutor` (`cad_copilot/gui/bridge.py`), so `capture_view`, `set_view` and the user's
  selection all work.
- `cad-copilot mcp --connect` is a stdio shim that relays to that listener, for clients that only
  launch stdio servers.
- Authentication: a random token written to a file in FreeCAD's user data folder with owner-only
  permissions (as `config.json` is). The shim reads it. Bind to `127.0.0.1` only.

### Documentation

Add a README section "Use from an MCP client" with configuration snippets for Claude Desktop, Claude
Code (`claude mcp add ...`) and a generic client, for both `freecadcmd` and `FREECAD_LIB` setups.

## Acceptance criteria

- [ ] In headless mode, `tools/list` returns every tool except `capture_view` and `set_view` (and
      `run_python` without `--allow-python`), with the same schemas the agent uses.
- [ ] The MCP Inspector can list tools and call `create_primitive` and then `measure`.
- [ ] Only protocol messages appear on stdout. Logs and FreeCAD output go to stderr.
- [ ] A failing tool returns `isError: true` with the message. A change that leaves invalid features
      is rolled back.
- [ ] `--root` confines file tools. Paths outside it fail with the existing message.
- [ ] PR 2: an MCP client drives the open FreeCAD GUI, and `capture_view` returns an image.

## Tests

- Unit tests (no FreeCAD): drive the JSON-RPC loop with in-memory streams and a fake registry and
  context. Cover the handshake, list, call (success, `ToolError`, unexpected exception), image
  results, unknown method, malformed JSON, and stdout hygiene.
- FreeCAD test: start `python -m cad_copilot mcp` as a subprocess, then initialize, call
  `create_primitive` and check the reply.

## Open questions

- Should PR 2 use Streamable HTTP directly, so clients that support it need no shim?

## Project conventions (apply to every PR on this branch)

- `cad_copilot/` uses only the Python standard library, because it runs inside FreeCAD's bundled
  Python. It must keep working on Python 3.8.
- Nothing imports FreeCAD at module import time. Tools reach it through `FreeCADContext`
  (`cad_copilot/tools/fc.py`), so everything except the GUI can be unit-tested with plain Python.
- Tool schemas stay within the portable subset that `cad_copilot/tools/registry.py` enforces (no
  union types, no free-form objects), so every provider accepts them. Tools return compact, factual
  data the model can verify, and raise `ToolError` with a message that tells the model how to fix the
  call.
- Tools that change the document set `mutates=True`: each call becomes one undo step and is rolled
  back automatically if it fails or leaves invalid features. Anything that can cause harm outside the
  document sets `risky=True`, so the user approves it.
- Unit tests go in `tests/` and run without FreeCAD (use `FakeHttp` from `tests/conftest.py` and the
  fakes in `tests/test_web.py`). Integration tests go in `tests/freecad/`; CI runs them on FreeCAD 1.0
  and on the latest release. `python -m pyflakes cad_copilot InitGui.py` must pass.
- Update `README.md` and `docs/architecture.md` for user-visible or architectural changes.
- This file describes the work. In the PR that completes it, delete the file or turn it into user
  documentation.
