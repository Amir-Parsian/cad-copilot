# Version history for web projects

**Branch:** `feature/project-version-history` · **Area:** web app (store, service, server, UI) ·
**Size:** medium · **Related:** `feature/design-variants` (variants are pinned versions),
`feature/web-3d-viewer` (thumbnails), `feature/context-management` (rewinding the conversation)

## Problem

- The web app overwrites `model.FCStd` after every turn, upload and undo (`ProjectService._persist`,
  `import_file`, `undo_turn` in `cad_copilot/web/service.py`).
- The only way back is **Undo turn**, and it only reverts the **last** copilot turn. It relies on
  the in-memory transaction list `FreeCADContext.turn_transactions` (`cad_copilot/tools/fc.py`), so
  after a server restart there's nothing to undo.
- There's no way to go back several turns, recover from a bad change found later, compare two states
  or download an earlier version.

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
        thumb.png       # optional, when a renderer is available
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
   reopen it (the next `in_project()` call does that). Reset the turn's transaction list.
4. Conversation: by option, either keep it and append a note to the next user message ("The model
   was restored to version 12: ...") so the model knows, or rewind it to `message_index` (truncate
   the messages; prompt caches restart, which is acceptable).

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

A **History** panel or tab: a timeline list with time, reason, the request text, name and pin,
thumbnail when available, and actions **Download ▾**, **Restore…** (a dialog with the conversation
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
