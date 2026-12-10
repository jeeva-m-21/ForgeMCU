"""The single validated input model shared by the API, the CLI and the pipeline."""
from __future__ import annotations

from typing import Any, Dict, List, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator

ID_PATTERN = r"^[a-z][a-z0-9_]{0,63}$"


class ModuleSpec(BaseModel):
    model_config = ConfigDict(extra="ignore")

    id: str = Field(..., pattern=ID_PATTERN, description="Module identifier: lowercase, digits, underscore")
    name: Optional[str] = None
    type: Optional[str] = Field(None, max_length=64, description="e.g. sensor, comm, actuator, logger")
    interface: Optional[str] = Field(None, max_length=64, description="e.g. I2C, SPI, UART, GPIO")
    description: Optional[str] = Field(None, max_length=2000)
    responsibility: Optional[str] = Field(None, max_length=2000)
    requirements: List[str] = Field(default_factory=list)
    parameters: Dict[str, Any] = Field(default_factory=dict)

    @property
    def display_name(self) -> str:
        return self.name or self.id


OptimizationGoal = Literal["speed", "size", "power", "balanced"]


class FirmwareSpec(BaseModel):
    model_config = ConfigDict(extra="ignore", populate_by_name=True)

    project_name: str = Field(..., min_length=1, max_length=120)
    description: str = Field("", max_length=5000)
    target_mcu: str = Field("generic", alias="target_platform", min_length=1, max_length=120)
    clock_speed_mhz: Optional[float] = Field(None, gt=0)
    modules: List[ModuleSpec] = Field(..., min_length=1, max_length=50)
    requirements: List[str] = Field(default_factory=list)
    constraints: Dict[str, Any] = Field(default_factory=dict)
    safety_critical: bool = False
    optimization_goal: OptimizationGoal = "balanced"

    @field_validator("modules")
    @classmethod
    def _unique_ids(cls, modules: List[ModuleSpec]) -> List[ModuleSpec]:
        ids = [m.id for m in modules]
        dupes = sorted({i for i in ids if ids.count(i) > 1})
        if dupes:
            raise ValueError(f"duplicate module ids: {', '.join(dupes)}")
        return modules

    @classmethod
    def model_validate(cls, obj: Any, **kw: Any) -> "FirmwareSpec":  # type: ignore[override]
        # Accept both spellings of the MCU field (`target_mcu` and legacy `target_platform`, plus `mcu`).
        if isinstance(obj, dict):
            obj = dict(obj)
            for legacy in ("target_mcu", "mcu"):
                if legacy in obj and "target_platform" not in obj:
                    obj["target_platform"] = obj.pop(legacy)
        return super().model_validate(obj, **kw)


class RunOptions(BaseModel):
    """Per-run knobs that are not part of the firmware specification itself."""

    architecture_only: bool = False
    include_tests: bool = True
    run_quality_checks: bool = True
