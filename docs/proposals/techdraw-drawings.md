# 2D engineering drawings (TechDraw) with PDF, SVG and DXF export

**Branch:** `feature/techdraw-drawings` · **Area:** tools, web app · **Size:** large · **Related:**
`feature/hole-tool` (hole callouts), `feature/materials-mass` (material in the title block),
`feature/dxf-svg-2d`

## Problem

Many parts go to a workshop or a supplier with a dimensioned drawing, not only a STEP file. The
copilot can only produce 3D files. TechDraw can only be reached through `run_python` (it's listed in
`API_MODULES` in `cad_copilot/tools/python_tools.py` for `inspect_api`). That takes many fragile
steps, and it needs user approval every time. In the web app, nothing offers drawings at all.

## Goal

The user asks "make a drawing of this part" and gets a sensible multi-view drawing on a standard
sheet, with a filled-in title block, the main dimensions and hole callouts. It's exported as PDF,
SVG and/or DXF, and it works in the FreeCAD panel and (headless) in the web app.

## Proposed design

New module `cad_copilot/tools/drawing_tools.py`, registered in `tools/__init__.py`.

### Tools

- **`create_drawing`** (mutates): `objects`, `sheet` (enum `A4`, `A3`, `A2`, `A1`, `A0` ×
  landscape/portrait, using TechDraw's bundled templates under `App.getResourceDir()`), `views`
  (array of enum: `front`, `top`, `right`, `left`, `back`, `bottom`, `iso`), `projection` (enum
  `first_angle` or `third_angle`, defaulting from the template), `scale` (number, or `auto` to fit the
  sheet), `title_block` (title, author, drawing number, material, revision, date) and `label`. Uses a
  `TechDraw::DrawProjGroup` for orthographic views and a `TechDraw::DrawViewPart` for iso.
- **`add_dimensions`** (mutates):
  - `mode: auto`: overall length, width and height on suitable views, diameters and radii of
    cylindrical edges, and hole positions from a datum (the lower-left edge of the view). Read hole
    metadata (`PartDesign::Hole` properties or `CopilotHoles` from `feature/hole-tool`) to write
    callouts such as `4× M3 ⌴ Ø6.5 ↧3.3`.
  - `mode: explicit`: `type` (distance, distanceX, distanceY, radius, diameter, angle), `view`,
    `references` (view edge or vertex names), optional `text` override.
- **`add_section_view`** (mutates): base view, cutting plane (through a point with a normal), and a
  label (`A-A`).
- **`export_drawing`**: `page`, `path` (`.pdf`, `.svg`, `.dxf`) and `overwrite`. Paths go through
  `io_tools.resolve_path`, so the web app's project folder sandbox applies.

### Headless rendering (investigate first)

TechDraw computes views asynchronously, and some exports live in `TechDrawGui`. Verify on FreeCAD 1.0
and the latest release:

- DXF: `TechDraw.writeDXFPage(page, path)` is expected to work without the GUI.
- SVG: build the page SVG from the template SVG plus `TechDraw.viewPartAsSvg(view)` for each view,
  positioned and scaled, if `TechDrawGui.exportPageAsSvg` isn't available.
- PDF: through the GUI (`TechDrawGui.exportPageAsPdf`) when it's available. In the web app, either
  run a GUI-less Qt (`QT_QPA_PLATFORM=offscreen`), or convert the SVG to PDF with a small built-in
  writer for lines, arcs and text only. Document whichever route works, and report a clear
  `ToolError` when a format isn't possible.
- Make sure views are computed before export: recompute, and wait or poll until
  `view.isDerivedFrom(...)` / `touched` settles, with a timeout.

### Web app

Exported drawings appear in the file list like other exports. Preview SVG in the browser: `img-src
'self'` is already allowed by the CSP.

### Prompt

Add guidance: choose views that show every feature, avoid redundant dimensions, use the first-angle
or third-angle convention the user asks for (default from the template), and put the material in the
title block when it's known.

## Acceptance criteria

- [ ] "Make an A3 drawing of the bracket with front, top, right and iso views, overall dimensions and
      hole callouts, and export it as PDF and DXF" produces both files, in the panel and in the web
      app (at least DXF and SVG headless).
- [ ] Title block fields are filled in. The scale is chosen so the views fit without overlapping.
- [ ] Auto dimensions include the overall size and every hole group.
- [ ] Exported DXF has an `ENTITIES` section with lines, arcs and dimensions. The SVG is valid XML.

## Tests

- FreeCAD integration tests: the page is created, the number of views and dimensions, the export
  files exist, and the DXF and SVG parse.
- GUI smoke test (`tests/freecad/gui_smoke.py`): PDF export with the GUI.

## Open questions

- Should we ship our own simple title-block template, so the fields are predictable across FreeCAD
  versions?
- Do we need GD&T and surface-finish symbols in v1? (Suggested: no.)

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
