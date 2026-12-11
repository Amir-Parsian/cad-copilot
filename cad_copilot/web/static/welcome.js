/* CAD Copilot: the first run. A welcome screen with template cards and recorded demos instead of an
 * empty page, template cards in empty projects, a banner on demo projects, and a friendly "connect a
 * model" step when a message is sent before any model is set up.
 *
 * Templates and demos come from GET /api/welcome (web/templates.py, web/demos.py). A template makes a
 * project and puts its starter request in the message box (nothing is sent). A demo plays a recorded
 * conversation in a new project: the tool calls run for real in FreeCAD, only the replies are recorded,
 * so it needs no API key; the page always says so.
 *
 * app.js calls init() with what this needs, renderWelcome() when no project is open, renderStarters()
 * for an empty conversation, projectOpened() for every project it shows and needsModel() / showConnect()
 * before it sends a message. */
"use strict";

(() => {
  let deps = null;
  const data = { templates: [], demos: [], loaded: false, request: null };
  const SVG_NS = "http://www.w3.org/2000/svg";

  // line icons for the template cards (24 x 24, stroked)
  const ICONS = {
    enclosure: '<path d="M4 8.5 12 4l8 4.5v7L12 20l-8-4.5z"/><path d="M4 8.5 12 13l8-4.5M12 13v7"/><path d="M7.5 10.5v4M16.5 10.5v4"/>',
    bracket: '<path d="M5 4h4v11h10v4H5z"/><circle cx="7" cy="8" r="1"/><circle cx="15" cy="17" r="1"/>',
    flange: '<circle cx="12" cy="12" r="8"/><circle cx="12" cy="12" r="3"/><circle cx="12" cy="6.3" r="1"/><circle cx="17" cy="15" r="1"/><circle cx="7" cy="15" r="1"/>',
    shaft: '<path d="M3 10h5v4H3zM8 9h8v6H8zM16 10h5v4h-5z"/>',
    laser: '<rect x="4" y="7" width="16" height="11" rx="2"/><circle cx="8" cy="11" r="1"/><circle cx="16" cy="11" r="1"/><path d="M12 2v6" stroke-dasharray="1.5 1.5"/>',
    drawing: '<rect x="3" y="4" width="18" height="16" rx="1"/><path d="M14 16h7M14 16v4M6 8h6v6H6z"/><path d="M5 16.5h8" stroke-dasharray="1 1"/>',
    step: '<path d="M12 3 20 7.5v9L12 21l-8-4.5v-9z"/><path d="M12 12v9M12 12l8-4.5M12 12 4 7.5"/><path d="M15 3.5h5v5"/>',
    play: '<path d="M8 5.5v13l10-6.5z"/>',
  };

  function icon(name, cls) {
    const svg = document.createElementNS(SVG_NS, "svg");
    svg.setAttribute("viewBox", "0 0 24 24");
    svg.setAttribute("aria-hidden", "true");
    svg.setAttribute("class", cls || "w-icon");
    svg.innerHTML = ICONS[name] || ICONS.step; // constant markup, no user data
    return svg;
  }

  // ------------------------------------------------------------------
  // data
  // ------------------------------------------------------------------
  function load(force) {
    if (data.loaded && !force) return Promise.resolve(data);
    if (data.request) return data.request;
    data.request = deps.api("GET", "/api/welcome").then((res) => {
      data.templates = res.templates || [];
      data.demos = res.demos || [];
      data.loaded = true;
      return data;
    }).catch(() => data).finally(() => { data.request = null; });
    return data.request;
  }

  const demo = (id) => data.demos.find((d) => d.id === id);

  /** Can the open project (or a new one) talk to a model? The same rule as the page's setup banner. */
  function modelReady() {
    const profiles = deps.profiles();
    const list = profiles.profiles || [];
    const p = deps.project();
    const used = p && list.find((x) => x.id === p.profile);
    const def = list.find((x) => x.id === profiles.default);
    return used ? used.ready : (def ? def.ready : list.some((x) => x.ready));
  }

  function demoLabel(d) {
    return d.label === "recorded"
      ? `Recorded demo · replies recorded from ${d.model || "a model"}`
      : "Recorded demo · scripted replies";
  }

  // ------------------------------------------------------------------
  // actions
  // ------------------------------------------------------------------
  let starting = false;

  async function startTemplate(t, sample) {
    if (starting) return;
    starting = true;
    try {
      const res = await deps.api("POST", "/api/welcome/template", { template: t.id, sample: !!sample });
      await deps.loadProjects();
      await deps.openProject(res.project.id);
      deps.input.value = ""; // a new project: the starter request replaces any draft
      deps.writeToCopilot(res.prompt);
      if (res.upload) {
        const kind = res.upload === "dxf" ? "DXF drawing" : "STEP model (or another CAD file)";
        deps.toast(`Add your ${kind} first: Upload… on the right, or drop it on the page. Then adjust the request and press Send.`, "info", 9000);
      } else if (!modelReady()) {
        deps.toast("The request is in the message box. Connect a model to send it (Set up a model, at the top).", "info", 8000);
      }
    } catch (err) {
      deps.toast(err.message, "error");
    } finally {
      starting = false;
    }
  }

  async function playDemo(d, reuse) {
    if (starting) return;
    if (reuse && d.project && (deps.projects() || []).some((p) => p.id === d.project)) {
      await deps.openProject(d.project);
      return;
    }
    starting = true;
    try {
      const res = await deps.api("POST", "/api/welcome/demo", { demo: d.id });
      d.project = res.project.id;
      await deps.loadProjects();
      await deps.openProject(res.project.id); // follows the running turn
    } catch (err) {
      deps.toast(err.message, "error");
    } finally {
      starting = false;
    }
  }

  // ------------------------------------------------------------------
  // the welcome screen (no project open)
  // ------------------------------------------------------------------
  function templateCard(t) {
    const { h } = deps;
    const extra = [];
    if (t.sample) {
      extra.push(h("button", { type: "button", class: "link-btn", text: "Try it with a sample file",
        title: `Start with ${t.sample}, a sample that comes with CAD Copilot`, onclick: () => startTemplate(t, true) }));
    }
    const d = t.demo && demo(t.demo);
    if (d) {
      extra.push(h("button", { type: "button", class: "link-btn", text: "Watch the demo",
        title: `${demoLabel(d)}: ${d.title}`, onclick: () => playDemo(d, false) }));
    }
    return h("li", { class: `tcard${t.enabled ? "" : " off"}` },
      h("button", { type: "button", class: "tcard-main", onclick: () => startTemplate(t, false),
        title: `New project with this request in the message box: “${t.prompt}”` },
        icon(t.icon, "tcard-icon"),
        h("span", { class: "tcard-title", text: t.title }),
        h("span", { class: "tcard-summary", text: t.summary }),
        t.upload ? h("span", { class: "tcard-note", text: t.upload === "dxf" ? "Starts from your DXF" : "Starts from your part" }) : null,
        t.enabled ? null : h("span", { class: "tcard-note warn", text: `Needs ${t.off.join(", ")}, turned off in Settings` })),
      extra.length ? h("div", { class: "tcard-extra" }, ...extra) : null);
  }

  function demoSection() {
    const { h } = deps;
    if (!data.demos.length) return null;
    const [main, ...others] = data.demos;
    const reopen = main.project && (deps.projects() || []).some((p) => p.id === main.project);
    return h("section", { class: "w-demo", "aria-labelledby": "w-demo-title" },
      h("div", { class: "w-demo-text" },
        h("span", { class: "demo-badge" }, icon("play", "badge-icon"), document.createTextNode("Recorded demo · no API key needed")),
        h("h2", { id: "w-demo-title", text: `See it work: ${main.title.toLowerCase()}` }),
        h("p", { text: main.summary }),
        h("p", { class: "muted small", text: "A recorded demo: the copilot's replies are scripted and replayed, while the CAD tools and FreeCAD run for real on this computer. You get a real model to orbit, measure, change with the toolbar and download." }),
        h("div", { class: "w-demo-actions" },
          h("button", { type: "button", class: "btn primary", id: "w-sample", onclick: () => playDemo(main, true) },
            icon("play", "btn-icon"), document.createTextNode(reopen ? "Open sample project" : "Open sample project · watch it being built")),
          others.length ? h("span", { class: "muted small", text: "More demos:" }) : null,
          ...others.map((d) => h("button", { type: "button", class: "btn", title: `${demoLabel(d)}: ${d.summary}`,
            text: d.title, onclick: () => playDemo(d, false) })))));
  }

  function renderWelcome() {
    if (!deps) return;
    const { h } = deps;
    const root = deps.emptyRoot;
    let box = root.querySelector(".welcome");
    if (!box) {
      box = h("div", { class: "welcome" });
      root.append(box);
      root.classList.add("has-welcome");
    }
    const build = () => {
      box.textContent = "";
      const ready = modelReady();
      const blank = deps.newProjectButton;
      box.append(
        h("header", { class: "w-head" },
          h("h1", { text: "Welcome to CAD Copilot" }),
          h("p", { class: "muted", text: "Describe a part in plain words, and the copilot builds or changes it with FreeCAD, one undoable step at a time. Upload STEP, IGES, STL, FreeCAD, DXF or SVG files to work on your own parts." })),
        demoSection() || document.createTextNode(""),
        h("section", { class: "w-templates", "aria-labelledby": "w-templates-title" },
          h("h2", { id: "w-templates-title", text: "Start from a template" }),
          h("p", { class: "muted small", text: "Each makes a project and writes a starter request in the message box, for you to adjust and send." }),
          h("ul", { class: "tcards" }, ...data.templates.map(templateCard))),
        h("footer", { class: "w-foot" },
          blank || null,
          ready ? h("span", { class: "muted small", text: "Your model is set up: templates are ready to send." })
            : h("span", { class: "w-connect" },
              h("span", { class: "muted small", text: "Templates need a model to answer; the demos don't." }),
              h("button", { type: "button", class: "btn", text: "Connect a model", onclick: () => deps.openSettings() }))));
      if (blank) blank.textContent = "+ Blank project";
    };
    build();
    load(false).then(build);
  }

  // ------------------------------------------------------------------
  // an empty conversation: template cards as starters
  // ------------------------------------------------------------------
  function renderStarters(container, hasFiles) {
    if (!deps || hasFiles) return false;
    const { h } = deps;
    const card = h("div", { class: "hint-card starters" });
    const fill = () => {
      card.textContent = "";
      const items = data.templates.filter((t) => t.enabled);
      if (!items.length) { card.remove(); return; }
      card.append(
        h("div", { text: "Upload a CAD file on the right, or ask the copilot to build something. Start from one of these requests (it goes into the message box for you to edit):" }),
        h("ul", { class: "starter-list" }, ...items.map((t) => h("li", {},
          h("button", { type: "button", class: "starter", title: t.prompt, onclick: () => {
            deps.writeToCopilot(t.prompt);
            if (t.upload) deps.toast(`Add your ${t.upload === "dxf" ? "DXF drawing" : "part"} first (Upload… on the right), then send.`, "info", 7000);
          } }, icon(t.icon, "starter-icon"), h("span", { text: t.title }))))));
      const d = data.demos[0];
      if (d) {
        card.append(h("div", { class: "small" }, document.createTextNode("New here? "),
          h("button", { type: "button", class: "link-btn", text: `Watch a recorded demo (${d.title.toLowerCase()})`, onclick: () => playDemo(d, true) }),
          document.createTextNode(" — no API key needed.")));
      }
    };
    container.append(card);
    if (data.loaded) fill();
    else {
      card.append(h("div", { text: "Upload a CAD file on the right, or ask the copilot to build something." }));
      load(false).then(() => { if (card.isConnected) fill(); });
    }
    return true;
  }

  // ------------------------------------------------------------------
  // demo projects: say what they are
  // ------------------------------------------------------------------
  const dismissKey = (pid) => `cad-copilot.demo-banner.${pid}`;

  function projectOpened(p) {
    if (!deps) return;
    const { h } = deps;
    const anchor = deps.bannerAnchor; // the banner goes right above it, across the project
    const old = document.querySelector(".demo-banner");
    if (old) old.remove();
    if (!p || !p.demo) return;
    let dismissed = false;
    try { dismissed = localStorage.getItem(dismissKey(p.id)) === "1"; } catch (_) { /* ignore */ }
    const build = () => {
      const d = demo(p.demo) || { label: "scripted", title: p.name };
      const ready = modelReady();
      const banner = h("div", { class: `demo-banner${dismissed ? " folded" : ""}`, role: "note" },
        h("span", { class: "demo-badge" }, icon("play", "badge-icon"), document.createTextNode(demoLabel(d))),
        h("span", { class: "demo-text", text: dismissed ? "" : (
          "The copilot's replies to the first requests were replayed from a recording; the tool calls ran for real "
          + "in FreeCAD, so this is real geometry to orbit, measure, change and download. "
          + (ready ? "Your next messages go to your own model." : "Connect a model to continue with your own requests.")) }),
        !ready ? h("button", { type: "button", class: "btn", text: "Connect a model", onclick: () => deps.openSettings() }) : null,
        h("button", { type: "button", class: "icon-btn", text: dismissed ? "More" : "Hide",
          "aria-label": dismissed ? "Show what a recorded demo is" : "Fold this note", onclick: () => {
            dismissed = !dismissed;
            try { localStorage.setItem(dismissKey(p.id), dismissed ? "1" : "0"); } catch (_) { /* ignore */ }
            const cur = document.querySelector(".demo-banner");
            if (cur) cur.replaceWith(build());
          } }));
      return banner;
    };
    anchor.before(build());
    if (!data.loaded) load(false).then(() => {
      const cur = document.querySelector(".demo-banner");
      if (cur && deps.project() && deps.project().id === p.id) cur.replaceWith(build());
    });
  }

  // ------------------------------------------------------------------
  // sending without a model: a friendly next step instead of an error
  // ------------------------------------------------------------------
  function needsModel() {
    return !!deps && !modelReady();
  }

  async function useOllama(profile) {
    const p = deps.project();
    if (!p) return;
    try {
      await deps.api("PATCH", `/api/projects/${p.id}`, { profile: profile.id });
      await deps.openProject(p.id);
      deps.toast(`This project now uses ${profile.name}. Start Ollama (ollama serve) and pull the model first: ollama pull ${profile.model}`, "ok", 10000);
    } catch (err) {
      deps.toast(err.message, "error");
    }
  }

  function showConnect() {
    if (!deps) return;
    const { h } = deps;
    const t = deps.transcript;
    const old = t.querySelector(".connect-card");
    if (old) old.remove();
    const hint = t.querySelector(".hint-card");
    if (hint) hint.remove();
    const ollama = (deps.profiles().profiles || []).find((x) => x.kind === "openai" && /ollama/i.test(`${x.name} ${x.id}`) && x.ready);
    const d = data.demos[0];
    const card = h("section", { class: "connect-card", role: "region", "aria-labelledby": "connect-title" },
      h("h3", { id: "connect-title", text: "Connect a model to chat" }),
      h("p", { text: "The copilot needs an AI model to answer; your message stays in the box until then. Everything else works without one: the 3D view, the toolbar, properties and downloads." }),
      h("div", { class: "connect-options" },
        h("div", { class: "connect-option" },
          h("strong", { text: "A cloud model" }),
          h("span", { text: "Claude, OpenAI, Gemini, OpenRouter, Groq, Mistral and more: paste an API key in Settings." }),
          h("button", { type: "button", class: "btn primary", text: "Open Settings", onclick: () => deps.openSettings() })),
        h("div", { class: "connect-option" },
          h("strong", { text: "Free and local: Ollama" }),
          h("span", {}, document.createTextNode("No key, and nothing leaves your computer. Install Ollama (ollama.com), run "),
            h("code", { text: `ollama pull ${ollama ? ollama.model : "qwen3:14b"}` }),
            document.createTextNode(" (or another model with tool calling) and use it here.")),
          ollama
            ? h("button", { type: "button", class: "btn", text: "Use Ollama for this project", onclick: () => useOllama(ollama) })
            : h("button", { type: "button", class: "btn", text: "Add Ollama in Settings", onclick: () => deps.openSettings() })),
        d ? h("div", { class: "connect-option" },
          h("strong", { text: "Just looking?" }),
          h("span", { text: `Watch a recorded demo: replayed replies, real CAD work.` }),
          h("button", { type: "button", class: "btn", text: "Watch a demo", onclick: () => playDemo(d, false) })) : null));
    t.append(card);
    card.scrollIntoView({ block: "nearest", behavior: "smooth" });
    const first = card.querySelector("button");
    if (first) first.focus({ preventScroll: true });
  }

  /** A refused message: true if it was about the missing model (the card says what to do). */
  function refused(message) {
    if (!/API key|No model is set up/i.test(message || "")) return false;
    showConnect();
    return true;
  }

  function init(dependencies) {
    deps = dependencies;
    const open = document.getElementById("welcome-open");
    if (open) open.addEventListener("click", () => deps.showWelcome());
    load(false);
  }

  function refresh() {
    return load(true);
  }

  window.CopilotWelcome = { init, renderWelcome, renderStarters, projectOpened, needsModel, showConnect, refused, refresh };
})();
