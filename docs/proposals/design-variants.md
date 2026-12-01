# Design variants and parameter optimization

**Branch:** `feature/design-variants` · **Area:** tools, web app · **Size:** medium (part A),
medium (part B) · **Related:** `feature/materials-mass` (mass objective), `feature/fem-analysis`
(stress and deflection objectives), `feature/project-version-history` (snapshot storage),
`feature/web-3d-viewer` (thumbnails)

## Problem

Parametric support exists: `set_parameters` creates a `Params` spreadsheet, and `set_expression`
binds dimensions to it (`cad_copilot/tools/document_tools.py`). But exploring the design space is
manual:

- "Try wall thicknesses 2, 3 and 4 mm and tell me the weight of each" or "find the thinnest plate
  that stays under 120 g" makes the model loop: set the parameter, recompute, measure, repeat. Every
  step costs a model call, grows the conversation and uses up `max_steps`.
- There's no way to keep several alternative designs side by side and pick one.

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
| `metric` names | `volume`, `area`, `mass` (needs a material), `size_x`, `size_y`, `size_z`, `min_distance` (with `a` and `b` references), `valid`. Later `max_stress` and `max_displacement` from `feature/fem-analysis`. |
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
  description and a thumbnail when capture is available. Build it on the snapshot store from
  `feature/project-version-history` (a variant is a pinned, named version).
- Tool `save_variant(name, description)` (web app only), so the model can produce several
  alternatives in one turn ("make three rib layouts"): build A, save, build B, save, and so on.
- UI: a variants strip or panel with name, key metrics, thumbnail, **Switch to** (restores the model
  as the current version) and **Download**.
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
