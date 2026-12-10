"""Per-run artifact storage with metadata sidecars and safe path handling."""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from .paths import safe_join

CATEGORIES = ("architecture", "firmware", "module_code", "tests", "reports", "build_log")
# Compiled objects and test binaries go to <run>/_build: not artifacts, never listed or served.
BUILD_DIR = "_build"
META_SUFFIX = ".meta.json"


@dataclass(frozen=True)
class ArtifactInfo:
    category: str
    rel_path: str
    name: str
    size: int
    updated_at: str


class ArtifactStore:
    def __init__(self, root: Path):
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)

    def path_for(self, category: str, name: str) -> Path:
        if category not in CATEGORIES:
            raise ValueError(f"unknown artifact category: {category!r}")
        return safe_join(self.root / category, name)

    def write(self, category: str, name: str, content: str, agent_id: str, meta: Optional[Dict[str, Any]] = None) -> Path:
        path = self.path_for(category, name)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
        sidecar = {
            "agent_id": agent_id,
            "category": category,
            "file": path.name,
            "size": len(content.encode("utf-8")),
            "sha256": hashlib.sha256(content.encode("utf-8")).hexdigest(),
            "created_at": datetime.now(timezone.utc).isoformat(),
            **(meta or {}),
        }
        path.with_name(path.name + META_SUFFIX).write_text(json.dumps(sidecar, indent=2), encoding="utf-8")
        return path

    def list(self, category: Optional[str] = None) -> List[ArtifactInfo]:
        out: List[ArtifactInfo] = []
        root = self.root.resolve()
        for cat in CATEGORIES if category is None else (category,):
            base = root / cat
            if not base.is_dir():
                continue
            for p in sorted(base.rglob("*")):
                if not p.is_file() or p.name.endswith(META_SUFFIX) or p.is_symlink():
                    continue
                st = p.stat()
                out.append(ArtifactInfo(cat, p.relative_to(root).as_posix(), p.name, st.st_size,
                                        datetime.fromtimestamp(st.st_mtime, timezone.utc).isoformat()))
        return out

    def resolve(self, rel_path: str) -> Path:
        path = safe_join(self.root, rel_path)
        rel = path.relative_to(self.root.resolve())
        if not rel.parts or rel.parts[0] not in CATEGORIES:
            raise FileNotFoundError(rel_path)
        return path

    def read(self, rel_path: str) -> str:
        return self.resolve(rel_path).read_text(encoding="utf-8", errors="replace")

    def counts(self) -> Dict[str, int]:
        counts = {c: 0 for c in CATEGORIES}
        for a in self.list():
            counts[a.category] += 1
        return counts
