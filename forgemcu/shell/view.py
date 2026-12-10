"""Live view of a pipeline run: one row per step, a spinner on the active step, running cost."""
from __future__ import annotations

import time
from typing import Any, Dict, List, Optional

from rich.console import Group
from rich.spinner import Spinner
from rich.table import Table
from rich.text import Text

from ..pipeline import STEP_NAMES

ICONS = {"completed": "[green]✓[/]", "warning": "[yellow]![/]", "failed": "[red]✗[/]", "skipped": "[dim]–[/]"}
LABELS = {
    "architecture": "Architecture", "code": "Code", "verify": "Compile check", "repair": "Repair",
    "tests": "Unit tests", "quality": "Quality", "build": "Build",
}


class RunView:
    """Fed by pipeline events; rendered by rich.live.Live."""

    def __init__(self, title: str):
        self.title = title
        self.rows: List[Dict[str, Any]] = []  # in order of execution (verify/repair may repeat)
        self.active: Optional[Dict[str, Any]] = None
        self.detail = ""
        self.calls = 0
        self.cost = 0.0
        self.tokens = 0
        self.started = time.monotonic()
        self.warnings: List[str] = []

    def on_event(self, kind: str, data: Dict[str, Any]) -> None:
        if kind == "step_started":
            self.active = {"step": data["step"], "status": "running", "message": "", "t0": time.monotonic()}
            self.rows.append(self.active)
            self.detail = ""
        elif kind == "step_finished":
            row = self.active if self.active and self.active["step"] == data["step"] else None
            if row is None:  # skipped steps have no start event
                row = {"step": data["step"]}
                self.rows.append(row)
            row.update(status=data["status"], message=data.get("message", ""), duration=data.get("duration_s"))
            if data["status"] == "completed" and (data.get("data") or {}).get("failing"):
                row["status"] = "warning"  # step ran, but found problems (e.g. modules that do not compile)
            self.active = None
        elif kind == "progress":
            self.detail = data.get("detail", "")
        elif kind == "llm_call":
            self.calls += 1
            self.cost += data.get("cost_usd", 0.0) or 0.0
            self.tokens += (data.get("prompt_tokens", 0) or 0) + (data.get("completion_tokens", 0) or 0)
            self.detail = f"{data.get('purpose') or data.get('step')}: {data.get('latency_s', 0):.1f}s"
        elif kind == "warning":
            self.warnings.append(data["message"])

    def __rich__(self):
        table = Table.grid(padding=(0, 2))
        table.add_column(width=2)
        table.add_column(min_width=14)
        table.add_column(ratio=1, overflow="fold")
        table.add_column(justify="right", width=7)
        seen = {r["step"] for r in self.rows}
        for row in self.rows:
            if row.get("status") == "running":
                icon = Spinner("dots", style="cyan")
                msg = Text(self.detail or "working…", style="cyan")
                dur = f"{time.monotonic() - row['t0']:.0f}s"
            else:
                icon = ICONS.get(row.get("status", ""), "?")
                msg = Text(row.get("message", ""), style="red" if row.get("status") == "failed" else "")
                dur = f"{row['duration']:.0f}s" if row.get("duration") else ""
            table.add_row(icon, LABELS.get(row["step"], row["step"]), msg, dur)
        for step in STEP_NAMES:  # upcoming steps, dimmed (repair only appears if it runs)
            if step not in seen and step != "repair" and self.active is not None:
                table.add_row("[dim]·[/]", f"[dim]{LABELS[step]}[/]", "", "")
        footer = Text(f"{time.monotonic() - self.started:.0f}s · {self.calls} LLM calls · "
                      f"{self.tokens:,} tokens · ${self.cost:.4f}", style="dim")
        parts = [Text(self.title, style="bold"), table, footer]
        parts += [Text(f"! {w}", style="yellow") for w in self.warnings]
        return Group(*parts)
