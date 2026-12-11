"""The panel's projects, ribbon, Properties and search, with FreeCAD headless and Qt offscreen.

The real panel (gui/panel.py) is built without FreeCAD's GUI: the selection comes from the test, and
documents are FreeCAD's own. ``tests/freecad/gui_smoke.py`` runs the same in the FreeCAD GUI.
"""

import json
import os
import socket
import time

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

try:
    from cad_copilot.gui.qt import QtWidgets
except ImportError:  # pragma: no cover - a FreeCAD without PySide
    pytest.skip("needs PySide", allow_module_level=True)


@pytest.fixture(scope="module")
def qapp():
    return QtWidgets.QApplication.instance() or QtWidgets.QApplication([])


class Selection:
    """Stands in for FreeCAD's selection (Gui.Selection needs the GUI)."""

    def __init__(self, App):
        self.App = App
        self.items = []

    def __call__(self):
        return list(self.items)

    def lookup(self, name):
        doc = self.App.ActiveDocument
        return doc.getObject(name) if doc is not None else None


class FakeAgent:
    """What ProjectSession uses of an Agent: messages, reset/restore, the context builder."""

    def __init__(self, ctx):
        from cad_copilot.agent.compaction import Checkpoint

        self.ctx = ctx
        self.messages = []
        self.checkpoint = Checkpoint()
        self.context_builder = lambda: "<freecad_context>\nDocument: x\n</freecad_context>"

    def reset(self):
        from cad_copilot.agent.compaction import Checkpoint

        self.messages, self.checkpoint = [], Checkpoint()

    def restore(self, messages, checkpoint=None):
        self.messages = list(messages)


@pytest.fixture
def panel(qapp, App, tmp_path, monkeypatch):
    from cad_copilot.gui import properties_view, ribbon

    monkeypatch.setenv("CAD_COPILOT_CONFIG", str(tmp_path / "config.json"))
    monkeypatch.setenv("CAD_COPILOT_DATA", str(tmp_path / "projects"))
    sel = Selection(App)
    for module in (ribbon, properties_view):
        monkeypatch.setattr(module, "freecad_selection", sel)
        monkeypatch.setattr(module, "_active_object", sel.lookup)
    from cad_copilot.gui.panel import CopilotPanel

    p = CopilotPanel()
    p.resize(460, 900)
    p.workspace.timer.stop()  # the test calls poll() itself
    p.selection = sel
    yield p
    p.workspace.shutdown()
    for name in list(App.listDocuments()):
        App.closeDocument(name)
    p.deleteLater()


def make_box(App, name="Part"):
    doc = App.newDocument(name)
    App.setActiveDocument(doc.Name)
    box = doc.addObject("Part::Box", "Box")
    box.Length, box.Width, box.Height = 40, 30, 20
    box.Label = "Block"
    doc.recompute()
    return doc


def test_panel_has_the_workspace(panel):
    ws = panel.workspace
    lay = panel.layout()
    assert [lay.indexOf(w) for w in (ws.project_bar, ws.ribbon, ws.properties, panel.view)] == [1, 2, 3, 4]
    actions = [a.text() for a in panel.menu_btn.menu().actions()]
    assert "Open a project..." in actions and "Save project" in actions and any(a.startswith("Search") for a in actions)
    assert not [e for e in panel.entries if e["kind"] == "error"]


