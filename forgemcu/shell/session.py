"""Interactive session logic. Rendering goes to a rich Console; input comes from the caller
(prompt_toolkit in the terminal, plain strings in tests)."""
from __future__ import annotations

import dataclasses
import json
import secrets
import shlex
from pathlib import Path
from typing import Callable, Dict, List, Optional

from rich.console import Console
from rich.live import Live
from rich.markup import escape
from rich.panel import Panel
from rich.syntax import Syntax
from rich.table import Table
from rich.tree import Tree

from .. import __version__, history
from ..artifacts import ArtifactStore
from ..config import Settings
from ..intake import IntakeError, spec_from_text
from ..llm import PROVIDERS, Budget, ProviderConfigError, config_for, create_client
from ..paths import PathEscapeError, slugify
from ..pipeline import make_context, run_pipeline
from ..prompts import PromptLibrary
from ..spec import FirmwareSpec, RunOptions
from ..targets import resolve_target
from .view import RunView

Confirm = Callable[[str], bool]

COMMANDS: Dict[str, str] = {
    "/new": "describe a system in plain English → spec → run (same as typing text)",
    "/run": "run a spec file: /run path/to/spec.json",
    "/runs": "list recent runs",
    "/open": "open a run (default: latest): files, steps, build and quality summary",
    "/show": "show a file from the open run: /show led.c",
    "/provider": f"show or set the LLM provider ({', '.join(PROVIDERS)})",
    "/model": "show or set the model",
    "/repair": "show or set compile-repair rounds: /repair 2",
    "/tests": "execute generated unit tests in the sandbox: /tests on|off",
    "/budget": "spending so far against the cap",
    "/eval": "benchmark on benchmarks/specs (or given spec files)",
    "/help": "this list",
    "/exit": "quit (also Ctrl-D)",
}


