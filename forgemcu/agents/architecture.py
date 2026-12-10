from __future__ import annotations

from ..context import RunContext, StepResult
from ..prompts import PROMPT_VERSION
from ._common import knowledge_for, spec_summary

AGENT_ID = "architecture_agent"


def run(ctx: RunContext) -> StepResult:
    ctx.run_agent(AGENT_ID)
    ctx.policy.require(AGENT_ID, "read", "spec")
    t = ctx.target
    interfaces = " ".join(filter(None, (m.interface or m.type for m in ctx.spec.modules)))
    prompt = ctx.prompts.render(
        "architecture",
        {"task": "architecture", "project_id": ctx.run_id},
        spec=spec_summary(ctx),
        mcu=ctx.spec.target_mcu,
        framework=t.framework,
        layout="single sketch" if t.single_file else "modular .h/.c",
        knowledge=knowledge_for(ctx, f"firmware architecture state machine {interfaces}"),
    )
    text = ctx.generate(prompt).strip()
    if not text:
        return StepResult(False, "LLM returned an empty architecture")
    rel = ctx.write(AGENT_ID, "architecture", "architecture.md", text + "\n", {"prompt_version": PROMPT_VERSION, "llm": ctx.llm.model})
    return StepResult(True, "architecture generated", [rel])
