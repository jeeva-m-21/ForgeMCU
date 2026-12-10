from __future__ import annotations

from ..context import RunContext, StepResult
from ..prompts import PROMPT_VERSION, format_files
from .parsing import split_tests

AGENT_ID = "test_agent"


def run(ctx: RunContext) -> StepResult:
    ctx.run_agent(AGENT_ID)
    if ctx.target.single_file:
        return StepResult(True, "host unit tests are not generated for single-file sketches", skipped=True)
    code = ctx.read_category(AGENT_ID, "module_code")
    written = []
    for mod in ctx.spec.modules:
        files = {p: body for p, body in code.items() if p.startswith(f"module_code/{mod.id}/")}
        if not files:
            continue
        prompt = ctx.prompts.render(
            "tests", {"task": "tests", "module_id": mod.id, "project_id": ctx.run_id},
            module_id=mod.id, code=format_files(files),
        )
        test_code, cases = split_tests(ctx.generate(prompt, purpose=mod.id))
        if "main" not in test_code:
            return StepResult(False, f"test output for {mod.id} has no main()", written)
        meta = {"prompt_version": PROMPT_VERSION, "llm": ctx.llm.model, "module_id": mod.id}
        written.append(ctx.write(AGENT_ID, "tests", f"test_{mod.id}.c", test_code.rstrip() + "\n", meta))
        if cases:
            written.append(ctx.write(AGENT_ID, "tests", f"test_{mod.id}_cases.md", cases.rstrip() + "\n", meta))
    return StepResult(True, f"tests generated for {sum(1 for w in written if w.endswith('.c'))} module(s)", written)
