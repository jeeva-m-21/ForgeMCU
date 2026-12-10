"""Benchmark harness: run the full pipeline over a set of specs and measure the result.

Every number comes from an actual run: compiler exit codes, sandboxed test exit codes,
static-analysis findings and provider-reported token usage. Results are written as
JSON (per run + aggregate) and a Markdown summary.
"""
from __future__ import annotations

import dataclasses
import json
import secrets
import statistics
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from .config import Settings
from .llm import BudgetExceeded, LLMConfig
from .paths import slugify
from .pipeline import make_context, run_pipeline
from .spec import FirmwareSpec, RunOptions


def _pct(n: int, d: int) -> Optional[float]:
    return round(100.0 * n / d, 1) if d else None


def evaluate_spec(spec_path: Path, llm: LLMConfig, settings: Settings) -> Dict[str, Any]:
    spec = FirmwareSpec.model_validate(json.loads(spec_path.read_text(encoding="utf-8")))
    run_id = f"eval_{slugify(spec.project_name)}_{secrets.token_hex(3)}"
    ctx = make_context(run_id, spec, RunOptions(), llm, settings)
    t0 = time.monotonic()
    budget_stop = False
    try:
        result = run_pipeline(ctx)
        ok, message = result.success, result.message
    except BudgetExceeded as exc:  # pragma: no cover - raised inside steps normally
        ok, message, budget_stop = False, str(exc), True
    wall = round(time.monotonic() - t0, 2)
    if "BudgetExceeded" in message:
        budget_stop = True

    ids = [m.id for m in spec.modules]
    code_files = {a.rel_path for a in ctx.store.list("module_code")}
    extracted = [i for i in ids if f"module_code/{i}/{i}.c" in code_files]
    with_header = [i for i in ids if f"module_code/{i}/{i}.h" in code_files]

    build: Dict[str, Any] = {}
    quality: Dict[str, Any] = {}
    if any(a.rel_path == "build_log/build_log.json" for a in ctx.store.list("build_log")):
        build = json.loads(ctx.store.read("build_log/build_log.json"))
    if any(a.rel_path == "reports/quality_report.json" for a in ctx.store.list("reports")):
        quality = json.loads(ctx.store.read("reports/quality_report.json"))

    compiled = [m for m, r in build.get("modules", {}).items() if r.get("status") == "success"]
    if not build:  # pipeline stopped before build: fall back to the last compile check
        last_verify = next((st for st in reversed(result.steps) if st["step"] == "verify" and st["status"] == "completed"), None)
        if last_verify:
            failing = set(last_verify.get("data", {}).get("failing", []))
            compiled = [i for i in extracted if i not in failing]
    verifies = [st for st in result.steps if st["step"] == "verify" and st["status"] == "completed"]
    # first compile check = raw generation quality, before any repair round
    compiled_first = [i for i in extracted if i not in set(verifies[0].get("data", {}).get("failing", []))] if verifies else None
    tests = build.get("unit_tests", {}).get("test_modules", {})
    test_built = [m for m, r in tests.items() if r.get("status") not in ("compile_failed", "compile_timeout", "not_built")]
    test_passed = [m for m, r in tests.items() if r.get("passed") is True]
    calls = ctx.llm_calls
    per_step: Dict[str, float] = {}
    for c in calls:
        per_step[c["step"]] = round(per_step.get(c["step"], 0.0) + c["latency_s"], 2)

    return {
        "spec": spec_path.name,
        "run_id": run_id,
        "run_dir": ctx.store.root.name,  # relative: results are meant to be committed
        "pipeline_ok": ok,
        "message": message,
        "budget_stopped": budget_stop,
        "modules": len(ids),
        "code_extracted": len(extracted),
        "headers_present": len(with_header),
        "compiled": len(compiled),
        "compiled_before_repair": len(compiled_first) if compiled_first is not None else None,
        "tests_generated": len(tests),
        "tests_built": len(test_built),
        "tests_passed": len(test_passed),
        "repairs": sum(1 for c in calls if c.get("purpose", "").startswith("repair:")),
        "reasoning_retries": sum(1 for c in calls if c.get("retried")),
        "quality_score": quality.get("overall_score"),
        "high_findings": sum(1 for f in quality.get("findings", []) if f.get("severity") in ("high", "error")),
        "llm_calls": len(calls),
        "llm_errors": sum(1 for c in calls if c.get("error")),
        "prompt_tokens": sum(c.get("prompt_tokens", 0) for c in calls),
        "completion_tokens": sum(c.get("completion_tokens", 0) for c in calls),
        "reasoning_tokens": sum(c.get("reasoning_tokens", 0) for c in calls),
        "cost_usd": round(sum(c.get("cost_usd", 0.0) for c in calls), 6),
        "llm_latency_s": round(sum(c["latency_s"] for c in calls), 2),
        "latency_by_step_s": per_step,
        "wall_s": wall,
        "steps": [{k: s.get(k) for k in ("step", "status", "message")} for s in result.steps] if not budget_stop else [],
    }


