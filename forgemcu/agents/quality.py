from __future__ import annotations

import json
from datetime import datetime, timezone

from .. import quality as qa
from ..context import RunContext, StepResult
from ..prompts import PROMPT_VERSION, format_files

AGENT_ID = "quality_agent"


def _metric(value, unit, ok, target):
    return {"value": value, "unit": unit, "status": "pass" if ok else "warning", "target": target}


def run(ctx: RunContext) -> StepResult:
    ctx.run_agent(AGENT_ID)
    code = {**ctx.read_category(AGENT_ID, "module_code"), **ctx.read_category(AGENT_ID, "firmware")}
    tests = ctx.read_category(AGENT_ID, "tests")
    result = qa.analyze(code)
    score = qa.score(result)
    findings_text = "\n".join(f"- {f.file}:{f.line} [{f.severity}] {f.rule}: {f.message}" for f in result.findings) or "(none)"
    review = ctx.generate(ctx.prompts.render(
        "quality", {"task": "quality", "project_id": ctx.run_id},
        mcu=ctx.spec.target_mcu, safety_critical=str(ctx.spec.safety_critical).lower(),
        findings=findings_text, code=format_files(code),
    ))
    files = result.files
    funcs = sum(f.functions for f in files)
    loc = sum(f.code_lines for f in files)
    max_cc = max((f.max_complexity for f in files), default=0)
    avg_cc = round(sum(f.avg_complexity * f.functions for f in files) / funcs, 2) if funcs else 0.0
    high = sum(1 for f in result.findings if f.severity in ("high", "error"))
    comment_ratio = round(100 * sum(f.comment_lines for f in files) / max(1, sum(f.lines for f in files)), 1)
    modules_with_tests = {m.id for m in ctx.spec.modules if any(p.endswith(f"test_{m.id}.c") for p in tests)}
    metrics = {}
    if not ctx.target.single_file:  # host unit tests only exist for modular targets
        n = len(ctx.spec.modules)
        metrics["modules_with_tests"] = _metric(len(modules_with_tests), f"of {n}", len(modules_with_tests) == n, n)
    report = {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "report_type": "code_quality_metrics",
        "overall_score": score,
        "metrics": {
            "lines_of_code": {"value": loc, "unit": "lines", "status": "pass"},
            "functions": {"value": funcs, "unit": "count", "status": "pass"},
            "avg_cyclomatic_complexity": _metric(avg_cc, "avg", avg_cc <= 10, "<= 10"),
            "max_cyclomatic_complexity": _metric(max_cc, "max", max_cc <= 15, "<= 15"),
            "high_severity_findings": _metric(high, "count", high == 0, 0),
            "comment_ratio": _metric(comment_ratio, "%", comment_ratio >= 10, ">= 10%"),
            **metrics,
        },
        "analysis_summary": {
            "modules_analyzed": len({f.file.split("/")[1] if f.file.count("/") > 1 else f.file for f in files}),
            "test_files_found": sum(1 for p in tests if p.endswith(".c")),
            "total_lines": sum(f.lines for f in files),
            "llm_analysis_excerpt": review[:600],
            "cppcheck": result.cppcheck,
        },
        "findings": [f.__dict__ for f in result.findings],
        "files": [f.__dict__ for f in files],
        "llm_review": review,
        "recommendations": sorted({f.message for f in result.findings if f.severity in ("high", "error", "medium")})[:10]
        or ["No high or medium severity findings from static checks."],
        "notes": [
            "All metrics are measured from this run's generated sources.",
            "Static checks: forgemcu rules" + (" + cppcheck" if result.cppcheck == "ran" else " (cppcheck not installed)"),
            "Test coverage is not measured; see build log for test execution.",
        ],
    }
    rel = ctx.write(AGENT_ID, "reports", "quality_report.json", json.dumps(report, indent=2), {"prompt_version": PROMPT_VERSION, "llm": ctx.llm.model})
    return StepResult(True, f"quality score {score}/100, {len(result.findings)} finding(s)", [rel], {"score": score})
