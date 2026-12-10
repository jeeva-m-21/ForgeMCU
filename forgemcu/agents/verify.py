"""Compile each generated module right after code generation, so errors can be repaired."""
from __future__ import annotations

from .. import toolchain
from ..artifacts import BUILD_DIR
from ..context import RunContext, StepResult

AGENT_ID = "build_agent:verify"


def run(ctx: RunContext) -> StepResult:
    ctx.compile_errors = {}
    if ctx.target.single_file:
        return StepResult(True, "sketch targets are not compiled on the server", skipped=True)
    code = ctx.read_category(AGENT_ID, "module_code")
    root = ctx.store.root.resolve()
    sources = [root / p for p in code if p.endswith(".c")]
    result = toolchain.compile_for_target(ctx.target, sources, sorted({s.parent for s in sources}), root / BUILD_DIR / "verify")
    if result["status"] == "skipped":
        return StepResult(True, f"compile check skipped: {result['reason']}", skipped=True)
    ctx.compile_errors = {m: r.get("errors") or r.get("status") for m, r in result["modules"].items() if r["status"] != "success"}
    ok = len(result["modules"]) - len(ctx.compile_errors)
    msg = f"{ok}/{len(result['modules'])} module(s) compile"
    if ctx.compile_errors:
        msg += f"; failing: {', '.join(sorted(ctx.compile_errors))}"
    return StepResult(True, msg, data={"failing": sorted(ctx.compile_errors), "round": ctx.repair_round})
