"""GUI smoke test: drive the real chat panel inside FreeCAD with a scripted model.

Run inside the FreeCAD GUI (CI uses Xvfb):

    CAD_COPILOT_ROOT=$PWD SMOKE_OUT=smoke xvfb-run -a freecad tests/freecad/gui_smoke.py

It exercises the worker thread, the main-thread tool executor, a GUI-only tool
(capture_view), transcript rendering and the undo-turn action, then a second turn
that makes a TechDraw drawing and exports it as PDF and SVG through TechDrawGui.
Finally an MCP client drives the same FreeCAD window through the MCP listener and
the --connect relay.
It writes SMOKE_OUT/result.json and screenshots and exits FreeCAD with status 0/1.
"""

import base64
import json
import os
import sys
import tempfile
import threading
import time
import traceback

ROOT = os.environ.get("CAD_COPILOT_ROOT") or os.getcwd()
OUT = os.path.abspath(os.environ.get("SMOKE_OUT") or "smoke")
os.makedirs(OUT, exist_ok=True)
os.environ.setdefault("CAD_COPILOT_CONFIG", os.path.join(tempfile.mkdtemp(), "config.json"))
os.environ.setdefault("CAD_COPILOT_MCP_CONNECTION", os.path.join(OUT, "mcp.json"))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

import FreeCAD as App  # noqa: E402
import FreeCADGui as Gui  # noqa: E402
from PySide import QtCore  # noqa: E402

state = {"started": time.time(), "checks": {}, "phase": "start"}
script = []  # the scripted model's replies, consumed in order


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

        script[:] = [
            [ToolCall("a", "create_primitive", {"kind": "cylinder", "radius": 10, "height": 30, "label": "Shaft"})],
            [ToolCall("b", "set_appearance", {"objects": ["Shaft"], "color": [0.8, 0.3, 0.2]}),
             ToolCall("c", "capture_view", {"view": "iso", "width": 640, "height": 480})],
            "The **shaft** is ready:\n\n- radius `10 mm`\n- height 30 mm",
        ]

        class Scripted(Provider):
            kind = "scripted"

            def __init__(self):
                super().__init__(ProviderConfig(kind="scripted", model="scripted"))

            def generate(self, request, on_event=None, cancel=None):
                step = script.pop(0)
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


def poll(panel, doc, deadline=None, then=None):
    deadline = deadline or time.time() + 90
    if panel.busy:
        if time.time() > deadline:
            finish(False, "agent did not finish in time; entries=%s" % panel.entries)
            return
        QtCore.QTimer.singleShot(100, lambda: poll(panel, doc, deadline, then))
        return
    QtCore.QTimer.singleShot(300, then or (lambda: verify(panel, doc)))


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
        n = panel.agent.ctx.redo_turn()
        doc.recompute()
        check("redo_turn", n == 1 and bool(doc.getObjectsByLabel("Shaft")), n)
        n = panel.agent.ctx.undo_turn()
        doc.recompute()
        check("undo_turn_again", n == 1 and not doc.getObjectsByLabel("Shaft"), n)
        assembly(panel.agent.ctx, doc)
        drawing_turn(panel, doc)
    except Exception:
        finish(False, traceback.format_exc())


def drawing_turn(panel, doc):
    """A drawing exported through the GUI; the 3D view must be active again afterwards."""
    from cad_copilot.llm.types import ToolCall

    state["phase"] = "drawing"
    pdf, svg = os.path.join(OUT, "drawing.pdf"), os.path.join(OUT, "drawing.svg")
    for path in (pdf, svg):
        if os.path.exists(path):
            os.remove(path)
    script.extend([
        [ToolCall("d1", "create_primitive", {"kind": "box", "length": 60, "width": 40, "height": 20, "label": "Block"})],
        [ToolCall("d2", "create_primitive", {"kind": "cylinder", "radius": 4, "height": 20, "position": [30, 20, 0],
                                             "label": "Bore"})],
        [ToolCall("d3", "boolean", {"operation": "cut", "base": "Block", "tools": ["Bore"], "label": "Plate"})],
        [ToolCall("d4", "create_drawing", {"sheet": "A4", "views": ["front", "top", "iso"]})],
        [ToolCall("d5", "add_dimensions", {})],
        [ToolCall("d6", "export_drawing", {"path": pdf}), ToolCall("d7", "export_drawing", {"path": svg})],
        [ToolCall("d8", "capture_view", {"view": "iso", "width": 480, "height": 360})],
        "The drawing is exported.",
    ])
    before = len(panel.entries)
    state["workbench"] = Gui.activeWorkbench().name()
    panel.input.setPlainText("Make a plate with a hole and an A4 drawing of it as PDF and SVG")
    panel.send()
    poll(panel, doc, then=lambda: verify_drawing(panel, doc, before, pdf, svg))


