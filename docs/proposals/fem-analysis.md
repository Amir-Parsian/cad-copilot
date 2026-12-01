# Structural analysis with FreeCAD FEM and CalculiX

**Branch:** `feature/fem-analysis` · **Area:** tools, web app threading · **Size:** large ·
**Related:** `feature/materials-mass` (elastic properties), `feature/design-variants` (optimize
against stress or deflection)

## Problem

Users ask engineering questions such as "Will this bracket hold 50 kg?" or "How much does this arm
deflect?". The copilot has no analysis capability. Doing it by hand in the FEM workbench takes many
steps (analysis container, material, mesh, constraints, solver, results), and none of them are
exposed as tools. `run_python` could do it in theory, but the setup is long and error-prone.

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
| `material` | Name (from `feature/materials-mass`) or explicit `youngs_modulus_mpa`, `poisson`, `yield_mpa`, `density`. |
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
   freeze every other project. Split the work: prepare on the worker, solve in the turn's own thread
   (the tool needs a way to hand work off; add a small executor hook to the tool context), then load
   the results on the worker. Pass the turn's cancel token so **Stop** kills the subprocess.
4. Load the results (`load_results`) and read the von Mises and displacement fields: maximum values
   and the node coordinates where they occur.

Return: mesh statistics (nodes, elements, element type), solve time, maximum von Mises stress (MPa)
and its location, maximum displacement (mm) and its location, the yield-based safety factor, and the
assumptions made (linear elastic, small deformation). Warn when the mesh is coarse relative to
feature size, and suggest re-running with `mesh_size / 2` to check convergence.

### Availability

`ccx` and `gmsh` are external binaries (conda-forge FreeCAD ships them; distribution packages vary).
Detect them through FreeCAD's FEM preferences and `PATH`. When one is missing, raise `ToolError` with
an install hint per platform. Add `calculix` and `gmsh` to the CI conda environment.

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
