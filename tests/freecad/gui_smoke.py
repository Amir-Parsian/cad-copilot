"""GUI smoke test: drive the real chat panel inside FreeCAD with a scripted model.

Run inside the FreeCAD GUI (CI uses Xvfb):

    CAD_COPILOT_ROOT=$PWD SMOKE_OUT=smoke xvfb-run -a freecad tests/freecad/gui_smoke.py

It exercises the worker thread, the main-thread tool executor, a GUI-only tool
(capture_view), transcript rendering and the undo-turn action, then writes
SMOKE_OUT/result.json and a screenshot and exits FreeCAD with status 0/1.
"""

import json
import os
import sys
import tempfile
import time
import traceback

ROOT = os.environ.get("CAD_COPILOT_ROOT") or os.getcwd()
OUT = os.path.abspath(os.environ.get("SMOKE_OUT") or "smoke")
os.makedirs(OUT, exist_ok=True)
os.environ.setdefault("CAD_COPILOT_CONFIG", os.path.join(tempfile.mkdtemp(), "config.json"))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

import FreeCAD as App  # noqa: E402
import FreeCADGui as Gui  # noqa: E402
from PySide import QtCore  # noqa: E402

state = {"started": time.time(), "checks": {}, "phase": "start"}


def finish(ok, error=None):
    state["ok"] = bool(ok)
    state["error"] = error
    state["elapsed"] = round(time.time() - state["started"], 2)
    try:
        Gui.getMainWindow().grab().save(os.path.join(OUT, "freecad_window.png"))
    except Exception as exc:  # pragma: no cover
        state["screenshot_error"] = str(exc)
    with open(os.path.join(OUT, "result.json"), "w") as fh:
        json.dump(state, fh, indent=2, default=str)
    sys.stdout.flush()
    os._exit(0 if ok else 1)


def check(name, cond, detail=""):
    state["checks"][name] = {"ok": bool(cond), "detail": str(detail)[:500]}
    if not cond:
        raise AssertionError("%s failed: %s" % (name, detail))


def start():
    try:
        from cad_copilot.agent import Agent, AgentSettings
        from cad_copilot.agent.context import document_context
        from cad_copilot.gui import commands
        from cad_copilot.gui.panel import get_dock, show_panel
        from cad_copilot.llm import ChatResponse, Message, ProviderConfig
        from cad_copilot.llm.base import Provider
        from cad_copilot.llm.types import STOP_END, STOP_TOOL_USE, StreamEvent, TextBlock, ToolCall
        from cad_copilot.tools import build_registry
        from cad_copilot.tools.fc import FreeCADContext

        commands.register()
        commands.install_global_menu()
        doc = App.newDocument("Smoke")  # the GUI creates and activates its 3D view
        App.setActiveDocument(doc.Name)
        show_panel()
        panel = get_dock().widget()
        check("panel_created", panel is not None)

        script = [
            [ToolCall("a", "create_primitive", {"kind": "cylinder", "radius": 10, "height": 30, "label": "Shaft"})],
            [ToolCall("b", "set_appearance", {"objects": ["Shaft"], "color": [0.8, 0.3, 0.2]}),
             ToolCall("c", "capture_view", {"view": "iso", "width": 640, "height": 480})],
            "The **shaft** is ready:\n\n- radius `10 mm`\n- height 30 mm",
        ]

        class Scripted(Provider):
            kind = "scripted"

            def __init__(self):
                super().__init__(ProviderConfig(kind="scripted", model="scripted"))
                self.i = 0

            def generate(self, request, on_event=None, cancel=None):
                step = script[self.i]
                self.i += 1
                time.sleep(0.2)  # let the GUI breathe like a real network call
                if isinstance(step, str):
                    for word in step.split(" "):
                        on_event(StreamEvent("text", word + " "))
                    return ChatResponse(Message("assistant", [TextBlock(step)]), STOP_END)
                return ChatResponse(Message("assistant", list(step)), STOP_TOOL_USE)

        ctx = FreeCADContext(gui=True)
        check("gui_context", ctx.gui_available)
        panel.agent = Agent(Scripted(), build_registry(), ctx, "system", AgentSettings(),
                            executor=panel.executor, approver=panel._approve,
                            context_builder=lambda: document_context(ctx))
        panel.input.setPlainText("Make a 20 mm diameter shaft, 30 mm long, and show me")
        panel.send()
        check("worker_started", panel.busy)
        state["phase"] = "running"
        poll(panel, doc)
    except Exception:
        finish(False, traceback.format_exc())


def poll(panel, doc, deadline=None):
    deadline = deadline or time.time() + 90
    if panel.busy:
        if time.time() > deadline:
            finish(False, "agent did not finish in time; entries=%s" % panel.entries)
            return
        QtCore.QTimer.singleShot(100, lambda: poll(panel, doc, deadline))
        return
    QtCore.QTimer.singleShot(300, lambda: verify(panel, doc))


def verify(panel, doc):
    try:
        state["phase"] = "verify"
        shaft = doc.getObjectsByLabel("Shaft")
        check("shaft_created", shaft and abs(shaft[0].Shape.Volume - 3.141592653589793 * 100 * 30) < 1, shaft)
        tools = [e for e in panel.entries if e["kind"] == "tool"]
        check("three_tool_entries", len(tools) == 3, [(e["name"], e.get("state"), e.get("result", "")[:200]) for e in tools])
        check("tools_ok", all(e.get("state") == "ok" for e in tools), [(e["name"], e.get("result")) for e in tools])
        cap = [e for e in tools if e["name"] == "capture_view"][0]
        check("capture_has_image", bool(cap.get("image")), cap)
        texts = [e for e in panel.entries if e["kind"] == "assistant"]
        check("assistant_text", texts and "shaft" in texts[-1]["text"], texts)
        html = panel.view.toHtml()
        check("rendered", "Shaft" in html or "shaft" in html, len(html))
        panel.view.grab().save(os.path.join(OUT, "panel.png"))
        n = panel.agent.ctx.undo_turn()
        doc.recompute()
        check("undo_turn", n == 1 and not doc.getObjectsByLabel("Shaft"), n)
        finish(True)
    except Exception:
        finish(False, traceback.format_exc())


QtCore.QTimer.singleShot(120000, lambda: finish(False, "global timeout in phase %s" % state["phase"]))
QtCore.QTimer.singleShot(500, start)
