"""Filesystem safety helpers. Every path derived from user input goes through here."""
from __future__ import annotations

import re
from pathlib import Path


class PathEscapeError(ValueError):
    """Raised when a relative path would resolve outside its root."""


_SLUG_RE = re.compile(r"[^a-z0-9]+")


def slugify(value: str, fallback: str = "project", max_len: int = 48) -> str:
    slug = _SLUG_RE.sub("_", value.lower()).strip("_")[:max_len].strip("_")
    return slug or fallback


def safe_join(root: Path, relative: str | Path) -> Path:
    """Join ``relative`` under ``root`` and guarantee the result stays inside it.

    Symlinks are resolved, so a link pointing outside the root is rejected too.
    """
    root_resolved = Path(root).resolve()
    rel = Path(relative)
    if rel.is_absolute():
        raise PathEscapeError(f"absolute path not allowed: {relative}")
    candidate = (root_resolved / rel).resolve()
    if candidate != root_resolved and root_resolved not in candidate.parents:
        raise PathEscapeError(f"path escapes root: {relative}")
    return candidate
