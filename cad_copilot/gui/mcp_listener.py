"""Serve MCP clients from the running FreeCAD GUI (CAD Copilot > MCP server).

The listener is off by default. Once started it serves Streamable HTTP on 127.0.0.1 (see
:mod:`cad_copilot.mcp.http`) in a background thread. Every tool call and every context read runs
on the Qt main thread through :class:`MainThreadExecutor`, so clients see the user's selection,
``capture_view`` and ``set_view`` work, and the user watches each change happen (and can undo it).

The URL and a random token go to the connection file (:mod:`cad_copilot.mcp.connect`), which
``cad-copilot mcp --connect`` reads.
"""

from __future__ import annotations

import threading
from typing import Any, Optional

from .qt import QtWidgets, exec_dialog


class McpListener:
    """The FreeCAD GUI's MCP endpoint. Start and stop it on the main thread."""

    def __init__(self) -> None:
        self.httpd: Any = None
        self.server: Any = None  # the McpServer
        self.executor: Any = None
        self.thread: Optional[threading.Thread] = None
        self.url = ""
        self.token = ""
        self.connection_file = ""

    @property
    def running(self) -> bool:
        return self.httpd is not None

    def start(self, port: int, allow_python: bool = False) -> str:
        """Listen on 127.0.0.1:``port`` (0 picks a free port) and write the connection file. Returns the URL."""
        from ..agent.context import document_context, freecad_version
        from ..config import load_settings
        from ..mcp.connect import connection_path, new_token, stored_token, write_connection
        from ..mcp.http import endpoint_url, make_http_server
        from ..mcp.server import McpServer, copilot_prompt, server_instructions
        from ..tools import build_registry
        from ..tools.fc import FreeCADContext
        from .bridge import MainThreadExecutor

        self.stop()
        executor = MainThreadExecutor()  # created here, on the main thread
        ctx = FreeCADContext(gui=True)
        version = freecad_version(ctx.App)
        server = McpServer(
            build_registry(),
            ctx,
            executor,
            allow_risky=allow_python,
            context_builder=lambda: document_context(ctx),
            prompt_builder=lambda: copilot_prompt(version, load_settings().custom_instructions, gui=True),
            instructions=server_instructions(version, gui=True),
            risky_hint="in FreeCAD, turn on 'Offer run_python' under CAD Copilot > MCP server",
            log=lambda text: ctx.App.Console.PrintLog("CAD Copilot MCP: %s\n" % text),  # stderr shows as errors
        )
        path = connection_path()
        token = stored_token(path) or new_token()
        httpd = make_http_server(server, token, "127.0.0.1", int(port))
        url = endpoint_url(httpd)
        try:
            write_connection(path, url, token)
        except Exception:
            httpd.server_close()
            raise
        thread = threading.Thread(target=httpd.serve_forever, name="cad-copilot-mcp", daemon=True)
        thread.start()
        self.httpd, self.server, self.executor, self.thread = httpd, server, executor, thread
        self.url, self.token, self.connection_file = url, token, path
        return url

    def stop(self) -> None:
        httpd, self.httpd = self.httpd, None
        if httpd is not None:
            httpd.shutdown()
            httpd.server_close()
        self.server = self.thread = None

    def set_allow_python(self, allow: bool) -> None:
        if self.server is not None:
            self.server.allow_risky = bool(allow)


_listener = McpListener()


def listener() -> McpListener:
    return _listener


def update_settings(**values: Any) -> None:
    """Save MCP settings, and keep the chat panel's copy of the settings in step."""
    from ..config import load_settings, save_settings

    settings = load_settings()
    for key, value in values.items():
        setattr(settings, key, value)
    save_settings(settings)
    try:
        from .panel import get_dock

        dock = get_dock(create=False)
        if dock is not None:
            for key, value in values.items():
                setattr(dock.widget().settings, key, value)
    except Exception:  # no main window (tests) or no panel yet
        pass


def start_from_settings() -> Optional[str]:
    """Start the listener if the user chose 'Start when FreeCAD starts' (called at FreeCAD startup)."""
    from ..config import load_settings

    settings = load_settings()
    if not settings.mcp_on_start:
        return None
    return listener().start(settings.mcp_port, settings.mcp_allow_python)


