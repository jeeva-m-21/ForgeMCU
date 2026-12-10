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
    # Optional: clients that report usage set `last_usage` after each generate() call.

    def generate(self, prompt: str, system: str = "") -> str: ...


@dataclass(frozen=True)
class LLMConfig:
    provider: str = "mock"
    model: Optional[str] = None
    api_key: Optional[str] = field(default=None, repr=False)
    temperature: float = 0.2
    max_output_tokens: int = 8192
    reasoning_effort: Optional[str] = "low"  # for reasoning models (Fireworks); None = provider default
    budget: Optional["Budget"] = field(default=None, repr=False, compare=False)


@dataclass
class Usage:
    """Token/cost accounting for one LLM call."""

    prompt_tokens: int = 0
    completion_tokens: int = 0
    reasoning_tokens: int = 0
    cost_usd: float = 0.0
    latency_s: float = 0.0
    retried: bool = False


from .budget import Budget, BudgetExceeded  # noqa: E402,F401  (re-export)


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
    if provider == "fireworks":
        if not config.api_key:
            return MockLLM(fallback_reason="fireworks selected but no API key configured")
        from .openai_compat import FireworksLLM

        return FireworksLLM(config)
    raise ValueError(f"unsupported LLM provider: {config.provider!r}")


PROVIDERS = ("mock", "gemini", "fireworks")


class ProviderConfigError(ValueError):
    """The requested provider cannot be used with the current configuration."""


def config_for(settings, provider: Optional[str] = None, model: Optional[str] = None, api_key: Optional[str] = None,
               reasoning_effort: Optional[str] = "low") -> LLMConfig:
    """Build a per-run LLMConfig from process settings plus per-request overrides.

    Paid providers always get the shared Budget (settings.llm_budget_usd, ledger in output dir).
    """
    provider = (provider or settings.default_provider).lower()
    if provider not in PROVIDERS:
        raise ProviderConfigError(f"unsupported provider {provider!r}; use one of {', '.join(PROVIDERS)}")
    if provider == "mock":
        return LLMConfig(provider="mock")
    key = api_key or (settings.gemini_api_key if provider == "gemini" else settings.fireworks_api_key)
    if not key:
        env = "GEMINI_API_KEY" if provider == "gemini" else "FIREWORKS_API_KEY"
        raise ProviderConfigError(f"provider {provider!r} needs an API key: set {env} or send api_key")
    default_model = settings.gemini_model if provider == "gemini" else settings.fireworks_model
    return LLMConfig(provider=provider, model=model or default_model, api_key=key, reasoning_effort=reasoning_effort,
                     budget=Budget(settings.llm_budget_usd, settings.budget_ledger))
