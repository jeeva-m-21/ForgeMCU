"""Everything a pipeline step needs, bundled per run. Agents only touch the outside world through this."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional

from .artifacts import ArtifactStore
from .config import Settings
from .governance import Policy
from .knowledge import Passage, Retriever
from .llm import LLMClient
from .prompts import PromptLibrary
from .spec import FirmwareSpec, RunOptions
from .targets import TargetProfile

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

    def generate(self, prompt: str) -> str:
        return self.llm.generate(prompt, system=self.prompts.system)

    def search(self, query: str, top_k: int = 3, module_type: Optional[str] = None) -> List[Passage]:
        return self.knowledge.search(query, top_k=top_k, module_type=module_type)
