import dataclasses
import json
import shutil
import subprocess

import httpx
import pytest

from forgemcu.config import Settings
from forgemcu.llm import Budget, BudgetExceeded, LLMConfig, ProviderConfigError, config_for
from forgemcu.llm.openai_compat import FireworksLLM, price_for
from forgemcu.toolchain import build_and_run_test


def _reply(content="int x;", prompt=1000, completion=500, reasoning=100, status=200):
    body = {"choices": [{"message": {"content": content}, "finish_reason": "stop"}],
            "usage": {"prompt_tokens": prompt, "completion_tokens": completion,
                      "completion_tokens_details": {"reasoning_tokens": reasoning}}}
    return httpx.Response(status, json=body)


def _client(handler, budget=None, **kw):
    cfg = LLMConfig(provider="fireworks", model="deepseek-v4p1-flash", api_key="k", budget=budget, **kw)
    return FireworksLLM(cfg, transport=httpx.MockTransport(handler))


def test_fireworks_request_shape_usage_and_cost(tmp_path):
    seen = {}

    def handler(req):
        seen["auth"] = req.headers["authorization"]
        seen["body"] = json.loads(req.content)
        return _reply()

    budget = Budget(1.0, tmp_path / "ledger.json")
    llm = _client(handler, budget)
    assert llm.generate("hello", system="sys") == "int x;"
    assert seen["auth"] == "Bearer k"
    assert seen["body"]["model"] == "accounts/fireworks/models/deepseek-v4p1-flash"
    assert seen["body"]["reasoning_effort"] == "low"
    assert [m["role"] for m in seen["body"]["messages"]] == ["system", "user"]
    pin, pout = price_for(llm.model)
    expected = (1000 * pin + 500 * pout) / 1e6
    assert llm.last_usage.cost_usd == pytest.approx(expected)
    assert llm.last_usage.reasoning_tokens == 100
    assert budget.spent() == pytest.approx(expected)
    assert json.loads((tmp_path / "ledger.json").read_text())["spent_usd"] == pytest.approx(expected, abs=1e-6)


def test_budget_blocks_call_before_sending(tmp_path):
    calls = []
    budget = Budget(0.001, tmp_path / "l.json")
    llm = _client(lambda r: calls.append(r) or _reply(), budget)
    with pytest.raises(BudgetExceeded):
        llm.generate("x" * 1000)
    assert calls == []  # nothing was sent


def test_budget_is_shared_through_ledger(tmp_path):
    a, b = Budget(1.0, tmp_path / "l.json"), Budget(1.0, tmp_path / "l.json")
    a.record(0.4)
    b.record(0.5)
    assert a.spent() == pytest.approx(0.9) and a.remaining() == pytest.approx(0.1)


def test_retries_transient_errors(monkeypatch):
    monkeypatch.setattr("forgemcu.llm.openai_compat.time.sleep", lambda s: None)
    responses = iter([httpx.Response(503, text="busy"), _reply("ok")])
    assert _client(lambda r: next(responses)).generate("p") == "ok"


def test_client_error_not_retried():
    calls = []
    with pytest.raises(RuntimeError, match="HTTP 400"):
        _client(lambda r: calls.append(1) or httpx.Response(400, text="bad")).generate("p")
    assert len(calls) == 1


def test_empty_content_is_an_error():
    with pytest.raises(RuntimeError, match="empty completion"):
        _client(lambda r: _reply(content="")).generate("p")


def test_unknown_model_priced_conservatively():
    assert price_for("accounts/fireworks/models/some-new-model") == (3.00, 15.00)


def test_config_for(tmp_path):
    s = dataclasses.replace(Settings(), output_dir=tmp_path, fireworks_api_key=None, gemini_api_key=None)
    assert config_for(s, "mock").provider == "mock"
    with pytest.raises(ProviderConfigError, match="FIREWORKS_API_KEY"):
        config_for(s, "fireworks")
    cfg = config_for(dataclasses.replace(s, fireworks_api_key="fw-SECRET-42"), "fireworks")
    assert cfg.budget and cfg.budget.ledger == tmp_path / "llm_spend.json" and "fw-SECRET-42" not in repr(cfg)
    with pytest.raises(ProviderConfigError):
        config_for(s, "openai")


# ── docker sandbox ─────────────────────────────────────────────────────

def _docker_ok():
    return shutil.which("docker") and shutil.which("gcc") and subprocess.run(
        ["docker", "image", "inspect", "busybox:stable"], capture_output=True).returncode == 0


