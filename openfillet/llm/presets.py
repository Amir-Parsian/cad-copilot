"""Ready-made provider presets shown in the settings dialog.

A preset only pre-fills a profile; every field stays editable, and the model
list can be fetched live from the provider ("Fetch models" in the settings).
Model names here are starting points - pick whatever your account offers.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List


@dataclass(frozen=True)
class Preset:
    id: str
    label: str
    kind: str  # anthropic | openai | openai_responses | gemini
    base_url: str
    model: str
    api_key_env: str = ""
    needs_key: bool = True
    options: Dict[str, Any] = field(default_factory=dict)
    note: str = ""
    max_tokens: int = 16000
    # Context window in tokens when the model name does not tell (see known_context_window); 0 = unknown.
    context_window: int = 0


PRESETS: List[Preset] = [
    Preset(
        "anthropic",
        "Anthropic (Claude)",
        "anthropic",
        "https://api.anthropic.com",
        "claude-opus-5-5",
        "ANTHROPIC_API_KEY",
        options={"effort": "high", "thinking_display": "summarized", "prompt_caching": True, "fallbacks": "default"},
        max_tokens=64000,
    ),
    Preset(
        "openai",
        "OpenAI",
        "openai_responses",
        "https://api.openai.com/v1",
        "gpt-6.2-astra",
        "OPENAI_API_KEY",
        # GPT-6.1 and later call tools only through the Responses API.
        options={"reasoning_effort": "high", "reasoning_summary": "auto"},
        max_tokens=64000,
    ),
    Preset(
        "gemini",
        "Google Gemini",
        "gemini",
        "https://generativelanguage.googleapis.com/v1beta",
        "gemini-4-carbon",
        "GEMINI_API_KEY",
        max_tokens=32000,
    ),
    Preset(
        "openrouter",
        "OpenRouter",
        "openai",
        "https://openrouter.ai/api/v1",
        "anthropic/claude-opus-5-5",
        "OPENROUTER_API_KEY",
    ),
    Preset("ollama", "Ollama (local)", "openai", "http://localhost:11434/v1", "qwen3.8:27b", needs_key=False,
           options={"stream_usage": False}, context_window=32768,
           note="Pick a model with tool-calling support. The context window is sent to Ollama as num_ctx "
                "(through its native API; the prompt and tools need about 15k tokens of it)."),
    Preset("lmstudio", "LM Studio (local)", "openai", "http://localhost:1234/v1", "local-model", needs_key=False,
           options={"stream_usage": False}, context_window=32768),
    Preset("groq", "Groq", "openai", "https://api.groq.com/openai/v1", "openai/gpt-oss-120b", "GROQ_API_KEY",
           options={"vision": False}),
    Preset("deepseek", "DeepSeek", "openai", "https://api.deepseek.com/v1", "deepseek-v4-pro", "DEEPSEEK_API_KEY",
           options={"vision": False}),
    Preset("mistral", "Mistral", "openai", "https://api.mistral.ai/v1", "mistral-large-latest", "MISTRAL_API_KEY"),
    Preset("xai", "xAI (Grok)", "openai", "https://api.x.ai/v1", "grok-4.7", "XAI_API_KEY"),
    Preset("azure", "Azure OpenAI (v1 API)", "openai", "https://YOUR-RESOURCE.openai.azure.com/openai/v1",
           "your-deployment", "AZURE_OPENAI_API_KEY", options={"auth": "api-key", "max_tokens_param": "max_completion_tokens"}),
    Preset("custom", "Custom OpenAI-compatible", "openai", "http://localhost:8000/v1", "model", needs_key=False),
]

PRESETS_BY_ID = {p.id: p for p in PRESETS}


# Context windows (tokens) by model name prefix; the longest matching prefix wins. Values are the
# input a request may use. Unknown models get 0, and the agent then assumes a conservative default and
# learns the real limit from the provider's "too long" error.
_MODEL_WINDOWS: Dict[str, int] = {
    # Anthropic: every current model has a 1M window, Claude Haiku 4.5 and older models 200k
    "claude-": 200000,
    "claude-fable-5": 1000000,
    "claude-mythos-5": 1000000,
    "claude-opus-5": 1000000,
    "claude-sonnet-5": 1000000,
    "claude-haiku-5": 1000000,
    "claude-opus-4-6": 1000000,
    "claude-opus-4-7": 1000000,
    "claude-opus-4-8": 1000000,
    "claude-sonnet-4-6": 1000000,
    # OpenAI
    "gpt-5": 272000,
    "gpt-5-chat": 128000,
    "gpt-4.1": 1047576,
    "gpt-4o": 128000,
    "o1": 200000,
    "o1-mini": 128000,
    "o3": 200000,
    "o4-mini": 200000,
    "gpt-oss": 131072,
    "gpt-6": 922000,
    # Google
    "gemini-": 1048576,
    # others
    "deepseek-": 128000,
    "deepseek-v4": 1000000,
    "deepseek-flash": 1000000,
    "grok-3": 131072,
    "grok-4": 256000,
    "grok-4.7": 500000,
    "mistral-": 128000,
}


def known_context_window(model: str) -> int:
    """The context window of a model, by name (also with a provider prefix such as "openai/"); 0 if unknown."""
    name = (model or "").strip().lower()
    if "claude-" in name:  # anthropic/claude-..., us.anthropic.claude-... (Bedrock)
        name = name[name.index("claude-"):]
    name = name.rsplit("/", 1)[-1]
    best = ""
    for prefix in _MODEL_WINDOWS:
        if name.startswith(prefix) and len(prefix) > len(best):
            best = prefix
    return _MODEL_WINDOWS[best] if best else 0
