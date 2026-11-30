# CAD Copilot - FreeCAD GUI entry point.
#
# FreeCAD executes this file at startup for every add-on folder in Mod/. The
# add-on folder itself is on sys.path, so the ``cad_copilot`` package imports
# directly. Keep this file small: the real code lives in cad_copilot/.

import FreeCADGui as Gui


class CadCopilotWorkbench(Gui.Workbench):
    MenuText = "CAD Copilot"
    ToolTip = "AI assistant that models in FreeCAD with the LLM of your choice"

    def __init__(self):
        import cad_copilot

        self.__class__.Icon = cad_copilot.ICON_PATH

    def Initialize(self):
        from cad_copilot.gui import commands

        commands.register()
        self.appendToolbar("CAD Copilot", commands.COMMANDS)
        self.appendMenu("CAD Copilot", commands.COMMANDS)

    def Activated(self):
        from cad_copilot.gui.panel import show_panel

        show_panel()

    def Deactivated(self):
        pass

    def GetClassName(self):
        return "Gui::PythonWorkbench"


Gui.addWorkbench(CadCopilotWorkbench())

# The copilot panel is useful in every workbench: register the commands, add
# "CAD Copilot" to the Tools menu everywhere and optionally open the panel,
# once the main window exists.
try:
    from PySide import QtCore
    from cad_copilot.gui.commands import startup as _cad_copilot_startup

    QtCore.QTimer.singleShot(0, _cad_copilot_startup)
except Exception as _exc:  # never break FreeCAD startup
    import FreeCAD

    FreeCAD.Console.PrintWarning("CAD Copilot: %s\n" % _exc)
