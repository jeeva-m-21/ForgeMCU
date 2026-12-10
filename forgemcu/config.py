"""Process-wide settings, read from the environment once at startup."""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import List, Optional

PACKAGE_ROOT = Path(__file__).resolve().parent
PROJECT_ROOT = PACKAGE_ROOT.parent


def _flag(name: str, default: bool = False) -> bool:
    return os.environ.get(name, str(int(default))).strip().lower() in ("1", "true", "yes", "on")


@dataclass(frozen=True)
class Settings:
    output_dir: Path = PROJECT_ROOT / "output"
    rag_dir: Path = PROJECT_ROOT / "rag_docs"
    prompts_dir: Path = PACKAGE_ROOT / "prompts"
    examples_dir: Path = PROJECT_ROOT / "examples"
    default_provider: str = "mock"
    gemini_api_key: Optional[str] = field(default=None, repr=False)
    gemini_model: str = "gemini-2.5-flash"
    max_concurrent_runs: int = 2
    allow_test_execution: bool = False
    cors_origins: List[str] = field(default_factory=lambda: ["http://localhost:3000", "http://localhost:5173", "http://localhost:4173"])

    @property
    def runs_dir(self) -> Path:
        return self.output_dir / "runs"

    @classmethod
    def from_env(cls) -> "Settings":
        try:
            from dotenv import load_dotenv

            load_dotenv()
        except ImportError:  # optional dependency
            pass
        default = cls()
        origins = os.environ.get("FORGEMCU_CORS_ORIGINS")
        return cls(
            output_dir=Path(os.environ.get("FORGEMCU_OUTPUT_DIR", default.output_dir)),
            rag_dir=Path(os.environ.get("FORGEMCU_RAG_DIR", default.rag_dir)),
            default_provider=os.environ.get("FORGEMCU_LLM_PROVIDER", default.default_provider).lower(),
            gemini_api_key=os.environ.get("GEMINI_API_KEY") or None,
            gemini_model=os.environ.get("GEMINI_MODEL", default.gemini_model),
            max_concurrent_runs=max(1, int(os.environ.get("FORGEMCU_MAX_CONCURRENT_RUNS", default.max_concurrent_runs))),
            allow_test_execution=_flag("FORGEMCU_ALLOW_TEST_EXECUTION"),
            cors_origins=[o.strip() for o in origins.split(",")] if origins else default.cors_origins,
        )
