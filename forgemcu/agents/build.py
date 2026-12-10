from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

from .. import toolchain
from ..artifacts import BUILD_DIR
from ..context import RunContext, StepResult

AGENT_ID = "build_agent"


def run(ctx: RunContext) -> StepResult:
    ctx.run_agent(AGENT_ID)
    code = {**ctx.read_category(AGENT_ID, "module_code"), **ctx.read_category(AGENT_ID, "firmware")}
    tests = {p: b for p, b in ctx.read_category(AGENT_ID, "tests").items() if p.endswith(".c")}
    root = ctx.store.root.resolve()
    build_dir = root / BUILD_DIR
    sources = [root / p for p in code if p.endswith(".c")]
    include_dirs = sorted({s.parent for s in sources})

    if ctx.target.single_file:
        compilation = {"status": "skipped", "reason": f"sketch builds need the {ctx.target.framework} toolchain (arduino-cli); not run on the server", "modules": {}}
    else:
        compilation = toolchain.compile_for_target(ctx.target, sources, include_dirs, build_dir / "target")

    test_modules = {}
    for rel in sorted(tests):
        mod_id = Path(rel).stem.removeprefix("test_")
        mod_sources = [s for s in sources if s.parent.name == mod_id]
        test_modules[mod_id] = toolchain.build_and_run_test(
            root / rel, mod_sources, include_dirs, build_dir / "host_tests", execute=ctx.settings.allow_test_execution,
            sandbox=ctx.settings.test_sandbox,
        )
    executed = [t for t in test_modules.values() if t.get("status") == "executed"]
    failed = [t for t in test_modules.values() if t.get("passed") is False]
    unit_tests = {
        "status": "executed" if executed else ("built_not_executed" if test_modules else "no_tests"),
        "all_passed": not failed if test_modules else None,
        "test_modules": test_modules,
        "total_passed": sum(1 for t in test_modules.values() if t.get("passed") is True),
        "total_failed": len(failed),
        "summary": {"total_tests": len(test_modules), "executed": len(executed)},
    }
    modules = compilation.get("modules", {})
    log = {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "build_type": "single_file_sketch" if ctx.target.single_file else "c_compile_and_host_tests",
        "target": {"mcu": ctx.spec.target_mcu, "framework": ctx.target.framework, "toolchain": ctx.target.cross_compiler},
        "compilation_status": compilation["status"],
        "compiler": compilation.get("compiler"),
        "modules_compiled": sum(1 for m in modules.values() if m.get("status") == "success"),
        "total_modules": len(sources) or len(code),
        "modules": modules,
        "compilation_details": {
            **compilation,
            "errors": [{"module": k, "error": v["errors"]} for k, v in modules.items() if v.get("errors")],
        },
        "unit_tests": unit_tests,
        "notes": [n for n in (
            compilation.get("reason"),
            None if ctx.settings.allow_test_execution else "Host tests were compiled but not executed (execution disabled by default).",
        ) if n],
    }
    rel = ctx.write(AGENT_ID, "build_log", "build_log.json", json.dumps(log, indent=2))
    hard_fail = compilation["status"] == "failed" or bool(failed)
    msg = f"compile: {compilation['status']}; tests: {unit_tests['total_passed']} passed, {unit_tests['total_failed']} failed, {len(test_modules) - len(executed)} not executed"
    # Generated code failing to compile/test is a result to report, not a pipeline crash.
    return StepResult(True, msg, [rel], {"compilation_status": compilation["status"], "checks_passed": not hard_fail})
