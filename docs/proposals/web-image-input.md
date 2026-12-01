# Images and reference drawings in web chat

**Branch:** `feature/web-image-input` · **Area:** web app (server and UI), agent · **Size:** small to
medium · **Related:** `feature/context-management` (image size in history), `feature/web-3d-viewer`,
`feature/dxf-svg-2d`

## Problem

- The FreeCAD panel can send images: "Attach view" captures the 3D view (`CopilotPanel.send()` in
  `cad_copilot/gui/panel.py`), and `Agent.run(user_text, images=...)` accepts them.
- The web app can't. `POST /api/projects/<pid>/chat` reads only `message` (`h_chat` in
  `cad_copilot/web/server.py`, `start_turn(pid, text)` in `cad_copilot/web/service.py`), and the
  composer has no attach button and no paste handling.
- Uploads only accept CAD formats (`UPLOAD_EXTENSIONS`), so a photo, hand sketch or scanned drawing
  can't even be stored in the project.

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
- Accept PNG, JPEG, WebP and GIF (first frame). **Downscale on the client** with a `<canvas>` so the
  long edge is at most 1,568 px, and re-encode as JPEG or PNG. That keeps uploads small and matches
  what providers process, with no server-side image library (the server is standard-library only).
- Show thumbnails with remove buttons above the textarea. Allow at most 5 images per message.
- If the active profile can't take images, disable the attach button with a tooltip. Add
  `supports_images` to `/api/profiles` from `provider.supports_images` or the profile's settings.

### Server

- Store images as project files under `files/references/` with the existing upload endpoint and
  `add_to_model=False`. Allow image extensions for that folder only: they must never be imported into
  the model.
- `POST /chat` accepts `{"message": "...", "attachments": ["references/sketch.png"]}`. The service
  checks each path with `store.file_path` (inside the project, existing, image type, size limit),
  reads the files and passes `ImageBlock`s to `agent.run(..., images=...)`.
- Transcript: record the attachment paths with the user entry, so `transcript_entries()` can show
  thumbnails after a reload. Serve thumbnails through the existing download route (images are
  already allowed by `img-src 'self'` in the CSP).
- Saved conversation: `session.block_to_dict` currently stores images as base64 inside
  `conversation.json`, which grows quickly. Store a file reference for images that came from project
  files, and load them back when the conversation is loaded. Coordinate with
  `feature/context-management`.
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

- `cad_copilot/` uses only the Python standard library, because it runs inside FreeCAD's bundled
  Python. It must keep working on Python 3.8.
- Nothing imports FreeCAD at module import time. Tools reach it through `FreeCADContext`
  (`cad_copilot/tools/fc.py`), so everything except the GUI can be unit-tested with plain Python.
- Tool schemas stay within the portable subset that `cad_copilot/tools/registry.py` enforces (no
  union types, no free-form objects), so every provider accepts them. Tools return compact, factual
  data the model can verify, and raise `ToolError` with a message that tells the model how to fix the
  call.
- Tools that change the document set `mutates=True`: each call becomes one undo step and is rolled
  back automatically if it fails or leaves invalid features. Anything that can cause harm outside the
  document sets `risky=True`, so the user approves it.
- Unit tests go in `tests/` and run without FreeCAD (use `FakeHttp` from `tests/conftest.py` and the
  fakes in `tests/test_web.py`). Integration tests go in `tests/freecad/`; CI runs them on FreeCAD 1.0
  and on the latest release. `python -m pyflakes cad_copilot InitGui.py` must pass.
- Update `README.md` and `docs/architecture.md` for user-visible or architectural changes.
- This file describes the work. In the PR that completes it, delete the file or turn it into user
  documentation.
