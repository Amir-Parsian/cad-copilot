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
- **Web app with projects.** Create a project, upload STEP, IGES, STL, OBJ or FreeCAD files, ask the
  copilot to change them, and download the changed model as STEP, STL, FCStd and more.
- **MCP server.** Use the CAD tools from Claude Desktop, Claude Code, Cursor or another MCP client,
  either headless or in your open FreeCAD window.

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
uploaded. Switch off the document summary under **Behaviour** if you prefer. In the web app, uploaded
files stay on the server running the app; the model provider sees the same kind of summaries plus the
names of the project's files. With an MCP client, the client decides what it sends to its own model:
the tool results and, if it reads them, the document summary and the copilot's prompt.

## Web app: projects, uploads and downloads

The web app runs the copilot on a server (your own computer by default) and gives you a browser page
to work in:

1. **Create a project.** Each project holds one model, its files and its conversation.
2. **Upload CAD files.** Use the button, or drag files onto the page. STEP, IGES, BREP, STL, OBJ, 3MF,
   PLY and FreeCAD `.FCStd` files are added to the project's model straight away, so you can ask about
   them ("what is the wall thickness?") or change them ("add four M5 holes 8 mm from the corners").
3. **Download the changed model** with **Download**. The default is the format you uploaded, saved
   under the uploaded file's name (`bracket.step` comes back as `bracket.step`). The ▾ menu offers STEP,
   IGES, BREP, STL, OBJ, 3MF, PLY and FreeCAD. Files the copilot exports appear in the project's file
   list for download too.

Start it with FreeCAD's Python; FreeCAD does the CAD work on the server:

```bash
# FreeCAD's command-line interpreter (the add-on folder is on its path)
CAD_COPILOT_ARGS='serve --open' freecadcmd -c "import cad_copilot.cli as c; c.main()"

# or a Python matching FreeCAD's version
FREECAD_LIB=/usr/lib/freecad/lib python -m cad_copilot serve --open
```

Then open <http://localhost:8765/>. The server prints where it keeps projects: by default
`<FreeCAD user data>/cad_copilot/projects`, or `$CAD_COPILOT_DATA`. Options: `--port`, `--data DIR`,
`--max-upload-mb` (default 512) and `--host`.

