# Images and reference drawings in web chat

**Branch:** `feature/web-image-input` · **Area:** web app (server and UI), agent · **Size:** small to
medium · **Related:** the web 3D viewer, context management and DXF/SVG import (all on `main`)

## Problem

- The FreeCAD panel can send images: "Attach view" captures the 3D view (`CopilotPanel.send()` in
  `cad_copilot/gui/panel.py`), and `Agent.run(user_text, images=...)` accepts them.
- The web app can't. `POST /api/projects/<pid>/chat` reads `message`, plus the `selection` and
  `camera` that the 3D viewer added (`h_chat` in `cad_copilot/web/server.py`,
  `start_turn(pid, text, selection, camera)` in `cad_copilot/web/service.py`), but no images. The
  composer shows selection chips, but has no attach button and no paste handling.
- Uploads accept CAD, mesh, FreeCAD and 2D drawing formats (`UPLOAD_EXTENSIONS` in
  `cad_copilot/web/store.py`, now including DXF and SVG), but no images. A photo, hand sketch or
  scanned drawing can't be stored in the project.

## What's on `main` that this builds on

- `Turn(text, selection)` records the viewer selection with the user's message, and
  `transcript_entries()` shows it again after a reload. Attachments should follow the same path.
- Context management (`cad_copilot/agent/compaction.py`, `docs/architecture.md`) already replaces
  images in older turns with `[image removed to save context]` in what's sent to the model, and
  counts about 1,500 tokens per image (`IMAGE_TOKENS`). Long conversations with images are
  therefore handled.
- Saved conversations (`cad_copilot/agent/session.py`, now `FORMAT_VERSION = 2` with the compaction
  checkpoint) still store every image as base64 inside `conversation.json`.
- The server can render the model headless from the viewer's camera (`ctx.state["camera"]` plus
  `cad_copilot/scene/raster.py`), as the FreeCAD panel's "Attach view" does with the GUI.

So "Model this part from my sketch" or "make it look like this photo", which are among the most
natural requests for a CAD copilot, are impossible in the browser.

## Goal

Users attach images to a chat message (button, paste, or drop onto the composer). The model receives
them, they appear in the transcript, and they survive a reload.

## Proposed design

### Browser (`cad_copilot/web/static/app.js`, `index.html`, `app.css`)

- An attach button in the composer, paste of images (Ctrl+V / ⌘V), and dropping an image onto the
  composer. Keep it separate from the CAD dropzone on the files panel: images dropped on the composer
  attach to the message, and CAD files dropped anywhere keep today's behaviour.
- Accept PNG, JPEG, WebP and GIF (first frame). **Not SVG:** SVG is already a 2D drawing format
  that `import_file` turns into a sketch, so keep it on that path. **Downscale on the client** with a `<canvas>` so the
  long edge is at most 1,568 px, and re-encode as JPEG or PNG. That keeps uploads small and matches
  what providers process, with no server-side image library (the server is standard-library only).
- Show thumbnails with remove buttons above the textarea. Allow at most 5 images per message.
- If the active profile can't take images, disable the attach button with a tooltip. Add
  `supports_images` to `/api/profiles` from `provider.supports_images` or the profile's settings.
- Optional: an **Attach view** checkbox, like the FreeCAD panel's. The server renders the model from
  the viewer's camera and attaches the PNG, so the model sees what the user sees.

### Server

- Store images as project files under `files/references/` with the existing upload endpoint and
  `add_to_model=False`. Allow image extensions for that folder only: they must never be imported into
  the model. Add an `image` kind to `file_kind()` (today it returns `freecad`, `cad`, `mesh`, `2d`,
  `drawing` or `other`), and make sure images never become the project's `primary_file`.
- `POST /chat` accepts `{"message", "selection", "camera", "attachments": ["references/sketch.png"]}`.
  The service checks each path with `store.file_path` (inside the project, existing, image type, size
  limit), reads the files and passes `ImageBlock`s to `agent.run(..., images=...)`.
