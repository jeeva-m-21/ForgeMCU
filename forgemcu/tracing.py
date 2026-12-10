"""Optional Langfuse tracing. One run = one trace; each pipeline step is a span and each
LLM call a generation with token usage and cost. Disabled (no-op) unless the Langfuse
SDK is installed and LANGFUSE_PUBLIC_KEY / LANGFUSE_SECRET_KEY are set (LANGFUSE_BASE_URL
for self-hosted). Tracing failures never break a run.
"""
from __future__ import annotations

import logging
import os
from typing import Any, Dict

logger = logging.getLogger("forgemcu.tracing")
_MAX_TEXT = 20_000


class Tracer:
    """No-op tracer; subclasses export somewhere."""

    enabled = False

    def start_run(self, run_id: str, metadata: Dict[str, Any]) -> None: ...
    def start_step(self, step: str) -> None: ...
    def end_step(self, record: Dict[str, Any]) -> None: ...
    def llm_call(self, record: Dict[str, Any], prompt: str, output: str) -> None: ...
    def end_run(self, success: bool, message: str, summary: Dict[str, Any]) -> None: ...


class LangfuseTracer(Tracer):
    enabled = True

    def __init__(self, client: Any = None):
        if client is None:
            from langfuse import Langfuse

            client = Langfuse()
        self.client = client
        self._root = None
        self._step = None

    def _safe(self, fn, *args, **kwargs):
        try:
            return fn(*args, **kwargs)
        except Exception as exc:  # tracing must never break generation
            logger.warning("langfuse tracing error: %s", exc)
            return None

    def start_run(self, run_id: str, metadata: Dict[str, Any]) -> None:
        trace_id = self._safe(self.client.create_trace_id, seed=run_id)
        self._root = self._safe(self.client.start_observation, trace_context={"trace_id": trace_id} if trace_id else None,
                                name="forgemcu-run", as_type="agent", input=metadata.get("spec"),
                                metadata={k: v for k, v in metadata.items() if k != "spec"})

    def start_step(self, step: str) -> None:
        if self._root is not None:
            self._step = self._safe(self._root.start_observation, name=step, as_type="chain")

    def end_step(self, record: Dict[str, Any]) -> None:
        if self._step is not None:
            failed = record.get("status") == "failed"
            self._safe(self._step.update, output={"status": record.get("status"), "message": record.get("message"),
                                                  "artifacts": record.get("artifacts")},
                       level="ERROR" if failed else None, status_message=record.get("message") if failed else None)
            self._safe(self._step.end)
            self._step = None

    def llm_call(self, record: Dict[str, Any], prompt: str, output: str) -> None:
        parent = self._step or self._root
        if parent is None:
            return
        usage = {k: int(record[k]) for k in ("prompt_tokens", "completion_tokens", "reasoning_tokens") if record.get(k)}
        gen = self._safe(
            parent.start_observation, name=record.get("purpose") or record.get("step") or "llm", as_type="generation",
            model=record.get("model"), input=prompt[:_MAX_TEXT], output=output[:_MAX_TEXT],
            usage_details={"input": usage.get("prompt_tokens", 0), "output": usage.get("completion_tokens", 0),
                           **({"reasoning": usage["reasoning_tokens"]} if "reasoning_tokens" in usage else {})} if usage else None,
            cost_details={"total": float(record["cost_usd"])} if record.get("cost_usd") is not None else None,
            metadata={"latency_s": record.get("latency_s"), "retried": record.get("retried", False)},
            level="ERROR" if record.get("error") else None, status_message=record.get("error"),
        )
        if gen is not None:
            self._safe(gen.end)

    def end_run(self, success: bool, message: str, summary: Dict[str, Any]) -> None:
        if self._root is not None:
            self._safe(self._root.update, output={"success": success, "message": message, **summary},
                       level=None if success else "ERROR")
            self._safe(self._root.end)
        self._safe(self.client.flush)


def make_tracer() -> Tracer:
    if not (os.environ.get("LANGFUSE_PUBLIC_KEY") and os.environ.get("LANGFUSE_SECRET_KEY")):
        return Tracer()
    try:
        return LangfuseTracer()
    except Exception as exc:  # SDK missing or misconfigured
        logger.warning("Langfuse tracing disabled: %s", exc)
        return Tracer()