def aggregate(runs: List[Dict[str, Any]]) -> Dict[str, Any]:
    mods = sum(r["modules"] for r in runs)
    walls = sorted(r["wall_s"] for r in runs)
    scores = [r["quality_score"] for r in runs if r["quality_score"] is not None]
    cost = sum(r["cost_usd"] for r in runs)
    return {
        "specs": len(runs),
        "modules": mods,
        "pipeline_success_rate_pct": _pct(sum(r["pipeline_ok"] for r in runs), len(runs)),
        "code_extraction_rate_pct": _pct(sum(r["code_extracted"] for r in runs), mods),
        "compile_rate_pct": _pct(sum(r["compiled"] for r in runs), mods),
        "compile_rate_before_repair_pct": _pct(sum(r["compiled_before_repair"] or 0 for r in runs), mods),
        "test_build_rate_pct": _pct(sum(r["tests_built"] for r in runs), mods),
        "test_pass_rate_pct": _pct(sum(r["tests_passed"] for r in runs), mods),
        "repairs": sum(r["repairs"] for r in runs),
        "mean_quality_score": round(statistics.mean(scores), 1) if scores else None,
        "high_findings": sum(r["high_findings"] for r in runs),
        "llm_calls": sum(r["llm_calls"] for r in runs),
        "llm_errors": sum(r["llm_errors"] for r in runs),
        "prompt_tokens": sum(r["prompt_tokens"] for r in runs),
        "completion_tokens": sum(r["completion_tokens"] for r in runs),
        "reasoning_tokens": sum(r["reasoning_tokens"] for r in runs),
        "total_cost_usd": round(cost, 4),
        "cost_per_module_usd": round(cost / mods, 5) if mods else None,
        "median_wall_s": statistics.median(walls) if walls else None,
        "max_wall_s": walls[-1] if walls else None,
        "budget_stopped_runs": sum(r["budget_stopped"] for r in runs),
    }


def to_markdown(meta: Dict[str, Any], agg: Dict[str, Any], runs: List[Dict[str, Any]]) -> str:
    def f(v, suffix=""):
        return "n/a" if v is None else f"{v}{suffix}"

    per_module = "n/a" if agg["cost_per_module_usd"] is None else f"${agg['cost_per_module_usd']:.4f}"
    lines = [
        f"# ForgeMCU eval: {meta['provider']} / {meta['model']}",
        "",
        f"{meta['started_at']} · {agg['specs']} specs · {agg['modules']} modules · repair rounds: {meta['repair_rounds']} · "
        f"test sandbox: {meta['test_sandbox']}",
        "",
        "| Metric | Value |",
        "|---|---|",
        f"| Pipeline success | {f(agg['pipeline_success_rate_pct'], '%')} |",
        f"| C source extracted | {f(agg['code_extraction_rate_pct'], '%')} |",
        f"| Modules compiling before repair | {f(agg['compile_rate_before_repair_pct'], '%')} |",
        f"| Modules compiling (final, gcc -Wall -Wextra -c) | {f(agg['compile_rate_pct'], '%')} |",
        f"| Generated tests building | {f(agg['test_build_rate_pct'], '%')} |",
        f"| Generated tests passing (sandboxed) | {f(agg['test_pass_rate_pct'], '%')} |",
        f"| Repair calls | {agg['repairs']} |",
        f"| Mean quality score | {f(agg['mean_quality_score'])} |",
        f"| High-severity findings | {agg['high_findings']} |",
        f"| LLM calls (errors) | {agg['llm_calls']} ({agg['llm_errors']}) |",
        f"| Tokens in / out (reasoning) | {agg['prompt_tokens']:,} / {agg['completion_tokens']:,} ({agg['reasoning_tokens']:,}) |",
        f"| Total cost | ${agg['total_cost_usd']:.4f} |",
        f"| Cost per module | {per_module} |",
        f"| Median / max wall time per spec | {f(agg['median_wall_s'], 's')} / {f(agg['max_wall_s'], 's')} |",
        "",
        "| Spec | OK | Compiled (before → after repair) | Tests built | Tests passed | Repairs | Quality | Cost | Wall |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    for r in runs:
        lines.append(
            f"| {r['spec']} | {'yes' if r['pipeline_ok'] else 'no'} | {f(r['compiled_before_repair'])} → {r['compiled']}/{r['modules']} | "
            f"{r['tests_built']}/{r['modules']} | "
            f"{r['tests_passed']}/{r['modules']} | {r['repairs']} | {f(r['quality_score'])} | ${r['cost_usd']:.4f} | {r['wall_s']}s |"
        )
    return "\n".join(lines) + "\n"


def run_eval(
    spec_paths: List[Path],
    llm: LLMConfig,
    settings: Settings,
    results_dir: Path,
    repair_rounds: int = 0,
    on_run: Optional[Callable[[Dict[str, Any]], None]] = None,
) -> Dict[str, Any]:
    settings = dataclasses.replace(settings, allow_test_execution=True, repair_rounds=repair_rounds)
    started = datetime.now(timezone.utc)
    meta = {
        "provider": llm.provider, "model": llm.model or "-", "reasoning_effort": llm.reasoning_effort,
        "repair_rounds": repair_rounds, "test_sandbox": settings.test_sandbox,
        "started_at": started.strftime("%Y-%m-%d %H:%M UTC"),
    }
    runs: List[Dict[str, Any]] = []
    for path in spec_paths:
        if llm.budget and llm.budget.remaining() <= 0:
            break
        r = evaluate_spec(path, llm, settings)
        runs.append(r)
        if on_run:
            on_run(r)
        if r["budget_stopped"]:
            break
    agg = aggregate(runs)
    out = results_dir / f"{started.strftime('%Y%m%dT%H%M%SZ')}_{slugify(llm.model or llm.provider)}_r{repair_rounds}"
    out.mkdir(parents=True, exist_ok=True)
    (out / "results.json").write_text(json.dumps({"meta": meta, "aggregate": agg, "runs": runs}, indent=2))
    (out / "summary.md").write_text(to_markdown(meta, agg, runs))
    return {"meta": meta, "aggregate": agg, "runs": runs, "out_dir": str(out)}
