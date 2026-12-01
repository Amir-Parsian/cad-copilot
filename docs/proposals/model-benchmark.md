# Benchmark harness: measure which models can actually do CAD

**Branch:** `feature/model-benchmark` · **Area:** new `bench/`, CLI, CI · **Size:** medium to large ·
**Related:** every tool and prompt change

## Problem

"You choose the model" is central to the project: Anthropic, OpenAI, Gemini, seven
OpenAI-compatible presets and local servers. But nobody can tell which models actually build correct
parts, and the README can only warn that "small local models often struggle with 30+ tools". Changes
to the system prompt (`cad_copilot/agent/prompts.py`) or to tool descriptions can't be checked for
regressions either. The existing tests replay canned HTTP (`FakeHttp`) or call tools directly
(`tests/freecad/`). No test exercises a real model against real geometry.

## Goal

A repeatable benchmark: a set of CAD tasks with **geometric checks**, run headless against one or
more model profiles. It produces a comparison report (pass rate, steps, tool errors, tokens, time)
and is cheap to re-run after every prompt or tool change.

## Proposed design

### Tasks

- Directory `bench/tasks/`, one JSON file per task (standard library only):
  ```json
  {
    "id": "plate-4-holes",
    "category": "holes",
    "start": null,
    "turns": ["Make a 80 x 50 x 6 mm plate with four 5 mm through holes 8 mm from each corner."],
    "checks": [
      {"type": "solids", "equals": 1},
      {"type": "valid"},
      {"type": "bbox", "size": [80, 50, 6], "tol": 0.01},
      {"type": "volume", "value": 23528.76, "rel": 0.001},
      {"type": "cyl_faces", "radius": 2.5, "count": 4}
    ]
  }
  ```
- `start` can name a fixture (`bench/fixtures/*.step|*.FCStd`) for edit tasks ("add a 2 mm fillet
  to the top edges of this part").
- Check types for v1: `solids`, `valid` (as `check_geometry`), `bbox`, `volume`, `area`,
  `cyl_faces` (radius, count, optionally through), `uses_partdesign`, `parameter` (spreadsheet alias
  exists, optionally with a value), `expression_drives` (changing a parameter changes the geometry as
  expected), `file_exported` (path and format), `answer_number` (for questions: extract a number from
  the final text and compare it within a tolerance), and `python` (a named check function in
  `bench/checks.py` for anything else).
- Each task has a **reference solution** (`bench/solutions/<id>.py`, plain FreeCAD Python) that must
  pass the task's own checks. This tests the checks, so a model is never failed by a broken check.
- v1 task set: 25 to 30 tasks across primitives and booleans, sketch and pad, holes and patterns,
  fillets and chamfers on specific edges, shell, revolve, loft and sweep, parametric (spreadsheet and
  expressions), edits to an uploaded STEP file, measurement questions, and export.

### Runner

- `cad-copilot bench --profile A --profile B --tasks bench/tasks --repeat 3 --out bench-results/`,
  run with `freecadcmd` (`CAD_COPILOT_ARGS`) or `FREECAD_LIB`, like `chat`.
- Each run uses a fresh document and an `Agent` built with `create_agent()`
  (`cad_copilot/copilot.py`). `run_python` approval is configurable per run (default: auto-approve,
  and record how often it was used).
- Record per run: pass or fail for each check, status (`done`, `max_steps`, `error`), steps, tool
  calls, tool errors, `run_python` calls, tokens (input, cached, output), wall time, the saved
  transcript (`messages_to_json`) and the final `.FCStd` for debugging.
- Report: `results.json` plus `report.md` (and optionally a self-contained `report.html`) with a
  profile-by-category pass-rate table, failures linked to transcripts, and cost estimates when the
  profile defines prices in `options` (for example `price_in_per_mtok`). Don't hard-code prices.

### Record and replay for CI

- `--record` stores every provider HTTP exchange in a cassette file. `--replay` serves responses from
  the cassette through a `FakeHttp`-like client. Normal CI can then run the harness and a few tasks
  without API keys.
- Add a separate `workflow_dispatch` workflow (`.github/workflows/bench.yml`) that runs real models
  with repository secrets and uploads the report as an artifact.

## Acceptance criteria

- [ ] `cad-copilot bench` runs headless on FreeCAD 1.0 and the latest release, with at least two
      profiles, and writes `results.json` and `report.md`.
- [ ] 25 or more tasks, and every reference solution passes its task's checks (enforced by a test).
- [ ] Replay mode runs in the normal CI job without keys.
- [ ] One failing task doesn't stop the run. Timeouts per task are enforced.
- [ ] README: how to run it, how to add a task, and a results table from one real run.

## Tests

- Unit tests: task loading and validation, every check type against a fake shape description,
  report generation, and cassette record and replay.
- FreeCAD test: run all reference solutions and assert that they pass.

## Open questions

- Should results be published in the README or the docs per release?
- Should multi-turn tasks with a scripted user follow-up ("make it 10 mm taller") be in v1?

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
