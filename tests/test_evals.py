import dataclasses
import json
import shutil
from pathlib import Path

import pytest

from forgemcu.config import Settings
from forgemcu.evals import run_eval
from forgemcu.llm import LLMConfig

ROOT = Path(__file__).resolve().parent.parent


@pytest.mark.skipif(not shutil.which("gcc"), reason="gcc needed")
def test_eval_harness_with_mock(tmp_path):
    settings = dataclasses.replace(Settings(), output_dir=tmp_path / "out", test_sandbox="rlimit")
    specs = sorted((ROOT / "benchmarks/specs").glob("*.json"))[:2]
    res = run_eval(specs, LLMConfig(), settings, tmp_path / "results", repair_rounds=1)
    a = res["aggregate"]
    assert a["specs"] == 2 and a["modules"] == 4
    assert a["compile_rate_pct"] == 100.0 and a["test_pass_rate_pct"] == 100.0  # mock code is valid
    assert a["total_cost_usd"] == 0
    out = Path(res["out_dir"])
    saved = json.loads((out / "results.json").read_text())
    assert saved["aggregate"] == a
    assert "Modules compiling" in (out / "summary.md").read_text()
