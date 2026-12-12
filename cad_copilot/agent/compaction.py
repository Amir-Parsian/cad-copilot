"""Keep long conversations within the model's context window.

``Agent.messages`` stays the complete, append-only log of the conversation: the transcript, saving and
loading, and export all use it. What is sent to the provider is a *request view* that :func:`build_view`
derives from the log and a persisted :class:`Checkpoint`:

- messages before ``upto`` are replaced by ``summary`` (a ``<conversation_summary>`` block that leads the
  first kept user message);
- images in messages before ``images_upto`` (screenshots in tool results, and photos, sketches and PDF
  documents the user attached) are replaced by a short note;
- ``<freecad_context>`` blocks in messages before ``context_upto`` are dropped;
- tool results in messages before ``results_upto`` are shortened to a head and a tail;
- assistant messages before ``raw_from`` are *detached*: sent without the provider's reasoning state
  (``Message.raw``), see :meth:`cad_copilot.llm.base.Provider.detach`.

Why the boundaries live in a checkpoint instead of being recomputed for every request: providers bind state
to the exact history. Prompt caches match on prefixes, and Anthropic thinking blocks are only valid after
the history that produced them. So the checkpoint only changes in a *compaction event*, its boundaries only
move forward, and between events the view grows append-only. A compaction event detaches every assistant
message before it (removing a leading run of thinking blocks is allowed; replaying one after an edit to the
history before it is not).

Nothing here talks to a provider: the agent decides when to compact, estimates sizes and asks the model
for summaries (see ``Agent`` in ``agent.py``).
"""

from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass, fields, replace
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

from ..llm.types import DocumentBlock, ImageBlock, Message, TextBlock, ThinkingBlock, ToolCall, ToolResult, ToolSpec

DEFAULT_CONTEXT_WINDOW = 128000  # tokens, when neither the profile nor the model name tells
CHARS_PER_TOKEN = 4.0
IMAGE_TOKENS = 1500  # fixed estimate per image (a 1024 x 768 screenshot is about 800 to 1,100 tokens)
PAGE_TOKENS = 2500  # per page of an attached PDF (its text plus an image of the page)
BLOCK_TOKENS = 8  # framing of a message or a tool call / result
SUMMARY_TOKENS = 1500  # planning estimate for a summary that is not written yet

SHORTEN_HEAD = 1000  # a shortened tool result keeps this many characters from the start
SHORTEN_TAIL = 500  # ... and this many from the end
SHORTEN_MIN = 1800  # results up to this long are left alone

CONTEXT_PREFIX = "<freecad_context>"
SCREENSHOT_REMOVED = "[screenshot removed to save context]"
IMAGE_REMOVED = "[image removed to save context]"
DOCUMENT_REMOVED = "[PDF document%s removed to save context]"
INTERRUPTED_RESULT = "(no result: the tool call was interrupted)"

# --------------------------------------------------------------------------
# checkpoint
# --------------------------------------------------------------------------


@dataclass
class Checkpoint:
    """Persisted compaction state. Indices refer to ``Agent.messages``."""

    summary: str = ""
    upto: int = 0  # messages[:upto] are replaced by ``summary``
    images_upto: int = 0  # images before this message are replaced by a note
    context_upto: int = 0  # <freecad_context> blocks before this message are dropped
    results_upto: int = 0  # tool results before this message are shortened
    raw_from: int = 0  # assistant messages before this one are sent without provider state

    @property
    def empty(self) -> bool:
        return self == Checkpoint()

    def key(self) -> Tuple[Any, ...]:
        return (self.upto, self.images_upto, self.context_upto, self.results_upto, self.raw_from, self.summary)

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: Any, messages: Sequence[Message]) -> "Checkpoint":
        """A checkpoint read from a saved conversation, checked against its messages.

        Anything that does not fit (a hand-edited file, a truncated log) is dropped rather than trusted.
        """
        if not isinstance(data, dict):
            return cls()
        n = len(messages)
        values: Dict[str, Any] = {}
        for f in fields(cls):
            v = data.get(f.name, f.default)
            if f.name == "summary":
                values[f.name] = v if isinstance(v, str) else ""
            else:
                try:
                    values[f.name] = min(max(int(v), 0), n)
                except (TypeError, ValueError):
                    values[f.name] = 0
        ck = cls(**values)
        if ck.upto and (not ck.summary.strip() or not is_cut(messages, ck.upto)):
            ck.upto, ck.summary = 0, ""
        if not ck.upto:
            ck.summary = ""
        return ck


