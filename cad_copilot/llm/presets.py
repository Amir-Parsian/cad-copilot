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
    kind: str  # anthropic | openai | gemini
    base_url: str
    model: str
    api_key_env: str = ""
    needs_key: bool = True
    options: Dict[str, Any] = field(default_factory=dict)
    note: str = ""
    max_tokens: int = 16000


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
        "openai",
        "https://api.openai.com/v1",
        "gpt-5",
        "OPENAI_API_KEY",
        options={"max_tokens_param": "max_completion_tokens"},
        max_tokens=32000,
    ),
    Preset(
        "gemini",
        "Google Gemini",
        "gemini",
        "https://generativelanguage.googleapis.com/v1beta",
        "gemini-2.5-pro",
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
    Preset("ollama", "Ollama (local)", "openai", "http://localhost:11434/v1", "qwen3:14b", needs_key=False,
           options={"stream_usage": False}, note="Pick a model with tool-calling support."),
    Preset("lmstudio", "LM Studio (local)", "openai", "http://localhost:1234/v1", "local-model", needs_key=False,
           options={"stream_usage": False}),
    Preset("groq", "Groq", "openai", "https://api.groq.com/openai/v1", "openai/gpt-oss-120b", "GROQ_API_KEY",
           options={"vision": False}),
    Preset("deepseek", "DeepSeek", "openai", "https://api.deepseek.com/v1", "deepseek-chat", "DEEPSEEK_API_KEY",
           options={"vision": False}),
    Preset("mistral", "Mistral", "openai", "https://api.mistral.ai/v1", "mistral-large-latest", "MISTRAL_API_KEY"),
    Preset("xai", "xAI (Grok)", "openai", "https://api.x.ai/v1", "grok-4", "XAI_API_KEY"),
    Preset("azure", "Azure OpenAI (v1 API)", "openai", "https://YOUR-RESOURCE.openai.azure.com/openai/v1",
           "your-deployment", "AZURE_OPENAI_API_KEY", options={"auth": "api-key", "max_tokens_param": "max_completion_tokens"}),
    Preset("custom", "Custom OpenAI-compatible", "openai", "http://localhost:8000/v1", "model", needs_key=False),
]

PRESETS_BY_ID = {p.id: p for p in PRESETS}
