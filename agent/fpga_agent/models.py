from __future__ import annotations

from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Literal


StageStatus = Literal["not_run", "passed", "failed", "timeout", "tool_missing"]


@dataclass
class StageResult:
    name: str
    status: StageStatus = "not_run"
    return_code: int | None = None
    elapsed_seconds: float = 0.0
    command: list[str] = field(default_factory=list)
    log_file: str | None = None
    diagnostics: list[str] = field(default_factory=list)

    @property
    def passed(self) -> bool:
        return self.status == "passed"


@dataclass
class VerificationResult:
    task_id: str
    rtl_file: str
    testbench_file: str
    support_files: list[str]
    design_top: str
    testbench_top: str
    part: str
    clock_name: str | None
    clock_period_ns: float
    simulation_timescale: str | None
    stages: dict[str, StageResult] = field(default_factory=dict)
    highest_stage: str = "input"
    passed: bool = False
    stop_reason: str = "not_started"
    wall_time_seconds: float = 0.0
    toolchain: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        data = asdict(self)
        data["stages"] = {name: asdict(stage) for name, stage in self.stages.items()}
        return data


@dataclass(frozen=True)
class VivadoTools:
    vivado: Path
    xvlog: Path
    xelab: Path
    xsim: Path
