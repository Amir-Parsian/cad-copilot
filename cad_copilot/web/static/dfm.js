/* CAD Copilot: the results of a printability or manufacturability check, over the 3D view.
 *
 * The ribbon's "Printability" and "Machinability" commands run check_printability /
 * check_manufacturability and hand the result to CopilotDFM.show(result, host). The panel lists the
 * issues, worst first; clicking one shows its faces and edges in the 3D view in a warning colour
 * (viewer.setMarks, which leaves the selection alone) and its suggested fix. "Ask the copilot to fix"
 * puts a request with the findings into the message box.
 *
 * host: {viewer: () => viewer, h, ask(text), toast, projectId: () => id}
 */
"use strict";

(() => {
  const SEVERITY = { error: "Problem", warning: "Warning", info: "Note" };
  const VERDICT = { pass: "Ready", warn: "Check warnings", fail: "Problems" };
  const STATUS = { pass: "✓", warn: "!", fail: "✕", skipped: "–" };
  const STATUS_NAME = { pass: "passed", warn: "warning", fail: "problem", skipped: "skipped" };
  const UNITS = { mm: " mm", mm2: " mm²", mm3: " mm³", deg: "°", ratio: "×", "%": "%" };
  const PROCESS = { FDM: "FDM", SLA: "SLA", cnc_milling: "3-axis CNC milling", sheet_metal: "Sheet metal",
    injection_molding: "Injection moulding" };

  const st = { el: null, host: null, result: null, key: null, active: null, stale: false, project: null };

  const num = (x) => (typeof x === "number" && Number.isFinite(x)
    ? x.toLocaleString(undefined, { maximumFractionDigits: 3 }) : String(x));
  const value = (x, unit) => `${num(x)}${UNITS[unit] !== undefined ? UNITS[unit] : unit ? ` ${unit}` : ""}`;

  function viewer() { return st.host && st.host.viewer ? st.host.viewer() : null; }

  /** The geometry key the 3D view has for the checked object (changes when the object does). */
  function objectKey(name) {
    const v = viewer();
    const o = v && v.objects ? v.objects.find((x) => x.name === name) : null;
    return o ? o.key : null;
  }

  /** Put the panel under the 3D view, in the viewer pane (opened if it is collapsed). */
  function mount(el) {
    const pane = document.getElementById("viewer-pane");
    const view = document.getElementById("viewer");
    if (!pane || !view) { document.body.append(el); return; }
    if (pane.hidden) {
      const expand = document.getElementById("viewer-expand");
      if (expand) expand.click();
    }
    view.after(el);
  }

  function mark(issue) {
    const v = viewer();
    if (!v || !v.setMarks) return;
    if (!issue) { v.setMarks(null); return; }
    v.setMarks({ [st.result.object]: [...(issue.faces || []), ...(issue.edges || [])] });
  }

  function select(issue, row) {
    const h = st.host.h;
    const same = st.active && st.active.issue === issue;
    if (st.active) {
      st.active.row.classList.remove("active");
      st.active.row.querySelector(".dfm-issue").setAttribute("aria-pressed", "false");
      const old = st.active.row.querySelector(".dfm-detail");
      if (old) old.remove();
      st.active = null;
    }
    if (same || st.stale) { mark(null); return; }
    st.active = { issue, row };
    row.classList.add("active");
    row.querySelector(".dfm-issue").setAttribute("aria-pressed", "true");
    mark(issue);
    const where = [...(issue.faces || []), ...(issue.edges || [])];
    const detail = h("div", { class: "dfm-detail" },
      issue.fix ? h("p", { class: "dfm-fix", text: issue.fix }) : null,
      where.length ? h("p", { class: "muted small", text: `Shown in orange: ${where.join(", ")}` })
        : h("p", { class: "muted small", text: "Shown in orange: the whole part" }),
      h("button", { type: "button", class: "btn rp-small", text: "Zoom to it", onclick: () => {
        const v = viewer();
        if (!v || !v.fitMarks || !v.fitMarks()) st.host.toast("Not shown in the 3D view.", "info");
      } }));
    row.append(detail);
  }

  function issueRow(issue) {
    const h = st.host.h;
    const parts = [h("span", { class: `dfm-sev sev-${issue.severity}`, text: SEVERITY[issue.severity] || issue.severity }),
      h("span", { class: "dfm-msg", text: issue.message })];
    if (issue.value !== undefined) {
      const limit = issue.limit !== undefined ? ` · limit ${value(issue.limit, issue.unit)}` : "";
      parts.push(h("span", { class: "dfm-val muted small", text: `${value(issue.value, issue.unit)}${limit}` }));
    }
    const row = h("li", { class: `dfm-row sev-${issue.severity}`, "data-issue": String(issue.id) });
    const button = h("button", { type: "button", class: "dfm-issue", "aria-pressed": "false",
      title: "Show it in the 3D view" }, ...parts);
    button.addEventListener("click", () => select(issue, row));
    row.append(button);
    return row;
  }

  function fixRequest(r) {
    const tool = r.check === "printability" ? "check_printability" : "check_manufacturability";
    const params = r.check === "printability"
      ? `process ${r.process}, build direction ${(r.parameters || {}).build_direction || "+Z"}`
      : `process ${r.process}`;
    const found = (r.issues || []).filter((i) => i.severity !== "info").slice(0, 8)
      .map((i) => `- ${i.message}${i.faces && i.faces.length ? ` (${i.faces.slice(0, 6).join(", ")})` : ""}`);
    return `${tool} found these issues on ${r.label || r.object} (${params}):\n${found.join("\n")}\n`
      + `Fix them, then run ${tool} again with the same settings.`;
  }

  function render() {
    const h = st.host.h;
    const r = st.result;
    const el = st.el;
    el.textContent = "";
    const title = r.check === "printability" ? "Printability" : "Manufacturability";
    el.append(h("div", { class: "dfm-head" },
      h("strong", { text: `${title} · ${r.label || r.object}` }),
      h("span", { class: `dfm-verdict v-${r.verdict}`, text: VERDICT[r.verdict] || r.verdict }),
      h("button", { type: "button", class: "icon-btn", "aria-label": "Close the check results", text: "✕", onclick: close })));
    el.append(h("p", { class: "dfm-summary", text: r.summary }));
    const p = r.parameters || {};
    const bits = [PROCESS[r.process] || r.process];
    if (r.orientation) bits.push(`${r.orientation.build_direction} up`);
    if (p.tool_diameter) bits.push(`⌀${num(p.tool_diameter)} mm tool`);
    if (p.min_wall) bits.push(`walls ≥ ${num(p.min_wall)} mm`);
    if (p.max_overhang_angle) bits.push(`overhang ≤ ${num(p.max_overhang_angle)}°`);
    if (p.pull_direction) bits.push(`pull ${p.pull_direction}, draft ≥ ${num(p.min_draft)}°`);
    if (r.sheet_thickness) bits.push(`sheet ${num(r.sheet_thickness)} mm`);
    el.append(h("p", { class: "muted small dfm-params", text: bits.join(" · ") }));
    if (st.stale) {
      el.append(h("p", { class: "dfm-stale small", role: "status",
        text: "The part changed since this check: run it again to see current results." }));
    }
    const o = r.suggested_orientation;
    if (o && o.better) el.append(h("p", { class: "dfm-orient small", text: `Orientation: ${o.text}` }));
    else if (r.orientation) {
      el.append(h("p", { class: "muted small dfm-orient", text: `${r.orientation.build_direction} up: `
        + `${num(r.orientation.height)} mm high, about ${num(r.orientation.support_volume)} mm³ of support. ${o ? o.text : ""}` }));
    }
    if (r.setups_needed && r.setups_needed.length) {
      el.append(h("p", { class: "muted small", text: `Setups needed: ${r.setups_needed.join(", ")}` }));
    }

    const issues = r.issues || [];
    if (issues.length) {
      const list = h("ol", { class: "dfm-list", "aria-label": "Issues found" });
      for (const i of issues) list.append(issueRow(i));
      el.append(list);
    } else {
      el.append(h("p", { class: "dfm-none", text: "No issues found." }));
    }

    const checks = r.checks || [];
    const counts = {};
    for (const c of checks) counts[c.status] = (counts[c.status] || 0) + 1;
    const plural = { warn: "warnings", fail: "problems" };
    const sum = Object.entries(counts).map(([k, n]) => `${n} ${(n > 1 && plural[k]) || STATUS_NAME[k] || k}`).join(", ");
    const details = h("details", { class: "dfm-checks" }, h("summary", { text: `${checks.length} checks: ${sum}` }));
    const ul = h("ul", {});
    for (const c of checks) {
      ul.append(h("li", { class: `st-${c.status}` },
        h("span", { class: "dfm-st", "aria-label": STATUS_NAME[c.status] || c.status, text: STATUS[c.status] || "?" }),
        h("span", { text: c.title }),
        c.detail ? h("span", { class: "muted small", text: ` — ${c.detail}` }) : null));
    }
    details.append(ul);
    el.append(details);

    const actions = h("div", { class: "dfm-actions" });
    if (issues.some((i) => i.severity !== "info") && st.host.ask) {
      actions.append(h("button", { type: "button", class: "btn", text: "Ask the copilot to fix these",
        onclick: () => st.host.ask(fixRequest(r)) }));
    }
    el.append(actions, h("p", { class: "muted small dfm-note", text: r.note || "" }));
  }

  function show(result, host) {
    close();
    st.host = host;
    st.result = result;
    st.stale = false;
    st.key = objectKey(result.object);
    st.project = host.projectId ? host.projectId() : null;
    st.el = host.h("section", { class: "dfm-panel", role: "region", "aria-label": "Check results" });
    st.el.addEventListener("keydown", (e) => {
      if (e.key === "Escape") { e.preventDefault(); e.stopPropagation(); close(); }
    });
    mount(st.el);
    render();
    const first = st.el.querySelector(".dfm-issue") || st.el.querySelector("button");
    if (first) first.focus();
  }

  /** The model may have changed (the page calls this when the 3D view reloads or the ribbon redraws). */
  function refresh() {
    if (!st.el) return;
    const project = st.host.projectId ? st.host.projectId() : null;
    const key = objectKey(st.result.object);
    // another project, or the part is gone: the results are about nothing on screen
    if (project !== st.project || (key === null && st.key !== null)) { close(); return; }
    if (st.stale || key === st.key) return;
    st.stale = true;
    st.active = null;
    mark(null);
    render();
  }

  function close() {
    if (!st.el) return false;
    st.el.remove();
    st.el = null;
    st.active = null;
    mark(null);
    return true;
  }

  window.CopilotDFM = { show, close, refresh, isOpen: () => !!st.el };
})();
