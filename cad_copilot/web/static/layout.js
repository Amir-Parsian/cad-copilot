/* CAD Copilot page layout: the splitter between the conversation and the 3D view, and hiding the sidebar.
 *
 * The conversation's width is the CSS variable --chat-w on .workspace (app.css gives the default:
 * a narrow conversation, so the 3D view gets most of a wide window). Dragging the splitter, or the
 * arrow keys on it, set the width; a double-click or Enter resets it. Both choices are kept in
 * localStorage. window.CopilotLayout lets the page (search commands) do the same.
 */
"use strict";

(() => {
  const CHAT_KEY = "cad-copilot.chat-width";
  const SIDEBAR_KEY = "cad-copilot.sidebar-collapsed";
  const CHAT_MIN = 260; // px
  const VIEW_MIN = 280; // px

  const $ = (s) => document.querySelector(s);
  const store = (key, value) => {
    try { if (value === null) localStorage.removeItem(key); else localStorage.setItem(key, value); } catch (_) { /* private mode */ }
  };
  const read = (key) => { try { return localStorage.getItem(key); } catch (_) { return null; } };

  let els = null;

  /** The room the conversation and the 3D view share, and the conversation's part of it (px). */
  function measure() {
    const chat = els.chat.getBoundingClientRect().width;
    const view = els.viewer.hidden ? 0 : els.viewer.getBoundingClientRect().width;
    return { chat, view, total: chat + view };
  }

  function limits(total) {
    const max = Math.max(CHAT_MIN, total - VIEW_MIN);
    return [CHAT_MIN, max];
  }

  function setChatWidth(px, remember = true) {
    const { total } = measure();
    const [lo, hi] = limits(total);
    const w = Math.round(Math.max(lo, Math.min(hi, px)));
    els.workspace.style.setProperty("--chat-w", `${w}px`);
    if (remember) store(CHAT_KEY, String(w));
    describe();
  }

  function resetChatWidth() {
    els.workspace.style.removeProperty("--chat-w");
    store(CHAT_KEY, null);
    describe();
  }

  /** Keep the separator's ARIA values in step with the layout. */
  function describe() {
    requestAnimationFrame(() => {
      const { chat, view, total } = measure();
      if (!total) return;
      const [lo, hi] = limits(total);
      const pct = (x) => String(Math.round((100 * x) / total));
      els.split.setAttribute("aria-valuenow", pct(chat));
      els.split.setAttribute("aria-valuemin", pct(lo));
      els.split.setAttribute("aria-valuemax", pct(hi));
      els.split.setAttribute("aria-valuetext", `Conversation ${Math.round(chat)} px, 3D view ${Math.round(view)} px`);
    });
  }

  function wireSplitter() {
    const split = els.split;
    let drag = null;
    split.addEventListener("pointerdown", (e) => {
      if (e.button !== 0) return;
      e.preventDefault();
      split.setPointerCapture(e.pointerId);
      drag = { x: e.clientX, width: measure().chat };
      document.body.classList.add("resizing");
      split.focus({ preventScroll: true });
    });
    split.addEventListener("pointermove", (e) => {
      if (drag) setChatWidth(drag.width + (e.clientX - drag.x), false);
    });
    const end = () => {
      if (!drag) return;
      drag = null;
      document.body.classList.remove("resizing");
      store(CHAT_KEY, String(Math.round(measure().chat)));
    };
    split.addEventListener("pointerup", end);
    split.addEventListener("pointercancel", end);
    split.addEventListener("dblclick", resetChatWidth);
    split.addEventListener("keydown", (e) => {
      const step = e.shiftKey ? 80 : 20;
      const { chat, total } = measure();
      const [lo, hi] = limits(total);
      let next = null;
      if (e.key === "ArrowLeft") next = chat - step;
      else if (e.key === "ArrowRight") next = chat + step;
      else if (e.key === "Home") next = lo;
      else if (e.key === "End") next = hi;
      else if (e.key === "Enter") { resetChatWidth(); e.preventDefault(); return; }
      if (next === null) return;
      e.preventDefault();
      setChatWidth(next);
    });
    window.addEventListener("resize", describe);
    // the project view is laid out after the page loads, and panels fold: describe whenever the sizes change
    if (window.ResizeObserver) {
      const watch = new ResizeObserver(describe);
      watch.observe(els.chat);
      watch.observe(els.viewer);
    }
    const saved = Number(read(CHAT_KEY));
    if (saved > 0) els.workspace.style.setProperty("--chat-w", `${Math.max(CHAT_MIN, saved)}px`);
    describe();
  }

  function sidebarCollapsed() { return els.app.classList.contains("sidebar-collapsed"); }

  function setSidebarCollapsed(collapsed, focus = false, remember = true) {
    els.app.classList.toggle("sidebar-collapsed", collapsed);
    els.sideExpand.hidden = !collapsed;
    els.sideCollapse.setAttribute("aria-expanded", String(!collapsed));
    els.sideExpand.setAttribute("aria-expanded", String(!collapsed));
    if (focus) (collapsed ? els.sideExpand : els.sideCollapse).focus();
    if (remember) store(SIDEBAR_KEY, collapsed ? "1" : "");
    describe();
  }

  function init() {
    els = {
      app: $(".app"), workspace: $(".workspace"), chat: $(".workspace > .chat"), viewer: $("#viewer-pane"),
      split: $("#workspace-split"), sideCollapse: $("#sidebar-collapse"), sideExpand: $("#sidebar-expand"),
    };
    if (!els.app || !els.workspace || !els.split) return;
    wireSplitter();
    if (els.sideCollapse && els.sideExpand) {
      setSidebarCollapsed(read(SIDEBAR_KEY) === "1", false, false);
      els.sideCollapse.addEventListener("click", () => setSidebarCollapsed(true, true));
      els.sideExpand.addEventListener("click", () => setSidebarCollapsed(false, true));
    }
    window.CopilotLayout = { setSidebarCollapsed, sidebarCollapsed, setChatWidth, resetChatWidth };
  }

  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", init);
  else init();
})();
