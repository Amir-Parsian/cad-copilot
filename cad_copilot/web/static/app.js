/* CAD Copilot: projects, CAD files, chat with the copilot, the 3D view and model downloads.
 * The same page is the desktop app's interface (info.desktop) and the web app. */
"use strict";

(() => {
  const $ = (sel) => document.querySelector(sel);

  function h(tag, attrs, ...children) {
    const node = document.createElement(tag);
    for (const [k, v] of Object.entries(attrs || {})) {
      if (v === undefined || v === null || v === false) continue;
      if (k === "class") node.className = v;
      else if (k === "text") node.textContent = v;
      else if (k.startsWith("on")) node.addEventListener(k.slice(2), v);
      else node.setAttribute(k, v === true ? "" : v);
    }
    for (const c of children) if (c !== null && c !== undefined) node.append(c);
    return node;
  }

  const state = {
    info: { formats: [], upload_extensions: [], max_upload_bytes: 0, desktop: false },
    engine: { lost: false, quitting: false, timer: 0 },
    profiles: { default: "", profiles: [] },
    projects: [],
    project: null,
    busy: false,
    es: null,
    entries: [],
    dirty: new Set(),
    uploads: [],
    usageText: "",
    viewer: null,
    mesh: { pid: null, etag: null, loading: false, again: null, timer: 0 },
  };

  const els = {
    projectList: $("#project-list"),
    empty: $("#empty"),
    project: $("#project"),
    name: $("#p-name"),
    desc: $("#p-desc"),
    profile: $("#profile"),
    downloadBtn: $("#download-btn"),
    downloadMore: $("#download-more"),
    downloadMenu: $("#download-menu"),
    projectMore: $("#project-more"),
    projectMenu: $("#project-menu"),
    transcript: $("#transcript"),
    status: $("#status"),
    composer: $("#composer"),
    input: $("#input"),
    send: $("#send"),
    stop: $("#stop"),
    undo: $("#undo"),
    fileInput: $("#file-input"),
    fileList: $("#file-list"),
    dropzone: $("#dropzone"),
    dialog: $("#project-dialog"),
    preview: $("#preview-dialog"),
    form: $("#project-form"),
    toasts: $("#toasts"),
    workspace: $(".workspace"),
    viewerPane: $("#viewer-pane"),
    viewer: $("#viewer"),
    viewerExpand: $("#viewer-expand"),
    viewerCollapse: $("#viewer-collapse"),
    filesPane: $("#files-pane"),
    filesExpand: $("#files-expand"),
    filesCollapse: $("#files-collapse"),
    filesCount: $("#files-count"),
    edgesBtn: $("#edges-btn"),
    objectsBtn: $("#objects-btn"),
    objectsMenu: $("#objects-menu"),
    selection: $("#selection"),
    selectionChips: $("#selection-chips"),
    selectionClear: $("#selection-clear"),
    setupBanner: $("#setup-banner"),
    quit: $("#quit-app"),
    overlay: $("#overlay"),
  };

  // ------------------------------------------------------------------
  // server calls
  // ------------------------------------------------------------------
  async function api(method, url, body) {
    const opts = { method, headers: {} };
    if (method !== "GET") opts.headers["X-CAD-Copilot"] = "1";
    if (body !== undefined) {
      opts.headers["Content-Type"] = "application/json";
      opts.body = JSON.stringify(body);
    }
    const res = await fetch(url, opts);
    let data = null;
    if ((res.headers.get("Content-Type") || "").includes("json")) data = await res.json();
    if (!res.ok) throw new Error((data && data.error) || `${res.status} ${res.statusText}`);
    return data;
  }

  const projectUrl = (pid, rest = "") => `/api/projects/${pid}${rest}`;
  const encodePath = (p) => p.split("/").map(encodeURIComponent).join("/");

  function uploadRequest(pid, file, onProgress) {
    return new Promise((resolve, reject) => {
      const xhr = new XMLHttpRequest();
      xhr.open("POST", projectUrl(pid, `/files?name=${encodeURIComponent(file.name)}&import=1`));
      xhr.setRequestHeader("X-CAD-Copilot", "1");
      xhr.setRequestHeader("Content-Type", "application/octet-stream");
      xhr.upload.onprogress = (e) => { if (e.lengthComputable) onProgress(e.loaded / e.total); };
      xhr.onload = () => {
        let data = null;
        try { data = JSON.parse(xhr.responseText); } catch (_) { /* not JSON */ }
        if (xhr.status >= 200 && xhr.status < 300) resolve(data);
        else reject(new Error((data && data.error) || `upload failed (${xhr.status})`));
      };
      xhr.onerror = () => reject(new Error("the connection to the server failed"));
      xhr.send(file);
    });
  }

  // ------------------------------------------------------------------
  // small helpers
  // ------------------------------------------------------------------
  function toast(text, kind = "info", ms = 5000) {
    const t = h("div", { class: `toast ${kind}`, role: kind === "error" ? "alert" : "status", text });
    els.toasts.append(t);
    setTimeout(() => t.remove(), ms);
  }

  function fmtSize(n) {
    if (n < 1024) return `${n} B`;
    if (n < 1024 * 1024) return `${(n / 1024).toFixed(n < 10240 ? 1 : 0)} KB`;
    return `${(n / 1024 / 1024).toFixed(1)} MB`;
  }

  const k = (n) => (n >= 1000 ? `${(n / 1000).toFixed(1)}k` : String(n));

  function escapeHtml(s) {
    return String(s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  }

  function clip(text, limit) {
    return text.length <= limit ? text : `${text.slice(0, limit)}\n… (${text.length - limit} more characters)`;
  }

  function prettyJson(value, pad = "") {
    const inner = pad + " ";
    const nonEmpty = (v) => v && typeof v === "object" && (Array.isArray(v) ? v.length : Object.keys(v).length);
    if (value && typeof value === "object" && !Array.isArray(value) && Object.keys(value).length) {
      const rows = Object.entries(value).map(([key, v]) => `${inner}${JSON.stringify(key)}: ${prettyJson(v, inner)}`);
      return `{\n${rows.join(",\n")}\n${pad}}`;
    }
    if (Array.isArray(value) && value.some(nonEmpty)) {
      return `[\n${value.map((v) => inner + prettyJson(v, inner)).join(",\n")}\n${pad}]`;
    }
    return JSON.stringify(value);
  }

  function formatToolText(data, limit = 6000) {
    if (typeof data === "string") {
      try { data = JSON.parse(data); } catch (_) { return clip(data, limit); }
    }
    return clip(prettyJson(data), limit);
  }

  function summarizeArgs(name, args) {
    if (name === "run_python") return args.description || ((args.code || "").trim().split("\n")[0] || "").slice(0, 80);
    const parts = [];
    for (const [key, v] of Object.entries(args || {})) {
      if (["string", "number", "boolean"].includes(typeof v)) parts.push(`${key}=${v}`);
      else if (Array.isArray(v) && v.length <= 3 && v.every((x) => ["number", "string"].includes(typeof x))
        && v.join(", ").length <= 40) parts.push(`${key}=[${v.join(", ")}]`);
      else if (Array.isArray(v)) parts.push(`${key}=[${v.length}]`);
    }
    const text = parts.join(", ");
    return text.length <= 90 ? text : `${text.slice(0, 87)}...`;
  }

  // Markdown subset: code blocks, headings, lists, tables, bold, italics, inline code, links.
  function inlineMd(text) {
    const codes = [];
    let s = escapeHtml(text).replace(/`([^`]+)`/g, (_, c) => { codes.push(c); return `\u0000${codes.length - 1}\u0000`; });
    s = s.replace(/\[([^\]]+)\]\((https?:\/\/[^)\s]+)\)/g, '<a href="$2" target="_blank" rel="noopener noreferrer">$1</a>');
    s = s.replace(/\*\*(.+?)\*\*/g, "<b>$1</b>");
    s = s.replace(/(^|[^*\w])\*(?!\s)(.+?)(?<!\s)\*(?![*\w])/g, "$1<i>$2</i>");
    return s.replace(/\u0000(\d+)\u0000/g, (_, i) => `<code>${codes[+i]}</code>`);
  }

  function markdown(md) {
    const out = [];
    const lines = md.replace(/\r\n/g, "\n").split("\n");
    let para = [];
    let list = null;
    const flush = () => { if (para.length) { out.push(`<p>${para.map(inlineMd).join("<br>")}</p>`); para = []; } };
    const closeList = () => { if (list) { out.push(`</${list}>`); list = null; } };
    const isRow = (l) => /^\s*\|.*\|\s*$/.test(l);
    const cells = (l) => l.trim().replace(/^\|/, "").replace(/\|$/, "").split("|").map((c) => inlineMd(c.trim()));
    for (let i = 0; i < lines.length; i++) {
      const line = lines[i];
      if (line.trim().startsWith("```")) {
        flush(); closeList();
        const code = [];
        for (i++; i < lines.length && !lines[i].trim().startsWith("```"); i++) code.push(lines[i]);
        out.push(`<pre><code>${escapeHtml(code.join("\n"))}</code></pre>`);
        continue;
      }
      if (!line.trim()) { flush(); closeList(); continue; }
      if (isRow(line) && i + 1 < lines.length && /^\s*\|?\s*:?-{2,}/.test(lines[i + 1])) {
        flush(); closeList();
        const head = cells(line);
        const rows = [];
        for (i += 2; i < lines.length && isRow(lines[i]); i++) rows.push(cells(lines[i]));
        i--;
        out.push(`<table><thead><tr>${head.map((c) => `<th>${c}</th>`).join("")}</tr></thead><tbody>${
          rows.map((r) => `<tr>${r.map((c) => `<td>${c}</td>`).join("")}</tr>`).join("")}</tbody></table>`);
        continue;
      }
      const m = line.match(/^(#{1,4})\s+(.*)$/);
      if (m) {
        flush(); closeList();
        const lv = Math.min(m[1].length + 2, 6);
        out.push(`<h${lv}>${inlineMd(m[2])}</h${lv}>`);
        continue;
      }
      const mb = line.match(/^\s*[-*+]\s+(.*)$/);
      const mn = line.match(/^\s*(\d+)[.)]\s+(.*)$/);
      if (mb || mn) {
        flush();
        const kind = mb ? "ul" : "ol";
        if (list !== kind) { closeList(); out.push(`<${kind}>`); list = kind; }
        out.push(`<li>${inlineMd(mb ? mb[1] : mn[2])}</li>`);
        continue;
      }
      closeList();
      para.push(line);
    }
    flush(); closeList();
    return out.join("\n");
  }

  // ------------------------------------------------------------------
  // transcript
  // ------------------------------------------------------------------
  const STATE_ICONS = { running: "◌", ok: "✔", error: "✘", declined: "⛔" };

  function nearBottom() {
    const t = els.transcript;
    return t.scrollHeight - t.scrollTop - t.clientHeight < 80;
  }

  function stickToBottom(fn) {
    const stick = nearBottom();
    fn();
    if (stick) els.transcript.scrollTop = els.transcript.scrollHeight;
  }

  function clearTranscript() {
    state.entries = [];
    state.dirty.clear();
    els.transcript.textContent = "";
  }

  function showHints() {
    const hasFiles = state.project && state.project.files.length > 0;
    const examples = hasFiles
      ? ["What is this part? Give me its overall size and volume.",
        "Add four M5 through holes, 8 mm from each corner of the top face.",
        "Fillet all vertical outside edges with 2 mm.",
        "Make the part 10 mm longer, keeping the holes where they are.",
        "Make an A3 drawing with front, top, right and iso views, dimensions and hole callouts, as PDF and SVG."]
      : ["Make a 60 × 40 × 20 mm enclosure with 2 mm walls, open at the top.",
        "Model a 30 mm cube with a 10 mm hole through the top.",
        "Create an L-bracket, 50 mm legs, 5 mm thick, with two 6 mm holes in each leg."];
    const list = h("ul");
    for (const ex of examples) {
      list.append(h("li", {}, h("a", { href: "#", class: "example", text: ex, onclick: (e) => {
        e.preventDefault();
        els.input.value = ex;
        els.input.focus();
      } })));
    }
    els.transcript.append(h("div", { class: "hint-card" },
      h("div", { text: hasFiles
        ? "Ask the copilot about your model or tell it what to change. For example:"
        : "Upload a CAD file on the right, or ask the copilot to build something. For example:" }),
      list));
  }

  function addEntry(entry) {
    const hint = els.transcript.querySelector(".hint-card");
    if (hint) hint.remove();
    state.entries.push(entry);
    entry.el = h("div");
    stickToBottom(() => {
      els.transcript.append(entry.el);
      renderEntry(entry);
    });
    return entry;
  }

  function removeEntry(entry) {
    state.entries = state.entries.filter((e) => e !== entry);
    entry.el.remove();
  }

  function markDirty(entry) {
    if (!state.dirty.size) requestAnimationFrame(flushDirty);
    state.dirty.add(entry);
  }

  function flushDirty() {
    const entries = [...state.dirty];
    state.dirty.clear();
    stickToBottom(() => entries.forEach(renderEntry));
  }

  function renderEntry(e) {
    const node = e.el;
    if (!node.isConnected) return;
    if (e.kind === "user") {
      node.className = "msg-user";
      node.textContent = e.text;
      if (e.selection && e.selection.length) {
        node.append(h("span", { class: "msg-selection", text: `Selected: ${describeSelection(e.selection)}` }));
      }
    } else if (e.kind === "assistant") {
      node.className = "msg-assistant";
      node.textContent = "";
      if (e.open && e.thinking && !e.text) node.append(h("div", { class: "thinking", text: e.thinking.slice(-1500) }));
      if (e.text) {
        const body = h("div");
        body.innerHTML = markdown(e.text); // markdown() escapes all text first
        node.append(body);
      }
    } else if (e.kind === "tool") {
      const open = node.querySelector("details") ? node.querySelector("details").open : false;
      node.className = "";
      node.textContent = "";
      const st = e.state || "running";
      const summary = h("summary", {},
        h("span", { class: `state-${st}`, text: STATE_ICONS[st] || "" }),
        h("span", { class: "name", text: e.name }),
        h("span", { class: "args", text: summarizeArgs(e.name, e.args || {}) }),
        e.duration >= 0.1 ? h("span", { text: `${e.duration.toFixed(1)}s` }) : null);
      const body = h("div", { class: "body" },
        h("div", { class: "label", text: "Arguments" }),
        h("pre", { text: formatToolText(e.args || {}, 4000) }),
        e.result ? h("div", { class: "label", text: "Result" }) : null,
        e.result ? h("pre", { text: formatToolText(e.result) }) : null);
      const details = h("details", { class: `tool ${st}` }, summary, body);
      details.open = open;
      node.append(details);
    } else if (e.kind === "approval") {
      node.className = `approval${e.state === "pending" ? "" : " done"}`;
      node.textContent = "";
      const verdict = { approved: "Approved.", denied: "Not run.", answered: "Answer sent…" }[e.state];
      const parts = [
        h("div", {}, h("b", { text: `The copilot wants to run Python on ${state.info.desktop ? "this computer" : "the server"}. ` }),
          document.createTextNode(e.description || "")),
        h("pre", { text: clip(e.code || "", 8000) }),
        verdict ? h("div", { class: "muted small", text: verdict }) : null,
        h("div", { class: "buttons" },
          h("button", { type: "button", class: "btn primary", text: "Run", onclick: () => approve(e, "run") }),
          h("button", { type: "button", class: "btn", text: "Always allow in this chat", onclick: () => approve(e, "always") }),
          h("button", { type: "button", class: "btn", text: "Don't run", onclick: () => approve(e, "deny") })),
      ];
      node.append(...parts.filter(Boolean));
    } else if (e.kind === "notice") {
      node.className = `notice${e.error ? " error" : ""}`;
      node.textContent = e.error ? `Error: ${e.text}` : e.text;
    }
  }

  function currentAssistant() {
    const last = state.entries[state.entries.length - 1];
    if (last && last.kind === "assistant" && last.open) return last;
    return addEntry({ kind: "assistant", text: "", thinking: "", open: true });
  }

  function closeAssistant() {
    const last = state.entries[state.entries.length - 1];
    if (last && last.kind === "assistant" && last.open) {
      last.open = false;
      if (!last.text.trim()) removeEntry(last);
      else markDirty(last);
    }
  }

  function setStatus(text) {
    els.status.textContent = text || "";
  }

  // ------------------------------------------------------------------
  // turns
  // ------------------------------------------------------------------
  function setBusy(busy) {
    state.busy = busy;
    els.send.disabled = busy;
    els.stop.disabled = !busy;
    els.undo.disabled = busy;
    if (state.project) {
      const p = state.projects.find((x) => x.id === state.project.id);
      if (p && p.busy !== busy) { p.busy = busy; renderProjects(); }
    }
  }

  function closeStream() {
    if (state.es) { state.es.close(); state.es = null; }
  }

  function listen(pid, turnId) {
    closeStream();
    setBusy(true);
    setStatus("Thinking…");
    const es = new EventSource(`${projectUrl(pid, "/events")}?turn=${encodeURIComponent(turnId)}&since=0`);
    state.es = es;
    es.onmessage = (msg) => {
      if (state.es !== es) return;
      let ev;
      try { ev = JSON.parse(msg.data); } catch (_) { return; }
      handleEvent(ev);
    };
    es.onerror = () => {
      // EventSource reconnects by itself (resuming after the last event); it gives up when the
      // turn no longer exists, e.g. after a server restart.
      if (state.es === es && es.readyState === EventSource.CLOSED) {
        state.es = null;
        openProject(pid);
      }
    };
  }

  function handleEvent(ev) {
    switch (ev.kind) {
      case "user":
        addEntry({ kind: "user", text: ev.text, selection: ev.selection });
        break;
      case "status":
        setStatus(ev.state === "compacting" ? "Compacting the conversation…" : `Thinking… (step ${ev.step})`);
        break;
      case "compacted":
        closeAssistant();
        addEntry({ kind: "notice", error: !ev.changed && !!ev.error, text: describeCompaction(ev) });
        break;
      case "text": {
        const a = currentAssistant();
        a.text += ev.text;
        markDirty(a);
        break;
      }
      case "thinking": {
        const a = currentAssistant();
        a.thinking += ev.text;
        markDirty(a);
        break;
      }
      case "tool_call_start":
        setStatus(`Preparing ${ev.name || "a tool call"}…`);
        break;
      case "tool_start":
        closeAssistant();
        addEntry({ kind: "tool", id: ev.id, name: ev.name, args: ev.args, state: "running", result: "" });
        setStatus(`Running ${ev.name}…`);
        break;
      case "tool_end": {
        let t = state.entries.find((e) => e.kind === "tool" && e.id === ev.id);
        if (!t) t = addEntry({ kind: "tool", id: ev.id, name: ev.name, args: {} });
        Object.assign(t, { state: ev.state, result: ev.result, duration: ev.duration });
        markDirty(t);
        if (ev.state === "ok") afterTool(ev.name, t.args || {});
        break;
      }
      case "assistant_message": {
        const last = state.entries[state.entries.length - 1];
        const open = last && last.kind === "assistant" && last.open;
        if (ev.text && !(open && last.text)) { // providers that do not stream deliver the text only here
          if (open) { last.text = ev.text; markDirty(last); } else addEntry({ kind: "assistant", text: ev.text, thinking: "" });
        }
        closeAssistant();
        break;
      }
      case "approval_request":
        closeAssistant();
        addEntry({ kind: "approval", id: ev.id, description: ev.description, code: ev.code, state: "pending" });
        setStatus("Waiting for your approval…");
        break;
      case "approval_result": {
        const a = state.entries.find((e) => e.kind === "approval" && e.id === ev.id);
        if (a) { a.state = ev.approved ? "approved" : "denied"; markDirty(a); }
        break;
      }
      case "retry": {
        const last = state.entries[state.entries.length - 1];
        if (last && last.kind === "assistant" && last.open) removeEntry(last);
        addEntry({ kind: "notice", text: `Provider error, retrying (${ev.message})` });
        break;
      }
      case "usage":
        state.usageText = `Tokens: ${k(ev.input)} in (${k(ev.cached)} cached) / ${k(ev.output)} out`;
        break;
      case "error":
        closeAssistant();
        addEntry({ kind: "notice", error: true, text: ev.message });
        break;
      case "turn_end":
        closeAssistant();
        if (ev.status === "cancelled") addEntry({ kind: "notice", text: "Stopped." });
        break;
      case "done":
        closeStream();
        setBusy(false);
        setStatus(state.usageText);
        if (ev.files) renderFiles(ev.files);
        loadProjects();
        refreshMesh("turn");
        break;
      default:
        break;
    }
  }

  function describeCompaction(ev) {
    if (!ev.changed) {
      return ev.error ? `Could not compact the conversation (${ev.error}).` : "Nothing to compact yet.";
    }
    let text = `Compacted the conversation for the model (about ${k(ev.before)} to ${k(ev.after)} tokens); ` +
      "the full history stays here.";
    if (ev.summarized_turns) text += ` Summarized ${ev.summarized_turns} earlier turn(s).`;
    if (ev.error) text += ` The summary failed (${ev.error}), so only old screenshots, snapshots and tool results were trimmed.`;
    return text;
  }

  async function send(e) {
    if (e) e.preventDefault();
    const text = els.input.value.trim();
    if (!text || state.busy || !state.project) return;
    const pid = state.project.id;
    const body = { message: text };
    if (state.viewer) {
      const picked = state.viewer.selection();
      if (picked.length) body.selection = picked.map(({ object, elements }) => ({ object, elements }));
      const camera = state.viewer.cameraState();
      if (camera) body.camera = camera;
    }
    setBusy(true);
    try {
      const { turn } = await api("POST", projectUrl(pid, "/chat"), body);
      els.input.value = "";
      listen(pid, turn);
    } catch (err) {
      setBusy(false);
      addEntry({ kind: "notice", error: true, text: err.message });
    }
  }

  async function stop() {
    if (!state.project) return;
    setStatus("Stopping…");
    try { await api("POST", projectUrl(state.project.id, "/stop")); } catch (err) { toast(err.message, "error"); }
  }

  async function undoTurn() {
    if (!state.project || state.busy) return;
    try {
      const { undone } = await api("POST", projectUrl(state.project.id, "/undo"));
      addEntry({ kind: "notice", text: undone ? `Undid ${undone} change(s) from the last turn.` : "Nothing to undo." });
      if (undone) refreshMesh("undo");
    } catch (err) {
      toast(err.message, "error");
    }
  }

  async function approve(entry, decision) {
    if (entry.state !== "pending") return;
    entry.state = "answered";
    markDirty(entry);
    try {
      await api("POST", projectUrl(state.project.id, "/approve"), { id: entry.id, decision });
    } catch (err) {
      entry.state = "pending";
      markDirty(entry);
      toast(err.message, "error");
    }
  }

  // ------------------------------------------------------------------
  // files
  // ------------------------------------------------------------------
  const extOf = (name) => { const i = name.lastIndexOf("."); return i > 0 ? name.slice(i).toLowerCase() : ""; };

  function renderFiles(files) {
    if (!state.project) return;
    if (files) state.project.files = files;
    const pid = state.project.id;
    const list = els.fileList;
    list.textContent = "";
    for (const up of state.uploads.filter((u) => u.pid === pid)) {
      up.bar = h("progress", { max: "1", value: String(up.progress || 0) });
      list.append(h("li", { class: "file" },
        h("span", { class: "badge", text: extOf(up.name).slice(1) || "?" }),
        h("div", {}, h("div", { class: "fname", text: up.name, title: up.name }), up.bar),
        h("span")));
    }
    const count = state.project.files.length;
    els.filesCount.textContent = count ? ` (${count})` : "";
    if (!count && !list.children.length) {
      list.append(h("li", { class: "files-empty muted small", text: "No files yet." }));
    }
    for (const f of state.project.files) {
      const meta = [fmtSize(f.size), f.source === "upload" ? "uploaded" : "made by copilot"];
      if (f.imported) meta.push("in model");
      const href = projectUrl(pid, `/files/${encodePath(f.name)}`);
      const canImport = !f.imported && !["other", "drawing"].includes(f.kind);  // PDF sheets are not model files
      list.append(h("li", { class: "file" },
        h("span", { class: `badge ${f.kind}`, text: extOf(f.name).slice(1) || "?" }),
        h("div", {}, h("div", { class: "fname", text: f.name, title: f.name }),
          h("div", { class: "meta", text: meta.join(" · ") })),
        h("div", { class: "actions" },
          extOf(f.name) === ".svg"
            ? h("button", { type: "button", class: "icon-btn", title: "Preview", "aria-label": `Preview ${f.name}`,
              text: "👁", onclick: () => previewFile(f, href) })
            : null,
          h("a", { class: "icon-btn", href, download: f.name.split("/").pop(), title: `Download ${f.name}`,
            "aria-label": `Download ${f.name}`, text: "⤓" }),
          canImport
            ? h("button", { type: "button", class: "icon-btn", title: "Add to the model", "aria-label": `Add ${f.name} to the model`,
              text: "＋", onclick: () => importFile(f.name) })
            : null,
          h("button", { type: "button", class: "icon-btn", title: "Delete file", "aria-label": `Delete ${f.name}`,
            text: "✕", onclick: () => deleteFile(f.name) }))));
    }
  }

  // SVG drawings open in a dialog; the image is loaded through <img>, so it cannot run scripts.
  function previewFile(f, href) {
    $("#preview-title").textContent = f.name;
    const img = $("#preview-img");
    img.alt = `Drawing ${f.name}`;
    img.src = `${href}?v=${Math.round(f.modified * 1000)}`;
    const dl = $("#preview-download");
    dl.href = href;
    dl.setAttribute("download", f.name.split("/").pop());
    els.preview.showModal();
  }

  async function uploadFiles(fileList) {
    if (!state.project) return;
    const pid = state.project.id;
    const allowed = state.info.upload_extensions || [];
    let added = false;
    for (const file of fileList) {
      if (allowed.length && !allowed.includes(extOf(file.name))) {
        toast(`${file.name}: unsupported file type. Use ${allowed.join(", ")}.`, "error", 8000);
        continue;
      }
      if (state.info.max_upload_bytes && file.size > state.info.max_upload_bytes) {
        toast(`${file.name} is larger than the ${fmtSize(state.info.max_upload_bytes)} upload limit.`, "error", 8000);
        continue;
      }
      const up = { pid, name: file.name, progress: 0 };
      state.uploads.push(up);
      renderFiles();
      try {
        const res = await uploadRequest(pid, file, (p) => {
          up.progress = p;
          if (up.bar) up.bar.value = p;
        });
        added = true;
        if (state.project && state.project.id === pid) state.project.files = res.files;
        if (res.import_error) {
          toast(`${res.file} was uploaded but could not be added to the model: ${res.import_error}`, "error", 10000);
        } else if (res.imported) {
          if (state.project && state.project.id === pid) refreshMesh("upload");
          const n = res.imported.count;
          toast(`Added ${res.file} to the model (${n} object${n === 1 ? "" : "s"}).`, "ok");
        } else {
          toast(`Uploaded ${res.file}.`, "ok");
        }
      } catch (err) {
        toast(`${file.name}: ${err.message}`, "error", 8000);
      } finally {
        state.uploads = state.uploads.filter((u) => u !== up);
        if (state.project && state.project.id === pid) renderFiles();
      }
    }
    if (added) refreshMeta(pid);
  }

  async function importFile(name) {
    const pid = state.project.id;
    try {
      const res = await api("POST", projectUrl(pid, `/import?name=${encodeURIComponent(name)}`));
      if (res.import_error) toast(`Could not add ${name} to the model: ${res.import_error}`, "error", 10000);
      else {
        toast(`Added ${name} to the model (${res.imported.count} object${res.imported.count === 1 ? "" : "s"}).`, "ok");
        refreshMesh("upload");
      }
      renderFiles(res.files);
      refreshMeta(pid);
    } catch (err) {
      toast(err.message, "error");
    }
  }

  async function deleteFile(name) {
    if (!confirm(`Delete ${name} from the project files? Geometry already added to the model stays in it.`)) return;
    try {
      const { files } = await api("DELETE", projectUrl(state.project.id, `/files/${encodePath(name)}`));
      renderFiles(files);
    } catch (err) {
      toast(err.message, "error");
    }
  }

  // Refresh what uploads can change (default download format) without touching the transcript.
  async function refreshMeta(pid) {
    try {
      const p = await api("GET", projectUrl(pid));
      if (!state.project || state.project.id !== pid) return;
      Object.assign(state.project, { files: p.files, primary_file: p.primary_file, default_format: p.default_format });
      renderFiles();
      renderDownload();
      if (!state.entries.length) { clearTranscript(); showHints(); }
    } catch (_) { /* not important */ }
  }

  // ------------------------------------------------------------------
  // downloads
  // ------------------------------------------------------------------
  function formatInfo(id) {
    return state.info.formats.find((f) => f.id === id) || { id, label: id.toUpperCase(), ext: `.${id}` };
  }

  function renderDownload() {
    const def = formatInfo(state.project.default_format || "step");
    els.downloadBtn.textContent = `Download ${def.label}`;
    els.downloadBtn.title = `Download the current model as ${def.label} (${def.ext})`;
    els.downloadMenu.textContent = "";
    for (const f of state.info.formats) {
      els.downloadMenu.append(h("li", { role: "none" },
        h("button", { type: "button", role: "menuitem", onclick: () => { closeMenus(); downloadModel(f.id); } },
          h("span", { text: f.label }), h("span", { class: "hint", text: f.ext }))));
    }
  }

  function filenameFrom(header) {
    if (!header) return null;
    let m = header.match(/filename\*=UTF-8''([^;]+)/i);
    if (m) { try { return decodeURIComponent(m[1]); } catch (_) { /* fall through */ } }
    m = header.match(/filename="([^"]+)"/i);
    return m ? m[1] : null;
  }

  async function downloadModel(fmt) {
    if (!state.project) return;
    const pid = state.project.id;
    const label = formatInfo(fmt).label;
    els.downloadBtn.disabled = true;
    try {
      const res = await fetch(`${projectUrl(pid, "/model")}?format=${encodeURIComponent(fmt)}`);
      if (!res.ok) {
        let msg = `${res.status} ${res.statusText}`;
        try { msg = (await res.json()).error || msg; } catch (_) { /* keep status */ }
        throw new Error(msg);
      }
      const blob = await res.blob();
      const name = filenameFrom(res.headers.get("Content-Disposition")) || `model${formatInfo(fmt).ext}`;
      const omitted = res.headers.get("X-Omitted-Meshes");
      if (omitted) {
        let labels = [];
        try { labels = JSON.parse(decodeURIComponent(omitted)); } catch (_) { /* ignore */ }
        toast(`${label} files cannot hold meshes, so ${labels.join(", ") || "the meshes"} ${labels.length === 1 ? "is" : "are"} `
          + "not in the download. Download STL, OBJ or 3MF to include them, or ask the copilot to convert them to solids.",
        "info", 12000);
      }
      const url = URL.createObjectURL(blob);
      const a = h("a", { href: url, download: name });
      document.body.append(a);
      a.click();
      a.remove();
      setTimeout(() => URL.revokeObjectURL(url), 30000);
    } catch (err) {
      toast(`Could not download ${label}: ${err.message}`, "error", 8000);
    } finally {
      els.downloadBtn.disabled = false;
    }
  }

  // ------------------------------------------------------------------
  // projects
  // ------------------------------------------------------------------
  function renderProjects() {
    els.projectList.textContent = "";
    for (const p of state.projects) {
      const current = state.project && state.project.id === p.id;
      els.projectList.append(h("li", {},
        h("a", { href: `#/p/${p.id}`, "aria-current": current ? "page" : null, title: p.description || p.name },
          document.createTextNode(p.name),
          p.busy ? h("span", { class: "busy-dot", title: "The copilot is working", text: "●" }) : null)));
    }
  }

  async function loadProjects() {
    try {
      state.projects = (await api("GET", "/api/projects")).projects;
    } catch (err) {
      toast(err.message, "error");
    }
    renderProjects();
  }

  function renderHeader() {
    els.name.textContent = state.project.name;
    els.desc.textContent = state.project.description || "";
    els.desc.hidden = !state.project.description;
    document.title = `${state.project.name} · CAD Copilot`;
  }

  function renderProfiles() {
    els.profile.textContent = "";
    const def = state.profiles.profiles.find((p) => p.id === state.profiles.default);
    els.profile.append(h("option", { value: "", text: def ? `Default: ${def.name}` : "Default model" }));
    for (const p of state.profiles.profiles) {
      els.profile.append(h("option", { value: p.id, text: `${p.name} · ${p.model}${p.ready ? "" : " (no API key)"}` }));
    }
    els.profile.value = state.project.profile || "";
  }

  /** No model can be used yet (first start): point at Settings instead of failing on the first message. */
  function renderSetup() {
    const list = state.profiles.profiles;
    const used = state.project && list.find((p) => p.id === state.project.profile);
    const def = list.find((p) => p.id === state.profiles.default);
    const ready = used ? used.ready : (def ? def.ready : list.some((p) => p.ready));
    els.setupBanner.hidden = ready || !list.length;
  }

  async function loadProfiles() {
    try {
      state.profiles = await api("GET", "/api/profiles");
    } catch (err) {
      toast(err.message, "error");
    }
    if (state.project) renderProfiles();
    renderSetup();
  }

  function openSettings(tab) {
    if (window.CopilotSettings) window.CopilotSettings.open(tab);
  }

  function showEmpty() {
    closeStream();
    resetViewer();
    state.project = null;
    els.project.hidden = true;
    els.empty.hidden = false;
    document.title = "CAD Copilot";
    renderProjects();
    renderSetup();
  }

  async function openProject(pid) {
    closeStream();
    let p;
    try {
      p = await api("GET", projectUrl(pid));
    } catch (err) {
      toast(err.message, "error");
      if (location.hash) history.replaceState(null, "", location.pathname);
      if (state.projects.length && state.projects[0].id !== pid) openProject(state.projects[0].id);
      else showEmpty();
      return;
    }
    const switched = !state.project || state.project.id !== pid;
    state.project = p;
    if (switched) resetViewer(true);
    if (location.hash !== `#/p/${pid}`) history.replaceState(null, "", `#/p/${pid}`);
    els.empty.hidden = true;
    els.project.hidden = false;
    state.usageText = "";
    renderHeader();
    renderProfiles();
    renderSetup();
    renderDownload();
    renderFiles(p.files);
    clearTranscript();
    for (const e of p.transcript) {
      addEntry(e.kind === "error" ? { kind: "notice", error: true, text: e.text } : { ...e });
    }
    if (!p.transcript.length) showHints();
    els.transcript.scrollTop = els.transcript.scrollHeight;
    setStatus("");
    setBusy(false);
    renderProjects();
    if (p.turn) listen(pid, p.turn.id);
    refreshMesh(switched ? "open" : "reload");
    els.input.focus({ preventScroll: true });
  }

  function openDialog(mode) {
    const editing = mode === "edit";
    $("#project-dialog-title").textContent = editing ? "Edit project" : "New project";
    $("#pd-submit").textContent = editing ? "Save" : "Create project";
    $("#pd-files-label").hidden = editing;
    $("#pd-name").value = editing ? state.project.name : "";
    $("#pd-desc").value = editing ? state.project.description : "";
    $("#pd-files").value = "";
    $("#pd-files").accept = (state.info.upload_extensions || []).join(",");
    $("#pd-error").hidden = true;
    els.form.dataset.mode = mode;
    els.dialog.showModal();
    $("#pd-name").focus();
  }

  async function submitDialog(e) {
    e.preventDefault();
    const name = $("#pd-name").value.trim();
    const description = $("#pd-desc").value.trim();
    const err = $("#pd-error");
    if (!name) { err.textContent = "Give the project a name."; err.hidden = false; return; }
    const submit = $("#pd-submit");
    submit.disabled = true;
    try {
      if (els.form.dataset.mode === "edit") {
        const p = await api("PATCH", projectUrl(state.project.id), { name, description });
        Object.assign(state.project, { name: p.name, description: p.description });
        els.dialog.close();
        renderHeader();
        loadProjects();
      } else {
        const files = [...$("#pd-files").files];
        const p = await api("POST", "/api/projects", { name, description });
        els.dialog.close();
        await loadProjects();
        await openProject(p.id);
        if (files.length) await uploadFiles(files);
      }
    } catch (ex) {
      err.textContent = ex.message;
      err.hidden = false;
    } finally {
      submit.disabled = false;
    }
  }

  async function projectAction(action) {
    closeMenus();
    const p = state.project;
    if (!p) return;
    if (action === "edit") {
      openDialog("edit");
    } else if (action === "compact") {
      if (state.busy) return;
      setBusy(true);
      try {
        const { turn } = await api("POST", projectUrl(p.id, "/compact"));
        listen(p.id, turn);
        setStatus("Compacting the conversation…");
      } catch (err) {
        setBusy(false);
        toast(err.message, "error");
      }
    } else if (action === "reset") {
      if (!confirm("Start a new conversation? The model and its files stay as they are.")) return;
      try {
        await api("POST", projectUrl(p.id, "/reset"));
        clearTranscript();
        showHints();
        setStatus("");
        refreshMesh("reset");
      } catch (err) { toast(err.message, "error"); }
    } else if (action === "delete") {
      if (!confirm(`Delete the project "${p.name}" with its model, files and conversation? This cannot be undone.`)) return;
      try {
        await api("DELETE", projectUrl(p.id));
        toast(`Deleted ${p.name}.`, "ok");
        await loadProjects();
        if (state.projects.length) openProject(state.projects[0].id);
        else { history.replaceState(null, "", location.pathname); showEmpty(); }
      } catch (err) { toast(err.message, "error"); }
    }
  }

  // ------------------------------------------------------------------
  // menus, drag & drop, keyboard
  // ------------------------------------------------------------------
  function toggleMenu(button, menu) {
    const open = menu.hidden;
    closeMenus();
    if (open) {
      menu.hidden = false;
      button.setAttribute("aria-expanded", "true");
      const first = menu.querySelector("button");
      if (first) first.focus();
    }
  }

  function closeMenus() {
    let closed = false;
    for (const [b, m] of [[els.downloadMore, els.downloadMenu], [els.projectMore, els.projectMenu],
      [els.objectsBtn, els.objectsMenu]]) {
      if (!m.hidden) closed = true;
      m.hidden = true;
      b.setAttribute("aria-expanded", "false");
    }
    return closed;
  }

  // ------------------------------------------------------------------
  // 3D view
  // ------------------------------------------------------------------
  function createViewer() {
    if (!window.CopilotViewer) return;
    try {
      state.viewer = new window.CopilotViewer(els.viewer, { onSelectionChange: renderSelection });
    } catch (err) {
      els.viewer.append(h("div", { class: "viewer-message", text: `The 3D view could not start: ${err.message}` }));
    }
  }

  function resetViewer(loading = false) {
    const m = state.mesh;
    clearTimeout(m.timer);
    Object.assign(m, { pid: null, etag: null, again: null });
    if (!state.viewer) return;
    state.viewer.clear();
    renderSelection([]);
    if (loading) state.viewer.showMessage("Loading the model…", true);
  }

  /** Fetch the model's triangles when they changed (the server answers 304 otherwise). */
  async function refreshMesh(reason) {
    const v = state.viewer;
    const m = state.mesh;
    if (!v || !state.project) return;
    const pid = state.project.id;
    if (m.loading) { m.again = reason; return; }
    m.loading = true;
    try {
      const headers = {};
      if (m.etag && m.pid === pid) headers["If-None-Match"] = m.etag;
      const res = await fetch(projectUrl(pid, "/mesh"), { headers, cache: "no-store" });
      if (!state.project || state.project.id !== pid) return;
      if (res.status === 304) return;
      let data = null;
      if ((res.headers.get("Content-Type") || "").includes("json")) data = await res.json();
      if (!res.ok) throw new Error((data && data.error) || `${res.status} ${res.statusText}`);
      if (!state.project || state.project.id !== pid) return;
      const same = m.pid === pid;
      m.pid = pid;
      m.etag = res.headers.get("ETag");
      v.load(data, { highlightChanges: same && reason !== "open" && reason !== "reload" });
      renderObjectsMenu();
    } catch (err) {
      if (state.project && state.project.id === pid && !m.etag) v.showMessage(`The model could not be shown: ${err.message}`);
      else toast(`The 3D view could not be updated: ${err.message}`, "error");
    } finally {
      m.loading = false;
      if (m.again) { const again = m.again; m.again = null; refreshMesh(again); }
    }
  }

  // While the copilot works, show its changes as they happen (at most a few times a second).
  function afterTool(name, args) {
    const v = state.viewer;
    if (v && name === "set_view") v.setView(args.view || "fit", args.fit !== false);
    if (v && name === "capture_view" && args.keep_view && args.view && args.view !== "current") v.setView(args.view);
    clearTimeout(state.mesh.timer);
    state.mesh.timer = setTimeout(() => refreshMesh("live"), 300);
  }

  function describeSelection(items) {
    return items.map((s) => {
      const els_ = s.elements || [];
      const shown = els_.length > 6 ? `${els_.slice(0, 6).join(", ")} +${els_.length - 6}` : els_.join(", ");
      return `${s.label || s.object}${shown ? `: ${shown}` : ""}`;
    }).join("; ");
  }

  function renderSelection(items) {
    els.selectionChips.textContent = "";
    for (const s of items) {
      els.selectionChips.append(h("li", { class: "chip", title: `${s.label} (${s.object})` },
        h("span", { class: "ctext", text: describeSelection([s]) }),
        h("button", { type: "button", "aria-label": `Remove ${s.label} from the selection`, text: "✕",
          onclick: () => state.viewer.deselectObject(s.object) })));
    }
    els.selection.hidden = !items.length;
  }

  function renderObjectsMenu() {
    const menu = els.objectsMenu;
    menu.textContent = "";
    const list = state.viewer ? state.viewer.list() : [];
    if (!list.length) {
      menu.append(h("div", { class: "empty", text: "No objects to show." }));
      return;
    }
    for (const o of list) {
      const box = h("input", { type: "checkbox" });
      box.checked = o.visible;
      box.addEventListener("change", () => state.viewer.setVisible(o.name, box.checked));
      const swatch = h("span", { class: "swatch" });
      swatch.style.background = `rgb(${o.color.map((c) => Math.round(c * 255)).join(",")})`;
      menu.append(h("label", { title: o.name }, box, swatch, h("span", { class: "oname", text: o.label })));
    }
  }

  function setViewerCollapsed(collapsed) {
    els.workspace.classList.toggle("viewer-collapsed", collapsed);
    els.viewerPane.hidden = collapsed;
    els.viewerExpand.hidden = !collapsed;
    try { localStorage.setItem("cad-copilot.viewer-collapsed", collapsed ? "1" : ""); } catch (_) { /* private mode */ }
  }

  function setFilesCollapsed(collapsed, focus) {
    els.workspace.classList.toggle("files-collapsed", collapsed);
    els.filesPane.hidden = collapsed;
    els.filesExpand.hidden = !collapsed;
    els.filesCollapse.setAttribute("aria-expanded", String(!collapsed));
    els.filesExpand.setAttribute("aria-expanded", String(!collapsed));
    // keep keyboard focus on the control that replaced the one just clicked
    if (focus) (collapsed ? els.filesExpand : els.filesCollapse).focus();
    try { localStorage.setItem("cad-copilot.files-collapsed", collapsed ? "1" : ""); } catch (_) { /* private mode */ }
  }

  function wireViewer() {
    let collapsed = false;
    try { collapsed = localStorage.getItem("cad-copilot.viewer-collapsed") === "1"; } catch (_) { /* ignore */ }
    setViewerCollapsed(collapsed);
    els.viewerCollapse.addEventListener("click", () => setViewerCollapsed(true));
    els.viewerExpand.addEventListener("click", () => setViewerCollapsed(false));
    for (const b of document.querySelectorAll(".view-buttons [data-view]")) {
      b.addEventListener("click", () => { if (state.viewer) state.viewer.setView(b.dataset.view); });
    }
    els.edgesBtn.addEventListener("click", () => {
      const on = els.edgesBtn.getAttribute("aria-pressed") !== "true";
      els.edgesBtn.setAttribute("aria-pressed", String(on));
      if (state.viewer) state.viewer.setEdges(on);
    });
    els.objectsBtn.addEventListener("click", (e) => {
      e.stopPropagation();
      renderObjectsMenu();
      const open = els.objectsMenu.hidden;
      closeMenus();
      if (open) { els.objectsMenu.hidden = false; els.objectsBtn.setAttribute("aria-expanded", "true"); }
    });
    els.objectsMenu.addEventListener("click", (e) => e.stopPropagation());
    els.selectionClear.addEventListener("click", () => { if (state.viewer) state.viewer.clearSelection(); });
  }

  // ------------------------------------------------------------------
  // the desktop app: this page is the app's window, FreeCAD its engine in the background
  // ------------------------------------------------------------------
  function showOverlay(title, text) {
    $("#overlay-title").textContent = title;
    $("#overlay-text").textContent = text;
    els.overlay.hidden = false;
  }

  async function quitApp() {
    if (state.busy && !confirm("The copilot is still working. Quit anyway? The model is saved as it is now.")) return;
    state.engine.quitting = true;
    try {
      await api("POST", "/api/quit");
    } catch (err) {
      state.engine.quitting = false;
      toast(`Could not quit: ${err.message}`, "error");
      return;
    }
    closeStream();
    showOverlay("CAD Copilot has quit", "You can close this window.");
  }

  /** Each open page holds an event stream: the engine stops when the last one closes, and the stream
   *  ending tells the page that the engine is gone (FreeCAD crashed; the app starts it again). */
  function watchEngine() {
    const es = new EventSource("/api/presence");
    es.onopen = () => {
      const e = state.engine;
      clearTimeout(e.timer);
      if (!e.lost) return;
      e.lost = false;
      els.overlay.hidden = true;
      toast("The CAD engine was restarted. Your projects are as they were last saved.", "info", 10000);
      loadProfiles();
      loadProjects().then(() => { if (state.project) openProject(state.project.id); });
    };
    es.onerror = () => {
      const e = state.engine;
      if (e.quitting || e.lost) return;
      e.lost = true;
      // a moment's grace: reloading the page or quitting from another window also ends the stream
      e.timer = setTimeout(() => {
        closeStream();
        setBusy(false);
        showOverlay("The CAD engine stopped", "Starting it again. Your projects are saved after every turn…");
        e.timer = setTimeout(() => showOverlay("CAD Copilot is not running",
          "Close this window and start CAD Copilot again. Your projects are saved."), 45000);
      }, 1500);
    };
    window.addEventListener("pagehide", () => {
      fetch("/api/bye", { method: "POST", keepalive: true, headers: { "X-CAD-Copilot": "1" } }).catch(() => {});
    });
  }

  function wire() {
    $("#open-settings").addEventListener("click", () => openSettings());
    $("#setup-open").addEventListener("click", () => openSettings());
    els.quit.addEventListener("click", quitApp);
    if (window.CopilotSettings) window.CopilotSettings.init({ api, toast, h, onSaved: loadProfiles });
    $("#new-project").addEventListener("click", () => openDialog("create"));
    $("#empty-new").addEventListener("click", () => openDialog("create"));
    $("#pd-cancel").addEventListener("click", () => els.dialog.close());
    $("#preview-close").addEventListener("click", () => els.preview.close());
    els.preview.addEventListener("click", (e) => { if (e.target === els.preview) els.preview.close(); });
    els.form.addEventListener("submit", submitDialog);

    els.composer.addEventListener("submit", send);
    els.input.addEventListener("keydown", (e) => {
      if (e.key === "Enter" && !e.shiftKey && !e.isComposing) { e.preventDefault(); send(); }
    });
    els.stop.addEventListener("click", stop);
    els.undo.addEventListener("click", undoTurn);

    els.downloadBtn.addEventListener("click", () => downloadModel(state.project.default_format || "step"));
    els.downloadMore.addEventListener("click", (e) => { e.stopPropagation(); toggleMenu(els.downloadMore, els.downloadMenu); });
    els.projectMore.addEventListener("click", (e) => { e.stopPropagation(); toggleMenu(els.projectMore, els.projectMenu); });
    els.projectMenu.addEventListener("click", (e) => {
      const b = e.target.closest("button[data-action]");
      if (b) projectAction(b.dataset.action);
    });
    document.addEventListener("click", (e) => { if (!e.target.closest(".menu")) closeMenus(); });
    document.addEventListener("keydown", (e) => {
      if (e.key !== "Escape" || e.defaultPrevented || document.querySelector("dialog[open]")) return;
      // Esc closes an open menu first, then clears the 3D selection
      if (!closeMenus() && state.viewer) state.viewer.clearSelection();
    });

    els.profile.addEventListener("change", async () => {
      const pid = state.project.id;
      try {
        const p = await api("PATCH", projectUrl(pid), { profile: els.profile.value });
        state.project.profile = p.profile;
        renderSetup();
      } catch (err) {
        toast(err.message, "error");
        els.profile.value = state.project.profile || "";
      }
    });

    let filesCollapsed = false;
    try { filesCollapsed = localStorage.getItem("cad-copilot.files-collapsed") === "1"; } catch (_) { /* ignore */ }
    setFilesCollapsed(filesCollapsed);
    els.filesCollapse.addEventListener("click", () => setFilesCollapsed(true, true));
    els.filesExpand.addEventListener("click", () => setFilesCollapsed(false, true));
    $("#upload-btn").addEventListener("click", () => els.fileInput.click());
    els.dropzone.addEventListener("click", () => els.fileInput.click());
    els.fileInput.addEventListener("change", () => {
      const files = [...els.fileInput.files];
      els.fileInput.value = "";
      uploadFiles(files);
    });

    let depth = 0;
    const hasFiles = (e) => e.dataTransfer && [...e.dataTransfer.types].includes("Files");
    window.addEventListener("dragenter", (e) => {
      if (!hasFiles(e)) return;
      e.preventDefault();
      depth += 1;
      if (state.project) document.body.classList.add("dragging");
    });
    window.addEventListener("dragleave", () => {
      depth = Math.max(0, depth - 1);
      if (!depth) document.body.classList.remove("dragging");
    });
    window.addEventListener("dragover", (e) => { if (hasFiles(e)) e.preventDefault(); });
    window.addEventListener("drop", (e) => {
      if (!hasFiles(e)) return;
      e.preventDefault();
      depth = 0;
      document.body.classList.remove("dragging");
      if (state.project) uploadFiles([...e.dataTransfer.files]);
      else toast("Create or open a project first, then drop your files.", "error");
    });

    window.addEventListener("hashchange", () => {
      const m = location.hash.match(/^#\/p\/([0-9a-f]{12})$/);
      if (m && (!state.project || state.project.id !== m[1])) openProject(m[1]);
    });
  }

  async function init() {
    wire();
    wireViewer();
    createViewer();
    try {
      const [info, profiles] = await Promise.all([api("GET", "/api/info"), api("GET", "/api/profiles")]);
      state.info = info;
      state.profiles = profiles;
      $("#server-info").textContent = `CAD Copilot ${info.version}${info.freecad ? ` · engine: FreeCAD ${info.freecad}` : ""}`;
      els.fileInput.accept = info.upload_extensions.join(",");
      els.quit.hidden = !info.desktop;
      if (info.desktop) watchEngine();
    } catch (err) {
      toast(`Cannot reach ${state.info.desktop ? "the CAD engine" : "the CAD Copilot server"}: ${err.message}`, "error", 15000);
    }
    renderSetup();
    await loadProjects();
    const m = location.hash.match(/^#\/p\/([0-9a-f]{12})$/);
    const wanted = m && state.projects.find((p) => p.id === m[1]);
    if (wanted) openProject(wanted.id);
    else if (state.projects.length) openProject(state.projects[0].id);
    else showEmpty();
  }

  init();
})();
