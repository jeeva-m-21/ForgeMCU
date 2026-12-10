"""OpenAI-compatible chat completions (Fireworks AI) with usage, cost and budget tracking."""
from __future__ import annotations

import logging
import random
import time
from typing import Dict, Optional, Tuple

import httpx

from . import LLMConfig, Usage

logger = logging.getLogger("forgemcu.llm.fireworks")

FIREWORKS_URL = "https://api.fireworks.ai/inference/v1/chat/completions"
DEFAULT_MODEL = "accounts/fireworks/models/deepseek-v4p1-flash"

# USD per 1M tokens (input, output), serverless standard tier, from fireworks.ai/pricing (2026-12-10).
PRICES: Dict[str, Tuple[float, float]] = {
    "deepseek-v4p1-flash": (0.30, 1.20),
    "deepseek-v4p1-flash-1017": (0.30, 1.20),
    "glm-5p3-flash": (0.15, 0.50),
    "glm-5p3": (1.40, 4.40),
    "gpt-oss-120b": (0.15, 0.60),
    "minimax-m3p1-flash": (0.15, 0.60),
    "kimi-k3": (3.00, 15.00),
}
UNKNOWN_PRICE = (3.00, 15.00)  # assume expensive when unknown, so the budget guard stays safe


def price_for(model: str) -> Tuple[float, float]:
    return PRICES.get(model.rsplit("/", 1)[-1], UNKNOWN_PRICE)


class _RunawayReasoning(RuntimeError):
    """Empty answer because reasoning consumed max_tokens."""


class FireworksLLM:
    provider = "fireworks"

    def __init__(self, config: LLMConfig, transport: Optional[httpx.BaseTransport] = None, url: str = FIREWORKS_URL):
        self.config = config
        self.model = config.model or DEFAULT_MODEL
        if "/" not in self.model:
            self.model = f"accounts/fireworks/models/{self.model}"
        self.url = url
        self.price_in, self.price_out = price_for(self.model)
        self.last_usage: Optional[Usage] = None
        self.total = Usage()
        self._http = httpx.Client(timeout=httpx.Timeout(240.0, connect=15.0), transport=transport,
                                  headers={"Authorization": f"Bearer {config.api_key}"})

    def _cost(self, prompt_tokens: int, completion_tokens: int) -> float:
        return (prompt_tokens * self.price_in + completion_tokens * self.price_out) / 1_000_000

    def generate(self, prompt: str, system: str = "") -> str:
        try:
            return self._generate(prompt, system, self.config.reasoning_effort)
        except _RunawayReasoning:
            if self.config.reasoning_effort == "none":
                raise
            # The model spent the whole output budget thinking. Retry once without reasoning;
            # usage of both attempts is accumulated in last_usage.
            first = self.last_usage
            logger.warning("runaway reasoning (%s tokens); retrying with reasoning_effort=none", first.reasoning_tokens)
            try:
                return self._generate(prompt, system, "none")
            finally:
                if self.last_usage is not first:
                    for k in ("prompt_tokens", "completion_tokens", "reasoning_tokens", "cost_usd", "latency_s"):
                        setattr(self.last_usage, k, round(getattr(self.last_usage, k) + getattr(first, k), 6))
                    self.last_usage.retried = True

    def _generate(self, prompt: str, system: str, reasoning_effort: Optional[str]) -> str:
        max_out = self.config.max_output_tokens
        if self.config.budget:
            # worst case: ~4 chars/token for the prompt, plus every output token
            self.config.budget.reserve(self._cost((len(prompt) + len(system)) // 3, max_out))
        body = {
            "model": self.model,
            "messages": ([{"role": "system", "content": system}] if system else []) + [{"role": "user", "content": prompt}],
            "temperature": self.config.temperature,
            "max_tokens": max_out,
        }
        if reasoning_effort:
            body["reasoning_effort"] = reasoning_effort
        t0 = time.monotonic()
        data = self._post(body)
        usage = data.get("usage") or {}
        details = usage.get("completion_tokens_details") or {}
        u = Usage(
            prompt_tokens=int(usage.get("prompt_tokens", 0)),
            completion_tokens=int(usage.get("completion_tokens", 0)),
            reasoning_tokens=int(details.get("reasoning_tokens") or 0),
            latency_s=round(time.monotonic() - t0, 3),
        )
        u.cost_usd = round(self._cost(u.prompt_tokens, u.completion_tokens), 6)
        if self.config.budget:
            self.config.budget.record(u.cost_usd)
        self.last_usage = u
        for k in ("prompt_tokens", "completion_tokens", "reasoning_tokens", "cost_usd", "latency_s"):
            setattr(self.total, k, getattr(self.total, k) + getattr(u, k))
        choice = (data.get("choices") or [{}])[0]
        content = (choice.get("message") or {}).get("content") or ""
        if choice.get("finish_reason") == "length":
            # Output was cut off: partial code is worse than no code.
            if u.reasoning_tokens and reasoning_effort != "none":
                raise _RunawayReasoning(f"reasoning used {u.reasoning_tokens} of {max_out} output tokens; answer truncated")
            raise RuntimeError(f"completion truncated at max_output_tokens={max_out}")
        if not content.strip():
            raise RuntimeError(f"empty completion (finish_reason={choice.get('finish_reason')}, "
                               f"reasoning_tokens={u.reasoning_tokens}); raise max_output_tokens or lower reasoning_effort")
        return content

    def _post(self, body: dict) -> dict:
        for attempt in range(1, 5):
            try:
                resp = self._http.post(self.url, json=body)
            except httpx.TransportError as exc:
                err: Exception = exc
            else:
                if resp.status_code == 200:
                    return resp.json()
                err = RuntimeError(f"fireworks HTTP {resp.status_code}: {resp.text[:300]}")
                if resp.status_code not in (408, 429, 500, 502, 503, 504):
                    raise err
            if attempt == 4:
                raise err
            delay = 2 ** attempt + random.uniform(0, 1)
            logger.warning("fireworks call failed (%s), retry %d in %.1fs", err, attempt, delay)
            time.sleep(delay)
        raise AssertionError("unreachable")
