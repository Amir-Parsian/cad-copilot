/* CAD Copilot: search for commands and features (Ctrl+K or ⌘K).
 *
 * The page (app.js) describes what can be found, as items:
 *   { id, group, title, detail?, keywords?: [], hint?, kbd?, disabled?: "reason", searchOnly?, always?, run }
 * ``searchOnly`` items are left out of the list shown before anything is typed; an ``always`` item is
 * shown for every query, after the matches (``title`` and ``detail`` may then be functions of it).
 * Matching ignores case and accents, finds words by their start, initials ("np": New project) and
 * typos ("chamfre"), and shows where it matched. */
"use strict";

(() => {
  const RECENT_KEY = "cad-copilot.search-recent";
  const RECENT_MAX = 6;
  const PER_GROUP = 8;  // matches shown per group once something is typed

  // ------------------------------------------------------------------
  // matching
  // ------------------------------------------------------------------
  /** One lower-case letter per code point, accents removed, separators (and emoji) as spaces: the
   *  result has one UTF-16 unit per code point of ``text``, so a match's indexes in it are indexes
   *  into [...text], and can be shown in the original text. */
  function fold(text) {
    return [...String(text)].map((ch) => {
      const f = ch.normalize("NFD").replace(/[\u0300-\u036f]/g, "").toLowerCase();
      const c = f ? [...f][0] : ch;
      return c.length > 1 || /[_\-/.,:;()[\]{}"'\u201c\u201d\u2018\u2019]/.test(c) ? " " : c;
    }).join("");
  }

  const isWordChar = (c) => /[\p{L}\p{N}]/u.test(c);

  /** ``text`` folded, and where its words start: after a separator, at a capital after a small
   *  letter ("PocketSketch") and at a number after a letter ("Sketch001"). Kept for the next keystroke. */
  const prepared = new Map();
  function prepare(text) {
    const key = String(text);
    let p = prepared.get(key);
    if (p) return p;
    const raw = [...key];
    const s = fold(key);
    const starts = raw.map((ch, i) => isWordChar(s[i]) && (i === 0 || !isWordChar(s[i - 1])
      || (/\p{Lu}/u.test(ch) && /\p{Ll}/u.test(raw[i - 1])) || (/\p{N}/u.test(ch) && /\p{L}/u.test(raw[i - 1]))));
    p = { s, starts };
    if (prepared.size > 5000) prepared.clear();
    prepared.set(key, p);
    return p;
  }

  function words(p) {
    const out = [];
    for (let i = 0; i < p.s.length; i++) {
      if (!p.starts[i]) continue;
      let j = i + 1;
      while (j < p.s.length && isWordChar(p.s[j]) && !p.starts[j]) j++;
      out.push({ text: p.s.slice(i, j), at: i });
    }
    return out;
  }

  /** Optimal string alignment distance, giving up above ``max``. */
  function distance(a, b, max) {
    if (Math.abs(a.length - b.length) > max) return max + 1;
    let prev2 = null;
    let prev = Array.from({ length: b.length + 1 }, (_, j) => j);
    for (let i = 1; i <= a.length; i++) {
      const row = [i];
      let best = i;
      for (let j = 1; j <= b.length; j++) {
        const cost = a[i - 1] === b[j - 1] ? 0 : 1;
        let v = Math.min(prev[j] + 1, row[j - 1] + 1, prev[j - 1] + cost);
        if (prev2 && i > 1 && j > 1 && a[i - 1] === b[j - 2] && a[i - 2] === b[j - 1]) v = Math.min(v, prev2[j - 2] + 1);
        row.push(v);
        best = Math.min(best, v);
      }
      if (best > max) return max + 1;
      prev2 = prev;
      prev = row;
    }
    return prev[b.length];
  }

  function subsequence(a, b) {
    let j = 0;
    for (let i = 0; i < b.length && j < a.length; i++) if (b[i] === a[j]) j += 1;
    return j === a.length;
  }

  /** How well ``token`` matches the prepared text ``p``: { score, ranges } or null.
   *  ``loose``: also initials and typos (titles and keywords; not long descriptions). */
  function matchText(token, p, loose) {
    const text = p.s;
    const wordStart = (_, i) => p.starts[i];
    if (!text) return null;
    // the token as written: at the start, at a word's start, or inside a word
    let best = null;
    for (let i = text.indexOf(token); i >= 0; i = text.indexOf(token, i + 1)) {
      let score;
      if (i === 0) score = text.length === token.length ? 110 : 100;
      else if (wordStart(text, i)) score = 85;
      else score = token.length >= 3 ? 50 : 0;
      if (score && (!best || score > best.score)) best = { score, ranges: [[i, i + token.length]] };
      if (score >= 85) break;
    }
    if (best || !loose) return best;
    // initials and other letters in order ("np": New project, "flt": Fillet), from a word's start
    if (token.length >= 2) {
      const hits = [];
      for (const c of token) {
        const last = hits.length ? hits[hits.length - 1] : -1;
        let at = -1;
        if (last >= 0 && text[last + 1] === c) at = last + 1;  // the run goes on
        else {
          // the next word starting with the letter, else (not for the first letter) the letter anywhere
          for (let k = text.indexOf(c, last + 1); k >= 0; k = text.indexOf(c, k + 1)) {
            if (wordStart(text, k)) { at = k; break; }
          }
          if (at < 0 && last >= 0) at = text.indexOf(c, last + 1);
        }
        if (at < 0) { hits.length = 0; break; }
        hits.push(at);
      }
      if (hits.length) {
        const starts = hits.filter((i) => wordStart(text, i)).length;
        const span = hits[hits.length - 1] - hits[0] + 1;
        if (starts === token.length || span <= token.length * 2 + 2) {
          const score = Math.max(10, Math.round(30 + 25 * (starts / token.length) - Math.min(20, span - token.length)));
          best = { score, ranges: hits.map((i) => [i, i + 1]) };
        }
      }
    }
    // a typo in a word, or in the start of one ("filet", "chamfre", "countersunc"); a letter left out
    // is the likeliest slip, so "filet" finds Fillet before Files. Not in shorter words: "hole" is not
    // a slip for "hollow".
    if (token.length >= 5) {
      const max = token.length >= 8 ? 2 : 1;
      for (const w of words(p)) {
        const d = Math.min(distance(token, w.text, max),
          w.text.length > token.length ? distance(token, w.text.slice(0, token.length), max) : max + 1);
        if (d <= max) {
          const score = 45 - 10 * d + (subsequence(token, w.text) ? 5 : 0);
          if (!best || score > best.score) best = { score, ranges: [[w.at, w.at + w.text.length]] };
        }
      }
    }
    return best;
  }

  function tokens(query) {
    return [...new Set(fold(query).split(/\s+/).filter(Boolean))];
  }

  /** Score an item for a query: { score, title: ranges, detail: ranges } or null if a word of the
   *  query matches nowhere. Keywords count a little less than the title, the description less. */
  function match(item, query) {
    const toks = Array.isArray(query) ? query : tokens(query);
    const title = prepare(item.title);
    const detail = prepare(item.detail || "");
    const keys = (item.keywords || []).map(prepare);
    let total = 0;
    const titleRanges = [];
    const detailRanges = [];
    for (const t of toks) {
      let best = 0;
      const inTitle = matchText(t, title, true);
      if (inTitle) { best = inTitle.score; titleRanges.push(...inTitle.ranges); }
      for (const k of keys) {
        const m = matchText(t, k, true);
        if (m) best = Math.max(best, m.score * 0.75);
      }
      const inDetail = matchText(t, detail, false);
      if (inDetail) {
        best = Math.max(best, inDetail.score * 0.55);
        if (t.length >= 2) detailRanges.push(...inDetail.ranges);
      }
      if (!best) return null;
      total += best;
    }
    // the words typed together in the title, spaces aside: "new conv", "pocket sk" for PocketSketch
    if (toks.length > 1 && title.s.replace(/\s+/g, "").includes(toks.join(""))) total += 30;
    if (item.disabled) total *= 0.9;
    return { score: total, title: merge(titleRanges), detail: merge(detailRanges) };
  }

  function merge(ranges) {
    const sorted = ranges.slice().sort((a, b) => a[0] - b[0]);
    const out = [];
    for (const r of sorted) {
      const last = out[out.length - 1];
      if (last && r[0] <= last[1]) last[1] = Math.max(last[1], r[1]);
      else out.push([r[0], r[1]]);
    }
    return out;
  }

  /** The list to show: [{ group, items: [{ item, match }] }]. Before anything is typed: the recent
   *  items, then every group in the page's order; afterwards, groups ordered by their best match. */
  function rank(items, query, recent = []) {
    const toks = tokens(query);
    const groups = new Map();
    const add = (name, entry) => {
      if (!groups.has(name)) groups.set(name, []);
      groups.get(name).push(entry);
    };
    if (!toks.length) {
      const byId = new Map(items.map((it) => [it.id, it]));
      const shown = new Set();
      for (const id of recent) {
        const it = byId.get(id);
        if (it && !it.always) { add("Recent", { item: it, match: null }); shown.add(id); }
      }
      for (const it of items) {
        if (!it.searchOnly && !it.always && !shown.has(it.id)) add(it.group, { item: it, match: null });
      }
      return [...groups].map(([group, list]) => ({ group, items: list }));
    }
    const order = new Map(items.map((it, i) => [it, i]));
    const always = [];
    for (const it of items) {
      if (it.always) { always.push(it); continue; }
      const m = match(it, toks);
      if (m) add(it.group, { item: it, match: m });
    }
    const out = [];
    for (const [group, list] of groups) {
      list.sort((a, b) => b.match.score - a.match.score || order.get(a.item) - order.get(b.item));
      out.push({ group, items: list.slice(0, PER_GROUP), top: list[0].match.score });
    }
    out.sort((a, b) => b.top - a.top);
    for (const it of always) {
      const name = it.group || "";
      const g = out.find((x) => x.group === name);
      if (g) g.items.push({ item: it, match: null });
      else out.push({ group: name, items: [{ item: it, match: null }] });
    }
    return out;
  }

  // ------------------------------------------------------------------
  // the dialog
  // ------------------------------------------------------------------
  let deps = null;
  let dialog = null;
  let input = null;
  let list = null;
  let status = null;
  let options = [];  // [{ el, item }] in display order
  let active = -1;
  let statusTimer = 0;

  function readRecent() {
    try {
      const v = JSON.parse(localStorage.getItem(RECENT_KEY) || "[]");
      return Array.isArray(v) ? v.filter((x) => typeof x === "string") : [];
    } catch (_) { return []; }
  }

  function remember(id) {
    const ids = [id, ...readRecent().filter((x) => x !== id)].slice(0, RECENT_MAX);
    try { localStorage.setItem(RECENT_KEY, JSON.stringify(ids)); } catch (_) { /* private mode */ }
  }

  /** ``text`` with the ``ranges`` (code point indexes) marked. */
  function marked(text, ranges) {
    const { h } = deps;
    const chars = [...String(text)];
    const span = h("span");
    let at = 0;
    for (const [a, b] of ranges || []) {
      if (a > at) span.append(chars.slice(at, a).join(""));
      span.append(h("mark", { text: chars.slice(a, b).join("") }));
      at = b;
    }
    if (at < chars.length) span.append(chars.slice(at).join(""));
    return span;
  }

  const resolve = (v, query) => (typeof v === "function" ? v(query) : v);

  function render() {
    const { h } = deps;
    const query = input.value;
    const groups = rank(deps.items(), query, readRecent());
    const keep = options[active] && options[active].item.id;
    list.textContent = "";
    options = [];
    groups.forEach((g, gi) => {
      if (!g.items.length) return;
      const group = h("div", { role: "group", class: "search-group", "aria-label": g.group || "More" });
      if (g.group) group.append(h("div", { class: "search-group-label", "aria-hidden": "true", text: g.group }));
      for (const { item, match: m } of g.items) {
        const i = options.length;
        const title = resolve(item.title, query);
        const detail = resolve(item.detail, query) || "";
        const el = h("div", { role: "option", id: `search-opt-${i}`, class: "search-item", "aria-selected": "false",
          "aria-disabled": item.disabled ? "true" : null, "data-group": String(gi) },
        h("span", { class: "si-text" },
          h("span", { class: "si-title" }, marked(title, m && m.title)),
          detail ? h("span", { class: "si-detail" }, marked(detail, m && m.detail)) : null),
        item.disabled ? h("span", { class: "si-hint si-why", text: item.disabled })
          : item.kbd ? h("kbd", { class: "si-hint", text: item.kbd })
            : item.hint ? h("span", { class: "si-hint", text: item.hint }) : null);
        options.push({ el, item });
        group.append(el);
      }
      list.append(group);
    });
    if (!options.length) {
      list.append(h("p", { class: "search-empty muted", text: query.trim()
        ? `Nothing found for “${query.trim()}”.` : "Nothing to show." }));
    }
    // keep the same item active while typing narrows the list, else the first one that can run
    let next = options.findIndex((o) => o.item.id === keep);
    if (next < 0 || query.trim()) next = options.findIndex((o) => !o.item.disabled);
    setActive(next < 0 ? 0 : next, false);
    list.scrollTop = 0;
    clearTimeout(statusTimer);
    statusTimer = setTimeout(() => {
      const n = options.filter((o) => !o.item.always).length;
      status.textContent = query.trim() ? `${n || "No"} result${n === 1 ? "" : "s"}` : "";
    }, 400);
  }

  function setActive(i, scroll = true) {
    if (options[active]) options[active].el.setAttribute("aria-selected", "false");
    active = options.length ? (i + options.length) % options.length : -1;
    const o = options[active];
    if (!o) { input.removeAttribute("aria-activedescendant"); return; }
    o.el.setAttribute("aria-selected", "true");
    input.setAttribute("aria-activedescendant", o.el.id);
    if (scroll) o.el.scrollIntoView({ block: "nearest" });
  }

  function choose(i) {
    const o = options[i];
    if (!o || o.item.disabled) return;
    const query = input.value;
    if (!o.item.always) remember(o.item.id);
    dialog.close();
    try {
      o.item.run(query);
    } catch (err) {
      if (deps.toast) deps.toast(err.message, "error");
    }
  }

  function onKey(e) {
    if (e.isComposing) return;
    const page = Math.max(1, Math.floor(list.clientHeight / 44));
    let next = null;
    if (e.key === "ArrowDown") next = active + 1;
    else if (e.key === "ArrowUp") next = active - 1;
    else if (e.key === "PageDown") next = Math.min(options.length - 1, active + page);
    else if (e.key === "PageUp") next = Math.max(0, active - page);
    else if (e.key === "Enter") { e.preventDefault(); choose(active); return; } else return;
    e.preventDefault();
    if (options.length) setActive(next);
  }

  function open(query = "") {
    if (!dialog || dialog.open) return;
    input.value = query;
    render();
    dialog.showModal();
    input.focus();
    input.select();
  }

  const isOpen = () => !!(dialog && dialog.open);

  /** Show the items again (the page's data changed while the search is open). */
  function refresh() {
    if (isOpen()) render();
  }

  function init(dependencies) {
    deps = dependencies;
    dialog = document.querySelector("#search-dialog");
    input = document.querySelector("#search-input");
    list = document.querySelector("#search-list");
    status = document.querySelector("#search-status");
    input.addEventListener("input", render);
    input.addEventListener("keydown", onKey);
    // pointer, not mouseover: a list scrolling under a resting pointer should not move the choice
    list.addEventListener("pointermove", (e) => {
      const el = e.target.closest("[role=option]");
      const i = options.findIndex((o) => o.el === el);
      if (i >= 0 && i !== active) setActive(i, false);
    });
    list.addEventListener("click", (e) => {
      const el = e.target.closest("[role=option]");
      const i = options.findIndex((o) => o.el === el);
      if (i >= 0) choose(i);
      else input.focus();
    });
    dialog.addEventListener("click", (e) => { if (e.target === dialog) dialog.close(); });  // the backdrop
    dialog.addEventListener("close", () => { clearTimeout(statusTimer); status.textContent = ""; });
  }

  window.CopilotSearch = { init, open, refresh, isOpen, match, rank, fold };
})();
