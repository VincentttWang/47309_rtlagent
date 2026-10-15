from __future__ import annotations

import json
import hashlib
import re
from dataclasses import asdict, dataclass
from pathlib import Path
from fpga_agent.testbench_timing import accommodate_literal_watchdog

TASK_ID_PATTERN = re.compile(r"^Prob\d{3}_[A-Za-z0-9_]+$")


@dataclass(frozen=True)
class PublicRTLTask:
    """The complete task view that may be sent to a model."""

    task_id: str
    prompt: str
    design_top: str = "TopModule"
    source: str = "verilog-eval-v2/spec-to-rtl"

    def to_dict(self) -> dict[str, str]:
        return asdict(self)

    def write_json(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            json.dumps(self.to_dict(), ensure_ascii=False, indent=2),
            encoding="utf-8",
        )


@dataclass(frozen=True)
class EvaluationBundle:
    """Private evaluator assets. Never serialize this object into model input."""

    public: PublicRTLTask
    reference_rtl: Path
    testbench: Path
    testbench_top: str = "tb"

    def materialize_reference_candidate(self, destination: Path) -> Path:
        """Create a known-correct TopModule for validating the harness itself."""

        reference = self.reference_rtl.read_text(encoding="utf-8")
        candidate, replacements = re.subn(
            r"\bmodule\s+RefModule\b",
            "module TopModule",
            reference,
            count=1,
        )
        if replacements != 1:
            raise ValueError(
                f"{self.reference_rtl} must declare exactly one RefModule entry point"
            )
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_text(candidate, encoding="utf-8")
        return destination

    def materialize_vivado_testbench(self, destination: Path) -> Path:
        """Adapt evaluator-only waveform calls for final Vivado scoring.

        Functional stimulus, reference logic, comparisons, and pass/fail counters
        remain unchanged.  No new counterexample or expected-value output is
        injected: this artifact is a terminal scorer, never agent feedback.
        """

        original_bytes = self.testbench.read_bytes()
        original = original_bytes.decode("utf-8")
        kept_lines: list[str] = []
        removed_lines: list[str] = []
        for line in original.splitlines(keepends=True):
            if re.search(r"\$(?:dumpfile|dumpvars)\s*\(", line):
                removed_lines.append(line.rstrip("\r\n"))
            else:
                kept_lines.append(line)
        if not removed_lines:
            raise ValueError(f"No waveform-only statements found in {self.testbench}")

        compatible = "".join(kept_lines)
        transformations = ["removed waveform-only $dumpfile/$dumpvars statements"]
        compatible, timing = accommodate_literal_watchdog(compatible)
        if timing["status"] == "extended":
            transformations.append("extended provably premature literal simulation watchdog")
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_text(compatible, encoding="utf-8")
        compatible_bytes = destination.read_bytes()
        manifest = {
            "source_testbench": str(self.testbench),
            "source_sha256": hashlib.sha256(original_bytes).hexdigest(),
            "vivado_testbench": str(destination.resolve()),
            "vivado_sha256": hashlib.sha256(compatible_bytes).hexdigest(),
            "transformations": transformations,
            "removed_lines": removed_lines,
            "watchdog_timing": timing,
        }
        (destination.parent / "testbench_compatibility.json").write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        return destination


class VerilogEvalDataset:
    def __init__(self, dataset_dir: Path) -> None:
        self.dataset_dir = dataset_dir.resolve()
        if not self.dataset_dir.is_dir():
            raise FileNotFoundError(f"VerilogEval dataset directory not found: {dataset_dir}")

    def task_ids(self) -> list[str]:
        index = self.dataset_dir / "problems.txt"
        if index.is_file():
            task_ids = [line.strip() for line in index.read_text().splitlines()]
            return [task_id for task_id in task_ids if task_id]
        return sorted(
            path.name.removesuffix("_prompt.txt")
            for path in self.dataset_dir.glob("Prob*_prompt.txt")
        )

    def load(self, task_id: str) -> EvaluationBundle:
        if not TASK_ID_PATTERN.fullmatch(task_id):
            raise ValueError(f"Invalid VerilogEval task id: {task_id!r}")
        prompt_path = self.dataset_dir / f"{task_id}_prompt.txt"
        reference_path = self.dataset_dir / f"{task_id}_ref.sv"
        testbench_path = self.dataset_dir / f"{task_id}_test.sv"
        missing = [
            str(path)
            for path in (prompt_path, reference_path, testbench_path)
            if not path.is_file()
        ]
        if missing:
            raise FileNotFoundError("Missing VerilogEval task files: " + ", ".join(missing))
        return EvaluationBundle(
            public=PublicRTLTask(
                task_id=task_id,
                prompt=prompt_path.read_text(encoding="utf-8").strip(),
            ),
            reference_rtl=reference_path,
            testbench=testbench_path,
        )
