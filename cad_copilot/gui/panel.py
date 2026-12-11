"""The CAD Copilot chat panel (a dock widget inside FreeCAD)."""

from __future__ import annotations

import base64
import html
import json
import threading
from typing import Any, Dict, List, Optional

from .. import ICON_PATH
from ..agent.agent import AgentEvent
from ..config import Settings, load_settings, save_settings
from ..llm.http import CancelToken
from ..llm.types import ImageBlock
from .bridge import EventBridge, MainThreadExecutor
from .qt import QtCore, QtGui, QtWidgets, exec_dialog, mix
from .render import format_tool_text, markdown_to_html

DOCK_NAME = "CadCopilotDock"
_STATUS_ICONS = {"running": "⏳", "ok": "✔", "error": "✘", "declined": "⛔"}


def _summarize_args(name: str, args: Dict[str, Any]) -> str:
    if name == "run_python":
        return args.get("description") or (args.get("code", "").strip().splitlines() or [""])[0][:80]
    parts = []
    for k, v in args.items():
        if isinstance(v, (str, int, float, bool)):
            s = "%s=%s" % (k, v)
        elif isinstance(v, list) and len(v) <= 3 and all(isinstance(x, (int, float)) for x in v):
            s = "%s=%s" % (k, v)
        elif isinstance(v, list):
            s = "%s=[%d]" % (k, len(v))
        else:
            continue
        parts.append(s)
    text = ", ".join(parts)
    return text if len(text) <= 90 else text[:87] + "..."


