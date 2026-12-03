# Design variants and parameter optimization

**Branch:** `feature/design-variants` · **Area:** tools, web app · **Size:** medium (part A),
medium (part B) · **Related:** `feature/project-version-history` (part B is built on it),
`feature/fem-analysis` (stress and deflection objectives; shares the cancel hook), materials and
the headless renderer (both on `main`)

## Problem

Parametric support exists: `set_parameters` creates a `Params` spreadsheet, and `set_expression`
binds dimensions to it (`cad_copilot/tools/document_tools.py`). But exploring the design space is
manual:

- "Try wall thicknesses 2, 3 and 4 mm and tell me the weight of each" or "find the thinnest plate
  that stays under 120 g" makes the model loop: set the parameter, recompute, measure, repeat. Every
  step costs a model call, grows the conversation and uses up `max_steps`.
- There's no way to keep several alternative designs side by side and pick one.

## What's on `main` that this builds on

- **Mass is available:** materials (`cad_copilot/tools/materials.py`, `docs/materials.md`) give an
  object's density through `object_material(obj)`. `cad_copilot/tools/material_tools.py` computes
  mass, centre of mass and inertia for solids (`solid_props`). Reuse these for the `mass` metric
  rather than recomputing.
- **Interference** between assembly parts is computed in `cad_copilot/tools/assembly_tools.py`
  (`check_interference`). It could become a constraint metric ("no overlap") in a later step.
- **Rollback logic has grown:** `FreeCADContext.invoke()` (`cad_copilot/tools/fc.py`) now also
  handles link-creation steps on FreeCAD before 1.1 (`link_creation_step`, `_prepared`). The
  always-roll-back helper this feature needs must reuse that code, not copy the older version.
- **Thumbnails without a GUI:** `cad_copilot/scene/raster.py` (`render_png`) plus
  `cad_copilot/scene/tessellate.py` (`require_scene`) render the model headless, as `capture_view`
  does in the web app.
- **Still missing:** tools get no cancel token. `feature/fem-analysis` needs the same hook, so
  whichever branch lands first should build it for both.
- **Version history** (part B's storage) isn't on `main` yet; it's `feature/project-version-history`.

## Goal

- **A:** a tool that sweeps or optimizes spreadsheet parameters in one call and returns a table of
  results. The document stays unchanged unless the best candidate is applied.
- **B:** named design variants in the web app, which the user can compare and switch between.

## Proposed design

### Part A: tool `explore_parameters`

| Parameter | Notes |
|---|---|
| `spreadsheet` | Default `Params`. |
| `parameters` | Array of `{name, min, max, step}` or `{name, values: [...]}`. |
| `object` | Object whose metrics are evaluated. |
| `objective` | `{metric, goal: minimize|maximize}` (optional; without it, just sweep). |
| `constraints` | Array of `{metric, op: "<=" | ">=", value}`. |
| `metric` names | `volume`, `area`, `mass` (uses the assigned material, or a `material` parameter), `size_x`, `size_y`, `size_z`, `min_distance` (with `a` and `b` references), `valid`. Later `max_stress` and `max_displacement` from `feature/fem-analysis`. |
| `max_evaluations` | Default 50, hard cap 500. |
| `apply_best` | Default false. |

Implementation:

- Run all evaluations inside **one** transaction that's always aborted at the end, so the document
  and undo stack are unchanged. If `apply_best` is set, apply the best values afterwards in a
  separate, normal `mutates` transaction, so the user gets one undo step. This needs a variant of
  `FreeCADContext.invoke()` (`cad_copilot/tools/fc.py`) that always rolls back, or a dedicated helper.
- Search: a full grid when there are at most 3 parameters and the grid fits the budget. Otherwise
  Latin hypercube sampling, then a coordinate or pattern search around the best feasible point (pure
  Python).
- Record invalid geometry (recompute errors, invalid shapes) as failed candidates with the error,
  never as a crash.
- Respect a time budget and the turn's cancel token. Tools don't get the token today, so expose it
  through the tool context.
- Result: the best candidate, the top 10 table, failure count and examples, evaluations used and
  time taken. Keep it compact.

### Part B: variants in the web app

- A variant is a named snapshot of the project's model, with its parameter values, a short
  description and a thumbnail (rendered with `render_png`, so it works headless). Build it on the snapshot store from
  `feature/project-version-history` (a variant is a pinned, named version).
- Tool `save_variant(name, description)` (web app only), so the model can produce several
  alternatives in one turn ("make three rib layouts"): build A, save, build B, save, and so on.
- UI: a variants strip or panel with name, key metrics, thumbnail, **Switch to** (restores the model
  as the current version; the 3D viewer reloads through the mesh endpoint's ETag) and **Download**.
- API: `GET /api/projects/<pid>/variants`, `POST /variants/<id>/activate`, `DELETE /variants/<id>`.

## Acceptance criteria

- [ ] On a fixture plate driven by `Params.thickness` and `Params.rib_count`, a constrained
      optimization finds the analytically known optimum. The document's objects, properties and undo
      stack are identical before and after when `apply_best=false`.
- [ ] `apply_best=true` creates exactly one undo step.
- [ ] Invalid candidates are reported, not fatal. **Stop** cancels a running sweep.
- [ ] Web: the model can create three variants in one turn, and the user can switch between them and
      download each.

## Tests

- Unit tests: search strategies against analytic test functions (no FreeCAD), and constraint
  handling.
- FreeCAD integration tests: sweep and optimization on a parametric fixture, the rollback guarantee,
  and `apply_best`.
- Web tests (fake backend): variant API and switching.

## Open questions

- Should a sweep's result table be downloadable as CSV in the web app?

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
