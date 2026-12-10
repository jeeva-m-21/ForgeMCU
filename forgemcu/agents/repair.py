"""Feed compiler errors back to the LLM and rewrite the failing modules."""
from __future__ import annotations

from ..context import RunContext, StepResult
from ..prompts import PROMPT_VERSION, format_files
from .parsing import split_header_source

AGENT_ID = "code_agent"


def run(ctx: RunContext) -> StepResult:
    ctx.repair_round += 1
    code = ctx.read_category(AGENT_ID, "module_code")
    written, fixed_ids = [], []
    for mod_id, errors in sorted(ctx.compile_errors.items()):
        agent = f"{AGENT_ID}:{mod_id}"
        files = {p: b for p, b in code.items() if p.startswith(f"module_code/{mod_id}/")}
        prompt = ctx.prompts.render(
            "repair", {"task": "repair", "module_id": mod_id, "project_id": ctx.run_id},
            module_id=mod_id, module_guard=mod_id.upper(), mcu=ctx.spec.target_mcu, framework=ctx.target.framework,
            errors=str(errors)[-4000:], code=format_files(files),
        )
        header, source = split_header_source(ctx.generate(prompt, purpose=f"repair:{mod_id}"), mod_id)
        if not source.strip():
            continue
        meta = {"prompt_version": PROMPT_VERSION, "llm": ctx.llm.model, "module_id": mod_id, "repair_round": ctx.repair_round}
        if header.strip():
            written.append(ctx.write(agent, "module_code", f"{mod_id}/{mod_id}.h", header.rstrip() + "\n", meta))
        written.append(ctx.write(agent, "module_code", f"{mod_id}/{mod_id}.c", source.rstrip() + "\n", meta))
        fixed_ids.append(mod_id)
    return StepResult(True, f"round {ctx.repair_round}: rewrote {len(fixed_ids)} module(s): {', '.join(fixed_ids) or 'none'}", written)
