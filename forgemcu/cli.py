"""Command line. `forgemcu` opens the interactive shell; `generate` and `eval` are for scripts and CI."""
from __future__ import annotations

import dataclasses
import json
import logging
import secrets
import sys
from pathlib import Path

import click
from pydantic import ValidationError

from . import history
from .config import Settings
from .llm import ProviderConfigError, config_for
from .paths import slugify
from .pipeline import make_context, run_pipeline
from .spec import FirmwareSpec, RunOptions


@click.group(invoke_without_command=True)
@click.option("-v", "--verbose", is_flag=True)
@click.option("--provider", type=click.Choice(["mock", "gemini", "fireworks"]), default=None, help="LLM provider for the shell")
@click.option("--model", default=None, help="Model for the shell")
@click.version_option(package_name="forgemcu")
@click.pass_context
def main(ctx: click.Context, verbose: bool, provider, model) -> None:
    """ForgeMCU: describe an embedded system, get compiled and tested firmware.

    Run with no command to open the interactive shell."""
    logging.basicConfig(level=logging.DEBUG if verbose else logging.WARNING, format="%(levelname)s %(name)s: %(message)s")
    if ctx.invoked_subcommand is None:
        from .shell.app import run_shell

        run_shell(Settings.from_env(), provider=provider, model=model)


@main.command()
@click.argument("spec_file", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("--provider", type=click.Choice(["mock", "gemini", "fireworks"]), default=None, help="LLM provider (default: FORGEMCU_LLM_PROVIDER or mock)")
@click.option("--model", default=None, help="Model name override")
@click.option("--output-dir", type=click.Path(file_okay=False, path_type=Path), default=None)
@click.option("--architecture-only", is_flag=True)
@click.option("--no-tests", is_flag=True)
@click.option("--run-tests", is_flag=True, help="Execute generated host unit tests (only on an isolated machine)")
def generate(spec_file: Path, provider, model, output_dir, architecture_only, no_tests, run_tests) -> None:
    """Run the full pipeline synchronously for SPEC_FILE (JSON)."""
    settings = Settings.from_env()
    settings = dataclasses.replace(
        settings,
        output_dir=output_dir or settings.output_dir,
        allow_test_execution=run_tests or settings.allow_test_execution,
    )
    try:
        spec = FirmwareSpec.model_validate(json.loads(spec_file.read_text(encoding="utf-8")))
    except (ValueError, ValidationError) as exc:
        click.echo(f"invalid spec: {exc}", err=True)
        sys.exit(2)
    try:
        llm = config_for(settings, provider, model)
    except ProviderConfigError as exc:
        click.echo(str(exc), err=True)
        sys.exit(2)
    run_id = f"{slugify(spec.project_name)}_{secrets.token_hex(4)}"

    def emit(kind, data):
        if kind == "step_finished":
            click.echo(f"  [{data['status']:>9}] {data['step']:<12} {data['message']}")
        elif kind == "warning":
            click.echo(f"  warning: {data['message']}", err=True)

    click.echo(f"run {run_id}  target={spec.target_mcu}  provider={llm.provider}  model={llm.model or '-'}")
    ctx = make_context(run_id, spec, RunOptions(architecture_only=architecture_only, include_tests=not no_tests),
                       llm, settings, emit=emit)
    result = run_pipeline(ctx)
    history.save(ctx, result)
    click.echo(f"{'OK' if result.success else 'FAILED'}: {result.message}")
    cost = sum(c.get("cost_usd", 0.0) for c in ctx.llm_calls)
    click.echo(f"llm calls: {len(ctx.llm_calls)}  cost: ${cost:.4f}")
    click.echo(f"artifacts: {ctx.store.root}")
    sys.exit(0 if result.success else 1)


@main.command("eval")
@click.argument("specs", nargs=-1, type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("--provider", type=click.Choice(["mock", "gemini", "fireworks"]), default="mock")
@click.option("--model", default=None)
@click.option("--repair-rounds", default=0, show_default=True, type=int, help="Compile-error repair iterations")
@click.option("--budget", "budget_usd", default=None, type=float, help="Hard USD cap (shared ledger in output dir)")
@click.option("--reasoning-effort", default="low", show_default=True)
@click.option("--sandbox", type=click.Choice(["docker", "rlimit"]), default=None)
@click.option("--results-dir", default=Path("benchmarks/results"), type=click.Path(file_okay=False, path_type=Path))
def eval_cmd(specs, provider, model, repair_rounds, budget_usd, reasoning_effort, sandbox, results_dir) -> None:
    """Benchmark the pipeline on SPECS (default: benchmarks/specs/*.json)."""
    from .evals import run_eval

    settings = Settings.from_env()
    settings = dataclasses.replace(settings, test_sandbox=sandbox or settings.test_sandbox,
                                   llm_budget_usd=budget_usd if budget_usd is not None else settings.llm_budget_usd)
    paths = list(specs) or sorted(Path("benchmarks/specs").glob("*.json"))
    if not paths:
        click.echo("no spec files given and benchmarks/specs/ is empty", err=True)
        sys.exit(2)
    try:
        llm = config_for(settings, provider, model, reasoning_effort=None if reasoning_effort == "default" else reasoning_effort)
    except ProviderConfigError as exc:
        click.echo(str(exc), err=True)
        sys.exit(2)
    if llm.budget:
        click.echo(f"budget: ${llm.budget.spent():.4f} spent of ${llm.budget.cap_usd:.2f} (ledger {llm.budget.ledger})")
    click.echo(f"eval {len(paths)} spec(s) · {llm.provider} {llm.model or ''} · repair rounds {repair_rounds} · sandbox {settings.test_sandbox}")

    def show(r):
        click.echo(f"  {r['spec']:<28} ok={str(r['pipeline_ok']):<5} compiled {r['compiled_before_repair']}->{r['compiled']}/{r['modules']}  "
                   f"tests {r['tests_passed']}/{r['modules']}  repairs {r['repairs']}  ${r['cost_usd']:.4f}  {r['wall_s']}s"
                   + ("" if r["pipeline_ok"] else f"  — {r['message'][:120]}"))

    res = run_eval(paths, llm, settings, results_dir, repair_rounds=repair_rounds, on_run=show)
    a = res["aggregate"]
    click.echo(f"compile {a['compile_rate_before_repair_pct']}% -> {a['compile_rate_pct']}% · tests built {a['test_build_rate_pct']}% · tests pass {a['test_pass_rate_pct']}% · "
               f"cost ${a['total_cost_usd']:.4f}")
    if llm.budget:
        click.echo(f"budget: ${llm.budget.spent():.4f} spent of ${llm.budget.cap_usd:.2f}")
    click.echo(f"results: {res['out_dir']}")



if __name__ == "__main__":
    main()
