<div align="center">

# ForgeMCU

**Describe an embedded system in plain English. Get C firmware that compiles and unit tests that pass.**

A multi-agent firmware generator for microcontrollers:
- A real compiler checks the generated code, and the model repairs it from the compiler's own errors.
- Generated tests run in a locked-down sandbox.
- Every model call is counted in tokens and dollars.

[![CI](https://github.com/jeeva-m-21/ForgeMCU/actions/workflows/ci.yml/badge.svg)](https://github.com/jeeva-m-21/ForgeMCU/actions/workflows/ci.yml)
[![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-blue.svg)](https://www.python.org/downloads/)
[![LangGraph](https://img.shields.io/badge/orchestration-LangGraph-1C3C3C.svg)](https://github.com/langchain-ai/langgraph)
[![License: MIT](https://img.shields.io/badge/license-MIT-green.svg)](LICENSE)

</div>

## Results

On a benchmark of 6 embedded tasks (13 C modules), with DeepSeek V4.1 Flash on Fireworks AI:

| Metric | Result |
|---|---|
| Modules compiling on the first attempt | **31%** (4/13) |
| Modules compiling after the compiler-feedback repair loop | **100%** (13/13) |
| Generated unit tests passing in the sandbox | **54%** (7/13) |
| Cost | **$0.038 per module** ($0.50 for the whole benchmark) |
| High-severity static-analysis findings | 0 |

```mermaid
xychart-beta
    title "Modules compiling, of 13"
    x-axis ["First attempt", "After repair (max 2 rounds)"]
    y-axis "Modules" 0 --> 13
    bar [4, 13]
```

- **Compile check:** `gcc -std=c99 -Wall -Wextra -c`.
- **Test pass:** the generated test program exits 0 inside the Docker sandbox.

These are single runs on a small suite. Treat them as a baseline to improve on, not a leaderboard score. Method, per-task results and failure analysis: [benchmarks/](benchmarks/README.md).

## What it looks like

Run `forgemcu` to open the interactive shell. This is a real session with Fireworks; the requirement text is trimmed:

```
› portable C ring buffer for logging UART bytes, 256 byte capacity, overwrite oldest
  when full, plus a CRC-8 checksum module for log frames
╭─ Portable UART Log Ring Buffer with CRC-8 · generic → generic ─────────────────────╮
│ module       type      requirements                                                 │
│ ring_buffer  storage   Buffer capacity is exactly 256 bytes, allocated statically … │
│ crc8         protocol  Computes a CRC-8 over a byte buffer given a pointer and …    │
╰─────────────────────────────────────────────────────────────────────────────────────╯
Generate firmware for this spec? [y/N] y
✓   Architecture    architecture generated                                      32s
✓   Code            2 module(s) generated for generic                           23s
!   Compile check   1/2 module(s) compile; failing: ring_buffer                  0s
✓   Repair          round 1: rewrote 1 module(s): ring_buffer                    5s
✓   Compile check   2/2 module(s) compile                                        0s
✓   Unit tests      tests generated for 2 module(s)                             75s
✓   Quality         quality score 100/100, 0 finding(s)                         52s
✓   Build           compile: success; tests: 2 passed, 0 failed, 0 not executed  2s
190s · 7 LLM calls · 63,542 tokens · $0.0567
```

- **While a step runs:** its row shows a spinner and the current model call.
- **Status bar:** shows the provider, model, repair rounds and spend against the budget.

| Command | Does |
|---|---|
| *any text* / `/new` | description → spec (shown and saved) → confirm → run |
| `/run spec.json` | run an existing spec file |
| `/runs` · `/open [id]` · `/show crc8.c` | browse runs, step results, the build/test/quality summary and files (syntax-highlighted) |
| `/provider` · `/model` · `/repair N` · `/tests on\|off` | change settings for this session |
| `/budget` · `/eval` | spend against the cap · run the benchmark |

**Keys:**
- Tab completes commands, file paths and generated file names.
- ↑ recalls history.
- Ctrl-C cancels a run.
- Ctrl-D quits.

## Architecture

```mermaid
flowchart LR
    user(["Engineer"]) -->|plain English| shell
    ci(["Scripts / CI"]) -->|spec.json| cmd

    subgraph cli["forgemcu CLI"]
        shell["Interactive shell<br/>prompt_toolkit + rich"]
        cmd["generate · eval"]
        intake["Intake agent<br/>text → validated spec"]
        shell --> intake
    end

    intake --> pipe
    cmd --> pipe

    subgraph core["Pipeline core"]
        pipe["LangGraph StateGraph<br/>one graph per run"]
        ctx["RunContext<br/>spec · target profile · policy · knowledge"]
        pipe --- ctx
    end

    pipe <--> llm["LLM layer<br/>Fireworks · Gemini · offline mock"]
    llm --- budget[("Budget ledger<br/>hard USD cap")]
    pipe --> gcc["gcc / cross toolchain<br/>compile checks"]
    pipe --> sandbox["Docker sandbox<br/>runs generated tests"]
    pipe --> store[("Run folder<br/>code · tests · reports · audit · trace")]
    llm -.->|optional| langfuse["Langfuse<br/>traces and cost"]
```

### The agent graph

Each step is a node in a LangGraph `StateGraph`. The compile check and the repair step form a cycle: compiler errors go back to the model until the code compiles or the round limit is reached.

```mermaid
flowchart LR
    A[Architecture] --> C[Code]
    C --> V{Compile check}
    V -- "errors, rounds left" --> R[Repair]
    R --> V
    V -- "compiles, or no rounds left" --> T[Unit tests]
    T --> Q[Quality]
    Q --> B[Build]
    B --> E((done))
```

| Agent | Reads | Produces |
|---|---|---|
| Architecture | spec, retrieved knowledge | `architecture.md`: module boundaries, interfaces, timing |
| Code | spec, architecture | a `.h`/`.c` pair per module, or one `.ino` sketch for Arduino-style targets |
| Compile check | generated code | compiler errors for each module (`gcc -std=c99 -Wall -Wextra -c`) |
| Repair | code plus the exact compiler errors | rewritten `.h`/`.c` for the failing modules only |
| Unit tests | the generated code itself | a self-checking C test program per module |
| Quality | code, tests | measured metrics: lines of code, complexity, banned constructs, cppcheck when installed |
| Build | code, tests | a build log: what compiled, ran and passed, and what was skipped and why |

Every agent runs under a role policy; for example, the test agent can read code but can only write tests. Each read and write is checked and recorded in `audit.jsonl`.

### One model call

```mermaid
sequenceDiagram
    participant Agent
    participant Budget as Budget ledger
    participant FW as Fireworks API
    participant Trace as trace.jsonl / Langfuse
    Agent->>Budget: reserve(worst-case cost)
    alt would exceed the cap
        Budget-->>Agent: BudgetExceeded (nothing is sent)
    else within budget
        Agent->>FW: chat completion (reasoning_effort=low)
        FW-->>Agent: text + token usage
        opt reasoning used the whole output limit
            Agent->>FW: retry with reasoning_effort=none
        end
        Agent->>Budget: record(actual cost)
        Agent->>Trace: step, tokens, cost, latency (failed calls too)
    end
```

Truncated answers are rejected, never accepted half-written. Rate-limit (429) and server (5xx) errors are retried with backoff.

### Running untrusted generated code

Generated code is untrusted, so it is handled in two ways:
- **Firmware** is only compiled (`-c`), never run.
- **Generated unit tests** run only when you enable them (`/tests on` or `FORGEMCU_ALLOW_TEST_EXECUTION=1`). They are statically linked and run in a throwaway container:

```
docker run --rm --init --network none --read-only --cap-drop ALL \
  --security-opt no-new-privileges --user 65534:65534 \
  --memory 128m --cpus 0.5 --pids-limit 32 --tmpfs /tmp:size=4m \
  -v <build dir>:/t:ro busybox:stable timeout -s KILL 10 /t/<test>
```

Automated tests try to reach the network, write to the filesystem, run as root and loop forever. They check that each attempt is blocked and that no container is left running.

## Tech stack

| Layer | Technology |
|---|---|
| Agent orchestration | LangGraph (`StateGraph` with a conditional repair cycle) |
| Models | Fireworks AI (OpenAI-compatible API; DeepSeek V4.1 Flash by default), Google Gemini, a deterministic offline mock |
| Validation | Pydantic v2 specs; module ids restricted to `[a-z][a-z0-9_]*` |
| Terminal UI | prompt_toolkit (input, completion, history, status bar), rich (live view, tables, syntax highlighting) |
| CLI | Click |
| HTTP | httpx, with retries and a hard budget guard |
| Observability | per-run `trace.jsonl`; optional Langfuse (one trace per run, a span per step, a generation per call with usage and cost) |
| Toolchain | gcc / arm-none-eabi-gcc for compile checks; cppcheck when installed |
| Sandbox | Docker (busybox image, statically linked tests); rlimits as a fallback |
| Knowledge | section-level retriever over `rag_docs/` (11 embedded-systems guides) |
| Testing and CI | pytest (83 tests), ruff, GitHub Actions (Python 3.10 and 3.12, Docker build) |

## Supported targets

The MCU name in the spec picks the framework, file layout and compiler:

| `target_mcu` matches | Framework | Output | Compile check |
|---|---|---|---|
| `generic`, or anything not listed below | portable C99 | `.h`/`.c` per module | host `gcc` |
| `STM32*` | STM32 HAL | `.h`/`.c` per module | `arm-none-eabi-gcc` if installed |
| `nRF5*` | Nordic nRF SDK | `.h`/`.c` per module | `arm-none-eabi-gcc` if installed |
| `PIC*` | Microchip Harmony | `.h`/`.c` per module | not yet |
| `ESP32`, `ESP8266` | Arduino-ESP32 | single `.ino` sketch | not yet |
| `RP2040`, `Pico` | Arduino-Pico | single `.ino` sketch | not yet |
| `Arduino`, `Uno`, `ATmega*` | Arduino | single `.ino` sketch | not yet |

ForgeMCU does not flash or talk to boards yet. It checks that the code compiles and that its logic passes tests on your computer. Real board support is planned in three levels in [docs/ROADMAP.md](docs/ROADMAP.md): PlatformIO cross-builds, Renode emulation, and hardware-in-the-loop testing.

## Quick start

Requirements: Python 3.10+ and `gcc`; Docker to run generated tests.

```bash
git clone https://github.com/jeeva-m-21/ForgeMCU && cd ForgeMCU
make install                    # venv + pip install -e '.[dev]'
docker pull busybox:stable      # test sandbox image

.venv/bin/forgemcu              # offline: uses the mock provider, no key needed

export FIREWORKS_API_KEY=...    # real generation
.venv/bin/forgemcu --provider fireworks
```

For scripts and CI:

```bash
forgemcu generate examples/embedded_temperature_monitor.json --provider fireworks
forgemcu eval --provider fireworks --repair-rounds 2 --budget 1.00   # reproduce the benchmark
```

`generate` exits 0 on success and 1 on failure. Each run is written to `output/runs/<run_id>/`:

```
architecture/   module_code/ or firmware/   tests/   reports/   build_log/
spec.json   run.json   audit.jsonl   trace.jsonl
```

## Spec format

The shell writes the spec for you from a description. You can also write or edit it by hand:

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

- **Module ids:** each module needs an `id` (`[a-z][a-z0-9_]*`) or a `name` to derive one from, and ids must be unique.
- **Aliases:** `target_platform` and `mcu` are accepted in place of `target_mcu`.

## Configuration

| Variable | Default | Meaning |
|---|---|---|
| `FORGEMCU_LLM_PROVIDER` | `mock` | `mock`, `fireworks` or `gemini` |
| `FIREWORKS_API_KEY` / `FIREWORKS_MODEL` | none / `deepseek-v4p1-flash` | Fireworks credentials and model |
| `GEMINI_API_KEY` / `GEMINI_MODEL` | none / `gemini-2.5-flash` | Gemini credentials and model |
| `FORGEMCU_LLM_BUDGET_USD` | `1.0` | Hard spending cap across all runs (ledger `output/llm_spend.json`) |
| `FORGEMCU_REPAIR_ROUNDS` | `1` | Compile-repair rounds |
| `FORGEMCU_ALLOW_TEST_EXECUTION` | `0` | Run generated unit tests |
| `FORGEMCU_TEST_SANDBOX` | `docker` | `docker` or `rlimit` |
| `FORGEMCU_OUTPUT_DIR` | `output` | Where runs are stored |
| `LANGFUSE_PUBLIC_KEY` / `LANGFUSE_SECRET_KEY` / `LANGFUSE_BASE_URL` | none | Enable Langfuse tracing (`pip install 'forgemcu[tracing]'`) |

API keys are read from the environment and passed along with each run. They are never written to disk or logs.

## Project layout

```
forgemcu/
  shell/          interactive terminal UI (session, live view, completion)
  agents/         architecture, code, verify, repair, tests, quality, build
  llm/            providers, budget ledger
  prompts/        versioned prompt templates
  pipeline.py     LangGraph graph          intake.py      text → spec
  toolchain.py    compile + sandbox        evals.py       benchmark harness
  tracing.py      Langfuse export          governance.py  role policy + audit log
benchmarks/       specs and committed results
rag_docs/         embedded-systems knowledge base
examples/         sample specs
tests/            pipeline end to end with the mock, providers, sandbox, shell, tracing
```

More detail: [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

## Development

```bash
make test    # pytest
make lint    # ruff
make shell   # open the shell from the venv
```

Contributions are welcome: see [CONTRIBUTING.md](CONTRIBUTING.md) and [SECURITY.md](SECURITY.md). The web UI from v3.0 is archived at git tag `web-ui-archive`.

## Authors

- **Jeeva M**: [GitHub](https://github.com/jeeva-m-21)
- Sanjith Badri
- Krithik Vishal

Acknowledgments: HCLTech (hackathon sponsor), Google Gemini, LangChain / LangGraph.

## License

MIT, see [LICENSE](LICENSE).
