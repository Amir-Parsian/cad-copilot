"""Web app cost control: cost in the usage events, the usage endpoint, budgets (warn, stop, continue
anyway), loop guard events, and the cost settings. Uses the fakes of test_web.py (no FreeCAD)."""

import json
import os

import pytest

from cad_copilot.config import Profile, Settings
from cad_copilot.llm import ChatResponse, Message
from cad_copilot.llm.pricing import PRICE_KEYS
from cad_copilot.llm.types import STOP_END, STOP_TOOL_USE, TextBlock, ToolCall, Usage
from cad_copilot.web.settings import apply_update, public_settings
from cad_copilot.web.store import StoreError
import test_web
from test_web import new_project

web = test_web.web  # the web app fixture, with its fakes


def billed(blocks, usage, stop=None):
    def respond(request, on_event, cancel):
        return ChatResponse(Message("assistant", list(blocks)), stop or (STOP_TOOL_USE if any(
            isinstance(b, ToolCall) for b in blocks) else STOP_END), usage=usage)
    return respond


def priced(web, inp=4.0, out=20.0):
    web.settings.profiles[0].options.update({PRICE_KEYS["input"]: inp, PRICE_KEYS["output"]: out})


def test_usage_events_and_endpoint(web):
    c = web.client
    priced(web)
    pid = new_project(c)
    assert c.json("GET", "/api/projects/%s/usage" % pid)[1]["conversation"]["calls"] == 0
    web.provider.script = [billed([ToolCall("t1", "add_object", {"name": "a"})], Usage(10000, 500, 90000, 0)),
                           billed([TextBlock("Done.")], Usage(1000, 100, 100000, 500))]
    events = c.chat(pid, "add a")
    usage = [e for e in events if e["kind"] == "usage"]
    assert len(usage) == 2 and usage[-1]["cached"] == 190000
    cost = usage[-1]["cost"]
    assert cost["price"]["input"] == 4 and cost["price"]["source"] == "profile"
    p = cost["price"]  # a profile price without cache prices bills cache reads and writes at the input price
    assert (p["cached"], p["cache_write"]) == (4, 4)
    want = (11000 * 4 + 190000 * 4 + 500 * 4 + 600 * 20) / 1e6
    assert cost["turn"]["cost"] == pytest.approx(want) and cost["turn"]["calls"] == 2
    status, data = c.json("GET", "/api/projects/%s/usage" % pid)
    assert status == 200
    assert data["conversation"]["cost"] == pytest.approx(want) and data["project"]["calls"] == 2
    assert data["turns"][-1]["status"] == "done" and data["prices_checked"] and data["budgets"] == []
    assert os.path.isfile(os.path.join(web.store.project_dir(pid), "usage.json"))
    # persisted per project: a restarted service reads it back
    service = web.new_service()
    assert service.usage(pid)["project"]["calls"] == 2
    # a new conversation starts a new conversation tally; the project keeps its total
    assert c.json("POST", "/api/projects/%s/reset" % pid)[0] == 200
    data = c.json("GET", "/api/projects/%s/usage" % pid)[1]
    assert data["conversation"]["calls"] == 0 and data["project"]["calls"] == 2
    assert c.request("GET", "/api/projects/nope/usage")[0] == 404


def test_budget_warning_stop_and_continue(web):
    c = web.client
    web.settings.budget_day_tokens = 1000
    pid = new_project(c)
    web.provider.script = [billed([ToolCall("t1", "add_object", {"name": "a"})], Usage(850, 0)),
                           billed([TextBlock("Done.")], Usage(300, 0))]
    events = c.chat(pid, "add a")
    budget = [e for e in events if e["kind"] == "budget"]
    assert [b["level"] for b in budget] == ["warn"] and budget[0]["scope"] == "day"
    assert budget[0]["message"].startswith("85% of the budget used: 1.0k tokens today")
    assert events[-1]["status"] == "done"
    # the next turn stops before calling the model
    events = c.chat(pid, "add b")
    stop = [e for e in events if e["kind"] == "budget" and e["level"] == "stop"]
    assert len(stop) == 1 and "Continue once anyway" in stop[0]["message"]
    assert events[-1]["status"] == "budget" and not [e for e in events if e["kind"] == "usage"]
    # "Continue anyway"
    web.provider.script = [billed([TextBlock("Went on.")], Usage(10, 0))]
    events = c.chat(pid, "continue", over_budget=True)
    assert events[-1]["status"] == "done"
    assert c.chat(pid, "more")[-1]["status"] == "budget"


def test_loop_guard_events(web):
    c = web.client
    pid = new_project(c)
    web.provider.script = [billed([ToolCall("t%d" % i, "no_such_tool", {"i": i})], Usage(1, 1)) for i in range(6)]
    events = c.chat(pid, "loop")
    guard = [(e["guard"], e["action"]) for e in events if e["kind"] == "loop_guard"]
    assert guard == [("failures", "nudge"), ("failures", "stop")]
    assert events[-1]["status"] == "loop"
    transcript = c.json("GET", "/api/projects/" + pid)[1]["transcript"]
    notices = [e["text"] for e in transcript if e["kind"] == "notice"]
    assert any(n.startswith("Loop guard: no_such_tool has failed 3 times") for n in notices)


def test_cost_settings_round_trip():
    s = apply_update(Settings(profiles=[Profile.from_preset("anthropic")]), {"budget_turn_usd": 0.5, "budget_day_tokens": 2000000, "budget_project_usd": 0,
                                  "budget_warn_at": 90, "loop_guard": False, "tool_set": "lean"})
    assert (s.budget_turn_usd, s.budget_day_tokens, s.budget_warn_at, s.loop_guard, s.tool_set) == (
        0.5, 2000000, 0.9, False, "lean")
    page = public_settings(s)
    assert page["budget_turn_usd"] == 0.5 and page["tool_set"] == "lean" and page["loop_guard"] is False
    assert page["budget_warn_at"] == 0.9
    assert apply_update(s, {"budget_turn_usd": None}).budget_turn_usd == 0
    for bad in ({"budget_turn_usd": -1}, {"budget_turn_usd": "x"}, {"budget_day_tokens": 1.5},
                {"tool_set": "tiny"}, {"budget_warn_at": 0}):
        with pytest.raises(StoreError):
            apply_update(s, bad)
    assert json.dumps(page)  # what the page reads is plain JSON
