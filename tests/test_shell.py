"""Interactive shell: driven with plain strings and a recording console (no TTY needed)."""
import dataclasses
import json

import pytest
from prompt_toolkit.document import Document
from rich.console import Console

from forgemcu import history
from forgemcu.config import Settings
from forgemcu.intake import IntakeError, spec_from_text
from forgemcu.llm.mock import MockLLM
from forgemcu.prompts import PromptLibrary
from forgemcu.shell import Session
from forgemcu.shell.app import ShellCompleter


@pytest.fixture
def settings(tmp_path):
    return dataclasses.replace(Settings.from_env(), output_dir=tmp_path / "out", default_provider="mock",
                               llm_budget_usd=1.0, test_sandbox="rlimit", allow_test_execution=False)


def _session(settings, answers=()):
    answers = list(answers)
    console = Console(record=True, width=140, force_terminal=False, color_system=None)
    return Session(settings, console=console, confirm=lambda q: answers.pop(0) if answers else False)


def _text(s):
    return s.console.export_text()


def test_description_becomes_spec_and_runs_after_confirmation(settings):
    s = _session(settings, answers=[True])
    assert s.handle("temperature logger on STM32F103 with an I2C temp sensor and UART output")
    out = _text(s)
    assert "temp_sensor" in out and "uart_log" in out and "stm32" in out.lower()
    assert "Generate firmware" not in out  # confirm prompt is the injected callable
    assert s.current_run and (settings.runs_dir / s.current_run / "run.json").is_file()
    assert "✓" in out
    saved = list((settings.output_dir / "specs").glob("*.json"))
    assert len(saved) == 1 and json.loads(saved[0].read_text())["modules"]


def test_declining_confirmation_does_not_run(settings):
    s = _session(settings, answers=[False])
    s.handle("blink an led on arduino uno")
    assert s.current_run is None and not settings.runs_dir.exists()


def test_run_open_show_runs(settings, tmp_path):
    spec = {"project_name": "Blinky", "target_mcu": "generic",
            "modules": [{"id": "led", "type": "actuator", "description": "status LED"}]}
    f = tmp_path / "spec.json"
    f.write_text(json.dumps(spec))
    s = _session(settings)
    s.handle(f"/run {f}")
    run_id = s.current_run
    assert run_id and history.load(settings.runs_dir, run_id)["success"]
    s.handle("/runs")
    s.handle("/open")
    s.handle("/show led.c")
    s.handle("/show led.h")
    out = _text(s)
    assert run_id in out and "Blinky" in out
    assert "module_code" in out and "build: compile" in out
    assert "#include" in out  # file content rendered


def test_errors_are_reported_not_raised(settings, tmp_path):
    s = _session(settings)
    bad = tmp_path / "bad.json"
    bad.write_text("{\"modules\": []}")
    for line in ("/nope", "/run", "/run missing.json", f"/run {bad}", "/show x.c", "/open zzz",
                 "/repair 9", "/tests maybe", "/provider gpt", '/run "unclosed', "/new"):
        assert s.handle(line) is True
    out = _text(s)
    assert out.count("✗") >= 10 and "Traceback" not in out


def test_settings_commands(settings):
    s = _session(settings)
    s.handle("/repair 3")
    s.handle("/tests on")
    s.handle("/budget")
    assert s.settings.repair_rounds == 3 and s.settings.allow_test_execution
    assert "repair 3" in s.status_line() and "tests on" in s.status_line()
    assert "spent $0.0000 of $1.00" in _text(s)


def test_fireworks_without_key_is_refused(settings):
    s = _session(dataclasses.replace(settings, fireworks_api_key=None))
    s.handle("/provider fireworks")
    assert s.provider == "mock" and "✗" in _text(s)


def test_exit_and_blank(settings):
    s = _session(settings)
    assert s.handle("   ") is True
    assert s.handle("/exit") is False and s.handle("/quit") is False


def test_shell_view_survives_path_escape_in_show(settings, tmp_path):
    spec = {"project_name": "P", "target_mcu": "generic", "modules": [{"id": "led", "description": "x"}]}
    f = tmp_path / "s.json"
    f.write_text(json.dumps(spec))
    s = _session(settings)
    s.handle(f"/run {f}")
    s.handle("/show ../../../etc/passwd")
    assert "root:" not in _text(s)
    assert history.load(settings.runs_dir, "../" + s.current_run) is None


def test_completer(settings):
    s = _session(settings)
    names = [c.text for c in ShellCompleter(s).get_completions(Document("/re"), None)]
    assert names == ["/repair"]
    assert [c.text for c in ShellCompleter(s).get_completions(Document("/provider fi"), None)] == ["fireworks"]
    assert list(ShellCompleter(s).get_completions(Document("hello"), None)) == []


def test_intake_retries_invalid_json_then_fails():
    class Bad:
        provider, model = "x", "y"
        def __init__(self): self.prompts = []
        def generate(self, prompt, system=""):
            self.prompts.append(prompt)
            return "not json"

    llm = Bad()
    with pytest.raises(IntakeError):
        spec_from_text("a thing", llm, PromptLibrary(Settings.from_env().prompts_dir))
    assert len(llm.prompts) == 2 and "previous answer was invalid" in llm.prompts[1]


def test_intake_mock_offline():
    spec = spec_from_text("button and led on esp32", MockLLM(), PromptLibrary(Settings.from_env().prompts_dir))
    assert {m.id for m in spec.modules} == {"button_input", "status_led"} and spec.target_mcu == "esp32"


def test_cli_no_args_pipes_into_shell(settings, monkeypatch):
    from click.testing import CliRunner

    from forgemcu.cli import main

    monkeypatch.setenv("FORGEMCU_OUTPUT_DIR", str(settings.output_dir))
    monkeypatch.setenv("FORGEMCU_LLM_PROVIDER", "mock")
    res = CliRunner().invoke(main, [], input="/help\n/runs\n/exit\n")
    assert res.exit_code == 0, res.output
    assert "ForgeMCU" in res.output and "/repair" in res.output and "no runs yet" in res.output


def test_view_marks_steps_that_found_problems():
    from forgemcu.shell.view import RunView

    v = RunView("t")
    v.on_event("step_started", {"step": "verify"})
    v.on_event("step_finished", {"step": "verify", "status": "completed", "message": "1/2 compile",
                                 "duration_s": 0.1, "data": {"failing": ["a"]}})
    v.on_event("step_finished", {"step": "tests", "status": "skipped", "message": "off"})
    v.on_event("llm_call", {"step": "code", "cost_usd": 0.01, "prompt_tokens": 5, "completion_tokens": 7, "latency_s": 1})
    assert [r["status"] for r in v.rows] == ["warning", "skipped"] and v.calls == 1 and v.tokens == 12
    console = Console(record=True, width=100, color_system=None)
    console.print(v)
    out = console.export_text()
    assert "! " in out and "Compile check" in out and "$0.0100" in out
