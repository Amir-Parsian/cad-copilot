# Version history for web projects

**Branch:** `feature/project-version-history` · **Area:** web app (store, service, server, UI) ·
**Size:** medium · **Related:** `feature/design-variants` (variants are pinned versions), the web 3D
viewer and context management (both on `main`)

## Problem

- The web app overwrites `model.FCStd` after every turn, upload and undo (`ProjectService._persist`,
  `import_file`, `undo_turn` in `cad_copilot/web/service.py`).
- The only way back is **Undo turn**, and it only reverts the **last** copilot turn. It relies on
  the in-memory transaction list `FreeCADContext.turn_transactions` (`cad_copilot/tools/fc.py`), so
  after a server restart there's nothing to undo.
- There's no way to go back several turns, recover from a bad change found later, compare two states
  or download an earlier version.

## What's on `main` that this builds on

- **Saving:** `_persist` saves the model, then the conversation with
  `agent_to_json(rt.agent, ...)` (`cad_copilot/agent/session.py`, `FORMAT_VERSION = 2`). The saved
  conversation now carries the compaction checkpoint (summary, plus how many messages it replaces) as
  well as the messages.
- **Rewinding:** `Agent.restore(messages, checkpoint)` (`cad_copilot/agent/agent.py`) loads a
  conversation together with its checkpoint, so it's the call to use when rewinding.
- **Undo is still in memory:** `undo_turn` still relies on `FreeCADContext.turn_transactions`
  (`cad_copilot/tools/fc.py`), so it still does nothing after a server restart.
- **The 3D viewer** fetches `GET /api/projects/<pid>/mesh`. The service caches the mesh in
  `_Runtime.mesh`, keyed by the scene's key (it changes when a shape, placement or colour changes),
  and keeps the viewer's selection and camera in
  `rt.ctx.state["selection"]` and `rt.ctx.state["camera"]`.
- **Headless thumbnails:** `render_png` (`cad_copilot/scene/raster.py`) with `require_scene`
  (`cad_copilot/scene/tessellate.py`) renders the model without a GUI, with a time budget
  (`RenderTimeout`).
- **Routes:** `ROUTES` in `cad_copilot/web/server.py` now also has `/mesh` and `/compact`.

## Goal

Every meaningful change creates a version. Users see a timeline, and can download, restore, name or
pin any version. It survives restarts.

## Proposed design

### Storage (`cad_copilot/web/store.py`)

```
<project>/history/
    000012/
        model.FCStd     # copy of the model after the change
        meta.json       # see below
        thumb.png       # small iso view from render_png (skip it if rendering times out)
```

