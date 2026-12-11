# Benchmark: which models can actually do CAD

`cad-copilot bench` runs a set of CAD tasks against one or more model profiles, headless, and checks the
resulting geometry: number of solids, validity, bounding box, volume, holes, PartDesign use, spreadsheet
parameters that really drive the model, exported files and numeric answers. It writes a comparison report
(pass rate, steps, tool calls and errors, `run_python` use, tokens, time and, if you give prices, cost).

Use it to compare models before you pick one, and to catch regressions after changing the system prompt
(`cad_copilot/agent/prompts.py`) or a tool's description.

## Run it

The benchmark needs FreeCAD, like `chat`:

```bash
# FreeCAD's command-line interpreter
CAD_COPILOT_ARGS='bench --profile anthropic --profile openai' freecadcmd -c "import cad_copilot.cli as c; c.main()"

# or a Python that can import FreeCAD (conda-forge FreeCAD works as is; otherwise set FREECAD_LIB)
python -m cad_copilot bench --profile anthropic --profile openai --repeat 3 --out bench-results
```

Profiles come from the settings file (see `cad-copilot profiles`); preset ids such as `anthropic`, `openai`
and `gemini` work as names. `NAME=MODEL` benchmarks a profile with another model, for example
`--profile anthropic=claude-haiku-5-5`. Without `--profile` the active profile is used.

