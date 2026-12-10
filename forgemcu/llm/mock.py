"""Deterministic offline LLM. Returns small but *valid* artifacts so the full
pipeline (including compilation) can run without network access or API keys.

It reads the machine header every prompt starts with:
    TASK: <architecture|module_code|firmware|tests|quality>
    MODULE_ID: <id>      (optional)
    PROJECT_ID: <id>     (optional)
"""
from __future__ import annotations

import re
from typing import Dict, List, Optional


def _header(prompt: str) -> Dict[str, str]:
    return {m.group(1).lower(): m.group(2).strip() for m in re.finditer(r"(?m)^([A-Z_]+):[ \t]*(\S+)[ \t]*$", prompt[:500])}


class MockLLM:
    provider = "mock"
    model = "mock-deterministic"

    def __init__(self, fallback_reason: Optional[str] = None):
        self.fallback_reason = fallback_reason
        self.calls: List[str] = []

    def generate(self, prompt: str, system: str = "") -> str:
        self.calls.append(prompt)
        h = _header(prompt)
        task = h.get("task", "")
        mod = h.get("module_id", "module")
        project = h.get("project_id", "firmware")
        builder = getattr(self, f"_{task}", None)
        return builder(mod, project) if builder else f"(mock) no template for task {task!r}"

    @staticmethod
    def _architecture(mod: str, project: str) -> str:
        return (
            f"# {project} architecture (mock)\n\n"
            "## Layers\n- Application: main loop and scheduling\n- Drivers: one module per peripheral\n- HAL: vendor abstraction\n\n"
            "## Error handling\nAll driver functions return a status code; callers must check it.\n"
        )

    @staticmethod
    def _module_code(mod: str, project: str) -> str:
        guard = f"{mod.upper()}_H"
        return (
            "###HEADER###\n"
            f"#ifndef {guard}\n#define {guard}\n\n#include <stdint.h>\n\n"
            f"typedef enum {{ {mod.upper()}_OK = 0, {mod.upper()}_ERR_PARAM = -1, {mod.upper()}_ERR_STATE = -2 }} {mod}_status_t;\n\n"
            f"{mod}_status_t {mod}_init(void);\n"
            f"{mod}_status_t {mod}_read(int32_t *out_value);\n\n#endif /* {guard} */\n"
            "###SOURCE###\n"
            f'#include "{mod}.h"\n\n#include <stddef.h>\n\nstatic uint8_t s_initialized = 0U;\n\n'
            f"{mod}_status_t {mod}_init(void)\n{{\n    s_initialized = 1U;\n    return {mod.upper()}_OK;\n}}\n\n"
            f"{mod}_status_t {mod}_read(int32_t *out_value)\n{{\n"
            f"    if (out_value == NULL) {{\n        return {mod.upper()}_ERR_PARAM;\n    }}\n"
            f"    if (s_initialized == 0U) {{\n        return {mod.upper()}_ERR_STATE;\n    }}\n"
            f"    *out_value = 0;\n    return {mod.upper()}_OK;\n}}\n"
        )

    def _repair(self, mod: str, project: str) -> str:
        return self._module_code(mod, project)

    @staticmethod
    def _firmware(mod: str, project: str) -> str:
        return (
            "```cpp\n"
            f"// {project} (mock sketch)\n"
            "const unsigned long PERIOD_MS = 1000UL;\nunsigned long lastTick = 0UL;\n\n"
            "void setup() {\n  Serial.begin(115200);\n}\n\n"
            "void loop() {\n  unsigned long now = millis();\n"
            "  if (now - lastTick >= PERIOD_MS) {\n    lastTick = now;\n    Serial.println(\"tick\");\n  }\n}\n```\n"
        )

    @staticmethod
    def _tests(mod: str, project: str) -> str:
        return (
            "###TEST_CODE###\n"
            f'#include "{mod}.h"\n#include <stdio.h>\n#include <stddef.h>\n\n'
            "static int failures = 0;\n#define CHECK(c) do { if (!(c)) { printf(\"FAIL %s:%d %s\\n\", __FILE__, __LINE__, #c); failures++; } } while (0)\n\n"
            "int main(void)\n{\n    int32_t v = 1;\n"
            f"    CHECK({mod}_read(&v) == {mod.upper()}_ERR_STATE);\n"
            f"    CHECK({mod}_init() == {mod.upper()}_OK);\n"
            f"    CHECK({mod}_read(NULL) == {mod.upper()}_ERR_PARAM);\n"
            f"    CHECK({mod}_read(&v) == {mod.upper()}_OK);\n"
            "    printf(\"%s\\n\", failures == 0 ? \"PASS\" : \"FAILED\");\n    return failures;\n}\n"
            "###TEST_CASES###\n"
            f"| ID | Case | Expected |\n|---|---|---|\n| T1 | read before init | ERR_STATE |\n| T2 | init | OK |\n| T3 | read(NULL) | ERR_PARAM |\n| T4 | read after init | OK |\n"
        )

    @staticmethod
    def _quality(mod: str, project: str) -> str:
        return "## Review (mock)\n- Status codes are checked consistently.\n- No dynamic allocation found.\n- Consider adding timeouts to blocking peripheral calls.\n"
