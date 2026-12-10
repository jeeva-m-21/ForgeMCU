# ForgeMCU eval: fireworks / accounts/fireworks/models/deepseek-v4p1-flash

2026-12-10 12:08 UTC · 6 specs · 13 modules · repair rounds: 2 · test sandbox: docker

| Metric | Value |
|---|---|
| Pipeline success | 83.3% |
| C source extracted | 100.0% |
| Modules compiling before repair | 30.8% |
| Modules compiling (final, gcc -Wall -Wextra -c) | 100.0% |
| Generated tests building | 76.9% |
| Generated tests passing (sandboxed) | 53.8% |
| Repair calls | 10 |
| Mean quality score | 96.8 |
| High-severity findings | 0 |
| LLM calls (errors) | 47 (1) |
| Tokens in / out (reasoning) | 175,083 / 370,668 (183,785) |
| Total cost | $0.4973 |
| Cost per module | $0.0383 |
| Median / max wall time per spec | 279.49s / 356.94s |

| Spec | OK | Compiled (before → after repair) | Tests built | Tests passed | Repairs | Quality | Cost | Wall |
|---|---|---|---|---|---|---|---|---|
| button_debounce.json | yes | 1 → 2/2 | 2/2 | 2/2 | 1 | 88 | $0.0845 | 273.19s |
| cooperative_scheduler.json | yes | 0 → 2/2 | 2/2 | 0/2 | 2 | 100 | $0.0927 | 337.85s |
| modbus_frame.json | no | 2 → 2/2 | 0/2 | 0/2 | 0 | n/a | $0.0657 | 202.75s |
| pid_controller.json | yes | 0 → 2/2 | 2/2 | 2/2 | 2 | 100 | $0.0672 | 285.79s |
| ring_buffer_logger.json | yes | 0 → 2/2 | 1/2 | 1/2 | 3 | 100 | $0.1081 | 356.94s |
| sensor_filter.json | yes | 1 → 3/3 | 3/3 | 2/3 | 2 | 96 | $0.0790 | 222.36s |
