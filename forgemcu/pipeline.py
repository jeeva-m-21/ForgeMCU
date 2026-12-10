"""LangGraph pipeline:

    architecture → code → verify ⇄ repair → tests → quality → build

`verify` compiles every generated module; while modules fail and repair rounds remain,
`repair` sends the compiler errors back to the LLM and the graph loops to `verify`.

The graph is built per run with the RunContext bound into each node (no context
object in graph state). Nodes return partial state updates; any step failure or
policy violation routes straight to END.
"""
from __future__ import annotations

import logging
import time
import traceback
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional, TypedDict

from langgraph.graph import END, StateGraph

from .agents import architecture, build, code, quality, repair, tests, verify
from .artifacts import ArtifactStore
from .config import Settings
from .context import EventSink, RunContext, StepResult
from .governance import Policy, PolicyViolation
from .knowledge import Retriever
from .llm import LLMClient, LLMConfig, create_client
from .prompts import PromptLibrary
from .spec import FirmwareSpec, RunOptions
from .targets import resolve_target
from .tracing import make_tracer

logger = logging.getLogger("forgemcu.pipeline")

# (node name, agent module, progress at start, progress at end)
STEPS = (
    ("architecture", architecture, 5, 20),
    ("code", code, 20, 50),
    ("verify", verify, 50, 55),
    ("repair", repair, 55, 58),
    ("tests", tests, 58, 70),
    ("quality", quality, 70, 85),
    ("build", build, 85, 100),
)
STEP_NAMES = tuple(s[0] for s in STEPS)


class PipelineState(TypedDict, total=False):
    steps: List[Dict[str, Any]]
    failed: bool


@dataclass
class RunResult:
    success: bool
    message: str
    steps: List[Dict[str, Any]] = field(default_factory=list)
    checks_passed: Optional[bool] = None
    llm: Dict[str, Any] = field(default_factory=dict)


def _skip_reason(name: str, options: RunOptions) -> Optional[str]:
    if options.architecture_only and name != "architecture":
        return "architecture_only requested"
    if name == "tests" and not options.include_tests:
        return "tests disabled for this run"
    if name == "quality" and not options.run_quality_checks:
        return "quality checks disabled for this run"
    return None


def _make_node(ctx: RunContext, name: str, runner: Callable[[RunContext], StepResult], start: int, end: int):
    def node(state: PipelineState) -> PipelineState:
        steps = list(state.get("steps", []))
        reason = _skip_reason(name, ctx.options)
        t0 = time.monotonic()
        if reason:
            rec = {"step": name, "status": "skipped", "message": reason, "artifacts": [], "duration_s": 0.0}
        else:
            ctx.current_step = name
            ctx.tracer.start_step(name)
            ctx.emit("step_started", {"step": name, "progress": start})
            try:
                res = runner(ctx)
                status = "skipped" if res.skipped else ("completed" if res.ok else "failed")
                rec = {"step": name, "status": status, "message": res.message, "artifacts": res.artifacts, "data": res.data}
            except PolicyViolation as exc:
                rec = {"step": name, "status": "failed", "message": f"policy violation: {exc}", "artifacts": []}
            except Exception as exc:  # agent bug or LLM/provider error: record, don't crash the server
                logger.exception("step %s failed", name)
                rec = {"step": name, "status": "failed", "message": f"{type(exc).__name__}: {exc}", "artifacts": [],
                       "trace": traceback.format_exc(limit=5)}
            rec["duration_s"] = round(time.monotonic() - t0, 3)
            ctx.tracer.end_step(rec)
        steps.append(rec)
        ctx.emit("step_finished", {**rec, "progress": end})
        return {"steps": steps, "failed": state.get("failed", False) or rec["status"] == "failed"}

    return node


def _after_verify(ctx: RunContext):
    def route(state: PipelineState) -> str:
        if state.get("failed"):
            return "stop"
        if ctx.compile_errors and ctx.repair_round < ctx.settings.repair_rounds:
            return "repair"
        return "next"

    return route


