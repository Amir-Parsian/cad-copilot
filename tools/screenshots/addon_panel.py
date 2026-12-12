"""Screenshot of the FreeCAD add-on: the copilot's chat panel docked in FreeCAD's own window.

Run inside the FreeCAD GUI by make_screenshots.py (under Xvfb), with CAD_COPILOT_CONFIG naming a settings
file whose profile talks to the scripted demo model, and SHOT_OUT the PNG to write:

    CAD_COPILOT_ROOT=$PWD CAD_COPILOT_CONFIG=... SHOT_OUT=addon.png SHOT_PROMPT="..." \\
        xvfb-run -a -s "-screen 0 1600x1000x24" freecad tools/screenshots/addon_panel.py

The panel sends the prompt as a user would; the add-on's own agent calls the model and runs the tools in
this FreeCAD. Exits FreeCAD with status 0 when the shot is written, 1 otherwise (details on stderr).
"""

import os
import sys
import time
import traceback

ROOT = os.environ.get("CAD_COPILOT_ROOT") or os.getcwd()
OUT = os.path.abspath(os.environ.get("SHOT_OUT") or "addon.png")
PROMPT = os.environ.get("SHOT_PROMPT") or "Make a 120 x 80 x 10 mm aluminium mounting plate"
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

import FreeCAD as App  # noqa: E402
import FreeCADGui as Gui  # noqa: E402
from PySide import QtCore  # noqa: E402

started = time.time()


def finish(ok, error=None):
    if error:
        sys.stderr.write(error + "\n")
    sys.stderr.flush()
    os._exit(0 if ok else 1)


def start():
    try:
        from cad_copilot.gui import commands
        from cad_copilot.gui.panel import get_dock, show_panel

        commands.register()
        commands.install_global_menu()
        mw = Gui.getMainWindow()
        mw.resize(1600, 1000)
        mw.showMaximized()
        try:
            Gui.activateWorkbench("PartWorkbench")
        except Exception:  # noqa: BLE001 - only the look of the toolbar
            pass
        doc = App.newDocument("MountingPlate")
        App.setActiveDocument(doc.Name)
        show_panel()
        dock = get_dock()
        panel = dock.widget()
        try:
            mw.resizeDocks([dock], [560], QtCore.Qt.Horizontal)
        except Exception:  # noqa: BLE001
            pass
        panel.input.setPlainText(PROMPT)
        panel.send()
        poll(panel, doc)
    except Exception:  # noqa: BLE001
        finish(False, traceback.format_exc())


def poll(panel, doc):
    if panel.busy:
        if time.time() - started > 240:
            finish(False, "the turn did not finish")
        QtCore.QTimer.singleShot(200, lambda: poll(panel, doc))
        return
    QtCore.QTimer.singleShot(500, lambda: shoot(panel, doc))


def shoot(panel, doc):
    try:
        solids = [o for o in doc.Objects if getattr(o, "Shape", None) is not None and o.Shape.Volume > 1]
        if not solids:
            finish(False, "nothing was built: %s" % [e.get("text", e.get("name")) for e in panel.entries])
        view = Gui.ActiveDocument.ActiveView
        view.viewIsometric()
        view.fitAll()
        # no token counts or costs in the shot: the scripted model has no price, so they would read $0
        panel.status.setVisible(False)
        Gui.updateGui()
        QtCore.QTimer.singleShot(800, lambda: save(panel))
    except Exception:  # noqa: BLE001
        finish(False, traceback.format_exc())


def save(panel):
    try:
        Gui.updateGui()
        Gui.getMainWindow().grab().save(OUT)
        finish(os.path.exists(OUT), None if os.path.exists(OUT) else "no image written")
    except Exception:  # noqa: BLE001
        finish(False, traceback.format_exc())


QtCore.QTimer.singleShot(300000, lambda: finish(False, "global timeout"))
QtCore.QTimer.singleShot(800, start)