class Transcript(QtWidgets.QTextBrowser):
    """Rich-text transcript that can display images produced by tools."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.images: Dict[str, Any] = {}
        self.full_images: Dict[str, Any] = {}  # the same images unscaled, for "click to enlarge"
        self.setOpenLinks(False)
        # break long paths or names that have no spaces instead of scrolling sideways
        self.setWordWrapMode(QtGui.QTextOption.WrapAtWordBoundaryOrAnywhere)

    def add_image(self, b64: str) -> str:
        # Not "img://N": Qt reads N as a host and asks for "img://0.0.0.0", so the image never showed.
        # The key is compared as Qt hands it back to loadResource.
        key = QtCore.QUrl("copilot-image:%d" % len(self.images)).toString()
        img = QtGui.QImage.fromData(QtCore.QByteArray(base64.b64decode(b64)))
        self.full_images[key] = img
        if not img.isNull() and img.width() > 320:
            img = img.scaledToWidth(320, QtCore.Qt.SmoothTransformation)
        self.images[key] = img
        return key

    def show_image(self, key: str) -> None:
        """The image at its own size in a dialog (scrolls when it is larger than the screen)."""
        img = self.full_images.get(key)
        if img is None or img.isNull():
            return
        dlg = QtWidgets.QDialog(self)
        dlg.setWindowTitle("CAD Copilot screenshot")
        lay = QtWidgets.QVBoxLayout(dlg)
        label = QtWidgets.QLabel()
        label.setPixmap(QtGui.QPixmap.fromImage(img))
        area = QtWidgets.QScrollArea()
        area.setWidget(label)
        lay.addWidget(area)
        dlg.resize(min(img.width() + 40, 1400), min(img.height() + 40, 1000))
        exec_dialog(dlg)

    def loadResource(self, rtype, url):  # noqa: N802 - Qt override
        key = url.toString()
        if key in self.images:
            return self.images[key]
        return super().loadResource(rtype, url)


class InputBox(QtWidgets.QPlainTextEdit):
    submitted = QtCore.Signal()
    # pasted or dropped images and files become attachments of the next message
    image_pasted = QtCore.Signal(object)  # QImage
    files_dropped = QtCore.Signal(list)  # local paths of images and PDFs

    def keyPressEvent(self, event):  # noqa: N802 - Qt override
        if event.key() in (QtCore.Qt.Key_Return, QtCore.Qt.Key_Enter) and not (event.modifiers() & QtCore.Qt.ShiftModifier):
            self.submitted.emit()
            return
        super().keyPressEvent(event)

    @staticmethod
    def _attachable(source) -> List[str]:
        if not source.hasUrls():
            return []
        paths = [u.toLocalFile() for u in source.urls() if u.isLocalFile()]
        exts = (".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp", ".tif", ".tiff", ".pdf")
        return paths if paths and all(p.lower().endswith(exts) for p in paths) else []

    def canInsertFromMimeData(self, source):  # noqa: N802 - Qt override
        return source.hasImage() or bool(self._attachable(source)) or super().canInsertFromMimeData(source)

    def insertFromMimeData(self, source):  # noqa: N802 - Qt override
        paths = self._attachable(source)
        if paths:
            self.files_dropped.emit(paths)
        elif source.hasImage() and not source.text().strip():
            self.image_pasted.emit(source.imageData())
        else:
            super().insertFromMimeData(source)


class ApprovalDialog(QtWidgets.QDialog):
    ALWAYS = 2

    def __init__(self, tool: str, args: Dict[str, Any], parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("CAD Copilot - approve %s" % tool)
        self.resize(640, 420)
        lay = QtWidgets.QVBoxLayout(self)
        desc = args.get("description") or "The copilot wants to run this Python code inside FreeCAD:"
        label = QtWidgets.QLabel(desc)
        label.setWordWrap(True)
        lay.addWidget(label)
        code = QtWidgets.QPlainTextEdit()
        code.setReadOnly(True)
        code.setPlainText(args.get("code") or json.dumps(args, indent=2))
        code.setFont(QtGui.QFontDatabase.systemFont(QtGui.QFontDatabase.FixedFont))
        lay.addWidget(code)
        note = QtWidgets.QLabel("Changes run as one undo step. Review code that touches files or the network.")
        note.setWordWrap(True)
        lay.addWidget(note)
        buttons = QtWidgets.QHBoxLayout()
        always = QtWidgets.QPushButton("Always allow in this chat")
        run = QtWidgets.QPushButton("Run")
        cancel = QtWidgets.QPushButton("Don't run")
        run.setDefault(True)
        buttons.addWidget(always)
        buttons.addStretch(1)
        buttons.addWidget(cancel)
        buttons.addWidget(run)
        lay.addLayout(buttons)
        always.clicked.connect(lambda: self.done(self.ALWAYS))
        run.clicked.connect(self.accept)
        cancel.clicked.connect(self.reject)


class CopilotPanel(QtWidgets.QWidget):
    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.settings: Settings = load_settings()
        self.agent = None
        self.executor = MainThreadExecutor()
        self.bridge = EventBridge()
        self.bridge.connect_to(self._on_event)
        self.cancel: Optional[CancelToken] = None
        self.worker: Optional[threading.Thread] = None
        self.entries: List[Dict[str, Any]] = []
        self.session_auto_approve = False
        self._render_pending = False
        self.attachments: List[Any] = []  # ImageBlock / DocumentBlock for the next message
        self._build_ui()
        self.workspace = None  # projects, the command ribbon, properties and search (workspace.py)
        try:
            from .workspace import Workspace

            self.workspace = Workspace(self)
        except Exception as exc:  # the chat works without them
            self._add_entry("error", text="Projects, the ribbon and search are not available: %s" % exc)
        self._reload_profiles()
        self._render()

    # ------------------------------------------------------------------
    # UI construction
    # ------------------------------------------------------------------
    def _build_ui(self) -> None:
        lay = QtWidgets.QVBoxLayout(self)
        lay.setContentsMargins(4, 4, 4, 4)

        top = QtWidgets.QHBoxLayout()
        self.profile_combo = QtWidgets.QComboBox()
        self.profile_combo.setToolTip("Model / provider profile")
        self.profile_combo.currentIndexChanged.connect(self._on_profile_changed)
        top.addWidget(self.profile_combo, 1)
        self.new_btn = QtWidgets.QToolButton()
        self.new_btn.setText("New")
        self.new_btn.setToolTip("Start a new conversation")
        self.new_btn.clicked.connect(self.new_chat)
        top.addWidget(self.new_btn)
        self.menu_btn = QtWidgets.QToolButton()
        self.menu_btn.setText("☰")
        self.menu_btn.setPopupMode(QtWidgets.QToolButton.InstantPopup)
        menu = QtWidgets.QMenu(self.menu_btn)
        menu.addAction("Settings...", self.open_settings)
        menu.addAction("MCP server...", self.open_mcp)
        menu.addAction("Undo last AI turn", self.undo_turn)
        menu.addAction("Redo AI turn", self.redo_turn)
        menu.addAction("Compact conversation", self.compact_conversation)
        menu.addAction("Usage and cost...", self.show_usage)
        menu.addSeparator()
        menu.addAction("Export transcript (Markdown)...", lambda: self.export("md"))
        menu.addAction("Save conversation (JSON)...", lambda: self.export("json"))
        menu.addAction("Load conversation (JSON)...", self.load_conversation)
        self.menu_btn.setMenu(menu)
        top.addWidget(self.menu_btn)
        lay.addLayout(top)

        self.view = Transcript()
        self.view.anchorClicked.connect(self._on_anchor)
        lay.addWidget(self.view, 1)

        self.status = QtWidgets.QLabel("")
        self.status.setWordWrap(True)
        lay.addWidget(self.status)

        self.input = InputBox()
        self.input.setPlaceholderText("Describe what to model or change...  (Enter to send, Shift+Enter for a new line)")
        self.input.setFixedHeight(80)
        self.input.submitted.connect(self.send)
        self.input.image_pasted.connect(self._attach_image)
        self.input.files_dropped.connect(self._attach_paths)
        self.attach_bar = QtWidgets.QWidget()
        self.attach_layout = QtWidgets.QHBoxLayout(self.attach_bar)
        self.attach_layout.setContentsMargins(0, 0, 0, 0)
        self.attach_bar.hide()
        lay.addWidget(self.attach_bar)
        lay.addWidget(self.input)

        row = QtWidgets.QHBoxLayout()
        self.attach_btn = QtWidgets.QToolButton()
        self.attach_btn.setText("Image...")
        self.attach_btn.setToolTip("Attach photos, sketches or PDF drawings to your message.\n"
                                   "You can also paste an image or drop files on the message box.")
        self.attach_btn.clicked.connect(self.attach_files)
        row.addWidget(self.attach_btn)
        self.attach_view = QtWidgets.QCheckBox("Attach view")
        self.attach_view.setToolTip("Send a screenshot of the 3D view with your message (vision models)")
        row.addWidget(self.attach_view)
        self.undo_btn = QtWidgets.QPushButton("Undo turn")
        self.undo_btn.setToolTip("Undo every change the copilot made in its last turn (again: the turn before)")
        self.undo_btn.clicked.connect(self.undo_turn)
        row.addWidget(self.undo_btn)
        self.redo_btn = QtWidgets.QPushButton("Redo turn")
        self.redo_btn.setToolTip("Redo the turn undone last")
        self.redo_btn.clicked.connect(self.redo_turn)
        row.addWidget(self.redo_btn)
        row.addStretch(1)
        self.stop_btn = QtWidgets.QPushButton("Stop")
        self.stop_btn.clicked.connect(self.stop)
        self.stop_btn.setEnabled(False)
        row.addWidget(self.stop_btn)
        self.send_btn = QtWidgets.QPushButton("Send")
        self.send_btn.setDefault(True)
        self.send_btn.clicked.connect(self.send)
        row.addWidget(self.send_btn)
        lay.addLayout(row)

    # ------------------------------------------------------------------
    # profiles & settings
    # ------------------------------------------------------------------
    def _reload_profiles(self) -> None:
        self.profile_combo.blockSignals(True)
        self.profile_combo.clear()
        active = self.settings.active()
        for i, p in enumerate(self.settings.profiles):
            self.profile_combo.addItem("%s - %s" % (p.name, p.model), p.id)
            if active is not None and p.id == active.id:
                self.profile_combo.setCurrentIndex(i)
        self.profile_combo.blockSignals(False)

    def _on_profile_changed(self, index: int) -> None:
        pid = self.profile_combo.itemData(index)
        if pid:
            self.settings.active_profile = pid
            save_settings(self.settings)
            if self.agent is not None:
                from ..copilot import apply_settings

                apply_settings(self.agent, self.settings)

    def open_settings(self) -> None:
        from .settings_dialog import SettingsDialog

        dlg = SettingsDialog(self.settings, self)
        if exec_dialog(dlg):
            self.settings = dlg.result_settings()
            notes = getattr(save_settings(self.settings), "key_notes", None)
            if notes:
                QtWidgets.QMessageBox.warning(self, "API keys", "\n".join(notes))
            self._reload_profiles()
            if self.agent is not None:
                from ..copilot import apply_settings

                apply_settings(self.agent, self.settings)
            self._render()

    def open_mcp(self) -> None:
        from .mcp_listener import show_dialog

        show_dialog(self)

    def _ensure_agent(self) -> bool:
        if self.agent is not None:
            return True  # a missing key on a later profile switch surfaces as a provider error
        profile = self.settings.active()
        if profile is None:
            self._add_entry("error", text="No provider profile configured. Open Settings to add one.")
            return False
        if profile.needs_key and not profile.has_key and not profile.env_key_pending:
            self._add_entry("error", text="Profile '%s' has no API key. Open Settings (☰ menu) to add one%s." % (
                profile.name, " or set %s" % profile.api_key_env if profile.api_key_env else ""))
            return False
        from ..agent.usage import UsageLedger
        from ..config import usage_path
        from ..copilot import create_agent

        self.agent = create_agent(self.settings, profile, gui=True, executor=self.executor, approver=self._approve,
                                  ledger=UsageLedger(usage_path("freecad")))
        if getattr(self, "workspace", None) is not None:
            self.workspace.agent_created(self.agent)  # a project's conversation continues in it
        return True

    def show_usage(self) -> None:
        """Tokens and estimated cost (last request, conversation, today, all time), prices and budgets."""
        if not self._ensure_agent():
            return
        from ..agent.usage import usage_report

        QtWidgets.QMessageBox.information(self, "Usage and cost", usage_report(self.agent.meter) + "\n\n"
                                          "Costs are estimates from the reported tokens and published prices. "
                                          "Set budgets in the settings (Behaviour); see docs/cost.md.")

    def _continue_over_budget(self, stop: Dict[str, Any]) -> None:
        """A day or project budget stopped the turn: offer to run one more request past it."""
        answer = QtWidgets.QMessageBox.question(
            self, "Budget reached", "%s\n\nContinue anyway with one more request?" % stop.get("message", ""))
        if answer == QtWidgets.QMessageBox.Yes and self.agent is not None and not self.busy:
            self.agent.meter.allow_over_budget_once()
            self.input.setPlainText("continue")
            self.send()

    def _approve(self, tool: str, args: Dict[str, Any]) -> bool:
        if self.session_auto_approve:
            return True
        dlg = ApprovalDialog(tool, args, self)
        res = exec_dialog(dlg)
        if res == ApprovalDialog.ALWAYS:
            self.session_auto_approve = True
            return True
        return bool(res)

    # ------------------------------------------------------------------
    # actions
    # ------------------------------------------------------------------
    @property
    def busy(self) -> bool:
        return self.worker is not None and self.worker.is_alive()

    def _allowed(self) -> bool:
        """Ask before the first request to a remote model service (and check its key after that: a key in
        the environment is only read once the service is allowed)."""
        from .consent_dialog import declined_text, ensure_consent

        profile = self.settings.active()
        if not ensure_consent(self, profile):
            self._add_entry("error", text=declined_text(profile))
            return False
        if profile is not None and profile.needs_key and not profile.has_key:
            self._add_entry("error", text="Profile '%s' has no API key. Open Settings (☰ menu) to add one%s." % (
                profile.name, " or set %s" % profile.api_key_env if profile.api_key_env else ""))
            return False
        return True

    def send(self) -> None:
        text = self.input.toPlainText().strip()
        if (not text and not self.attachments) or self.busy:
            return
        if not self._ensure_agent() or not self._allowed():
            return
        from ..llm.attachments import provider_reason

        problem = provider_reason(self.agent.provider, self.attachments)
        if problem:  # keep the attachments: the user can switch the profile and send again
            self._add_entry("error", text=problem)
            return
        images: List[Any] = list(self.attachments)
        if self.attach_view.isChecked():
            try:
                from ..tools.view_tools import capture

                images.append(capture(self.agent.ctx, "current", fit=False))
            except Exception as exc:
                self._add_entry("info", text="Could not capture the view: %s" % exc)
        self.input.clear()
        entry = self._add_entry("user", text=text)
        self._show_attachments(entry, images)
        self.attachments = []
        self._render_attachments()
        self.cancel = CancelToken()
        self._set_busy(True)
        agent, cancel = self.agent, self.cancel

        def work():
            try:
                agent.run(text, images=images, on_event=self.bridge.event.emit, cancel=cancel)
            except Exception as exc:  # never let the worker die silently
                self.bridge.event.emit(AgentEvent("error", {"message": "%s: %s" % (type(exc).__name__, exc)}))
                self.bridge.event.emit(AgentEvent("turn_end", {}))

        self.worker = threading.Thread(target=work, name="cad-copilot-agent", daemon=True)
        self.worker.start()

    # -- attachments ---------------------------------------------------
    def attach_files(self) -> None:
        from .attach import FILE_FILTER

        paths, _ = QtWidgets.QFileDialog.getOpenFileNames(self, "Attach images or PDF drawings", "", FILE_FILTER)
        self._attach_paths(paths)

    def _attach_paths(self, paths: List[str]) -> None:
        from ..llm.attachments import AttachmentError
        from .attach import block_from_file

        for path in paths:
            try:
                self._add_attachment(block_from_file(path))
            except (AttachmentError, OSError) as exc:
                self._add_entry("error", text=str(exc))

    def _attach_image(self, image: Any) -> None:
        from ..llm.attachments import AttachmentError
        from .attach import block_from_image

        try:
            self._add_attachment(block_from_image(image, "pasted-image.png"))
        except AttachmentError as exc:
            self._add_entry("error", text=str(exc))

    def _add_attachment(self, block: Any) -> None:
        from ..llm.attachments import MAX_ATTACHMENTS

        if len(self.attachments) >= MAX_ATTACHMENTS:
            self._add_entry("error", text="A message can carry at most %d attachments." % MAX_ATTACHMENTS)
            return
        self.attachments.append(block)
        self._render_attachments()

    def _render_attachments(self) -> None:
        from ..llm.attachments import describe

        while self.attach_layout.count():
            widget = self.attach_layout.takeAt(0).widget()
            if widget is not None:
                widget.hide()
                widget.deleteLater()
        for i, block in enumerate(self.attachments):
            chip = QtWidgets.QToolButton()
            chip.setText("%s  \u2715" % describe(block))
            chip.setToolTip("Remove this attachment")
            if isinstance(block, ImageBlock):
                img = QtGui.QImage.fromData(QtCore.QByteArray(base64.b64decode(block.data)))
                if not img.isNull():
                    chip.setIcon(QtGui.QIcon(QtGui.QPixmap.fromImage(img)))
                    chip.setIconSize(QtCore.QSize(40, 40))
                    chip.setToolButtonStyle(QtCore.Qt.ToolButtonTextBesideIcon)
            chip.clicked.connect(lambda _=False, b=block: self._remove_attachment(b))
            self.attach_layout.addWidget(chip)
        self.attach_layout.addStretch(1)
        self.attach_bar.setVisible(bool(self.attachments))

    def _remove_attachment(self, block: Any) -> None:
        self.attachments = [b for b in self.attachments if b is not block]
        self._render_attachments()

    def _show_attachments(self, entry: Dict[str, Any], blocks: List[Any]) -> None:
        from ..llm.attachments import describe

        entry["images"] = [self.view.add_image(b.data) for b in blocks if isinstance(b, ImageBlock)]
        entry["files"] = [describe(b) for b in blocks if not isinstance(b, ImageBlock)]

    def stop(self) -> None:
        if self.cancel is not None:
            self.cancel.cancel()
            self.status.setText("Stopping...")

    def new_chat(self) -> None:
        if self.busy:
            return
        if self.agent is not None:
            self.agent.reset()
        self.session_auto_approve = False
        self.entries = []
        self.view.images.clear()
        self.status.setText("")
        self._render()

    def compact_conversation(self) -> None:
        """Summarize the conversation so far for the model (the transcript keeps everything)."""
        if self.busy:
            return
        if self.agent is None or not self.agent.messages:
            self._add_entry("info", text="Nothing to compact yet.")
            return
        if not self._allowed():
            return
        self.cancel = CancelToken()
        self._set_busy(True)
        self.status.setText("Compacting the conversation...")
        agent, cancel = self.agent, self.cancel

        def work():
            try:
                agent.compact(on_event=self.bridge.event.emit, cancel=cancel)
            except Exception as exc:  # never let the worker die silently
                self.bridge.event.emit(AgentEvent("error", {"message": "%s: %s" % (type(exc).__name__, exc)}))
            self.bridge.event.emit(AgentEvent("turn_end", {}))

        self.worker = threading.Thread(target=work, name="cad-copilot-compact", daemon=True)
        self.worker.start()

    def undo_turn(self) -> None:
        """Undo the last turn's changes; again, the turn before it (FreeCAD's undo steps, per turn)."""
        if self.busy or self.agent is None:
            return
        n = self.agent.ctx.undo_turn()
        self._add_entry("info", text="Undid %d change(s) from the last turn." % n if n else "Nothing to undo.")

    def redo_turn(self) -> None:
        if self.busy or self.agent is None:
            return
        n = self.agent.ctx.redo_turn()
        self._add_entry("info", text="Redid %d change(s)." % n if n else "Nothing to redo.")

    def export(self, fmt: str) -> None:
        if self.agent is None or not self.agent.messages:
            return
        from ..agent.session import agent_to_json, transcript_markdown

        filt = "Markdown (*.md)" if fmt == "md" else "JSON (*.json)"
        path, _ = QtWidgets.QFileDialog.getSaveFileName(self, "Export conversation", "copilot." + fmt, filt)
        if not path:
            return
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(transcript_markdown(self.agent.messages) if fmt == "md" else agent_to_json(self.agent))

    def load_conversation(self) -> None:
        if self.busy or not self._ensure_agent():
            return
        from ..agent.session import load_agent

        path, _ = QtWidgets.QFileDialog.getOpenFileName(self, "Load conversation", "", "JSON (*.json)")
        if not path:
            return
        with open(path, "r", encoding="utf-8") as fh:
            load_agent(self.agent, fh.read())
        self.entries = []
        tools: Dict[str, Dict[str, Any]] = {}
        for m in self.agent.messages:
            if m.role == "assistant":
                if m.text:
                    self._add_entry("assistant", text=m.text)
                for c in m.tool_calls:
                    tools[c.id] = self._add_entry("tool", id=c.id, name=c.name, args=c.arguments, state="ok",
                                                  result="", expanded=False)
            elif m.role == "user":
                texts = [b.text for b in m.content if getattr(b, "type", "") == "text" and not b.text.startswith("<freecad_context>")]
                if texts or m.attachments:
                    self._show_attachments(self._add_entry("user", text="\n".join(texts)), m.attachments)
                for r in m.tool_results:  # their screenshots too
                    entry = tools.get(r.tool_call_id)
                    if entry is not None:
                        entry["state"] = "error" if r.is_error else "ok"
                        entry["result"] = r.text
                        if r.images:
                            entry["image"] = self.view.add_image(r.images[0].data)
        self._add_entry("info", text="Conversation loaded (%d messages)." % len(self.agent.messages))

    def _set_busy(self, busy: bool) -> None:
        self.send_btn.setEnabled(not busy)
        self.stop_btn.setEnabled(busy)
        self.new_btn.setEnabled(not busy)
        self.undo_btn.setEnabled(not busy)
        self.redo_btn.setEnabled(not busy)
        self.profile_combo.setEnabled(not busy)
        if busy:
            self.status.setText("Thinking...")

    # ------------------------------------------------------------------
    # agent events (GUI thread)
    # ------------------------------------------------------------------
    def _current_assistant(self) -> Dict[str, Any]:
        if self.entries and self.entries[-1]["kind"] == "assistant" and self.entries[-1].get("open"):
            return self.entries[-1]
        return self._add_entry("assistant", text="", thinking="", open=True)

    def _on_event(self, ev: AgentEvent) -> None:
        k, d = ev.kind, ev.data
        if k == "text":
            self._current_assistant()["text"] += d["text"]
        elif k == "thinking":
            if self.settings.show_thinking:
                self._current_assistant()["thinking"] += d["text"]
        elif k == "status":
            if d.get("state") == "compacting":
                self.status.setText("Compacting the conversation...")
            else:
                self.status.setText("Thinking... (step %d)" % d.get("step", 1))
        elif k == "compacted":
            from ..agent.compaction import describe

            self._close_assistant()
            self._add_entry("error" if d.get("error") and not d.get("changed") else "info", text=describe(d))
        elif k == "tool_call_start":
            self.status.setText("Preparing %s..." % (d.get("name") or "tool"))
        elif k == "tool_start":
            self._close_assistant()
            call = d["call"]
            self._add_entry("tool", id=call.id, name=call.name, args=call.arguments, state="running", result="", expanded=False)
            self.status.setText("Running %s..." % call.name)
        elif k == "tool_end":
            call, res = d["call"], d["result"]
            entry = next((e for e in reversed(self.entries) if e["kind"] == "tool" and e.get("id") == call.id), None)
            if entry is None:
                entry = self._add_entry("tool", id=call.id, name=call.name, args=call.arguments, expanded=False)
            entry["state"] = "declined" if d.get("declined") else ("error" if res.is_error else "ok")
            entry["result"] = res.text
            entry["duration"] = d.get("duration", 0.0)
            imgs = res.images
            if imgs:
                entry["image"] = self.view.add_image(imgs[0].data)
        elif k == "assistant_message":
            msg = d["message"]
            last = self.entries[-1] if self.entries else None
            streamed = last is not None and last["kind"] == "assistant" and last.get("open") and last["text"]
            if msg.text and not streamed:  # non-streaming providers deliver the text only here
                if last is not None and last["kind"] == "assistant" and last.get("open"):
                    last["text"] = msg.text
                else:
                    self._add_entry("assistant", text=msg.text, thinking="")
            self._close_assistant()
        elif k == "retry":
            if self.entries and self.entries[-1]["kind"] == "assistant" and self.entries[-1].get("open"):
                self.entries.pop()
            self._add_entry("info", text="Provider error, retrying (%s)" % d.get("message", ""))
        elif k == "usage":
            total = d["total"]
            self._usage_text = "Tokens: %s in (%s cached) / %s out" % (
                _k(total.input_tokens + total.cache_write_tokens), _k(total.cache_read_tokens), _k(total.output_tokens))
            cost = d.get("cost")
            if cost:
                from ..agent.usage import Tally

                self._usage_text += " · this request %s · conversation %s" % (
                    Tally.from_dict(cost.get("turn")).cost_text(), Tally.from_dict(cost.get("conversation")).cost_text())
        elif k == "budget":
            self._add_entry("info", text=d.get("message", ""))
            if d.get("level") == "stop" and d.get("scope") != "turn":
                self._budget_stop = d
        elif k == "loop_guard":
            if d.get("action") == "nudge":
                self._add_entry("info", text="Loop guard: %s" % d.get("message", ""))
        elif k == "error":
            self._close_assistant()
            self._add_entry("error", text=d.get("message", "error"))
        elif k == "turn_end":
            self._close_assistant()
            self._set_busy(False)
            res = d.get("result")
            if res is not None and res.status == "cancelled":
                self._add_entry("info", text="Stopped.")
            self.status.setText(getattr(self, "_usage_text", ""))
            stop = getattr(self, "_budget_stop", None)
            self._budget_stop = None
            if stop is not None and res is not None and res.status == "budget":
                QtCore.QTimer.singleShot(0, lambda: self._continue_over_budget(stop))
        self._schedule_render()

    def _close_assistant(self) -> None:
        if self.entries and self.entries[-1]["kind"] == "assistant":
            e = self.entries[-1]
            e["open"] = False
            if not e["text"].strip() and not e.get("thinking", "").strip():
                self.entries.pop()

    def _add_entry(self, kind: str, **data: Any) -> Dict[str, Any]:
        entry = dict(kind=kind, **data)
        self.entries.append(entry)
        self._schedule_render()
        return entry

    def _on_anchor(self, url) -> None:
        s = url.toString()
        if s.startswith("tool:"):
            i = int(s.split(":", 1)[1])
            if 0 <= i < len(self.entries):
                self.entries[i]["expanded"] = not self.entries[i].get("expanded")
                self._render(keep_scroll=True)
        elif s.startswith("enlarge:"):
            self.view.show_image(s.split(":", 1)[1])
        else:
            QtGui.QDesktopServices.openUrl(url)

    # ------------------------------------------------------------------
    # rendering
    # ------------------------------------------------------------------
    def _schedule_render(self) -> None:
        if not self._render_pending:
            self._render_pending = True
            QtCore.QTimer.singleShot(50, self._render)

    def _render(self, keep_scroll: bool = False) -> None:
        self._render_pending = False
        pal = self.view.palette()
        base, text = pal.color(QtGui.QPalette.Base), pal.color(QtGui.QPalette.Text)
        hl = pal.color(QtGui.QPalette.Highlight)
        user_bg, tool_bg, code_bg = mix(base, hl, 0.18), mix(base, text, 0.06), mix(base, text, 0.10)
        muted = mix(text, base, 0.45)
        err = "#c0392b"
        parts = []
        if not self.entries:
            parts.append(
                '<p style="color:%s;">Ask the copilot to create or change geometry, e.g.<br>'
                "<i>&quot;Make a 60x40x20 mm box with a 30 mm hole through the top and 2 mm fillets on the "
                "vertical edges&quot;</i> or <i>&quot;What is the volume of the selected part?&quot;</i></p>" % muted
            )
        for i, e in enumerate(self.entries):
            k = e["kind"]
            if k == "user":
                keys = e.get("images") or ([e["image"]] if e.get("image") else [])
                img = "".join('<br><img src="%s">' % key for key in keys)
                img += "".join('<br><i>&#128206; %s</i>' % html.escape(f) for f in e.get("files") or [])
                parts.append(
                    '<table width="100%%" cellpadding="6" style="background-color:%s;"><tr><td>%s%s</td></tr></table>'
                    % (user_bg, html.escape(e["text"]).replace("\n", "<br>"), img)
                )
            elif k == "assistant":
                if e.get("thinking"):
                    parts.append('<p style="color:%s;"><i>%s</i></p>' % (muted, html.escape(e["thinking"][-1500:]).replace("\n", "<br>")))
                if e["text"]:
                    parts.append(markdown_to_html(e["text"], code_bg))
            elif k == "tool":
                icon = _STATUS_ICONS.get(e.get("state", "running"), "")
                summary = html.escape(_summarize_args(e["name"], e.get("args") or {}))
                dur = " (%.1fs)" % e["duration"] if e.get("duration") else ""
                color = err if e.get("state") in ("error", "declined") else muted
                row = '<a href="tool:%d" style="text-decoration:none; color:%s;">%s <b>%s</b> %s%s</a>' % (
                    i, color, icon, html.escape(e["name"]), summary, dur)
                body = ""
                if e.get("expanded"):
                    args = html.escape(format_tool_text(e.get("args") or {}, 4000))
                    res = html.escape(format_tool_text(e.get("result") or "", 6000))
                    pre = '<pre style="background-color:%s; white-space:pre-wrap;">%s</pre>'
                    body = pre % (code_bg, args) + pre % (code_bg, res)
                img = ('<br><a href="enlarge:%s" title="Click to enlarge"><img src="%s"></a>' % (e["image"], e["image"])
                       if e.get("image") else "")
                parts.append('<table width="100%%" cellpadding="3" style="background-color:%s;"><tr><td>%s%s%s</td></tr></table>'
                             % (tool_bg, row, img, body))
            elif k == "error":
                parts.append('<p style="color:%s;"><b>Error:</b> %s</p>' % (err, html.escape(e["text"])))
            elif k == "info":
                parts.append('<p style="color:%s;"><i>%s</i></p>' % (muted, html.escape(e["text"])))
        bar = self.view.verticalScrollBar()
        at_bottom = bar.value() >= bar.maximum() - 4
        old = bar.value()
        self.view.setHtml("\n".join(parts))
        if keep_scroll or not at_bottom:
            bar.setValue(old)
        else:
            bar.setValue(bar.maximum())


def _k(n: int) -> str:
    return "%.1fk" % (n / 1000.0) if n >= 1000 else str(n)


# ----------------------------------------------------------------------
# dock management
# ----------------------------------------------------------------------

def _main_window():
    import FreeCADGui  # type: ignore

    return FreeCADGui.getMainWindow()


def get_dock(create: bool = True):
    mw = _main_window()
    dock = mw.findChild(QtWidgets.QDockWidget, DOCK_NAME)
    if dock is None and create:
        dock = QtWidgets.QDockWidget("CAD Copilot", mw)
        dock.setObjectName(DOCK_NAME)
        dock.setWidget(CopilotPanel(dock))
        dock.setWindowIcon(QtGui.QIcon(ICON_PATH))
        mw.addDockWidget(QtCore.Qt.RightDockWidgetArea, dock)
    return dock


def show_panel() -> None:
    dock = get_dock()
    dock.show()
    dock.raise_()
    dock.widget().input.setFocus()


def toggle_panel() -> None:
    dock = get_dock()
    if dock.isVisible():
        dock.hide()
    else:
        show_panel()
