import dataclasses
import json
import time

import pytest
from fastapi.testclient import TestClient

from forgemcu.api import create_app
from forgemcu.config import Settings
from forgemcu.runs import RunManager, RunRecord, RunState


@pytest.fixture
def settings(tmp_path):
    return dataclasses.replace(Settings(), output_dir=tmp_path / "out", gemini_api_key=None)


@pytest.fixture
def client(settings):
    with TestClient(create_app(settings)) as c:
        yield c


def _body(mcu="Arduino Uno", **extra):
    return {"specification": {"project_name": "Probe Project", "description": "d", "target_platform": mcu,
                              "modules": [{"id": "led", "type": "output"}]}, "model_provider": "mock", **extra}


def _wait(client, run_id, timeout=20):
    deadline = time.time() + timeout
    while time.time() < deadline:
        st = client.get(f"/api/runs/{run_id}").json()
        if st["status"] in ("completed", "failed"):
            return st
        time.sleep(0.05)
    raise AssertionError(f"run {run_id} did not finish: {st}")


def test_health_on_all_paths(client):
    for path in ("/health", "/api/health", "/"):
        assert client.get(path).json()["status"] == "healthy"


def test_generate_honours_selected_mcu(client):
    """Regression: target_platform used to be ignored, so Arduino got modular .c/.h files."""
    rid = client.post("/api/generate", json=_body()).json()["run_id"]
    st = _wait(client, rid)
    assert st["status"] == "completed", st["message"]
    assert st["framework"] == "arduino" and st["artifacts"]["code"] == 1
    files = [a["file_path"] for a in client.get("/api/artifacts", params={"run_id": rid}).json()]
    assert "firmware/probe_project.ino" in files
    assert not any(f.startswith("module_code/") for f in files)


def test_full_modular_run_and_logs(client):
    rid = client.post("/api/generate", json=_body(mcu="generic")).json()["run_id"]
    st = _wait(client, rid)
    assert st["status"] == "completed", st["message"]
    assert st["progress"] == 100
    assert [s["step"] for s in st["steps"]] == ["architecture", "code", "verify", "tests", "quality", "build"]
    assert st["artifacts"]["reports"] == 1  # regression: used to count the wrong directory
    logs = client.get(f"/api/runs/{rid}/logs").json()
    assert logs["build_logs"][0]["data"]["compilation_status"] in ("success", "skipped")
    assert "overall_score" in logs["quality_reports"][0]["data"]
    assert client.get(f"/api/output/{rid}/module_code/led/led.c").json()["content"].startswith('#include "led.h"')
    audit = client.get(f"/api/runs/{rid}/audit").json()
    assert audit and all(e["allowed"] for e in audit)


@pytest.mark.parametrize("path", [
    "..%2F..%2F..%2Fpyproject.toml", "../../../pyproject.toml", "%2Fetc%2Fpasswd",
    "run.json", "spec.json", "audit.jsonl",
])
def test_output_endpoint_blocks_traversal_and_internal_files(client, path):
    """Regression: /api/output/..%2F..%2F/pyproject.toml used to return the file."""
    rid = client.post("/api/generate", json=_body()).json()["run_id"]
    _wait(client, rid)
    for prefix in ("/api/output", "/artifacts/runs"):
        r = client.get(f"{prefix}/{rid}/{path}")
        assert r.status_code == 404, (prefix, path, r.text)


@pytest.mark.parametrize("run_id", ["..%2F..", "..", "UPPER", "a.b"])
def test_bad_run_ids_rejected(client, run_id):
    assert client.get(f"/api/output/{run_id}/x.c").status_code in (404, 422)


def test_unsafe_module_id_rejected(client):
    body = _body()
    body["specification"]["modules"] = [{"id": "../../evil"}]
    assert client.post("/api/generate", json=body).status_code == 422


def test_gemini_without_key_is_a_clear_error(client):
    r = client.post("/api/generate", json=_body(model_provider="gemini"))
    assert r.status_code == 422 and "API key" in r.json()["detail"]


def test_api_key_never_persisted(client, settings):
    # provider mock + key: key must not reach disk
    rid = client.post("/api/generate", json=_body(api_key="sk-SECRET-123")).json()["run_id"]
    _wait(client, rid)
    blob = "".join(p.read_text(errors="ignore") for p in (settings.runs_dir / rid).rglob("*") if p.is_file())
    assert "sk-SECRET-123" not in blob


def test_interrupted_runs_marked_failed_on_restart(settings):
    run_dir = settings.runs_dir / "x_1"
    run_dir.mkdir(parents=True)
    (run_dir / "run.json").write_text(RunRecord(run_id="x_1", status=RunState.RUNNING).model_dump_json())
    mgr = RunManager(settings)
    try:
        rec = mgr.get("x_1")
        assert rec.status == RunState.FAILED and "interrupted" in rec.message
        assert json.loads((run_dir / "run.json").read_text())["status"] == "failed"
    finally:
        mgr.shutdown()


def test_build_binaries_not_listed_or_served(client):
    rid = client.post("/api/generate", json=_body(mcu="generic")).json()["run_id"]
    _wait(client, rid)
    files = [a["file_path"] for a in client.get("/api/artifacts", params={"run_id": rid}).json()]
    assert files and not any(f.startswith(("_build/", "build/")) for f in files)
    assert client.get(f"/api/output/{rid}/_build/target/led.o").status_code == 404
