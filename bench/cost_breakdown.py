"""Where the input tokens of a turn go, measured on real request bodies (the numbers in docs/cost.md).

Runs conversations through the real agent and the real FreeCAD tools, records every request the
agent sends, and rebuilds each request's body with the Anthropic, OpenAI and Gemini adapters to
measure it (see ``cad_copilot/bench/costs.py``):

- ``enclosure``: a scripted, enclosure-like conversation (the README example: block, fillets,
  shell, checks, a screenshot, then a follow-up turn), standing in for a model's tool calls;
- the recorded benchmark cassettes in ``bench/cassettes`` (replayed, so the requests are exactly the
  ones that produced those recordings).

Nothing is sent anywhere and no API key is needed. Token counts are estimates (4 characters per
token, documented formulas for images). Run with a Python that can import FreeCAD::

    FREECAD_LIB=/path/to/freecad/lib python bench/cost_breakdown.py [--json out.json]
"""

import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from cad_copilot.cli import find_freecad  # noqa: E402

# Import FreeCAD before anything else: its start-up removes some names (json, tempfile, ...) from
# the __main__ module's globals.
HAVE_FREECAD = find_freecad()

import argparse  # noqa: E402
import json  # noqa: E402
import tempfile  # noqa: E402

from cad_copilot.llm.types import ChatRequest, ChatResponse, Message, TextBlock, ToolCall, ToolResult, ToolSpec, Usage  # noqa: E402
from cad_copilot.llm.types import STOP_END, STOP_TOOL_USE  # noqa: E402

PROMPT = ("Make a 60 x 40 x 20 mm enclosure with 2 mm walls, open at the top, and 3 mm fillets on the "
          "outside vertical edges.")
FOLLOW_UP = "Add a 6 mm cable hole in the middle of the front wall."


def _created(results, i=0):
    return json.loads(results[i])["created"]["name"]


def _names(results):
    return [e["name"] for e in json.loads(results[0])["elements"]]


def enclosure_script():
    """Steps of the scripted model: functions of (previous tool results, state) returning (text, calls)."""
    def call(name, **args):
        return (name, args)

    def s0(r, st):
        return ("I'll make the outer block, round its vertical edges, then hollow it out from the top.",
                [call("create_primitive", kind="box", length=60, width=40, height=20, label="Enclosure")])

    def s1(r, st):
        st["box"] = _created(r)
        return ("", [call("get_topology", object=st["box"], kind="edges", aligned="z")])

    def s2(r, st):
        return ("", [call("fillet", object=st["box"], edges=_names(r), radius=3, label="Enclosure")])

    def s3(r, st):
        st["fillet"] = _created(r)
        return ("", [call("get_topology", object=st["fillet"], kind="faces", at="max_z")])

    def s4(r, st):
        return ("", [call("shell", object=st["fillet"], faces=_names(r)[:1], thickness=2, inward=True,
                          label="Enclosure")])

    def s5(r, st):
        st["shell"] = _created(r)
        return ("", [call("check_geometry", object=st["shell"]), call("measure", a=st["shell"])])

    def s6(r, st):
        st["volume"] = json.loads(r[1]).get("volume")
        return ("", [call("capture_view", view="iso")])

    def s7(r, st):
        return ("The enclosure is 60 x 40 x 20 mm with 2 mm walls, open at the top, and 3 mm fillets on "
                "the four outside vertical edges (volume %.0f mm³)." % (st.get("volume") or 0), [])

    def f0(r, st):
        return ("", [call("create_primitive", kind="cylinder", radius=3, height=10, position=[30, -4, 10],
                          rotation_axis=[1, 0, 0], rotation_angle=-90, label="Cable hole")])

    def f1(r, st):
        return ("", [call("boolean", operation="cut", base=st["shell"], tools=[_created(r)], label="Enclosure")])

    def f2(r, st):
        st["shell"] = _created(r)
        return ("", [call("check_geometry", object=st["shell"])])

    def f3(r, st):
        return ("Added a 6 mm hole through the middle of the front wall, 10 mm above the floor.", [])

    return [PROMPT, [s0, s1, s2, s3, s4, s5, s6, s7]], [FOLLOW_UP, [f0, f1, f2, f3]]


