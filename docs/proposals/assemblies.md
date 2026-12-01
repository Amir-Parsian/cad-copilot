# Assemblies: joints, interference checks and a bill of materials

**Branch:** `feature/assemblies` · **Area:** tools, context, web downloads · **Size:** large ·
**Related:** `feature/standard-parts`, `feature/materials-mass`, `feature/web-3d-viewer`

## Problem

The tools model single parts, or CSG arrangements of shapes. There's no notion of an assembly:

- Parts can only be placed with absolute coordinates (`transform_object`), not by mating faces
  ("put the shaft through the bearing bore").
- Nothing checks whether parts collide, or how much clearance they have.
- There's no bill of materials.
- FreeCAD 1.0 has a built-in Assembly workbench (`Assembly::AssemblyObject`, joints solved by
  OndselSolver), but the copilot can't use it except through `run_python`.
- Web downloads use `io_tools.exportable_objects()`, which keeps only visible top-level objects. It
  needs checking that linked parts inside an assembly (`App::Link`) are exported with the right
  placements.

## Goal

The copilot can build and check multi-part assemblies: add parts (existing objects, or imported or
uploaded files), constrain them with joints, report interferences and clearances, and produce a BOM.
STEP downloads keep the assembly structure.

## Proposed design

New module `cad_copilot/tools/assembly_tools.py`. Wrap the Assembly workbench's Python API (for
example `JointObject.py` and `UtilsAssembly.py` in `Mod/Assembly`) behind **one** small adapter
module, because that API isn't a stable public interface and differs between releases.

### Tools

- **`create_assembly`** (mutates): creates the assembly container. Requires FreeCAD ≥ 1.0. On older
  versions, raise `ToolError` with a clear message, or fall back to an `App::Part` container without
  a solver (decide in review).
- **`add_part`** (mutates): `source` (an object in the document, or a project file path to import),
  `assembly`, `grounded` (boolean) and `label`. Adds parts as `App::Link`, so repeated parts share
  geometry.
- **`add_joint`** (mutates): `type` (enum `fixed`, `revolute`, `cylindrical`, `slider`, `ball`,
  `distance`, `parallel`, `perpendicular`, `angle`, `rack_pinion`, `gears` as the installed version
  supports), `a` and `b` (`Part:Face3`, `Part:Edge5` or `Part:Vertex1`), `offset` and `angle`. Solve
  after adding. Return the new placements of the moved parts and the remaining degrees of freedom. If
  the solver fails, raise, so the transaction rolls back.
- **`check_interference`** (read-only): `objects` (default: every part in the assembly) and
  `clearance` (report pairs closer than this). Use global placements. Prefilter pairs by bounding
  box, then compute the overlap volume with `shape_a.common(shape_b)` and the minimum distance with
  `distToShape`. Return pairs with overlap volume, an overlap location (centre of mass of the
  common solid) and the minimum clearance.
- **`bill_of_materials`** (read-only, with optional export): one row per distinct part (links
  deduplicated) with quantity, label, source file, material and mass (when `feature/materials-mass`
  is present), and bounding-box size. Optionally write CSV or Markdown to a path. In the web app, that
  goes into the project files.

### Context and export

- `document_context()` (`cad_copilot/agent/context.py`): summarize assemblies as their parts (with
  counts) and joints, instead of listing every link.
- `exportable_objects()` / `export_objects()` (`cad_copilot/tools/io_tools.py`): export assemblies
  to STEP with their structure (`Import.export([assembly], path)`), and include linked parts with
  global placements in mesh formats. Add a test for the web download path.

### Prompt

Add guidance: ground one part, mate with joints instead of absolute moves, and run
`check_interference` after assembling.

## Acceptance criteria

- [ ] On FreeCAD ≥ 1.0: "Insert the shaft into the bearing bore, flush with its face, and fix the
      bearing to the housing" creates joints and solves positions correctly within 0.01 mm.
- [ ] `check_interference` reports a deliberate 1 mm overlap with the correct volume, reports nothing
      for a clean assembly, and finishes in under 2 s for 50 parts.
- [ ] The BOM groups identical linked parts with the right quantity.
- [ ] A STEP download of an assembly opens in another CAD tool with every part in place.
- [ ] On FreeCAD 0.21, the tools fail with a clear message (or use the documented fallback).

## Tests

FreeCAD integration tests: joints and solved placements, interference and clearance numbers, BOM
grouping, STEP export round trip (re-import and compare the bounding boxes of each part).

## Open questions

- Fall back to `App::Part` without a solver on 0.21, or require 1.0?
- Should the web app get an "Assemble these uploads" shortcut?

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
