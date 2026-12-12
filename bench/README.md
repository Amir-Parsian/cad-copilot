# Benchmark suite

Tasks, fixtures, reference solutions and custom checks for `cad-copilot bench`.

- `tasks/<id>.json`: the request (`turns`) and the geometric `checks`; `"tier": "advanced"` marks the
  realistic multi-feature parts (the rest are `basic`)
- `fixtures/`: start models for edit and measurement tasks (`make_fixtures.py` regenerates them)
- `solutions/<id>.py`: reference solution per task, plain FreeCAD Python; `cad-copilot bench --solutions` runs them
- `checks.py`: functions for `"type": "python"` checks
- `cassettes/`: recorded provider exchanges that CI replays without API keys

See [docs/benchmark.md](../docs/benchmark.md); published pass rates: [docs/results.md](../docs/results.md).