def test_ribbon_runs_commands_in_one_undo_step(panel, App):
    from cad_copilot.tools.registry import ToolError

    doc = make_box(App)
    ws = panel.workspace
    panel.selection.items = [{"object": "Box", "label": "Block", "elements": ["Edge1", "Edge3"]}]
    ws.ribbon.refresh()
    assert ws.ribbon.buttons["fillet"].isEnabled() and "hole" not in ws.ribbon.buttons
    with pytest.raises(ToolError, match="^Enter a positive number for radius.$"):
        ws.ribbon.run_form("fillet", {"radius": -1})
    undo = len(doc.UndoNames)
    message = ws.ribbon.run_form("fillet", {"radius": 2})
    assert message.startswith("Fillet added: ") and len(doc.UndoNames) == undo + 1
    assert doc.UndoNames[0] == "Copilot: fillet"
    assert ws.projects.commands == ['fillet(object=Box, edges=["Edge1", "Edge3"], radius=2) -> created Fillet']
    # the copilot hears of it once, in its next turn's context
    agent = FakeAgent(ws.ribbon.tool_context())
    ws.agent_created(agent)
    assert "Changes the user made with the toolbar since your last turn: fillet(" in agent.context_builder()
    assert "toolbar" not in agent.context_builder()
    # a failing command changes nothing
    panel.selection.items = [{"object": "Box", "label": "Block", "elements": ["Edge1"]}]
    ws.ribbon.refresh()
    with pytest.raises(ToolError):
        ws.ribbon.run_form("fillet", {"radius": 50})
    assert len(doc.UndoNames) == undo + 1


def test_dialogs(panel, App):
    doc = make_box(App)
    ws = panel.workspace
    panel.selection.items = [{"object": "Box", "label": "Block", "elements": ["Face6"], "points": {"Face6": [5, 5, 20]}}]
    ws.ribbon.refresh()
    ws.ribbon.activate_id("hole")
    dlg = ws.ribbon.dialog
    assert dlg is not None and dlg.values()["position"] == [5.0, 5.0, 20.0]
    rows = {f.name: dlg.rows[f.name][-1] for f in dlg.form.fields}
    assert rows["fit"].isVisibleTo(dlg) and not rows["diameter"].isVisibleTo(dlg)
    kind = rows["kind"]
    kind.setCurrentIndex(kind.findData("plain"))
    assert rows["diameter"].isVisibleTo(dlg) and not rows["fit"].isVisibleTo(dlg)
    dlg.apply()
    assert ws.ribbon.dialog is None and any("Hole" in o.Label for o in doc.Objects), dlg.error.text()
    # a new selection closes the hole's dialog (it is about the face picked)
    ws.ribbon.activate_id("shell")
    assert ws.ribbon.dialog is not None
    panel.selection.items = [{"object": "Box", "label": "Block", "elements": ["Edge1"]}]
    ws.ribbon.refresh()
    assert ws.ribbon.dialog is None  # shell does not suit edges


def test_properties_follow_the_selection(panel, App):
    make_box(App)
    view = panel.workspace.properties
    view.header.setChecked(True)
    panel.selection.items = [{"object": "Box", "label": "Block", "elements": ["Face6"]}]
    view.refresh()
    tops = [view.tree.topLevelItem(i).text(0) for i in range(view.tree.topLevelItemCount())]
    assert tops[:3] == ["Block", "Face 6", "Geometry"] and view.header.text() == "Properties: Block · Face6"
    face = view.tree.topLevelItem(1)
    assert {face.child(i).text(0): face.child(i).text(1) for i in range(face.childCount())}["Area"] == "1200 mm²"
    view.header.setChecked(False)
    assert view.header.text() == "Properties" and not view.tree.isVisibleTo(view)


def test_search(panel, App):
    from cad_copilot.gui.search import SearchDialog, search_items

    make_box(App)
    ws = panel.workspace
    panel.selection.items = [{"object": "Box", "label": "Block", "elements": ["Edge1"]}]
    ws.ribbon.refresh()
    dlg = SearchDialog(lambda: search_items(ws), panel)
    dlg.input.setText("chamfre")
    ids = [r["id"] for r in dlg.rows if r is not None]
    assert ids[:2] == ["ribbon:chamfer", "feature:chamfer"] and ids[-1] == "ask"
    dlg.input.setText("block")
    assert [r["id"] for r in dlg.rows if r is not None][0].startswith("object:")
    dlg.input.setText("make it blue")
    dlg.move_by(1)
    dlg.list.setCurrentRow(next(i for i, r in enumerate(dlg.rows) if r is not None and r["id"] == "ask"))
    dlg.choose()
    assert panel.input.toPlainText() == "make it blue"


