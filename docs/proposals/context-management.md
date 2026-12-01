# Keep long conversations within the model's context window

**Branch:** `feature/context-management` · **Area:** agent, all front ends · **Size:** medium ·
**Related:** `feature/web-image-input`, `feature/project-version-history`

## Problem

The conversation only grows, and every model call sends all of it:

- `Agent.messages` is append-only by design (`cad_copilot/agent/agent.py`, and "Append-only history
  with raw replay" in `docs/architecture.md`). `Agent._generate()` sends
  `ChatRequest(self.system_prompt, self.messages, ...)` on every step.
- Each user turn adds a `<freecad_context>` block (up to 40 objects). A tool result can be up to
  24,000 characters (`MAX_RESULT_CHARS` in `cad_copilot/tools/registry.py`), and `capture_view` adds
  base64 PNGs.
- Web projects keep their conversation across server restarts (`conversation.json`), so a project
  used for a week only grows.
- At the limit, the turn fails with "The conversation is too long for this model (...). Start a new
  chat." (the `ContextLengthError` branch in `Agent.run`). The user loses the conversation and its
  context, and has to explain everything again.
- Cost grows with every step, because each step resends the whole history. Prompt caching only
  partly offsets this, and only for some providers.

## Goal

Conversations of any length keep working, with predictable cost per step. Provider-specific state
must stay valid: Anthropic thinking signatures and prompt caching, and Gemini thought signatures.

## Proposed design

### Compaction as a view over the full log

Keep `Agent.messages` as the complete, append-only log, which the transcript, saving and loading,
and export all use. Add `cad_copilot/agent/compaction.py` with a function that builds the **request
view**:

```
view = compact(messages, checkpoint, budget)  # -> List[Message] sent to the provider
```

- `checkpoint` is persisted state: `{"summary": str, "upto": int}`, meaning messages `[0, upto)` are
  replaced by the summary. Save it in the session `meta` (`messages_to_json(..., meta=...)` in
  `cad_copilot/agent/session.py`). Bump `FORMAT_VERSION` to 2, and keep loading version 1.
- Compute the view **once per user turn, at turn start**, never between steps of a tool loop. That
  keeps the view stable for all steps of the turn, so prompt caches stay valid, and it keeps tool
  calls and their results paired.
- Messages that the view rewrites lose `Message.raw`, so adapters rebuild them from neutral blocks,
  as they already do when the user switches provider. Only messages that the view passes through
  unchanged keep raw replay. Anthropic only needs thinking blocks for the current tool loop, so
  dropping them from older turns is allowed.

### Budget

- Add `Profile.context_window: int` (`cad_copilot/config.py`), defaulted from presets in
  `cad_copilot/llm/presets.py` or from known model names. `0` means unknown: use a conservative
  default (for example 128k) and learn the real limit from `ContextLengthError`.
- Estimate tokens without a tokenizer. Treat the last response's
  `usage.input_tokens + cache_read_tokens + cache_write_tokens` as the exact size of the previous
  request. Estimate new content at about 4 characters per token, and use a fixed estimate per image.
- Compact when the estimate passes about 70% of the window (configurable).

### Strategies, cheapest first

1. Replace images in tool results older than the last N turns with
   `[screenshot removed to save context]`.
2. Remove `<freecad_context>` blocks from all but the latest user turn.
3. Shorten tool results older than N turns to a head and tail (for example 1,500 characters) plus
   `[shortened]`.
4. Summarize: one extra provider call, with no tools, summarizes the turns before the last K into a
   structured note (goal, decisions, object names and roles, parameters, open issues, user
   preferences). The note goes in a `<conversation_summary>` user message at the start of the view,
   and the checkpoint advances. Run this call with the current profile, and allow an optional cheaper
   "summary profile" in settings.

Never cut between an assistant message with tool calls and the user message with its results.

### Reactive path

When `ContextLengthError` happens anyway, compact aggressively (strategies 1 to 4, smaller N and K)
and retry the step once. Show the existing error only if the retry also fails.

### User controls

- Behaviour settings: context management on or off, how many recent turns to keep verbatim, and the
  compaction threshold.
- CLI: a `/compact` command. Web: a "Compact conversation" item in the project menu. FreeCAD panel:
  an item in the ☰ menu.
- Emit `AgentEvent("status", {"state": "compacting"})` so front ends can show it.

## Acceptance criteria

- [ ] A scripted 200-turn conversation with large tool results and images (fake provider) never sends
      a request above the budget, and every request is well formed.
- [ ] Tool calls and tool results are always paired in the view. A checker runs on the request body
      each adapter produces (Anthropic, OpenAI-compatible, Gemini).
- [ ] With recorded Anthropic payloads that include thinking blocks, requests after compaction are
      accepted: no orphaned `tool_use` blocks and no thinking blocks with altered content.
- [ ] On `ContextLengthError`, the agent compacts, retries once and succeeds.
- [ ] The web transcript and Markdown export still show the full history after compaction.
- [ ] Conversations saved in format 1 still load.

## Tests

Unit tests only (`tests/test_agent.py`, `tests/test_anthropic.py`, `tests/test_openai.py`,
`tests/test_gemini.py`) with `FakeHttp`. No FreeCAD is needed.

## Open questions

- Should the summary be shown to the user, for example as a collapsible "Earlier conversation
  summarized" row?
- Default for N (recent turns kept verbatim): 6?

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
