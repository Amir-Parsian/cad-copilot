"""Benchmark tasks: one JSON file per task.

A suite is a folder laid out like ``bench/``::

    bench/
      tasks/<id>.json        the tasks
      fixtures/              start models for edit tasks (STEP, IGES, BREP, STL, FCStd)
      solutions/<id>.py      reference solution per task (plain FreeCAD Python)
      checks.py              functions for "python" checks

A task file::

    {
      "id": "plate-4-holes",
      "category": "holes",
      "start": null,
      "turns": ["Make a 80 x 50 x 6 mm plate with four 5 mm through holes 8 mm from each corner."],
      "checks": [{"type": "solids", "equals": 1}, {"type": "valid"}]
    }

Optional keys: ``description`` (a note for people), ``timeout`` (seconds per run) and ``max_steps``
(model calls per turn).
"""

from __future__ import annotations

import ast
import json
import os
import re
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Sequence

from .checks import validate_check

TASK_KEYS = ("id", "category", "description", "start", "turns", "checks", "timeout", "max_steps")
_ID = re.compile(r"^[a-z0-9][a-z0-9_-]*$")


class TaskError(ValueError):
    """A task file is missing, unreadable or invalid. The message lists every problem."""


@dataclass
class Task:
    id: str
    category: str
    turns: List[str]
    checks: List[Dict[str, Any]]
    start: Optional[str] = None
    description: str = ""
    timeout: Optional[float] = None
    max_steps: Optional[int] = None
    path: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return {k: getattr(self, k) for k in TASK_KEYS}


@dataclass
class Suite:
    """Where a set of tasks and their fixtures, solutions and custom checks live."""

    root: str
    tasks_dir: str
    tasks: List[Task] = field(default_factory=list)

    @property
    def fixtures_dir(self) -> str:
        return os.path.join(self.root, "fixtures")

    @property
    def solutions_dir(self) -> str:
        return os.path.join(self.root, "solutions")

    @property
    def checks_file(self) -> str:
        return os.path.join(self.root, "checks.py")

    def fixture_path(self, task: Task) -> Optional[str]:
        return os.path.join(self.fixtures_dir, task.start) if task.start else None

    def solution_path(self, task: Task) -> str:
        return os.path.join(self.solutions_dir, task.id + ".py")

    def get(self, task_id: str) -> Task:
        for t in self.tasks:
            if t.id == task_id:
                return t
        raise KeyError(task_id)

    def select(self, ids: Sequence[str] = (), categories: Sequence[str] = ()) -> List[Task]:
        """Tasks matching any of ``ids`` (shell-style patterns allowed) and any of ``categories``."""
        import fnmatch

        out = []
        for t in self.tasks:
            if ids and not any(fnmatch.fnmatchcase(t.id, pattern) for pattern in ids):
                continue
            if categories and t.category not in categories:
                continue
            out.append(t)
        return out


def default_tasks_dir() -> str:
    """``bench/tasks`` next to the package (a git checkout), else in the current folder."""
    here = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    candidate = os.path.join(here, "bench", "tasks")
    return candidate if os.path.isdir(candidate) else os.path.join("bench", "tasks")


def python_check_names(path: str) -> Optional[List[str]]:
    """Top-level function names in a checks.py (parsed, not imported), or None if there is no file."""
    if not os.path.isfile(path):
        return None
    with open(path, "r", encoding="utf-8") as fh:
        tree = ast.parse(fh.read(), path)
    return [n.name for n in tree.body if isinstance(n, ast.FunctionDef) and not n.name.startswith("_")]


