# 3D viewer in the web app, picking, and a server-side `capture_view`

**Branch:** `feature/web-3d-viewer` · **Area:** web app, tools · **Size:** large (suggested as 3 PRs,
below) · **Related:** `feature/web-image-input`, `feature/dfm-checks`, `feature/project-version-history`

## Problem

In the web app, neither the user nor the model can see the part.

- **The user sees no model.** The page (`cad_copilot/web/static/index.html`) has a chat and a file
  list, but no view. A user who uploads `bracket.step` can't see it, can't check what the copilot
  changed, and has to download the file and open it elsewhere.
- **The model is blind.** The web app runs FreeCAD headless (`FreeCADBackend.tool_context` builds
  `FreeCADContext(gui=False)` in `cad_copilot/web/service.py`). `capture_view` and `set_view` are
  `requires_gui=True` (`cad_copilot/tools/view_tools.py`), so `ToolRegistry.specs()` leaves them out.
  The web prompt says so outright: "on a server without a 3D view" (`ENVIRONMENT_PROMPT`). In the
  FreeCAD panel, the model checks its own work with screenshots; in the web app it can't.
- **No selection.** "Fillet the selected edges" works in the FreeCAD panel because
  `document_context()` and `get_selection` read `Gui.Selection`. In the web app there is no selection:
  `_selection()` in `cad_copilot/tools/document_tools.py` returns `[]` when `ctx.Gui is None`.
- **No colours.** `set_appearance` only changes colours through `ViewObject`, which doesn't exist
  headless, so colour changes are silently dropped.

## Goal

1. The project page shows the current model in an interactive 3D view. It updates after every turn,
   upload, import and undo.
2. Users can click faces and edges in the view and refer to them in chat ("fillet these edges 1 mm").
3. In the web app, vision-capable models get a working `capture_view` and can check their own work.

## Proposed design

### PR 1: mesh endpoint and viewer

**Server: `GET /api/projects/<pid>/mesh`**

- Runs on the FreeCAD worker through `ProjectService.in_project()`. It tessellates the same objects
  that downloads use (`io_tools.exportable_objects(ctx, mesh_format=True)`), with global placements
  applied as `export_objects` does.
- Tessellate **per face** (`face.tessellate(tolerance)`), so every triangle range maps back to a
  `FaceN` name. Discretize edges (`edge.discretize(Deflection=...)`) into polylines that map to
  `EdgeN`. Mesh objects (`Mesh::Feature`) are sent as-is, without face or edge names.
- Choose the tolerance relative to the bounding-box diagonal (for example `diag * 0.001`). Enforce a
  triangle cap (for example 2 million) by retrying with a coarser tolerance, and report in the
  response when that happened.
- Response: a small JSON header (objects, names, labels, colours, face and edge ranges) plus typed
  arrays (Float32 positions, Uint32 indices) as base64 strings. That keeps everything in one JSON
  response without a binary protocol. Compress with `gzip` (standard library) when the client accepts
  it.
- Caching: keep a revision counter in `_Runtime`, bumped after every turn, upload, import and undo.
  Serve it as an `ETag` and answer `If-None-Match` with `304`. Cache the last mesh per project in
  memory.
- Colours: store a colour in a custom property (for example `CopilotColor`) when `ViewObject` is
  missing, so `set_appearance` works headless. Colours that the desktop app saved live in
  `GuiDocument.xml` inside the FCStd zip. Read them when available, and otherwise fall back to a
  palette.

**Browser: `cad_copilot/web/static/viewer.js`**

- No CDN. The CSP is `script-src 'self'` (see `_CSP` in `cad_copilot/web/server.py`) and must stay
  that way. Decide in the PR between:
  - a small hand-written WebGL viewer (orbit, pan, zoom, fit, standard views, shaded faces with edge
    overlay; roughly 600 to 900 lines), or
  - vendoring three.js (MIT) into `web/static/vendor/`.
  If you add subfolders, update `[tool.setuptools.package-data]` in `pyproject.toml` (it currently
  lists `web/static/*`).
