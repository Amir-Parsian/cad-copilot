/* CAD Copilot: images and PDF drawings attached to chat messages.
 *
 * The user attaches files with the paperclip button, by pasting (an image on the clipboard) or by
 * dropping them on the page. Large photos are scaled down here, with a canvas, before they are
 * uploaded (the server only checks sizes). Each attachment is uploaded right away to
 * POST /api/projects/<id>/attachments; the chat request then names them by id. The transcript shows
 * a message's attachments as thumbnails that open larger. */
"use strict";

(() => {
  const $ = (sel) => document.querySelector(sel);
  const IMAGE_TYPES = ["image/png", "image/jpeg", "image/webp", "image/gif"];
  const PDF = "application/pdf";
  const IMAGE_TYPES_EXT = { "image/png": ".png", "image/jpeg": ".jpg", "image/webp": ".webp", "image/gif": ".gif" };
  const DEFAULT_LIMITS = { max_image_bytes: 3932160, max_image_side: 8000, target_image_side: 2560,
    max_pdf_bytes: 10485760, max_count: 8 };

  let deps = null; // { h, toast, getProject, getProfile, getInfo }
  let items = []; // { key, pid, name, type, size, url, state: "preparing"|"uploading"|"ready"|"error", id, error, progress }
  let waiters = [];
  let seq = 0;
  const els = {};

  const limits = () => Object.assign({}, DEFAULT_LIMITS, (deps && deps.getInfo().attachments) || {});
  const isPdf = (file) => file.type === PDF || /\.pdf$/i.test(file.name || "");
  const isImage = (file) => (file.type || "").startsWith("image/") ||
    /\.(png|jpe?g|webp|gif|bmp|heic|heif|avif|tiff?)$/i.test(file.name || "");
  const accepts = (file) => isPdf(file) || isImage(file);
  const fmtMB = (n) => `${(n / 1048576).toFixed(1)} MB`;
  const attachmentUrl = (pid, id) => `/api/projects/${pid}/attachments/${id}`;

  // ------------------------------------------------------------------
  // preparing and uploading
  // ------------------------------------------------------------------
  function loadImage(blob) {
    return new Promise((resolve, reject) => {
      const url = URL.createObjectURL(blob);
      const img = new Image();
      img.onload = () => { URL.revokeObjectURL(url); resolve(img); };
      img.onerror = () => { URL.revokeObjectURL(url); reject(new Error("this image format cannot be read here")); };
      img.src = url;
    });
  }

  function encode(canvas, type, quality) {
    return new Promise((resolve) => canvas.toBlob(resolve, type, quality));
  }

  function renamed(name, ext) {
    const stem = (name || "image").replace(/\.[^.]*$/, "") || "image";
    return `${stem}${ext}`;
  }

  /** A file as it will be uploaded: images scaled to the target size and re-encoded when needed. */
  async function prepare(file) {
    const lim = limits();
    if (isPdf(file)) {
      if (file.size > lim.max_pdf_bytes) {
        throw new Error(`it is ${fmtMB(file.size)}; PDF documents can be at most ${fmtMB(lim.max_pdf_bytes)}. ` +
          "Attach only the pages that matter, or an image of the drawing.");
      }
      return { blob: file, name: file.name || "document.pdf", type: PDF };
    }
    const img = await loadImage(file);
    const w = img.naturalWidth, h = img.naturalHeight;
    if (!w || !h) throw new Error("the image could not be read");
    const known = IMAGE_TYPES.includes(file.type);
    if (known && Math.max(w, h) <= lim.target_image_side && file.size <= lim.max_image_bytes) {
      return { blob: file, name: file.name || renamed("image", IMAGE_TYPES_EXT[file.type]), type: file.type };
    }
    // scale down (or convert a format the models do not take, such as BMP or HEIC) with a canvas
    let side = Math.min(lim.target_image_side, Math.max(w, h));
    for (let attempt = 0; attempt < 6; attempt += 1) {
      const scale = side / Math.max(w, h);
      const canvas = document.createElement("canvas");
      canvas.width = Math.max(1, Math.round(w * scale));
      canvas.height = Math.max(1, Math.round(h * scale));
      const ctx = canvas.getContext("2d");
      ctx.imageSmoothingQuality = "high";
      ctx.drawImage(img, 0, 0, canvas.width, canvas.height);
      // drawings and screenshots stay sharp as PNG when that is small enough; photos become JPEG
      if (file.type === "image/png" || file.type === "image/gif") {
        const png = await encode(canvas, "image/png");
        if (png && png.size <= lim.max_image_bytes) return { blob: png, name: renamed(file.name, ".png"), type: "image/png" };
      }
      const jpg = await encode(canvas, "image/jpeg", 0.9);
      if (jpg && jpg.size <= lim.max_image_bytes) return { blob: jpg, name: renamed(file.name, ".jpg"), type: "image/jpeg" };
      side = Math.round(side * 0.75);
    }
    throw new Error("it could not be made small enough to send");
  }

  function upload(item, blob) {
    return new Promise((resolve, reject) => {
      const xhr = new XMLHttpRequest();
      xhr.open("POST", `/api/projects/${item.pid}/attachments?name=${encodeURIComponent(item.name)}`);
      xhr.setRequestHeader("X-CAD-Copilot", "1");
      xhr.setRequestHeader("Content-Type", "application/octet-stream");
      xhr.upload.onprogress = (e) => { if (e.lengthComputable) { item.progress = e.loaded / e.total; render(); } };
      xhr.onload = () => {
        let data = null;
        try { data = JSON.parse(xhr.responseText); } catch (_) { /* not JSON */ }
        if (xhr.status >= 200 && xhr.status < 300) resolve(data);
        else reject(new Error((data && data.error) || `upload failed (${xhr.status})`));
      };
      xhr.onerror = () => reject(new Error("the connection to the server failed"));
      xhr.send(blob);
    });
  }

  async function addOne(file, pid) {
    const item = { key: ++seq, pid, name: file.name || "pasted image", type: isPdf(file) ? PDF : (file.type || "image"),
      size: file.size, url: "", state: "preparing", id: "", error: "", progress: 0 };
    items.push(item);
    render();
    try {
      const ready = await prepare(file);
      if (!items.includes(item)) return;
      Object.assign(item, { name: ready.name, type: ready.type, size: ready.blob.size, state: "uploading" });
      if (ready.type !== PDF) item.url = URL.createObjectURL(ready.blob);
      render();
      const meta = await upload(item, ready.blob);
      if (!items.includes(item)) return;
      Object.assign(item, { id: meta.id, state: "ready", pages: meta.pages || 0 });
    } catch (err) {
      if (!items.includes(item)) return;
      Object.assign(item, { state: "error", error: `${item.name}: ${err.message}` });
      deps.toast(item.error, "error", 9000);
    }
    render();
    settle();
  }

  /** Attach files to the next message (the ones that are images or PDFs). */
  function add(files) {
    const project = deps.getProject();
    if (!project) { deps.toast("Open a project first, then attach images.", "error"); return; }
    const lim = limits();
    for (const file of files) {
      if (!accepts(file)) {
        deps.toast(`${file.name}: attach PNG, JPEG, WebP or GIF images, or PDF drawings.`, "error", 8000);
        continue;
      }
      if (items.length >= lim.max_count) {
        deps.toast(`A message can carry at most ${lim.max_count} attachments.`, "error", 8000);
        break;
      }
      addOne(file, project.id);
    }
  }

  function remove(item) {
    items = items.filter((x) => x !== item);
    if (item.url) URL.revokeObjectURL(item.url);
    render();
    settle();
  }

  function clear() {
    for (const item of items) if (item.url) URL.revokeObjectURL(item.url);
    items = [];
    render();
    settle();
  }

  function settle() {
    if (items.some((x) => x.state === "preparing" || x.state === "uploading")) return;
    const w = waiters;
    waiters = [];
    w.forEach((fn) => fn());
  }

  /** The ids to send, once every attachment is uploaded; throws when one failed. */
  async function ready() {
    const project = deps.getProject();
    if (project && items.some((x) => x.pid !== project.id)) clear();
    if (items.some((x) => x.state === "preparing" || x.state === "uploading")) {
      await new Promise((resolve) => waiters.push(resolve));
    }
    if (items.some((x) => x.state === "error")) {
      throw new Error("An attachment could not be uploaded. Remove it (×) and try again.");
    }
    return items.map((x) => x.id);
  }

  /** Files dropped or picked for the project: claims the images and PDFs, returns the others. */
  function claim(files) {
    const mine = [], rest = [];
    for (const f of files) (accepts(f) ? mine : rest).push(f);
    if (mine.length) {
      add(mine);
      const names = mine.map((f) => f.name || "image").join(", ");
      deps.toast(`Attached ${names} to your next message.`, "ok");
      if (els.input) els.input.focus({ preventScroll: true });
    }
    return rest;
  }

  // ------------------------------------------------------------------
  // the tray above the message box
  // ------------------------------------------------------------------
  function warning() {
    const profile = deps.getProfile();
    if (!profile || !items.length) return "";
    const model = profile.model ? ` (${profile.model})` : "";
    if (profile.images === false && items.some((x) => x.type !== PDF)) {
      return `The model of this project${model} cannot see images. Choose a model with vision before sending.`;
    }
    if (profile.pdf === false && items.some((x) => x.type === PDF)) {
      return `The model of this project${model} cannot read PDF files. Attach the drawing as an image ` +
        "(a PNG export or a screenshot), or choose a model that reads PDFs.";
    }
    return "";
  }

  function render() {
    if (!els.tray) return;
    const h = deps.h;
    els.tray.textContent = "";
    els.tray.hidden = !items.length;
    for (const item of items) {
      const label = item.state === "error" ? item.error
        : item.state === "ready" ? `${item.name} (${fmtMB(item.size)})` : `${item.name}: ${item.state}…`;
      const visual = item.url ? h("img", { src: item.url, alt: "" })
        : h("span", { class: "att-doc", text: item.type === PDF ? "PDF" : "IMG" });
      const bar = item.state === "uploading" ? h("span", { class: "att-progress" }) : null;
      if (bar) bar.append(h("span", { class: "att-progress-fill" }));
      const chip = h("li", { class: `att-chip ${item.state}`, title: label },
        visual,
        item.type === PDF ? h("span", { class: "att-name", text: item.name }) : null,
        bar,
        h("button", { type: "button", class: "att-remove", title: `Remove ${item.name}`, "aria-label": `Remove ${item.name}`,
          text: "×", onclick: () => { remove(item); els.input.focus({ preventScroll: true }); } }));
      if (bar) bar.firstChild.style.width = `${Math.round(item.progress * 100)}%`;
      els.tray.append(chip);
    }
    const warn = warning();
    if (warn) els.tray.append(h("li", { class: "att-warning", text: warn }));
  }

  // ------------------------------------------------------------------
  // the transcript
  // ------------------------------------------------------------------
  function openPreview(url, title, ext) {
    const dialog = $("#preview-dialog");
    if (!dialog) { window.open(url, "_blank", "noopener"); return; }
    $("#preview-title").textContent = title;
    const img = $("#preview-img");
    img.alt = title;
    img.src = url;
    const dl = $("#preview-download");
    dl.href = url;
    dl.setAttribute("download", `attachment${ext}`);
    dialog.classList.add("attachment-preview");
    dialog.showModal();
  }

  /** Thumbnails of a message's attachments ([{id, media_type, name?, pages?}]). */
  function thumbs(list) {
    const h = deps.h;
    const project = deps.getProject();
    const box = h("div", { class: "msg-attachments" });
    if (!project) return box;
    list.forEach((a, i) => {
      const url = attachmentUrl(project.id, a.id);
      if (a.media_type === PDF) {
        const pages = a.pages ? ` · ${a.pages} page${a.pages === 1 ? "" : "s"}` : "";
        box.append(h("a", { class: "att-file", href: url, download: a.name || "document.pdf", title: "Download the PDF" },
          h("span", { class: "att-doc", text: "PDF" }), h("span", { text: `${a.name || "document.pdf"}${pages}` })));
      } else {
        const title = list.length > 1 ? `Attached image ${i + 1} of ${list.length}` : "Attached image";
        const ext = IMAGE_TYPES_EXT[a.media_type] || ".png";
        box.append(h("button", { type: "button", class: "att-thumb", title: "Open larger", "aria-label": title,
          onclick: () => openPreview(url, title, ext) }, h("img", { src: url, alt: title, loading: "lazy" })));
      }
    });
    return box;
  }

  // ------------------------------------------------------------------
  // wiring
  // ------------------------------------------------------------------
  function hasText(dt) {
    return [...dt.types].includes("text/plain") && dt.getData("text/plain").trim() !== "";
  }

  function onPaste(e) {
    const dt = e.clipboardData;
    if (!dt || !deps.getProject()) return;
    const files = [...dt.files].filter(accepts);
    // copied spreadsheet cells come as text and a picture of them: paste the text then
    if (!files.length || hasText(dt)) return;
    e.preventDefault();
    add(files.map((f, i) => (f.name && f.name !== "image.png") ? f
      : new File([f], `pasted-image${files.length > 1 ? `-${i + 1}` : ""}.${(f.type.split("/")[1] || "png").replace("jpeg", "jpg")}`,
        { type: f.type })));
  }

  function init(d) {
    deps = d;
    const h = d.h;
    els.input = $("#input");
    const composer = $("#composer");
    if (!composer || !els.input) return;
    els.tray = h("ul", { id: "attach-tray", class: "attach-tray", "aria-label": "Attachments for the next message", hidden: true });
    composer.insertBefore(els.tray, els.input);
    els.file = h("input", { type: "file", id: "attach-input", multiple: true, hidden: true,
      accept: [...IMAGE_TYPES, PDF, ".png,.jpg,.jpeg,.webp,.gif,.pdf"].join(",") });
    els.file.addEventListener("change", () => {
      const files = [...els.file.files];
      els.file.value = "";
      add(files);
    });
    els.button = h("button", { type: "button", id: "attach", class: "btn attach-btn",
      title: "Attach images or PDF drawings (or paste an image, or drop files on the message box)",
      "aria-label": "Attach images or PDF drawings", onclick: () => els.file.click() });
    els.button.innerHTML = '<svg viewBox="0 0 16 16" aria-hidden="true"><path d="M10.5 4.5 5.4 9.6a1.5 1.5 0 0 0 2.1 2.1l5.3-5.3a3 3 0 0 0-4.2-4.2L3.2 7.6a4.5 4.5 0 0 0 6.4 6.4l4.4-4.4"/></svg>';
    // the paperclip sits in the message box's corner (the button row is full in a narrow chat column)
    const wrap = h("div", { class: "input-wrap" });
    els.input.parentNode.insertBefore(wrap, els.input);
    wrap.append(els.input, els.button);
    composer.append(els.file);

    els.input.addEventListener("paste", onPaste);
    document.addEventListener("paste", (e) => {
      const t = e.target;
      if (t === els.input || (t && (t.closest("input, textarea, select, [contenteditable]") || t.closest("dialog")))) return;
      onPaste(e);
    });
    // show where images go while files are dragged over the message box (the page's drop handler takes them)
    let depth = 0;
    const files = (e) => e.dataTransfer && [...e.dataTransfer.types].includes("Files");
    composer.addEventListener("dragenter", (e) => { if (files(e)) { depth += 1; composer.classList.add("drop-target"); } });
    composer.addEventListener("dragleave", () => { depth = Math.max(0, depth - 1); if (!depth) composer.classList.remove("drop-target"); });
    window.addEventListener("drop", () => { depth = 0; composer.classList.remove("drop-target"); }, true);
    const profile = $("#profile");
    if (profile) profile.addEventListener("change", render);
    const preview = $("#preview-dialog");
    if (preview) preview.addEventListener("close", () => preview.classList.remove("attachment-preview"));
  }

  window.CopilotAttachments = {
    init, add, claim, clear, ready, thumbs, render,
    count: () => items.length,
  };
})();
