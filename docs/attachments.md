# Images and drawings

You can give the copilot a photo of a part, a hand sketch, a screenshot or a PDF drawing and ask it to
model it: *"Model this bracket from the attached drawing"*, *"Make a cover for this box, 2 mm wall"*.

## Attaching

| Where | How |
|---|---|
| App (desktop and web) | the paperclip in the corner of the message box, paste an image (**Ctrl+V**), or drop files on the page |
| FreeCAD panel | **Image...**, paste an image into the message box, or drop files on it |
| CLI | `chat --image drawing.pdf` (repeatable) for the first request, `/image FILE` in an interactive session |

In the app, dropped images and PDFs become attachments of your next message; CAD files dropped at the same
time are added to the project as before. Attachments show as thumbnails above the message box (**×**
removes one) and, once sent, in the conversation, where a click opens an image larger. They are kept with
the project's conversation, so they are still there after a reload.

Accepted: PNG, JPEG, WebP and GIF images, and PDF documents. Up to 8 attachments per message.

| Limit | Value | Why |
|---|---|---|
| image size | 3.75 MB | Anthropic's 5 MB limit once base64 encoded (the strictest provider) |
| image dimensions | 8000 pixels per side | Anthropic rejects larger images |
| PDF size | 10 MB, 100 pages | request size limits of Anthropic (32 MB) and Gemini (20 MB inline) |

The app and the FreeCAD panel scale large images down to 2560 pixels on the long side before sending
(drawings and screenshots stay PNG when that fits; photos become JPEG), and convert formats the models do
not take (BMP, TIFF, and HEIC where the browser can read it). The CLI and the server cannot decode images
(standard library only), so they check the limits and say what to do when a file is too large.

## Which models can see them

| Provider | Images | PDFs |
|---|---|---|
| Anthropic | yes | yes (`document` blocks) |
| Google Gemini | yes | yes (inline data) |
| OpenAI, OpenRouter | yes | yes (`file` content parts) |
| Other OpenAI-compatible servers (Ollama, LM Studio, vLLM, Groq, ...) | by model name | no |

Models known to take only text (for example `deepseek-chat`, `gpt-oss`, `qwen3:14b`, `llama3.1`) are
recognised by name; vision variants (`qwen3-vl`, `llava`, `...-vision`) count as vision models. When a model
cannot take an attachment, the app says so before sending (the message and its attachments stay), and so do the panel
and the CLI. Override the guess with the profile options (Settings, profile, **Options (JSON)**):

```json
{"vision": true, "pdf": false}
```

If you switch a conversation with images to a model without vision, the earlier images are replaced by a
short note for that model; the conversation keeps them.

For models without PDF support, attach the drawing as an image instead: export the page as PNG, or take a
screenshot.

## How the copilot works from an image

The system prompt asks the copilot to:

- describe what it sees first (the part, its features, the views of a drawing);
- read every dimension and its unit from a drawing, convert inches to millimetres, note the projection
  method and the tolerances and threads that matter, and never measure the image for a size that is not
  dimensioned;
- for photos and sketches, take sizes only from written dimensions or a scale reference (a ruler, a coin, a
  known bolt), and ask for missing key dimensions, or a photo with a reference, before building when a wrong
  guess would waste the work;
- state the dimensions it will use and which were read, derived or assumed, and build assumed values as
  parameters that are easy to change.

## Context and storage

Each image counts about 1,500 tokens and each PDF page about 2,500 when the copilot estimates the size of
a request. When a conversation gets long, attachments older than the last turns are replaced by a short
note for the model, like old screenshots (see [Long conversations](../README.md#long-conversations)).

The app stores each attachment once, under the hash of its bytes, in the project folder
(`<project>/attachments/`), and the conversation (`conversation.json`) keeps the attachment data, since
the model needs it again with every request. API: `POST /api/projects/<id>/attachments?name=F` (raw body)
returns an id, `POST /api/projects/<id>/chat` takes `attachments: [id, ...]`, and
`GET /api/projects/<id>/attachments/<id>` serves the file.
