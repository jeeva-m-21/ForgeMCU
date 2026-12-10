"""HTTP API. Keeps the /api/* contract the React UI uses."""
from __future__ import annotations

import json
import logging
from contextlib import asynccontextmanager
from dataclasses import asdict
from datetime import datetime, timezone
from typing import Annotated, Any, Dict, List, Optional

from fastapi import FastAPI, HTTPException, Query
from fastapi import Path as PathParam
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field

from .. import __version__
from ..config import Settings
from ..governance import DEFAULT_PERMISSIONS
from ..llm import LLMConfig
from ..paths import PathEscapeError
from ..pipeline import STEP_NAMES, graph_description
from ..runs import RunManager, RunRecord
from ..spec import FirmwareSpec, RunOptions
from ..targets import resolve_target

logger = logging.getLogger("forgemcu.api")

RunId = Annotated[str, PathParam(pattern=r"^[a-z0-9_]{1,80}$")]


class GenerateRequest(BaseModel):
    specification: FirmwareSpec
    include_tests: bool = True
    include_docs: bool = True  # accepted for compatibility; architecture doc is always produced
    run_quality_checks: bool = True
    architecture_only: bool = False
    model_provider: Optional[str] = Field(None, description="'mock' or 'gemini'")
    model_name: Optional[str] = Field(None, max_length=100)
    api_key: Optional[str] = Field(None, repr=False, description="Used for this run only; never stored or logged")


class GenerateResponse(BaseModel):
    run_id: str
    status: str
    message: str


AGENTS = [
    ("architecture_agent", "Architecture Agent", "Designs module decomposition, interfaces, scheduling and fault strategy",
     ["System decomposition", "Interface design", "Scheduling", "Risk analysis"]),
    ("code_agent", "Code Generation Agent", "Generates C99 module pairs or a single sketch, depending on the target",
     ["Target-aware layout", "Header/source split", "Status-code APIs", "Reference-grounded prompts"]),
    ("test_agent", "Test Agent", "Writes host-side unit tests from the generated code",
     ["Per-module tests", "Invalid-input cases", "Call-order cases", "Test case tables"]),
    ("quality_agent", "Quality Agent", "Measures the code and adds an LLM review",
     ["Complexity metrics", "MISRA/CERT pattern checks", "cppcheck (if installed)", "LLM review"]),
    ("build_agent", "Build Agent", "Cross-compiles for the target and builds host unit tests",
     ["Cross compilation (-c)", "Host test build", "Opt-in test execution", "Build log"]),
]


