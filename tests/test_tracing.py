import dataclasses
import gzip
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from forgemcu.config import Settings
from forgemcu.llm import LLMConfig
from forgemcu.pipeline import make_context, run_pipeline
from forgemcu.spec import FirmwareSpec, RunOptions
from forgemcu.tracing import LangfuseTracer, Tracer, make_tracer

SPEC = FirmwareSpec.model_validate({"project_name": "Trace Me", "modules": [{"id": "led"}]})


class FakeObs:
    def __init__(self, log, name, kind, parent):
        self.log, self.name, self.kind, self.parent = log, name, kind, parent
        self.updates, self.ended = [], False

    def start_observation(self, *, name, as_type="span", **kw):
        child = FakeObs(self.log, name, as_type, self.name)
        child.kw = kw
        self.log.append(child)
        return child

    def update(self, **kw):
        self.updates.append(kw)

    def end(self):
        self.ended = True


class FakeClient:
    def __init__(self):
        self.log, self.flushed = [], False

    def create_trace_id(self, seed=None):
        return "a" * 32

    def start_observation(self, *, name, as_type="span", trace_context=None, **kw):
        root = FakeObs(self.log, name, as_type, None)
        root.trace_context = trace_context
        self.log.append(root)
        return root

    def flush(self):
        self.flushed = True


def _run(tmp_path, tracer):
    ctx = make_context("r1", SPEC, RunOptions(), LLMConfig(), dataclasses.replace(Settings(), output_dir=tmp_path))
    ctx.tracer = tracer
    return ctx, run_pipeline(ctx)


def test_disabled_without_keys(monkeypatch):
    monkeypatch.delenv("LANGFUSE_PUBLIC_KEY", raising=False)
    assert type(make_tracer()) is Tracer


def test_trace_structure(tmp_path):
    client = FakeClient()
    _, res = _run(tmp_path, LangfuseTracer(client))
    assert res.success and client.flushed
    root = client.log[0]
    assert root.name == "forgemcu-run" and root.kind == "agent" and root.trace_context == {"trace_id": "a" * 32}
    steps = [o for o in client.log if o.kind == "chain"]
    assert [s.name for s in steps] == ["architecture", "code", "verify", "tests", "quality", "build"]
    gens = [o for o in client.log if o.kind == "generation"]
    assert {g.parent for g in gens} == {"architecture", "code", "tests", "quality"}
    assert all(o.ended for o in client.log)
    assert root.updates[-1]["output"]["success"] is True


def test_tracing_errors_never_break_run(tmp_path):
    class Exploding(FakeClient):
        def start_observation(self, **kw):
            raise ConnectionError("langfuse down")

    _, res = _run(tmp_path, LangfuseTracer(Exploding()))
    assert res.success


def test_real_sdk_exports_otlp(tmp_path):
    """Run the real Langfuse SDK against a local endpoint and check what it exports."""
    pytest.importorskip("langfuse")
    from langfuse import Langfuse

    bodies, paths = [], []

    class Sink(BaseHTTPRequestHandler):
        def do_POST(self):
            paths.append(self.path)
            bodies.append(self.rfile.read(int(self.headers.get("Content-Length", 0))))
            self.send_response(200)
            self.end_headers()

        def log_message(self, *a):
            pass

    server = HTTPServer(("127.0.0.1", 0), Sink)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        client = Langfuse(public_key="pk-test", secret_key="sk-test", base_url=f"http://127.0.0.1:{server.server_port}")
        _, res = _run(tmp_path, LangfuseTracer(client))
        client.flush()
        assert res.success
        blob = b"".join(gzip.decompress(b) if b[:2] == b"\x1f\x8b" else b for b in bodies)
        assert any("otel" in p for p in paths), paths
        for name in (b"forgemcu-run", b"architecture", b"verify", b"led"):
            assert name in blob, name
    finally:
        server.shutdown()
