# Export the model as a reproducible FreeCAD Python macro

**Branch:** `feature/export-macro` · **Area:** tools, CLI, web downloads · **Size:** medium to large ·
**Related:** `feature/hole-tool`, `feature/model-benchmark` (round-trip checks)

## Problem

The result of a copilot session is a FCStd or STEP file. How it was built exists only in the chat
transcript. Users want a **script** that rebuilds the model:

- to keep it in version control and review changes as diffs
- to regenerate it in CI, or with other parameter values, without the copilot or a model
- to learn from it, or hand it to a colleague who scripts FreeCAD

FreeCAD's macro recorder captures GUI commands, not the Python API calls the copilot's tools make,
so it doesn't help here.

## Goal

Export the current document as a readable, standalone FreeCAD Python script that recreates the
model. Running it in a fresh `freecadcmd` gives the same geometry.

## Proposed design

### Approach: generate from the document, not the transcript (recommended)

Walk the document's dependency graph (`doc.TopologicalSortedObjects`, or a topological sort over
`OutList`) and emit code for each object:

- `doc.addObject(TypeId, Name)`, `Label`, `Placement`, and every **non-default** property, found by
  comparing with a freshly created object of the same type and skipping read-only and output
  properties such as `Shape`.
- Link properties (`Profile`, `Base`, `Tool`, `BaseFeature`, `Support` / `AttachmentSupport`) as
  references to the generated variables.
- Sketches: geometry (`sk.Geometry`: lines, arcs, circles, B-splines) and constraints
  (`sk.Constraints` with types, references and values), and construction flags.
- Expressions (`obj.ExpressionEngine`) as `setExpression` calls. Spreadsheets: cells and aliases.
  Put spreadsheet parameters at the top of the script as Python constants for readability.
- PartDesign Bodies: features added with `body.addObject` in order, and the `Tip`.
- Objects that can't be scripted, such as imported STEP solids (`Part::Feature` with a static shape)
  or meshes: by option, either emit `Import.insert("<file>")` that references the original project
  file, or embed the shape as base64 BREP (`exportBrep`) so the script is self-contained (larger).
- Unknown types: emit a commented warning block with the type and properties, and keep going.

This captures the user's own manual edits too, and doesn't depend on the conversation. Recording
tool calls and replaying them through `cad_copilot` would be simpler, but it misses manual edits and
ties the script to this add-on. If useful, keep that as an optional `--from-transcript` mode.

### Entry points

- Tool **`export_macro`** (read-only): `path` (`.FCMacro` or `.py`), `embed_imports` (boolean),
  `overwrite`. Paths go through `io_tools.resolve_path` (sandboxed in the web app).
- CLI: `cad-copilot macro model.FCStd -o model.py`.
- Web: a "FreeCAD macro (.py)" entry in the download menu (`DOWNLOAD_FORMATS` in
  `cad_copilot/web/service.py`).

### Output style

A header comment (source, date, FreeCAD version), constants, then one block per feature with its
label as a comment. Finish with `doc.recompute()` and an optional `doc.saveAs(...)` guarded by
`if __name__ == "__main__"`. Keep the code formatted so diffs stay readable between exports.

## Acceptance criteria

- [ ] Round trip: for each fixture document, run the generated script in a fresh document. Every
      top-level object matches in volume (relative tolerance 1e-6), bounding box, solid count and face
      count. Fixtures:
  - Part primitives, booleans, fillet and chamfer
  - a PartDesign Body with constrained sketches, pad, pocket, revolve and linear/polar patterns
  - spreadsheet-driven expressions (changing the constant in the script changes the result)
  - an imported STEP, in both reference and embed modes
- [ ] Unsupported objects produce warnings, not exceptions.
- [ ] Two exports of an unchanged document are byte-identical apart from the header date.

## Tests

FreeCAD integration tests for the round trip (generate, execute in a new document, compare), and unit
tests for the code emitter (value formatting, escaping, deterministic ordering).

## Open questions

- Should the script use the `PartDesign` / `Sketcher` helpers when they make the code more readable,
  or stay with raw `addObject` calls for robustness across versions?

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