def verify_drawing(panel, doc, before, pdf, svg):
    try:
        state["phase"] = "verify drawing"
        tools = [e for e in panel.entries[before:] if e["kind"] == "tool"]
        check("drawing_tools_ok", len(tools) == 8 and all(e.get("state") == "ok" for e in tools),
              [(e["name"], e.get("state"), e.get("result", "")[:300]) for e in tools])
        exports = [json.loads(e["result"]) for e in tools if e["name"] == "export_drawing"]
        check("gui_renderer", all(x["renderer"] == "FreeCAD TechDraw GUI" for x in exports), exports)
        with open(pdf, "rb") as fh:
            check("pdf_written", fh.read(5) == b"%PDF-", os.path.getsize(pdf))
        check("svg_written", os.path.getsize(svg) > 500, os.path.getsize(svg))
        cap = [e for e in tools if e["name"] == "capture_view"][0]
        check("3d_view_back", bool(cap.get("image")), cap.get("result"))
        check("workbench_kept", Gui.activeWorkbench().name() == state["workbench"],
              (Gui.activeWorkbench().name(), state["workbench"]))
        n = panel.agent.ctx.undo_turn()
        doc.recompute()
        pages = [o for o in doc.Objects if o.TypeId == "TechDraw::DrawPage"]
        check("undo_drawing_turn", n == 5 and not pages and not doc.getObjectsByLabel("Plate"), (n, pages))
        mcp_start(doc)
    except Exception:
        finish(False, traceback.format_exc())


def assembly(ctx, doc):
    """Assembly tools in the GUI: joints get their view providers, render, and undo cleanly."""
    from cad_copilot.llm.types import ToolCall
    from cad_copilot.tools import build_registry

    state["phase"] = "assembly"
    reg = build_registry()

    def run(name, **args):
        res = reg.execute(ToolCall(name, name, args), ctx)
        check("assembly_" + name, not res.is_error, res.text)
        return res

    ctx.begin_turn()
    run("create_primitive", kind="box", length=20, width=20, height=10, label="Base")
    run("create_primitive", kind="box", length=10, width=10, height=10, position=[40, 0, 0], label="Block")
    if not json.loads(run("create_assembly", label="Rig").text)["solver"]:
        return  # no Assembly workbench in this FreeCAD
    base = json.loads(run("add_part", source="Base").text)["added"]["name"]
    block = json.loads(run("add_part", source="Block").text)["added"]["name"]
    joint = json.loads(run("add_joint", type="fixed", a=base + ":Face6", b=block + ":Face5", orientation="opposed").text)
    vobj = getattr(doc.getObject(joint["joint"]), "ViewObject", None)
    check("joint_view_provider", vobj is not None and getattr(vobj, "Proxy", None) is not None, joint)
    check("block_on_base", abs(doc.getObject(block).Placement.Base.z - 10) < 1e-6, doc.getObject(block).Placement)
    shot = run("capture_view", view="iso", width=480, height=360)
    check("assembly_image", len(shot.content) > 1, shot.text)
    n = ctx.undo_turn()
    doc.recompute()
    check("assembly_undo_turn", not doc.getObjectsByLabel("Rig") and not doc.getObjectsByLabel("Base"), n)
    run("create_primitive", kind="sphere", radius=5, label="After")  # a new step after undoing links
    doc.recompute()
    check("after_undo", bool(doc.getObjectsByLabel("After")))


