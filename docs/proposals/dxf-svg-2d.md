# DXF and SVG import and export for 2D workflows

**Branch:** `feature/dxf-svg-2d` · **Area:** tools (io), web app uploads and downloads · **Size:**
medium · **Related:** `feature/techdraw-drawings`, `feature/web-image-input`

## Problem

- `io_tools.py` only knows 3D formats: `CAD_FORMATS` (STEP, IGES, BREP) and `MESH_FORMATS`. The web
  app's `UPLOAD_EXTENSIONS` (`cad_copilot/web/store.py`) is built from those sets, so DXF and SVG
  uploads are rejected with 415.
- Laser, waterjet, plasma and CNC-router users need **DXF** profiles: a flat face, a section, or a
  projection. There's no way to get one.
- Many users have existing 2D drawings (DXF or SVG outlines) they want to turn into a part ("extrude
  this outline 3 mm and add the holes"). Today they can't upload them.

## Goal

Import DXF and SVG as sketch-ready 2D geometry, and export faces, sections and projections as clean
DXF or SVG for cutting, in the FreeCAD panel, CLI and web app (headless).

## Proposed design

### Import

- Extend `import_path()` and `import_file`:
  - DXF: use the C++ importer (`Import.readDXF(...)`, verify the signature per version), which works
    headless. Fall back to Draft's `importDXF` only when the GUI is up.
  - SVG: Draft's `importSVG` (verify it works headless on 1.0 and later).
- New optional parameters: `as_sketch` (default true for 2D files) converts the imported wires into a
  `Sketcher::SketchObject` on a chosen `plane` (`XY` default, `XZ`, `YZ`), so `extrude` and `pocket`
  work directly. Also `layers` (array of layer names to keep), `scale` (default from DXF `$INSUNITS`;
  report the unit assumed) and `label`.
- The result reports: closed and open wires, bounding box, unit assumed, and a warning for open
  contours (they can't be extruded), with the gap locations when they're small.
- Web: add `.dxf` and `.svg` to `UPLOAD_EXTENSIONS`, and add a new kind `2d` to `file_kind()` (it
  returns `freecad`, `cad`, `mesh` or `other` today). `ProjectService.import_file` makes any upload
  whose kind isn't `other` the project's `primary_file`, which sets the default download name and
  format. A 2D file must not become the primary file, so the model doesn't download as `outline.step`.

### Export: tool `export_2d` (read-only)

Parameters: `path` (`.dxf` or `.svg`), `source` (`Object`, or `Object:Face6`), `mode` (enum),
`overwrite`, and `layer` (default `CUT`). Modes:

- `face`: a planar face as a flat profile (outer wire plus holes), placed in its own plane's XY.
- `section`: section at a plane (`origin`, `normal`; uses `shape.slice()` or `Part.Shape.section`).
- `projection`: projection along a direction (`direction`; uses `TechDraw.projectEx` /
  `projectToDXF` / `projectToSVG`), with hidden lines optional.

Rules for cutting files:

- Circles and arcs are exported as true `CIRCLE` / `ARC` entities, not polylines. Splines are kept or
  approximated with arcs (option `approximate_splines`).
- Units are millimetres (`$INSUNITS = 4`), and the origin is at the bounding-box minimum unless the
  user asks for something else.
- Use the C++ writer (`Import.writeDXFShape` / `writeDXFObject`, verify per version) for headless
  DXF. SVG can be written with a small standard-library writer from the edges.

### Web app

2D exports appear in the file list. Optionally add a "DXF of a face…" download entry later. The
copilot can already export through the tool.

## Acceptance criteria

- [ ] Uploading a DXF plate outline with holes creates a sketch with closed wires. "Pad 3 mm" gives
      the expected volume.
- [ ] "Export the top face as DXF for laser cutting" writes a DXF in mm with `CIRCLE` entities for
      round holes. LibreCAD and `ezdxf` read it (the test uses a minimal standard-library DXF reader).
- [ ] An SVG export and re-import round trip keeps the geometry within 0.01 mm for lines and arcs.
- [ ] Works headless (web app) on FreeCAD 1.0 and the latest release.

## Tests

- Unit tests: the DXF and SVG writers (entity output for lines, arcs, circles), unit and scale
  handling, and the web upload extension list.
- FreeCAD integration tests: fixture DXF and SVG files in `tests/freecad/fixtures/`, import into a
  sketch, `export_2d` in each mode, then parse the output and compare it.

## Open questions

- Should text and engraving layers be supported in v1?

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
