/* CAD Copilot 3D viewer: WebGL (1.0) without libraries, so the page keeps its strict CSP.
 *
 * Draws the scene from GET /api/projects/<id>/mesh (see cad_copilot/scene/model.py): shaded faces
 * with edges, orthographic camera, orbit / pan / zoom, FreeCAD's standard views, and picking of faces
 * and edges through an ID buffer (every face and edge is drawn in a unique colour off screen; the
 * pixel under the cursor names it).
 *
 * Camera conventions match cad_copilot/scene/raster.py: "direction" points from the model towards
 * the eye, "height" is the visible height in mm, front looks along +Y, top down -Z, iso from (+X,-Y,+Z).
 */
"use strict";

(() => {
  const VIEWS = {
    iso: [[1, -1, 1], [0, 0, 1]],
    front: [[0, -1, 0], [0, 0, 1]],
    back: [[0, 1, 0], [0, 0, 1]],
    top: [[0, 0, 1], [0, 1, 0]],
    bottom: [[0, 0, -1], [0, 1, 0]],
    left: [[-1, 0, 0], [0, 0, 1]],
    right: [[1, 0, 0], [0, 0, 1]],
  };
  // FreeCAD's keyboard shortcuts for the standard views
  const VIEW_KEYS = { 0: "iso", 1: "front", 2: "top", 3: "right", 4: "back", 5: "bottom", 6: "left" };

  const COLORS = {
    edge: [0.11, 0.12, 0.15],
    hover: [0.96, 0.85, 0.18], // FreeCAD's pre-selection yellow
    selected: [0.16, 0.72, 0.24], // and its selection green
    changed: [0.18, 0.44, 0.87],
    marked: [0.95, 0.33, 0.15], // faces and edges a manufacturability check points at (setMarks)
    light: { top: [0.87, 0.9, 0.94], bottom: [0.97, 0.98, 0.99] },
    dark: { top: [0.1, 0.11, 0.14], bottom: [0.2, 0.22, 0.27] },
  };
  const NO_WEBGL = "The 3D view needs WebGL, which is not available or is turned off here. Everything else works.";
  const FLASH_MS = 2600;
  const PICK_RADIUS = 6; // CSS pixels around the cursor in which edges win over faces

  // ------------------------------------------------------------------ vector maths
  const sub = (a, b) => [a[0] - b[0], a[1] - b[1], a[2] - b[2]];
  const add = (a, b) => [a[0] + b[0], a[1] + b[1], a[2] + b[2]];
  const scale = (a, s) => [a[0] * s, a[1] * s, a[2] * s];
  const dot = (a, b) => a[0] * b[0] + a[1] * b[1] + a[2] * b[2];
  const cross = (a, b) => [a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]];
  const len = (a) => Math.hypot(a[0], a[1], a[2]);
  const norm = (a) => { const l = len(a) || 1; return [a[0] / l, a[1] / l, a[2] / l]; };
  const lerp = (a, b, t) => [a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t, a[2] + (b[2] - a[2]) * t];

  function rotate(v, axis, angle) { // Rodrigues
    const k = norm(axis);
    const c = Math.cos(angle);
    const s = Math.sin(angle);
    const kv = cross(k, v);
    const kd = dot(k, v) * (1 - c);
    return [v[0] * c + kv[0] * s + k[0] * kd, v[1] * c + kv[1] * s + k[1] * kd, v[2] * c + kv[2] * s + k[2] * kd];
  }

  function basis(cam) { // right, up, forward (into the scene)
    const f = norm(scale(cam.direction, -1));
    let r = cross(f, cam.up);
    if (len(r) < 1e-6) {
      for (const alt of [[0, 0, 1], [0, 1, 0], [1, 0, 0]]) { r = cross(f, alt); if (len(r) > 1e-6) break; }
    }
    r = norm(r);
    return [r, cross(r, f), f];
  }

  function multiply(a, b) { // column-major 4x4
    const o = new Float32Array(16);
    for (let c = 0; c < 4; c++) {
      for (let r = 0; r < 4; r++) {
        let s = 0;
        for (let k = 0; k < 4; k++) s += a[k * 4 + r] * b[c * 4 + k];
        o[c * 4 + r] = s;
      }
    }
    return o;
  }

  function decode(text, Type) {
    if (!text) return new Type(0);
    const bin = atob(text);
    const bytes = new Uint8Array(bin.length);
    for (let i = 0; i < bin.length; i++) bytes[i] = bin.charCodeAt(i);
    return new Type(bytes.buffer);
  }

  // ------------------------------------------------------------------ shaders
  const VS_SURFACE = `
    attribute vec3 a_pos; attribute vec3 a_nrm;
    uniform mat4 u_mvp; uniform mat4 u_view;
    varying vec3 v_nrm; varying vec3 v_vpos;
    void main() {
      gl_Position = u_mvp * vec4(a_pos, 1.0);
      v_nrm = mat3(u_view) * a_nrm;
      v_vpos = (u_view * vec4(a_pos, 1.0)).xyz;
    }`;
  const FS_SURFACE = (derivatives) => `
    ${derivatives ? "#extension GL_OES_standard_derivatives : enable" : ""}
    precision highp float;
    uniform vec3 u_color; uniform float u_opacity; uniform float u_flat;
    uniform vec3 u_tint; uniform float u_tint_amount;
    varying vec3 v_nrm; varying vec3 v_vpos;
    void main() {
      vec3 n = normalize(v_nrm);
      ${derivatives ? "if (u_flat > 0.5) n = normalize(cross(dFdx(v_vpos), dFdy(v_vpos)));" : ""}
      if (n.z < 0.0) n = -n; // two-sided: light the side we see
      vec3 l = normalize(vec3(-0.28, 0.42, 1.0));
      float diffuse = max(dot(n, l), 0.0);
      float spec = pow(max(dot(n, normalize(l + vec3(0.0, 0.0, 1.0))), 0.0), 48.0) * 0.18;
      vec3 c = u_color * (0.32 + 0.68 * diffuse) + vec3(spec);
      gl_FragColor = vec4(mix(c, u_tint, u_tint_amount), u_opacity);
    }`;
  const VS_LINE = `
    attribute vec3 a_pos;
    uniform mat4 u_mvp; uniform vec2 u_offset;
    void main() {
      gl_Position = u_mvp * vec4(a_pos, 1.0);
      gl_Position.xy += u_offset * gl_Position.w;
    }`;
  const FS_COLOR = `
    precision mediump float;
    uniform vec3 u_color; uniform float u_opacity;
    void main() { gl_FragColor = vec4(u_color, u_opacity); }`;
  const VS_ID = `
    attribute vec3 a_pos; attribute vec4 a_id;
    uniform mat4 u_mvp;
    varying vec4 v_id;
    void main() { gl_Position = u_mvp * vec4(a_pos, 1.0); v_id = a_id; }`;
  const FS_ID = `
    precision mediump float;
    varying vec4 v_id;
    void main() { gl_FragColor = v_id; }`;
  const VS_BACKGROUND = `
    attribute vec2 a_xy; varying float v_t;
    void main() { gl_Position = vec4(a_xy, 0.0, 1.0); v_t = a_xy.y * 0.5 + 0.5; }`;
  const FS_BACKGROUND = `
    precision mediump float;
    uniform vec3 u_top; uniform vec3 u_bottom; varying float v_t;
    void main() { gl_FragColor = vec4(mix(u_bottom, u_top, v_t), 1.0); }`;

  const ATTR = { a_pos: 0, a_nrm: 1, a_id: 2, a_xy: 0 };

  // ------------------------------------------------------------------ the viewer
  class Viewer {
    constructor(container, options = {}) {
      this.container = container;
      this.options = options;
      this.objects = [];
      this.hidden = new Set();
      this.showEdges = true;
      // object name -> {label, elements: Set, points: Map(face -> [x, y, z] clicked)}; no elements: the whole object
      this.selected = new Map();
      this.picks = []; // [object name, element or null] in the order they were picked (see current())
      this.hover = 0;
      this.hoverName = null; // an object highlighted from outside the view (the design tree)
      this.marks = new Map(); // object name -> Set of faces / edges shown in COLORS.marked (none: the whole object)
      this.flash = new Map(); // object name -> start time
      this.camera = null;
      this.anim = null;
      this.pickDirty = true;
      this.frame = 0;
      this.data = null;

      this.canvas = document.createElement("canvas");
      this.canvas.className = "viewer-canvas";
      this.canvas.tabIndex = 0;
      this.canvas.setAttribute("aria-label",
        "3D view of the model. Drag to orbit, right-drag to pan, scroll to zoom, click to select faces and edges "
        + "and see their properties.");
      this.message = document.createElement("div");
      this.message.className = "viewer-message";
      this.message.hidden = true;
      this.label = document.createElement("div");
      this.label.className = "viewer-label";
      this.label.hidden = true;
      this.note = document.createElement("div");
      this.note.className = "viewer-note";
      this.note.hidden = true;
      container.append(this.canvas, this.message, this.label, this.note);

      this.dark = window.matchMedia ? window.matchMedia("(prefers-color-scheme: dark)") : null;
      if (this.dark && this.dark.addEventListener) this.dark.addEventListener("change", () => this.render());

      this.initGL();
      this.wireInput();
      this.resizeObserver = new ResizeObserver(() => this.resize());
      this.resizeObserver.observe(container);
      this.resize();
    }

    // -------------------------------------------------------------- WebGL setup
    initGL() {
      const gl = this.canvas.getContext("webgl", { antialias: true, alpha: false, premultipliedAlpha: false })
        || this.canvas.getContext("experimental-webgl", { antialias: true, alpha: false });
      this.gl = gl;
      if (!gl) {
        this.showMessage(NO_WEBGL);
        return;
      }
      this.uint32 = !!gl.getExtension("OES_element_index_uint");
      this.derivatives = !!gl.getExtension("OES_standard_derivatives");
      this.programs = {
        surface: this.program(VS_SURFACE, FS_SURFACE(this.derivatives)),
        line: this.program(VS_LINE, FS_COLOR),
        id: this.program(VS_ID, FS_ID),
        background: this.program(VS_BACKGROUND, FS_BACKGROUND),
      };
      this.quad = this.buffer(gl.ARRAY_BUFFER, new Float32Array([-1, -1, 3, -1, -1, 3]));
      this.pick = null;
      if (!this.listeningForLoss) {
        this.listeningForLoss = true;
        this.canvas.addEventListener("webglcontextlost", (e) => { e.preventDefault(); this.lost = true; });
        this.canvas.addEventListener("webglcontextrestored", () => {
          this.lost = false;
          this.initGL();
          if (this.data) this.load(this.data, { keepCamera: true });
        });
      }
    }

    program(vs, fs) {
      const gl = this.gl;
      const compile = (type, src) => {
        const s = gl.createShader(type);
        gl.shaderSource(s, src);
        gl.compileShader(s);
        if (!gl.getShaderParameter(s, gl.COMPILE_STATUS)) throw new Error(gl.getShaderInfoLog(s));
        return s;
      };
      const p = gl.createProgram();
      gl.attachShader(p, compile(gl.VERTEX_SHADER, vs));
      gl.attachShader(p, compile(gl.FRAGMENT_SHADER, fs));
      for (const [name, loc] of Object.entries(ATTR)) gl.bindAttribLocation(p, loc, name);
      gl.linkProgram(p);
      if (!gl.getProgramParameter(p, gl.LINK_STATUS)) throw new Error(gl.getProgramInfoLog(p));
      const uniforms = {};
      const n = gl.getProgramParameter(p, gl.ACTIVE_UNIFORMS);
      for (let i = 0; i < n; i++) {
        const info = gl.getActiveUniform(p, i);
        uniforms[info.name] = gl.getUniformLocation(p, info.name);
      }
      return { p, u: uniforms };
    }

    buffer(target, data) {
      const gl = this.gl;
      const b = gl.createBuffer();
      gl.bindBuffer(target, b);
      gl.bufferData(target, data, gl.STATIC_DRAW);
      return b;
    }

    // -------------------------------------------------------------- scene
    /** Show a /mesh payload. Keeps the camera unless this is the first model (or keepCamera is false). */
    load(data, opts = {}) {
      const gl = this.gl;
      const previous = new Map(this.objects.map((o) => [o.name, o.key]));
      const firstModel = !this.objects.length;
      this.disposeObjects();
      this.data = data;
      if (!gl) { this.showMessage(NO_WEBGL); return; }  // not "Loading…" for ever
      if (this.lost) return;
      if (!this.uint32 && (data.objects || []).some((o) => o.triangles * 3 > 65535)) {
        this.showMessage("This browser's WebGL cannot draw models this large.");
        return;
      }
      let nextId = 1;
      this.pickTable = [null];
      for (const src of data.objects || []) {
        const o = {
          name: src.name, label: src.label, type: src.type, kind: src.kind, key: src.key,
          color: src.color, opacity: src.opacity, faces: src.faces, edges: src.edges,
        };
        const pos = decode(src.positions, Float32Array);
        const idx = decode(src.indices, Uint32Array);
        o.faceTris = decode(src.face_tris, Uint32Array);
        const faceVerts = decode(src.face_verts, Uint32Array);
        const edgePos = decode(src.edge_positions, Float32Array);
        const edgeVerts = decode(src.edge_verts, Uint32Array);
        o.positions = pos;
        o.indices = idx;
        o.edgePositions = edgePos;
        o.edgeVerts = edgeVerts;
        o.triCount = idx.length / 3;
        o.indexType = this.uint32 ? gl.UNSIGNED_INT : gl.UNSIGNED_SHORT;
        o.indexSize = this.uint32 ? 4 : 2;

        // picking ids: one per face (or one for a whole mesh) and one per edge
        const ids = new Uint8Array((pos.length / 3) * 4);
        o.faceBase = nextId;
        if (o.kind === "mesh" || !o.faceTris.length) {
          fillId(ids, 0, pos.length / 3, nextId);
          this.pickTable.push({ obj: o, kind: "object", index: -1 });
          nextId += 1;
        } else {
          for (let f = 0; f < o.faces; f++) {
            fillId(ids, faceVerts[f], faceVerts[f + 1], nextId + f);
            this.pickTable.push({ obj: o, kind: "face", index: f });
          }
          nextId += o.faces;
        }
        // edges: polylines -> line segments
        let segments = 0;
        for (let e = 0; e < o.edges; e++) segments += Math.max(0, edgeVerts[e + 1] - edgeVerts[e] - 1);
        const lineIdx = new Uint32Array(segments * 2);
        o.edgeSegs = new Uint32Array(o.edges + 1);
        const edgeIds = new Uint8Array((edgePos.length / 3) * 4);
        o.edgeBase = nextId;
        let s = 0;
        for (let e = 0; e < o.edges; e++) {
          o.edgeSegs[e] = s;
          for (let i = edgeVerts[e]; i + 1 < edgeVerts[e + 1]; i++) { lineIdx[s * 2] = i; lineIdx[s * 2 + 1] = i + 1; s++; }
          fillId(edgeIds, edgeVerts[e], edgeVerts[e + 1], nextId + e);
          this.pickTable.push({ obj: o, kind: "edge", index: e });
        }
        o.edgeSegs[o.edges] = s;
        nextId += o.edges;

        const indexData = this.uint32 ? idx : Uint16Array.from(idx);
        const lineData = this.uint32 ? lineIdx : Uint16Array.from(lineIdx);
        o.gl = {
          pos: this.buffer(gl.ARRAY_BUFFER, pos),
          nrm: this.buffer(gl.ARRAY_BUFFER, vertexNormals(pos, idx)),
          id: this.buffer(gl.ARRAY_BUFFER, ids),
          idx: this.buffer(gl.ELEMENT_ARRAY_BUFFER, indexData),
          epos: edgePos.length ? this.buffer(gl.ARRAY_BUFFER, edgePos) : null,
          eid: edgePos.length ? this.buffer(gl.ARRAY_BUFFER, edgeIds) : null,
          eidx: lineIdx.length ? this.buffer(gl.ELEMENT_ARRAY_BUFFER, lineData) : null,
        };
        this.objects.push(o);
      }
      const b = data.bounds;
      this.bounds = b ? { min: [b[0], b[1], b[2]], max: [b[3], b[4], b[5]] } : null;

      // Picked faces and edges of objects that changed (or vanished) are dropped, and so are whole
      // objects that were shown and are gone. Whole objects that are not shown (a sketch or a feature
      // picked in the design tree) stay; the page drops them when they leave the document.
      const byName = new Map(this.objects.map((o) => [o.name, o]));
      let selectionChanged = false;
      for (const [name, s] of [...this.selected]) {
        const o = byName.get(name);
        const keep = s.elements.size ? o && previous.get(name) === o.key : o || !previous.has(name);
        if (!keep) { this.selected.delete(name); selectionChanged = true; }
      }
      for (const name of [...this.hidden]) if (!byName.has(name)) this.hidden.delete(name);
      if (opts.highlightChanges && previous.size) {
        const now = performance.now();
        for (const o of this.objects) if (previous.get(o.name) !== o.key) this.flash.set(o.name, now);
      }
      this.hover = 0;
      this.label.hidden = true;
      if (!this.objects.length) {
        this.showMessage(data.skipped && data.skipped.length
          ? `Nothing could be shown: ${data.skipped.map((s) => `${s.label} (${s.reason})`).join("; ")}`
          : "No model yet. Upload a CAD file or ask the copilot to build something.");
      } else {
        this.hideMessage();
      }
      const notes = [];
      if (data.coarsened) notes.push("Simplified: the model is shown with a coarser tessellation.");
      if (this.objects.length && data.skipped && data.skipped.length) {
        notes.push(`Not shown: ${data.skipped.map((s) => s.label).join(", ")}`);
      }
      this.note.textContent = notes.join(" ");
      this.note.title = (data.skipped || []).map((s) => `${s.label}: ${s.reason}`).join("\n");
      this.note.hidden = !notes.length;

      if (!this.camera || firstModel || opts.keepCamera === false) {
        this.camera = this.fitted(VIEWS.iso[0], VIEWS.iso[1]);
        this.fitPending = this.canvas.clientWidth < 16 || this.canvas.clientHeight < 16; // hidden: fit when shown
      }
      this.pickDirty = true;
      if (selectionChanged) this.emitSelection();
      this.render();
    }

    clear() {
      this.disposeObjects();
      this.data = null;
      this.camera = null;
      this.selected.clear();
      this.picks = [];
      this.hidden.clear();
      this.flash.clear();
      this.marks.clear();
      this.hoverName = null;
      this.note.hidden = true;
      this.label.hidden = true;
      this.render();
    }

    disposeObjects() {
      const gl = this.gl;
      if (gl && !this.lost) {
        for (const o of this.objects) for (const b of Object.values(o.gl || {})) if (b) gl.deleteBuffer(b);
      }
      this.objects = [];
      this.pickTable = [null];
    }

    showMessage(text, loading = false) {
      this.message.textContent = text;
      this.message.classList.toggle("loading", loading);
      this.message.hidden = false;
    }

    hideMessage() { this.message.hidden = true; }

    /** Shown objects, for the object list: [{name, label, color, visible}]. */
    list() {
      return this.objects.map((o) => ({ name: o.name, label: o.label, color: o.color, visible: !this.hidden.has(o.name),
        type: o.type, kind: o.kind }));
    }

    setVisible(name, visible) {
      if (visible) this.hidden.delete(name); else this.hidden.add(name);
      this.pickDirty = true;
      this.render();
    }

    setEdges(on) {
      this.showEdges = !!on;
      this.pickDirty = true;
      this.render();
    }

    // -------------------------------------------------------------- camera
    /** A camera looking along a direction with the visible objects fitted into the view.
     *  ``points(fn)`` calls fn(array, i) for each point to fit instead (see fitSelection). */
    fitted(direction, up, aspect, points) {
      const cam = { direction: norm(direction), up: norm(up), center: [0, 0, 0], height: 100 };
      const [r, u] = basis(cam);
      let x0 = Infinity; let x1 = -Infinity; let y0 = Infinity; let y1 = -Infinity;
      const each = points || ((fn) => {
        for (const o of this.objects) {
          if (this.hidden.has(o.name)) continue;
          for (const pts of [o.positions, o.edgePositions]) for (let i = 0; i < pts.length; i += 3) fn(pts, i);
        }
      });
      each((pts, i) => {
        const x = pts[i] * r[0] + pts[i + 1] * r[1] + pts[i + 2] * r[2];
        const y = pts[i] * u[0] + pts[i + 1] * u[1] + pts[i + 2] * u[2];
        if (x < x0) x0 = x; if (x > x1) x1 = x;
        if (y < y0) y0 = y; if (y > y1) y1 = y;
      });
      if (x0 > x1) return points ? null : cam;
      const a = aspect || this.aspect();
      cam.center = add(scale(r, (x0 + x1) / 2), scale(u, (y0 + y1) / 2));
      if (this.bounds) { // keep the centre's depth inside the model
        const mid = scale(add(this.bounds.min, this.bounds.max), 0.5);
        const f = norm(scale(cam.direction, -1));
        cam.center = add(cam.center, scale(f, dot(mid, f) - dot(cam.center, f)));
      }
      // a single edge or a small face still shows some of what is around it
      const floor = points && this.bounds ? len(sub(this.bounds.max, this.bounds.min)) * 0.08 : 1e-3;
      cam.height = Math.max(y1 - y0, (x1 - x0) / a, floor) * 1.12;
      return cam;
    }

    /** Zoom to the selected objects, faces and edges that are shown (or to ``items``, a Map like
     *  ``selected``, seen from ``direction``). False when none of them is. */
    fitSelection(items, direction) {
      if (!this.camera) return false;
      const byName = new Map(this.objects.map((o) => [o.name, o]));
      const parts = [];
      for (const [name, s] of items || this.selected) {
        const o = byName.get(name);
        if (!o || this.hidden.has(name)) continue;
        if (!s.elements.size) { parts.push([o.positions, 0, o.positions.length / 3], [o.edgePositions, 0, o.edgePositions.length / 3]); continue; }
        for (const el of s.elements) {
          const n = Number(el.replace(/^\D+/, "")) - 1;
          if (el.startsWith("Face") && n < o.faces) {
            for (let t = o.faceTris[n] * 3; t < o.faceTris[n + 1] * 3; t++) parts.push([o.positions, o.indices[t], o.indices[t] + 1]);
          } else if (el.startsWith("Edge") && n < o.edges) {
            parts.push([o.edgePositions, o.edgeVerts[n], o.edgeVerts[n + 1]]);
          }
        }
      }
      const cam = this.fitted(direction || this.camera.direction, basis(this.camera)[1], null, (fn) => {
        for (const [pts, from, to] of parts) for (let v = from; v < to; v++) fn(pts, v * 3);
      });
      if (!cam) return false;
      this.animateTo(cam);
      return true;
    }

    aspect() { return this.canvas.width && this.canvas.height ? this.canvas.width / this.canvas.height : 1; }

    /** The camera as sent with chat messages (tools/view_tools.py uses it for the "current" view). */
    cameraState() {
      if (!this.camera) return null;
      const c = this.camera;
      return { direction: [...c.direction], up: basis(c)[1], center: [...c.center], height: c.height };
    }

    setView(name, fit = true) {
      if (!this.camera) return;
      if (name === "fit" || !VIEWS[name]) {
        this.animateTo(this.fitted(this.camera.direction, basis(this.camera)[1]));
        return;
      }
      const [direction, up] = VIEWS[name];
      const target = fit ? this.fitted(direction, up)
        : { direction: norm(direction), up, center: this.camera.center, height: this.camera.height };
      this.animateTo(target);
    }

    fit() { this.setView("fit"); }

    animateTo(target) {
      const from = { ...this.camera, up: basis(this.camera)[1] };
      if (dot(from.direction, target.direction) < -0.98) { // opposite: no sensible path, jump
        this.camera = target;
        this.pickDirty = true;
        this.render();
        return;
      }
      this.anim = { from, to: target, start: performance.now(), duration: 280 };
      this.render();
    }

    stepAnimation(now) {
      const a = this.anim;
      let t = Math.min(1, (now - a.start) / a.duration);
      t = t * t * (3 - 2 * t);
      const direction = norm(lerp(a.from.direction, a.to.direction, t));
      let up = lerp(a.from.up, a.to.up, t);
      up = sub(up, scale(direction, dot(up, direction)));
      this.camera = {
        direction,
        up: len(up) > 1e-6 ? norm(up) : a.to.up,
        center: lerp(a.from.center, a.to.center, t),
        height: a.from.height + (a.to.height - a.from.height) * t,
      };
      this.pickDirty = true;
      if (t >= 1) { this.camera = a.to; this.anim = null; }
    }

    matrices() {
      const c = this.camera;
      const [r, u, f] = basis(c);
      let radius = 1;
      let mid = c.center;
      if (this.bounds) {
        mid = scale(add(this.bounds.min, this.bounds.max), 0.5);
        radius = Math.max(len(sub(this.bounds.max, this.bounds.min)) / 2, 1e-3);
      }
      const dist = radius * 4 + Math.abs(dot(sub(mid, c.center), f));
      const eye = add(c.center, scale(f, -dist));
      const view = new Float32Array([
        r[0], u[0], -f[0], 0, r[1], u[1], -f[1], 0, r[2], u[2], -f[2], 0,
        -dot(r, eye), -dot(u, eye), dot(f, eye), 1]);
      const halfH = c.height / 2;
      const halfW = halfH * this.aspect();
      const depth = dot(sub(mid, eye), f);
      const near = depth - radius * 1.05;
      const far = depth + radius * 1.05;
      const proj = new Float32Array([
        1 / halfW, 0, 0, 0, 0, 1 / halfH, 0, 0, 0, 0, -2 / (far - near), 0, 0, 0, -(far + near) / (far - near), 1]);
      return { view, mvp: multiply(proj, view), r, u, f };
    }

    orbit(dx, dy) {
      const c = this.camera;
      const [r] = basis(c);
      const yaw = -dx * 0.008;
      const pitch = -dy * 0.008;
      let direction = rotate(c.direction, [0, 0, 1], yaw);
      let up = rotate(basis(c)[1], [0, 0, 1], yaw);
      const right = rotate(r, [0, 0, 1], yaw);
      direction = rotate(direction, right, pitch);
      up = rotate(up, right, pitch);
      this.camera = { ...c, direction: norm(direction), up: norm(up) };
    }

    pan(dx, dy) {
      const c = this.camera;
      const [r, u] = basis(c);
      const mm = c.height / (this.canvas.clientHeight || 1);
      this.camera = { ...c, center: add(c.center, add(scale(r, -dx * mm), scale(u, dy * mm))) };
    }

    zoom(factor, cssX, cssY) {
      const c = this.camera;
      const [r, u] = basis(c);
      const w = this.canvas.clientWidth || 1;
      const h = this.canvas.clientHeight || 1;
      const mm = c.height / h;
      const ox = (cssX - w / 2) * mm;
      const oy = -(cssY - h / 2) * mm;
      const k = 1 - factor;
      this.camera = { ...c, height: c.height * factor, center: add(c.center, add(scale(r, ox * k), scale(u, oy * k))) };
    }

    // -------------------------------------------------------------- drawing
    render() {
      if (!this.frame) this.frame = requestAnimationFrame((now) => { this.frame = 0; this.draw(now); });
    }

    resize() {
      const dpr = Math.min(window.devicePixelRatio || 1, 2);
      const w = Math.max(1, Math.round(this.container.clientWidth * dpr));
      const h = Math.max(1, Math.round(this.container.clientHeight * dpr));
      if (this.canvas.width !== w || this.canvas.height !== h) {
        this.canvas.width = w;
        this.canvas.height = h;
        this.pickDirty = true;
        if (this.fitPending && this.camera && this.container.clientWidth >= 16 && this.container.clientHeight >= 16) {
          this.fitPending = false;
          this.camera = this.fitted(this.camera.direction, basis(this.camera)[1]);
        }
        this.render();
      }
    }

    draw(now) {
      const gl = this.gl;
      if (!gl || this.lost) return;
      if (this.anim) this.stepAnimation(now);
      gl.viewport(0, 0, this.canvas.width, this.canvas.height);
      const dark = this.dark && this.dark.matches;
      const bg = dark ? COLORS.dark : COLORS.light;
      gl.disable(gl.DEPTH_TEST);
      gl.depthMask(false);
      const P = this.programs;
      gl.useProgram(P.background.p);
      gl.uniform3fv(P.background.u.u_top, bg.top);
      gl.uniform3fv(P.background.u.u_bottom, bg.bottom);
      gl.bindBuffer(gl.ARRAY_BUFFER, this.quad);
      gl.enableVertexAttribArray(0);
      gl.vertexAttribPointer(0, 2, gl.FLOAT, false, 0, 0);
      gl.drawArrays(gl.TRIANGLES, 0, 3);
      if (!this.objects.length || !this.camera) return;

      const m = this.matrices();
      gl.enable(gl.DEPTH_TEST);
      gl.depthFunc(gl.LEQUAL);
      gl.depthMask(true);
      gl.clear(gl.DEPTH_BUFFER_BIT);
      gl.disable(gl.BLEND);
      gl.enable(gl.POLYGON_OFFSET_FILL);
      gl.polygonOffset(1, 1);

      const visible = this.objects.filter((o) => !this.hidden.has(o.name));
      const opaque = visible.filter((o) => o.opacity >= 0.999);
      const transparent = visible.filter((o) => o.opacity < 0.999);
      let flashing = false;
      const hit = this.pickTable[this.hover];

      gl.useProgram(P.surface.p);
      gl.uniformMatrix4fv(P.surface.u.u_mvp, false, m.mvp);
      gl.uniformMatrix4fv(P.surface.u.u_view, false, m.view);
      const surfaces = (list) => {
        for (const o of list) {
          let tint = 0;
          const started = this.flash.get(o.name);
          if (started !== undefined) {
            const t = (now - started) / FLASH_MS;
            if (t >= 1) this.flash.delete(o.name); else { tint = 0.55 * (1 - t); flashing = true; }
          }
          const sel = this.selected.get(o.name);
          const whole = sel && !sel.elements.size;
          this.drawSurface(o, 0, o.triCount, whole ? COLORS.selected : COLORS.changed, whole ? 0.55 : tint);
          // highlighted faces on top (same depth, LEQUAL)
          if (sel) {
            for (const el of sel.elements) {
              if (!el.startsWith("Face")) continue;
              const f = Number(el.slice(4)) - 1;
              if (f >= 0 && f < o.faces) this.drawSurface(o, o.faceTris[f], o.faceTris[f + 1], COLORS.selected, 0.6);
            }
          }
          const mark = this.marks.get(o.name);
          if (mark) {
            if (!mark.size) this.drawSurface(o, 0, o.triCount, COLORS.marked, 0.5);
            for (const el of mark) {
              const f = el.startsWith("Face") ? Number(el.slice(4)) - 1 : -1;
              if (f >= 0 && f < o.faces) this.drawSurface(o, o.faceTris[f], o.faceTris[f + 1], COLORS.marked, 0.7);
            }
          }
          if (hit && hit.obj === o && hit.kind !== "edge") {
            if (hit.kind === "face") this.drawSurface(o, o.faceTris[hit.index], o.faceTris[hit.index + 1], COLORS.hover, 0.45);
            else this.drawSurface(o, 0, o.triCount, COLORS.hover, 0.35);
          } else if (this.hoverName === o.name) {
            this.drawSurface(o, 0, o.triCount, COLORS.hover, 0.35);
          }
        }
      };
      surfaces(opaque);
      gl.disable(gl.POLYGON_OFFSET_FILL);

      // edges
      if (this.showEdges || this.selected.size || this.marks.size || (hit && hit.kind === "edge")) {
        gl.useProgram(P.line.p);
        gl.uniformMatrix4fv(P.line.u.u_mvp, false, m.mvp);
        gl.uniform1f(P.line.u.u_opacity, 1);
        gl.uniform2f(P.line.u.u_offset, 0, 0);
        if (this.showEdges) {
          gl.uniform3fv(P.line.u.u_color, dark ? [0.05, 0.05, 0.07] : COLORS.edge);
          for (const o of visible) this.drawEdges(o, 0, o.edges);
        }
        const thick = (o, e, color) => {
          gl.uniform3fv(P.line.u.u_color, color);
          const px = 2 / this.canvas.width;
          const py = 2 / this.canvas.height;
          for (const [ox, oy] of [[0, 0], [px, 0], [-px, 0], [0, py], [0, -py]]) {
            gl.uniform2f(P.line.u.u_offset, ox, oy);
            this.drawEdges(o, e, e + 1);
          }
          gl.uniform2f(P.line.u.u_offset, 0, 0);
        };
        for (const o of visible) {
          const sel = this.selected.get(o.name);
          if (!sel) continue;
          for (const el of sel.elements) {
            if (!el.startsWith("Edge")) continue;
            const e = Number(el.slice(4)) - 1;
            if (e >= 0 && e < o.edges) thick(o, e, COLORS.selected);
          }
        }
        for (const o of visible) {
          for (const el of this.marks.get(o.name) || []) {
            const e = el.startsWith("Edge") ? Number(el.slice(4)) - 1 : -1;
            if (e >= 0 && e < o.edges) thick(o, e, COLORS.marked);
          }
        }
        if (hit && hit.kind === "edge" && !this.hidden.has(hit.obj.name)) thick(hit.obj, hit.index, COLORS.hover);
      }

      // see-through objects last, without writing depth
      if (transparent.length) {
        gl.enable(gl.BLEND);
        gl.blendFunc(gl.SRC_ALPHA, gl.ONE_MINUS_SRC_ALPHA);
        gl.depthMask(false);
        gl.useProgram(P.surface.p);
        surfaces(transparent);
        gl.depthMask(true);
        gl.disable(gl.BLEND);
      }
      if (this.anim || flashing) this.render();
    }

    drawSurface(o, t0, t1, tint, amount) {
      if (t1 <= t0) return;
      const gl = this.gl;
      const P = this.programs.surface;
      gl.uniform3fv(P.u.u_color, o.color);
      gl.uniform1f(P.u.u_opacity, o.opacity);
      gl.uniform1f(P.u.u_flat, o.kind === "mesh" ? 1 : 0);
      gl.uniform3fv(P.u.u_tint, tint);
      gl.uniform1f(P.u.u_tint_amount, amount);
      gl.bindBuffer(gl.ARRAY_BUFFER, o.gl.pos);
      gl.enableVertexAttribArray(0);
      gl.vertexAttribPointer(0, 3, gl.FLOAT, false, 0, 0);
      gl.bindBuffer(gl.ARRAY_BUFFER, o.gl.nrm);
      gl.enableVertexAttribArray(1);
      gl.vertexAttribPointer(1, 3, gl.FLOAT, false, 0, 0);
      gl.bindBuffer(gl.ELEMENT_ARRAY_BUFFER, o.gl.idx);
      gl.drawElements(gl.TRIANGLES, (t1 - t0) * 3, o.indexType, t0 * 3 * o.indexSize);
      gl.disableVertexAttribArray(1);
    }

    drawEdges(o, e0, e1) {
      if (!o.gl.eidx || e1 <= e0) return;
      const s0 = o.edgeSegs[e0];
      const s1 = o.edgeSegs[e1];
      if (s1 <= s0) return;
      const gl = this.gl;
      gl.bindBuffer(gl.ARRAY_BUFFER, o.gl.epos);
      gl.enableVertexAttribArray(0);
      gl.vertexAttribPointer(0, 3, gl.FLOAT, false, 0, 0);
      gl.bindBuffer(gl.ELEMENT_ARRAY_BUFFER, o.gl.eidx);
      gl.drawElements(gl.LINES, (s1 - s0) * 2, o.indexType, s0 * 2 * o.indexSize);
    }

    // -------------------------------------------------------------- picking
    ensurePickBuffer() {
      const gl = this.gl;
      const w = this.canvas.width;
      const h = this.canvas.height;
      if (this.pick && this.pick.w === w && this.pick.h === h) return;
      if (this.pick) {
        gl.deleteFramebuffer(this.pick.fb);
        gl.deleteTexture(this.pick.tex);
        gl.deleteRenderbuffer(this.pick.depth);
      }
      const tex = gl.createTexture();
      gl.bindTexture(gl.TEXTURE_2D, tex);
      gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, w, h, 0, gl.RGBA, gl.UNSIGNED_BYTE, null);
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.NEAREST);
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAG_FILTER, gl.NEAREST);
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE);
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE);
      const depth = gl.createRenderbuffer();
      gl.bindRenderbuffer(gl.RENDERBUFFER, depth);
      gl.renderbufferStorage(gl.RENDERBUFFER, gl.DEPTH_COMPONENT16, w, h);
      const fb = gl.createFramebuffer();
      gl.bindFramebuffer(gl.FRAMEBUFFER, fb);
      gl.framebufferTexture2D(gl.FRAMEBUFFER, gl.COLOR_ATTACHMENT0, gl.TEXTURE_2D, tex, 0);
      gl.framebufferRenderbuffer(gl.FRAMEBUFFER, gl.DEPTH_ATTACHMENT, gl.RENDERBUFFER, depth);
      gl.bindFramebuffer(gl.FRAMEBUFFER, null);
      this.pick = { fb, tex, depth, w, h };
      this.pickDirty = true;
    }

    renderPick() {
      const gl = this.gl;
      this.ensurePickBuffer();
      gl.bindFramebuffer(gl.FRAMEBUFFER, this.pick.fb);
      gl.viewport(0, 0, this.pick.w, this.pick.h);
      gl.clearColor(0, 0, 0, 0);
      gl.clear(gl.COLOR_BUFFER_BIT | gl.DEPTH_BUFFER_BIT);
      gl.enable(gl.DEPTH_TEST);
      gl.depthFunc(gl.LEQUAL);
      gl.depthMask(true);
      gl.disable(gl.BLEND);
      const m = this.matrices();
      const P = this.programs.id;
      gl.useProgram(P.p);
      gl.uniformMatrix4fv(P.u.u_mvp, false, m.mvp);
      gl.enableVertexAttribArray(0);
      gl.enableVertexAttribArray(2);
      const visible = this.objects.filter((o) => !this.hidden.has(o.name));
      gl.enable(gl.POLYGON_OFFSET_FILL);
      gl.polygonOffset(1, 1);
      for (const o of visible) {
        gl.bindBuffer(gl.ARRAY_BUFFER, o.gl.pos);
        gl.vertexAttribPointer(0, 3, gl.FLOAT, false, 0, 0);
        gl.bindBuffer(gl.ARRAY_BUFFER, o.gl.id);
        gl.vertexAttribPointer(2, 4, gl.UNSIGNED_BYTE, true, 0, 0);
        gl.bindBuffer(gl.ELEMENT_ARRAY_BUFFER, o.gl.idx);
        gl.drawElements(gl.TRIANGLES, o.triCount * 3, o.indexType, 0);
      }
      gl.disable(gl.POLYGON_OFFSET_FILL);
      for (const o of visible) {
        if (!o.gl.eidx) continue;
        gl.bindBuffer(gl.ARRAY_BUFFER, o.gl.epos);
        gl.vertexAttribPointer(0, 3, gl.FLOAT, false, 0, 0);
        gl.bindBuffer(gl.ARRAY_BUFFER, o.gl.eid);
        gl.vertexAttribPointer(2, 4, gl.UNSIGNED_BYTE, true, 0, 0);
        gl.bindBuffer(gl.ELEMENT_ARRAY_BUFFER, o.gl.eidx);
        gl.drawElements(gl.LINES, o.edgeSegs[o.edges] * 2, o.indexType, 0);
      }
      gl.disableVertexAttribArray(2);
      gl.bindFramebuffer(gl.FRAMEBUFFER, null);
      this.pickDirty = false;
    }

    /** What is under a point (CSS pixels in the canvas): a pickTable entry or null. Edges near the point win. */
    pickAt(cssX, cssY) {
      const gl = this.gl;
      if (!gl || this.lost || !this.objects.length || !this.camera) return 0;
      if (this.pickDirty || this.anim) this.renderPick();
      const dpr = this.canvas.width / (this.canvas.clientWidth || 1);
      const px = Math.round(cssX * dpr);
      const py = Math.round(this.canvas.height - 1 - cssY * dpr);
      const r = Math.max(1, Math.round(PICK_RADIUS * dpr));
      const x0 = Math.max(0, px - r);
      const y0 = Math.max(0, py - r);
      const x1 = Math.min(this.pick.w - 1, px + r);
      const y1 = Math.min(this.pick.h - 1, py + r);
      if (x1 < x0 || y1 < y0) return 0;
      const w = x1 - x0 + 1;
      const h = y1 - y0 + 1;
      const buf = new Uint8Array(w * h * 4);
      gl.bindFramebuffer(gl.FRAMEBUFFER, this.pick.fb);
      gl.readPixels(x0, y0, w, h, gl.RGBA, gl.UNSIGNED_BYTE, buf);
      gl.bindFramebuffer(gl.FRAMEBUFFER, null);
      let best = 0;
      let bestD = Infinity;
      let center = 0;
      for (let y = 0; y < h; y++) {
        for (let x = 0; x < w; x++) {
          const i = (y * w + x) * 4;
          const id = buf[i] | (buf[i + 1] << 8) | (buf[i + 2] << 16);
          if (!id) continue;
          const d = (x0 + x - px) ** 2 + (y0 + y - py) ** 2;
          if (x0 + x === px && y0 + y === py) center = id;
          const entry = this.pickTable[id];
          if (entry && entry.kind === "edge" && d <= r * r && d < bestD) { best = id; bestD = d; }
        }
      }
      return best || center;
    }

    // -------------------------------------------------------------- selection
    /** [{object, label, elements, points}] in the order the user picked them; ``points`` holds, per picked
     *  face, the point on it that was clicked (model coordinates). */
    selection() {
      return [...this.selected.entries()].map(([object, s]) => ({
        object, label: s.label, elements: [...s.elements], points: Object.fromEntries(s.points) }));
    }

    /** A shown face as {center, normal, planar, area}: area-weighted from its triangles. Null if not shown. */
    faceInfo(name, element) {
      const o = this.objects.find((x) => x.name === name);
      const f = /^Face\d+$/.test(element) ? Number(element.slice(4)) - 1 : -1;
      if (!o || f < 0 || f >= o.faces) return null;
      const p = o.positions;
      const at = (v) => [p[v * 3], p[v * 3 + 1], p[v * 3 + 2]];
      let area = 0;
      let center = [0, 0, 0];
      let sum = [0, 0, 0];
      const normals = [];
      for (let t = o.faceTris[f]; t < o.faceTris[f + 1]; t++) {
        const a = at(o.indices[t * 3]);
        const b = at(o.indices[t * 3 + 1]);
        const c = at(o.indices[t * 3 + 2]);
        const n = cross(sub(b, a), sub(c, a));
        const w = len(n) / 2;
        if (w <= 0) continue;
        area += w;
        center = add(center, scale(add(add(a, b), c), w / 3));
        sum = add(sum, n);
        normals.push(scale(n, 1 / (2 * w)));
      }
      if (area <= 0) return null;
      const normal = norm(sum);
      // flat when every triangle faces the same way (a cylinder's or a fillet's triangles do not)
      const planar = len(sum) > 1e-12 && normals.every((n) => Math.abs(dot(n, normal)) > 0.9999);
      return { center: scale(center, 1 / area), normal, planar, area };
    }

    /** Where the line of sight through a canvas point (CSS pixels) meets face ``f`` of ``o``, nearest the eye. */
    pointOnFace(o, f, cssX, cssY) {
      const c = this.camera;
      const [r, u, fwd] = basis(c);
      const mm = c.height / (this.canvas.clientHeight || 1);
      const origin = add(c.center, add(scale(r, (cssX - this.canvas.clientWidth / 2) * mm),
        scale(u, -(cssY - this.canvas.clientHeight / 2) * mm)));
      const p = o.positions;
      const at = (v) => [p[v * 3], p[v * 3 + 1], p[v * 3 + 2]];
      let best = null;
      let bestT = Infinity;
      for (let t = o.faceTris[f]; t < o.faceTris[f + 1]; t++) { // Moller-Trumbore, both sides
        const a = at(o.indices[t * 3]);
        const e1 = sub(at(o.indices[t * 3 + 1]), a);
        const e2 = sub(at(o.indices[t * 3 + 2]), a);
        const pv = cross(fwd, e2);
        const det = dot(e1, pv);
        if (Math.abs(det) < 1e-12) continue;
        const tv = sub(origin, a);
        const bu = dot(tv, pv) / det;
        if (bu < -1e-6 || bu > 1 + 1e-6) continue;
        const qv = cross(tv, e1);
        const bv = dot(fwd, qv) / det;
        if (bv < -1e-6 || bu + bv > 1 + 1e-6) continue;
        const d = dot(e2, qv) / det;
        if (d < bestT) { bestT = d; best = add(a, add(scale(e1, bu), scale(e2, bv))); }
      }
      return best;
    }

    /** What was picked last and is still selected, {object, label, element (null: the whole object)},
     *  or null: the Properties panel shows this one. */
    current() {
      for (let i = this.picks.length - 1; i >= 0; i--) {
        const [object, element] = this.picks[i];
        if (this.isSelected(object, element)) return { object, label: this.selected.get(object).label, element };
      }
      const last = [...this.selected.entries()].pop(); // a selection without a recorded pick: its last item
      if (!last) return null;
      const elements = [...last[1].elements];
      return { object: last[0], label: last[1].label, element: elements.length ? elements[elements.length - 1] : null };
    }

    isSelected(object, element) {
      const s = this.selected.get(object);
      return !!s && (element ? s.elements.has(element) : !s.elements.size);
    }

    picked(object, element) {
      this.picks = this.picks.filter(([o, e]) => !(o === object && e === element));
      this.picks.push([object, element]);
    }

    clearSelection() {
      if (!this.selected.size) return;
      this.selected.clear();
      this.emitSelection();
      this.render();
    }

    deselectObject(name) {
      if (this.selected.delete(name)) { this.emitSelection(); this.render(); }
    }

    /** Select a whole object, shown or not (from the design tree). A plain click on the only
     *  selected object deselects it; with ``additive`` the object is added or removed. */
    selectObject(name, label, additive) {
      const current = this.selected.get(name);
      if (!additive) {
        const only = current && !current.elements.size && this.selected.size === 1;
        this.selected.clear();
        if (!only) this.selected.set(name, { label, elements: new Set(), points: new Map() });
      } else if (current) {
        this.selected.delete(name);
      } else {
        this.selected.set(name, { label, elements: new Set(), points: new Map() });
      }
      if (this.isSelected(name, null)) this.picked(name, null);
      this.emitSelection();
      this.render();
    }

    /** Show faces and edges in a warning colour without selecting them, e.g. the faces of a
     *  manufacturability issue: {object name: ["Face3", "Edge7"]} ([]: the whole object); null clears. */
    setMarks(marks) {
      this.marks = new Map(Object.entries(marks || {}).map(([name, els]) => [name, new Set(els)]));
      this.render();
    }

    /** Zoom to the marked faces and edges (see setMarks), turning the view towards faces that look away. */
    fitMarks() {
      let direction = null;
      if (this.camera) {
        let n = [0, 0, 0];
        for (const [name, els] of this.marks) {
          for (const el of els) {
            const f = el.startsWith("Face") ? this.faceInfo(name, el) : null;
            if (f) n = add(n, scale(f.normal, f.area));
          }
        }
        const d = this.camera.direction;
        if (len(n) > 1e-9 && dot(norm(n), d) < 0.3) {
          n = norm(n);
          const side = sub(d, scale(n, dot(d, n)));
          direction = norm(add(scale(n, 1.5), len(side) > 1e-6 ? norm(side) : [0.7, -0.7, 0]));
        }
      }
      return this.fitSelection(new Map([...this.marks].map(([name, els]) => [name, { elements: els }])), direction);
    }

    /** Highlight an object as if the pointer were over it (null: none). */
    hoverObject(name) {
      if (name === this.hoverName) return;
      this.hoverName = name;
      this.render();
    }

    /** Select what a pick id names; ``at`` is the canvas point clicked (CSS pixels), kept for faces. */
    selectId(id, additive, at) {
      const hit = this.pickTable[id];
      if (!hit) {
        if (!additive) this.clearSelection();
        return;
      }
      const o = hit.obj;
      const element = hit.kind === "face" ? `Face${hit.index + 1}` : hit.kind === "edge" ? `Edge${hit.index + 1}` : null;
      const point = hit.kind === "face" && at ? this.pointOnFace(o, hit.index, at[0], at[1]) : null;
      const entry = () => {
        const points = new Map();
        if (point) points.set(element, point);
        return { label: o.label, elements: new Set(element ? [element] : []), points };
      };
      const current = this.selected.get(o.name);
      const has = current && (element ? current.elements.has(element) : true);
      if (!additive) {
        const only = has && this.selected.size === 1 && (element ? current.elements.size === 1 : true);
        this.selected.clear();
        if (!only) this.selected.set(o.name, entry());
      } else if (has) {
        if (element) { current.elements.delete(element); current.points.delete(element); }
        if (!element || !current.elements.size) this.selected.delete(o.name);
      } else if (current) {
        current.elements.add(element);
        if (point) current.points.set(element, point);
      } else {
        this.selected.set(o.name, entry());
      }
      if (this.isSelected(o.name, element)) this.picked(o.name, element);
      this.emitSelection();
      this.render();
    }

    emitSelection() {
      this.picks = this.picks.filter(([o, e]) => this.isSelected(o, e));
      if (this.options.onSelectionChange) this.options.onSelectionChange(this.selection());
    }

    setHover(id) {
      if (id === this.hover) return;
      this.hover = id;
      const hit = this.pickTable[id];
      if (hit) {
        const what = hit.kind === "face" ? `Face${hit.index + 1}` : hit.kind === "edge" ? `Edge${hit.index + 1}` : "";
        this.label.textContent = what ? `${hit.obj.label} · ${what}` : hit.obj.label;
        this.label.hidden = false;
        this.canvas.style.cursor = "pointer";
      } else {
        this.label.hidden = true;
        this.canvas.style.cursor = "";
      }
      this.render();
    }

    // -------------------------------------------------------------- input
    wireInput() {
      const c = this.canvas;
      const pointers = new Map();
      let drag = null;
      let hoverQueued = false;
      let lastHover = null;
      const local = (e) => { const rect = c.getBoundingClientRect(); return [e.clientX - rect.left, e.clientY - rect.top]; };

      c.addEventListener("contextmenu", (e) => e.preventDefault());
      c.addEventListener("pointerdown", (e) => {
        if (!this.camera) return;
        c.setPointerCapture(e.pointerId);
        c.focus({ preventScroll: true });
        pointers.set(e.pointerId, local(e));
        this.anim = null;
        const panning = e.button === 2 || e.button === 1 || (e.button === 0 && (e.ctrlKey || e.altKey));
        drag = { start: local(e), last: local(e), moved: 0, panning, button: e.button, time: performance.now() };
        this.setHover(0);
      });
      c.addEventListener("pointermove", (e) => {
        const p = local(e);
        if (!drag || !pointers.has(e.pointerId)) {
          lastHover = p;
          if (!hoverQueued && e.pointerType !== "touch") {
            hoverQueued = true;
            requestAnimationFrame(() => { hoverQueued = false; if (lastHover && !drag) this.setHover(this.pickAt(...lastHover)); });
          }
          return;
        }
        const prev = pointers.get(e.pointerId);
        pointers.set(e.pointerId, p);
        if (pointers.size === 2) { // pinch: zoom and pan around the midpoint
          const [a, b] = [...pointers.values()];
          const other = [...pointers.entries()].find(([id]) => id !== e.pointerId)[1];
          const before = Math.hypot(prev[0] - other[0], prev[1] - other[1]);
          const after = Math.hypot(a[0] - b[0], a[1] - b[1]);
          const mid = [(a[0] + b[0]) / 2, (a[1] + b[1]) / 2];
          if (before > 0 && after > 0) this.zoom(before / after, mid[0], mid[1]);
          this.pan((p[0] - prev[0]) / 2, (p[1] - prev[1]) / 2);
          drag.moved += 10;
        } else {
          const dx = p[0] - drag.last[0];
          const dy = p[1] - drag.last[1];
          drag.moved += Math.abs(dx) + Math.abs(dy);
          if (drag.moved > 3) {
            if (drag.panning) this.pan(dx, dy); else this.orbit(dx, dy);
          }
        }
        drag.last = p;
        this.pickDirty = true;
        this.render();
      });
      const end = (e) => {
        if (!pointers.has(e.pointerId)) return;
        pointers.delete(e.pointerId);
        if (drag && !pointers.size) {
          const click = drag.moved <= 3 && drag.button === 0 && e.type === "pointerup";
          const additive = e.shiftKey || e.metaKey;
          drag = null;
          if (click) this.selectId(this.pickAt(...local(e)), additive, local(e));
        }
      };
      c.addEventListener("pointerup", end);
      c.addEventListener("pointercancel", end);
      c.addEventListener("pointerleave", () => { if (!drag) { lastHover = null; this.setHover(0); } });
      c.addEventListener("wheel", (e) => {
        if (!this.camera) return;
        e.preventDefault();
        const unit = e.deltaMode === 1 ? 30 : e.deltaMode === 2 ? 300 : 1;
        const factor = Math.exp(Math.max(-300, Math.min(300, e.deltaY * unit)) * 0.0015);
        this.anim = null;
        this.zoom(factor, ...local(e));
        this.pickDirty = true;
        this.render();
      }, { passive: false });
      c.addEventListener("keydown", (e) => {
        if (e.ctrlKey || e.metaKey || e.altKey) return;
        if (e.key === "f" || e.key === "F") { this.fit(); e.preventDefault(); } else if (VIEW_KEYS[e.key]) {
          this.setView(VIEW_KEYS[e.key]);
          e.preventDefault();
        }
      });
    }
  }

  function fillId(out, from, to, id) {
    const r = id & 255;
    const g = (id >> 8) & 255;
    const b = (id >> 16) & 255;
    for (let v = from; v < to; v++) {
      out[v * 4] = r;
      out[v * 4 + 1] = g;
      out[v * 4 + 2] = b;
      out[v * 4 + 3] = 255;
    }
  }

  function vertexNormals(pos, idx) {
    // Faces are tessellated separately, so averaging stays inside each face: smooth on a
    // cylinder, sharp at the edges between faces.
    const n = new Float32Array(pos.length);
    for (let t = 0; t < idx.length; t += 3) {
      const a = idx[t] * 3;
      const b = idx[t + 1] * 3;
      const c = idx[t + 2] * 3;
      const ux = pos[b] - pos[a]; const uy = pos[b + 1] - pos[a + 1]; const uz = pos[b + 2] - pos[a + 2];
      const vx = pos[c] - pos[a]; const vy = pos[c + 1] - pos[a + 1]; const vz = pos[c + 2] - pos[a + 2];
      const nx = uy * vz - uz * vy; const ny = uz * vx - ux * vz; const nz = ux * vy - uy * vx;
      for (const k of [a, b, c]) { n[k] += nx; n[k + 1] += ny; n[k + 2] += nz; }
    }
    for (let i = 0; i < n.length; i += 3) {
      const l = Math.hypot(n[i], n[i + 1], n[i + 2]) || 1;
      n[i] /= l; n[i + 1] /= l; n[i + 2] /= l;
    }
    return n;
  }

  Viewer.VIEWS = Object.keys(VIEWS);
  window.CopilotViewer = Viewer;
})();
