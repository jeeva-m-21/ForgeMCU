import dataclasses
import json
import shutil

import pytest

from forgemcu.config import Settings
from forgemcu.governance import Policy
from forgemcu.llm import LLMConfig
from forgemcu.llm.mock import MockLLM
from forgemcu.pipeline import make_context, run_pipeline
from forgemcu.spec import FirmwareSpec, RunOptions

needs_gcc = pytest.mark.skipif(not shutil.which("gcc"), reason="gcc not installed")


def _settings(tmp_path, **kw):
    return dataclasses.replace(Settings(), output_dir=tmp_path / "out", **kw)


def _spec(mcu="generic C", modules=("temp_sensor", "uart_log")):
    return FirmwareSpec.model_validate({
        "project_name": "Temp Monitor", "target_mcu": mcu,
        "modules": [{"id": m, "type": "sensor"} for m in modules],
    })


def _run(tmp_path, spec, options=None, llm=None, **settings_kw):
    events = []
    ctx = make_context("run1", spec, options or RunOptions(), LLMConfig(), _settings(tmp_path, **settings_kw),
                       emit=lambda k, d: events.append((k, d)), llm=llm)
    return ctx, run_pipeline(ctx), events


@needs_gcc
def test_generic_target_full_run_compiles_and_runs_tests(tmp_path):
    ctx, res, events = _run(tmp_path, _spec(), allow_test_execution=True)
    assert res.success, res.message
    assert [s["step"] for s in res.steps] == ["architecture", "code", "tests", "quality", "build"]
    assert res.checks_passed is True
    log = json.loads(ctx.store.read("build_log/build_log.json"))
    assert log["compilation_status"] == "success"
    assert log["unit_tests"]["total_passed"] == 2 and log["unit_tests"]["status"] == "executed"
    report = json.loads(ctx.store.read("reports/quality_report.json"))
    assert report["metrics"]["functions"]["value"] == 4  # 2 modules x (init, read)
    assert report["findings"] == []
    assert any(k == "step_finished" for k, _ in events)


@needs_gcc
def test_tests_not_executed_by_default(tmp_path):
    ctx, res, _ = _run(tmp_path, _spec())
    log = json.loads(ctx.store.read("build_log/build_log.json"))
    assert log["unit_tests"]["status"] == "built_not_executed"
    assert all(t["passed"] is None for t in log["unit_tests"]["test_modules"].values())


def test_arduino_target_produces_single_sketch(tmp_path):
    ctx, res, _ = _run(tmp_path, _spec(mcu="Arduino Uno"))
    assert res.success, res.message
    cats = {a.category for a in ctx.store.list()}
    assert "firmware" in cats and "module_code" not in cats
    assert ctx.store.list("firmware")[0].name == "temp_monitor.ino"


def test_stm32_without_cross_compiler_reports_skip(tmp_path):
    if shutil.which("arm-none-eabi-gcc"):
        pytest.skip("cross compiler present")
    ctx, res, _ = _run(tmp_path, _spec(mcu="STM32F103"))
    log = json.loads(ctx.store.read("build_log/build_log.json"))
    assert log["compilation_status"] == "skipped"
    assert "arm-none-eabi-gcc" in log["compilation_details"]["reason"]


def test_architecture_only_skips_the_rest(tmp_path):
    _, res, _ = _run(tmp_path, _spec(), RunOptions(architecture_only=True))
    assert res.success
    assert [s["status"] for s in res.steps] == ["completed", "skipped", "skipped", "skipped", "skipped"]


def test_llm_error_fails_run_and_stops(tmp_path):
    class Boom(MockLLM):
        def generate(self, prompt, system=""):
            if "TASK: module_code" in prompt:
                raise RuntimeError("provider down")
            return super().generate(prompt, system)

    _, res, _ = _run(tmp_path, _spec(), llm=Boom())
    assert not res.success
    assert "code failed" in res.message and "provider down" in res.message
    assert [s["step"] for s in res.steps] == ["architecture", "code"]


def test_policy_violation_stops_pipeline(tmp_path):
    ctx = make_context("run1", _spec(), RunOptions(), LLMConfig(), _settings(tmp_path))
    ctx.policy = Policy(ctx.policy.audit_path, permissions={"architecture_agent": frozenset({"run:agent", "read:spec"})})
    res = run_pipeline(ctx)
    assert not res.success and "policy violation" in res.message


def test_mock_fallback_is_reported(tmp_path):
    ctx = make_context("run1", _spec(), RunOptions(architecture_only=True), LLMConfig(provider="gemini"), _settings(tmp_path))
    res = run_pipeline(ctx)
    assert res.llm["provider"] == "mock" and "no API key" in res.llm["fallback_reason"]