- Layout: add a viewer pane to `.workspace`, between the chat and the files, with a collapse toggle.
  It must stay usable on a laptop screen.
- Controls: fit, iso, front, top, right and the other standard views, show or hide edges, and
  view-only per-object visibility (this doesn't change the document).
- Refresh: refetch the mesh after the SSE `done` event and after upload, import, undo and reset.
  Highlight the objects that changed in the last turn for a few seconds.

### PR 2: picking and selection

- Clicking picks a face or edge. Shift-click adds to the selection, and Esc clears it. Use an ID
  buffer (render face and edge IDs into an offscreen framebuffer) or ray casting.
- Show the selection as chips above the composer, for example `Bracket: Face6, Edge3`.
- `POST /chat` accepts `{"message": ..., "selection": [{"object": "Pad", "elements": ["Edge3"]}]}`.
  The service checks that the names exist and stores the selection on the tool context, for example
  `ctx.state["selection"]`.
- `_context()` in `service.py` adds a `User selection: ...` line in the same format as
  `document_context()`. `_selection()` in `document_tools.py` falls back to the stored selection when
  `ctx.Gui is None`, so `get_selection` works too.

### PR 3: `capture_view` in the web app

Options, in the recommended order:

1. **Render on the server from the PR 1 tessellation (recommended baseline).** Use a small
   pure-Python rasterizer (z-buffer, flat or Gouraud shading, edge overlay) and encode the PNG with
   `zlib` and `struct`. It's deterministic, testable without a GPU, and works on any server. Keep
   images at 512 to 1024 px and set a time budget. Use `numpy` when it happens to be importable, but
   don't require it.
2. **Offscreen Coin3D through FreeCADGui without a main window.** This needs an OpenGL context on the
   server (EGL, OSMesa or Xvfb), which is fragile across platforms. Offer it only as an optional
   backend.
3. **Ask the open browser to render a PNG and post it back,** with the same round trip as the
   approval prompt. This fails when nobody has the page open, so it can't be the only path.

Keep the tool name and schema `capture_view` unchanged, so prompts and saved conversations stay
valid. Either drop `requires_gui` and dispatch to the headless renderer when `ctx.Gui is None`, or
register a web-only implementation. `set_view` can stay disabled in the web app, or move the
browser's camera through an SSE event (optional). Update `ENVIRONMENT_PROMPT`.
`Agent.tool_specs()` already drops `capture_view` for providers without image support. Keep that.

## Acceptance criteria

- [ ] An uploaded STEP file appears in the viewer within a few seconds. Orbit, pan, zoom, fit and
      standard views work in current Chrome, Firefox and Safari.
- [ ] After a turn that changes the model, and after Undo turn, the viewer updates without a page
      reload.
- [ ] A 500,000-triangle model stays interactive. The mesh endpoint enforces its cap and says when it
      had to use a coarser tolerance.
- [ ] Clicking faces and edges produces `Object:FaceN` / `Object:EdgeN` selections. "Fillet these
      edges by 1 mm" with picked edges works from start to finish.
- [ ] With a vision model, `capture_view` is offered in the web app and returns a PNG that shows the
      model from the requested direction.
- [ ] The page makes no external network requests, and the CSP is unchanged or stricter.

## Tests

- Unit tests (`tests/test_web.py`, fake backend): mesh endpoint, ETag/304, selection validation and
  the selection line in the context, and the PNG encoder and rasterizer (render a cube, check that
  pixels are set).
- FreeCAD tests: the face ranges in the tessellation match `len(shape.Faces)`. A box rendered from
  `top` shows a filled square.

## Open questions

- Hand-written WebGL or vendored three.js? (Weigh bundle size against features and maintenance.)
- Should the viewer show hidden objects, such as sketches and construction geometry, as a toggle?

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
