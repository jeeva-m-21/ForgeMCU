# Roadmap

ForgeMCU's checks get closer to real hardware level by level. Each level is a separate `toolchain` backend behind the same build step, so the pipeline, the eval harness and the UI do not change.

| Level | What it proves | Status |
|---|---|---|
| 0. Host | Portable logic compiles (`gcc -Wall -Wextra`) and the generated unit tests pass in a Docker sandbox | **done** |
| 1. Cross-compile | Code builds for the real board with its real SDK/HAL | next |
| 2. Emulate | Firmware boots and behaves in an emulator (no board needed) | planned |
| 3. Hardware-in-the-loop | Firmware is flashed to a physical board and its behaviour is checked over serial/GPIO | planned |

## Level 1: cross-compile with PlatformIO

- Map each `TargetProfile` to a PlatformIO `platform`/`board`/`framework`. For example: STM32F103 → `ststm32`/`bluepill_f103c8`/`stm32cube`, ESP32 → `espressif32`/`esp32dev`/`arduino`, RP2040 → `raspberrypi`/`pico`/`arduino`.
- Generate a throwaway `platformio.ini` per run and run `pio run` inside a pinned Docker image, so toolchains are cached and reproducible and nothing is installed on the host.
- Report flash/RAM usage from the linker map. That gives real numbers to compare against the board's limits.
- Feed compiler errors into the existing `verify ⇄ repair` loop. That already works for host compilation.

## Level 2: emulation (Renode / QEMU)

- Renode supports STM32 and nRF52 boards and can script UART expectations (`.robot` tests). The test agent would generate the expected serial transcript, and Renode would run the built `.elf` against it.
- This catches "compiles but hangs or faults at boot" without hardware.

## Level 3: hardware-in-the-loop board farm

- **`forgemcu-runner`**: a small agent on a machine with boards attached by USB (for example a Raspberry Pi). It registers its boards (serial number, family, probe) with the API and pulls jobs.
- **Flashing:** OpenOCD/pyOCD (ST-Link, CMSIS-DAP), `esptool` (ESP32), `picotool`/UF2 (RP2040).
- **Checks:** read UART for a time window and match the expected transcript; optionally toggle and read GPIO through a second board or a logic analyser.
- **Safety:** the runner only accepts signed jobs from the configured server, every job has a time limit, boards are power-cycled between jobs, and there is never network access from firmware tests.
- **Results:** the same shape as the host test results, so `build_log.json`, the eval harness and the UI show hardware results with no changes.

## Other planned work

- Live progress over SSE instead of polling.
- Repairing failing *tests* as well as failing compilation, with the LLM judging whether the test or the code is wrong.
- More benchmark tasks (DMA ring buffers, CAN frames, bootloader CRC checks) and evals across several models in CI (nightly, with a budget).
