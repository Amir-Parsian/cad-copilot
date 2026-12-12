"""FreeCAD GUI commands and global menu integration."""

from __future__ import annotations

from .. import ICON_PATH

COMMANDS = ["CadCopilot_TogglePanel", "CadCopilot_NewChat", "CadCopilot_Search", "CadCopilot_Settings",
            "CadCopilot_McpServer"]
_registered = False


class _TogglePanel:
    def GetResources(self):  # noqa: N802 - FreeCAD API
        return {
            "Pixmap": ICON_PATH,
            "MenuText": "CAD Copilot",
            "ToolTip": "Show or hide the AI copilot chat panel",
        }

    def Activated(self):  # noqa: N802
        from .panel import toggle_panel

        toggle_panel()

    def IsActive(self):  # noqa: N802
        return True


class _NewChat:
    def GetResources(self):  # noqa: N802
        return {"Pixmap": ICON_PATH, "MenuText": "New copilot chat", "ToolTip": "Start a new conversation"}

    def Activated(self):  # noqa: N802
        from .panel import get_dock, show_panel

        show_panel()
        get_dock().widget().new_chat()

    def IsActive(self):  # noqa: N802
        return True


class _Search:
    """The panel's search. Its keys, Ctrl+K as in the desktop app, are the panel's own application shortcut
    (FreeCAD has no Ctrl+K), so they work before this command is in a menu."""

    def GetResources(self):  # noqa: N802
        return {"Pixmap": ICON_PATH, "MenuText": "Copilot search (Ctrl+K)...",
                "ToolTip": "Search the copilot's commands, what it can do, projects and the document's objects"}

    def Activated(self):  # noqa: N802
        from .panel import get_dock, show_panel

        show_panel()
        workspace = getattr(get_dock().widget(), "workspace", None)
        if workspace is not None:
            workspace.open_search()

    def IsActive(self):  # noqa: N802
        return True


class _Settings:
    def GetResources(self):  # noqa: N802
        return {"Pixmap": ICON_PATH, "MenuText": "Copilot settings...", "ToolTip": "Configure models, API keys and behaviour"}

    def Activated(self):  # noqa: N802
        from .panel import get_dock

        get_dock().widget().open_settings()

    def IsActive(self):  # noqa: N802
        return True


class _McpServer:
    def GetResources(self):  # noqa: N802
        return {
            "Pixmap": ICON_PATH,
            "MenuText": "MCP server...",
            "ToolTip": "Let MCP clients (Claude Desktop, Claude Code, Cursor, ...) model in this FreeCAD window",
        }

    def Activated(self):  # noqa: N802
        from .mcp_listener import show_dialog

        show_dialog()

    def IsActive(self):  # noqa: N802
        return True


def register() -> None:
    global _registered
    if _registered:
        return
    import FreeCADGui  # type: ignore

    FreeCADGui.addCommand("CadCopilot_TogglePanel", _TogglePanel())
    FreeCADGui.addCommand("CadCopilot_NewChat", _NewChat())
    FreeCADGui.addCommand("CadCopilot_Search", _Search())
    FreeCADGui.addCommand("CadCopilot_Settings", _Settings())
    FreeCADGui.addCommand("CadCopilot_McpServer", _McpServer())
    _registered = True


class _Manipulator:
    """Adds the copilot toggle to the Tools menu of every workbench (FreeCAD 0.21+)."""

    def modifyMenuBar(self):  # noqa: N802
        return [{"append": "CadCopilot_TogglePanel", "menuItem": "Std_DlgParameter"},
                {"append": "CadCopilot_Search", "menuItem": "CadCopilot_TogglePanel"}]


_manipulator = None


def install_global_menu() -> None:
    global _manipulator
    import FreeCADGui  # type: ignore

    if _manipulator is None and hasattr(FreeCADGui, "addWorkbenchManipulator"):
        _manipulator = _Manipulator()
        FreeCADGui.addWorkbenchManipulator(_manipulator)


def startup() -> None:
    """Called once the FreeCAD GUI is up (from InitGui.py)."""
    import FreeCAD  # type: ignore

    try:
        register()
        install_global_menu()
        from ..config import load_settings

        if load_settings().open_panel_on_start:
            from .panel import show_panel

            show_panel()
    except Exception as exc:  # pragma: no cover - never break FreeCAD startup
        FreeCAD.Console.PrintWarning("CAD Copilot: startup failed: %s\n" % exc)
    try:
        from .mcp_listener import start_from_settings

        url = start_from_settings()
        if url:
            FreeCAD.Console.PrintMessage("CAD Copilot: MCP server listening on %s\n" % url)
    except Exception as exc:  # pragma: no cover - e.g. the port is taken by another FreeCAD
        FreeCAD.Console.PrintWarning("CAD Copilot: the MCP server did not start: %s\n" % exc)
