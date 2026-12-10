"""MCU target profiles: decides framework, file layout and toolchain from the MCU name."""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Optional, Tuple


@dataclass(frozen=True)
class TargetProfile:
    family: str
    framework: str
    single_file: bool
    extension: str
    cross_compiler: Optional[str]  # executable name, compiled with -c only
    cflags: Tuple[str, ...] = ()
    notes: str = ""


_PROFILES: Tuple[Tuple[re.Pattern[str], TargetProfile], ...] = (
    (
        re.compile(r"\b(arduino|uno|mega|nano|atmega\w*|attiny\w*)\b"),
        TargetProfile("avr", "arduino", True, "ino", None, notes="Arduino setup()/loop() sketch"),
    ),
    (
        re.compile(r"\besp(32|8266)\w*"),
        TargetProfile("esp32", "arduino-esp32", True, "ino", None, notes="ESP32 Arduino core"),
    ),
    (
        re.compile(r"\b(rp2040|rp2350|pico\w*)\b"),
        TargetProfile("rp2040", "arduino-pico", True, "ino", None, notes="RP2040 Arduino core"),
    ),
    (
        re.compile(r"\bstm32\w*"),
        TargetProfile(
            "stm32", "stm32-hal", False, "c", "arm-none-eabi-gcc",
            ("-mcpu=cortex-m3", "-mthumb"), notes="STM32 HAL, modular .h/.c",
        ),
    ),
    (
        re.compile(r"\b(nrf5\w*|nordic)\b"),
        TargetProfile(
            "nrf", "nrf-sdk", False, "c", "arm-none-eabi-gcc",
            ("-mcpu=cortex-m4", "-mthumb"), notes="Nordic nRF SDK, modular .h/.c",
        ),
    ),
    (
        re.compile(r"\bpic(16|18|24|32)?\w*"),
        TargetProfile("pic", "harmony", False, "c", None, notes="Microchip Harmony, modular .h/.c"),
    ),
)

GENERIC = TargetProfile("generic", "generic", False, "c", "gcc", ("-std=c99",), notes="Portable C99, modular .h/.c")


def resolve_target(mcu: str) -> TargetProfile:
    name = (mcu or "").lower()
    for pattern, profile in _PROFILES:
        if pattern.search(name):
            return profile
    return GENERIC
