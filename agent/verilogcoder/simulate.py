"""Stage 4: run the candidate and its testbench in Vivado xsim.

Everything the repair stage knows comes from here: a pass marker, or a
``MISMATCH`` line with the signal, the expected value, the actual value and the
time. No regex on error prose beyond that contract.
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

MISMATCH = re.compile(
    r"MISMATCH\s+t=(?P<time>\S+)\s+signal=(?P<signal>[\w.\[\]]+)\s+"
    r"expected=(?P<expected>\S+)\s+actual=(?P<actual>\S+)", re.I)
PASSED = re.compile(r"TEST\s+PASSED", re.I)
DUMP_BLOCK = ('  initial begin\n    $dumpfile("wave.vcd");\n'
              '    $dumpvars(0, tb);\n  end\n')
_HEADER = re.compile(r"(module\s+tb\b[^;]*;)", re.I)


@dataclass
class SimResult:
    kind: str = "unknown"          # passed | mismatch | compile_error | sim_error | timeout
    log: str = ""
    mismatches: list[dict] = field(default_factory=list)
    vcd: str = ""

    @property
    def ok(self) -> bool:
        return self.kind == "passed"


def with_dump(testbench: str) -> str:
    """Add a VCD dump to the testbench, unless it already writes one.

    The waveform table is the whole point of the repair stage, and xsim only
    writes a VCD when the design asks for it.
    """
    if "$dumpvars" in testbench:
        return testbench
    match = _HEADER.search(testbench)
    if not match:
        return testbench
    end = match.end()
    return testbench[:end] + "\n" + DUMP_BLOCK + testbench[end:]


def _tool(name: str) -> str | None:
    root = os.environ.get("XILINX_VIVADO")
    if root:
        candidate = Path(root) / "bin" / name
        if candidate.is_file():
            return str(candidate)
    return shutil.which(name)


def _run(command: list[str], cwd: Path, timeout: float) -> tuple[int, str]:
    try:
        finished = subprocess.run(command, cwd=str(cwd), timeout=timeout,
                                  stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                  text=True, errors="replace")
    except subprocess.TimeoutExpired as error:
        output = error.stdout or ""
        if isinstance(output, bytes):
            output = output.decode("utf-8", "replace")
        return 124, output + f"\n[timeout after {timeout:.0f}s]"
    except OSError as error:
        return 127, f"[tool error] {error}"
    return finished.returncode, finished.stdout or ""


def run(module: str, testbench: str, workdir: Path, *, top: str = "TopModule",
        timeout: float = 180.0) -> SimResult:
    """Compile, elaborate and simulate. Returns the first failing stage."""
    workdir.mkdir(parents=True, exist_ok=True)
    design = workdir / "candidate.sv"
    bench = workdir / "tb.sv"
    design.write_text(module, encoding="utf-8")
    bench.write_text(with_dump(testbench), encoding="utf-8")
    xvlog, xelab, xsim = _tool("xvlog"), _tool("xelab"), _tool("xsim")
    if not (xvlog and xelab and xsim):
        return SimResult(kind="sim_error", log="[tool error] Vivado xvlog/xelab/xsim not found")

    code, log = _run([xvlog, "-sv", "--nolog", str(design.name), str(bench.name)],
                     workdir, min(timeout, 120.0))
    if code != 0:
        return SimResult(kind="compile_error", log=log[-4000:])

    code, elaborate = _run([xelab, "--timescale", "1ps/1ps", "--debug", "typical",
                            "tb", "-s", "sim"], workdir, min(timeout, 120.0))
    log += elaborate
    if code != 0:
        return SimResult(kind="compile_error", log=log[-4000:])

    code, simulate = _run([xsim, "sim", "--runall", "--nolog"], workdir, timeout)
    log += simulate
    vcd = workdir / "wave.vcd"
    if code != 0:
        return SimResult(kind="timeout" if code == 124 else "sim_error",
                         log=log[-4000:], vcd=str(vcd) if vcd.is_file() else "")
    if PASSED.search(simulate):
        return SimResult(kind="passed", log=log[-4000:], vcd=str(vcd) if vcd.is_file() else "")
    mismatches = [match.groupdict() for match in MISMATCH.finditer(simulate)]
    if mismatches:
        return SimResult(kind="mismatch", log=log[-4000:], mismatches=mismatches,
                         vcd=str(vcd) if vcd.is_file() else "")
    return SimResult(kind="sim_error", log=log[-4000:], vcd=str(vcd) if vcd.is_file() else "")
