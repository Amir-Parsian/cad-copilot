/* CAD Copilot: changing the model in place, from the Properties panel and the design tree.
 *
 * Properties the server marks editable (a row with ``prop`` and ``edit``, see
 * cad_copilot/scene/properties.py) get an editor: click the value (or focus it and press Enter), type
 * "12", "12 mm", "0.5 in", "30 deg" or "=Params.thickness", and press Enter; Escape cancels. Yes/no
 * properties are checkboxes and choices are menus, applied as soon as they change. The object's name
 * at the top of the panel can be renamed the same way. Every edit is a set_property command
 * (POST /api/projects/<id>/command): one undo step, checked and rolled back on the server, and the
 * copilot hears of it with the next message. An edit that fails keeps the editor open with the message.
 *
 * In the design tree, the selected feature of a Body shows buttons to move it up or down in the
 * history and to suppress or unsuppress it; suppressed features are struck through.
 *
 * app.js calls CopilotEdit.init(host) once, decorateValue(dd, row, data) for each property row,
 * decorateTitle(el, data) for the name, and decorateTreeRow(row, node) for tree rows.
 */
"use strict";

(() => {
  let host = null;
  // the editor that is open (it survives the panel being redrawn): {key, text, error, busy}
  const st = { editing: null, focus: null };
  const h = (...args) => host.h(...args);

  const keyOf = (data, prop) => `${data.object}\u001f${prop}`;

  function busyWhy() {
    if (host.busy()) return "Wait until the copilot has finished";
    return null;
  }

  async function apply(data, prop, text, what) {
    const pid = host.projectId();
    if (!pid) return false;
    const why = busyWhy();
    const key = keyOf(data, prop);
    if (why) {
      st.editing = { key, text, error: `${why}.`, busy: false };
      host.redraw();
      return false;
    }
    st.editing = { key, text, error: "", busy: true };
    host.redraw();
    try {
      const res = await host.api("POST", `/api/projects/${pid}/command`,
        { tool: "set_property", args: { object: data.object, property: prop, value: text } });
      if (st.editing && st.editing.key === key) st.editing = null;
      st.focus = key;
      if (host.projectId() === pid) host.changed();
      const r = res.result || {};
      if (r.cleared_expressions && r.cleared_expressions.length) {
        host.toast(`${what}: the expression was removed, the value is ${r.value}.`, "ok");
      }
      host.redraw();
      return true;
    } catch (err) {
      if (st.editing && st.editing.key === key) st.editing = { key, text, error: err.message, busy: false };
      host.redraw();
      return false;
    }
  }

  // ------------------------------------------------------------------ the Properties panel
  function textEditor(data, row, what, onDone) {
    const key = keyOf(data, row.prop);
    const ed = st.editing;
    const input = h("input", { type: "text", class: "pe-input", spellcheck: "false", autocomplete: "off",
      "aria-label": `${what}: new value`, maxlength: "1000" });
    input.value = ed.text;
    if (ed.busy) input.disabled = true;
    const done = (save) => {
      if (st.editing && st.editing.busy) return;
      const text = input.value.trim();
      const start = row.edit.expression ? `=${row.edit.expression}` : row.edit.value;
      if (!save || text === start) { st.editing = null; st.focus = key; onDone(); return; }
      apply(data, row.prop, text, what);
    };
    input.addEventListener("keydown", (e) => {
      if (e.key === "Enter") { e.preventDefault(); done(true); }
      else if (e.key === "Escape") { e.preventDefault(); e.stopPropagation(); done(false); }
    });
    input.addEventListener("input", () => { if (st.editing) { st.editing.text = input.value; } });
    input.addEventListener("blur", () => {
      // leaving the field applies the change, unless the panel is only being redrawn
      setTimeout(() => { if (st.editing && st.editing.key === key && !input.isConnected) return;
        if (st.editing && st.editing.key === key && !st.editing.busy && !st.editing.error) done(true); }, 0);
    });
    const hint = h("span", { class: "pe-hint muted small",
      text: hintFor(row.edit.kind) });
    const box = h("span", { class: `pe-edit${ed.busy ? " busy" : ""}` }, input,
      ed.error ? h("span", { class: "pe-error", role: "alert", text: ed.error }) : hint);
    st.focus = null;
    setTimeout(() => {
      if (!input.isConnected) return;
      input.focus();
      if (!ed.error) input.select();
    }, 0);
    return box;
  }

  function hintFor(kind) {
    switch (kind) {
      case "length": return "Enter to apply: 12, 12 mm, 0.5 in, or =expression";
      case "angle": return "Enter to apply: 30, 30 deg, 0.5 rad, or =expression";
      case "vector": return "Enter to apply: (x, y, z) mm";
      case "direction": return "Enter to apply: +Z or (x, y, z)";
      case "placement": return "Enter to apply: (x, y, z) mm, 30° about +Z";
      default: return "Enter to apply, Esc to cancel";
    }
  }

  /** Fill a property row's <dd>: its value, and an editor when the property can change. */
  function decorateValue(dd, row, data) {
    if (!row.edit || !row.prop || !data) return;
    const e = row.edit;
    const what = row.name;
    const key = keyOf(data, row.prop);
    const ed = st.editing && st.editing.key === key ? st.editing : null;
    dd.textContent = "";
    dd.classList.add("pe-dd");
    const redraw = () => host.redraw();
    if (e.kind === "bool" && !e.expression) {
      const box = h("input", { type: "checkbox", class: "pe-check", "aria-label": what });
      box.checked = e.value === "Yes";
      box.disabled = !!(ed && ed.busy);
      box.addEventListener("change", () => apply(data, row.prop, box.checked ? "Yes" : "No", what));
      dd.append(h("label", { class: "pe-checkline" }, box, h("span", { text: box.checked ? "Yes" : "No" })));
    } else if (e.kind === "enum" && !e.expression) {
      const sel = h("select", { class: "pe-select", "aria-label": what });
      for (const o of e.options) sel.append(h("option", { value: o, text: o }));
      sel.value = e.value;
      sel.disabled = !!(ed && ed.busy);
      sel.addEventListener("change", () => apply(data, row.prop, sel.value, what));
      dd.append(sel);
    } else if (ed) {
      dd.append(textEditor(data, row, what, redraw));
    } else {
      const shown = h("span", { class: "pe-value", role: "button", tabindex: "0", "data-prop": row.prop,
        title: `Click to change ${what}${e.expression ? " (set by an expression)" : ""}`, text: row.value });
      const open = () => {
        if (busyWhy()) { host.toast(`${busyWhy()}.`, "info"); return; }
        st.editing = { key, text: e.expression ? `=${e.expression}` : e.value, error: "", busy: false };
        redraw();
      };
      shown.addEventListener("click", open);
      shown.addEventListener("keydown", (ev) => {
        if (ev.key === "Enter" || ev.key === " " || ev.key === "F2") { ev.preventDefault(); open(); }
      });
      dd.append(shown);
      if (st.focus === key) { st.focus = null; setTimeout(() => { if (shown.isConnected) shown.focus(); }, 0); }
    }
    if (ed && ed.error && (e.kind === "bool" || e.kind === "enum") && !e.expression) {
      dd.append(h("span", { class: "pe-error", role: "alert", text: ed.error }));
    }
    if (row.expression) {
      const chip = h("span", { class: "props-expr", title: "Set by an expression", text: row.expression });
      if (e.expression !== undefined) {
        chip.append(h("button", { type: "button", class: "pe-unbind", text: "✕",
          title: "Remove the expression and keep the value", "aria-label": `Remove the expression of ${what}`,
          onclick: (ev) => { ev.stopPropagation(); apply(data, row.prop, e.value, what); } }));
      }
      dd.append(chip);
    }
  }

  /** The object's name at the top of the panel: click to rename it (its Label). */
  function decorateTitle(el, data) {
    if (!data || !data.rename) return;
    const key = keyOf(data, "Label");
    const ed = st.editing && st.editing.key === key ? st.editing : null;
    if (ed) {
      const row = { prop: "Label", name: "Name", value: data.label, edit: { kind: "text", value: data.label } };
      el.textContent = "";
      el.append(textEditor(data, row, "Name", () => host.redraw()));
      return;
    }
    el.classList.add("pe-name");
    el.setAttribute("role", "button");
    el.tabIndex = 0;
    el.title = `${el.title ? `${el.title}. ` : ""}Click to rename`;
    const open = () => {
      if (busyWhy()) { host.toast(`${busyWhy()}.`, "info"); return; }
      st.editing = { key, text: data.label, error: "", busy: false };
      host.redraw();
    };
    el.addEventListener("click", open);
    el.addEventListener("keydown", (ev) => { if (ev.key === "Enter" || ev.key === "F2") { ev.preventDefault(); open(); } });
    if (data.feature && data.feature.suppressed) {
      el.after(h("span", { class: "pe-badge", text: "Suppressed", title: "Left out of the model; it is kept for later" }));
    }
    if (data.feature && data.feature.tip) {
      el.after(h("span", { class: "pe-badge tip", text: "Tip", title: "The end of its Body's history: the Body's shape" }));
    }
  }

  // ------------------------------------------------------------------ the design tree
  const UP = '<path d="M8 13V3M4 7l4-4 4 4"/>';
  const DOWN = '<path d="M8 3v10M4 9l4 4 4-4"/>';
  const SUPPRESS = '<circle cx="8" cy="8" r="5.6"/><path d="M4 12 12 4"/>';

  function svg(markup) {
    const s = document.createElementNS("http://www.w3.org/2000/svg", "svg");
    s.setAttribute("viewBox", "0 0 16 16");
    s.setAttribute("aria-hidden", "true");
    s.innerHTML = markup;  // constants above
    return s;
  }

  /** The Body a node is in, and the node's neighbours in the Body's history (sketches its features use
   *  move with them, so neighbours are the Body's top-level features as the tree shows them). */
  function bodyOf(name) {
    const path = host.treePath(name);
    const body = [...path].reverse().find((n) => n.type === "PartDesign::Body");
    if (!body) return null;
    const siblings = (body.children || []).map((c) => c.name);
    const i = siblings.indexOf(name);
    if (i < 0) return null;
    return { body, before: i > 0 ? siblings[i - 1] : null, after: i < siblings.length - 1 ? siblings[i + 1] : null };
  }

  async function treeCommand(tool, args, label) {
    const pid = host.projectId();
    const why = busyWhy();
    if (why) { host.toast(`${why}.`, "info"); return; }
    try {
      await host.api("POST", `/api/projects/${pid}/command`, { tool, args });
      if (host.projectId() === pid) host.changed();
    } catch (err) {
      host.toast(`${label}: ${err.message}`, "error", 9000);
    }
  }

  /** Strike suppressed features through; give a Body's features their buttons (shown on the selected
   *  row, and on the row under the pointer or with the keyboard focus: see propedit.css). */
  function decorateTreeRow(row, node) {
    if (node.suppressed) {
      row.classList.add("suppressed");
      row.title += " · suppressed";
    }
    const place = bodyOf(node.name);
    const feature = node.type.startsWith("PartDesign::") && node.type !== "PartDesign::Body";
    if (!place && !feature) return;
    const box = h("span", { class: "pe-tree-actions" });
    const btn = (markup, title, fn, disabled) => {
      const b = h("button", { type: "button", class: "pe-tbtn", tabindex: "-1", title, "aria-label": title,
        "aria-disabled": disabled ? "true" : null }, svg(markup));
      b.addEventListener("click", (e) => { e.stopPropagation(); if (!disabled) fn(); });
      return b;
    };
    if (place) {
      box.append(
        btn(UP, place.before ? `Move ${node.label} before ${host.treeNode(place.before).label}` : "Already first",
          () => treeCommand("reorder_feature", { feature: node.name, before: place.before }, `Moving ${node.label}`),
          !place.before),
        btn(DOWN, place.after ? `Move ${node.label} after ${host.treeNode(place.after).label}` : "Already last",
          () => treeCommand("reorder_feature", { feature: node.name, after: place.after }, `Moving ${node.label}`),
          !place.after));
    }
    if (feature && !node.type.startsWith("PartDesign::Plane") && !node.type.startsWith("PartDesign::Line")
        && !node.type.startsWith("PartDesign::Point") && !node.type.includes("Binder")) {
      const on = !!node.suppressed;
      const b = btn(SUPPRESS, on ? `Unsuppress ${node.label}` : `Suppress ${node.label} (leave it out of the model)`,
        () => treeCommand("suppress_feature", { features: [node.name], suppress: !on }, on ? "Unsuppressing" : "Suppressing"));
      b.setAttribute("aria-pressed", String(on));
      box.append(b);
    }
    row.append(box);
  }

  function init(h_) {
    host = h_;
  }

  /** Close an open editor (another object was picked). */
  function reset() {
    st.editing = null;
  }

  window.CopilotEdit = { init, decorateValue, decorateTitle, decorateTreeRow, reset };
})();