def same_view(a: Checkpoint, b: Checkpoint) -> bool:
    """Whether two checkpoints compact the same messages (``raw_from`` aside)."""
    return a.key()[:4] == b.key()[:4] and a.summary == b.summary


# --------------------------------------------------------------------------
# conversation structure
# --------------------------------------------------------------------------


def is_context(block: Any) -> bool:
    return isinstance(block, TextBlock) and block.text.startswith(CONTEXT_PREFIX)


def is_prompt(message: Message) -> bool:
    """A user message with something the user sent (not only tool results): the start of a turn."""
    return message.role == "user" and any(not isinstance(b, ToolResult) for b in message.content)


def turn_starts(messages: Sequence[Message]) -> List[int]:
    return [i for i, m in enumerate(messages) if is_prompt(m)]


def turn_boundary(messages: Sequence[Message], keep: int) -> int:
    """Index of the first message of the ``keep``-th most recent turn.

    0 when there are no more than ``keep`` turns (nothing is older), ``len(messages)`` for ``keep <= 0``.
    """
    if keep <= 0:
        return len(messages)
    starts = turn_starts(messages)
    return starts[-keep] if len(starts) > keep else 0


def is_cut(messages: Sequence[Message], i: int) -> bool:
    """Whether the history can be cut before message ``i``: no tool call is separated from its result,
    and a following user message cannot be merged into the part that is cut off."""
    n = len(messages)
    if i <= 0 or i > n:
        return False
    prev = messages[i - 1]
    if prev.role == "assistant" and prev.tool_calls:
        return False
    if i == n:
        return prev.role == "assistant"
    m = messages[i]
    return m.role == "user" and not m.tool_results


def summary_cut(messages: Sequence[Message], keep: int) -> int:
    """The latest cut at or before the start of the ``keep``-th most recent turn (0 if there is none)."""
    limit = turn_boundary(messages, keep) if keep > 0 else len(messages)
    for i in range(limit, 0, -1):
        if is_cut(messages, i):
            return i
    return 0


# --------------------------------------------------------------------------
# size estimates (no tokenizer: ~4 characters per token, a fixed size per image)
# --------------------------------------------------------------------------


