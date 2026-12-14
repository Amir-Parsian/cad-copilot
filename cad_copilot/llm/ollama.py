"""Ollama through its native chat API (``/api/chat``), so that the context window can be set.

Ollama's OpenAI-compatible endpoint (``/v1/chat/completions``) has no way to set the context size: a
model runs with the server default (``OLLAMA_CONTEXT_LENGTH``, otherwise 4k tokens on GPUs with less
than 24 GiB of memory) and Ollama silently drops whatever does not fit - with CAD Copilot's system
prompt and tool definitions alone that is the start of every request. The native API takes
``options.num_ctx`` per request, and ``truncate: false`` makes a server that knows that flag answer an
over-long request with an error instead of cutting it (the agent then compacts the conversation).

The adapter is the OpenAI-compatible one with a different wire format: it is used for an ``openai``
profile whose options set ``num_ctx`` (profiles from the Ollama preset get it from their context
window; ``"num_ctx": 0`` keeps the OpenAI-compatible endpoint). The base URL may end in ``/v1`` (the
preset's): the native API lives next to it. Other options as in ``openai_compat``; ``reasoning_effort``
becomes Ollama's ``think``, ``extra_body`` is merged into the request (its ``options`` into the
request's options).
"""

from __future__ import annotations

import json
from typing import Any, Dict, List, Optional

from .base import _TOO_LONG, ContextLengthError, ProviderError, StreamCallback
from .http import CancelToken, HTTPStatusError
from .openai_compat import OpenAICompatProvider
from .types import ChatRequest, ChatResponse, StreamEvent

DEFAULT_NUM_CTX = 32768


def native_base(base_url: str) -> str:
    """The server root for the native API: the base URL without a trailing ``/v1``."""
    base = (base_url or "").rstrip("/")
    return base[:-3] if base.endswith("/v1") else base


class OllamaProvider(OpenAICompatProvider):
    """Messages, raw assistant payloads and responses stay in the OpenAI-compatible shape (``kind`` is
    "openai"), so a conversation can move between this endpoint and ``/v1``."""

    @property
    def num_ctx(self) -> int:
        try:
            return int(self.config.options.get("num_ctx") or 0)
        except (TypeError, ValueError):
            return 0

    def build_body(self, request: ChatRequest, stream: bool) -> Dict[str, Any]:
        opts = self.config.options
        options: Dict[str, Any] = {"num_ctx": self.num_ctx or DEFAULT_NUM_CTX}
        limit = request.max_tokens or self.config.max_tokens
        if limit:
            options["num_predict"] = int(limit)
        messages = native_messages(OpenAICompatProvider.convert_messages(self, request.messages))
        if request.system:
            messages.insert(0, {"role": "system", "content": request.system})
        body: Dict[str, Any] = {"model": self.config.model, "messages": messages, "stream": bool(stream),
                                "options": options, "truncate": False}
        if request.tools:
            body["tools"] = [
                {"type": "function", "function": {"name": t.name, "description": t.description, "parameters": t.parameters}}
                for t in request.tools
            ]
        effort = opts.get("reasoning_effort")
        if effort:
            body["think"] = False if effort == "none" else effort
        extra = opts.get("extra_body")
        if isinstance(extra, dict):
            extra = dict(extra)
            if isinstance(extra.get("options"), dict):
                options.update(extra.pop("options"))
            body.update(extra)
        return body

    def generate(
        self,
        request: ChatRequest,
        on_event: Optional[StreamCallback] = None,
        cancel: Optional[CancelToken] = None,
    ) -> ChatResponse:
        if not self.config.base_url:
            raise ProviderError("no base URL configured for this Ollama profile")
        url = self._join_url(native_base(self.config.base_url), "api/chat")
        stream = self.config.stream
        body = self.build_body(request, stream)
        try:
            if stream:
                return self._stream_native(url, body, on_event, cancel)
            data = self.http.post_json(url, self._headers(), body, cancel)
            return self.parse_response(_as_openai(data))
        except HTTPStatusError as exc:
            raise self._wrap_http_error(exc)

    def _wrap_http_error(self, exc: HTTPStatusError) -> ProviderError:
        err = super()._wrap_http_error(exc)
        if not isinstance(err, ContextLengthError) and _too_long(str(err)):  # Ollama may answer with a 500
            return ContextLengthError(str(err), exc.status)
        return err

    def _stream_native(
        self,
        url: str,
        body: Dict[str, Any],
        on_event: Optional[StreamCallback],
        cancel: Optional[CancelToken],
    ) -> ChatResponse:
        emit = on_event or (lambda e: None)
        text: List[str] = []
        thinking: List[str] = []
        calls: List[Dict[str, Any]] = []
        last: Dict[str, Any] = {}
        for line in self.http.stream_lines(url, self._headers(), body, cancel):
            try:
                chunk = json.loads(line)
            except ValueError:
                continue
            if not isinstance(chunk, dict):
                continue
            if chunk.get("error"):
                _raise_chunk_error(chunk["error"])
            msg = chunk.get("message") or {}
            t = msg.get("thinking")
            if isinstance(t, str) and t:
                thinking.append(t)
                emit(StreamEvent("thinking", t))
            c = msg.get("content")
            if isinstance(c, str) and c:
                text.append(c)
                emit(StreamEvent("text", c))
            for call in msg.get("tool_calls") or []:  # Ollama sends each call whole
                fn = call.get("function") or {}
                call_id = call.get("id") or "call_%d" % len(calls)
                args = fn.get("arguments")
                raw = args if isinstance(args, str) else json.dumps(args if args is not None else {})
                calls.append({"id": call_id, "function": {"name": fn.get("name", ""), "arguments": raw}})
                emit(StreamEvent("tool_call_start", tool_name=fn.get("name", ""), tool_call_id=call_id))
                emit(StreamEvent("tool_call_delta", raw, tool_name=fn.get("name", ""), tool_call_id=call_id))
            last = chunk
            if chunk.get("done"):
                break
        if not last.get("done"):
            raise ProviderError("the response from Ollama ended before it was complete", retryable=True)
        message: Dict[str, Any] = {"content": "".join(text), "tool_calls": calls}
        if thinking:
            message["thinking"] = "".join(thinking)
        final = dict(last, message=message)
        return self.parse_response(_as_openai(final))


