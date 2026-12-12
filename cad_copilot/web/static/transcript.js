/* CAD Copilot: pieces of the chat transcript (window.CopilotTranscript): copy buttons for messages
 * and code blocks, screenshots with a larger view, the action bar under a message (copy, edit,
 * retry) and the form that edits a sent message. app.js decides what goes where. */
"use strict";

(() => {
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

  const ICONS = {
    copy: '<rect x="5.5" y="5.5" width="8" height="9" rx="1.5"/><path d="M10.5 5.5V3a1.5 1.5 0 0 0-1.5-1.5H4A1.5 1.5 0 0 0 2.5 3v6.5A1.5 1.5 0 0 0 4 11h1.5"/>',
    check: '<path d="M3 8.5l3.2 3L13 4.5"/>',
    edit: '<path d="M10.8 2.7l2.5 2.5-7.6 7.6-3.2.7.7-3.2z"/>',
    retry: '<path d="M13 8a5 5 0 1 1-1.5-3.6"/><path d="M13 2.5v3h-3"/>',
  };

  function icon(name) {
    const ns = "http://www.w3.org/2000/svg";
    const svg = document.createElementNS(ns, "svg");
    svg.setAttribute("viewBox", "0 0 16 16");
    svg.setAttribute("aria-hidden", "true");
    svg.setAttribute("class", "act-icon");
    svg.innerHTML = ICONS[name];
    return svg;
  }

  // ------------------------------------------------------------------
  // copying
  // ------------------------------------------------------------------
  async function copyText(text) {
    try {
      if (navigator.clipboard && window.isSecureContext) {
        await navigator.clipboard.writeText(text);
        return true;
      }
    } catch (_) { /* fall back below */ }
    const area = h("textarea", { class: "copy-buffer", "aria-hidden": "true", readonly: true });
    area.value = text;
    document.body.append(area);
    area.select();
    let ok = false;
    try { ok = document.execCommand("copy"); } catch (_) { ok = false; }
    area.remove();
    return ok;
  }

  // A button that copies ``text()`` and says so for a moment.
  function copyButton(text, label = "Copy", cls = "") {
    const btn = h("button", { type: "button", class: `act ${cls}`.trim(), title: label, "aria-label": label },
      icon("copy"), h("span", { class: "act-label", text: "Copy" }));
    btn.addEventListener("click", async (ev) => {
      ev.stopPropagation();
      const ok = await copyText(typeof text === "function" ? text() : text);
      btn.classList.toggle("done", ok);
      btn.replaceChildren(icon(ok ? "check" : "copy"), h("span", { class: "act-label", text: ok ? "Copied" : "Copy failed" }));
      clearTimeout(btn.timer);
      btn.timer = setTimeout(() => {
        btn.classList.remove("done");
        btn.replaceChildren(icon("copy"), h("span", { class: "act-label", text: "Copy" }));
      }, 1600);
    });
    return btn;
  }

  // Copy buttons on the code blocks of rendered Markdown.
  function decorateCode(container) {
    for (const pre of container.querySelectorAll("pre")) {
      if (pre.parentElement.classList.contains("code-block")) continue;
      const wrap = h("div", { class: "code-block" });
      pre.replaceWith(wrap);
      wrap.append(pre, copyButton(() => pre.textContent, "Copy code", "code-copy"));
    }
  }

  // ------------------------------------------------------------------
  // images
  // ------------------------------------------------------------------
  let dialog = null;

  function openImage(url, title) {
    if (!dialog) {
      const img = h("img", { alt: "" });
      const caption = h("span", { class: "image-title" });
      const open = h("a", { class: "btn", target: "_blank", rel: "noopener", text: "Open" });
      const close = h("button", { type: "button", class: "btn", text: "Close", onclick: () => dialog.close() });
      dialog = h("dialog", { class: "image-dialog", "aria-label": "Screenshot" },
        h("div", { class: "image-head" }, caption, open, close),
        h("div", { class: "image-body" }, img));
      dialog.addEventListener("click", (e) => { if (e.target === dialog) dialog.close(); });
      dialog.parts = { img, caption, open };
      document.body.append(dialog);
    }
    dialog.parts.img.src = url;
    dialog.parts.img.alt = title;
    dialog.parts.caption.textContent = title;
    dialog.parts.open.href = url;
    dialog.showModal();
  }

  // Thumbnails of a tool's images; a click shows one larger.
  function images(urls, title) {
    const strip = h("div", { class: "shots" });
    urls.forEach((url, i) => {
      const name = urls.length > 1 ? `${title} (${i + 1} of ${urls.length})` : title;
      strip.append(h("button", { type: "button", class: "shot", title: `${name}: click to enlarge`,
        "aria-label": `${name}, enlarge`, onclick: (e) => { e.stopPropagation(); openImage(url, name); } },
      h("img", { src: url, alt: name, loading: "lazy" })));
    });
    return strip;
  }

  // ------------------------------------------------------------------
  // message actions
  // ------------------------------------------------------------------
  // ``buttons``: [{kind: "copy", text}] or [{kind: "edit" | "retry", label, title, onclick, cls}]
  function actions(buttons, cls = "") {
    const bar = h("div", { class: `msg-actions ${cls}`.trim() });
    for (const b of buttons) {
      if (!b) continue;
      if (b.kind === "copy") { bar.append(copyButton(b.text, b.title || "Copy as Markdown")); continue; }
      bar.append(h("button", { type: "button", class: `act ${b.cls || ""}`.trim(), title: b.title || b.label,
        "aria-label": b.title || b.label, onclick: (e) => { e.stopPropagation(); b.onclick(); } },
      icon(b.kind), h("span", { class: "act-label", text: b.label })));
    }
    return bar;
  }

  // The form that edits a sent message in place.
  function editForm(text, { onSubmit, onCancel, note }) {
    const area = h("textarea", { class: "edit-input", rows: "3", "aria-label": "Edit your message" });
    area.value = text;
    const submit = () => {
      const value = area.value.trim();
      if (value) onSubmit(value);
    };
    area.addEventListener("keydown", (e) => {
      if (e.key === "Enter" && !e.shiftKey && !e.isComposing) { e.preventDefault(); submit(); }
      if (e.key === "Escape") { e.preventDefault(); e.stopPropagation(); onCancel(); }
    });
    const form = h("div", { class: "edit-form" }, area,
      note ? h("div", { class: "edit-note", text: note }) : null,
      h("div", { class: "edit-buttons" },
        h("button", { type: "button", class: "btn", text: "Cancel", onclick: onCancel }),
        h("button", { type: "button", class: "btn primary", text: "Send", onclick: submit })));
    requestAnimationFrame(() => {
      area.style.height = "auto";
      area.style.height = `${Math.min(area.scrollHeight + 4, 320)}px`;
      area.focus();
      area.setSelectionRange(area.value.length, area.value.length);
    });
    return form;
  }

  window.CopilotTranscript = { copyText, copyButton, decorateCode, images, openImage, actions, editForm };
})();