@pytest.mark.skipif(not _docker_ok(), reason="docker + busybox:stable + gcc needed")
@pytest.mark.parametrize("body,expect_pass", [
    ("int main(void){return 0;}", True),
    ("int main(void){return 3;}", False),
    # cannot write outside tmpfs (read-only root, read-only mount)
    ('#include <stdio.h>\nint main(void){FILE*f=fopen("/t/pwned","w"); return f!=NULL;}', True),
    # no network: socket connect must fail
    ('#include <sys/socket.h>\n#include <netinet/in.h>\n#include <arpa/inet.h>\n'
     'int main(void){int s=socket(AF_INET,SOCK_STREAM,0);struct sockaddr_in a={0};a.sin_family=AF_INET;'
     'a.sin_port=htons(53);a.sin_addr.s_addr=inet_addr("1.1.1.1");return connect(s,(struct sockaddr*)&a,sizeof a)==0;}', True),
    # runs as nobody, not root
    ('#include <unistd.h>\nint main(void){return getuid()==0;}', True),
])
def test_docker_sandbox_isolation(tmp_path, body, expect_pass):
    src = tmp_path / "test_x.c"
    src.write_text(body)
    res = build_and_run_test(src, [], [], tmp_path / "out", execute=True, sandbox="docker")
    assert res["status"] == "executed", res
    assert res["passed"] is expect_pass, res
    assert not (tmp_path / "out" / "pwned").exists()


@pytest.mark.skipif(not _docker_ok(), reason="docker needed")
def test_docker_sandbox_kills_infinite_loop(tmp_path):
    src = tmp_path / "test_loop.c"
    src.write_text("int main(void){for(;;){}}")
    res = build_and_run_test(src, [], [], tmp_path / "out", execute=True, sandbox="docker")
    assert res["passed"] is False and res["status"] == "timeout"
    leftover = subprocess.run(["docker", "ps", "-q", "--filter", "name=forgemcu-test-"], capture_output=True, text=True).stdout
    assert leftover.strip() == ""


def test_runaway_reasoning_retries_without_reasoning():
    efforts = []

    def handler(req):
        body = json.loads(req.content)
        efforts.append(body.get("reasoning_effort"))
        if body.get("reasoning_effort") == "low":
            return httpx.Response(200, json={"choices": [{"message": {"content": ""}, "finish_reason": "length"}],
                                             "usage": {"prompt_tokens": 100, "completion_tokens": 8192,
                                                       "completion_tokens_details": {"reasoning_tokens": 8192}}})
        return _reply("int ok;", prompt=100, completion=50, reasoning=0)

    llm = _client(handler)
    assert llm.generate("p") == "int ok;"
    assert efforts == ["low", "none"]
    assert llm.last_usage.retried and llm.last_usage.completion_tokens == 8192 + 50  # both attempts billed


def test_failed_call_usage_is_traced(tmp_path):
    from forgemcu.pipeline import make_context
    from forgemcu.spec import FirmwareSpec, RunOptions

    llm = _client(lambda r: _reply(content="", prompt=10, completion=20, reasoning=0))
    s = dataclasses.replace(Settings(), output_dir=tmp_path)
    ctx = make_context("r1", FirmwareSpec.model_validate({"project_name": "p", "modules": [{"id": "a"}]}),
                       RunOptions(), LLMConfig(), s, llm=llm)
    with pytest.raises(RuntimeError):
        ctx.generate("x")
    assert ctx.llm_calls[0]["error"] and ctx.llm_calls[0]["completion_tokens"] == 20 and ctx.llm_calls[0]["cost_usd"] > 0


def test_truncated_answer_is_never_returned():
    def handler(req):
        body = json.loads(req.content)
        if body.get("reasoning_effort") == "low":  # partial content + reasoning hit the limit
            return httpx.Response(200, json={"choices": [{"message": {"content": "int half"}, "finish_reason": "length"}],
                                             "usage": {"prompt_tokens": 10, "completion_tokens": 8192,
                                                       "completion_tokens_details": {"reasoning_tokens": 8100}}})
        return httpx.Response(200, json={"choices": [{"message": {"content": "int cut"}, "finish_reason": "length"}],
                                         "usage": {"prompt_tokens": 10, "completion_tokens": 8192}})

    with pytest.raises(RuntimeError, match="truncated"):
        _client(handler).generate("p")