`meta.json`: `seq`, `created`, `reason` (`turn`, `upload`, `import`, `undo`, `restore`, `manual`),
`turn_id`, `message` (the user's request, first 200 characters), `summary` (short assistant text),
`message_index` (`len(agent.messages)` at that point), `name`, `pinned`, `size_bytes`, and a model
summary (object count, total volume, bounding box) for quick comparison.

- Create a version after each completed turn that changed the document, and after upload, import,
  undo and restore. Skip it when nothing changed: compare the document's undo stack or a hash of the
  saved file.
- Make the copy with the FCStd file that was just saved (a plain file copy after `save()`), on the
  FreeCAD worker, under the project's lock.
- Retention: keep the last N unpinned versions (default 50, set with `serve --history-limit`) and
  every pinned one. Show the disk usage per project.

### Restore (`ProjectService.restore_version`)

1. Refuse while a turn is running (`_busy_error`).
2. Snapshot the current state first (`reason: restore`), so a restore can itself be undone.
3. Close the document (`backend.close_document`), copy the version's file over `model.FCStd`, and
   reopen it (the next `in_project()` call does that). Reset the turn's transaction list, drop
   `rt.mesh`, and clear `ctx.state["selection"]`, because face and edge names may no longer exist.
4. Conversation: by option, either keep it and append a note to the next user message ("The model
   was restored to version 12: ...") so the model knows, or rewind it to `message_index` with
   `Agent.restore()`. When rewinding, keep the compaction checkpoint (`Checkpoint` in
   `cad_copilot/agent/compaction.py`) only if its `upto` is within the kept messages; otherwise drop
   it, so the summary never describes turns that were removed. Clamp its other indices
   (`images_upto`, `context_upto`, `results_upto`, `raw_from`) to the new length. Prompt caches
   restart, which is acceptable.

After a restart, **Undo turn** can use this too: when the in-memory transactions are empty, offer to
restore the version before the last turn.

### API (`cad_copilot/web/server.py`)

- `GET /api/projects/<pid>/versions`
- `GET /api/projects/<pid>/versions/<seq>/model?format=step|stl|...` (export from the snapshot:
  open the copy as a temporary document on the worker, export, then close)
- `POST /api/projects/<pid>/versions/<seq>/restore` with `{"conversation": "keep" | "rewind"}`
- `PATCH /api/projects/<pid>/versions/<seq>` with `{"name", "pinned"}`
- `DELETE /api/projects/<pid>/versions/<seq>`
- `POST /api/projects/<pid>/versions` to save a manual, named version

### UI

A **History** panel or tab, next to the 3D viewer: a timeline list with time, reason, the request
text, name and pin, thumbnail, and actions **Download ▾**, **Restore…** (a dialog with the conversation
option) and **Name / Pin**. Mark the current version.

## Acceptance criteria

- [ ] After 5 turns that change the model, 5 versions are listed. Restoring version 2 brings back its
      model (checked with the fake backend in unit tests and with real FreeCAD in an integration
      test). The state before the restore is saved as a new version.
- [ ] Versions and their metadata survive a server restart. After a restart, Undo turn can still
      revert the last turn through history.
- [ ] Retention removes the oldest unpinned versions only.
- [ ] Any version can be downloaded in every format the current model supports.
- [ ] Concurrent requests are safe: restore while busy returns 409, and no partial copies are left
      after a crash (write to a temporary folder, then rename).

## Tests

`tests/test_web.py` with `FakeBackend` (create, list, restore, retention, API routes, busy
handling), plus one FreeCAD test in `tests/freecad/test_web_freecad.py` for a real restore and a
download of an old version.

## Open questions

- Should versions store only the FCStd (simple) or also the conversation at that point (needed for a
  "fork the project from here" feature)?

## Project conventions (apply to every PR on this branch)

These follow how the features already on `main` were delivered (holes, materials, assemblies,
drawings, DXF/SVG, the 3D viewer, context management, the MCP server and the benchmark).

- `cad_copilot/` uses only the Python standard library, because it runs inside FreeCAD's bundled
  Python. It must keep working on Python 3.8.
- Nothing imports FreeCAD at module import time. Tools reach it through `FreeCADContext`
  (`cad_copilot/tools/fc.py`), so everything except the GUI can be unit-tested with plain Python.
- Tool schemas stay within the portable subset that `cad_copilot/tools/registry.py` enforces (no
  union types, no free-form objects). Tools return compact, factual data the model can verify, and
  raise `ToolError` with a message that tells the model how to fix the call.
- Tools that change the document set `mutates=True`: each call becomes one undo step and is rolled
  back automatically if it fails or leaves invalid features. Anything that can cause harm outside the
  document sets `risky=True`, so the user approves it. `requires_gui` now means "needs a 3D view the
  user looks at" (the FreeCAD GUI or the web app's viewer). Headless rendering is available through
  `cad_copilot/scene/` (as `capture_view` uses it).
- The MCP server (`cad_copilot/mcp/server.py`) exposes every registered tool automatically. Check
  the new tool's annotations there: `readOnlyHint`, `DESTRUCTIVE`, and `writes_files()` for tools that
  write files.
- Add the new tools to the guidance in `cad_copilot/agent/prompts.py`. Add benchmark tasks with
  reference solutions (`bench/tasks/`, `bench/solutions/`; see "Adding a task" in
  `docs/benchmark.md`).
- Unit tests go in `tests/` and run without FreeCAD (use `FakeHttp` from `tests/conftest.py` and the
  fakes in `tests/test_web.py`). Integration tests go in `tests/freecad/`; CI runs them on FreeCAD 1.0
  and on the latest release. `python -m pyflakes cad_copilot InitGui.py` must pass.
- Documentation: a section in `README.md`, the design in `docs/architecture.md`, and a user guide
  `docs/<topic>.md` (like `docs/holes.md` or `docs/materials.md`). In the PR that completes the work,
  delete this proposal file; the guide replaces it.
- Before you start, merge the latest `main` into this branch.
