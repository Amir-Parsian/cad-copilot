/* CAD Copilot: asking before anything is sent to a remote model service.
 *
 * The server refuses requests that would reach a service the user has not allowed (HTTP 428 with a
 * `consent` object: the service, its host and every kind of data it would receive). app.js's api()
 * then calls CopilotConsent.ask(); if the user allows it, the answer is recorded with POST /api/consent
 * and the request repeated. The server checks again, so skipping this question sends nothing.
 * Settings lists the allowed services (renderSettings), each with a button to withdraw it. */
"use strict";

(() => {
  function el(tag, attrs, ...children) {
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

  let dialog = null;
  let pending = null; // the question on screen: one at a time

  function build() {
    dialog = el("dialog", { id: "consent-dialog", class: "consent-dialog", "aria-labelledby": "consent-title" });
    document.body.append(dialog);
    dialog.addEventListener("cancel", (e) => { e.preventDefault(); answer(false); });
  }

  function answer(ok) {
    if (!pending) return;
    const { resolve } = pending;
    pending = null;
    dialog.close();
    resolve(ok);
  }

  function who(info) {
    return info.label ? `${info.label} (${info.host})` : info.host;
  }

  /** Ask whether data may go to the service in ``info``. Resolves true (allowed) or false. */
  function ask(info) {
    if (!dialog) build();
    if (pending && pending.service === info.service) return pending.promise;
    if (pending) return pending.promise.then(() => ask(info));
    let resolve;
    const promise = new Promise((r) => { resolve = r; });
    pending = { resolve, promise, service: info.service };
    dialog.textContent = "";
    const allow = el("button", { type: "button", class: "btn primary", id: "consent-allow",
      text: `Allow ${info.host}`, onclick: () => answer(true) });
    const deny = el("button", { type: "button", class: "btn", id: "consent-deny", text: "Don't send",
      onclick: () => answer(false) });
    dialog.append(el("div", { class: "consent-body" },
      el("h2", { id: "consent-title", text: "Send data to a model service?" }),
      el("p", {}, "CAD Copilot is about to send data to ", el("strong", { text: who(info) }),
        ", a model service outside this computer. Nothing is sent there until you allow it."),
      el("p", { class: "consent-url muted small", text: info.service }),
      el("p", { text: "It would receive:" }),
      el("ul", { class: "consent-data" }, ...info.data.map((d) => el("li", { text: d }))),
      el("p", { class: "muted small", text: info.not_sent }),
      el("p", { class: "muted small", text: "The service's own terms and privacy policy apply to what it receives. "
        + "You can withdraw this permission in Settings → Behaviour. If what CAD Copilot sends ever changes, "
        + "it asks again." }),
      el("div", { class: "dialog-buttons" }, deny, allow)));
    dialog.showModal();
    deny.focus();
    return promise;
  }

  /** The allowed services in Settings, each with a Withdraw button. ``data``: /api/consent's reply. */
  function renderSettings(container, data, api, toast) {
    if (!container) return;
    container.textContent = "";
    const services = (data && data.services) || [];
    if (!services.length) {
      container.append(el("p", { class: "muted small",
        text: "No model service outside this computer is allowed yet. CAD Copilot asks before it first sends "
          + "anything to one." }));
      return;
    }
    const list = el("ul", { class: "consent-list" });
    for (const s of services) {
      const remove = el("button", { type: "button", class: "btn", text: "Withdraw",
        title: `Stop sending data to ${s.host}; CAD Copilot asks again before the next request`,
        onclick: async () => {
          remove.disabled = true;
          try {
            renderSettings(container, await api("POST", "/api/consent/revoke", { service: s.service }), api, toast);
            toast(`CAD Copilot will ask again before it sends anything to ${s.host}.`, "ok");
          } catch (err) {
            remove.disabled = false;
            toast(`Could not withdraw the permission: ${err.message}`, "error");
          }
        } });
      list.append(el("li", {},
        el("span", { class: "consent-host" }, el("strong", { text: s.label || s.host }),
          el("span", { class: "muted small", text: ` ${s.service}${s.current ? "" : " (asks again: what is sent changed)"}` })),
        remove));
    }
    container.append(list);
  }

  window.CopilotConsent = { ask, renderSettings };
})();
