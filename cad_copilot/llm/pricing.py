"""Model prices, for estimating what a conversation costs.

Prices are US dollars per million tokens, for the provider's standard (not batch) tier:

- ``input``: uncached input tokens;
- ``cached``: input tokens read from the provider's prompt cache;
- ``cache_write``: input tokens written to the cache (Anthropic charges 1.25x input for 5-minute
  entries; OpenAI and Gemini's implicit caching charge nothing extra, so it equals ``input``);
- ``output``: output tokens, reasoning included.

The built-in table holds the published prices of the models the presets use and their close
relatives, as checked on :data:`PRICES_CHECKED`. Prices change: a profile can override them with the
same options the benchmark uses (``price_in_per_mtok``, ``price_out_per_mtok`` and, optionally,
``price_cached_per_mtok`` and ``price_cache_write_per_mtok``). Models that are not in the table and
have no prices in their profile are "price unknown": their tokens are counted, but not priced. Models
on the user's own computer (a ``localhost`` base URL: Ollama, LM Studio) cost nothing.

Sources (checked 2026-12-11): Anthropic's model and pricing tables (as of 2026-11-03); OpenAI's API
pricing page as reported by web search (the page itself was not reachable from here); Google's Gemini
API pricing page as reported by web search. Gemini 2.5 Pro and 3.1 Pro charge more for prompts over
200k tokens; the table uses the rates up to 200k.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Dict, Optional, Tuple
from urllib.parse import urlparse

PRICES_CHECKED = "2026-12-11"

# Option names in a profile's ``options`` (shared with the benchmark report).
PRICE_KEYS = {
    "input": "price_in_per_mtok",
    "cached": "price_cached_per_mtok",
    "cache_write": "price_cache_write_per_mtok",
    "output": "price_out_per_mtok",
}

_ANTHROPIC_WRITE = 1.25  # 5-minute cache writes cost 1.25x the input price


def _a(inp: float, out: float, cached: float) -> Tuple[float, float, Optional[float], Optional[float]]:
    return (inp, out, cached, round(inp * _ANTHROPIC_WRITE, 6))


def _o(inp: float, out: float, cached: Optional[float]) -> Tuple[float, float, Optional[float], Optional[float]]:
    return (inp, out, cached, inp)


# model id -> (input, output, cached, cache_write) in $/MTok. ``None`` for cached means "not published
# here": cache reads are then priced like input (an upper bound).
PRICE_TABLE: Dict[str, Tuple[float, float, Optional[float], Optional[float]]] = {
    # Anthropic
    "claude-fable-5-2": _a(8.0, 40.0, 0.20),
    "claude-mythos-5-2": _a(8.0, 40.0, 0.20),
    "claude-fable-5-1": _a(10.0, 50.0, 0.25),
    "claude-mythos-5-1": _a(10.0, 50.0, 0.25),
    "claude-fable-5": _a(10.0, 50.0, 1.00),
    "claude-opus-5-5": _a(4.0, 20.0, 0.20),
    "claude-opus-5": _a(5.0, 25.0, 0.50),
    "claude-opus-4-8": _a(5.0, 25.0, 0.50),
    "claude-opus-4-7": _a(5.0, 25.0, 0.50),
    "claude-opus-4-6": _a(5.0, 25.0, 0.50),
    "claude-sonnet-5-5": _a(2.0, 10.0, 0.10),
    "claude-sonnet-5": _a(2.0, 10.0, 0.20),
    "claude-sonnet-4-6": _a(3.0, 15.0, 0.30),
    "claude-haiku-5-5": _a(0.10, 0.50, 0.01),
    "claude-haiku-4-5": _a(1.0, 5.0, 0.10),
    # OpenAI
    "gpt-5": _o(1.25, 10.0, 0.125),
    "gpt-5-mini": _o(0.25, 2.0, 0.025),
    "gpt-5-nano": _o(0.05, 0.40, 0.005),
    "gpt-5.2": _o(1.75, 14.0, 0.175),
    "gpt-4.1": _o(2.0, 8.0, 0.50),
    # Google
    "gemini-2.5-pro": _o(1.25, 10.0, 0.125),
    "gemini-2.5-flash": _o(0.30, 2.50, 0.03),
    "gemini-3.1-pro-preview": _o(2.0, 12.0, None),
}

# A model id may carry a snapshot date: claude-haiku-4-5-20251001, gpt-5-2025-08-07, ...@20251001
_SNAPSHOT = re.compile(r"^(?:[-@]\d{8}|-\d{4}-\d{2}-\d{2}|-latest)$")
_LOCAL_HOSTS = ("localhost", "127.0.0.1", "::1", "0.0.0.0")


@dataclass(frozen=True)
class Price:
    """Dollars per million tokens. ``source``: "built-in", "profile" or "local"."""

    input: float
    output: float
    cached: float
    cache_write: float
    source: str = "built-in"

    def cost(self, input_tokens: int = 0, cached: int = 0, cache_write: int = 0, output: int = 0) -> float:
        total = (input_tokens * self.input + cached * self.cached + cache_write * self.cache_write
                 + output * self.output)
        return total / 1e6

    def to_dict(self) -> Dict[str, Any]:
        return {"input": self.input, "output": self.output, "cached": self.cached,
                "cache_write": self.cache_write, "source": self.source}


def normalize_model(model: str) -> str:
    """The bare model id: without a provider prefix (``anthropic/``, ``models/``, ``us.anthropic.``)."""
    name = (model or "").strip().lower()
    if "claude-" in name:
        name = name[name.index("claude-"):]
    name = name.rsplit("/", 1)[-1]
    if name.endswith(":0") or name.endswith("-v1:0"):  # Bedrock style suffixes
        name = re.sub(r"(-v\d+)?:\d+$", "", name)
    return name


def table_price(model: str) -> Optional[Tuple[float, float, Optional[float], Optional[float]]]:
    """The built-in prices of ``model`` (exact id, or the id with a snapshot date), or None."""
    name = normalize_model(model)
    if name in PRICE_TABLE:
        return PRICE_TABLE[name]
    best = ""
    for key in PRICE_TABLE:
        if name.startswith(key) and _SNAPSHOT.match(name[len(key):]) and len(key) > len(best):
            best = key
    return PRICE_TABLE[best] if best else None


def _float(value: Any) -> Optional[float]:
    if value is None or value == "" or isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if number >= 0 else None


def is_local(base_url: str) -> bool:
    try:
        host = (urlparse(base_url or "").hostname or "").lower()
    except ValueError:
        return False
    return host in _LOCAL_HOSTS


def price_for(model: str, options: Optional[Dict[str, Any]] = None, base_url: str = "") -> Optional[Price]:
    """What ``model`` costs: the profile's own prices if it sets them, else the built-in table, else
    free for a model on this computer. None when the price is unknown."""
    opts = options or {}
    known = table_price(model)
    p_in, p_out = _float(opts.get(PRICE_KEYS["input"])), _float(opts.get(PRICE_KEYS["output"]))
    if p_in is not None and p_out is not None:
        cached = _float(opts.get(PRICE_KEYS["cached"]))
        write = _float(opts.get(PRICE_KEYS["cache_write"]))
        if cached is None:
            cached = known[2] if known is not None and known[2] is not None and known[0] == p_in else p_in
        if write is None:
            write = known[3] if known is not None and known[3] is not None and known[0] == p_in else p_in
        return Price(p_in, p_out, cached, write, "profile")
    if known is not None:
        inp, out, cached, write = known
        return Price(inp, out, inp if cached is None else cached, inp if write is None else write)
    if is_local(base_url):
        return Price(0.0, 0.0, 0.0, 0.0, "local")
    return None


def profile_price(profile: Any) -> Optional[Price]:
    """:func:`price_for` for a :class:`~cad_copilot.config.Profile` (or anything with model, options, base_url)."""
    return price_for(getattr(profile, "model", ""), getattr(profile, "options", None) or {},
                     getattr(profile, "base_url", ""))


def format_usd(value: Optional[float]) -> str:
    """$0.0042, $0.042, $1.23: enough digits to tell small turns apart."""
    if value is None:
        return "price unknown"
    if value == 0:
        return "$0"
    if value < 0.01:
        return "$%.4f" % value
    if value < 1:
        return "$%.3f" % value
    return "$%.2f" % value