class Capture:
    """Wraps an agent's provider: records every request; answers from a script, or passes the request
    on to the provider (replaying a cassette)."""

    def __init__(self, agent, steps=None):
        self.requests = []
        self.steps = list(steps or [])
        self.state = {}
        self.count = 0
        self._generate = agent.provider.generate
        agent.provider.generate = self.generate

    def generate(self, request, on_event=None, cancel=None):
        self.requests.append(ChatRequest(request.system, list(request.messages), list(request.tools),
                                         request.max_tokens))
        if not self.steps:
            return self._generate(request, on_event, cancel)
        last = request.messages[-1]
        results = [b.text for b in last.content if isinstance(b, ToolResult)]
        text, calls = self.steps.pop(0)(results, self.state)
        self.count += 1
        blocks = ([TextBlock(text)] if text else []) + [
            ToolCall("call_%d_%d" % (self.count, i), name, args) for i, (name, args) in enumerate(calls)]
        return ChatResponse(Message("assistant", blocks), STOP_TOOL_USE if calls else STOP_END, usage=Usage(0, 0))


def run_enclosure(tool_set):
    from cad_copilot.bench.runner import BENCH_ENVIRONMENT, FreeCADBackend, bench_settings
    from cad_copilot.config import Profile
    from cad_copilot.copilot import create_agent

    backend = FreeCADBackend()
    profile = Profile(id="measure", name="measure", kind="openai", model="gpt-5",
                      base_url="https://api.openai.com/v1", api_key="measure")
    with tempfile.TemporaryDirectory() as files:
        ctx = backend.setup(None, files)
        try:
            settings = bench_settings(profile, "allow", 40)
            settings.tool_set = tool_set
            agent = create_agent(settings, profile, gui=False, approver=lambda n, a: True, tool_context=ctx,
                                 environment=BENCH_ENVIRONMENT)
            cap = Capture(agent)
            turns = []
            for prompt, steps in enclosure_script():
                cap.steps = list(steps)
                res = agent.run(prompt)
                turns.append({"status": res.status, "steps": res.steps, "error": res.error})
            errors = sum(1 for m in agent.messages for b in m.content if isinstance(b, ToolResult) and b.is_error)
            return cap.requests, {"turns": turns, "tool_errors": errors, "registry": agent.registry}
        finally:
            backend.teardown()


def run_cassettes(cassette_dir):
    from cad_copilot.bench.runner import BenchOptions, FreeCADBackend, execute, plan_runs
    from cad_copilot.bench.tasks import load_suite
    from cad_copilot.copilot import create_agent

    suite = load_suite()
    out = []
    with tempfile.TemporaryDirectory() as tmp:
        options = BenchOptions(out_dir=tmp, mode="replay", cassette_dir=cassette_dir, isolate=False)
        backend = FreeCADBackend()
        for spec in plan_runs(suite, suite.select(), [], options):
            caps = []

            def factory(*args, **kwargs):
                agent = create_agent(*args, **kwargs)
                caps.append(Capture(agent))
                return agent

            result = execute(spec, backend, agent_factory=factory)
            out.append((spec.task["id"], caps[0].requests if caps else [], result))
    return out


def raw_descriptions(requests, registry):
    """The requests as they were before tool descriptions were compacted."""
    out = []
    for r in requests:
        tools = [ToolSpec(t.name, registry.get(t.name).description if registry.get(t.name) else t.description,
                          t.parameters) for t in r.tools]
        out.append(ChatRequest(r.system, r.messages, tools, r.max_tokens))
    return out


def table(rows, head):
    lines = ["| " + " | ".join(head) + " |", "|" + "|".join("---:" if i else "---" for i in range(len(head))) + "|"]
    lines += ["| " + " | ".join(str(c) for c in row) + " |" for row in rows]
    return "\n".join(lines)


def k(n):
    return "{:,}".format(int(n))


def usd(x):
    return "-" if x is None else "$%.3f" % x


