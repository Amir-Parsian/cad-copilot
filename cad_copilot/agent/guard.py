"""Loop guard: notice a tool loop that is not getting anywhere, nudge the model, and stop if it goes on.

The step limit (``AgentSettings.max_steps``) is the last line of defence. Before it, the guard watches
each step's tool calls and results and the document's state:

- **repeat**: the same tool with the same arguments, again and again, while the model does not change;
- **failures**: the same tool failing several times in a row (with any arguments);
- **idle**: many steps in a row without a change to the model (or an exported file);
- **oscillation**: the model going back to a state it had already left (an undo and redo, or two edits
  that cancel out), or the same two steps alternating.

The first time a pattern reaches its ``*_nudge`` threshold the model gets a short note with the tool
results, asking it to change course, finish, or ask the user. At ``*_stop`` the turn ends with status
"loop". The document's state comes from a *fingerprint* (``ToolContext.document_fingerprint``) when
the tool context has one; otherwise a successful modifying tool call counts as a change.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any, Dict, Hashable, List, NamedTuple, Optional, Sequence, Set

from ..llm.types import ToolCall, ToolResult


@dataclass
class GuardSettings:
    enabled: bool = True
    repeat_nudge: int = 3  # identical calls since the model last changed
    repeat_stop: int = 5
    failure_nudge: int = 3  # failures of one tool in a row
    failure_stop: int = 5
    idle_nudge: int = 10  # steps in a row without a change
    idle_stop: int = 20
    oscillation_nudge: int = 2  # returns to an earlier state
    oscillation_stop: int = 4


class Verdict(NamedTuple):
    kind: str  # repeat | failures | idle | oscillation
    action: str  # nudge | stop
    message: str


# Tools whose success is progress even though they leave the document as it is.
OUTPUT_PREFIXES = ("export_",)


def call_signature(call: ToolCall) -> str:
    try:
        args = json.dumps(call.arguments, sort_keys=True, ensure_ascii=False, default=str)
    except (TypeError, ValueError):
        args = repr(call.arguments)
    return "%s %s" % (call.name, args)


class LoopGuard:
    def __init__(self, settings: Optional[GuardSettings] = None) -> None:
        self.settings = settings or GuardSettings()
        self.begin_turn()

    def begin_turn(self, fingerprint: Optional[Hashable] = None) -> None:
        self.repeats: Dict[str, int] = {}
        self.failures: Dict[str, int] = {}
        self.idle = 0
        self.revisits = 0
        self.alternations = 0
        self.fingerprint = fingerprint
        self.states: List[Hashable] = [fingerprint] if fingerprint is not None else []
        self.steps: List[str] = []
        self.nudged: Set[Any] = set()
        self.verdicts: List[Verdict] = []

    # ------------------------------------------------------------------
    def observe(self, calls: Sequence[ToolCall], results: Sequence[ToolResult], mutating: Set[str],
                fingerprint: Optional[Hashable] = None) -> Optional[Verdict]:
        """Record one step (its calls, their results, which tools modify the document, and the
        document's fingerprint after the step, or None if there is none). Returns what to do."""
        s = self.settings
        if not s.enabled or not calls:
            return None
        by_id = {r.tool_call_id: r for r in results}
        modified = output = False
        failed_now: List[str] = []
        for call in calls:
            res = by_id.get(call.id)
            ok = res is not None and not res.is_error
            if ok:
                self.failures[call.name] = 0
                if call.name in mutating:
                    modified = True
                if call.name.startswith(OUTPUT_PREFIXES):
                    output = True
            elif res is not None:
                self.failures[call.name] = self.failures.get(call.name, 0) + 1
                failed_now.append(call.name)

        # did the model change?
        if fingerprint is not None and self.fingerprint is not None:
            changed = fingerprint != self.fingerprint
        else:
            changed = modified
        if fingerprint is not None:
            if changed and fingerprint in self.states:
                self.revisits += 1
            if changed or not self.states:
                self.states.append(fingerprint)
            self.fingerprint = fingerprint
        progress = changed or output

        if progress:
            self.repeats = {}
            self.idle = 0
        else:
            self.idle += 1
        for call in calls:
            sig = call_signature(call)
            self.repeats[sig] = self.repeats.get(sig, 0) + 1

        step = " | ".join(sorted(call_signature(c) for c in calls))
        self.steps.append(step)
        if fingerprint is None and len(self.steps) >= 4:
            a, b, c, d = self.steps[-4:]
            if a == c and b == d and a != b:
                self.alternations += 1

        verdicts: List[Verdict] = []
        # repeat
        sig, count = max(self.repeats.items(), key=lambda kv: kv[1]) if self.repeats else ("", 0)
        name = sig.split(" ", 1)[0]
        if count >= s.repeat_stop:
            verdicts.append(Verdict("repeat", "stop", "the copilot called %s with the same arguments %d times without "
                                    "changing the model" % (name, count)))
        elif count >= s.repeat_nudge and ("repeat", sig) not in self.nudged:
            self.nudged.add(("repeat", sig))
            verdicts.append(Verdict("repeat", "nudge", "You have called %s with the same arguments %d times and the "
                                    "model has not changed in between. Repeating it will not give a different result: "
                                    "use what it returned, try another approach, or tell the user what is blocking "
                                    "you." % (name, count)))
        # failures
        worst = max(failed_now, key=lambda n: self.failures.get(n, 0)) if failed_now else ""
        fails = self.failures.get(worst, 0) if worst else 0
        if fails >= s.failure_stop:
            verdicts.append(Verdict("failures", "stop", "%s failed %d times in a row" % (worst, fails)))
        elif fails >= s.failure_nudge and ("failures", worst, fails // s.failure_nudge) not in self.nudged:
            self.nudged.add(("failures", worst, fails // s.failure_nudge))
            verdicts.append(Verdict("failures", "nudge", "%s has failed %d times in a row. Read its error messages, "
                                    "check your assumptions (get_document_info, get_topology), and change the approach "
                                    "instead of retrying small variations; if it cannot be done this way, say so to "
                                    "the user." % (worst, fails)))
        # idle
        if self.idle >= s.idle_stop:
            verdicts.append(Verdict("idle", "stop", "%d model calls in a row did not change the model" % self.idle))
        elif self.idle >= s.idle_nudge and "idle" not in self.nudged:
            self.nudged.add("idle")
            verdicts.append(Verdict("idle", "nudge", "The last %d steps did not change the model. If the request is "
                                    "done, give your summary now; if you are stuck, explain the problem to the user "
                                    "and ask how to proceed." % self.idle))
        # oscillation
        swings = max(self.revisits, self.alternations)
        if swings >= s.oscillation_stop:
            verdicts.append(Verdict("oscillation", "stop", "the copilot kept going back and forth between the same "
                                    "states of the model"))
        elif swings >= s.oscillation_nudge and "oscillation" not in self.nudged:
            self.nudged.add("oscillation")
            verdicts.append(Verdict("oscillation", "nudge", "The model went back to a state it had already been in "
                                    "(%d times this turn): you are undoing and redoing the same changes. Decide on "
                                    "one approach and keep it, or ask the user which result they want." % swings))
        if not verdicts:
            return None
        self.verdicts.extend(verdicts)
        stops = [v for v in verdicts if v.action == "stop"]
        if stops:
            return stops[0]
        if len(verdicts) == 1:
            return verdicts[0]
        return Verdict(verdicts[0].kind, "nudge", " ".join(v.message for v in verdicts))


NUDGE_PREFIX = "[CAD Copilot loop guard]"


def nudge_text(verdict: Verdict) -> str:
    return NUDGE_PREFIX + " " + verdict.message


def stop_text(verdict: Verdict) -> str:
    return ("Stopped: %s. The turn ended so it does not keep spending tokens; send a message to continue "
            "(for example with a different approach or more details)." % verdict.message)


def guard_from(values: Dict[str, Any]) -> GuardSettings:
    """GuardSettings from a dict (unknown keys ignored, bad values keep the default)."""
    g = GuardSettings()
    for key, value in (values or {}).items():
        if key == "enabled":
            g.enabled = bool(value)
        elif hasattr(g, key) and isinstance(value, int) and not isinstance(value, bool) and value > 0:
            setattr(g, key, value)
    return g
