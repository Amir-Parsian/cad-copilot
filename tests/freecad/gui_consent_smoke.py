"""The add-on's consent question and Privacy tab in a real FreeCAD GUI.

Run by tests/freecad/test_gui_consent_freecad.py, or by hand:

    CAD_COPILOT_ROOT=$PWD SMOKE_OUT=consent-smoke xvfb-run -a freecad tests/freecad/gui_consent_smoke.py

It declines and then allows a remote service in the consent dialog, checks that a local one is not
asked about, opens Settings > Privacy and withdraws the permission. It writes SMOKE_OUT/result.json
and screenshots and exits FreeCAD with status 0/1.
"""
import json
import os
import sys
import tempfile
import traceback

ROOT = os.environ.get("CAD_COPILOT_ROOT") or os.getcwd()
OUT = os.path.abspath(os.environ.get("SMOKE_OUT") or "consent-smoke")
os.makedirs(OUT, exist_ok=True)
os.environ["CAD_COPILOT_CONFIG"] = os.path.join(tempfile.mkdtemp(), "config.json")
os.environ["CAD_COPILOT_KEYRING"] = "off"
sys.path.insert(0, ROOT)

from PySide import QtCore, QtWidgets  # noqa: E402

state = {}


def finish(ok, err=None):
    state["ok"], state["error"] = ok, err
    with open(os.path.join(OUT, "result.json"), "w") as fh:
        json.dump(state, fh, indent=1)
    os._exit(0 if ok else 1)


def grab_and(answer, name):
    """Screenshot the open modal dialog, then press the button whose text starts with ``answer``."""
    def act():
        w = QtWidgets.QApplication.activeModalWidget()
        if w is None:
            QtCore.QTimer.singleShot(200, act)
            return
        w.grab().save(os.path.join(OUT, name))
        state.setdefault("dialogs", []).append(w.windowTitle())
        for b in w.findChildren(QtWidgets.QPushButton):
            if b.text().startswith(answer):
                b.click()
                return
        state["missing_button"] = answer
    QtCore.QTimer.singleShot(400, act)


def run():
    try:
        from cad_copilot.config import Profile
        from cad_copilot.llm import consent
        from cad_copilot.gui.consent_dialog import ensure_consent
        from cad_copilot.gui.settings_dialog import SettingsDialog
        from cad_copilot.gui.panel import CopilotPanel
        claude = Profile.from_preset("anthropic")
        grab_and("Don't send", "consent_dialog.png")
        state["declined"] = ensure_consent(None, claude) is False and not consent.allowed(claude.service_url)
        grab_and("Allow", "consent_dialog2.png")
        state["allowed"] = ensure_consent(None, claude) is True and consent.allowed(claude.service_url)
        state["no_question_for_local"] = ensure_consent(None, Profile.from_preset("ollama"))
        panel = CopilotPanel()
        state["panel_default_profile"] = panel.settings.active().name
        dlg = SettingsDialog(panel.settings)
        tabs = dlg.findChild(QtWidgets.QTabWidget)
        tabs.setCurrentIndex(2)
        dlg.show()
        QtWidgets.QApplication.processEvents()
        dlg.grab().save(os.path.join(OUT, "privacy_tab.png"))
        state["privacy_rows"] = [dlg.p_list.item(i).text() for i in range(dlg.p_list.count())]
        dlg.p_list.setCurrentRow(0)
        dlg._revoke()
        state["after_revoke"] = [dlg.p_list.item(i).text() for i in range(dlg.p_list.count())]
        state["revoked"] = not consent.allowed(claude.service_url)
        dlg.close()
        finish(all(state.get(k) for k in ("declined", "allowed", "no_question_for_local", "revoked")))
    except Exception:
        finish(False, traceback.format_exc())


QtCore.QTimer.singleShot(1500, run)
