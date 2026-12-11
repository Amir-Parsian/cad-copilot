/* CAD Copilot: what the conversation costs, and budgets.
 *
 * The cost bar under the chat shows the current (or last) request's tokens and estimated cost, and the
 * conversation's and the project's totals. Its "Details" button (and "Usage and cost…" in the project
 * menu) opens a breakdown: per conversation, today and all time, the model's prices, the budgets and
 * the last requests. When a budget stops a turn, the bar offers to continue.
 *
 * The page (app.js) calls: init({ h, api, toast, continueTurn }), load(pid), clear(), onUsage(ev),
 * onBudget(ev), onTurnEnd(ev), onBusy(busy) and showDetails(). Numbers come from the server's usage
 * events (``cost``: turn, conversation, project, today, price, budgets) and GET /api/projects/<id>/usage. */
"use strict";

(() => {
  const $ = (sel) => document.querySelector(sel);
  let deps = null;  // { h, api, toast, continueTurn }
  let pid = null;
  let snap = null;  // the last snapshot: { turn, conversation, project, today, price, budgets, ... }
  let paused = null;  // the budget event that stopped the last turn

  const SCOPES = { turn: "per request", day: "today", project: "this project" };

  function tokens(n) {
    n = Number(n) || 0;
    if (n < 1000) return String(n);
    if (n < 100000) return `${(n / 1000).toFixed(1)}k`;
    if (n < 1e6) return `${Math.round(n / 1000)}k`;
    return `${(n / 1e6).toFixed(2)}M`;
  }

  function usd(v) {
    if (v === null || v === undefined) return "price unknown";
    if (v === 0) return "$0";
    if (v < 0.01) return `$${v.toFixed(4)}`;
    if (v < 1) return `$${v.toFixed(3)}`;
    return `$${v.toFixed(2)}`;
  }

  /** "$0.042", "$0.042 + unpriced tokens" or "price unknown". */
  function cost(t) {
    if (!t) return "—";
    if (t.unpriced && !t.cost) return "price unknown";
    return usd(t.cost) + (t.unpriced ? " + unpriced tokens" : "");
  }

  const inputTotal = (t) => (t.input || 0) + (t.cached || 0) + (t.cache_write || 0);

  function limitText(b) {
    const fmt = b.unit === "usd" ? usd : (n) => `${tokens(n)} tokens`;
    return `${fmt(b.used)} of ${fmt(b.limit)} ${SCOPES[b.scope] || b.scope}`;
  }

  // ------------------------------------------------------------------
  // the cost bar
  // ------------------------------------------------------------------
  function render() {
    const bar = $("#cost-bar");
    if (!bar || !deps) return;
    const { h } = deps;
    bar.textContent = "";
    if (!snap) { bar.hidden = true; return; }
    bar.hidden = false;
    const t = snap.turn && snap.turn.calls ? snap.turn : null;
    const parts = [];
    if (t) {
      parts.push(h("span", { class: "cost-turn", title: "This request: input tokens (read from the provider's cache), output tokens, estimated cost" },
        `Request: ${tokens(inputTotal(t))} in (${tokens(t.cached)} cached) / ${tokens(t.output)} out · `,
        h("strong", { text: cost(t) })));
    }
    parts.push(h("span", { class: "cost-conv", title: "This conversation (since the last New conversation)" },
      `Conversation: ${cost(snap.conversation)}`));
    parts.push(h("span", { class: "cost-project", title: "Everything this project's conversations used" },
      `Project: ${cost(snap.project)}`));
    const near = (snap.budgets || []).filter((b) => !b.skipped && b.share >= 0.8);
    for (const b of near) {
      parts.push(h("span", { class: `cost-budget${b.share >= 1 ? " over" : ""}`, text: `Budget: ${limitText(b)}` }));
    }
    parts.forEach((p) => bar.append(p));
    bar.append(h("button", { type: "button", class: "link-btn", text: "Details", onclick: showDetails }));
    if (paused) {
      const over = paused.scope !== "turn";
      const box = h("div", { class: "budget-paused", role: "alert" },
        h("span", { text: paused.message }),
        h("button", { type: "button", class: "btn small-btn", id: "budget-continue",
          text: over ? "Continue anyway" : "Continue",
          title: over ? "Run one more request past this budget" : "Go on with a fresh budget for the request",
          onclick: () => { const ev = paused; paused = null; render(); deps.continueTurn(ev.scope !== "turn"); } }));
      bar.append(box);
    }
  }

  // ------------------------------------------------------------------
  // the details dialog
  // ------------------------------------------------------------------
  function row(h, label, t) {
    return h("tr", {}, h("th", { scope: "row", text: label }),
      h("td", { text: tokens(t ? t.input : 0) }), h("td", { text: tokens(t ? t.cached : 0) }),
      h("td", { text: tokens(t ? t.cache_write : 0) }), h("td", { text: tokens(t ? t.output : 0) }),
      h("td", { text: t ? String(t.calls || 0) : "0" }), h("td", { class: "num", text: cost(t) }));
  }

  async function showDetails() {
    if (!deps || !pid) return;
    const { h, api, toast } = deps;
    let data;
    try {
      data = await api("GET", `/api/projects/${pid}/usage`);
    } catch (err) {
      toast(`The usage could not be read: ${err.message}`, "error");
      return;
    }
    snap = Object.assign({}, snap || {}, data, { turn: (snap && snap.turn) || data.turn });
    render();
    const dialog = $("#cost-dialog");
    const body = $("#cost-body");
    body.textContent = "";
    const head = h("tr", {}, ...["", "Input", "Cached", "Cache writes", "Output", "Calls", "Est. cost"].map((t) => h("th", { scope: "col", text: t })));
    const table = h("table", { class: "cost-table" }, h("thead", {}, head), h("tbody", {},
      row(h, "Last request", snap.turn), row(h, "This conversation", data.conversation),
      row(h, "Today", data.today), row(h, "All time", data.project)));
    body.append(table);
    const p = data.price;
    body.append(h("p", { class: "small" }, p
      ? `${data.model || "Model"}: ${usd(p.input)} per million input tokens, ${usd(p.cached)} cached, ${usd(p.cache_write)} cache writes, ${usd(p.output)} output (${p.source === "profile" ? "from the profile's options" : p.source === "local" ? "runs on this computer" : `published prices as of ${data.prices_checked}`}).`
      : `${data.model || "This model"}: price unknown. Tokens are counted; set price_in_per_mtok and price_out_per_mtok in the profile's options to see costs.`));
    const budgets = data.budgets || [];
    body.append(h("p", { class: "small" }, budgets.length
      ? `Budgets: ${budgets.map(limitText).join("; ")}.`
      : "No budget is set. Set limits per request, day or project in Settings › Behaviour."));
    const turns = (data.turns || []).slice(-10).reverse();
    if (turns.length) {
      const list = h("ol", { class: "cost-turns small" });
      for (const t of turns) {
        const when = new Date(t.time * 1000).toLocaleString();
        list.append(h("li", { text: `${when}: ${tokens(inputTotal(t))} in (${tokens(t.cached)} cached) / ${tokens(t.output)} out, ${t.calls} call(s), ${cost(t)}${t.status && t.status !== "done" ? ` (${t.status})` : ""}` }));
      }
      body.append(h("h3", { text: "Last requests" }), list);
    }
    body.append(h("p", { class: "muted small", text: "Costs are estimates from token counts the provider reported and the prices above; the provider's bill is what counts." }));
    if (!dialog.open) dialog.showModal();
  }

  // ------------------------------------------------------------------
  // events from the page
  // ------------------------------------------------------------------
  const api = {
    init(d) {
      deps = d;
      const close = $("#cost-close");
      if (close) close.addEventListener("click", () => $("#cost-dialog").close());
    },
    async load(projectId) {
      pid = projectId;
      snap = null;
      paused = null;
      render();
      if (!deps) return;
      try {
        const data = await deps.api("GET", `/api/projects/${projectId}/usage`);
        if (pid !== projectId) return;
        snap = data;
        snap.turn = null;  // the bar shows a request's cost only once one ran in this page
        render();
      } catch (_) { /* the bar stays hidden */ }
    },
    clear() { pid = null; snap = null; paused = null; render(); },
    reset() {  // a new conversation
      if (snap) { snap.conversation = { input: 0, cached: 0, cache_write: 0, output: 0, cost: 0, unpriced: 0, calls: 0 }; snap.turn = null; }
      paused = null;
      render();
    },
    onUsage(ev) {
      if (!ev.cost) return;
      snap = Object.assign({}, snap || {}, ev.cost);
      render();
    },
    onBudget(ev) {
      if (ev.level === "stop") paused = ev;
      render();
    },
    onTurnEnd() { render(); },
    onBusy(busy) { if (busy && paused) { paused = null; render(); } },
    showDetails,
    format: { tokens, usd, cost },
  };
  window.CopilotCost = api;
})();