The app reads the same settings file as the FreeCAD panel, so it uses the same model profiles and API
keys (see [Set up a model](#set-up-a-model)). Pick the model per project from the drop-down at the top;
the page marks profiles that have no key. To use a key from the environment instead, set it (for
example `ANTHROPIC_API_KEY`) before starting the server.

How it behaves:

- Every turn is saved: the model (`model.FCStd`), the uploaded files and the conversation stay in the
  project folder, and a restarted server continues where you left off. You can reload the page or close
  it mid-turn; the copilot keeps working and the page picks the turn up again.
- **Undo turn** reverts the copilot's last request. **Stop** cancels the current one.
- When the copilot wants to run Python, the page asks you first (**Run**, **Always allow in this chat**,
  **Don't run**).
- The copilot's file tools only reach the project's folder, and it cannot switch to other documents.
- STEP, IGES and BREP can't hold meshes. If the model has meshes (from STL uploads, for example), those
  downloads leave them out and the page says so. Download STL, OBJ or 3MF to include them, or ask the
  copilot to convert them to solids.

**Security.** The server has no login. By default it listens only on `127.0.0.1`, rejects requests
that name another host, and accepts changes only from its own page. Anyone who can reach it can use
your API keys, read the projects and (after the approval prompt) run Python on the server. If you
expose it with `--host 0.0.0.0` or behind a proxy, put an authenticating reverse proxy in front of it
and list the public name with `--allow-host`.

## Use from an MCP client

CAD Copilot is also an [MCP](https://modelcontextprotocol.io) server. An AI app you already use, such as
Claude Desktop, Claude Code, Cursor or another MCP client, can then model in FreeCAD with the same
tools. The client's own model does the work, so CAD Copilot's model profiles and API keys aren't used.
Tool calls get the same argument checks as in the chat panel: each change is one undo step, and a
change that fails or leaves invalid features is rolled back.

There are two ways to run it:

- **Headless.** The client starts FreeCAD in the background (`cad-copilot mcp`), without a window.
  This suits generating, inspecting and converting parts. Keep the result with `--save` or by asking
  the client to export it.
- **In your open FreeCAD window.** You start the server inside FreeCAD and watch every change happen.
  `capture_view` and `set_view` work, and the client sees what you select.

### Headless

The client starts the server, so give it FreeCAD's interpreter. With `freecadcmd` the add-on folder
is already on the path, and the options go in `CAD_COPILOT_ARGS`. With a Python that matches FreeCAD's
version, set `FREECAD_LIB` to FreeCAD's lib folder and `PYTHONPATH` to the add-on folder.

**Claude Code:**

```bash
claude mcp add --env CAD_COPILOT_ARGS="mcp --root $HOME/cad" freecad -- \
  freecadcmd -c "import cad_copilot.cli as c; c.main()"

# or with a Python matching FreeCAD's version
claude mcp add --env FREECAD_LIB=/usr/lib/freecad/lib \
  --env PYTHONPATH=$HOME/.local/share/FreeCAD/Mod/cad-copilot freecad -- \
  python3 -m cad_copilot mcp --root $HOME/cad
```

**Claude Desktop** (`claude_desktop_config.json`) and **other clients** that start stdio servers use
the same command, arguments and environment:

```json
{
  "mcpServers": {
    "freecad": {
      "command": "/usr/bin/freecadcmd",
      "args": ["-c", "import cad_copilot.cli as c; c.main()"],
      "env": {"CAD_COPILOT_ARGS": "mcp --root /home/me/cad"}
    }
  }
}
```

```json
{
  "mcpServers": {
    "freecad": {
      "command": "python3",
      "args": ["-m", "cad_copilot", "mcp", "--root", "/home/me/cad"],
      "env": {"FREECAD_LIB": "/usr/lib/freecad/lib",
              "PYTHONPATH": "/home/me/.local/share/FreeCAD/Mod/cad-copilot"}
    }
  }
}
```

Use the full path to `freecadcmd`, because clients often start servers with a minimal `PATH`. On macOS
it is `/Applications/FreeCAD.app/Contents/Resources/bin/freecadcmd`, and on Windows
`C:\Program Files\FreeCAD 1.0\bin\freecadcmd.exe`.

| Option | Effect |
|---|---|
| `--open FILE` | Open this FreeCAD document first (default: a new, empty document). |
| `--save FILE` | Save the document here when the client disconnects. |
| `--root DIR` | Keep `import_file`, `export_file` and `manage_document` inside this folder. Relative paths start there. |
| `--allow-python` | Offer `run_python`. It is off by default because it runs any code with your permissions, and only the client's approval prompt guards it. `--root` does not confine it. |
| `--disable TOOL` | Don't offer this tool (repeatable). |

To try the server, run the [MCP Inspector](https://github.com/modelcontextprotocol/inspector):
`npx @modelcontextprotocol/inspector python3 -m cad_copilot mcp`. Only protocol messages go to stdout;
FreeCAD's own output and the server's log go to stderr.

### In your open FreeCAD window

1. In FreeCAD, choose **CAD Copilot → MCP server…** (it's also in the panel's **☰** menu), then click
   **Start**. Tick *Start the MCP server when FreeCAD starts* to keep it on.
2. Copy the setup for your client from the dialog. The dialog fills in your URL and token:
   - **Claude Code** connects directly:
     `claude mcp add --transport http freecad http://127.0.0.1:8766/mcp --header "Authorization: Bearer <token>"`
   - **Other clients that connect to HTTP servers** (Streamable HTTP) need the URL and the
     `Authorization: Bearer <token>` header.
   - **Claude Desktop and other clients that only start stdio servers** use the relay
     `cad-copilot mcp --connect`. It forwards stdio to FreeCAD and runs in any Python 3.8 or newer,
     without FreeCAD:

     ```json
     {
       "mcpServers": {
         "freecad": {
           "command": "python3",
           "args": ["-m", "cad_copilot", "mcp", "--connect"],
           "env": {"PYTHONPATH": "/home/me/.local/share/FreeCAD/Mod/cad-copilot"}
         }
       }
     }
     ```

     Without a file name, `--connect` uses the connection file that FreeCAD wrote most recently. The
     dialog's version names the file.

Start FreeCAD and the server before the client connects. If you start them later, reconnect the client
(for example with `/mcp` in Claude Code). `run_python` is offered only if you tick *Offer run_python*
in the dialog.

**Security.** The server listens only on `127.0.0.1`, and every request must carry the token. It also
refuses requests from web pages and requests for other host names. The URL and token are stored in
`<FreeCAD user data>/cad_copilot/mcp.json` with owner-only permissions. The token stays the same when
FreeCAD restarts, so client setups keep working. To get a new token, delete the file and start the
server again.

### What the client gets

- **Tools**: the same names, descriptions and input schemas the chat panel uses. Read-only tools are
  marked `readOnlyHint`. `delete_objects`, `run_python`, `export_file` and `manage_document` (the last
  two can overwrite files) are marked `destructiveHint`.
- **Resource** `freecad://context`: the summary of the document and your selection that the chat panel
  attaches to every message. Clients don't receive it automatically, so the server's instructions ask
  the model to read it first.
- **Prompt** `cad_copilot`: the copilot's modelling guidance, including your custom instructions from
  **Behaviour**.
- **Protocol versions**: 2024-11-05 to 2025-11-25 (with the `initialize` handshake) and 2026-07-28
  (stateless, with `server/discover`).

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
`serve` starts the [web app](#web-app-projects-uploads-and-downloads), and `mcp` starts the
[MCP server](#use-from-an-mcp-client).

## Architecture

```
cad_copilot/
  llm/        provider-neutral messages + adapters (anthropic, openai_compat, gemini), stdlib HTTP/SSE
  tools/      registry + schema validation, FreeCAD context (transactions/rollback), tool modules
  agent/      agent loop, system prompt, <freecad_context> builder, session save/load
  gui/        Qt dock panel, settings dialog, main-thread executor, FreeCAD commands
  web/        web app: project store, FreeCAD worker + chat turns, HTTP/SSE server, browser UI
  mcp/        MCP server: protocol, stdio transport, Streamable HTTP for the GUI, --connect relay
  cli.py      headless runner, `serve` and `mcp`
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
chat panel under Xvfb, then an MCP client drives the same FreeCAD window; screenshots are uploaded as
artifacts. The MCP Inspector checks `cad-copilot mcp` as a reference client.

## License

MIT. See [LICENSE](LICENSE).
