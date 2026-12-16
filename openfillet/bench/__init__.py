"""Benchmark harness: run CAD tasks against model profiles and check the geometry.

* ``tasks``    - load and validate task files (built-in: ``suite/tasks/*.json``).
* ``checks``   - evaluate a task's checks against a *shape description* (plain data, no FreeCAD).
* ``measure``  - build that description from the FreeCAD document after a run (FreeCAD side).
* ``cassette`` - record provider HTTP exchanges and replay them without API keys.
* ``runner``   - run tasks (one fresh document and agent per run, each in its own process).
* ``report``   - ``results.json``, ``report.md`` and ``report.html``.

Like the rest of the package this only uses the standard library and imports FreeCAD lazily.
"""
