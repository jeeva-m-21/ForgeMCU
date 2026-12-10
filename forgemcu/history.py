"""Run history for the CLI: one `run.json` summary per run directory."""
from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from .context import RunContext
from .pipeline import RunResult


@dataclass(frozen=True)
class RunSummary:
    run_id: str
    created_at: str
    project_name: str
    target_mcu: str
    framework: str
    success: bool
    message: str
    checks_passed: Optional[bool]
    provider: str
    model: str
    llm_calls: int
    cost_usd: float
    artifacts: int


def save(ctx: RunContext, result: RunResult) -> Path:
    data: Dict[str, Any] = {
        "run_id": ctx.run_id,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "project_name": ctx.spec.project_name,
        "target_mcu": ctx.spec.target_mcu,
        "framework": ctx.target.framework,
        "success": result.success,
        "message": result.message,
        "checks_passed": result.checks_passed,
        "provider": result.llm.get("provider", ""),
        "model": result.llm.get("model", ""),
        "llm_calls": len(ctx.llm_calls),
        "cost_usd": round(sum(c.get("cost_usd", 0.0) for c in ctx.llm_calls), 6),
        "artifacts": len(ctx.store.list()),
        "steps": [{k: s.get(k) for k in ("step", "status", "message", "duration_s")} for s in result.steps],
    }
    path = ctx.store.root / "run.json"
    path.write_text(json.dumps(data, indent=2), encoding="utf-8")
    return path


def load(runs_dir: Path, run_id: str) -> Optional[Dict[str, Any]]:
    path = runs_dir / run_id / "run.json"
    if not path.is_file() or path.parent.parent.resolve() != runs_dir.resolve():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except ValueError:
        return None


def recent(runs_dir: Path, limit: int = 20) -> List[RunSummary]:
    out = []
    for path in runs_dir.glob("*/run.json"):
        try:
            d = json.loads(path.read_text(encoding="utf-8"))
            out.append(RunSummary(**{k: d[k] for k in RunSummary.__dataclass_fields__}))
        except (ValueError, KeyError, TypeError):
            continue
    return sorted(out, key=lambda r: r.created_at, reverse=True)[:limit]