# ----------------------------------------------------------------------
# MCP: a client drives this FreeCAD window through the listener and the --connect relay
# ----------------------------------------------------------------------

def mcp_start(doc):
    state["phase"] = "mcp"
    from cad_copilot.gui.mcp_listener import McpDialog, listener

    url = listener().start(0)  # any free port
    check("mcp_listening", listener().running and url.startswith("http://127.0.0.1:"), url)
    dialog = McpDialog(Gui.getMainWindow())
    check("mcp_dialog", "Running" in dialog.status.text() and url in dialog.setup.toPlainText(), dialog.status.text())
    dialog.deleteLater()
    messages = [
        ("initialize", {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "smoke", "version": "1"}}),
        ("tools/list", {}),
        ("tools/call", {"name": "create_primitive", "arguments": {"kind": "box", "length": 30, "width": 20, "height": 10,
                                                                  "label": "McpBox"}}),
        ("tools/call", {"name": "capture_view", "arguments": {"view": "iso", "width": 480, "height": 360}}),
    ]
    run_client(messages, lambda replies: mcp_select(doc, replies))


def run_client(messages, then, deadline=None):
    """Send messages through the relay from a worker thread; the main thread keeps serving FreeCAD."""
    from cad_copilot.mcp.connect import Relay

    replies = []
    relay = Relay(os.environ["CAD_COPILOT_MCP_CONNECTION"])
    for i, (method, params) in enumerate(messages):
        line = json.dumps({"jsonrpc": "2.0", "id": i + 1, "method": method, "params": params}).encode()
        replies.append(line)

    def work():
        out = []
        for line in list(replies):
            out.extend(relay.forward_line(line))
        replies[:] = out
        done.set()

    done = threading.Event()
    threading.Thread(target=work, daemon=True).start()
    deadline = time.time() + 90

    def wait():
        if done.is_set():
            try:
                then(replies)
            except Exception:
                finish(False, traceback.format_exc())
        elif time.time() > deadline:
            finish(False, "MCP client did not finish in time")
        else:
            QtCore.QTimer.singleShot(50, wait)

    wait()


def mcp_select(doc, replies):
    by_id = {r.get("id"): r for r in replies}
    check("mcp_initialize", by_id[1]["result"]["protocolVersion"] == "2025-06-18", by_id[1])
    names = [t["name"] for t in by_id[2]["result"]["tools"]]
    check("mcp_gui_tools", "capture_view" in names and "set_view" in names and "run_python" not in names, names)
    created = by_id[3]["result"]
    check("mcp_create", not created["isError"] and doc.getObjectsByLabel("McpBox"), created)
    capture = by_id[4]["result"]
    images = [c for c in capture["content"] if c["type"] == "image"]
    check("mcp_capture_image", not capture["isError"] and images and images[0]["mimeType"] == "image/png", capture)
    png = base64.b64decode(images[0]["data"])
    check("mcp_capture_png", png.startswith(b"\x89PNG"), png[:8])
    with open(os.path.join(OUT, "mcp_capture.png"), "wb") as fh:
        fh.write(png)
    box = doc.getObjectsByLabel("McpBox")[0]
    Gui.Selection.clearSelection()
    Gui.Selection.addSelection(doc.Name, box.Name)
    run_client([("resources/read", {"uri": "freecad://context"}),
                ("tools/call", {"name": "get_selection", "arguments": {}})], lambda r: mcp_verify(doc, box, r))


def mcp_verify(doc, box, replies):
    from cad_copilot.gui.mcp_listener import listener

    by_id = {r.get("id"): r for r in replies}
    context = by_id[1]["result"]["contents"][0]["text"]
    check("mcp_context", "McpBox" in context and "GUI available" in context and "User selection: " + box.Name in context,
          context)
    selection = by_id[2]["result"]["content"][0]["text"]
    check("mcp_selection", box.Name in selection, selection)
    listener().stop()
    check("mcp_stopped", not listener().running)
    finish(True)


QtCore.QTimer.singleShot(180000, lambda: finish(False, "global timeout in phase %s" % state["phase"]))
QtCore.QTimer.singleShot(500, start)
