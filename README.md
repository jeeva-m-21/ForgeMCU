<div align="center">

# ForgeMCU Studio

**Governed multi-agent firmware generation for microcontrollers**

[![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-blue.svg)](https://www.python.org/downloads/)
[![License: MIT](https://img.shields.io/badge/license-MIT-green.svg)](LICENSE)

</div>

ForgeMCU turns a JSON description of an embedded system into firmware, unit tests, a quality report and a build log. Agents run in a LangGraph pipeline with a compiler-feedback loop:

```
architecture → code → verify ⇄ repair → tests → quality → build
```

**Benchmark:** on 6 embedded tasks (13 modules) with DeepSeek V4.1 Flash, 31% of modules compiled on the first attempt and **100% compiled after the repair loop**. 54% of the generated unit tests passed in a sandbox, at $0.038 per module. Method and full results are in [benchmarks/](benchmarks/README.md).

- **Target-aware.** The MCU name picks the framework and file layout: Arduino/ESP32/RP2040 get a single `.ino` sketch; STM32, nRF, PIC and generic targets get modular C99 `.h/.c` pairs.
- **Governed.** Every agent action (run, read, write) is checked against a role policy and recorded in a per-run audit log (`output/runs/<id>/audit.jsonl`).
- **Grounded.** Prompts include sections retrieved from the embedded-systems knowledge base in `rag_docs/`. The test and quality agents receive the generated code itself.
- **Honest output.** Quality metrics are measured from the generated sources (with cppcheck when installed). Build results say exactly what was compiled, skipped or not executed.
- **Self-repairing.** Every module is compiled right after generation. Compiler errors go back to the LLM for up to N repair rounds (`FORGEMCU_REPAIR_ROUNDS`, default 1).
- **Sandboxed tests.** Generated unit tests run in a throwaway Docker container: no network, read-only filesystem, non-root, all capabilities dropped, memory/CPU/PID limits, 10 s kill.
- **Measured.** Every LLM call is traced with tokens, cost and latency (`trace.jsonl`, or Langfuse if configured). A hard USD budget is enforced before each paid call, and `forgemcu eval` turns runs into benchmark numbers.
- **Works offline.** The default `mock` provider returns small, valid, compilable C, so the full pipeline runs without an API key. Use `fireworks` or `gemini` for real generation.

Architecture details: [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

## Quick start

Requirements: Python 3.10+, `gcc` for compile checks, Docker for running generated tests.

```bash
make install          # venv + pip install -e '.[dev]'
export FIREWORKS_API_KEY=...   # optional; without a key the offline mock provider is used
.venv/bin/forgemcu             # interactive shell
```

The shell works like a coding agent in your terminal. Describe the system in plain English; ForgeMCU drafts a spec, shows it, and after you confirm, runs the agents with a live view of each step, its tokens and its cost:

```
› temperature logger on STM32F103 with an I2C sensor and UART output
╭ Temperature Logger · STM32F103 → stm32_hal ─────────────────╮
│ module       type    interface  requirements                 │
│ temp_sensor  sensor  I2C        read every 1 s; …           │
│ uart_log     comm    UART       115200 baud; …              │
╰──────────────────────────────────────────────────────────────╯
Generate firmware for this spec? [y/N] y
✓ Architecture   2 modules                                   18s
✓ Code           2 modules                                   31s
✗ Compile check  1 module failed: uart_log                    1s
✓ Repair         round 1: 1 module rewritten                  6s
✓ Compile check  all modules compile                          1s
⠼ Unit tests     tests:temp_sensor: 12.4s
62s · 9 LLM calls · 41,210 tokens · $0.0291
```

| Command | Does |
|---|---|
| *any text* / `/new` | description → spec → confirm → run |
| `/run spec.json` | run an existing spec |
| `/runs`, `/open [id]`, `/show led.c` | browse runs, steps, build/test/quality results and files |
| `/provider`, `/model`, `/repair N`, `/tests on\|off` | change settings for the session |
| `/budget`, `/eval` | spending against the cap; run the benchmark |

Tab completes commands, file paths and file names; ↑ recalls history (`~/.forgemcu_history`); Ctrl-C cancels a run; Ctrl-D quits.

For scripts and CI:

```bash
forgemcu generate examples/embedded_temperature_monitor.json --provider fireworks
forgemcu eval --provider fireworks --repair-rounds 2 --budget 1.00   # benchmark
```

The web UI from v3.0 is archived at git tag `web-ui-archive`.

Output: `output/runs/<run_id>/{architecture,module_code|firmware,tests,reports,build_log}/`, plus `run.json` (status), `spec.json` and `audit.jsonl`.

## Spec format

```json
{
  "project_name": "Temperature Monitor",
  "target_mcu": "STM32F103",
  "description": "Reads a temperature sensor and logs over UART",
  "optimization_goal": "balanced",
  "safety_critical": false,
  "modules": [
    { "id": "temp_sensor", "type": "sensor", "interface": "I2C", "requirements": ["Sample every 5 s"] },
    { "name": "UART_LOG", "type": "comm", "interface": "UART" }
  ]
}
```

- `target_platform` and `mcu` are accepted as aliases for `target_mcu`.
- A module needs either an `id` (`[a-z][a-z0-9_]*`) or a `name` to derive one from.
- Module ids must be unique.

## Configuration

| Variable | Default | Meaning |
|---|---|---|
| `FORGEMCU_LLM_PROVIDER` | `mock` | Default provider (`mock`, `fireworks` or `gemini`) |
| `FIREWORKS_API_KEY` / `FIREWORKS_MODEL` | none / `deepseek-v4p1-flash` | Fireworks credentials and model |
| `GEMINI_API_KEY` / `GEMINI_MODEL` | none / `gemini-2.5-flash` | Gemini credentials and model |
| `FORGEMCU_LLM_BUDGET_USD` | `1.0` | Hard spending cap across runs (ledger `output/llm_spend.json`) |
| `FORGEMCU_REPAIR_ROUNDS` | `1` | Compile-error repair iterations |
| `FORGEMCU_TEST_SANDBOX` | `docker` | `docker` or `rlimit` |
| `LANGFUSE_PUBLIC_KEY` / `LANGFUSE_SECRET_KEY` / `LANGFUSE_BASE_URL` | none | Enable Langfuse tracing (`pip install 'forgemcu[tracing]'`) |
| `FORGEMCU_OUTPUT_DIR` | `output` | Where runs are stored |
| `FORGEMCU_ALLOW_TEST_EXECUTION` | `0` | Run generated unit tests (see Security) |

## Security model

- **Paths.** Run ids are generated by the server, module ids are validated, and every file read goes through a containment check. Only artifact folders are served.
- **Generated code is untrusted.** Target code is compiled with `-c` only. Host unit tests are built but **not executed** unless `FORGEMCU_ALLOW_TEST_EXECUTION=1`. When enabled they run statically linked in a throwaway Docker container (`--network none`, read-only, non-root, `--cap-drop ALL`, memory/CPU/PID limits, 10 s kill). Escape attempts are covered by tests (`tests/test_providers.py`).
- **No global state per request.** Provider, model and key travel with the run and are never set in the process environment.

## Development

```bash
make test    # pytest (unit, pipeline end-to-end with the mock LLM, shell)
make lint    # ruff
```

Roadmap (cross-compiling for real boards with PlatformIO, Renode emulation, a hardware-in-the-loop board farm): [docs/ROADMAP.md](docs/ROADMAP.md).

Layout: `forgemcu/` (package; `forgemcu/shell/` is the terminal UI), `rag_docs/` (knowledge base), `examples/` (specs), `tests/`.

## Authors

- **Jeeva M**: [GitHub](https://github.com/jeeva-m-21)
- Sanjith Badri
- Krithik Vishal

Acknowledgments: HCLTech (hackathon sponsor), Google Gemini, LangChain / LangGraph.

## License

MIT, see [LICENSE](LICENSE).
