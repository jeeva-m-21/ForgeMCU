"""Run lifecycle: queue on a bounded worker pool, track progress, persist to run.json."""
from __future__ import annotations

import logging
import re
import secrets
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from enum import Enum
from typing import Any, Dict, List, Optional

from pydantic import BaseModel, Field

from .artifacts import ArtifactStore
from .config import Settings
from .llm import LLMConfig
from .paths import slugify
from .pipeline import STEPS, make_context, run_pipeline
from .spec import FirmwareSpec, RunOptions
from .targets import resolve_target

logger = logging.getLogger("forgemcu.runs")

RUN_ID_RE = re.compile(r"^[a-z0-9_]{1,80}$")
_STEP_START = {name: start for name, _, start, _ in STEPS}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


class RunState(str, Enum):
    QUEUED = "queued"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"


class RunRecord(BaseModel):
    run_id: str
    status: RunState = RunState.QUEUED
    progress: int = Field(0, ge=0, le=100)
    message: str = ""
    current_stage: Optional[str] = None
    created_at: str = Field(default_factory=_now)
    started_at: Optional[str] = None
    completed_at: Optional[str] = None
    project_name: str = ""
    target_mcu: str = ""
    framework: str = ""
    llm: Dict[str, Any] = Field(default_factory=dict)
    options: Dict[str, Any] = Field(default_factory=dict)
    steps: List[Dict[str, Any]] = Field(default_factory=list)
    warnings: List[str] = Field(default_factory=list)
    errors: List[str] = Field(default_factory=list)
    checks_passed: Optional[bool] = None
    artifacts: Dict[str, int] = Field(default_factory=dict)
    usage: Dict[str, float] = Field(default_factory=dict)  # llm_calls, tokens, cost_usd
    output_dir: Optional[str] = None  # kept for the UI; always equals run_id


def _ui_counts(store: ArtifactStore) -> Dict[str, int]:
    c = store.counts()
    return {
        "architecture": c["architecture"],
        "code": c["module_code"] + c["firmware"],
        "tests": c["tests"],
        "reports": c["reports"],
        "build": c["build_log"],
    }