| Option | |
|---|---|
| `--tasks DIR` | tasks folder or one task file (default `cad_copilot/bench/suite/tasks`) |
| `--task ID`, `--category C` | only these tasks; wildcards like `--task 'param-*'` work (repeatable) |
| `--repeat N` | runs per task and profile; models are not deterministic, so use 3 or more for comparisons |
| `--out DIR` | results folder (default `bench-results`) |
| `--timeout S` | time limit per run (default: the task's `timeout`, else 600 s) |
| `--max-steps N` | model calls per turn (default: the task's `max_steps`, else 40) |
| `--python allow\|deny\|off` | `run_python`: auto-approve (default), decline every call, or don't offer the tool |
| `--jobs N` | runs in parallel, each in its own process |
| `--record DIR` / `--replay DIR` | store provider exchanges as cassettes / replay them without API keys |
| `--solutions` | run the reference solutions instead of a model (checks the checks) |
| `--min-pass-rate R` | exit with status 1 if the overall pass rate is below `R` (0 to 1) |
| `--list` | validate and list the tasks (no FreeCAD needed) |
| `--in-process` | no worker processes (for debugging; time limits then only apply between model steps) |

Each run gets a fresh document and a fresh agent built with `create_agent()`, with the same tools and
system prompt as the panel, the CLI and the web app, plus a short note that the run is headless, that
relative file paths stay in the run's folder and that nobody answers questions. `manage_document` is not
offered, so the model works on the one document. Your custom instructions and disabled tools from the
settings are not applied, so results stay comparable.

By default every run executes in its own worker process. A crash, a hung tool call or a model that runs
past the time limit is recorded for that run (`crashed`, `timeout`) and the benchmark continues. After the
time limit the run is cancelled; if a tool call still does not return, the worker is killed 3 minutes later.
Ctrl+C stops the benchmark and still writes the report for the runs that finished.

## Results

```
bench-results/
  results.json            every run: checks, status, steps, tool calls, tokens, time, cost
  report.md, report.html  summary per profile, pass rate per category, per-task table, failures
  runs/<profile>/<task>-<n>/
    transcript.md, transcript.json   the conversation (transcript.json loads with chat --resume)
    model.FCStd                      the final document
    measured.json                    what the checks saw
    files/                           files the model exported
    result.json, worker.log
```

A run **passes** when the model finished normally (status `done`) and every check passed. Other statuses are
`max_steps`, `timeout`, `refusal`, `error` (provider or harness error) and `crashed` (the worker process
died). The failures section of the report links each failed run to its transcript and model.

Costs are estimated when a profile has prices in its `options`, in dollars per million tokens:

```json
"options": {"price_in_per_mtok": 3.0, "price_out_per_mtok": 15.0,
            "price_cached_per_mtok": 0.3, "price_cache_write_per_mtok": 3.75}
```

Cache prices fall back to the input price. Nothing is hard-coded: prices change, so set your own.

## Tasks

A task is one JSON file in `cad_copilot/bench/suite/tasks/`, named after its id:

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
    {"type": "cyl_faces", "radius": 2.5, "count": 4, "through": true},
    {"type": "python", "label": "holes 8 mm from the corners", "function": "hole_positions",
     "args": {"radius": 2.5, "positions": [[8, 8], [72, 8], [8, 42], [72, 42]]}}
  ]
}
```

| Key | |
|---|---|
| `id` | lowercase letters, digits, `-` and `_`; the file name without `.json` |
| `category` | groups tasks in the report |
| `turns` | the user's messages, sent one after the other (a second turn is a scripted follow-up) |
| `start` | `null`, or a file in `cad_copilot/bench/suite/fixtures/` (STEP, IGES, BREP, STL, FCStd) imported before the first turn |
| `checks` | what must hold at the end |
| `description`, `timeout`, `max_steps` | optional: a note for people, seconds per run, model calls per turn |

The task set covers primitives and booleans, sketch and pad, holes, patterns, fillets and chamfers on
specific edges, shells, revolve, loft and sweep, parametric models (spreadsheets and expressions), edits to
an imported STEP file, measurement questions, export and a two-turn task. `cad-copilot bench --list` shows them.

### What is measured

The *result* is what a user would download: the visible top-level solids of the document (as `export_file`
chooses them), with their global placement. Leaving the original box visible next to the cut result is
therefore two solids. The bounding box is the exact one (not FreeCAD's padded `BoundBox`).

### Check types

| Type | Passes when | Keys |
|---|---|---|
| `solids` | the result has that many solids | `equals`, `min`, `max` |
| `valid` | the result is a valid closed solid: B-rep valid, `check(True)` clean, no open shells, no feature in error | |
| `bbox` | the bounding box matches within `tol` mm (default 0.01) | `size`, `min`, `max`, `center`, `tol`, `any_orientation` (compare sorted sizes) |
| `volume`, `area` | within `rel` (relative, default 0.001) or `tol` (absolute) | `value`, `rel`, `tol` |
| `cyl_faces` | that many cylinders of `radius` (± `tol`) | `radius`, `count`/`min`/`max`, `through`, `hole`, `axis` (`"x"`, `"y"`, `"z"`), `tol` |
| `uses_partdesign` | every result object is a PartDesign Body | `features`: feature types that must be in it, e.g. `["Pad", "Pocket"]` |
| `parameter` | a spreadsheet alias exists (`name`, or one of a list; case and `_` ignored), optionally with `value` | `name`, `value`, `tol` |
| `expression_drives` | after setting the alias to `value` and recomputing, the nested `checks` pass (the value is restored afterwards) | `parameter`, `value`, `checks` |
| `file_exported` | a file at `path` (relative to the run's folder) and/or of `format` was written and can be read; nested `checks` run on its content | `path`, `format`, `checks` |
| `answer_number` | the final answer contains the number (or one of a list) within `rel` (default 0.01) or `tol` | `value`, `rel`, `tol` |
| `python` | a function in `cad_copilot/bench/suite/checks.py` returns true | `function`, `args` |

Every check also takes an optional `label` for the report. Nested `checks` may use `solids`, `valid`,
`bbox`, `volume`, `area` and `cyl_faces`.

Cylinders on the same axis with the same radius count once, so a hole made of two half faces is one hole.
`hole` means concave (the material is outside, as in a drilled hole); `through` means a hole open at both
ends, so blind holes and counterbores are not through. Convex cylinders (bosses, fillets on outside edges)
have `hole: false`.

### Custom checks

`cad_copilot/bench/suite/checks.py` holds functions for anything else. Each is called inside FreeCAD as
`function(env, **args)`, where `env` has `App`, `doc`, `objects` (the result objects), `shape` (their
combined shape), `text` (the final answer), `workdir` (the run's folder) and `description` (what the
other checks see). Return `True`/`False` or `(ok, "detail")`. The file is parsed (not imported) when tasks
are loaded, so import FreeCAD modules inside the functions. Available now: `hole_positions`,
`planar_face`, `surface_count` and `distance_between_holes`.

### Reference solutions

Every task has a reference solution, `cad_copilot/bench/suite/solutions/<id>.py`: plain FreeCAD Python run in the same fresh
document (with the fixture already imported). It can use `App`/`FreeCAD`, `Part`, `Sketcher`, `math`, `doc`
(the document), `workdir` (where exports go) and `fixture`; for questions it sets `answer` to the final text.
The suite ships inside the package, where `pyflakes cad_copilot` lints it, so the solutions import what
they use (`import FreeCAD as App`, `doc = App.ActiveDocument`, `workdir = globals()["workdir"]`).
`cad-copilot bench --solutions` runs them, and a test runs all of them on every CI build, so a model is never
failed by a broken check.

### Adding a task

1. Write `cad_copilot/bench/suite/tasks/<id>.json`. Make the request unambiguous where the checks are strict (state axes
   and positions), or loosen the check (`any_orientation`, wider `tol`).
2. If it edits or measures an existing part, add the fixture to `cad_copilot/bench/suite/fixtures/` (the STEP fixtures are
   made by `cad_copilot/bench/suite/fixtures/make_fixtures.py`).
3. Write `cad_copilot/bench/suite/solutions/<id>.py` and check it: `cad-copilot bench --solutions --task <id>`.
4. Run it against a model or two and read the transcripts of the failures: is the model wrong, or the
   task?
5. `python -m pytest tests` checks the task file; `python -m pytest tests/freecad` runs every solution.

## Record and replay

`--record DIR` stores every provider HTTP exchange of each run as a cassette,
`DIR/<profile>/<task>-<n>.json`. `--replay DIR` runs those tasks again, serving the recorded responses in
place of the model: no network, no API key and no settings file are needed, because the cassette holds the
profile (without its key). The tools, FreeCAD, the measuring and the checks run for real, so a replay tests
everything except the model.

Cassettes never contain request headers (where API keys travel), the profile's key or extra headers, or
credentials in URLs. Request bodies are not stored either; replay serves responses in order and only checks
that each request goes to the same URL with the same number of messages. If the conversation goes
differently (for example because a tool now returns an error), the run fails with a clear message.

The normal CI build replays `bench/cassettes` on FreeCAD 1.0 and the latest release. The cassettes there
come from `tests/scripted_model.py`, a scripted stand-in model, so the replay needs no key. To replace them
with real recordings:

```bash
python -m cad_copilot bench --profile anthropic --task box-basic --task plate-4-holes --task param-plate \
  --record bench/cassettes --out /tmp/bench-record
```

## CI

- `.github/workflows/ci.yml` (every push): unit tests for tasks, checks, reports, cassettes and the runner;
  on FreeCAD, every reference solution, a scripted record and replay, and a replay of `bench/cassettes` with
  `--min-pass-rate 1`.
- `.github/workflows/bench.yml` (started by hand): runs real models with the repository secrets
  `ANTHROPIC_API_KEY`, `OPENAI_API_KEY` and `GEMINI_API_KEY`, adds the report to the job summary and uploads
  the results folder. Inputs: profiles, tasks, repeats, whether to record cassettes and the FreeCAD version.
  An optional secret `CAD_COPILOT_BENCH_CONFIG` holds a complete settings file, for your own profiles and
  prices.
