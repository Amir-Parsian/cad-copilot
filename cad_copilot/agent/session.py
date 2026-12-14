"""Save / load conversations (JSON) and export readable transcripts (Markdown).

Format 2 stores the compaction checkpoint (``agent/compaction.py``) in ``meta["checkpoint"]``; the
messages are always the complete history. Format 1 files (no checkpoint) still load.
"""

from __future__ import annotations

import json
import time
from typing import Any, Dict, List, NamedTuple, Optional

from ..llm.types import DocumentBlock, ImageBlock, Message, TextBlock, ThinkingBlock, ToolCall, ToolResult
from ..llm.attachments import describe as describe_attachment
from .compaction import Checkpoint

FORMAT_VERSION = 2
READABLE_FORMATS = (1, 2)
# the answer to tool calls saved without a result: the process ended while they ran
INTERRUPTED_TOOL = ("Not finished: the CAD engine stopped while this tool was running (it hung and was ended, "
                    "or it crashed). The model was reopened as last saved, so "
                    "changes made earlier in this request may be gone; check the model before going on, and "
                    "do not retry this operation unchanged.")


def block_to_dict(b: Any) -> Dict[str, Any]:
    if isinstance(b, TextBlock):
        return {"type": "text", "text": b.text}
    if isinstance(b, ImageBlock):
        return {"type": "image", "media_type": b.media_type, "data": b.data}
    if isinstance(b, DocumentBlock):
        return {"type": "document", "media_type": b.media_type, "name": b.name, "pages": b.pages, "data": b.data}
    if isinstance(b, ThinkingBlock):
        return {"type": "thinking", "text": b.text}
    if isinstance(b, ToolCall):
        return {"type": "tool_call", "id": b.id, "name": b.name, "arguments": b.arguments,
                "raw_arguments": b.raw_arguments, "parse_error": b.parse_error}
    if isinstance(b, ToolResult):
        return {"type": "tool_result", "tool_call_id": b.tool_call_id, "name": b.name, "is_error": b.is_error,
                "content": [block_to_dict(c) for c in b.content]}
    raise TypeError("unknown block %r" % (b,))


def block_from_dict(d: Dict[str, Any]) -> Any:
    t = d.get("type")
    if t == "text":
        return TextBlock(d.get("text", ""))
    if t == "image":
        return ImageBlock(d.get("data", ""), d.get("media_type", "image/png"))
    if t == "document":
        return DocumentBlock(d.get("data", ""), d.get("media_type", "application/pdf"), d.get("name") or "",
                             int(d.get("pages") or 0))
    if t == "thinking":
        return ThinkingBlock(d.get("text", ""))
    if t == "tool_call":
        return ToolCall(d["id"], d["name"], d.get("arguments") or {}, d.get("raw_arguments"), d.get("parse_error"))
    if t == "tool_result":
        return ToolResult(d["tool_call_id"], d.get("name", ""), [block_from_dict(c) for c in d.get("content", [])],
                          bool(d.get("is_error")))
    raise ValueError("unknown block type %r" % t)


class Session(NamedTuple):
    messages: List[Message]
    checkpoint: Checkpoint
    meta: Dict[str, Any]


def messages_to_json(messages: List[Message], meta: Optional[Dict[str, Any]] = None,
                     checkpoint: Optional[Checkpoint] = None) -> str:
    meta = dict(meta or {})
    if checkpoint is not None and not checkpoint.empty:
        meta["checkpoint"] = checkpoint.to_dict()
    data = {
        "format": FORMAT_VERSION,
        "saved": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "meta": meta,
        "messages": [
            {"role": m.role, "content": [block_to_dict(b) for b in m.content], "raw": m.raw} for m in messages
        ],
    }
    return json.dumps(data, ensure_ascii=False, indent=1)


def read_session(text: str) -> Session:
    """A saved conversation: its complete messages, compaction checkpoint and meta data."""
    data = json.loads(text)
    if not isinstance(data, dict) or data.get("format") not in READABLE_FORMATS:
        raise ValueError("unsupported conversation format %r" % (data.get("format") if isinstance(data, dict) else None))
    messages = [_repair(Message(m["role"], [block_from_dict(b) for b in m["content"]], m.get("raw")))
                for m in data["messages"]]
    if messages and messages[-1].role == "assistant" and messages[-1].tool_calls:
        # saved while its tools ran (web/service.py), and the process ended before they returned
        messages.append(Message("user", [ToolResult(c.id, c.name, [TextBlock(INTERRUPTED_TOOL)], is_error=True)
                                         for c in messages[-1].tool_calls]))
    meta = data.get("meta") if isinstance(data.get("meta"), dict) else {}
    return Session(messages, Checkpoint.from_dict(meta.get("checkpoint"), messages), meta)


def _repair(message: Message) -> Message:
    """A blank assistant turn saved by an older version (after a refusal or an empty reply) as the note the
    agent stores now: providers reject empty assistant turns, so the conversation could not continue."""
    if message.is_blank:
        from .agent import EMPTY_REPLY

        return Message.assistant(EMPTY_REPLY)
    return message


def messages_from_json(text: str) -> List[Message]:
    return read_session(text).messages


def agent_to_json(agent: Any, meta: Optional[Dict[str, Any]] = None) -> str:
    """Save an agent's conversation, with its compaction state."""
    return messages_to_json(agent.messages, meta, agent.checkpoint)


def load_agent(agent: Any, text: str) -> Session:
    """Continue a saved conversation in ``agent``."""
    session = read_session(text)
    agent.restore(session.messages, session.checkpoint)
    return session


def transcript_markdown(messages: List[Message]) -> str:
    out = ["# CAD Copilot transcript", ""]
    for m in messages:
        if m.role == "user":
            texts = [b.text for b in m.content if isinstance(b, TextBlock) and not b.text.startswith("<freecad_context>")]
            attached = ["*[%s attached]*" % describe_attachment(b) for b in m.attachments]
            if texts or attached:
                out += ["## User", "", "\n\n".join(texts + attached), ""]
            for r in m.tool_results:
                status = "error" if r.is_error else "ok"
                out += ["<details><summary>%s result (%s)</summary>" % (r.name, status), "", "```", r.text[:4000], "```",
                        "</details>", ""]
        else:
            if m.text:
                out += ["## Copilot", "", m.text, ""]
            for c in m.tool_calls:
                out += ["**Tool call** `%s`" % c.name, "", "```json", json.dumps(c.arguments, indent=1)[:4000], "```", ""]
    return "\n".join(out)
