"""Where the input tokens of a turn go: request bodies per provider, by component, with prompt caching.

``bench/cost_breakdown.py`` runs scripted conversations through the real agent and FreeCAD tools,
records every :class:`~cad_copilot.llm.types.ChatRequest` the agent sends, and uses the functions here
to rebuild each request's body with every provider adapter and measure it:

- :func:`components`: characters per part of a request (tool definitions, system prompt, document
  context, user text, assistant turns, tool results, images, JSON structure);
- :func:`simulate_cache`: how much of each request a provider's prompt cache can serve, given what
  the earlier requests of the conversation left in it;
- :func:`breakdown`: both, per step, with token and cost estimates.

Tokens are *estimated*: about 4 characters per token for text (the agent's own estimate; JSON-heavy
text such as tool schemas tends to need a few more tokens), and per-provider formulas for images.
No API is called.
"""

from __future__ import annotations

import base64
import json
import struct
from typing import Any, Dict, List, Optional, Sequence, Tuple

from ..llm.base import ProviderConfig
from ..llm.pricing import Price, price_for
from ..llm.types import ChatRequest, ImageBlock, Message, TextBlock, ThinkingBlock, ToolCall, ToolResult

CHARS_PER_TOKEN = 4.0

# The provider and model each measurement uses (the presets' defaults).
PROVIDERS = {
    "anthropic": ("anthropic", "claude-opus-5-5", "https://api.anthropic.com"),
    "openai": ("openai", "gpt-5", "https://api.openai.com/v1"),
    "gemini": ("gemini", "gemini-2.5-pro", "https://generativelanguage.googleapis.com/v1beta"),
}

# Prompt caching as each provider documents it: the smallest cacheable prefix (tokens) and the
# granularity of a cache hit (OpenAI caches in 128-token steps).
CACHE_RULES = {
    "anthropic": {"min": 512, "step": 1},
    "openai": {"min": 1024, "step": 128},
    "gemini": {"min": 2048, "step": 1},
}

COMPONENTS = ("tools", "system", "context", "user", "assistant", "tool_results", "images", "structure")


def make_provider(name: str, options: Optional[Dict[str, Any]] = None) -> Any:
    from ..llm import create_provider

    kind, model, url = PROVIDERS[name]
    return create_provider(ProviderConfig(kind=kind, model=model, base_url=url, api_key="measure",
                                          options=dict(options or {})))


def build_body(provider: Any, request: ChatRequest) -> Dict[str, Any]:
    if provider.kind == "gemini":
        return provider.build_body(request)
    return provider.build_body(request, True)


def png_size(data: str) -> Tuple[int, int]:
    """(width, height) of a base64 PNG, (1024, 768) if it cannot be read."""
    try:
        raw = base64.b64decode(data[:64] + "=" * (-len(data[:64]) % 4))
        if raw[:8] == b"\x89PNG\r\n\x1a\n":
            return struct.unpack(">II", raw[16:24])
    except Exception:
        pass
    return 1024, 768