class RunManager:
    def __init__(self, settings: Settings):
        self.settings = settings
        self.settings.runs_dir.mkdir(parents=True, exist_ok=True)
        self._records: Dict[str, RunRecord] = {}
        self._lock = threading.RLock()
        self._pool = ThreadPoolExecutor(max_workers=settings.max_concurrent_runs, thread_name_prefix="forgemcu-run")
        self._load_existing()

    # ── persistence ───────────────────────────────────────────────────
    def _path(self, run_id: str):
        return self.settings.runs_dir / run_id / "run.json"

    def _save(self, rec: RunRecord) -> None:
        path = self._path(rec.run_id)
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".json.tmp")
        tmp.write_text(rec.model_dump_json(indent=2), encoding="utf-8")
        tmp.replace(path)

    def _load_existing(self) -> None:
        for path in sorted(self.settings.runs_dir.glob("*/run.json")):
            try:
                rec = RunRecord.model_validate_json(path.read_text(encoding="utf-8"))
            except (ValueError, OSError) as exc:
                logger.warning("ignoring unreadable run record %s: %s", path, exc)
                continue
            if rec.status in (RunState.QUEUED, RunState.RUNNING):
                rec.status = RunState.FAILED
                rec.message = "interrupted: server restarted while the run was in progress"
                rec.errors.append(rec.message)
                rec.completed_at = _now()
                self._save(rec)
            self._records[rec.run_id] = rec

    # ── queries ───────────────────────────────────────────────────────
    def get(self, run_id: str) -> Optional[RunRecord]:
        if not RUN_ID_RE.match(run_id):
            return None
        with self._lock:
            rec = self._records.get(run_id)
            return rec.model_copy(deep=True) if rec else None

    def list(self) -> List[RunRecord]:
        with self._lock:
            recs = [r.model_copy(deep=True) for r in self._records.values()]
        return sorted(recs, key=lambda r: r.created_at, reverse=True)

    def store(self, run_id: str) -> Optional[ArtifactStore]:
        return ArtifactStore(self.settings.runs_dir / run_id) if self.get(run_id) else None

    # ── lifecycle ─────────────────────────────────────────────────────
    def submit(self, spec: FirmwareSpec, options: RunOptions, llm_config: LLMConfig) -> RunRecord:
        run_id = f"{slugify(spec.project_name)}_{secrets.token_hex(4)}"

        rec = RunRecord(
            run_id=run_id, output_dir=run_id, project_name=spec.project_name, target_mcu=spec.target_mcu,
            framework=resolve_target(spec.target_mcu).framework, message="queued",
            llm={"provider": llm_config.provider, "model": llm_config.model},
            options=options.model_dump(),
        )
        with self._lock:
            self._records[run_id] = rec
            self._save(rec)
        run_dir = self.settings.runs_dir / run_id
        (run_dir / "spec.json").write_text(spec.model_dump_json(indent=2), encoding="utf-8")
        self._pool.submit(self._execute, run_id, spec, options, llm_config)
        return rec.model_copy(deep=True)

    def _update(self, run_id: str, **changes: Any) -> None:
        with self._lock:
            rec = self._records[run_id]
            for k, v in changes.items():
                setattr(rec, k, v)
            self._save(rec)

    def _on_event(self, run_id: str, kind: str, data: Dict[str, Any]) -> None:
        with self._lock:
            rec = self._records[run_id]
            if kind == "step_started":
                rec.current_stage, rec.progress, rec.message = data["step"], data["progress"], f"running {data['step']}"
            elif kind == "step_finished":
                rec.steps.append({k: v for k, v in data.items() if k not in ("trace", "progress")})
                rec.progress = max(rec.progress, data["progress"])
                rec.message = f"{data['step']}: {data['message']}"
            elif kind == "progress":
                start = _STEP_START.get(data["step"], rec.progress)
                rec.message = data.get("detail", rec.message)
                rec.progress = max(rec.progress, start + int(35 * data.get("fraction", 0)))
            elif kind == "warning":
                rec.warnings.append(data["message"])
            elif kind == "artifact":
                return  # counted at the end; no need to rewrite run.json for every file
            elif kind == "llm_call":
                u = rec.usage
                u["llm_calls"] = u.get("llm_calls", 0) + 1
                for k in ("prompt_tokens", "completion_tokens", "reasoning_tokens", "cost_usd"):
                    u[k] = round(u.get(k, 0) + data.get(k, 0), 6)
            self._save(rec)

    def _execute(self, run_id: str, spec: FirmwareSpec, options: RunOptions, llm_config: LLMConfig) -> None:
        self._update(run_id, status=RunState.RUNNING, started_at=_now(), message="starting", progress=1)
        try:
            ctx = make_context(run_id, spec, options, llm_config, self.settings,
                               emit=lambda kind, data: self._on_event(run_id, kind, data))
            result = run_pipeline(ctx)
            self._update(
                run_id,
                status=RunState.COMPLETED if result.success else RunState.FAILED,
                progress=100 if result.success else self._records[run_id].progress,
                message=result.message,
                current_stage=None,
                completed_at=_now(),
                llm=result.llm,
                checks_passed=result.checks_passed,
                errors=[] if result.success else [result.message],
                artifacts=_ui_counts(ctx.store),
            )
        except Exception as exc:  # setup errors (bad provider config, unreadable prompts, …)
            logger.exception("run %s crashed", run_id)
            self._update(run_id, status=RunState.FAILED, message=f"{type(exc).__name__}: {exc}",
                         errors=[str(exc)], completed_at=_now(), current_stage=None)

    def stats(self) -> Dict[str, int]:
        with self._lock:
            statuses = [r.status for r in self._records.values()]
        return {"total_runs": len(statuses), **{s.value: statuses.count(s) for s in RunState}}

    def shutdown(self, wait: bool = True) -> None:
        self._pool.shutdown(wait=wait, cancel_futures=not wait)
