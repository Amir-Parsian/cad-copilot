"""Provider-neutral LLM layer (standard library only)."""

from __future__ import annotations

from typing import Optional

from .base import ContextLengthError, Provider, ProviderConfig, ProviderError
from .http import CancelledError, CancelToken, HttpClient
from .types import (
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
    ToolSpec,
    Usage,
)

PROVIDER_KINDS = ("anthropic", "openai", "openai_responses", "gemini")


def create_provider(config: ProviderConfig, http: Optional[HttpClient] = None) -> Provider:
    """Instantiate the adapter for ``config.kind``."""
    kind = (config.kind or "").lower()
    if kind == "anthropic":
        from .anthropic import AnthropicProvider

        return AnthropicProvider(config, http)
    if kind in ("openai", "openai_compat", "openai-compatible"):
        if config.options.get("num_ctx"):  # Ollama: only its native API takes a context size
            from .ollama import OllamaProvider

            return OllamaProvider(config, http)
        from .openai_compat import OpenAICompatProvider

        return OpenAICompatProvider(config, http)
    if kind in ("openai_responses", "responses"):
        from .openai_responses import OpenAIResponsesProvider

        return OpenAIResponsesProvider(config, http)
    if kind in ("gemini", "google"):
        from .gemini import GeminiProvider

        return GeminiProvider(config, http)
    raise ValueError("unknown provider kind %r (expected one of %s)" % (config.kind, ", ".join(PROVIDER_KINDS)))


__all__ = [
    "CancelToken",
    "CancelledError",
    "ChatRequest",
    "ChatResponse",
    "ContextLengthError",
    "DocumentBlock",
    "HttpClient",
    "ImageBlock",
    "Message",
    "Provider",
    "ProviderConfig",
    "ProviderError",
    "StreamEvent",
    "TextBlock",
    "ThinkingBlock",
    "ToolCall",
    "ToolResult",
    "ToolSpec",
    "Usage",
    "create_provider",
    "PROVIDER_KINDS",
]