def image_tokens(provider: str, width: int, height: int) -> int:
    """Documented estimates: Anthropic about w*h/750 after scaling to at most 1568 px; OpenAI (high
    detail) 85 + 170 per 512 px tile after scaling into 2048 px and to 768 px on the short side;
    Gemini 258 per 768 px tile (258 in all for images up to 384 px)."""
    w, h = float(width), float(height)
    if provider == "anthropic":
        scale = min(1.0, 1568.0 / max(w, h))
        return int(round(w * scale * h * scale / 750.0))
    if provider == "openai":
        scale = min(1.0, 2048.0 / max(w, h))
        w, h = w * scale, h * scale
        scale = min(1.0, 768.0 / min(w, h))
        w, h = w * scale, h * scale
        tiles = -(-int(w) // 512) * -(-int(h) // 512)
        return 85 + 170 * tiles
    if w <= 384 and h <= 384:
        return 258
    return 258 * (-(-int(w) // 768)) * (-(-int(h) // 768))


def _images(messages: Sequence[Message]) -> List[ImageBlock]:
    out: List[ImageBlock] = []
    for m in messages:
        for b in m.content:
            if isinstance(b, ImageBlock):
                out.append(b)
            elif isinstance(b, ToolResult):
                out.extend(b.images)
    return out


def components(provider: Any, request: ChatRequest) -> Dict[str, int]:
    """Characters of each part of the request as ``provider`` sends it (images: their token estimate,
    under ``images``; ``structure`` is the rest of the JSON body: keys, roles, ids)."""
    body = build_body(provider, request)
    sizes = {k: 0 for k in COMPONENTS}
    tools = body.get("tools") or []
    sizes["tools"] = len(json.dumps(tools, ensure_ascii=False, separators=(",", ":"))) if tools else 0
    sizes["system"] = len(request.system or "")
    for m in request.messages:
        for b in m.content:
            if isinstance(b, TextBlock):
                key = "assistant" if m.role == "assistant" else (
                    "context" if b.text.startswith("<freecad_context>") else "user")
                sizes[key] += len(b.text)
            elif isinstance(b, ThinkingBlock):
                sizes["assistant"] += len(b.text)
            elif isinstance(b, ToolCall):
                sizes["assistant"] += len(b.name) + len(json.dumps(b.arguments, ensure_ascii=False))
            elif isinstance(b, ToolResult):
                sizes["tool_results"] += len(b.text)
    images = _images(request.messages)
    for img in images:
        w, h = png_size(img.data)
        sizes["images"] += int(image_tokens(provider.kind, w, h) * CHARS_PER_TOKEN)
    total = len(json.dumps(body, ensure_ascii=False, separators=(",", ":")))
    total -= sum(len(img.data) for img in images)
    total -= len(json.dumps(body.get("model", "")))
    content = sum(v for k, v in sizes.items() if k not in ("images", "structure"))
    sizes["structure"] = max(0, total - content)
    return sizes


def tokens(chars: int) -> int:
    return int(round(chars / CHARS_PER_TOKEN))


def _wire_tokens(item: Any, kind: str) -> int:
    """Estimated tokens of a piece of a request body: its JSON text at 4 characters per token, with
    base64 images counted by the provider's image formula instead."""
    images: List[int] = []

    def walk(v: Any) -> Any:
        if isinstance(v, dict):
            out = {}
            for k, x in v.items():
                if isinstance(x, str) and len(x) > 2000 and (k == "data" or x.startswith("data:image")):
                    w, h = png_size(x.split(",", 1)[-1])
                    images.append(image_tokens(kind, w, h))
                    out[k] = ""
                else:
                    out[k] = walk(x)
            return out
        if isinstance(v, list):
            return [walk(x) for x in v]
        return v

    text = json.dumps(walk(item), ensure_ascii=False, separators=(",", ":"))
    return tokens(len(text)) + sum(images)


def _segments(provider: Any, request: ChatRequest) -> List[Tuple[str, int]]:
    """The request as a sequence of (content key, estimated tokens): the tools-and-system prefix, then
    one segment per wire message, so two requests can be compared prefix by prefix."""
    body = build_body(provider, request)
    head = {k: v for k, v in body.items() if k in ("tools", "system", "systemInstruction")}
    if provider.kind == "openai":
        msgs = body["messages"]
        system = [m for m in msgs[:1] if m.get("role") in ("system", "developer")]
        head["system"] = system
        rest = msgs[len(system):]
    else:
        rest = body.get("messages") if "messages" in body else body.get("contents", [])
    segs = [(json.dumps(head, sort_keys=True), _wire_tokens(head, provider.kind))]
    for item in rest:
        segs.append((json.dumps(item, sort_keys=True), _wire_tokens(item, provider.kind)))
    return segs


def simulate_cache(provider: Any, requests: Sequence[ChatRequest], system_breakpoint: bool = True
                   ) -> List[Dict[str, int]]:
    """Per request: ``input`` (uncached), ``cached`` (read from the cache) and ``cache_write`` tokens,
    assuming every request comes within the cache's lifetime and, for OpenAI and Gemini, reaches the
    machine that holds the cache (the best case; their caching is best-effort).

    Anthropic: an entry is written at each breakpoint (the end of the request with automatic caching;
    after the tools and system prompt with ``system_breakpoint``); a request reads the longest entry
    that is a prefix of it and writes the rest. OpenAI and Gemini: the longest prefix shared with an
    earlier request is cached if it is long enough; nothing is billed for writing."""
    rules = CACHE_RULES[provider.kind]
    seen: List[List[Tuple[str, int]]] = []
    entries: List[Tuple[str, ...]] = []  # Anthropic: cached prefixes (as segment keys)
    out = []
    for req in requests:
        segs = _segments(provider, req)
        total = sum(n for _, n in segs)
        keys = [k for k, _ in segs]
        cached = 0
        if provider.kind == "anthropic":
            for entry in entries:
                if tuple(keys[:len(entry)]) == entry:
                    cached = max(cached, sum(n for _, n in segs[:len(entry)]))
            if cached < rules["min"]:
                cached = 0
            write = total - cached
            entries.append(tuple(keys))
            if system_breakpoint:
                entries.append(tuple(keys[:1]))
            out.append({"input": 0, "cached": cached, "cache_write": write, "total": total})
            continue
        for prev in seen:
            common = 0
            for (k1, n1), (k2, _) in zip(segs, prev):
                if k1 != k2:
                    break
                common += n1
            cached = max(cached, common)
        cached = (cached // rules["step"]) * rules["step"] if cached >= rules["min"] else 0
        seen.append(segs)
        out.append({"input": total - cached, "cached": cached, "cache_write": 0, "total": total})
    return out


def breakdown(name: str, requests: Sequence[ChatRequest], options: Optional[Dict[str, Any]] = None,
              system_breakpoint: bool = True, price: Optional[Price] = None) -> Dict[str, Any]:
    """Per step: components (estimated tokens), totals, cache simulation and estimated cost."""
    provider = make_provider(name, options)
    if price is None:
        price = price_for(provider.config.model)
    steps = []
    cache = simulate_cache(provider, requests, system_breakpoint)
    for req, sim in zip(requests, cache):
        comp = {k: tokens(v) for k, v in components(provider, req).items()}
        total = sum(comp.values())
        # the simulation counts whole JSON pieces; scale its split to the component total
        share = sim["cached"] / float(sim["total"]) if sim["total"] else 0.0
        cached = int(round(total * share))
        c = {"cached": cached, "cache_write": total - cached if provider.kind == "anthropic" else 0,
             "input": 0 if provider.kind == "anthropic" else total - cached}
        cost = price.cost(c["input"], c["cached"], c["cache_write"], 0) if price else None
        steps.append({"components": comp, "total": total, "cache": c, "cost": cost,
                      "messages": len(req.messages)})
    sums = {k: sum(s["components"][k] for s in steps) for k in COMPONENTS}
    totals = {"input_tokens": sum(s["total"] for s in steps),
              "cached": sum(s["cache"]["cached"] for s in steps),
              "cache_write": sum(s["cache"]["cache_write"] for s in steps),
              "uncached": sum(s["cache"]["input"] for s in steps),
              "cost": round(sum(s["cost"] or 0 for s in steps), 5) if price else None,
              "cost_without_cache": round(price.cost(sum(s["total"] for s in steps)), 5) if price else None,
              "components": sums}
    return {"provider": name, "model": provider.config.model, "steps": steps, "totals": totals,
            "price": price.to_dict() if price else None}