def validate_task(data: Any, where: str = "task", fixtures_dir: Optional[str] = None,
                  python_checks: Optional[Sequence[str]] = None) -> Task:
    """Turn a task's JSON data into a :class:`Task`, raising :class:`TaskError` with every problem."""
    if not isinstance(data, dict):
        raise TaskError("%s: a task must be a JSON object" % where)
    errors = []
    for key in data:
        if key not in TASK_KEYS:
            errors.append("%s: unknown key %r (allowed: %s)" % (where, key, ", ".join(TASK_KEYS)))
    tid = data.get("id")
    if not isinstance(tid, str) or not _ID.match(tid):
        errors.append("%s: 'id' must be lowercase letters, digits, '-' or '_'" % where)
    if not isinstance(data.get("category"), str) or not data.get("category", "").strip():
        errors.append("%s: 'category' is required" % where)
    turns = data.get("turns")
    if not isinstance(turns, list) or not turns or not all(isinstance(t, str) and t.strip() for t in turns):
        errors.append("%s: 'turns' must be a non-empty list of requests" % where)
    start = data.get("start")
    if start is not None:
        if not isinstance(start, str) or not start.strip() or os.path.basename(start) != start:
            errors.append("%s: 'start' must be a file name in the fixtures folder, or null" % where)
        elif fixtures_dir is not None and not os.path.isfile(os.path.join(fixtures_dir, start)):
            errors.append("%s: fixture %s not found in %s" % (where, start, fixtures_dir))
    for key, kind in (("timeout", (int, float)), ("max_steps", int)):
        value = data.get(key)
        if value is not None and (isinstance(value, bool) or not isinstance(value, kind) or value <= 0):
            errors.append("%s: %r must be a positive number" % (where, key))
    if not isinstance(data.get("description", ""), str):
        errors.append("%s: 'description' must be a string" % where)
    checks = data.get("checks")
    if not isinstance(checks, list) or not checks:
        errors.append("%s: 'checks' must be a non-empty list" % where)
        checks = []
    for i, check in enumerate(checks):
        errors += validate_check(check, "%s: checks[%d]" % (where, i))
        if isinstance(check, dict) and check.get("type") == "python" and python_checks is not None:
            if check.get("function") not in python_checks:
                errors.append("%s: checks[%d]: no function %r in checks.py" % (where, i, check.get("function")))
    if errors:
        raise TaskError("\n".join(errors))
    return Task(
        id=tid,
        category=data["category"].strip(),
        turns=[t.strip() for t in turns],
        checks=checks,
        start=start,
        description=data.get("description", ""),
        timeout=float(data["timeout"]) if data.get("timeout") is not None else None,
        max_steps=data.get("max_steps"),
    )


def load_task(path: str, fixtures_dir: Optional[str] = None, python_checks: Optional[Sequence[str]] = None) -> Task:
    name = os.path.basename(path)
    try:
        with open(path, "r", encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError) as exc:
        raise TaskError("%s: %s" % (name, exc))
    task = validate_task(data, name, fixtures_dir, python_checks)
    if os.path.splitext(name)[0] != task.id:
        raise TaskError("%s: the file name must be the task id (%s.json)" % (name, task.id))
    task.path = os.path.abspath(path)
    return task


def load_suite(path: Optional[str] = None) -> Suite:
    """Load every task in a tasks folder (or one task file). Raises TaskError listing all problems."""
    path = os.path.abspath(path or default_tasks_dir())
    if os.path.isfile(path):
        files, tasks_dir = [path], os.path.dirname(path)
    elif os.path.isdir(path):
        tasks_dir = path
        files = sorted(os.path.join(path, f) for f in os.listdir(path) if f.endswith(".json"))
    else:
        raise TaskError("no tasks found at %s" % path)
    suite = Suite(root=os.path.dirname(tasks_dir), tasks_dir=tasks_dir)
    try:
        python_checks = python_check_names(suite.checks_file)
    except SyntaxError as exc:
        raise TaskError("%s: %s" % (suite.checks_file, exc))
    errors = []
    seen = set()
    for f in files:
        try:
            task = load_task(f, suite.fixtures_dir, python_checks if python_checks is not None else [])
        except TaskError as exc:
            errors.append(str(exc))
            continue
        if task.id in seen:
            errors.append("%s: duplicate task id %s" % (os.path.basename(f), task.id))
            continue
        seen.add(task.id)
        suite.tasks.append(task)
    if errors:
        raise TaskError("\n".join(errors))
    if not suite.tasks:
        raise TaskError("no tasks found in %s" % path)
    return suite
