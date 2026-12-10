# Contributing to ForgeMCU

Thanks for helping. Issues and pull requests are welcome.

## Set up

```bash
make install                 # Python venv + package in editable mode + frontend deps
docker pull busybox:stable   # image used to sandbox generated unit tests
make test && make lint
```

Everything runs offline with the deterministic `mock` LLM; you only need an API key to measure real generation quality.

## Where things live

| You want to… | Look at |
|---|---|
| Support a new MCU family | `forgemcu/targets.py`: add a `TargetProfile` and a test in `tests/test_foundation.py` |
| Change what an agent does | `forgemcu/agents/<agent>.py` and its prompt in `forgemcu/prompts/` |
| Change the graph (steps, loops) | `forgemcu/pipeline.py` |
| Add an LLM provider | `forgemcu/llm/` (implement `generate()` and set `last_usage`), then register it in `config_for` |
| Add a benchmark task | `benchmarks/specs/*.json`: portable logic that can be unit-tested on a host |

## Rules

- Every behaviour change comes with a test. Pipeline changes should include a test using `MockLLM`, or a stub subclass of it.
- Agents touch files only through `RunContext.write` / `read_category`, so the policy check and audit log cannot be bypassed.
- Never execute generated code outside `toolchain.build_and_run_test` and its sandbox.
- Report measured numbers only. If something cannot be measured, leave it out rather than estimate it.
- If you change prompts or agents, run `forgemcu eval` before and after and put both summaries in the PR.