def native_messages(messages: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Chat Completions messages (as ``convert_messages`` builds them) in the shape of Ollama's API."""
    out: List[Dict[str, Any]] = []
    names: Dict[str, str] = {}  # tool call id -> tool name, for the tool messages
    for m in messages:
        role = m.get("role")
        entry: Dict[str, Any] = {"role": role}
        content = m.get("content")
        if isinstance(content, list):
            texts, images = [], []
            for part in content:
                if part.get("type") == "text":
                    texts.append(part.get("text", ""))
                elif part.get("type") == "image_url":
                    url = (part.get("image_url") or {}).get("url", "")
                    images.append(url.split(",", 1)[1] if url.startswith("data:") and "," in url else url)
            content = "\n\n".join(texts)
            if images:
                entry["images"] = images
        entry["content"] = content or ""
        if role == "assistant" and m.get("tool_calls"):
            calls = []
            for c in m["tool_calls"]:
                fn = c.get("function") or {}
                args = fn.get("arguments")
                if isinstance(args, str):
                    try:
                        args = json.loads(args) if args.strip() else {}
                    except ValueError:
                        args = {}
                if not isinstance(args, dict):
                    args = {}
                names[c.get("id") or ""] = fn.get("name", "")
                call: Dict[str, Any] = {"function": {"name": fn.get("name", ""), "arguments": args}}
                if c.get("id"):
                    call["id"] = c["id"]
                calls.append(call)
            entry["tool_calls"] = calls
        if role == "tool":
            entry["tool_call_id"] = m.get("tool_call_id", "")
            if names.get(m.get("tool_call_id") or ""):
                entry["tool_name"] = names[m["tool_call_id"]]
        out.append(entry)
    return out


def _as_openai(data: Any) -> Dict[str, Any]:
    """A native chat response in the Chat Completions shape ``parse_response`` reads."""
    if not isinstance(data, dict):
        raise ProviderError("unexpected response from Ollama: %r" % (data,))
    if data.get("error"):
        _raise_chunk_error(data["error"])
    msg = data.get("message") or {}
    calls = []
    for i, c in enumerate(msg.get("tool_calls") or []):
        fn = c.get("function") or {}
        calls.append({"id": c.get("id") or "call_%d" % i, "type": "function",
                      "function": {"name": fn.get("name", ""), "arguments": fn.get("arguments") or {}}})
    out_msg: Dict[str, Any] = {"role": "assistant", "content": msg.get("content") or None, "tool_calls": calls}
    if msg.get("thinking"):
        out_msg["reasoning"] = msg["thinking"]
    usage = {"prompt_tokens": int(data.get("prompt_eval_count") or 0),
             "completion_tokens": int(data.get("eval_count") or 0)}
    return {"model": data.get("model"), "choices": [{"message": out_msg, "finish_reason": data.get("done_reason")}],
            "usage": usage}


def _too_long(message: str) -> bool:
    lowered = message.lower()
    return any(s in lowered for s in _TOO_LONG) or ("exceeds" in lowered and "context" in lowered)


def _raise_chunk_error(err: Any) -> None:
    message = err.get("message", str(err)) if isinstance(err, dict) else str(err)
    if _too_long(message):
        raise ContextLengthError(message)
    raise ProviderError(message)