class Session:
    def __init__(self, settings: Settings, console: Optional[Console] = None, confirm: Optional[Confirm] = None,
                 provider: Optional[str] = None, model: Optional[str] = None):
        self.settings = settings
        self.console = console or Console()
        self.confirm = confirm or (lambda q: self.console.input(f"{q} \\[y/N] ").strip().lower() in ("y", "yes"))
        self.provider = (provider or settings.default_provider).lower()
        self.model = model
        self.current_run: Optional[str] = None
        self.session_cost = 0.0
        self.prompts = PromptLibrary(settings.prompts_dir)

    # ── presentation ──────────────────────────────────────────────────
    def banner(self) -> None:
        self.console.print(Panel.fit(
            f"[bold]ForgeMCU[/] {__version__}  ·  describe an embedded system, get tested firmware\n"
            f"[dim]{self.status_line()}[/]\n"
            "[dim]Type a description, or /help. Ctrl-D to quit.[/]",
            border_style="cyan"))

    def status_line(self) -> str:
        model = self.model or (self.settings.fireworks_model if self.provider == "fireworks"
                               else self.settings.gemini_model if self.provider == "gemini" else "mock")
        budget = Budget(self.settings.llm_budget_usd, self.settings.budget_ledger)
        tests = "on" if self.settings.allow_test_execution else "off"
        return (f"{self.provider} · {model.rsplit('/', 1)[-1]} · repair {self.settings.repair_rounds} · "
                f"tests {tests} ({self.settings.test_sandbox}) · ${budget.spent():.2f}/${budget.cap_usd:.2f}")

    def error(self, msg: str) -> None:
        self.console.print(f"[red]✗[/] {escape(msg)}")

    # ── dispatch ──────────────────────────────────────────────────────
    def handle(self, line: str) -> bool:
        """Process one input line. Returns False when the session should end."""
        line = line.strip()
        if not line:
            return True
        if not line.startswith("/"):
            self.cmd_new(line)
            return True
        try:
            parts = shlex.split(line)
        except ValueError as exc:
            self.error(f"could not parse command: {exc}")
            return True
        cmd, args = parts[0].lower(), parts[1:]
        if cmd in ("/exit", "/quit"):
            return False
        handler = getattr(self, f"cmd_{cmd[1:]}", None)
        if cmd not in COMMANDS or handler is None:
            self.error(f"unknown command {cmd}; try /help")
            return True
        if cmd == "/new":
            handler(" ".join(args))
        else:
            handler(args)
        return True

    # ── commands ──────────────────────────────────────────────────────
    def cmd_help(self, args: List[str]) -> None:
        table = Table.grid(padding=(0, 2))
        for name, desc in COMMANDS.items():
            table.add_row(f"[cyan]{name}[/]", desc)
        self.console.print(table)
        self.console.print("[dim]Example: temperature logger on STM32F103 with an I2C sensor and UART output[/]")

    def _llm_config(self):
        return config_for(self.settings, self.provider, self.model)

    def cmd_new(self, description: str) -> None:
        if not description.strip():
            self.error("describe the system, e.g. /new PID motor speed control on ESP32 with an encoder")
            return
        try:
            cfg = self._llm_config()
        except ProviderConfigError as exc:
            self.error(str(exc))
            return
        llm = create_client(cfg)
        with self.console.status("Drafting a spec from your description…"):
            try:
                spec = spec_from_text(description, llm, self.prompts)
            except Exception as exc:  # IntakeError, provider errors, budget
                self.error(str(exc) if isinstance(exc, IntakeError) else f"{type(exc).__name__}: {exc}")
                return
        cost = getattr(llm, "total", None)
        if cost is not None:
            self.session_cost += cost.cost_usd
        self.print_spec(spec)
        path = self._save_spec(spec)
        self.console.print(f"[dim]saved {path} (edit it and /run it later if needed)[/]")
        if self.confirm("Generate firmware for this spec?"):
            self.run_spec(spec)

    def cmd_run(self, args: List[str]) -> None:
        if not args:
            self.error("usage: /run path/to/spec.json")
            return
        path = Path(args[0]).expanduser()
        try:
            spec = FirmwareSpec.model_validate(json.loads(path.read_text(encoding="utf-8")))
        except FileNotFoundError:
            self.error(f"no such file: {path}")
            return
        except ValueError as exc:
            self.error(f"invalid spec {path}: {exc}")
            return
        self.print_spec(spec)
        self.run_spec(spec)

    def cmd_runs(self, args: List[str]) -> None:
        runs = history.recent(self.settings.runs_dir)
        if not runs:
            self.console.print("[dim]no runs yet — describe a system to start one[/]")
            return
        table = Table(box=None, header_style="dim")
        for col in ("run", "project", "target", "result", "cost", "when"):
            table.add_column(col)
        for r in runs:
            result = "[green]ok[/]" if r.success and r.checks_passed is not False else (
                "[yellow]checks failed[/]" if r.success else "[red]failed[/]")
            table.add_row(r.run_id, r.project_name, f"{r.target_mcu} ({r.framework})", result,
                          f"${r.cost_usd:.4f}", r.created_at[:16].replace("T", " "))
        self.console.print(table)

    def cmd_open(self, args: List[str]) -> None:
        run_id = args[0] if args else (self.current_run or next((r.run_id for r in history.recent(self.settings.runs_dir, 1)), None))
        data = history.load(self.settings.runs_dir, run_id) if run_id else None
        if not data:
            self.error(f"run not found: {run_id}" if run_id else "no runs yet")
            return
        self.current_run = run_id
        store = ArtifactStore(self.settings.runs_dir / run_id)
        self.console.print(f"[bold]{escape(data['project_name'])}[/]  [dim]{run_id} · {data['target_mcu']} "
                           f"({data['framework']}) · {data['provider']} · ${data['cost_usd']:.4f}[/]")
        steps = Table.grid(padding=(0, 2))
        for s in data["steps"]:
            icon = {"completed": "[green]✓[/]", "failed": "[red]✗[/]"}.get(s["status"], "[dim]–[/]")
            steps.add_row(icon, s["step"], escape(s["message"] or ""))
        self.console.print(steps)
        tree = Tree(f"[dim]{store.root}[/]")
        branches: Dict[str, Tree] = {}
        for a in store.list():
            branch = branches.setdefault(a.category, tree.add(f"[cyan]{a.category}[/]"))
            branch.add(f"{a.rel_path.split('/', 1)[1]} [dim]{a.size} B[/]")
        self.console.print(tree)
        self._print_checks(store)
        self.console.print("[dim]/show <file> to read a file[/]")

    def _print_checks(self, store: ArtifactStore) -> None:
        try:
            build = json.loads(store.read("build_log/build_log.json"))
        except (OSError, ValueError, FileNotFoundError, PathEscapeError):
            return
        ut = build.get("unit_tests", {})
        line = f"build: compile [bold]{build.get('compilation_status')}[/]"
        if ut.get("test_modules"):
            not_run = sum(1 for t in ut["test_modules"].values() if t.get("passed") is None)
            line += f" · tests {ut.get('total_passed', 0)} passed, {ut.get('total_failed', 0)} failed"
            line += f", {not_run} not run" if not_run else ""
        try:
            q = json.loads(store.read("reports/quality_report.json"))
            line += f" · quality {q.get('overall_score')}/100, {len(q.get('findings', []))} finding(s)"
        except (OSError, ValueError, FileNotFoundError, PathEscapeError):
            pass
        self.console.print(line)

    def cmd_show(self, args: List[str]) -> None:
        if not args:
            self.error("usage: /show <file>  (path or file name from /open)")
            return
        if not self.current_run:
            self.cmd_open([])
            if not self.current_run:
                return
        store = ArtifactStore(self.settings.runs_dir / self.current_run)
        wanted = args[0]
        matches = [a for a in store.list() if a.rel_path == wanted or a.name == wanted or a.rel_path.endswith("/" + wanted)]
        if len(matches) != 1:
            self.error(f"{'no file' if not matches else 'ambiguous'}: {wanted}" +
                       (f" ({', '.join(m.rel_path for m in matches)})" if matches else ""))
            return
        rel = matches[0].rel_path
        lexer = {".c": "c", ".h": "c", ".ino": "cpp", ".cpp": "cpp", ".md": "markdown", ".json": "json"}.get(Path(rel).suffix, "text")
        self.console.print(f"[dim]{rel}[/]")
        self.console.print(Syntax(store.read(rel), lexer, line_numbers=True, word_wrap=True))

    def cmd_provider(self, args: List[str]) -> None:
        if args:
            name = args[0].lower()
            try:
                config_for(self.settings, name, self.model)
            except ProviderConfigError as exc:
                self.error(str(exc))
                return
            self.provider, self.model = name, None
        self.console.print(f"provider: [bold]{self.provider}[/]")

    def cmd_model(self, args: List[str]) -> None:
        if args:
            self.model = args[0]
        self.console.print(f"model: [bold]{self.status_line().split(' · ')[1]}[/]")

    def cmd_repair(self, args: List[str]) -> None:
        if args:
            if not args[0].isdigit() or int(args[0]) > 5:
                self.error("repair rounds must be 0–5")
                return
            self.settings = dataclasses.replace(self.settings, repair_rounds=int(args[0]))
        self.console.print(f"repair rounds: [bold]{self.settings.repair_rounds}[/]")

    def cmd_tests(self, args: List[str]) -> None:
        if args:
            if args[0] not in ("on", "off"):
                self.error("usage: /tests on|off")
                return
            self.settings = dataclasses.replace(self.settings, allow_test_execution=args[0] == "on")
        state = "on" if self.settings.allow_test_execution else "off"
        self.console.print(f"execute generated tests: [bold]{state}[/] (sandbox: {self.settings.test_sandbox})")

    def cmd_budget(self, args: List[str]) -> None:
        b = Budget(self.settings.llm_budget_usd, self.settings.budget_ledger)
        self.console.print(f"spent ${b.spent():.4f} of ${b.cap_usd:.2f} (this session ${self.session_cost:.4f}) "
                           f"· ledger {b.ledger}")

    def cmd_eval(self, args: List[str]) -> None:
        from ..evals import run_eval

        paths = [Path(a) for a in args] or sorted(Path("benchmarks/specs").glob("*.json"))
        if not paths:
            self.error("no specs: pass files or run from the repo root")
            return
        try:
            cfg = self._llm_config()
        except ProviderConfigError as exc:
            self.error(str(exc))
            return
        if cfg.provider != "mock" and not self.confirm(f"Run {len(paths)} spec(s) on {cfg.provider}? This costs money."):
            return

        def show(r):
            self.console.print(f"  {r['spec']:<28} compiled {r['compiled_before_repair']}→{r['compiled']}/{r['modules']}  "
                               f"tests {r['tests_passed']}/{r['modules']}  ${r['cost_usd']:.4f}")

        with self.console.status(f"Benchmarking {len(paths)} spec(s)…"):
            res = run_eval(paths, cfg, self.settings, Path("benchmarks/results"), repair_rounds=self.settings.repair_rounds, on_run=show)
        a = res["aggregate"]
        self.session_cost += a["total_cost_usd"]
        self.console.print(f"compile {a['compile_rate_before_repair_pct']}% → {a['compile_rate_pct']}% · "
                           f"tests pass {a['test_pass_rate_pct']}% · ${a['total_cost_usd']:.4f} · {res['out_dir']}")

    # ── helpers ───────────────────────────────────────────────────────
    def print_spec(self, spec: FirmwareSpec) -> None:
        target = resolve_target(spec.target_mcu)
        table = Table(box=None, header_style="dim", pad_edge=False)
        for col in ("module", "type", "interface", "requirements"):
            table.add_column(col)
        for m in spec.modules:
            table.add_row(m.id, m.type or "", m.interface or "", escape("; ".join(m.requirements)[:120]))
        self.console.print(Panel(table, title=f"[bold]{escape(spec.project_name)}[/] · {spec.target_mcu} → {target.framework}",
                                 title_align="left", border_style="dim"))

    def _save_spec(self, spec: FirmwareSpec) -> Path:
        specs_dir = self.settings.output_dir / "specs"
        specs_dir.mkdir(parents=True, exist_ok=True)
        path = specs_dir / f"{slugify(spec.project_name)}.json"
        path.write_text(spec.model_dump_json(indent=2, by_alias=False), encoding="utf-8")
        return path

    def run_spec(self, spec: FirmwareSpec) -> Optional[str]:
        try:
            cfg = self._llm_config()
        except ProviderConfigError as exc:
            self.error(str(exc))
            return None
        run_id = f"{slugify(spec.project_name)}_{secrets.token_hex(4)}"
        view = RunView(f"{spec.project_name} → {resolve_target(spec.target_mcu).framework}")
        ctx = make_context(run_id, spec, RunOptions(), cfg, self.settings, emit=view.on_event)
        try:
            with Live(view, console=self.console, refresh_per_second=8, transient=False):
                result = run_pipeline(ctx)
        except KeyboardInterrupt:
            self.error("cancelled")
            return None
        history.save(ctx, result)
        self.current_run = run_id
        self.session_cost += view.cost
        if result.success and result.checks_passed is not False:
            self.console.print(f"[green]✓[/] {escape(result.message)}")
        elif result.success:
            self.console.print(f"[yellow]![/] {escape(result.message)}")
        else:
            self.error(result.message)
        self.console.print(f"[dim]{ctx.store.root} · /open to inspect · /show <file>[/]")
        return run_id
