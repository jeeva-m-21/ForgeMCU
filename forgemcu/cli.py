"""Command line: `python -m forgemcu generate spec.json` or `python -m forgemcu serve`."""
from __future__ import annotations

import dataclasses
import json
import logging
import secrets
import sys
from pathlib import Path

import click
from pydantic import ValidationError

from .config import Settings
from .llm import LLMConfig
from .paths import slugify
from .pipeline import make_context, run_pipeline
from .spec import FirmwareSpec, RunOptions


@click.group()
@click.option("-v", "--verbose", is_flag=True)
def main(verbose: bool) -> None:
    """ForgeMCU: governed multi-agent firmware generation."""
    logging.basicConfig(level=logging.DEBUG if verbose else logging.WARNING, format="%(levelname)s %(name)s: %(message)s")


@main.command()
@click.argument("spec_file", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("--provider", type=click.Choice(["mock", "gemini"]), default=None, help="LLM provider (default: FORGEMCU_LLM_PROVIDER or mock)")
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
    provider = provider or settings.default_provider
    if provider == "gemini" and not settings.gemini_api_key:
        click.echo("provider gemini needs GEMINI_API_KEY in the environment or .env", err=True)
        sys.exit(2)
    llm = LLMConfig(provider=provider, model=model or (settings.gemini_model if provider == "gemini" else None),
                    api_key=settings.gemini_api_key if provider == "gemini" else None)
    run_id = f"{slugify(spec.project_name)}_{secrets.token_hex(4)}"

    def emit(kind, data):
        if kind == "step_finished":
            click.echo(f"  [{data['status']:>9}] {data['step']:<12} {data['message']}")
        elif kind == "warning":
            click.echo(f"  warning: {data['message']}", err=True)

    click.echo(f"run {run_id}  target={spec.target_mcu}  provider={provider}")
    ctx = make_context(run_id, spec, RunOptions(architecture_only=architecture_only, include_tests=not no_tests),
                       llm, settings, emit=emit)
    result = run_pipeline(ctx)
    click.echo(f"{'OK' if result.success else 'FAILED'}: {result.message}")
    click.echo(f"artifacts: {ctx.store.root}")
    sys.exit(0 if result.success else 1)


@main.command()
@click.option("--host", default="127.0.0.1")
@click.option("--port", default=8000, type=int)
@click.option("--reload", is_flag=True)
def serve(host: str, port: int, reload: bool) -> None:
    """Start the HTTP API."""
    import uvicorn

    uvicorn.run("forgemcu.api.server:app", host=host, port=port, reload=reload)


if __name__ == "__main__":
    main()