def create_app(settings: Optional[Settings] = None) -> FastAPI:
    settings = settings or Settings.from_env()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        app.state.runs = RunManager(settings)
        yield
        app.state.runs.shutdown(wait=False)

    app = FastAPI(title="ForgeMCU API", version=__version__, lifespan=lifespan,
                  description="Governed multi-agent firmware generation")
    app.add_middleware(CORSMiddleware, allow_origins=settings.cors_origins, allow_credentials=False,
                       allow_methods=["GET", "POST"], allow_headers=["Content-Type"])

    def manager() -> RunManager:
        return app.state.runs

    def record_or_404(run_id: str) -> RunRecord:
        rec = manager().get(run_id)
        if not rec:
            raise HTTPException(404, f"run {run_id} not found")
        return rec

    def read_artifact(run_id: str, file_path: str) -> tuple[str, str]:
        record_or_404(run_id)
        store = manager().store(run_id)
        try:
            path = store.resolve(file_path)
        except (PathEscapeError, FileNotFoundError):
            raise HTTPException(404, "file not found") from None
        if not path.is_file():
            raise HTTPException(404, "file not found")
        return path.suffix.lower(), path.read_text(encoding="utf-8", errors="replace")

    # ── health / meta ─────────────────────────────────────────────────
    @app.get("/", tags=["health"])
    @app.get("/health", tags=["health"])
    @app.get("/api/health", tags=["health"])
    def health() -> Dict[str, Any]:
        return {"status": "healthy", "version": __version__, "engine": "langgraph",
                "timestamp": datetime.now(timezone.utc).isoformat(),
                "default_provider": settings.default_provider, "gemini_configured": bool(settings.gemini_api_key)}

    @app.get("/api/agents", tags=["meta"])
    def agents() -> List[Dict[str, Any]]:
        return [{"id": aid, "name": name, "description": desc, "capabilities": caps,
                 "mcp_permissions": sorted(DEFAULT_PERMISSIONS[aid]), "status": "ready", "provider": settings.default_provider}
                for aid, name, desc, caps in AGENTS]

    @app.get("/api/pipeline/graph", tags=["meta"])
    def pipeline_graph() -> Dict[str, Any]:
        return graph_description()

    @app.get("/api/pipeline/status", tags=["meta"])
    def pipeline_status() -> Dict[str, Any]:
        return {"engine": "langgraph", "version": __version__, "agents": len(AGENTS), "pipeline_steps": list(STEP_NAMES),
                "test_execution_enabled": settings.allow_test_execution, "stats": manager().stats()}

    @app.get("/api/stack", tags=["meta"])
    def stack() -> Dict[str, Any]:
        from importlib.metadata import PackageNotFoundError, version

        def v(pkg: str) -> str:
            try:
                return version(pkg)
            except PackageNotFoundError:
                return "not installed"

        return {"backend": "FastAPI", "orchestration": "LangGraph", "llm_framework": "LangChain",
                "llm_provider": "Google Gemini (optional) / deterministic mock",
                "security": "Role-based agent policy + audit log", "knowledge": "Section-level keyword retrieval",
                "versions": {p: v(p) for p in ("fastapi", "langgraph", "langchain-core", "langchain-google-genai", "pydantic")}}

    @app.get("/api/targets/resolve", tags=["meta"])
    def resolve(mcu: str = Query(..., min_length=1, max_length=120)) -> Dict[str, Any]:
        return asdict(resolve_target(mcu))

    @app.get("/api/templates", tags=["meta"])
    def templates() -> Dict[str, Any]:
        out = {}
        for f in sorted(settings.examples_dir.glob("*.json")):
            try:
                out[f.stem] = json.loads(f.read_text(encoding="utf-8"))
            except (ValueError, OSError) as exc:
                logger.warning("bad template %s: %s", f.name, exc)
        return out

    @app.get("/api/docs/rag", tags=["meta"])
    def rag_docs() -> Dict[str, List[str]]:
        return {f.stem: [f.stem, f.read_text(encoding="utf-8")[:500] + "..."]
                for f in sorted(settings.rag_dir.glob("*.md")) if f.name != "README.md"}

    # ── runs ──────────────────────────────────────────────────────────
    @app.post("/api/generate", tags=["runs"], status_code=202)
    def generate(req: GenerateRequest) -> GenerateResponse:
        provider = (req.model_provider or settings.default_provider).lower()
        if provider not in ("mock", "gemini"):
            raise HTTPException(422, f"unsupported model_provider {provider!r}; use 'mock' or 'gemini'")
        api_key = req.api_key or settings.gemini_api_key
        if provider == "gemini" and not api_key:
            raise HTTPException(422, "model_provider 'gemini' needs an API key: set GEMINI_API_KEY on the server or send api_key")
        llm = LLMConfig(provider=provider, model=req.model_name or (settings.gemini_model if provider == "gemini" else None),
                        api_key=api_key if provider == "gemini" else None)
        options = RunOptions(architecture_only=req.architecture_only, include_tests=req.include_tests,
                             run_quality_checks=req.run_quality_checks)
        rec = manager().submit(req.specification, options, llm)
        logger.info("run %s queued: target=%s provider=%s modules=%d", rec.run_id, rec.target_mcu, provider,
                    len(req.specification.modules))
        return GenerateResponse(run_id=rec.run_id, status=rec.status.value, message=f"Generation started with run ID: {rec.run_id}")

    @app.get("/api/runs", tags=["runs"])
    def list_runs() -> List[RunRecord]:
        return manager().list()

    @app.get("/api/runs/{run_id}", tags=["runs"])
    def get_run(run_id: RunId) -> RunRecord:
        return record_or_404(run_id)

    @app.get("/api/runs/{run_id}/logs", tags=["runs"])
    def run_logs(run_id: RunId) -> Dict[str, Any]:
        record_or_404(run_id)
        store = manager().store(run_id)

        def load(category: str) -> List[Dict[str, Any]]:
            out = []
            for a in store.list(category):
                if a.name.endswith(".json"):
                    try:
                        out.append({"filename": a.name, "path": a.rel_path, "timestamp": a.updated_at,
                                    "data": json.loads(store.read(a.rel_path))})
                    except ValueError:
                        logger.warning("unparseable %s in %s", a.rel_path, run_id)
            return out

        return {"run_id": run_id, "output_dir": run_id, "build_logs": load("build_log"), "quality_reports": load("reports")}

    @app.get("/api/runs/{run_id}/architecture", tags=["runs"])
    def run_architecture(run_id: RunId) -> Dict[str, Any]:
        _, content = read_artifact(run_id, "architecture/architecture.md")
        return {"run_id": run_id, "filename": "architecture.md", "content": content}

    @app.get("/api/runs/{run_id}/audit", tags=["runs"])
    def run_audit(run_id: RunId) -> List[Dict[str, Any]]:
        record_or_404(run_id)
        path = manager().settings.runs_dir / run_id / "audit.jsonl"
        return [json.loads(l) for l in path.read_text(encoding="utf-8").splitlines() if l.strip()] if path.is_file() else []

    # ── artifacts ─────────────────────────────────────────────────────
    @app.get("/api/artifacts", tags=["artifacts"])
    def list_artifacts(run_id: Optional[str] = Query(None, pattern=r"^[a-z0-9_]{1,80}$")) -> List[Dict[str, Any]]:
        runs = [record_or_404(run_id)] if run_id else manager().list()
        out = []
        for rec in runs:
            for a in manager().store(rec.run_id).list():
                out.append({"run_id": rec.run_id, "category": a.category, "file_path": a.rel_path,
                            "file_name": a.name, "size": a.size, "updated_at": a.updated_at})
        return sorted(out, key=lambda x: x["updated_at"], reverse=True)

    @app.get("/api/output/{run_id}/{file_path:path}", tags=["artifacts"])
    def output_file(run_id: RunId, file_path: str) -> Dict[str, str]:
        _, content = read_artifact(run_id, file_path)
        return {"content": content}

    @app.get("/artifacts/runs/{run_id}/{file_path:path}", tags=["artifacts"])
    def artifact_file(run_id: RunId, file_path: str) -> Any:
        suffix, content = read_artifact(run_id, file_path)
        if suffix == ".json":
            try:
                return json.loads(content)
            except ValueError:
                pass
        return {"content": content}

    return app
