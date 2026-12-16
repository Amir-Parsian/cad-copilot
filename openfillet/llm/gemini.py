"""Google Gemini (Generative Language API) adapter.

Options (``ProviderConfig.options``):

``include_thoughts``  stream thought summaries into the chat (default False).
``thinking_level``    Gemini 3 style thinking level ("low" | "high"), optional.
``thinking_budget``   Gemini 2.5 style thinking token budget (int), optional.
``schema_mode``       "parameters" (default; JSON schema converted to the
                      OpenAPI subset Gemini accepts) or "json_schema" (send the
                      schema unchanged as ``parametersJsonSchema``).
``tool_images``       "inline" (default) adds tool images as inline data next to
                      the function responses; "drop" omits them.

Model turns are replayed with their raw parts so thought signatures survive, also in
compacted conversations (``detach`` keeps them).

Prompt caching: Gemini 2.5 and later cache repeated request prefixes implicitly (no
storage fee) and report the cached share as ``cachedContentTokenCount``. The request
puts the stable parts first (system instruction, tools) and the conversation only grows
at the end between compactions, so consecutive steps share their prefix. Explicit
context caches (``cachedContents``) are not used: they bill storage per hour.
"""

from __future__ import annotations

import json
from typing import Any, Dict, List, Optional, Set

from .attachments import omitted_note
from .base import Provider, ProviderError, StreamCallback
from .http import CancelToken, HTTPStatusError
from .types import (
    STOP_END,
    STOP_MAX_TOKENS,
    STOP_OTHER,
    STOP_REFUSAL,
    STOP_TOOL_USE,
    ChatRequest,
    ChatResponse,
    DocumentBlock,
    ImageBlock,
    Message,
    StreamEvent,
    TextBlock,
    ThinkingBlock,
    ToolCall,
    ToolResult,
    Usage,
)

DEFAULT_BASE_URL = "https://generativelanguage.googleapis.com/v1beta"

_STOP_MAP = {
    "STOP": STOP_END,
    "MAX_TOKENS": STOP_MAX_TOKENS,
    "SAFETY": STOP_REFUSAL,
    "RECITATION": STOP_REFUSAL,
    "PROHIBITED_CONTENT": STOP_REFUSAL,
    "BLOCKLIST": STOP_REFUSAL,
    "SPII": STOP_REFUSAL,
}

_ALLOWED_SCHEMA_KEYS = {
    "type",
    "format",
    "title",
    "description",
    "nullable",
    "enum",
    "maxItems",
    "minItems",
    "properties",
    "required",
    "minProperties",
    "maxProperties",
    "minLength",
    "maxLength",
    "pattern",
    "anyOf",
    "items",
    "minimum",
    "maximum",
}

GENERATED_ID_PREFIX = "gcall_"


def to_gemini_schema(schema: Any) -> Any:
    """Reduce a JSON schema to the OpenAPI subset Gemini's ``parameters`` accepts."""
    if isinstance(schema, list):
        return [to_gemini_schema(s) for s in schema]
    if not isinstance(schema, dict):
        return schema
    out: Dict[str, Any] = {}
    for key, value in schema.items():
        if key not in _ALLOWED_SCHEMA_KEYS:
            continue
        if key == "type" and isinstance(value, list):
            types = [t for t in value if t != "null"]
            if "null" in value:
                out["nullable"] = True
            value = types[0] if types else "string"
        if key == "properties":
            value = {k: to_gemini_schema(v) for k, v in value.items()}
        elif key in ("items",):
            value = to_gemini_schema(value)
        elif key == "anyOf":
            value = [to_gemini_schema(v) for v in value]
        elif key == "enum":
            value = [str(v) for v in value]
        out[key] = value
    if out.get("type") == "object" and not out.get("properties"):
        # Gemini rejects OBJECT schemas without properties; accept a JSON string instead.
        out = {"type": "string", "description": (out.get("description", "") + " (JSON object as a string)").strip()}
    return out


