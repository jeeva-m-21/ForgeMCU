# Benchmarks

`benchmarks/specs/` holds 6 firmware tasks (13 modules) whose logic can be unit-tested on a host: a ring-buffer UART logger, a fixed-point PID with anti-windup, button debouncing and press detection, Modbus RTU framing with CRC-16, a sensor conversion/filter/fault pipeline, and a cooperative scheduler with software timers.

```bash
forgemcu eval --provider fireworks --repair-rounds 2 --budget 1.00   # all specs
forgemcu eval benchmarks/specs/pid_controller.json --provider mock   # offline smoke test
```

Every run goes through the full pipeline. The numbers come from the run itself:
- **Compile:** `gcc -std=c99 -Wall -Wextra -c` on each module.
  - *Before repair*: the first compile check.
  - *Final*: after the verify ⇄ repair loop.
- **Generated tests:**
  - *Building*: the generated test compiles and links against the module.
  - *Passing*: it exits 0 inside the Docker sandbox (no network, read-only filesystem, non-root, 128 MB memory, 10 s limit).
- **Cost and tokens:** as reported by the provider, priced from `forgemcu/llm/openai_compat.py:PRICES`. Failed calls and retries are included.

## Results: DeepSeek V4.1 Flash on Fireworks, 2026-12-10

[`results/20261210T120818Z_…_r2/summary.md`](results/20261210T120818Z_accounts_fireworks_models_deepseek_v4p1_flash_r2/summary.md)

| Metric | Value |
|---|---|
| Modules compiling, first attempt | 4/13 (30.8%) |
| Modules compiling after compiler-feedback repair (≤2 rounds) | **13/13 (100%)** |
| Generated unit tests building | 10/13 (76.9%) |
| Generated unit tests passing in sandbox | 7/13 (53.8%) |
| Specs completing the whole pipeline | 5/6 |
| High-severity static findings | 0 |
| LLM calls | 47, with 10 repair calls |
| Tokens in / out | 175k / 371k (184k of the output was reasoning) |
| Cost | $0.50 total, $0.038 per module |
| Wall time per spec | median 279 s |

The failures, from the run artifacts:
- **modbus_frame:** the generated test file was longer than the 8,192-token output limit, so it was rejected rather than accepted truncated.
- **cooperative_scheduler:** one test exceeded the 10 s sandbox limit (a counter-wraparound loop). Another passed 114 of 115 checks.
- **First-attempt compile errors** were mostly a header and source that disagree (struct members, signatures), missing standard includes, and `#include`s of modules that do not exist. The repair loop fixed all of them.

These are single runs on a small suite. Treat them as a baseline to compare against, not as a leaderboard.
