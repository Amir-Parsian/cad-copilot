# Manufacturability checks for 3D printing, CNC and injection moulding

**Branch:** `feature/dfm-checks` · **Area:** tools, web viewer · **Size:** medium to large ·
**Related:** the web 3D viewer and the materials table (both on `main`)

## Problem

`check_geometry` (`cad_copilot/tools/inspect_tools.py`) only checks that the B-rep is sound
(validity, solids, closed shells). Nothing tells the user whether the part can actually be made:

- walls too thin for the process
- overhangs that need support (FDM)
- vertical walls without draft, and undercuts (injection moulding)
- internal corners sharper than any cutter, and faces a 3-axis mill can't reach (CNC)

Users ask exactly this ("is this printable?", "can this be machined?"). Today the model can only
guess from bounding boxes.

## What's on `main` that this builds on

- **Per-face tessellation:** `cad_copilot/scene/tessellate.py` builds a `Scene`
  (`cad_copilot/scene/model.py`) whose triangle ranges map back to `FaceN` names. It's cached per
  shape, and the web viewer and the headless `capture_view` both use it. Sample wall thickness and
  overhangs from it instead of building a second mesh.
- **Headless screenshots:** `capture_view` works without the FreeCAD GUI
  (`cad_copilot/scene/raster.py`), so after the check the model can look at the problem area in the
  web app too.
- **The web viewer** (`cad_copilot/web/static/viewer.js`) already tints selected faces and the
  objects that changed in the last turn (`COLORS.selected`, `COLORS.changed`). There's no method yet
  to highlight an arbitrary list of faces; this feature adds one.
- **Materials** (`cad_copilot/tools/materials.py`) include the common print and moulding plastics
  (PLA, PETG, ABS, ASA, PA12, PC, POM). `object_material(obj)` returns an object's assigned
  material, which can pick a sensible default process and limits.

## Goal

A read-only `check_manufacturability` tool that returns concrete, located issues (face names,
points, measured values against limits) for a chosen process. The model can then fix them and run
the check again.

## Proposed design

New module `cad_copilot/tools/dfm_tools.py`.

### Tool `check_manufacturability`

| Parameter | Notes |
|---|---|
| `object` | Object to check. |
| `process` | enum: `fdm`, `sla`, `sls`, `cnc_3axis`, `injection_molding`. |
| `direction` | [x, y, z]: build direction (printing), pull direction (moulding) or tool axis (CNC). Default +Z. |
| `min_wall` | mm. Default per process: FDM 0.8, SLA 0.5, SLS 0.7, CNC 0.5, moulding 0.8. |
| `max_overhang_deg` | FDM and SLA. Default 45°. |
| `min_draft_deg` | Moulding. Default 1°. |
| `tool_radius` | CNC smallest cutter radius. Default 1.5 mm. |
| `min_hole_diameter` | Default per process. |
| `build_volume` | [x, y, z]: optional printer or machine envelope. |

Returns `{"ok": bool, "summary": {...}, "issues": [{"type", "severity", "faces", "point", "value", "limit", "hint"}]}`.
Group issues by type and cap the list (for example 50, plus counts), to keep the result small.

### Checks

- **Wall thickness:** take the per-face tessellation from `cad_copilot/scene/tessellate.py`, sample
  points on faces (area-weighted, capped), and cast a ray inward along the negative normal to the
  first opposite hit (a simple bounding-volume hierarchy over the scene's triangles in pure Python,
  or `face.Surface` intersection for analytic faces). Report the minimum thickness, and regions below
  `min_wall` with the faces involved.
- **Overhangs (FDM, SLA):** faces whose normal points downward relative to the build direction by
  more than the allowed angle, and that aren't on the build plate (lowest Z). Report their area.
- **Draft and undercuts (moulding):** faces nearly parallel to the pull direction with
  |draft| < `min_draft_deg`, and faces visible from neither the +pull nor the −pull side (undercut).
- **CNC 3-axis:** internal vertical edges whose fillet radius is smaller than `tool_radius` (including
  sharp edges, radius 0); faces not reachable from the tool axis direction (undercut); pockets with a
  depth-to-width ratio above 4.
- **General:** holes below `min_hole_diameter`, tiny edges (< 0.01 mm, which cause meshing
  problems), several disjoint solids, a part larger than `build_volume`, and a mesh that isn't
  watertight (STL-derived parts).

### Performance

Set a time budget (for example 5 s by default, as a parameter) and limit the number of samples.
Report when results come from sampling. Run the analytic checks before the expensive ones.

### Integration

- **Web viewer:** add a method to `viewer.js` that tints a given list of faces (for example
  `highlight({object: [faceIndexes]})`), and a way for the page to learn which faces to tint. For
  example, add an `issues_faces` field to the `tool_end` event for `check_manufacturability`
  (`event_json` in `cad_copilot/web/service.py`). Show a legend and a "clear" control.
- **Defaults from the material:** when `process` is omitted, choose it from the assigned material
  (PLA or PETG → `fdm`, PC or POM → `injection_molding`, metals → `cnc_3axis`), and say so in the
  result.
- **Prompt:** add to the verification guidance in `cad_copilot/agent/prompts.py`: "for parts meant
  for a process, run `check_manufacturability`, fix what it reports, and run it again".
- **Benchmark:** add tasks such as "thicken the walls of this part until it passes the FDM check".

## Acceptance criteria

- [ ] Fixture parts with known problems are flagged correctly: a 0.6 mm wall (FDM, min 0.8), a 60°
      overhang (FDM), a vertical wall without draft (moulding), a 1 mm internal corner radius with a
      3 mm tool (CNC), and an undercut groove (CNC and moulding).
- [ ] A clean reference part reports no issues for each process.
- [ ] It finishes within the time budget on a 50,000-triangle part.
- [ ] Results are compact (capped issue lists with counts).

## Tests

FreeCAD integration tests with fixtures built in the test itself (no binary fixtures needed). Unit
tests for the angle, draft and ray helpers on plain vectors.

## Open questions

- Should there be presets per printer or machine (build volume, nozzle), stored in settings?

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
