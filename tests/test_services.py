import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

from forgemcu.artifacts import ArtifactStore
from forgemcu.governance import Policy, PolicyViolation
from forgemcu.knowledge import Retriever
from forgemcu.llm import LLMConfig, create_client
from forgemcu.llm.mock import MockLLM
from forgemcu.paths import PathEscapeError

ROOT = Path(__file__).resolve().parent.parent


# ── governance ─────────────────────────────────────────────────────────

def test_policy_allows_scoped_and_audits(tmp_path):
    p = Policy(tmp_path / "audit.jsonl")
    p.require("code_agent", "write", "module_code:led")
    with pytest.raises(PolicyViolation):
        p.require("test_agent", "write", "module_code:led")
    lines = [json.loads(l) for l in (tmp_path / "audit.jsonl").read_text().splitlines()]
    assert [l["allowed"] for l in lines] == [True, False]


def test_policy_unknown_role_denied(tmp_path):
    with pytest.raises(PolicyViolation):
        Policy(tmp_path / "a.jsonl").require("rogue_agent", "run", "agent")


# ── knowledge ──────────────────────────────────────────────────────────

def test_retriever_returns_relevant_docs():
    r = Retriever(ROOT / "rag_docs")
    hits = r.search("I2C sensor driver", top_k=2, module_type="sensor")
    assert hits, "retriever returned nothing for a core embedded query"
    assert len(hits) <= 2
    assert all(h.doc_id and h.text for h in hits)


def test_retriever_missing_dir_is_empty(tmp_path):
    assert Retriever(tmp_path / "nope").search("anything") == []


# ── llm ────────────────────────────────────────────────────────────────

def test_create_client_defaults_to_mock_and_never_touches_env(monkeypatch):
    before = dict(os.environ)
    client = create_client(LLMConfig(provider="gemini", api_key=None))
    assert isinstance(client, MockLLM)  # no key -> mock, with a reason
    assert client.fallback_reason
    assert dict(os.environ) == before


def test_llm_config_repr_hides_key():
    assert "secret123" not in repr(LLMConfig(provider="gemini", api_key="secret123"))


@pytest.mark.skipif(not shutil.which("gcc"), reason="gcc not installed")
def test_mock_code_compiles(tmp_path):
    from forgemcu.agents.parsing import split_header_source

    raw = MockLLM().generate("TASK: module_code\nMODULE_ID: temp_sensor\n")
    header, source = split_header_source(raw, "temp_sensor")
    (tmp_path / "temp_sensor.h").write_text(header)
    (tmp_path / "temp_sensor.c").write_text(source)
    proc = subprocess.run(["gcc", "-std=c99", "-Wall", "-Werror", "-c", "temp_sensor.c"], cwd=tmp_path, capture_output=True, text=True)
    assert proc.returncode == 0, proc.stderr


# ── artifacts ──────────────────────────────────────────────────────────

def test_artifact_store_write_list_read(tmp_path):
    store = ArtifactStore(tmp_path / "run1")
    path = store.write("module_code", "led/led.c", "int x;", agent_id="code_agent", meta={"k": 1})
    assert path.read_text() == "int x;"
    listed = store.list()
    assert [a.rel_path for a in listed] == ["module_code/led/led.c"]
    assert listed[0].category == "module_code"
    assert store.read("module_code/led/led.c") == "int x;"
    meta = json.loads(path.with_name("led.c.meta.json").read_text())
    assert meta["agent_id"] == "code_agent" and meta["sha256"]


@pytest.mark.parametrize("bad", ["../../x.c", "/etc/passwd"])
def test_artifact_store_rejects_escape(tmp_path, bad):
    store = ArtifactStore(tmp_path / "run1")
    with pytest.raises(PathEscapeError):
        store.write("module_code", bad, "x", agent_id="a")
    with pytest.raises(PathEscapeError):
        store.read(bad)


def test_artifact_store_rejects_unknown_category(tmp_path):
    with pytest.raises(ValueError):
        ArtifactStore(tmp_path).write("../etc", "x", "x", agent_id="a")
