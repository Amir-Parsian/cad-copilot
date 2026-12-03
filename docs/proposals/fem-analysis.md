# Structural analysis with FreeCAD FEM and CalculiX

**Branch:** `feature/fem-analysis` · **Area:** tools, web app threading · **Size:** large ·
**Related:** materials (on `main`, provides the elastic properties), `feature/design-variants`
(optimize against stress or deflection; shares the cancel hook below)

## Problem

Users ask engineering questions such as "Will this bracket hold 50 kg?" or "How much does this arm
deflect?". The copilot has no analysis capability. Doing it by hand in the FEM workbench takes many
steps (analysis container, material, mesh, constraints, solver, results), and none of them are
exposed as tools. `run_python` could do it in theory, but the setup is long and error-prone.

## What's on `main` that this builds on

- **Materials with elastic properties:** `cad_copilot/tools/materials.py` defines `Material` with
  `youngs_modulus_gpa`, `poisson_ratio`, `yield_strength_mpa` and `thermal_expansion_um_m_k`.
  `resolve(material, density)` looks a name up (FreeCAD's material library first, then the built-in
  table). `object_material(obj)` returns what `set_material` assigned to an object (stored in
  `ShapeMaterial` on FreeCAD 1.0+, or in `CopilotMaterial` / `CopilotDensity`). See
  `docs/materials.md`.
- **Still missing, and needed here:** tools get no cancel token and no way to run work off the
  FreeCAD thread. In the web app every project shares one `FreeCADWorker`
  (`cad_copilot/web/service.py`), so a long solve on that thread freezes all projects.
  `feature/design-variants` needs the same cancel hook, so whichever branch lands first should build
  it for both.
- **Headless screenshots** exist (`cad_copilot/scene/raster.py`), but they render object colours
  only. A stress colour map would need per-vertex colours in `Scene` (`cad_copilot/scene/model.py`).

## Goal

A tool runs a linear static analysis on a single solid. It takes fixed faces and loads, and returns
maximum von Mises stress, maximum displacement, their locations and a safety factor. It runs headless
(web app and CLI), reports missing solver or mesher binaries clearly, and doesn't block other web
projects while it solves.

## Proposed design

New module `cad_copilot/tools/fem_tools.py`.

### Tool `run_static_analysis` (mutates: it creates FEM objects)

| Parameter | Notes |
|---|---|
| `object` | Single solid (a Body or Part feature). |
| `material` | Optional name, resolved with `materials.resolve()`. Default: the object's assigned material (`object_material(obj)`). If the material has no Young's modulus or Poisson's ratio, raise `ToolError` asking for them. In the built-in table, PETG, ASA, oak, pine and MDF have no Poisson's ratio (MDF has no modulus either), and custom densities from `set_material` have neither. Grey cast iron has no yield strength, so report the safety factor against tensile strength and say so. |
| `youngs_modulus_gpa`, `poisson_ratio`, `yield_strength_mpa` | Optional explicit values that override the material. Use the same names and units as `Material`. |
| `fixed` | Faces fixed in all directions, for example `["Face1"]`. |
| `loads` | Array of `{type: force|pressure, faces, value, direction}`: force in N (direction [x, y, z] or `normal`), pressure in MPa. |
| `gravity` | Optional boolean, uses density. |
| `mesh_size` | mm. Default: bounding-box diagonal / 40, clamped. |
| `mesher` | enum `gmsh`, `netgen`, `auto` (default auto: the first one available). |
| `keep_results` | Keep the analysis objects in the document (default true, grouped and hidden). |

Implementation outline (verify the API on FreeCAD 1.0 and the latest release):

1. `ObjectsFem.makeAnalysis`, `makeMaterialSolid`, `makeConstraintFixed`, `makeConstraintForce` /
   `makeConstraintPressure`, `makeMeshGmsh` or `makeMeshNetgen`, `makeSolverCalculixCcxTools`.
2. Mesh, then write the input file with `femtools.ccxtools.FemToolsCcx` (`update_objects`,
   `setup_working_dir`, `check_prerequisites`, `write_inp_file`).
3. **Run `ccx` as a subprocess outside the FreeCAD thread.** In the web app, every project shares one
   FreeCAD worker (`FreeCADWorker` in `cad_copilot/web/service.py`). A long solve on that thread would
   freeze every other project. Split the work: prepare on the worker, solve in the turn's own thread,
   then load the results on the worker. This needs two hooks that don't exist yet:
   - the turn's cancel token on the tool context (for example, `Agent._run_tool` sets
     `ctx.state["cancel"]` before each call), so **Stop** kills the subprocess
   - a way for a tool to run a step off the worker thread: a helper on the tool context that the
     web app's `_ProjectExecutor`, the GUI's `MainThreadExecutor` (`cad_copilot/gui/bridge.py`) and
     the MCP server each implement

   Convert Young's modulus from GPa (as stored in `Material`) to the MPa that CalculiX expects with
   millimetre units.
4. Load the results (`load_results`) and read the von Mises and displacement fields: maximum values
   and the node coordinates where they occur.

Return: mesh statistics (nodes, elements, element type), solve time, maximum von Mises stress (MPa)
and its location, maximum displacement (mm) and its location, the yield-based safety factor, and the
assumptions made (linear elastic, small deformation). Warn when the mesh is coarse relative to
feature size, and suggest re-running with `mesh_size / 2` to check convergence.

### Availability

`ccx` and `gmsh` are external binaries (conda-forge FreeCAD ships them; distribution packages vary).
Detect them through FreeCAD's FEM preferences and `PATH`. When one is missing, raise `ToolError` with
an install hint per platform. Add `calculix` and `gmsh` to the `create-args` of the `freecad` job in
`.github/workflows/ci.yml`.

### MCP and benchmark

- The MCP server exposes the tool automatically. A solve can take minutes, so document that MCP
  clients may need a longer tool timeout.
- Add a benchmark task (the cantilever below) with an `answer_number` check on the reported
  deflection.

### Prompt

Guidance: state the boundary conditions and loads you assumed. Convert kg to N (× 9.81). Run a
convergence check before giving a verdict. Never present results as certification.

## Acceptance criteria

- [ ] Steel cantilever 100 × 10 × 10 mm, fixed at one end, 100 N at the free end: the tip deflection
      is within 5% of FL³/(3EI) ≈ 0.19 mm, and the root bending stress is within 10% of 60 MPa.
- [ ] A missing `ccx` or mesher gives a clear `ToolError` with install guidance. The document is
      unchanged.
- [ ] **Stop** during a solve kills the subprocess and ends the turn.
- [ ] In the web app, another project stays responsive while a solve runs.
- [ ] Results are kept (or cleaned up) as `keep_results` says, and survive save and reopen.

## Tests

FreeCAD integration test for the cantilever case (skipped when `ccx` or a mesher is missing, with CI
installing both). Unit tests for parameter validation and unit conversion.

## Open questions

- Should a result screenshot (stress plot) be included when the GUI or `feature/web-3d-viewer`
  capture is available?
- Should modal (natural frequency) and thermal analyses be follow-ups?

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