def build_graph(ctx: RunContext):
    graph = StateGraph(PipelineState)
    for name, module, start, end in STEPS:
        graph.add_node(name, _make_node(ctx, name, module.run, start, end))
    graph.set_entry_point("architecture")
    proceed = lambda s: "stop" if s.get("failed") else "next"  # noqa: E731
    graph.add_conditional_edges("architecture", proceed, {"next": "code", "stop": END})
    graph.add_conditional_edges("code", proceed, {"next": "verify", "stop": END})
    graph.add_conditional_edges("verify", _after_verify(ctx), {"repair": "repair", "next": "tests", "stop": END})
    graph.add_conditional_edges("repair", proceed, {"next": "verify", "stop": END})  # the repair loop
    graph.add_conditional_edges("tests", proceed, {"next": "quality", "stop": END})
    graph.add_conditional_edges("quality", proceed, {"next": "build", "stop": END})
    graph.add_edge("build", END)
    return graph.compile()


def graph_description() -> Dict[str, Any]:
    nodes = [{"id": n, "label": n.capitalize(), "type": "agent"} for n in STEP_NAMES] + [{"id": "end", "label": "Complete", "type": "terminal"}]
    edges = [
        {"from": "architecture", "to": "code", "condition": "success"},
        {"from": "code", "to": "verify", "condition": "success"},
        {"from": "verify", "to": "repair", "condition": "compile errors and rounds left"},
        {"from": "repair", "to": "verify", "condition": "re-check"},
        {"from": "verify", "to": "tests", "condition": "compiles or no rounds left"},
        {"from": "tests", "to": "quality", "condition": "success"},
        {"from": "quality", "to": "build", "condition": "success"},
        {"from": "build", "to": "end"},
    ] + [{"from": n, "to": "end", "condition": "failure"} for n in STEP_NAMES if n != "build"]
    return {"nodes": nodes, "edges": edges}


def make_context(
    run_id: str,
    spec: FirmwareSpec,
    options: RunOptions,
    llm_config: LLMConfig,
    settings: Settings,
    emit: Optional[EventSink] = None,
    llm: Optional[LLMClient] = None,
) -> RunContext:
    run_dir = settings.runs_dir / run_id
    return RunContext(
        run_id=run_id,
        spec=spec,
        options=options,
        target=resolve_target(spec.target_mcu),
        llm=llm or create_client(llm_config),
        policy=Policy(run_dir / "audit.jsonl"),
        knowledge=_retriever(settings),
        prompts=PromptLibrary(settings.prompts_dir),
        store=ArtifactStore(run_dir),
        settings=settings,
        emit=emit or (lambda kind, data: None),
        tracer=make_tracer(),
    )


_RETRIEVERS: Dict[str, Retriever] = {}


def _retriever(settings: Settings) -> Retriever:
    key = str(settings.rag_dir)
    if key not in _RETRIEVERS:  # docs are static; parse once per process
        _RETRIEVERS[key] = Retriever(settings.rag_dir)
    return _RETRIEVERS[key]


def run_pipeline(ctx: RunContext) -> RunResult:
    fallback = getattr(ctx.llm, "fallback_reason", None)
    llm_info = {"provider": ctx.llm.provider, "model": ctx.llm.model, **({"fallback_reason": fallback} if fallback else {})}
    if fallback:
        ctx.emit("warning", {"message": f"using mock LLM: {fallback}"})
    ctx.tracer.start_run(ctx.run_id, {"spec": ctx.spec.model_dump(mode="json"), "target": ctx.target.framework, **llm_info})
    final = build_graph(ctx).invoke({"steps": [], "failed": False})
    steps = final.get("steps", [])
    failed = [s for s in steps if s["status"] == "failed"]
    build_rec = next((s for s in steps if s["step"] == "build" and s["status"] == "completed"), None)
    checks = build_rec["data"].get("checks_passed") if build_rec else None
    if failed:
        result = RunResult(False, f"{failed[0]['step']} failed: {failed[0]['message']}", steps, checks, llm_info)
    else:
        done = [s["step"] for s in steps if s["status"] == "completed"]
        msg = f"completed: {', '.join(done)}" + (" — build/test checks failed, see build log" if checks is False else "")
        result = RunResult(True, msg, steps, checks, llm_info)
    ctx.tracer.end_run(result.success, result.message, {
        "checks_passed": checks, "llm_calls": len(ctx.llm_calls),
        "cost_usd": round(sum(c.get("cost_usd", 0.0) for c in ctx.llm_calls), 6),
    })
    return result