def report(data):
    from cad_copilot.bench.costs import COMPONENTS

    parts = []
    enc = data["enclosure"]
    parts.append("Enclosure conversation: %d requests (%s); %d tool errors." % (
        len(enc["after"]["anthropic"]["steps"]),
        ", ".join("%s %d steps" % (t["status"], t["steps"]) for t in enc["info"]["turns"]),
        enc["info"]["tool_errors"]))
    a = enc["after"]["anthropic"]["steps"]
    rows = []
    for i, s in enumerate(a):
        c = s["components"]
        rows.append([i + 1, s["messages"], k(c["tools"]), k(c["system"]), k(c["context"] + c["user"]),
                     k(c["assistant"]), k(c["tool_results"]), k(c["images"]), k(c["structure"]), k(s["total"]),
                     k(s["cache"]["cached"])])
    parts.append("Per request (Anthropic body, estimated tokens):\n\n" + table(rows, [
        "Step", "Msgs", "Tools", "System", "User+context", "Assistant", "Tool results", "Images", "JSON", "Total",
        "Cached"]))
    rows = []
    for variant in ("before", "after", "lean"):
        for name in ("anthropic", "openai", "gemini"):
            t = enc[variant][name]["totals"]
            rows.append([variant, name, enc[variant][name]["model"], k(t["components"]["tools"]),
                         k(t["input_tokens"]), k(t["cached"]), k(t["cache_write"]), k(t["uncached"]),
                         usd(t["cost_without_cache"]), usd(t["cost"])])
    parts.append("Totals over the conversation (input side only):\n\n" + table(rows, [
        "Variant", "Provider", "Model", "Tool tokens", "Input tokens", "Cached", "Cache writes", "Uncached",
        "Cost, no cache", "Cost, cached"]))
    comp = enc["after"]["anthropic"]["totals"]["components"]
    total = float(sum(comp.values())) or 1.0
    parts.append("Share of all input tokens (after, Anthropic): " + ", ".join(
        "%s %.0f%%" % (c, 100 * comp[c] / total) for c in COMPONENTS))
    rows = []
    for item in data["cassettes"]:
        rows.append([item["task"], item["requests"], item["status"]] + [
            k(item[n]["totals"]["input_tokens"]) for n in ("anthropic", "openai", "gemini")] + [
            k(item["anthropic"]["totals"]["cached"])])
    parts.append("Benchmark cassettes (replayed):\n\n" + table(rows, [
        "Task", "Requests", "Status", "Anthropic in", "OpenAI in", "Gemini in", "Anthropic cached"]))
    return "\n\n".join(parts)


def main(argv=None):
    from cad_copilot.bench.costs import breakdown

    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--json", help="also write the full measurement here")
    ap.add_argument("--cassettes", default=os.path.join(ROOT, "bench", "cassettes"))
    args = ap.parse_args(argv)
    if not HAVE_FREECAD:
        print("FreeCAD could not be imported; set FREECAD_LIB or run with FreeCAD's Python.", file=sys.stderr)
        return 2

    full, info = run_enclosure("full")
    lean, _ = run_enclosure("lean")
    registry = info.pop("registry")
    before = raw_descriptions(full, registry)
    enc = {"info": info, "before": {}, "after": {}, "lean": {}}
    for name in ("anthropic", "openai", "gemini"):
        enc["before"][name] = breakdown(name, before, system_breakpoint=False)
        enc["after"][name] = breakdown(name, full)
        enc["lean"][name] = breakdown(name, lean)
    cassettes = []
    for task, requests, result in run_cassettes(args.cassettes):
        item = {"task": task, "requests": len(requests), "status": result.get("status"),
                "passed": result.get("passed")}
        for name in ("anthropic", "openai", "gemini"):
            item[name] = breakdown(name, requests)
        cassettes.append(item)
    data = {"enclosure": enc, "cassettes": cassettes}
    print(report(data))
    if args.json:
        with open(args.json, "w", encoding="utf-8") as fh:
            json.dump(data, fh, indent=1)
    return 0


if __name__ == "__main__":
    sys.exit(main())
