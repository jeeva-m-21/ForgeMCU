"""LLM clients. Configuration is passed explicitly per run; environment variables are never mutated."""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Optional, Protocol, runtime_checkable

logger = logging.getLogger("forgemcu.llm")


@runtime_checkable
class LLMClient(Protocol):
    provider: str
    model: str

    def generate(self, prompt: str, system: str = "") -> str: ...


@dataclass(frozen=True)
class LLMConfig:
    provider: str = "mock"
    model: Optional[str] = None
    api_key: Optional[str] = field(default=None, repr=False)
    temperature: float = 0.2
    max_output_tokens: int = 8192


def create_client(config: LLMConfig) -> LLMClient:
    from .mock import MockLLM

    provider = (config.provider or "mock").lower()
    if provider == "mock":
        return MockLLM()
    if provider == "gemini":
        if not config.api_key:
            return MockLLM(fallback_reason="gemini selected but no API key configured")
        from .gemini import GeminiLLM

        return GeminiLLM(config)
    raise ValueError(f"unsupported LLM provider: {config.provider!r}")
