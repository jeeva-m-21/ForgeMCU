"""Versioned prompt templates (forgemcu/prompts/<agent>.md) filled with explicit context."""
from __future__ import annotations

from pathlib import Path
from string import Template
from typing import Iterable, Mapping

PROMPT_VERSION = "v2"


class PromptLibrary:
    def __init__(self, directory: Path):
        self.directory = Path(directory)
        self.system = (self.directory / "system.md").read_text(encoding="utf-8")

    def render(self, name: str, header: Mapping[str, str], **values: str) -> str:
        """Machine header (TASK/MODULE_ID/...) first, then the template with $placeholders."""
        template = Template((self.directory / f"{name}.md").read_text(encoding="utf-8"))
        head = "\n".join(f"{k.upper()}: {v}" for k, v in header.items())
        return f"{head}\n\n{template.safe_substitute(values)}"


def format_knowledge(passages: Iterable) -> str:
    chunks = [f"### {p.title} — {p.heading}\n{p.text}" for p in passages]
    return "\n\n".join(chunks) if chunks else "(no reference material matched)"


def format_files(files: Mapping[str, str], max_chars: int = 12000) -> str:
    out, used = [], 0
    for name, body in files.items():
        if used >= max_chars:
            out.append(f"(… {len(files) - len(out)} more file(s) omitted for length)")
            break
        snippet = body[: max_chars - used]
        used += len(snippet)
        out.append(f"--- {name} ---\n{snippet}")
    return "\n\n".join(out) if out else "(no files)"
