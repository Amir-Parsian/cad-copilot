# Benchmark results

Which models can actually build correct CAD parts with CAD Copilot, measured by `cad-copilot bench`
(see [benchmark.md](benchmark.md)): every run starts from an empty or imported document, the model works
with the same tools as in the app, and the result passes only if every geometric check passes.

## Published results

**No results are published yet.** No benchmark run against real models has been made for this page, so
there are no pass rates to show. Numbers appear here only from real runs made with the workflow below;
the reference solutions and the recorded cassettes in CI test the harness, not a model, and are not results.

<!-- bench-results:start -->
_No published runs yet._
<!-- bench-results:end -->

## The task set

| Tier | Tasks | What it covers |
|---|---:|---|
| `basic` | 33 | one or two features each: primitives and booleans, sketch and pad, holes and patterns, fillets and chamfers on chosen edges, shells, revolve, loft and sweep, spreadsheet parameters, edits to an imported STEP, measurement questions, export, a follow-up turn |
| `advanced` | 14 | realistic multi-feature parts: an electronics enclosure with screw bosses and a lid lip, a flange with a bolt circle and raised face, a shaft with keyway and retaining-ring groove, a V-belt pulley, a ribbed bracket with counterbores, an involute spur gear, a bent sheet-metal bracket, a pin assembly with a clearance check, a part toleranced with ISO fits, a heatsink, a fully parametric flange (hole count driven by a parameter), two multi-change edits of imported STEP parts and a three-turn design change |

`cad-copilot bench --list --tier advanced` lists them; each has a reference solution that passes its
checks in CI, so a failure is the model's. The advanced checks are strict: positions, counts and sizes
of every feature, volume to 0.1 %, planar faces at the right depth, separate regions in cross-sections,
tooth counts on three circles, gaps between assembled parts, parameters that really drive the model, and
toleranced diameters to ±0.001 mm.

## How to produce the table

You need FreeCAD (1.0 or later) and API keys for the models. Costs come from the `price_*` options of
the profiles, so set them if you want a cost column (see [benchmark.md](benchmark.md#results)).

**Locally**

```bash
export ANTHROPIC_API_KEY=... OPENAI_API_KEY=... GEMINI_API_KEY=...   # whichever profiles you run

# 3 repeats per task: models are not deterministic
python -m cad_copilot bench --profile anthropic --profile openai --profile gemini \
  --repeat 3 --jobs 2 --out bench-results

# the table, by tier (or --by category / --by difficulty); several result folders are pooled
python -m cad_copilot bench --table bench-results
python -m cad_copilot bench --table bench-results --update docs/results.md   # replace the table above
```

Then replace the "No results are published yet" paragraph above with the date, the model versions and
the FreeCAD version of the run (the table's last line lists them), and commit `docs/results.md`.

**In GitHub Actions** (no local setup): add the keys as repository secrets `ANTHROPIC_API_KEY`,
`OPENAI_API_KEY` and `GEMINI_API_KEY` (and optionally `CAD_COPILOT_BENCH_CONFIG`, a settings file with your
own profiles and prices), then run **Actions → Benchmark → Run workflow**. Choose the profiles, the tier
(`all`, `basic` or `advanced`) and the repeats. The job summary shows the pass-rate table and the full
report; the `bench-results` artifact holds `table.md` (paste it between the markers above, or run
`--update` on the downloaded folder), `results.json`, `report.html` and every transcript and model.

## Reading the table

- **Pass rate**: runs where the model finished normally and every check passed, over all runs (repeats
  count separately). The **all** row pools the tiers.
- **Steps**: model calls per run (the agent's turns), **tokens**: input (including cached) / output per
  run, **cost** and **time**: per run.
- Rows marked *replayed cassettes* or *reference solutions* are harness checks, not model results; don't
  publish them as model scores.

CAD Copilot can also produce submissions for the external [CADGenBench](cadgenbench.md) leaderboard.