class GeminiProvider(Provider):
    kind = "gemini"

    def detach(self, message: Message) -> Message:
        # Thought signatures are not bound to the history before them, and Gemini requires them on the
        # function calls of the current turn, so compacted views replay model turns unchanged.
        return message

    def _headers(self) -> Dict[str, str]:
        headers = {"x-goog-api-key": self.config.resolved_api_key()}
        headers.update(self.config.extra_headers)
        return headers

    # ------------------------------------------------------------------
    def build_body(self, request: ChatRequest) -> Dict[str, Any]:
        opts = self.config.options
        body: Dict[str, Any] = {"contents": self.convert_messages(request.messages)}
        if request.system:
            body["systemInstruction"] = {"parts": [{"text": request.system}]}
        if request.tools:
            decls = []
            for t in request.tools:
                decl: Dict[str, Any] = {"name": t.name, "description": t.description}
                if opts.get("schema_mode") == "json_schema":
                    decl["parametersJsonSchema"] = t.parameters
                else:
                    decl["parameters"] = to_gemini_schema(t.parameters)
                decls.append(decl)
            body["tools"] = [{"functionDeclarations": decls}]
        gen: Dict[str, Any] = {}
        limit = request.max_tokens or self.config.max_tokens
        if limit:
            gen["maxOutputTokens"] = limit
        thinking: Dict[str, Any] = {}
        if opts.get("include_thoughts"):
            thinking["includeThoughts"] = True
        if opts.get("thinking_level"):
            thinking["thinkingLevel"] = opts["thinking_level"]
        if opts.get("thinking_budget") not in (None, ""):
            thinking["thinkingBudget"] = int(opts["thinking_budget"])
        if thinking:
            gen["thinkingConfig"] = thinking
        if gen:
            body["generationConfig"] = gen
        return body

    def convert_messages(self, messages: List[Message]) -> List[Dict[str, Any]]:
        out: List[Dict[str, Any]] = []
        native_ids: Set[str] = set()
        for msg in messages:
            if msg.role == "assistant":
                raw = msg.raw_for(self.kind)
                if raw is not None and not msg.is_blank:  # a blank turn is sent as "(no output)" below
                    for part in raw:
                        fc = part.get("functionCall") if isinstance(part, dict) else None
                        if fc and fc.get("id"):
                            native_ids.add(fc["id"])
                    out.append({"role": "model", "parts": raw})
                    continue
                parts: List[Dict[str, Any]] = []
                if msg.text.strip():
                    parts.append({"text": msg.text})
                for c in msg.tool_calls:
                    parts.append({"functionCall": {"name": c.name, "args": c.arguments or {}}})
                out.append({"role": "model", "parts": parts or [{"text": "(no output)"}]})
                continue

            parts = []
            images: List[Dict[str, Any]] = []
            for b in msg.content:
                if isinstance(b, ToolResult):
                    key = "error" if b.is_error else "result"
                    fr: Dict[str, Any] = {"name": b.name, "response": {key: b.text or "(no output)"}}
                    if b.tool_call_id in native_ids:
                        fr["id"] = b.tool_call_id
                    parts.append({"functionResponse": fr})
                    if self.config.options.get("tool_images", "inline") == "inline" and self.supports_images:
                        images.extend(_inline(i) for i in b.images)
                elif isinstance(b, TextBlock) and b.text:
                    parts.append({"text": b.text})
                elif isinstance(b, ImageBlock):
                    parts.append(_inline(b) if self.supports_images else {"text": omitted_note(b)})
                elif isinstance(b, DocumentBlock):
                    parts.append(_inline(b) if self.supports_documents else {"text": omitted_note(b)})
            parts.extend(images)
            out.append({"role": "user", "parts": parts or [{"text": "(empty)"}]})
        return out

    # ------------------------------------------------------------------
    def generate(
        self,
        request: ChatRequest,
        on_event: Optional[StreamCallback] = None,
        cancel: Optional[CancelToken] = None,
    ) -> ChatResponse:
        if not self.config.resolved_api_key():
            raise ProviderError("no API key configured for Gemini (set it in the profile or GEMINI_API_KEY)")
        base = self.config.base_url or DEFAULT_BASE_URL
        body = self.build_body(request)
        model = self.config.model
        if not model.startswith("models/") and not model.startswith("tunedModels/"):
            model = "models/" + model
        try:
            if self.config.stream:
                url = self._join_url(base, "%s:streamGenerateContent?alt=sse" % model)
                chunks = []
                emit = on_event or (lambda e: None)
                for _event, data in self._stream_events(url, self._headers(), body, cancel):
                    try:
                        chunk = json.loads(data)
                    except ValueError:
                        continue
                    if chunk.get("error"):
                        raise ProviderError(str(chunk["error"].get("message", chunk["error"])))
                    for part in _parts(chunk):
                        if part.get("text"):
                            emit(StreamEvent("thinking" if part.get("thought") else "text", part["text"]))
                        if part.get("functionCall"):
                            emit(StreamEvent("tool_call_start", tool_name=part["functionCall"].get("name")))
                    chunks.append(chunk)
                if not any(_finished(c) for c in chunks):
                    raise self._incomplete("finishReason")
                return self.parse_chunks(chunks)
            url = self._join_url(base, "%s:generateContent" % model)
            data = self.http.post_json(url, self._headers(), body, cancel)
            return self.parse_chunks([data])
        except HTTPStatusError as exc:
            raise self._wrap_http_error(exc)

    def parse_chunks(self, chunks: List[Dict[str, Any]]) -> ChatResponse:
        parts: List[Dict[str, Any]] = []
        finish: Optional[str] = None
        usage = Usage()
        model: Optional[str] = None
        block_reason: Optional[str] = None
        for chunk in chunks:
            model = chunk.get("modelVersion") or model
            fb = chunk.get("promptFeedback") or {}
            if fb.get("blockReason"):
                block_reason = fb["blockReason"]
            cands = chunk.get("candidates") or []
            if cands and cands[0].get("finishReason"):
                finish = cands[0]["finishReason"]
            for part in _parts(chunk):
                _merge_part(parts, part)
            um = chunk.get("usageMetadata")
            if um:
                cached = int(um.get("cachedContentTokenCount") or 0)
                usage = Usage(
                    input_tokens=max(int(um.get("promptTokenCount") or 0) - cached, 0),
                    output_tokens=int(um.get("candidatesTokenCount") or 0) + int(um.get("thoughtsTokenCount") or 0),
                    cache_read_tokens=cached,
                )

        blocks: List[Any] = []
        n_calls = 0
        for part in parts:
            if "functionCall" in part:
                fc = part["functionCall"]
                call_id = fc.get("id") or "%s%d_%s" % (GENERATED_ID_PREFIX, n_calls, fc.get("name", ""))
                n_calls += 1
                args = fc.get("args")
                if isinstance(args, dict):
                    blocks.append(ToolCall(call_id, fc.get("name", ""), args))
                else:
                    blocks.append(ToolCall(call_id, fc.get("name", ""), {}, json.dumps(args), "args must be an object"))
            elif part.get("thought") and part.get("text"):
                blocks.append(ThinkingBlock(part["text"]))
            elif part.get("text"):
                blocks.append(TextBlock(part["text"]))

        stop = _STOP_MAP.get(finish or "", STOP_OTHER)
        if block_reason:
            stop = STOP_REFUSAL
        elif n_calls and stop in (STOP_END, STOP_OTHER):
            stop = STOP_TOOL_USE
        elif finish == "MALFORMED_FUNCTION_CALL":
            blocks.append(TextBlock("(the model produced a malformed function call)"))
            stop = STOP_END
        return ChatResponse(
            message=Message("assistant", blocks, raw={"provider": self.kind, "model": model, "content": parts}),
            stop_reason=stop,
            raw_stop_reason=block_reason or finish,
            usage=usage,
            model=model,
            refusal_details=block_reason,
        )

    def list_models(self) -> List[str]:
        url = self._join_url(self.config.base_url or DEFAULT_BASE_URL, "models?pageSize=200")
        try:
            data = self.http.get_json(url, self._headers())
        except HTTPStatusError as exc:
            raise self._wrap_http_error(exc)
        names = []
        for m in data.get("models", []):
            if "generateContent" in (m.get("supportedGenerationMethods") or ["generateContent"]):
                names.append(m.get("name", "").replace("models/", "", 1))
        return sorted(n for n in names if n)


