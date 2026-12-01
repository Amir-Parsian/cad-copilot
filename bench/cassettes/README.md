# Benchmark cassettes

Recorded provider exchanges that CI replays on every push (`cad-copilot bench --replay bench/cassettes`),
so the benchmark harness, the tools and the checks are exercised on FreeCAD without API keys.

The cassettes in `scripted/` were recorded from `tests/scripted_model.py`, a scripted stand-in for a model
that answers these seven tasks with fixed tool calls over the OpenAI-compatible protocol. They say nothing
about any real model. Re-record them after changing a tool those scripts call:

    python tests/scripted_model.py --record bench/cassettes

Recordings of real models can sit next to them (one folder per profile):

    python -m cad_copilot bench --profile anthropic --task box-basic --task plate-4-holes --record bench/cassettes

Cassettes hold no API keys or request headers. See docs/benchmark.md.
