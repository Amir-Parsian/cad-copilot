"""Save / load conversations (JSON) and export readable transcripts (Markdown)."""

from __future__ import annotations

import json
import time
from typing import Any, Dict, List

from ..llm.types import ImageBlock, Message, TextBlock, ThinkingBlock, ToolCall, ToolResult

FORMAT_VERSION = 1


def block_to_dict(b: Any) -> Dict[str, Any]:
    if isinstance(b, TextBlock):
        return {"type": "text", "text": b.text}
    if isinstance(b, ImageBlock):
        return {"type": "image", "media_type": b.media_type, "data": b.data}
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
    if t == "thinking":
        return ThinkingBlock(d.get("text", ""))
    if t == "tool_call":
        return ToolCall(d["id"], d["name"], d.get("arguments") or {}, d.get("raw_arguments"), d.get("parse_error"))
    if t == "tool_result":
        return ToolResult(d["tool_call_id"], d.get("name", ""), [block_from_dict(c) for c in d.get("content", [])],
                          bool(d.get("is_error")))
    raise ValueError("unknown block type %r" % t)


def messages_to_json(messages: List[Message], meta: Dict[str, Any] = None) -> str:
    data = {
        "format": FORMAT_VERSION,
        "saved": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "meta": meta or {},
        "messages": [
            {"role": m.role, "content": [block_to_dict(b) for b in m.content], "raw": m.raw} for m in messages
        ],
    }
    return json.dumps(data, ensure_ascii=False, indent=1)


def messages_from_json(text: str) -> List[Message]:
    data = json.loads(text)
    if data.get("format") != FORMAT_VERSION:
        raise ValueError("unsupported conversation format %r" % data.get("format"))
    return [Message(m["role"], [block_from_dict(b) for b in m["content"]], m.get("raw")) for m in data["messages"]]


def transcript_markdown(messages: List[Message]) -> str:
    out = ["# CAD Copilot transcript", ""]
    for m in messages:
        if m.role == "user":
            texts = [b.text for b in m.content if isinstance(b, TextBlock) and not b.text.startswith("<freecad_context>")]
            if texts:
                out += ["## User", "", "\n\n".join(texts), ""]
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
