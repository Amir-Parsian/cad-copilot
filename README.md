# CAD Copilot for FreeCAD

An AI copilot harness for [FreeCAD](https://www.freecad.org). Describe a part in plain language, and the
copilot builds or changes it in your open document through FreeCAD tools. It sketches, extrudes,
pockets, fillets, applies booleans, assigns materials, measures mass and exports, and it makes
dimensioned 2D drawings (PDF, SVG, DXF). Every step is one undo step, and it can check its own work by
measuring the geometry and looking at the 3D view.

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
- **50 CAD tools**:
  - inspect: document overview, object details, topology with geometric filters (for example "top
    edges"), selection, measure, geometry check, mass properties (mass, centre of mass, inertia)
  - materials: a built-in table of common metals, plastics and woods, plus FreeCAD's own material
    library on FreeCAD 1.0+, saved in the document
  - create: primitives, sketches with constraints, extrude/pad, pocket, revolve/groove, loft, sweep,
    PartDesign bodies
  - modify: booleans, fillet, chamfer, shell, linear/polar/mirror patterns, move/rotate, copy, delete
  - holes: clearance, tapped, counterbored and countersunk holes for metric screws (M1.6 to M24), with
    sizes from ISO tables. See [docs/holes.md](docs/holes.md).
  - parametric: parameter spreadsheets and expressions
  - assemblies: add parts as links, mate them with joints (FreeCAD's Assembly workbench), check for
    collisions and clearances, bill of materials
  - files: STEP, IGES, BREP, STL, OBJ and 3MF import/export
  - 2D: DXF and SVG drawings import as sketches; faces, sections and projections export as DXF or SVG
    for laser, waterjet, plasma and CNC-router cutting (see [2D drawings](docs/dxf-svg.md))
  - drawings: dimensioned engineering drawings (TechDraw) on ISO sheets with a filled-in title block,
    views in first- or third-angle projection, overall dimensions, hole callouts and positions,
    section views; exported as PDF, SVG and DXF, also without the GUI ([guide](docs/drawings.md))
  - view: screenshots for vision models (rendered on the server when FreeCAD runs without its GUI)
  - escape hatch: `run_python` (asks for your approval) and `inspect_api` for FreeCAD API lookup
- **Works with both FreeCAD workflows.** Tools detect Part (CSG) versus PartDesign (Body and feature
  chain) and create the right feature type.
- **Safe by construction.** Each change runs in its own undo transaction ("Copilot: fillet"). If a
  feature fails or ends up invalid, the change is **rolled back** and the model sees the error, so it
  can retry. "Undo turn" reverts everything from the last request.
- **Context-aware.** Each message carries a compact summary of the document and your current selection,
  so "fillet the selected edges by 2 mm" works.
- **Multiple model profiles.** Switch models mid-conversation; the history converts between providers.
- **Long conversations keep working.** When a conversation nears the model's context window, the copilot
  trims old screenshots and tool results and then summarizes older turns, for the model only. The
  transcript keeps everything. See [Long conversations](#long-conversations).
- **Headless CLI** for scripting and batch generation with `freecadcmd`.
- **Web app with projects.** Create a project, upload STEP, IGES, STL, OBJ, FreeCAD, DXF or SVG files,
  ask the copilot to change them, and download the changed model as STEP, STL, FCStd and more. The page shows
  the model in a 3D view that follows every change, and you can pick faces and edges there to tell the
  copilot what "these edges" are.
- **Benchmark.** 33 CAD tasks with geometric checks show which models actually build correct parts, and
  catch regressions after prompt or tool changes.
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
FreeCAD 0.21 or newer (1.0+ recommended; assembly joints need 1.0+).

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
- *"Add four M3 mounting holes 5 mm from each corner of the base, counterbored for socket head screws."*
- *"Add an M5 tapped hole, 10 mm deep, in the middle of the top face."*
- *"Fillet the selected edges with 1.5 mm."* (select edges in the 3D view first)
- *"Make the wall thickness a parameter so I can change it later."*
- *"What is the volume and mass of this part in aluminium?"*
- *"Make the bracket 6082 aluminium and the bolts stainless, then give me the assembly's mass, centre
  of mass and inertia."*
- *"Assemble the housing, bearing and shaft: bearing flush in the housing bore, shaft through the
  bearing. Then check for collisions and write a bill of materials to bom.csv."* (see
  [Assemblies](docs/assemblies.md))
- *"Export the body as STEP and STL to ~/exports."*
- *"Import outline.dxf, pad it 3 mm and add the holes."* / *"Export the top face as DXF for laser cutting."*
- *"Make an A3 drawing with front, top, right and iso views, dimensions and hole callouts, and export
  it as PDF and DXF."* See [engineering drawings](docs/drawings.md).

Tips:

- Check **Attach view** to send a screenshot of the 3D view with your message (vision models only).
  The copilot can also take its own screenshots to verify results.
- **Undo turn** reverts every change from the last request. **Ctrl+Z** undoes one copilot step at a time.
- `run_python` asks for approval before running. Choose *Always allow in this chat* or enable
  auto-approve in **Behaviour**.
- **Behaviour → Custom instructions** adds house rules to the system prompt, for example *"Always use
  PartDesign. Default fillet 0.5 mm."*
- From the **☰** menu you can export a transcript to Markdown, or save and load conversations as JSON.
  **☰ → Compact conversation** summarizes the conversation so far for the model; see
  [Long conversations](#long-conversations).

### Long conversations

Every request sends the conversation to the model, and models have a limit on how much they can read at
once (the *context window*). When a request would use more than 70% of it (after leaving room for the
reply), the copilot compacts the conversation, cheapest step first:

1. it replaces screenshots in tool results older than the last 6 turns with a short note;
2. it drops the document summaries (`<freecad_context>`) from all but your latest message;
3. it shortens long tool results older than the last 6 turns to their start and end;
4. if that is not enough, it asks the model (one extra request without tools) to summarize the older turns
   into a note: goal, objects and their roles, decisions and parameters, your preferences and open issues.

Only what is sent to the model changes. The panel, the web page, exported transcripts and saved
conversations keep the whole history, and a saved conversation remembers its compaction. Compaction
happens in steps, not on every request, so prompt caching keeps working between them. If the provider
still answers that the conversation is too long, the copilot compacts harder and retries once.

Settings (**☰ → Settings… → Behaviour**): turn automatic compaction off, change how many recent turns stay
verbatim and the share of the context window that triggers it, and pick a cheaper model for the summaries
(*Summarize with*). Each profile has a **Context window** field: *Automatic* uses the known size for the
model (or 128k tokens, adjusted when a provider reports its real limit). Set a smaller value to compact
earlier and keep each request cheaper; for local models, set it to the server's context length (for
example Ollama's `num_ctx`). The web app reads the same settings from `config.json`: `context_management`,
`keep_recent_turns`, `compact_threshold` (0.7 = 70%), `summary_profile` (a profile name or id) and each
profile's `context_window`.

### What is sent to the model provider

Your messages, a short summary of the active document (object names, types, sizes and materials) and
your selection, plus tool results (geometry data and, if used, screenshots). Your FCStd files are not
uploaded. When a long conversation is summarized, its text goes to the model chosen under *Summarize with*
(by default the one you are using). Switch off the document summary under **Behaviour** if you prefer. In the web app, uploaded
files stay on the server running the app; the model provider sees the same kind of summaries plus the
names of the project's files, the faces and edges you picked, and the images `capture_view` renders.
With an MCP client, the client decides what it sends to its own model: the tool results and, if it
reads them, the document summary and the copilot's prompt.

## Materials and mass

Ask the copilot to set a material ("make it 6061 aluminium", "PETG", "7850 kg/m³") and it is saved in
the FCStd file. `mass_properties` then reports volume, mass, centre of mass, the inertia tensor about
the centre of mass, principal moments and axes, and radii of gyration, with units in every key. It
applies global placements and counts every link instance in an assembly. Generic names such as
"aluminium" or "stainless steel" pick a typical grade, and the copilot says which. See
[docs/materials.md](docs/materials.md) for the material table, its sources, name matching and how
materials are stored on FreeCAD 0.21 and 1.0+.

## Web app: projects, uploads, 3D view and downloads

The web app runs the copilot on a server (your own computer by default) and gives you a browser page
to work in:

1. **Create a project.** Each project holds one model, its files and its conversation.
2. **Upload CAD files.** Use the button, or drag files onto the page. STEP, IGES, BREP, STL, OBJ, 3MF,
   PLY and FreeCAD `.FCStd` files are added to the project's model straight away, so you can ask about
   them ("what is the wall thickness?") or change them ("add four M5 holes 8 mm from the corners").
   DXF and SVG drawings become sketches ("pad this outline 3 mm"); they never set the download name or
   format, which come from the first 3D file.
3. **Look at it in the 3D view** next to the chat. Drag to orbit, right-drag (or Ctrl+drag) to pan,
   scroll to zoom; **Fit** and the standard views (Iso, Front, Top, Right, Back, Bottom, Left, or the
   keys 0 to 6 and F, as in FreeCAD) are in the view's toolbar. **Edges** shows or hides the edges, and
   **Objects** hides objects in the view only (the model and downloads don't change). The view updates
   while the copilot works and after uploads and **Undo turn**; what changed is tinted for a moment.
   **⟩** hides the view; the slim **3D view** bar brings it back.
4. **Pick faces and edges.** Click a face or edge to select it, Shift+click to add more, Esc to clear.
   The selection shows above the message box (for example `bracket: Face6, Edge3`) and is sent with
   your next message, so *"fillet these edges by 1 mm"* or *"what is the area of this face?"* works.
   After the copilot changes an object, its face and edge names can change, so its selection is cleared.
5. **Download the changed model** with **Download**. The default is the format you uploaded, saved
   under the uploaded file's name (`bracket.step` comes back as `bracket.step`). The ▾ menu offers STEP,
   IGES, BREP, STL, OBJ, 3MF, PLY and FreeCAD. Files the copilot exports appear in the project's file
   list for download too, including DXF and SVG cutting files ("export the top face as DXF") and
   engineering drawings (PDF, SVG, DXF). SVG files have a preview button.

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
- Long conversations are compacted for the model automatically (see
  [Long conversations](#long-conversations)); **⋯ → Compact conversation** does it on request.
- When the copilot wants to run Python, the page asks you first (**Run**, **Always allow in this chat**,
  **Don't run**).
- With a vision model, the copilot checks its work with `capture_view`: FreeCAD has no 3D view on the
  server, so the picture is rendered there from the model's triangles (shaded faces and edges, like
  FreeCAD). The "current" view is the camera of your 3D view when you sent the message. `set_view`
  turns your 3D view, and colours from `set_appearance` show in it.
- Very large models (over 2 million triangles at normal quality) are shown with a coarser
  tessellation; the view says so. Colours saved by FreeCAD's desktop app come along when you upload an
  FCStd file; STEP colours are not read, so those parts get colours from a palette.
- The copilot's file tools only reach the project's folder, and it cannot switch to other documents.
- Assemblies download with their structure: in STEP each part is a component, and repeated parts are
  instances of one shape. Bills of materials the copilot writes appear in the file list.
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
  This suits generating, inspecting and converting parts. `capture_view` renders the model in
  software, so vision models can still check their work. Keep the result with `--save` or by asking
  the client to export it.
- **In your open FreeCAD window.** You start the server inside FreeCAD and watch every change happen.
  `capture_view` shows your 3D view, `set_view` turns it, and the client sees what you select.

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
| `--root DIR` | Keep the file tools (imports, exports, drawings, bill of materials) and `manage_document` inside this folder. Relative paths start there. |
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
  marked `readOnlyHint`. `delete_objects`, `run_python`, `manage_document` and the tools that write
  files (`export_file`, `export_2d`, `export_drawing`, `bill_of_materials`), which can overwrite them,
  are marked `destructiveHint`.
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

Interactive commands: `/new`, `/undo`, `/compact` (summarize the conversation so far for the model), `/usage`
(tokens used and the size of the conversation), `/save file.FCStd`, `/export file.md|file.json`, `/quit`.
`--yes` auto-approves `run_python`. `--resume conversation.json` continues a saved chat.
Without the GUI, `capture_view` renders the model in software, so vision models can check their work
here too. `serve` starts the [web app](#web-app-projects-uploads-3d-view-and-downloads), and `mcp` starts the
[MCP server](#use-from-an-mcp-client).

## Benchmark

`cad-copilot bench` runs CAD tasks against model profiles and checks the geometry each model builds:
solids, validity, bounding box, volume, holes, PartDesign use, parameters that really drive the model,
exported files and numeric answers. It needs FreeCAD, like `chat`:

```bash
python -m cad_copilot bench --profile anthropic --profile openai --repeat 3 --out bench-results
python -m cad_copilot bench --profile anthropic=claude-haiku-5-5 --category holes   # another model, some tasks
python -m cad_copilot bench --list                                                   # the tasks (no FreeCAD needed)
```

Each run gets a fresh document and agent, in its own process with a time limit, so one failing or hanging
run doesn't stop the others. The results folder has `report.md` and `report.html` (pass rate per profile and
per category, steps, tool calls and errors, `run_python` use, tokens, time, and cost when the profile's
`options` set `price_in_per_mtok` and `price_out_per_mtok`), `results.json`, and per run the transcript, the
final `.FCStd`, the exported files and what the checks measured. `--python deny` or `--python off` tests
the models without `run_python`.

The 33 tasks in `bench/tasks/` cover primitives and booleans, sketch and pad, holes and patterns, fillets and
chamfers on specific edges, shells, revolve, loft and sweep, spreadsheet parameters, edits to an imported
STEP file, measurement questions, export and a follow-up turn. To add one:

1. Write `bench/tasks/<id>.json`: the request in `turns`, and `checks` such as
   `{"type": "volume", "value": 23528.76}` or `{"type": "cyl_faces", "radius": 2.5, "count": 4, "through": true}`.
   For edits, put the start model in `bench/fixtures/` and name it in `start`.
2. Write the reference solution `bench/solutions/<id>.py` in plain FreeCAD Python and check that it passes:
   `python -m cad_copilot bench --solutions --task <id>`. CI runs every solution, so a broken check can't
   fail a model.

`--record DIR` saves every provider exchange as a cassette, and `--replay DIR` runs those tasks again without
network or API keys (the tools and checks still run in FreeCAD); CI replays `bench/cassettes` on every push.
To compare real models in GitHub, run the **Benchmark** workflow (Actions tab) with your API keys as
repository secrets; the job summary shows the report and the results folder is uploaded. See
[docs/benchmark.md](docs/benchmark.md) for every option and check type.

## Architecture

```
cad_copilot/
  llm/        provider-neutral messages + adapters (anthropic, openai_compat, gemini), stdlib HTTP/SSE
  tools/      registry + schema validation, FreeCAD context (transactions/rollback), tool modules,
              standards.py (metric screw and hole size tables)
  agent/      agent loop, context compaction, system prompt, <freecad_context> builder, session save/load
  drawing2d/  DXF and SVG readers and writers, 2D geometry (standard library, no FreeCAD)
  gui/        Qt dock panel, settings dialog, main-thread executor, FreeCAD commands
  scene/      the model as triangles (tessellation with face/edge names), colours, software renderer + PNG
  web/        web app: project store, FreeCAD worker + chat turns, HTTP/SSE server, browser UI + WebGL viewer
  bench/      benchmark: tasks, checks, FreeCAD measuring, runner, cassettes, reports
  mcp/        MCP server: protocol, stdio transport, Streamable HTTP for the GUI, --connect relay
  cli.py      headless runner, `serve`, `bench` and `mcp`
InitGui.py    FreeCAD add-on entry point
bench/        benchmark tasks, fixtures, reference solutions, custom checks, cassettes
```

See [docs/architecture.md](docs/architecture.md) for the design (threading, history replay, context
compaction, transactions) and how to add tools or providers.

## Development

```bash
python -m pytest tests --ignore=tests/freecad      # unit tests, no FreeCAD needed
python -m pytest tests/freecad                      # integration tests, run with FreeCAD's Python
```

CI (`.github/workflows/ci.yml`) runs the unit tests on Python 3.8 to 3.13. It also installs FreeCAD from
conda-forge to run the headless integration suite (including every benchmark reference solution), a replay
of the recorded benchmark cassettes, and a GUI smoke test. The smoke test drives the real chat panel under
Xvfb, exports a drawing through TechDraw's GUI, then lets an MCP client drive the same window, and uploads
screenshots as artifacts. The MCP Inspector checks `cad-copilot mcp` as a reference client.
`.github/workflows/bench.yml` runs the benchmark against real models when started by hand.

## License

MIT. See [LICENSE](LICENSE).