def _finished(chunk: Dict[str, Any]) -> bool:
    """Whether a streamed chunk ends the reply: a finish reason, or a blocked prompt."""
    cands = chunk.get("candidates") or []
    return bool((cands and cands[0].get("finishReason")) or (chunk.get("promptFeedback") or {}).get("blockReason"))


def _parts(chunk: Dict[str, Any]) -> List[Dict[str, Any]]:
    cands = chunk.get("candidates") or []
    if not cands:
        return []
    return ((cands[0].get("content") or {}).get("parts")) or []


def _merge_part(parts: List[Dict[str, Any]], part: Dict[str, Any]) -> None:
    """Merge streamed text fragments while keeping every other part intact."""
    is_text = set(part.keys()) <= {"text", "thought", "thoughtSignature"} and "text" in part
    if is_text and parts:
        last = parts[-1]
        last_is_text = set(last.keys()) <= {"text", "thought", "thoughtSignature"} and "text" in last
        if last_is_text and bool(last.get("thought")) == bool(part.get("thought")) and "thoughtSignature" not in last:
            last["text"] = last.get("text", "") + part.get("text", "")
            if part.get("thoughtSignature"):
                last["thoughtSignature"] = part["thoughtSignature"]
            return
    if not is_text and set(part.keys()) == {"thoughtSignature"} and parts:
        parts[-1].setdefault("thoughtSignature", part["thoughtSignature"])
        return
    parts.append(dict(part))


def _inline(b: Any) -> Dict[str, Any]:  # ImageBlock or DocumentBlock
    return {"inlineData": {"mimeType": b.media_type, "data": b.data}}
