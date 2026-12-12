"""GUI smoke test: drive the real chat panel inside FreeCAD with a scripted model.

Run inside the FreeCAD GUI (CI uses Xvfb):

    CAD_COPILOT_ROOT=$PWD SMOKE_OUT=smoke xvfb-run -a freecad tests/freecad/gui_smoke.py

It exercises the worker thread, the main-thread tool executor, a GUI-only tool
(capture_view), transcript rendering and the undo-turn action, then a second turn
that makes a TechDraw drawing and exports it as PDF and SVG through TechDrawGui.
Then an MCP client drives the same FreeCAD window through the MCP listener and
the --connect relay. Finally the panel's projects, command ribbon, Properties
section and search run against FreeCAD's own selection (parity with the desktop
app); SMOKE_PHASE=parity runs only that part.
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
os.environ.setdefault("CAD_COPILOT_DATA", os.path.join(tempfile.mkdtemp(), "projects"))  # the desktop app's projects
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

import FreeCAD as App  # noqa: E402
import FreeCADGui as Gui  # noqa: E402
from PySide import QtCore, QtWidgets  # noqa: E402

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
        if os.environ.get("SMOKE_PHASE") == "parity":
            parity_start(panel)
            return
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
        [ToolCall("d6", "export_drawing", {"path": pdf, "renderer": "freecad"}),
         ToolCall("d7", "export_drawing", {"path": svg, "renderer": "freecad"})],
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
    from cad_copilot.gui.panel import get_dock

    parity_start(get_dock().widget())


# ----------------------------------------------------------------------
# parity with the desktop app: the ribbon, Properties, search and projects in the panel
# ----------------------------------------------------------------------

def later(fn, ms=250):
    """Run ``fn`` after Qt had time to handle events (selection observers, timers, repaints)."""
    def run():
        try:
            fn()
        except Exception:
            finish(False, traceback.format_exc())

    QtCore.QTimer.singleShot(ms, run)


def wait_for(cond, then, what, timeout=60, detail=None):
    deadline = time.time() + timeout

    def step():
        try:
            if cond():
                then()
            elif time.time() > deadline:
                finish(False, "timed out waiting for %s: %s" % (what, detail() if detail else ""))
            else:
                QtCore.QTimer.singleShot(100, step)
        except Exception:
            finish(False, traceback.format_exc())

    step()


def shoot(widget, name):
    widget.grab().save(os.path.join(OUT, name))


def select(doc, obj, *subs, **kw):
    Gui.Selection.clearSelection()
    if not subs:
        Gui.Selection.addSelection(doc.Name, obj)
    for sub in subs:
        point = kw.get("point")
        if point:
            Gui.Selection.addSelection(doc.Name, obj, sub, *point)
        else:
            Gui.Selection.addSelection(doc.Name, obj, sub)


def parity_start(panel):
    state["phase"] = "parity"
    ws = panel.workspace
    check("parity_workspace", ws is not None, [e for e in panel.entries if e["kind"] == "error"])
    lay = panel.layout()
    check("parity_layout", [lay.indexOf(w) for w in (ws.project_bar, ws.ribbon, ws.properties)] == [1, 2, 3]
          and lay.indexOf(panel.view) == 4, [lay.indexOf(w) for w in (ws.project_bar, ws.ribbon, ws.properties)])
    dock = panel.parent()
    dock.resize(460, dock.height())
    doc = App.newDocument("Parity")
    App.setActiveDocument(doc.Name)
    box = doc.addObject("Part::Box", "Box")
    box.Length, box.Width, box.Height = 40, 30, 20
    box.Label = "Block"
    doc.recompute()
    Gui.SendMsgToActiveView("ViewFit")
    ws.properties.header.setChecked(True)
    select(doc, "Box", "Edge1", "Edge3")
    later(lambda: parity_edges(panel, ws, doc))


def parity_edges(panel, ws, doc):
    rb = ws.ribbon
    check("ribbon_edges", rb.analysis.only_edges and "fillet" in rb.buttons and rb.buttons["fillet"].isEnabled(),
          (rb.analysis, list(rb.buttons)))
    check("ribbon_summary", "Block · 2 edges" in rb.context.text(), rb.context.text())
    check("ribbon_hole_hidden", "hole" not in rb.buttons, list(rb.buttons))
    shoot(panel, "parity_panel_edges.png")
    rb.buttons["fillet"].click()  # opens the parameters (not modal: the selection may still change)
    dlg = rb.dialog
    check("fillet_dialog", dlg is not None and dlg.isVisible() and "2 edges of Block" in dlg.subtitle.text(),
          dlg and dlg.subtitle.text())
    spin = dlg.findChildren(QtWidgets.QDoubleSpinBox)[0]
    spin.setValue(0)
    dlg.apply()
    check("fillet_checks_value", dlg.isVisible() and dlg.error.text() == "Enter a positive number for radius.",
          dlg.error.text())
    spin.setValue(3)
    shoot(dlg, "parity_fillet_dialog.png")
    undo_before = list(doc.UndoNames)
    dlg.apply()
    fillet = [o for o in doc.Objects if o.TypeId == "Part::Fillet"]
    check("fillet_made", len(fillet) == 1 and fillet[0].Shape.isValid(), fillet)
    check("fillet_one_undo_step", list(doc.UndoNames)[:1] == ["Copilot: fillet"]
          and len(doc.UndoNames) == len(undo_before) + 1, doc.UndoNames)
    check("fillet_message", "Fillet added" in panel.status.text(), panel.status.text())
    check("fillet_told_copilot", ws.projects.commands and ws.projects.commands[-1].startswith("fillet(object=Box"),
          ws.projects.commands)
    check("fillet_remembered", ws.ribbon.remembered.get("fillet") == {"radius": 3.0}, ws.ribbon.remembered)
    doc.undo()
    doc.recompute()
    check("fillet_undone", not [o for o in doc.Objects if o.TypeId == "Part::Fillet"], doc.Objects)
    select(doc, "Box", "Face6", point=(10.0, 10.0, 20.0))
    later(lambda: parity_face(panel, ws, doc))


def parity_face(panel, ws, doc):
    rb = ws.ribbon
    check("ribbon_face", rb.analysis.only_faces and rb.buttons["hole"].isEnabled() and rb.buttons["shell"].isEnabled(),
          (rb.analysis, {k: b.isEnabled() for k, b in rb.buttons.items()}))
    rb.buttons["hole"].click()
    dlg = rb.dialog
    values = dlg.values()
    check("hole_at_pick", values["position"] == [10.0, 10.0, 20.0] and values["kind"] == "clearance", values)
    size = [w for w in dlg.findChildren(QtWidgets.QComboBox) if w.findData("M8") >= 0][0]
    size.setCurrentIndex(size.findData("M8"))
    shoot(dlg, "parity_hole_dialog.png")
    dlg.apply()
    check("hole_made", doc.Box.Shape.Volume > 0 and any("Hole" in o.Label or "hole" in o.Name.lower()
                                                         for o in doc.Objects), [o.Name for o in doc.Objects])
    holed = [o for o in doc.Objects if o.Shape.Volume < 40 * 30 * 20 - 100 and o.Visibility]
    check("hole_cut", holed, [(o.Name, o.Shape.Volume) for o in doc.Objects])
    # Properties of the selected face
    check("properties_open", ws.properties.expanded and ws.properties.tree.isVisible())
    select(doc, "Box", "Face6")
    later(lambda: parity_properties(panel, ws, doc))


def _tree_text(tree):
    out = []
    for i in range(tree.topLevelItemCount()):
        top = tree.topLevelItem(i)
        out.append(top.text(0) + " | " + top.text(1))
        for j in range(top.childCount()):
            out.append("  %s | %s" % (top.child(j).text(0), top.child(j).text(1)))
    return "\n".join(out)


def parity_properties(panel, ws, doc):
    text = _tree_text(ws.properties.tree)
    state["properties_face"] = text
    check("properties_face", "Face 6" in text and "Area | 1200 mm²" in text and "Plane" in text, text)
    check("properties_title", "Block · Face6" in ws.properties.header.text(), ws.properties.header.text())
    shoot(panel, "parity_panel_face.png")
    select(doc, "Box")
    later(lambda: parity_part(panel, ws, doc))


def parity_part(panel, ws, doc):
    rb = ws.ribbon
    text = _tree_text(ws.properties.tree)
    check("properties_object", "Length | 40 mm" in text and "Volume" in text, text)
    check("ribbon_part", rb.analysis.whole and rb.buttons["material"].isEnabled() and "fillet" not in rb.buttons,
          list(rb.buttons))
    message = rb.run_form("material", {"material": "Aluminium 6061-T6"})
    check("material_set", "Aluminium 6061-T6" in message and " g." in message, message)
    from cad_copilot.scene.ribbon import find_command

    mass = rb._result(find_command(rb.groups, "mass"))
    rows = dict(mass.rows)
    check("mass_rows", rows.get("Material", "").startswith("Aluminium 6061-T6") and rows.get("Mass", "").endswith("g"),
          mass.rows)
    shoot(mass, "parity_mass.png")
    mass.close()
    # delete asks first and offers to delete what uses the object too
    cyl = doc.addObject("Part::Cylinder", "Pin")
    cut = doc.addObject("Part::Cut", "Cut")
    cut.Base, cut.Tool = doc.Box, cyl
    doc.recompute()
    select(doc, "Pin")
    later(lambda: parity_delete(panel, ws, doc))


def parity_delete(panel, ws, doc):
    asked = []
    message = ws.ribbon.delete(confirm=lambda text: asked.append(text) or True)
    check("delete_with_dependents", len(asked) == 2 and "is used by" in asked[1] and doc.getObject("Pin") is None
          and doc.getObject("Cut") is None, (asked, message))
    doc.undo()
    doc.recompute()
    check("delete_undone", doc.getObject("Pin") is not None and doc.getObject("Cut") is not None, doc.Objects)
    for name in ("Cut", "Pin"):
        doc.removeObject(name)
    doc.Box.Visibility = True
    doc.recompute()
    select(doc, "Box", "Edge2")
    later(lambda: parity_search(panel, ws, doc))


def parity_search(panel, ws, doc):
    # Ctrl+K opens the search from the panel and from the 3D view
    try:
        from PySide6.QtTest import QTest
    except ImportError:  # Qt5 builds
        from PySide2.QtTest import QTest
    seen = []

    def close_search():
        dlg = ws.search_dialog
        seen.append(dlg is not None and dlg.isVisible())
        if dlg is not None:
            dlg.reject()

    def press(targets):
        if not targets:
            check("search_shortcut", seen == [True, True], seen)
            parity_search_dialog(panel, ws, doc)
            return
        mw = Gui.getMainWindow()
        mw.activateWindow()  # (Xvfb has no window manager to give the focus back after a dialog)
        if hasattr(QtWidgets.QApplication, "setActiveWindow"):
            QtWidgets.QApplication.setActiveWindow(mw)
        targets[0].setFocus()
        QtCore.QTimer.singleShot(400, close_search)
        QTest.keyClick(QtWidgets.QApplication.focusWidget() or targets[0], QtCore.Qt.Key_K, QtCore.Qt.ControlModifier)
        later(lambda: press(targets[1:]), 400)

    press([Gui.ActiveDocument.ActiveView.graphicsView(), panel.input])


def parity_search_dialog(panel, ws, doc):
    from cad_copilot.gui.search import SearchDialog, search_items

    dlg = SearchDialog(lambda: search_items(ws), Gui.getMainWindow())
    dlg.show()
    dlg.input.setText("filet")
    titles = [r["title"] for r in dlg.rows if r is not None and not r.get("always")]
    check("search_typo", "Fillet" in titles and "Fillet (round edges)" in titles, titles)
    shoot(dlg, "parity_search.png")
    dlg.input.setText("Block")
    found = [r for r in dlg.rows if r is not None and r["id"].startswith("object:")]
    check("search_objects", found and found[0]["title"] == "Block", [r and r["id"] for r in dlg.rows])
    dlg.input.setText("chamfre")
    row = next(i for i, r in enumerate(dlg.rows) if r is not None and r["id"] == "feature:chamfer")
    dlg.list.setCurrentRow(row)
    dlg.choose()
    check("search_writes_request", panel.input.toPlainText() == "Chamfer the top edges by 1 mm.",
          panel.input.toPlainText())
    panel.input.clear()
    later(lambda: parity_projects(panel, ws, doc))


def parity_projects(panel, ws, doc):
    from cad_copilot.llm.types import ToolCall
    from cad_copilot.web import project_lock

    state["phase"] = "projects"
    session = ws.projects
    check("projects_folder", session.folder == os.environ["CAD_COPILOT_DATA"], session.folder)
    panel.new_chat()
    panel._add_entry("user", text="earlier question")
    project = session.create_from_active("Bracket", "A test bracket")
    folder = session.project_dir(project.id)
    model = session.store.model_path(project.id)
    check("project_created", os.path.isfile(model) and doc.FileName == model and session.key == project.id, doc.FileName)
    lock = project_lock.read(folder)
    check("project_locked", lock and lock["app"] == "freecad" and lock["pid"] == os.getpid(), lock)
    check("project_bar", "Bracket" in ws.project_bar.label.text(), ws.project_bar.label.text())
    script[:] = [[ToolCall("p1", "create_primitive", {"kind": "sphere", "radius": 5, "label": "Ball"})],
                  "Added a ball to the bracket."]
    panel.input.setPlainText("Add a 10 mm ball")
    mtime = os.path.getmtime(model)
    panel.send()
    wait_for(lambda: not panel.busy and os.path.isfile(session.store.conversation_path(project.id))
             and "Added a ball" in open(session.store.conversation_path(project.id)).read(),
             lambda: parity_saved(panel, ws, doc, project, mtime), "the project to be saved after the turn",
             detail=lambda: (panel.busy, session.key, panel.entries[-4:]))


def parity_saved(panel, ws, doc, project, mtime):
    from cad_copilot.agent.session import messages_from_json

    session = ws.projects
    model = session.store.model_path(project.id)
    check("project_model_saved", os.path.getmtime(model) > mtime and not doc.isTouched(), os.path.getmtime(model))
    messages = messages_from_json(session.store.load_conversation(project.id))
    check("project_conversation", any(m.text == "Added a ball to the bracket." for m in messages), len(messages))
    shoot(panel, "parity_panel_project.png")
    # another document shows the other conversation; coming back shows the project's again
    other = App.getDocument("Smoke")
    session._activate(other)
    wait_for(lambda: session.key == "", lambda: parity_switched(panel, ws, doc, project, other),
             "the conversation to follow the active document")


def parity_switched(panel, ws, doc, project, other):
    session = ws.projects
    check("other_conversation", not any("Add a 10 mm ball" == e.get("text") for e in panel.entries)
          and not panel.agent.messages, [e.get("text") for e in panel.entries])
    session._activate(doc)
    wait_for(lambda: session.key == project.id, lambda: parity_back(panel, ws, doc, project),
             "the project's conversation to come back")


def parity_back(panel, ws, doc, project):
    session = ws.projects
    check("project_conversation_back", any("Add a 10 mm ball" == e.get("text") for e in panel.entries)
          and any(m.text == "Added a ball to the bracket." for m in panel.agent.messages),
          [e.get("text") for e in panel.entries])
    check("mdi_follows", Gui.ActiveDocument is not None and Gui.ActiveDocument.Document.Name == doc.Name,
          Gui.ActiveDocument and Gui.ActiveDocument.Document.Name)
    # closing the document gives the project back; opening it again brings its conversation
    App.closeDocument(doc.Name)
    wait_for(lambda: not session.bound, lambda: parity_reopen(panel, ws, project), "the project to be closed")


def parity_reopen(panel, ws, project):
    from cad_copilot.web import project_lock

    session = ws.projects
    folder = session.project_dir(project.id)
    check("project_unlocked", project_lock.read(folder) is None, project_lock.read(folder))
    doc = session.open_project(project.id)
    check("project_reopened", doc is not None and doc.getObjectsByLabel("Ball") and session.key == project.id
          and any(e.get("text") == "Add a 10 mm ball" for e in panel.entries), doc and doc.Objects)
    check("project_relocked", project_lock.read(folder)["pid"] == os.getpid())
    # a project the desktop app has open: warned, not opened unless the user insists
    other = session.store.create("Desktop part")
    with open(project_lock.lock_path(session.project_dir(other.id)), "w") as fh:
        json.dump({"pid": os.getppid(), "host": __import__("socket").gethostname(), "app": "desktop",
                   "since": time.time()}, fh)
    asked = []
    opened = session.open_project(other.id, confirm=lambda m: asked.append(m) or False)
    check("desktop_lock_warns", opened is None and asked and "desktop app" in asked[0]
          and session.document_of(other.id) is None, asked)
    later(lambda: parity_done(panel, ws), 600)


def parity_done(panel, ws):
    ws.properties.header.setChecked(True)
    select(App.ActiveDocument, App.ActiveDocument.getObjectsByLabel("Ball")[0].Name)
    later(lambda: (shoot(Gui.getMainWindow(), "parity_window.png"), shoot(panel, "parity_panel.png"),
                   finish(True)), 400)


QtCore.QTimer.singleShot(180000, lambda: finish(False, "global timeout in phase %s" % state["phase"]))
QtCore.QTimer.singleShot(500, start)
