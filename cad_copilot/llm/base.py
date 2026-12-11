"""Provider interface and shared configuration."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional

from .http import CancelToken, HttpClient, HTTPStatusError
from .types import ChatRequest, ChatResponse, Message, StreamEvent, ThinkingBlock

StreamCallback = Callable[[StreamEvent], None]

# Phrases providers use when a request does not fit the model's context window.
_TOO_LONG = (
    "context length", "context window", "context size", "context_length_exceeded", "too long",
    "maximum context", "prompt is too long", "token limit", "maximum number of tokens", "input token count",
    "input tokens exceed",
)


class ProviderError(Exception):
    """A provider call failed. ``retryable`` hints whether trying again may help."""

    def __init__(self, message: str, status: Optional[int] = None, retryable: bool = False):
        super().__init__(message)
        self.status = status
        self.retryable = retryable


class ContextLengthError(ProviderError):
    """The conversation no longer fits in the model's context window."""


@dataclass
class ProviderConfig:
    """Everything needed to talk to one model endpoint.

    ``kind`` selects the wire protocol: ``anthropic``, ``openai`` (any
    OpenAI-compatible Chat Completions server) or ``gemini``.
    """

    kind: str
    model: str
    base_url: str = ""
    api_key: str = ""
    api_key_env: str = ""
    max_tokens: int = 32000
    stream: bool = True
    timeout: float = 600.0
    max_retries: int = 3
    extra_headers: Dict[str, str] = field(default_factory=dict)
    # Free-form, protocol specific options (see each adapter's docstring).
    options: Dict[str, Any] = field(default_factory=dict)

    def resolved_api_key(self) -> str:
        if self.api_key:
            return self.api_key
        if self.api_key_env:
            return os.environ.get(self.api_key_env, "")
        return ""


class Provider:
    """Base class for provider adapters."""

    kind = "base"

    def __init__(self, config: ProviderConfig, http: Optional[HttpClient] = None):
        self.config = config
        self.http = http or HttpClient(timeout=config.timeout, max_retries=config.max_retries)

    # -- public API ----------------------------------------------------
    def generate(
        self,
        request: ChatRequest,
        on_event: Optional[StreamCallback] = None,
        cancel: Optional[CancelToken] = None,
    ) -> ChatResponse:
        raise NotImplementedError

    def list_models(self) -> List[str]:
        raise NotImplementedError

    @property
    def supports_images(self) -> bool:
        """Whether the model accepts images (option ``vision``, else by model name; see ``attachments``)."""
        return self._capabilities()["images"]

    @property
    def supports_documents(self) -> bool:
        """Whether the model reads PDF documents the user attaches (option ``pdf``, else by provider)."""
        return self._capabilities()["pdf"]

    def _capabilities(self) -> Dict[str, bool]:
        from .attachments import capabilities

        c = self.config
        return capabilities(c.kind or self.kind, c.model, c.base_url, c.options)

    def detach(self, message: Message) -> Message:
        """An earlier assistant message as it may be replayed after the history before it changed.

        Context compaction rewrites older parts of the request (see ``agent/compaction.py``). Some
        provider state is bound to the exact history that produced it - Anthropic thinking blocks are
        rejected after any edit before them - so by default the message loses its raw payload and the
        adapter rebuilds it from the neutral blocks (text and tool calls), without reasoning.
        """
        if message.raw is None and not any(isinstance(b, ThinkingBlock) for b in message.content):
            return message
        return Message(message.role, [b for b in message.content if not isinstance(b, ThinkingBlock)])

    # -- helpers -------------------------------------------------------
    def _wrap_http_error(self, exc: HTTPStatusError) -> ProviderError:
        message = exc.error_message()
        lowered = message.lower()
        if exc.status in (400, 413) and any(s in lowered for s in _TOO_LONG):
            return ContextLengthError(message, exc.status)
        if exc.status in (401, 403):
            message = "authentication failed (%s). Check the API key for this profile." % message
        return ProviderError(message, exc.status, exc.retryable)

    @staticmethod
    def _join_url(base: str, path: str) -> str:
        return base.rstrip("/") + "/" + path.lstrip("/")
