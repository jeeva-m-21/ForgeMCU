from pathlib import Path

import pytest
from pydantic import ValidationError

from forgemcu.paths import PathEscapeError, safe_join, slugify
from forgemcu.spec import FirmwareSpec
from forgemcu.targets import resolve_target

# ── paths ──────────────────────────────────────────────────────────────

def test_slugify_strips_traversal_and_symbols():
    assert slugify("../../etc/Temp Monitor-v2!") == "etc_temp_monitor_v2"
    assert slugify("   ") == "project"


def test_safe_join_allows_children(tmp_path: Path):
    assert safe_join(tmp_path, "a/b.c") == (tmp_path / "a" / "b.c").resolve()


@pytest.mark.parametrize("bad", ["../x", "a/../../x", "/etc/passwd", "a/../../.."])
def test_safe_join_rejects_escape(tmp_path: Path, bad: str):
    with pytest.raises(PathEscapeError):
        safe_join(tmp_path, bad)


def test_safe_join_rejects_symlink_escape(tmp_path: Path):
    outside = tmp_path.parent / "outside_target"
    outside.mkdir(exist_ok=True)
    (tmp_path / "link").symlink_to(outside)
    with pytest.raises(PathEscapeError):
        safe_join(tmp_path, "link/secret")


# ── spec ───────────────────────────────────────────────────────────────

def _spec(**kw):
    base = {"project_name": "Temp Monitor", "target_mcu": "STM32F103", "modules": [{"id": "temp_sensor"}]}
    base.update(kw)
    return FirmwareSpec.model_validate(base)


def test_spec_accepts_target_platform_alias():
    spec = FirmwareSpec.model_validate(
        {"project_name": "p", "target_platform": "Arduino Uno", "modules": [{"id": "led"}]}
    )
    assert spec.target_mcu == "Arduino Uno"


@pytest.mark.parametrize("bad_id", ["../evil", "a/b", "Has Space", "", "x" * 65])
def test_spec_rejects_unsafe_module_ids(bad_id):
    with pytest.raises(ValidationError):
        _spec(modules=[{"id": bad_id}])


def test_spec_rejects_duplicate_module_ids():
    with pytest.raises(ValidationError):
        _spec(modules=[{"id": "a"}, {"id": "a"}])


def test_spec_requires_modules():
    with pytest.raises(ValidationError):
        _spec(modules=[])


# ── targets ────────────────────────────────────────────────────────────

@pytest.mark.parametrize(
    "mcu,framework,single,ext",
    [
        ("Arduino Uno", "arduino", True, "ino"),
        ("ATmega328P", "arduino", True, "ino"),
        ("ESP32-WROOM", "arduino-esp32", True, "ino"),
        ("STM32F103C8", "stm32-hal", False, "c"),
        ("nRF52840", "nrf-sdk", False, "c"),
        ("RP2040", "arduino-pico", True, "ino"),
        ("PIC32MX", "harmony", False, "c"),
        ("Something Else", "generic", False, "c"),
    ],
)
def test_resolve_target(mcu, framework, single, ext):
    t = resolve_target(mcu)
    assert (t.framework, t.single_file, t.extension) == (framework, single, ext)


def test_resolve_target_does_not_match_substrings_loosely():
    # old code matched "stm" in any string and "pic" inside "epic"
    assert resolve_target("Epic Board").framework == "generic"
    assert resolve_target("custom stm-like").framework == "generic"


def test_module_id_derived_from_name_and_system_id_accepted():
    spec = FirmwareSpec.model_validate({"system_id": "motor-ctl", "mcu": "STM32F4", "modules": [{"name": "UART1_MODBUS"}]})
    assert spec.project_name == "motor-ctl" and spec.target_mcu == "STM32F4"
    assert spec.modules[0].id == "uart1_modbus"


def test_all_bundled_examples_validate():
    import json

    root = Path(__file__).resolve().parent.parent
    files = sorted(root.glob("examples/*.json")) + sorted(root.glob("frontend/examples/*.json"))
    assert files
    for f in files:
        FirmwareSpec.model_validate(json.loads(f.read_text()))
