from __future__ import annotations

import json

from ..context import RunContext, StepResult
from ..paths import slugify
from ..prompts import PROMPT_VERSION
from ._common import architecture_excerpt, knowledge_for, spec_summary
from .parsing import extract_single_file, split_header_source

AGENT_ID = "code_agent"


def _modular(ctx: RunContext) -> StepResult:
    arch = architecture_excerpt(ctx, AGENT_ID)
    ids = ", ".join(m.id for m in ctx.spec.modules)
    written, warnings = [], []
    total = len(ctx.spec.modules)
    for i, mod in enumerate(ctx.spec.modules, 1):
        agent = f"{AGENT_ID}:{mod.id}"
        ctx.emit("progress", {"step": "code", "detail": f"module {i}/{total}: {mod.id}", "fraction": (i - 1) / total})
        prompt = ctx.prompts.render(
            "module_code",
            {"task": "module_code", "module_id": mod.id, "project_id": ctx.run_id},
            module_id=mod.id,
            module_guard=mod.id.upper(),
            module=json.dumps(mod.model_dump(mode="json"), indent=2),
            mcu=ctx.spec.target_mcu,
            framework=ctx.target.framework,
            optimization=ctx.spec.optimization_goal,
            module_ids=ids,
            architecture=arch,
            knowledge=knowledge_for(ctx, f"{mod.type or ''} {mod.interface or ''} {mod.description or ''} driver", module_type=mod.type),
        )
        header, source = split_header_source(ctx.generate(prompt, purpose=mod.id), mod.id)
        if not source.strip():
            return StepResult(False, f"could not extract C source for module {mod.id}", written)
        if not header.strip():
            warnings.append(f"{mod.id}: no header in LLM output")
        meta = {"prompt_version": PROMPT_VERSION, "llm": ctx.llm.model, "module_id": mod.id, "framework": ctx.target.framework}
        if header.strip():
            written.append(ctx.write(agent, "module_code", f"{mod.id}/{mod.id}.h", header.rstrip() + "\n", meta))
        written.append(ctx.write(agent, "module_code", f"{mod.id}/{mod.id}.c", source.rstrip() + "\n", meta))
    msg = f"{total} module(s) generated for {ctx.target.framework}"
    return StepResult(True, msg + (f" ({len(warnings)} warning(s))" if warnings else ""), written, {"warnings": warnings})


def _single_file(ctx: RunContext) -> StepResult:
    agent = f"{AGENT_ID}:firmware"
    prompt = ctx.prompts.render(
        "firmware",
        {"task": "firmware", "project_id": ctx.run_id},
        extension=ctx.target.extension,
        mcu=ctx.spec.target_mcu,
        framework=ctx.target.framework,
        spec=spec_summary(ctx),
        architecture=architecture_excerpt(ctx, AGENT_ID),
        knowledge=knowledge_for(ctx, f"{ctx.target.framework} non-blocking loop timing", top_k=2),
    )
    code = extract_single_file(ctx.generate(prompt, purpose="sketch"))
    if "setup" not in code or "loop" not in code:
        return StepResult(False, "generated sketch has no setup()/loop()")
    name = f"{slugify(ctx.spec.project_name, 'firmware')}.{ctx.target.extension}"
    rel = ctx.write(agent, "firmware", name, code.rstrip() + "\n", {"prompt_version": PROMPT_VERSION, "llm": ctx.llm.model, "framework": ctx.target.framework})
    return StepResult(True, f"{ctx.target.framework} sketch generated: {name}", [rel])


def run(ctx: RunContext) -> StepResult:
    ctx.run_agent(AGENT_ID)
    return _single_file(ctx) if ctx.target.single_file else _modular(ctx)