class McpDialog(QtWidgets.QDialog):
    def __init__(self, parent=None) -> None:
        from ..config import load_settings

        super().__init__(parent)
        self.setWindowTitle("CAD Copilot - MCP server")
        self.resize(720, 560)
        settings = load_settings()
        lay = QtWidgets.QVBoxLayout(self)
        intro = QtWidgets.QLabel(
            "Let MCP clients such as Claude Desktop, Claude Code or Cursor model in this FreeCAD window with the "
            "copilot's tools. You see every change as it happens, and each one is an undo step. The server only "
            "accepts connections from this computer that present its token."
        )
        intro.setWordWrap(True)
        lay.addWidget(intro)

        row = QtWidgets.QHBoxLayout()
        self.status = QtWidgets.QLabel()
        self.status.setWordWrap(True)
        row.addWidget(self.status, 1)
        self.toggle_btn = QtWidgets.QPushButton()
        self.toggle_btn.clicked.connect(self.toggle)
        row.addWidget(self.toggle_btn)
        lay.addLayout(row)

        form = QtWidgets.QFormLayout()
        self.port = QtWidgets.QSpinBox()
        self.port.setRange(1024, 65535)
        self.port.setValue(int(settings.mcp_port))
        self.port.setToolTip("Applies the next time the server starts")
        self.port.valueChanged.connect(lambda v: update_settings(mcp_port=int(v)))
        form.addRow("Port:", self.port)
        self.on_start = QtWidgets.QCheckBox("Start the MCP server when FreeCAD starts")
        self.on_start.setChecked(bool(settings.mcp_on_start))
        self.on_start.toggled.connect(lambda v: update_settings(mcp_on_start=bool(v)))
        form.addRow("", self.on_start)
        self.allow_python = QtWidgets.QCheckBox(
            "Offer run_python: clients can run any Python code in FreeCAD, without asking you here")
        self.allow_python.setChecked(bool(settings.mcp_allow_python))
        self.allow_python.toggled.connect(self._on_allow_python)
        form.addRow("", self.allow_python)
        lay.addLayout(form)

        lay.addWidget(QtWidgets.QLabel("Connect a client:"))
        self.setup = QtWidgets.QPlainTextEdit()
        self.setup.setReadOnly(True)
        self.setup.setLineWrapMode(QtWidgets.QPlainTextEdit.NoWrap)
        try:
            from .qt import QtGui

            self.setup.setFont(QtGui.QFontDatabase.systemFont(QtGui.QFontDatabase.FixedFont))
        except Exception:  # pragma: no cover - cosmetic
            pass
        lay.addWidget(self.setup, 1)

        buttons = QtWidgets.QHBoxLayout()
        copy = QtWidgets.QPushButton("Copy")
        copy.clicked.connect(lambda: QtWidgets.QApplication.clipboard().setText(self.setup.toPlainText()))
        buttons.addWidget(copy)
        buttons.addStretch(1)
        close = QtWidgets.QPushButton("Close")
        close.clicked.connect(self.accept)
        buttons.addWidget(close)
        lay.addLayout(buttons)
        self._refresh()

    def _on_allow_python(self, value: bool) -> None:
        update_settings(mcp_allow_python=bool(value))
        listener().set_allow_python(value)  # clients see the change when they list the tools again

    def toggle(self) -> None:
        lis = listener()
        if lis.running:
            lis.stop()
        else:
            try:
                lis.start(self.port.value(), self.allow_python.isChecked())
            except OSError as exc:
                QtWidgets.QMessageBox.warning(
                    self, "MCP server", "Could not listen on port %d: %s\nChoose another port." % (self.port.value(), exc))
        self._refresh()

    def _refresh(self) -> None:
        lis = listener()
        if lis.running:
            from ..mcp.connect import client_setup

            self.status.setText("<b>Running</b> at %s" % lis.url)
            self.toggle_btn.setText("Stop")
            self.setup.setPlainText(client_setup(lis.url, lis.token, lis.connection_file))
        else:
            self.status.setText("<b>Stopped.</b> Clients cannot reach FreeCAD.")
            self.toggle_btn.setText("Start")
            self.setup.setPlainText("Start the server to see how to connect your MCP client.")


def show_dialog(parent=None) -> None:
    if parent is None:
        import FreeCADGui  # type: ignore

        parent = FreeCADGui.getMainWindow()
    exec_dialog(McpDialog(parent))