def estimate_text(text: str) -> int:
    return int((len(text) + CHARS_PER_TOKEN - 1) // CHARS_PER_TOKEN)


def estimate_block(b: Any) -> int:
    if isinstance(b, (TextBlock, ThinkingBlock)):
        return estimate_text(b.text)
    if isinstance(b, ImageBlock):
        return IMAGE_TOKENS
    if isinstance(b, DocumentBlock):
        # the page count when known, else about one page per 100 kB
        pages = b.pages or max(1, int(len(b.data) * 3 // 4 // 100000))
        return PAGE_TOKENS * pages
    if isinstance(b, ToolCall):
        args = b.raw_arguments if b.parse_error and b.raw_arguments else json.dumps(b.arguments, ensure_ascii=False)
        return BLOCK_TOKENS + estimate_text(b.name) + estimate_text(args)
    if isinstance(b, ToolResult):
        return BLOCK_TOKENS + sum(estimate_block(c) for c in b.content)
    return 0


def estimate_message(m: Message) -> int:
    return BLOCK_TOKENS + sum(estimate_block(b) for b in m.content)


def estimate_messages(messages: Sequence[Message]) -> int:
    return sum(estimate_message(m) for m in messages)


def estimate_tools(tools: Sequence[ToolSpec]) -> int:
    return sum(BLOCK_TOKENS + estimate_text(t.name + t.description + json.dumps(t.parameters)) for t in tools)


# --------------------------------------------------------------------------
# the request view
# --------------------------------------------------------------------------


def detach_message(message: Message) -> Message:
    """``message`` without provider state: adapters rebuild it from its neutral blocks (no reasoning)."""
    if message.raw is None and not any(isinstance(b, ThinkingBlock) for b in message.content):
        return message
    return Message(message.role, [b for b in message.content if not isinstance(b, ThinkingBlock)])


def summary_block(summary: str) -> str:
    return (
        "<conversation_summary>\n"
        "The earlier part of this conversation was summarized to save context. The FreeCAD document is "
        "unchanged; use the tools to look up details the summary leaves out.\n\n"
        "%s\n</conversation_summary>" % summary.strip()
    )


def shorten_text(text: str) -> str:
    if len(text) <= SHORTEN_MIN:
        return text
    removed = len(text) - SHORTEN_HEAD - SHORTEN_TAIL
    return "%s\n... [shortened: %d characters removed to save context] ...\n%s" % (
        text[:SHORTEN_HEAD], removed, text[-SHORTEN_TAIL:])


def _trim_result(r: ToolResult, drop_images: bool, shorten: bool) -> ToolResult:
    content: List[Any] = list(r.content)
    changed = False
    if drop_images and any(isinstance(c, ImageBlock) for c in content):
        content = [TextBlock(SCREENSHOT_REMOVED) if isinstance(c, ImageBlock) else c for c in content]
        changed = True
    if shorten:
        text = "\n".join(c.text for c in content if isinstance(c, TextBlock))
        short = shorten_text(text)
        if short != text:
            content = [TextBlock(short)] + [c for c in content if not isinstance(c, TextBlock)]
            changed = True
    return ToolResult(r.tool_call_id, r.name, content, r.is_error) if changed else r


def _trim_user(m: Message, i: int, ck: Checkpoint) -> Message:
    drop_context, drop_images, shorten = i < ck.context_upto, i < ck.images_upto, i < ck.results_upto
    if not (drop_context or drop_images or shorten):
        return m
    content: List[Any] = []
    changed = False
    for b in m.content:
        if isinstance(b, ToolResult):
            nb = _trim_result(b, drop_images, shorten)
            changed = changed or nb is not b
            content.append(nb)
        elif drop_context and is_context(b):
            changed = True
        elif drop_images and isinstance(b, ImageBlock):
            changed = True
            content.append(TextBlock(IMAGE_REMOVED))
        elif drop_images and isinstance(b, DocumentBlock):
            changed = True
            content.append(TextBlock(DOCUMENT_REMOVED % (" " + b.name if b.name else "")))
        else:
            content.append(b)
    if not changed:
        return m
    return Message("user", content or [TextBlock("(document context removed)")])


def pair_tool_calls(messages: Sequence[Message]) -> List[Message]:
    """Answer every tool call in the next message and drop results whose call is not right before them.

    A log written by the agent is always paired; this guards against logs that are not (an older version,
    a crash between a tool call and its result) so that no provider rejects the request.
    """
    out: List[Message] = []
    for m in messages:
        prev_calls = out[-1].tool_calls if out and out[-1].role == "assistant" else []
        if m.role == "assistant":
            if prev_calls:
                out.append(Message("user", [_interrupted(c) for c in prev_calls]))
            out.append(m)
            continue
        ids = [c.id for c in prev_calls]
        if [r.tool_call_id for r in m.tool_results] == ids:
            out.append(m)
            continue
        by_id: Dict[str, ToolResult] = {}
        for r in m.tool_results:
            by_id.setdefault(r.tool_call_id, r)
        answers: List[Any] = []
        for c in prev_calls:
            if not any(a.tool_call_id == c.id for a in answers):
                answers.append(by_id.get(c.id) or _interrupted(c))
        others = [b for b in m.content if not isinstance(b, ToolResult)]
        out.append(Message("user", answers + others or [TextBlock("(earlier tool results omitted)")]))
    return out


def _interrupted(call: ToolCall) -> ToolResult:
    return ToolResult(call.id, call.name, [TextBlock(INTERRUPTED_RESULT)], is_error=True)


def build_view(
    messages: Sequence[Message],
    checkpoint: Optional[Checkpoint] = None,
    detach: Optional[Callable[[Message], Message]] = None,
) -> List[Message]:
    """The messages to send to the provider. Messages the view does not change are the log's own objects."""
    ck = checkpoint or Checkpoint()
    detach = detach or detach_message
    start = ck.upto if ck.upto and ck.summary else 0
    out: List[Message] = []
    for i in range(start, len(messages)):
        m = messages[i]
        if m.role == "user":
            out.append(_trim_user(m, i, ck))
        elif i < ck.raw_from:
            out.append(detach(m))
        else:
            out.append(m)
    if start:
        note = TextBlock(summary_block(ck.summary))
        if out and out[0].role == "user":
            out[0] = Message("user", [note] + list(out[0].content))
        else:
            out.insert(0, Message("user", [note]))
    return pair_tool_calls(out)


def pairing_problems(messages: Sequence[Message]) -> List[str]:
    """Problems that would make a provider reject the request (empty when it is well formed)."""
    problems: List[str] = []
    if messages and messages[0].role != "user":
        problems.append("the first message is not a user message")
    for i, m in enumerate(messages):
        if i and m.role == messages[i - 1].role == "assistant":
            problems.append("messages %d and %d are both assistant messages" % (i - 1, i))
        calls = messages[i - 1].tool_calls if i and messages[i - 1].role == "assistant" else []
        results = [r.tool_call_id for r in m.tool_results] if m.role == "user" else []
        if sorted(results) != sorted(c.id for c in calls):
            problems.append("message %d answers %s, expected %s" % (i, results, [c.id for c in calls]))
    if messages and messages[-1].role == "assistant" and messages[-1].tool_calls:
        problems.append("the last message has unanswered tool calls")
    return problems


# --------------------------------------------------------------------------
# planning a compaction event
# --------------------------------------------------------------------------

SUMMARY_PLACEHOLDER = "x" * int(SUMMARY_TOKENS * CHARS_PER_TOKEN)

MODE_AUTO = "auto"  # at turn start, when the request passes the threshold
MODE_REACTIVE = "reactive"  # after the provider said the request is too long
MODE_MANUAL = "manual"  # the user asked for it (/compact)


def _advance(ck: Checkpoint, n: int, **bounds: int) -> Checkpoint:
    new = replace(ck, **{k: max(getattr(ck, k), v) for k, v in bounds.items()})
    if "upto" in bounds and new.upto > ck.upto:
        new.summary = SUMMARY_PLACEHOLDER
    if not same_view(new, ck):
        new.raw_from = max(ck.raw_from, n)
    return new


def candidates(messages: Sequence[Message], current: Checkpoint, keep_turns: int, mode: str) -> List[Checkpoint]:
    """Possible next checkpoints, cheapest (least lossy) first.

    A candidate whose ``upto`` is past ``current.upto`` still needs its summary written: its ``summary`` is
    :data:`SUMMARY_PLACEHOLDER`, sized like a real one for estimates.
    """
    n = len(messages)
    keep = max(1, int(keep_turns))
    out: List[Checkpoint] = []
    if mode == MODE_MANUAL:
        pruned = _advance(current, n, images_upto=turn_boundary(messages, keep), context_upto=turn_boundary(messages, 1),
                          results_upto=turn_boundary(messages, keep))
        cut = summary_cut(messages, 0)
        out.append(_advance(pruned, n, upto=cut) if cut > current.upto else pruned)
    elif mode == MODE_REACTIVE:
        start = turn_boundary(messages, 1)
        r1 = _advance(current, n, images_upto=start, context_upto=start, results_upto=start)
        out.append(r1)
        cut = summary_cut(messages, 1)
        r2 = _advance(r1, n, upto=cut) if cut > current.upto else r1
        out.append(r2)
        # last resort: the current turn's own screenshots and long results, all but the newest message
        out.append(_advance(r2, n, images_upto=n - 1, results_upto=n - 1))
    else:
        old = turn_boundary(messages, keep)
        c1 = _advance(current, n, images_upto=old)
        c2 = _advance(c1, n, context_upto=turn_boundary(messages, 1))
        c3 = _advance(c2, n, results_upto=old)
        out += [c1, c2, c3]
        for k in range(keep, 0, -1):
            cut = summary_cut(messages, k)
            if cut > current.upto:
                out.append(_advance(c3, n, upto=cut))
    unique: List[Checkpoint] = []
    for c in out:
        if not same_view(c, current) and not any(same_view(c, u) for u in unique):
            unique.append(c)
    return unique


def plan(
    messages: Sequence[Message],
    current: Checkpoint,
    estimate: Callable[[Checkpoint], int],
    target: int,
    keep_turns: int,
    mode: str = MODE_AUTO,
) -> Optional[Checkpoint]:
    """The first candidate whose request fits ``target`` tokens, else the most compact one; None if
    there is nothing to compact. Candidates that would not make the request smaller are skipped (each
    change restarts prompt caches), except that manual compaction always takes its one candidate."""
    options = candidates(messages, current, keep_turns, mode)
    if mode == MODE_MANUAL or not options:
        return options[-1] if options else None
    now = estimate(current)
    best: Optional[Tuple[int, Checkpoint]] = None
    for c in options:
        size = estimate(c)
        if size >= now:
            continue
        if size <= target:
            return c
        if best is None or size < best[0]:
            best = (size, c)
    return best[1] if best else None


# --------------------------------------------------------------------------
# summaries
# --------------------------------------------------------------------------

SUMMARY_SYSTEM = """\
You write summaries of conversations between a user and CAD Copilot, an AI assistant that builds and \
changes 3D models in FreeCAD by calling tools. The summary replaces the earlier part of the conversation: \
the assistant continues the work with only the summary and the most recent messages. The FreeCAD \
document itself is kept, and each new user message comes with a fresh snapshot of it, so describe the \
work and the reasons behind it rather than listing every object."""

SUMMARY_INSTRUCTIONS = """\
Summarize the conversation below{previous_note}. Write a structured note with these sections, leaving \
out any that would be empty:

## Goal
What the user wants to build or change, and what it is for.
## Model
Objects that matter, with their internal Name, their Label and their role (for example "Pad001 / \
"Base plate": the 4 mm base"), and the modelling style in use (Part or PartDesign).
## Decisions and parameters
Dimensions, parameters, spreadsheet aliases and expressions, materials, tolerances and design decisions, \
with the reason when one was given.
## User preferences
Instructions and preferences from the user that should keep applying.
## Open issues
Work not finished yet, errors not resolved, questions still open, and the next step if one was agreed.

Keep exact names, numbers, units and file paths. Leave out how tool calls were made and attempts that \
were undone, unless they matter for what comes next. Use the user's language. At most about 800 words.
{previous}
<conversation>
{conversation}
</conversation>"""

_SUMMARY_TEXT_CHARS = 6000
_SUMMARY_ARGS_CHARS = 1500
_SUMMARY_RESULT_CHARS = 2000


def _clip(text: str, limit: int) -> str:
    text = text.strip()
    return text if len(text) <= limit else text[: limit - 40] + " ... [%d characters left out]" % (len(text) - limit + 40)


def render_message(m: Message) -> str:
    """One message as plain text for the summarizer (document snapshots and images left out)."""
    lines: List[str] = []
    if m.role == "user":
        texts = [b.text for b in m.content if isinstance(b, TextBlock) and not is_context(b)]
        images = sum(1 for b in m.content if isinstance(b, ImageBlock))
        docs = [b.name or "document" for b in m.content if isinstance(b, DocumentBlock)]
        if texts or images or docs:
            lines.append("### User")
            lines += [_clip(t, _SUMMARY_TEXT_CHARS) for t in texts]
            if images:
                lines.append("[%d image(s) attached]" % images)
            if docs:
                lines.append("[PDF attached: %s]" % ", ".join(docs))
        for r in m.tool_results:
            state = "error" if r.is_error else "ok"
            extra = " [+%d image(s)]" % len(r.images) if r.images else ""
            lines.append("Result of %s (%s)%s: %s" % (r.name, state, extra, _clip(r.text, _SUMMARY_RESULT_CHARS)))
    else:
        if m.text.strip():
            lines.append("### Assistant")
            lines.append(_clip(m.text, _SUMMARY_TEXT_CHARS))
        for c in m.tool_calls:
            args = json.dumps(c.arguments, ensure_ascii=False)
            lines.append("Tool call %s %s" % (c.name, _clip(args, _SUMMARY_ARGS_CHARS)))
    return "\n".join(lines)


def summary_chunks(messages: Sequence[Message], max_tokens: int) -> List[str]:
    """The messages as transcript text, split into pieces of at most about ``max_tokens`` tokens."""
    chunks: List[str] = []
    current: List[str] = []
    size = 0
    for m in messages:
        text = render_message(m)
        if not text:
            continue
        t = estimate_text(text)
        if current and size + t > max_tokens:
            chunks.append("\n".join(current))
            current, size = [], 0
        current.append(text)
        size += t
    if current:
        chunks.append("\n".join(current))
    return chunks


def summary_prompt(conversation: str, previous: str = "") -> str:
    if previous.strip():
        prev = "\n<previous_summary>\n%s\n</previous_summary>\n" % previous.strip()
        note = ", which continues from the previous summary below: merge both into one updated summary"
    else:
        prev, note = "", ""
    return SUMMARY_INSTRUCTIONS.format(previous_note=note, previous=prev, conversation=conversation)


def _k(n: Any) -> str:
    n = int(n or 0)
    return "%.0fk" % (n / 1000.0) if n >= 1000 else str(n)


def describe(info: Dict[str, Any]) -> str:
    """A ``compacted`` event as one line for the user."""
    if not info.get("changed"):
        if info.get("error"):
            return "Could not compact the conversation (%s)." % info["error"]
        return "Nothing to compact yet."
    text = "Compacted the conversation for the model (about %s to %s tokens); the full history stays here." % (
        _k(info.get("before")), _k(info.get("after")))
    if info.get("summarized_turns"):
        text += " Summarized %d earlier turn(s)." % info["summarized_turns"]
    if info.get("error"):
        text += " The summary failed (%s), so only old screenshots, snapshots and tool results were trimmed." % info["error"]
    return text


# --------------------------------------------------------------------------
# provider errors
# --------------------------------------------------------------------------

_NUM = r"(\d[\d,.]*)"
_LIMIT_PATTERNS = [
    re.compile(r"tokens?\s*>\s*" + _NUM, re.I),  # Anthropic: "prompt is too long: 215000 tokens > 200000 maximum"
    re.compile(r"maximum context length is\s*" + _NUM, re.I),  # OpenAI, vLLM
    re.compile(r"maximum number of tokens allowed\s*\(?" + _NUM, re.I),  # Gemini
    re.compile(r"available context size\s*\(\s*" + _NUM, re.I),  # llama.cpp
    re.compile(r"context (?:window|length|size)(?: of| is)?\s*" + _NUM, re.I),
    re.compile(r"limit of\s*" + _NUM + r"\s*tokens", re.I),  # OpenAI: "exceed the configured limit of 272000 tokens"
]
_REQUESTED_PATTERNS = [
    re.compile(_NUM + r"\s*tokens?\s*>", re.I),
    re.compile(r"resulted in\s*" + _NUM + r"\s*tokens", re.I),
    re.compile(r"\(\s*" + _NUM + r"\s*in the messages", re.I),
    re.compile(r"input token count\s*\(?" + _NUM, re.I),
    re.compile(r"request\s*\(\s*" + _NUM + r"\s*tokens\s*\)", re.I),
]


def _number(text: str) -> Optional[int]:
    try:
        return int(text.replace(",", "").split(".")[0])
    except ValueError:
        return None


def parse_context_error(message: str) -> Tuple[Optional[int], Optional[int]]:
    """(tokens requested, context limit) from a provider's "too long" message, where it says them."""

    def first(patterns: List[Any]) -> Optional[int]:
        for p in patterns:
            m = p.search(message or "")
            if m:
                value = _number(m.group(1))
                if value and value >= 1000:
                    return value
        return None

    return first(_REQUESTED_PATTERNS), first(_LIMIT_PATTERNS)
