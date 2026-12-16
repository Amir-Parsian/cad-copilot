"""A time budget for drawing tools, so heavy models degrade gracefully instead of running unbounded.

TechDraw's hidden-line removal runs in C++ and cannot be interrupted, so the budget is checked
between the expensive steps: before projecting the isometric view (estimated from how long the
orthographic views took) and while planning automatic dimensions. What is left out is reported to
the caller. No FreeCAD import here, so the logic is unit-tested with plain Python.
"""

from __future__ import annotations

import time
from typing import Any, Callable, Dict, List, Optional


DEFAULT_TIME_BUDGET = 60.0  # seconds for one drawing tool call; 0 or less means no limit


class DrawingBudget:
    """Elapsed time against a budget in seconds (None, 0 or less: unlimited) and what was skipped."""

    def __init__(self, seconds: Optional[float] = DEFAULT_TIME_BUDGET,
                 clock: Callable[[], float] = time.monotonic) -> None:
        self.seconds = float(seconds) if seconds is not None and seconds > 0 else None
        self.clock = clock
        self.start = clock()
        self.skipped: List[str] = []

    def elapsed(self) -> float:
        return self.clock() - self.start

    def remaining(self) -> float:
        return float("inf") if self.seconds is None else self.seconds - self.elapsed()

    def exceeded(self) -> bool:
        return self.remaining() <= 0.0

    def allows(self, estimate: float) -> bool:
        """True if a step expected to take ``estimate`` seconds still fits in the budget."""
        return self.seconds is None or estimate <= self.remaining()

    def skip(self, what: str) -> None:
        if what not in self.skipped:
            self.skipped.append(what)

    def report(self, out: Dict[str, Any]) -> Dict[str, Any]:
        """Add 'skipped' (and the budget) to a tool result when something was left out."""
        if self.skipped:
            out["skipped"] = list(self.skipped)
            out["time_budget_s"] = self.seconds
            out["elapsed_s"] = round(self.elapsed(), 1)
        return out


def iso_estimate(ortho_seconds: float, model_edges: int) -> float:
    """Expected seconds to project the isometric view, from the time the orthographic views took.

    Hidden-line removal of an oblique view grows faster with the model's edge count than that of
    the axis-aligned views (every cylinder gets silhouettes): measured, the isometric view takes
    about as long as all orthographic views together at 1000 edges, and proportionally longer
    above that.
    """
    return max(0.0, ortho_seconds) * max(1.0, model_edges / 1000.0)