- Transcript: record the attachment paths with the user entry, the way `Turn` and the `user` event
  carry `selection` now, so `transcript_entries()` can show thumbnails after a reload. Serve
  thumbnails through the existing download route (images are already allowed by `img-src 'self'` in
  the CSP).
- Saved conversation: store a file reference in the image block for images that came from project
  files, for example `{"type": "image", "file": "references/sketch.png"}`, and load the data when the
  conversation is read. Keep reading old base64 blocks. That's a format change in
  `cad_copilot/agent/session.py`, so bump `FORMAT_VERSION` to 3 and keep loading 1 and 2.
- Images appear in the `Project files` line of `<freecad_context>`, marked as reference images.

### Prompt

Add guidance to `ENVIRONMENT_PROMPT` (or the main prompt) for building from images: read the
dimensions written on the drawing; if there are none, ask for one key dimension or state an assumed
scale; identify the views (front, top, side) before modelling; and say which features you inferred.

## Acceptance criteria

- [ ] Pasting a screenshot of a dimensioned hand sketch and sending "model this" delivers the image
      to the model. A unit test with a fake provider checks that an `ImageBlock` is in the user
      message.
- [ ] Thumbnails show in the transcript and remain after a page reload and a server restart.
- [ ] Non-image files and images over the limit are rejected with a clear message. Paths outside
      `references/` are refused.
- [ ] Profiles without image support can't attach. The server rejects attachments for them with 400.
- [ ] `conversation.json` doesn't contain base64 copies of attached project images.

## Tests

`tests/test_web.py`: upload to `references/`, chat with attachments (fake provider receives
`ImageBlock`s), validation errors, transcript entries with attachments, and conversation save and
load with file references.

## Open questions

- PDF drawings: v2 could send PDFs as document inputs to providers that support them.

## Project conventions (apply to every PR on this branch)

These follow how the features already on `main` were delivered (holes, materials, assemblies,
drawings, DXF/SVG, the 3D viewer, context management, the MCP server and the benchmark).

- `cad_copilot/` uses only the Python standard library, because it runs inside FreeCAD's bundled
  Python. It must keep working on Python 3.8.
- Nothing imports FreeCAD at module import time. Tools reach it through `FreeCADContext`
  (`cad_copilot/tools/fc.py`), so everything except the GUI can be unit-tested with plain Python.
- Tool schemas stay within the portable subset that `cad_copilot/tools/registry.py` enforces (no
  union types, no free-form objects). Tools return compact, factual data the model can verify, and
  raise `ToolError` with a message that tells the model how to fix the call.
- Tools that change the document set `mutates=True`: each call becomes one undo step and is rolled
  back automatically if it fails or leaves invalid features. Anything that can cause harm outside the
  document sets `risky=True`, so the user approves it. `requires_gui` now means "needs a 3D view the
  user looks at" (the FreeCAD GUI or the web app's viewer). Headless rendering is available through
  `cad_copilot/scene/` (as `capture_view` uses it).
- The MCP server (`cad_copilot/mcp/server.py`) exposes every registered tool automatically. Check
  the new tool's annotations there: `readOnlyHint`, `DESTRUCTIVE`, and `writes_files()` for tools that
  write files.
- Add the new tools to the guidance in `cad_copilot/agent/prompts.py`. Add benchmark tasks with
  reference solutions (`bench/tasks/`, `bench/solutions/`; see "Adding a task" in
  `docs/benchmark.md`).
- Unit tests go in `tests/` and run without FreeCAD (use `FakeHttp` from `tests/conftest.py` and the
  fakes in `tests/test_web.py`). Integration tests go in `tests/freecad/`; CI runs them on FreeCAD 1.0
  and on the latest release. `python -m pyflakes cad_copilot InitGui.py` must pass.
- Documentation: a section in `README.md`, the design in `docs/architecture.md`, and a user guide
  `docs/<topic>.md` (like `docs/holes.md` or `docs/materials.md`). In the PR that completes the work,
  delete this proposal file; the guide replaces it.
- Before you start, merge the latest `main` into this branch.