def test_projects(panel, App, tmp_path):
    from cad_copilot.agent.session import messages_from_json
    from cad_copilot.llm.types import Message
    from cad_copilot.web import project_lock

    ws = panel.workspace
    session = ws.projects
    doc = make_box(App, "Draft")
    other = App.newDocument("Other")
    App.setActiveDocument(doc.Name)
    agent = FakeAgent(None)
    panel.agent = agent
    ws.agent_created(agent)
    agent.messages = [Message.user("make a block"), Message.assistant("Done.")]
    panel._add_entry("user", text="make a block")
    project = session.create_from_active("Bracket", "test")
    model = session.store.model_path(project.id)
    assert doc.FileName == model and doc.Label == "Bracket" and session.key == project.id
    assert project_lock.read(session.project_dir(project.id))["app"] == "freecad"
    assert len(messages_from_json(session.store.load_conversation(project.id))) == 2
    assert "CAD Copilot project: Bracket." in agent.context_builder()
    # another document: the other conversation (empty: the chat went with the project)
    App.setActiveDocument(other.Name)
    session.poll()
    assert session.key == "" and agent.messages == [] and panel.entries == []
    panel._add_entry("user", text="unrelated")
    App.setActiveDocument(doc.Name)
    session.poll()
    assert session.key == project.id and len(agent.messages) == 2 and panel.entries[0]["text"] == "make a block"
    # a turn ends: the project is saved
    agent.messages.append(Message.user("and a hole"))
    session._busy = True
    session.poll()
    assert len(messages_from_json(session.store.load_conversation(project.id))) == 3
    # the document closes: its conversation stays on disk, the project is free again
    App.closeDocument(doc.Name)
    session.poll()
    assert not session.bound and session.key == "" and project_lock.read(session.project_dir(project.id)) is None
    assert panel.entries[0]["text"] == "unrelated"
    # open it from the projects list: its model and its conversation
    doc = session.open_project(project.id)
    assert doc.getObject("Box") is not None and session.key == project.id
    assert [e.get("text") for e in panel.entries if e["kind"] == "user"] == ["make a block", "and a hole"]
    assert len(agent.messages) == 3
    App.closeDocument(doc.Name)
    session.poll()
    # opened with File > Open: still the project's
    doc = App.openDocument(model)
    App.setActiveDocument(doc.Name)
    session.poll()
    assert session.bound == {doc.Name: project.id} and session.key == project.id
    App.closeDocument(doc.Name)
    session.poll()


def test_project_open_in_the_desktop_app(panel, App):
    from cad_copilot.web import project_lock

    session = panel.workspace.projects
    p = session.store.create("Shared")
    folder = session.project_dir(p.id)
    with open(project_lock.lock_path(folder), "w") as fh:
        json.dump({"pid": os.getppid(), "host": socket.gethostname(), "app": "desktop", "since": time.time()}, fh)
    asked = []
    assert session.open_project(p.id, confirm=lambda m: asked.append(m) or False) is None
    assert "the CAD Copilot desktop app" in asked[0] and not session.bound
    assert project_lock.read(folder)["app"] == "desktop"
    # File > Open of its model: warned in the chat, not bound (nothing is saved into it)
    doc = App.newDocument("Shared")
    doc.saveAs(session.store.model_path(p.id))
    session.poll()
    assert not session.bound and "also open in the CAD Copilot desktop app" in panel.entries[-1]["text"]
    App.closeDocument(doc.Name)
    # the user insists
    doc = session.open_project(p.id, confirm=lambda m: True)
    assert doc is not None and project_lock.read(folder)["pid"] == os.getpid()
