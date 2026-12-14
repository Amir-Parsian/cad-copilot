"""Settings dialog: provider profiles and copilot behaviour."""

from __future__ import annotations

import copy
import json
from typing import Optional

from ..config import Profile, Settings, key_follows
from ..llm.presets import PRESETS, PRESETS_BY_ID
from .qt import QtCore, QtGui, QtWidgets


class SettingsDialog(QtWidgets.QDialog):
    def __init__(self, settings: Settings, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("CAD Copilot Settings")
        self.resize(760, 560)
        self.settings = copy.deepcopy(settings)
        self._current: Optional[Profile] = None
        self._loading = False
        self._key_edited = False  # the user typed in the API key field of the profile shown

        lay = QtWidgets.QVBoxLayout(self)
        tabs = QtWidgets.QTabWidget()
        tabs.addTab(self._build_profiles_tab(), "Models")
        tabs.addTab(self._build_general_tab(), "Behaviour")
        tabs.addTab(self._build_privacy_tab(), "Privacy")
        lay.addWidget(tabs)
        buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
        buttons.accepted.connect(self._accept)
        buttons.rejected.connect(self.reject)
        lay.addWidget(buttons)

        self._refresh_list()

    # ------------------------------------------------------------------
    # profiles tab
    # ------------------------------------------------------------------
    def _build_profiles_tab(self) -> QtWidgets.QWidget:
        w = QtWidgets.QWidget()
        h = QtWidgets.QHBoxLayout(w)

        left = QtWidgets.QVBoxLayout()
        self.list = QtWidgets.QListWidget()
        self.list.currentRowChanged.connect(self._on_select)
        left.addWidget(self.list)
        row = QtWidgets.QHBoxLayout()
        add = QtWidgets.QToolButton()
        add.setText("Add")
        add.setPopupMode(QtWidgets.QToolButton.InstantPopup)
        menu = QtWidgets.QMenu(add)
        for p in PRESETS:
            menu.addAction(p.label, lambda pid=p.id: self._add(pid))
        add.setMenu(menu)
        row.addWidget(add)
        dup = QtWidgets.QPushButton("Duplicate")
        dup.clicked.connect(self._duplicate)
        row.addWidget(dup)
        rem = QtWidgets.QPushButton("Remove")
        rem.clicked.connect(self._remove)
        row.addWidget(rem)
        left.addLayout(row)
        self.use_btn = QtWidgets.QPushButton("Use this profile")
        self.use_btn.clicked.connect(self._make_active)
        left.addWidget(self.use_btn)
        h.addLayout(left, 1)

        form_w = QtWidgets.QWidget()
        form = QtWidgets.QFormLayout(form_w)
        self.f_name = QtWidgets.QLineEdit()
        self.f_kind = QtWidgets.QComboBox()
        self.f_kind.addItems(["anthropic", "openai", "openai_responses", "gemini"])
        self.f_kind.setToolTip("Wire protocol. 'openai' covers every OpenAI-compatible Chat Completions server (Ollama, "
                               "LM Studio, OpenRouter, ...); 'openai_responses' is OpenAI's Responses API, which "
                               "GPT-6.1 and later need for tool calls.")
        self.f_url = QtWidgets.QLineEdit()
        model_row = QtWidgets.QHBoxLayout()
        self.f_model = QtWidgets.QComboBox()
        self.f_model.setEditable(True)
        model_row.addWidget(self.f_model, 1)
        fetch = QtWidgets.QPushButton("Fetch")
        fetch.setToolTip("List the models this endpoint offers")
        fetch.clicked.connect(self._fetch_models)
        model_row.addWidget(fetch)
        self.f_key = QtWidgets.QLineEdit()
        self.f_key.setEchoMode(QtWidgets.QLineEdit.Password)
        from .. import keystore

        storage = keystore.status()
        self.f_key.setPlaceholderText("kept in the %s" % storage["label"] if storage["secure"]
                                      else "kept in the settings file (owner-only permissions)")
        self.f_key.setToolTip(storage["note"])
        self.f_key.textEdited.connect(self._on_key_edited)
        self.f_key_env = QtWidgets.QLineEdit()
        self.f_key_env.setPlaceholderText("e.g. ANTHROPIC_API_KEY - used when the key field is empty, "
                                          "read only after you allow the service")
        self.f_max = QtWidgets.QSpinBox()
        self.f_max.setRange(256, 1000000)
        self.f_max.setSingleStep(1024)
        self.f_window = QtWidgets.QSpinBox()
        self.f_window.setRange(0, 10000000)
        self.f_window.setSingleStep(8192)
        self.f_window.setSpecialValueText("Automatic")
        self.f_window.setToolTip(
            "The model's context window in tokens. Automatic uses the known size for the model name or the "
            "preset, else 128k, and learns the real limit when the provider reports it. A smaller value "
            "makes the copilot compact long conversations earlier, which keeps each request cheaper. For Ollama "
            "this is also the context size the server allocates (num_ctx; 32k when automatic).")
        self.f_stream = QtWidgets.QCheckBox("Stream responses")
        self.f_options = QtWidgets.QPlainTextEdit()
        self.f_options.setFont(QtGui.QFontDatabase.systemFont(QtGui.QFontDatabase.FixedFont))
        self.f_options.setToolTip(
            "Provider options as JSON.\n"
            "anthropic: effort, thinking, thinking_display, prompt_caching, fallbacks\n"
            "openai: max_tokens_param, reasoning_effort, auth, vision, stream_usage, extra_body\n"
            "openai_responses: reasoning_effort, reasoning_summary, store, auth, vision, tool_images, extra_body\n"
            "gemini: include_thoughts, thinking_level, thinking_budget, schema_mode\n"
            "all: vision, pdf (whether the model takes attached images and PDFs; default by model and provider)"
        )
        self.f_headers = QtWidgets.QLineEdit()
        self.f_headers.setPlaceholderText('extra HTTP headers as JSON, e.g. {"HTTP-Referer": "..."}')
        form.addRow("Name", self.f_name)
        form.addRow("Protocol", self.f_kind)
        form.addRow("Base URL", self.f_url)
        form.addRow("Model", model_row)
        form.addRow("API key", self.f_key)
        form.addRow("Key env var", self.f_key_env)
        form.addRow("Max output tokens", self.f_max)
        form.addRow("Context window", self.f_window)
        form.addRow("", self.f_stream)
        form.addRow("Options (JSON)", self.f_options)
        form.addRow("Extra headers", self.f_headers)
        test = QtWidgets.QPushButton("Test connection")
        test.clicked.connect(self._test)
        form.addRow("", test)
        self.f_note = QtWidgets.QLabel("")
        self.f_note.setWordWrap(True)
        form.addRow("", self.f_note)
        h.addWidget(form_w, 2)
        return w

    def _refresh_list(self, select: Optional[str] = None) -> None:
        self.list.blockSignals(True)
        self.list.clear()
        active = self.settings.active()
        row = 0
        for i, p in enumerate(self.settings.profiles):
            label = p.name + ("  (active)" if active is not None and p.id == active.id else "")
            self.list.addItem(label)
            if p.id == (select or (self._current.id if self._current else None)):
                row = i
        self.list.blockSignals(False)
        if self.settings.profiles:
            self.list.setCurrentRow(row)
            self._on_select(row)

    def _on_select(self, row: int) -> None:
        if not self._store_current():
            return
        if row < 0 or row >= len(self.settings.profiles):
            self._current = None
            return
        p = self.settings.profiles[row]
        self._current = p
        self._loading = True
        self.f_name.setText(p.name)
        self.f_kind.setCurrentText(p.kind)
        self.f_url.setText(p.base_url)
        self.f_model.clear()
        self.f_model.setEditText(p.model)
        self.f_key.setText(p.api_key)
        self.f_key_env.setText(p.api_key_env)
        self.f_max.setValue(int(p.max_tokens))
        self.f_window.setValue(int(p.context_window or 0))
        self.f_stream.setChecked(bool(p.stream))
        self.f_options.setPlainText(json.dumps(p.options, indent=1))
        self.f_headers.setText(json.dumps(p.extra_headers) if p.extra_headers else "")
        preset = PRESETS_BY_ID.get(p.preset)
        self.f_note.setText(preset.note if preset else "")
        self._key_edited = False
        self._loading = False

    def _on_key_edited(self, _text: str) -> None:
        self._key_edited = True

    def _store_current(self) -> bool:
        p = self._current
        if p is None or self._loading:
            return True
        try:
            options = json.loads(self.f_options.toPlainText() or "{}")
            headers = json.loads(self.f_headers.text() or "{}")
            if not isinstance(options, dict) or not isinstance(headers, dict):
                raise ValueError("must be JSON objects")
        except ValueError as exc:
            QtWidgets.QMessageBox.warning(self, "Invalid JSON", "Options / headers: %s" % exc)
            return False
        kind, url, key = self.f_kind.currentText(), self.f_url.text().strip(), self.f_key.text().strip()
        if key and key == p.api_key and not self._key_edited and not key_follows(p, kind, url):
            # The saved key was typed for another server: never send it to the new one.
            key = ""
            self.f_key.clear()
            QtWidgets.QMessageBox.information(
                self, "API key removed",
                "The base URL of '%s' now points to another server, so its saved API key was removed "
                "and will not be sent there. Enter the key for the new server." % p.name)
        p.name = self.f_name.text().strip() or p.name
        p.kind = kind
        p.base_url = url
        p.model = self.f_model.currentText().strip()
        p.api_key = key
        p.api_key_env = self.f_key_env.text().strip()
        p.max_tokens = int(self.f_max.value())
        p.context_window = int(self.f_window.value())
        p.stream = self.f_stream.isChecked()
        p.options = options
        p.extra_headers = headers
        self._key_edited = False  # the key in the field now belongs to the URL just stored
        return True

    def _add(self, preset_id: str) -> None:
        if not self._store_current():
            return
        p = Profile.from_preset(preset_id)
        self.settings.profiles.append(p)
        self._current = None
        self._refresh_list(select=p.id)

    def _duplicate(self) -> None:
        if self._current is None or not self._store_current():
            return
        p = copy.deepcopy(self._current)
        import uuid

        p.id = uuid.uuid4().hex[:8]
        p.name += " copy"
        self.settings.profiles.append(p)
        self._current = None
        self._refresh_list(select=p.id)

    def _remove(self) -> None:
        if self._current is None or len(self.settings.profiles) <= 1:
            return
        self.settings.profiles = [p for p in self.settings.profiles if p.id != self._current.id]
        if self.settings.active_profile == self._current.id:
            self.settings.active_profile = self.settings.profiles[0].id
        self._current = None
        self._refresh_list()

    def _make_active(self) -> None:
        if self._current is None or not self._store_current():
            return
        self.settings.active_profile = self._current.id
        self._refresh_list(select=self._current.id)

    def _provider_for_test(self):
        from ..llm import create_provider
        from .consent_dialog import declined_text, ensure_consent

        if not self._store_current() or self._current is None:
            return None
        if not ensure_consent(self, self._current):  # even listing models sends the key to the service
            self.f_note.setText(declined_text(self._current))
            return None
        self._refresh_privacy()
        cfg = self._current.to_provider_config()
        cfg.timeout, cfg.max_retries = 30.0, 0
        return create_provider(cfg)

    def _fetch_models(self) -> None:
        provider = self._provider_for_test()
        if provider is None:
            return
        QtWidgets.QApplication.setOverrideCursor(QtCore.Qt.WaitCursor)
        try:
            models = provider.list_models()
        except Exception as exc:
            QtWidgets.QApplication.restoreOverrideCursor()
            QtWidgets.QMessageBox.warning(self, "Fetch models", "Could not list models:\n%s" % exc)
            return
        QtWidgets.QApplication.restoreOverrideCursor()
        current = self.f_model.currentText()
        self.f_model.clear()
        self.f_model.addItems(models)
        self.f_model.setEditText(current)
        self.f_note.setText("%d models available - pick one from the list." % len(models))

    def _test(self) -> None:
        from ..llm.types import ChatRequest, Message

        provider = self._provider_for_test()
        if provider is None:
            return
        QtWidgets.QApplication.setOverrideCursor(QtCore.Qt.WaitCursor)
        try:
            resp = provider.generate(ChatRequest("", [Message.user("Reply with the single word OK.")], [], 1024))
            text = resp.message.text.strip() or "(no text, stop reason %s)" % resp.raw_stop_reason
            ok = True
        except Exception as exc:
            text, ok = str(exc), False
        QtWidgets.QApplication.restoreOverrideCursor()
        if ok:
            QtWidgets.QMessageBox.information(self, "Test connection", "Model %s replied:\n%s" % (resp.model or "", text[:500]))
        else:
            QtWidgets.QMessageBox.warning(self, "Test connection", "Request failed:\n%s" % text)

    # ------------------------------------------------------------------
    # general tab
    # ------------------------------------------------------------------
    def _build_general_tab(self) -> QtWidgets.QWidget:
        from ..tools import build_registry

        s = self.settings
        w = QtWidgets.QWidget()
        form = QtWidgets.QFormLayout(w)
        self.g_auto = QtWidgets.QCheckBox("Run Python code from the copilot without asking")
        self.g_auto.setChecked(s.auto_approve_python)
        self.g_context = QtWidgets.QCheckBox("Send a summary of the document and selection with each message")
        self.g_context.setChecked(s.include_context)
        self.g_thinking = QtWidgets.QCheckBox("Show model reasoning when the provider streams it")
        self.g_thinking.setChecked(s.show_thinking)
        self.g_open = QtWidgets.QCheckBox("Open the copilot panel when FreeCAD starts")
        self.g_open.setChecked(s.open_panel_on_start)
        self.g_steps = QtWidgets.QSpinBox()
        self.g_steps.setRange(1, 500)
        self.g_steps.setValue(int(s.max_steps))
        self.g_compact = QtWidgets.QCheckBox("Compact long conversations to stay within the model's context window")
        self.g_compact.setToolTip("Older screenshots, document snapshots and tool results are trimmed, then older "
                                  "turns summarized, for the model only. The transcript keeps everything.")
        self.g_compact.setChecked(bool(s.context_management))
        self.g_keep = QtWidgets.QSpinBox()
        self.g_keep.setRange(1, 50)
        self.g_keep.setValue(max(1, int(s.keep_recent_turns)))
        self.g_keep.setToolTip("Recent requests and their replies that are never trimmed or summarized")
        self.g_threshold = QtWidgets.QSpinBox()
        self.g_threshold.setRange(20, 95)
        self.g_threshold.setSuffix(" %")
        threshold = float(s.compact_threshold or 0.7)
        self.g_threshold.setValue(int(round(threshold if threshold > 1 else threshold * 100)))
        self.g_threshold.setToolTip("Compact when a request would use this share of the model's context window")
        self.g_summary = QtWidgets.QComboBox()
        self.g_summary.addItem("The model in use", "")
        for p in s.profiles:
            self.g_summary.addItem("%s - %s" % (p.name, p.model), p.id)
            if s.summary_profile in (p.id, p.name):
                self.g_summary.setCurrentIndex(self.g_summary.count() - 1)
        self.g_summary.setToolTip("Model that writes summaries of older turns; a cheaper one works well")
        self.g_instr = QtWidgets.QPlainTextEdit(s.custom_instructions)
        self.g_instr.setPlaceholderText("Extra instructions added to the system prompt, e.g. house rules: "
                                        "'Always use PartDesign. Default wall thickness 2 mm. Inch units for display.'")
        # cost control (docs/cost.md); the token budgets are in the settings file
        self.g_budget_turn = QtWidgets.QDoubleSpinBox()
        self.g_budget_turn.setRange(0, 100000)
        self.g_budget_turn.setDecimals(2)
        self.g_budget_turn.setSingleStep(0.05)
        self.g_budget_turn.setPrefix("$ ")
        self.g_budget_turn.setSpecialValueText("no limit")
        self.g_budget_turn.setValue(float(s.budget_turn_usd or 0))
        self.g_budget_day = QtWidgets.QDoubleSpinBox()
        self.g_budget_day.setRange(0, 100000)
        self.g_budget_day.setDecimals(2)
        self.g_budget_day.setPrefix("$ ")
        self.g_budget_day.setSpecialValueText("no limit")
        self.g_budget_day.setValue(float(s.budget_day_usd or 0))
        self.g_budget_day.setToolTip("Estimated cost of all requests today; warns at 80% and pauses at the limit")
        self.g_loop_guard = QtWidgets.QCheckBox("Stop the copilot when it goes round in circles")
        self.g_loop_guard.setToolTip("The same call again and again, repeated failures, or many steps without a change")
        self.g_loop_guard.setChecked(bool(s.loop_guard))
        self.g_lean = QtWidgets.QCheckBox("Lean tool set: drawing, assembly and cutting-file tools only on request")
        self.g_lean.setToolTip("Smaller requests. Always on for a model with a small context window, such as a "
                               "local one.")
        self.g_lean.setChecked(s.tool_set == "lean")
        self.g_tools = QtWidgets.QListWidget()
        for t in build_registry():
            item = QtWidgets.QListWidgetItem(t.name)
            item.setToolTip(t.description)
            item.setFlags(item.flags() | QtCore.Qt.ItemIsUserCheckable)
            item.setCheckState(QtCore.Qt.Unchecked if t.name in s.disabled_tools else QtCore.Qt.Checked)
            self.g_tools.addItem(item)
        form.addRow(self.g_auto)
        form.addRow(self.g_context)
        form.addRow(self.g_thinking)
        form.addRow(self.g_open)
        form.addRow("Max model calls per request", self.g_steps)
        form.addRow(self.g_compact)
        form.addRow("Recent turns kept verbatim", self.g_keep)
        form.addRow("Compact at", self.g_threshold)
        form.addRow("Summarize with", self.g_summary)
        form.addRow("Custom instructions", self.g_instr)
        form.addRow("Budget per request", self.g_budget_turn)
        form.addRow("Budget per day", self.g_budget_day)
        form.addRow(self.g_loop_guard)
        form.addRow(self.g_lean)
        form.addRow("Enabled tools", self.g_tools)
        return w

    # ------------------------------------------------------------------
    # privacy tab: allowed model services, where keys are kept
    # ------------------------------------------------------------------
    def _build_privacy_tab(self) -> QtWidgets.QWidget:
        from .. import keystore

        w = QtWidgets.QWidget()
        lay = QtWidgets.QVBoxLayout(w)
        intro = QtWidgets.QLabel(
            "CAD Copilot asks before it sends anything to a model service outside this computer, and names "
            "what the service receives. Local servers (localhost) are not asked about. Withdraw a permission "
            "to be asked again before the next request.")
        intro.setWordWrap(True)
        lay.addWidget(intro)
        self.p_list = QtWidgets.QListWidget()
        lay.addWidget(self.p_list, 1)
        row = QtWidgets.QHBoxLayout()
        row.addStretch(1)
        self.p_revoke = QtWidgets.QPushButton("Withdraw permission")
        self.p_revoke.clicked.connect(self._revoke)
        row.addWidget(self.p_revoke)
        lay.addLayout(row)
        storage = keystore.status()
        keys = QtWidgets.QLabel("<b>API keys:</b> %s" % storage["note"])
        keys.setWordWrap(True)
        lay.addWidget(keys)
        problems = getattr(self.settings, "key_notes", None) or []
        if problems:
            warn = QtWidgets.QLabel("Problems: " + "; ".join(problems))
            warn.setWordWrap(True)
            lay.addWidget(warn)
        self._refresh_privacy()
        return w

    def _refresh_privacy(self) -> None:
        from ..llm import consent

        if not hasattr(self, "p_list"):
            return
        self.p_list.clear()
        for e in consent.store().entries():
            label = "%s  -  %s%s" % (e["label"] or e["host"], e["service"],
                                     "" if e["current"] else "  (asks again: what is sent changed)")
            item = QtWidgets.QListWidgetItem(label)
            item.setData(QtCore.Qt.UserRole, e["service"])
            self.p_list.addItem(item)
        if not self.p_list.count():
            item = QtWidgets.QListWidgetItem("No model service outside this computer is allowed yet.")
            item.setFlags(QtCore.Qt.NoItemFlags)
            self.p_list.addItem(item)
        self.p_revoke.setEnabled(bool(self.p_list.item(0).data(QtCore.Qt.UserRole)))

    def _revoke(self) -> None:
        from ..llm import consent

        item = self.p_list.currentItem()
        service = item.data(QtCore.Qt.UserRole) if item is not None else None
        if service:
            consent.store().revoke(service)
            self._refresh_privacy()

    # ------------------------------------------------------------------
    def _accept(self) -> None:
        if not self._store_current():
            return
        s = self.settings
        s.auto_approve_python = self.g_auto.isChecked()
        s.include_context = self.g_context.isChecked()
        s.show_thinking = self.g_thinking.isChecked()
        s.open_panel_on_start = self.g_open.isChecked()
        s.max_steps = int(self.g_steps.value())
        s.context_management = self.g_compact.isChecked()
        s.keep_recent_turns = int(self.g_keep.value())
        s.compact_threshold = self.g_threshold.value() / 100.0
        s.summary_profile = self.g_summary.currentData() or ""
        s.custom_instructions = self.g_instr.toPlainText()
        s.budget_turn_usd = float(self.g_budget_turn.value())
        s.budget_day_usd = float(self.g_budget_day.value())
        s.loop_guard = self.g_loop_guard.isChecked()
        s.tool_set = "lean" if self.g_lean.isChecked() else "full"
        s.disabled_tools = [
            self.g_tools.item(i).text()
            for i in range(self.g_tools.count())
            if self.g_tools.item(i).checkState() != QtCore.Qt.Checked
        ]
        self.accept()

    def result_settings(self) -> Settings:
        return self.settings
