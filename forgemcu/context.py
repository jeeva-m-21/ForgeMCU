"""Everything a pipeline step needs, bundled per run. Agents only touch the outside world through this."""
from __future__ import annotations

import json
import time
from dataclasses import asdict, dataclass, field
from typing import Any, Callable, Dict, List, Optional

from .artifacts import ArtifactStore
from .config import Settings
from .governance import Policy
from .knowledge import Passage, Retriever
from .llm import LLMClient
from .prompts import PromptLibrary
from .spec import FirmwareSpec, RunOptions
from .targets import TargetProfile
from .tracing import Tracer

EventSink = Callable[[str, Dict[str, Any]], None]


@dataclass
class StepResult:
    ok: bool
    message: str
    artifacts: List[str] = field(default_factory=list)
    data: Dict[str, Any] = field(default_factory=dict)
    skipped: bool = False


@dataclass
class RunContext:
    run_id: str
    spec: FirmwareSpec
    options: RunOptions
    target: TargetProfile
    llm: LLMClient
    policy: Policy
    knowledge: Retriever
    prompts: PromptLibrary
    store: ArtifactStore
    settings: Settings
    emit: EventSink = lambda kind, data: None
    current_step: str = ""
    tracer: Tracer = field(default_factory=Tracer)
    compile_errors: Dict[str, str] = field(default_factory=dict)  # set by verify, consumed by repair
    repair_round: int = 0
    llm_calls: List[Dict[str, Any]] = field(default_factory=list)

    def run_agent(self, agent_id: str) -> None:
        self.policy.require(agent_id, "run", "agent")

    def write(self, agent_id: str, category: str, name: str, content: str, meta: Optional[Dict[str, Any]] = None) -> str:
        self.policy.require(agent_id, "write", f"{category}:{name}")
        path = self.store.write(category, name, content, agent_id=agent_id, meta=meta)
        rel = path.relative_to(self.store.root.resolve()).as_posix()
        self.emit("artifact", {"agent_id": agent_id, "path": rel})
        return rel

    def read_category(self, agent_id: str, category: str) -> Dict[str, str]:
        """All files of one category, keyed by path relative to the run directory."""
        self.policy.require(agent_id, "read", category)
        return {a.rel_path: self.store.read(a.rel_path) for a in self.store.list(category)}

    def generate(self, prompt: str, purpose: str = "") -> str:
        """Call the LLM and record one trace entry (tokens, cost, latency) in <run>/trace.jsonl."""
        t0 = time.monotonic()
        error = None
        try:
            return (out := self.llm.generate(prompt, system=self.prompts.system))
        except Exception as exc:
            error, out = f"{type(exc).__name__}: {exc}", ""
            raise
        finally:
            usage = getattr(self.llm, "last_usage", None)
            rec: Dict[str, Any] = {
                "step": self.current_step, "purpose": purpose, "provider": self.llm.provider, "model": self.llm.model,
                "prompt_chars": len(prompt), "output_chars": len(out), "latency_s": round(time.monotonic() - t0, 3),
                **({k: v for k, v in asdict(usage).items() if k != "latency_s"} if usage else {}),  # failed calls cost money too
                **({"error": error} if error else {}),
            }
            if hasattr(self.llm, "last_usage"):
                self.llm.last_usage = None
            self.llm_calls.append(rec)
            with (self.store.root / "trace.jsonl").open("a", encoding="utf-8") as f:
                f.write(json.dumps(rec) + "\n")
            self.emit("llm_call", rec)
            self.tracer.llm_call(rec, prompt, out)

    def search(self, query: str, top_k: int = 3, module_type: Optional[str] = None) -> List[Passage]:
        return self.knowledge.search(query, top_k=top_k, module_type=module_type)
