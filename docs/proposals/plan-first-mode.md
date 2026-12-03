# Plan-first mode: propose a modelling plan before changing the model

**Branch:** `feature/plan-first-mode` · **Area:** agent, tools, all front ends · **Size:** medium ·
**Related:** context management and the MCP server (both on `main`)

## Problem

The agent starts changing the model as soon as a request arrives. The prompt tells it to "make a
sensible engineering assumption ... Ask first only when a wrong guess would waste significant work"
(`cad_copilot/agent/prompts.py`), but nothing structured supports asking. For large or ambiguous
requests ("design an enclosure for this PCB with a snap-fit lid"):

- A wrong early assumption (Part vs PartDesign, wall thickness, which face is the "top") wastes many
  of the 40 steps (`max_steps`) and many tokens.
- The user only sees the misunderstanding at the end, then has to undo the turn and explain again.

## What's on `main` that this builds on

- **Approvals are unchanged:** the `Approver` is still `(tool, args) -> bool`
  (`cad_copilot/agent/agent.py`). The web app's `_approver` emits `approval_request` and waits, and
  `answer_approval` accepts `run`, `always` or `deny` (`cad_copilot/web/service.py`). The CLI uses
  `cli_approver`, and the panel shows a dialog.
- **The MCP server exposes every registered tool** (`cad_copilot/mcp/server.py`). An MCP client has
  no plan approval UI, so `propose_plan` and `update_plan` must not be listed there, and plan-mode
  gating must not apply to MCP calls.
- **Compaction turns:** the web app now runs "Compact conversation" as a turn of its own
  (`start_compact`, `POST /compact`). Gating must not touch it. When compaction summarizes old turns,
  an approved plan from an earlier turn becomes part of the summary, which is fine: approval is per
  turn.
- **Settings:** the Behaviour tab (`cad_copilot/gui/settings_dialog.py`) and `Settings`
  (`cad_copilot/config.py`) gained context-management fields. Add `plan_mode` next to them.

## Goal

An optional mode in which the copilot first presents a short plan (approach, assumptions, steps,
questions). The user approves it, edits it, or cancels. Changes start only after approval, and the
plan's progress is visible while it runs.

## Proposed design

### Setting

Add `plan_mode: off | auto | always` to `Settings` (`cad_copilot/config.py`), the Behaviour tab in
`settings_dialog.py`, a "Plan first" toggle in the web composer, and a `--plan` flag for the CLI
`chat` command.

- `off`: today's behaviour.
- `auto`: the model decides. Prompt guidance: plan first for requests that need more than about 5
  features, or that are ambiguous in a way that matters.
- `always`: every request that would change the model must start with a plan.

### Tools

- **`propose_plan`** (non-mutating; a new flag `interactive=True`, or reuse the approval path):
  - `summary`: string
  - `assumptions`: array of strings
  - `steps`: array of `{title, details}`
  - `questions`: array of strings (optional)

  It pauses the turn and asks the user through the same mechanism as approvals (`Approver` in
  `cad_copilot/agent/agent.py`). Generalize it so it can carry a structured "plan" request, not only
  `(tool, args)`. The tool result is `{"decision": "approved"}`, or
  `{"decision": "changes_requested", "feedback": "..."}`, or `cancelled` (which ends the turn).
- **`update_plan`** (optional, non-mutating): marks steps done or in progress, so the UI can show a
  live checklist.

### Gating

With `always`, until a plan is approved in the current turn, `Agent._run_tool` rejects calls to tools
with `mutates=True` or `risky=True`, with an error like: "Plan mode: call propose_plan and wait for
approval before changing the model." Read-only tools stay allowed, so the model can inspect first.
Keep the "approved" flag in the tool context state and reset it in `begin_turn`.

### Front ends

- **Web:** send an `approval_request` event with `kind: "plan"` and the structured payload. Render it
  as a card with the steps, assumptions and questions (answerable inline), and buttons **Approve**,
  **Request changes** (with a text box) and **Cancel**. The decision goes through `POST /approve`
  with a `feedback` field. `update_plan` events update the checklist.
- **FreeCAD panel:** the same as a dialog or an inline card (`cad_copilot/gui/panel.py`).
- **CLI:** print the plan, then prompt `[a]pprove / [c]hange / [q]uit` (`cli_approver` in
  `cad_copilot/cli.py`).
- Rows in the saved transcript must replay correctly (`transcript_entries()`).
- **MCP:** leave `propose_plan` and `update_plan` out of `tools/list` (for example with a tool flag
  such as `interactive=True` that the MCP server filters, as it filters `run_python` without
  `--allow-python`).

## Acceptance criteria

- [ ] With `always`, a mutating call before approval is rejected with the guidance message, and the
      model then proposes a plan.
- [ ] Approve: mutating tools run for the rest of the turn. Request changes: the feedback reaches the
      model as the tool result, and it sends a revised plan. Cancel: the turn ends with nothing
      changed.
- [ ] Works in the web app (including a page reload while a plan waits for a decision), the FreeCAD
      panel and the CLI.
- [ ] `off` behaves exactly as today. Existing tests pass unchanged.
- [ ] The MCP server doesn't list `propose_plan` or `update_plan`, and plan mode never blocks MCP
      tool calls.

## Tests

Unit tests with a fake provider (`tests/test_agent.py`, `tests/test_web.py`): gating, the three
decisions, the web event flow, and reconnecting mid-approval.

## Open questions

- In `auto` mode, should there be a hard threshold (for example "always plan when the model wants
  more than 10 tool calls") in addition to the model's judgement?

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
