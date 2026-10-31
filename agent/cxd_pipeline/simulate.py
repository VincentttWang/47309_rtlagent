from __future__ import annotations

import json
import os
import time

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
# xvlog prints the offending file and line in brackets at the end of the message.
_ERROR_SITE = re.compile(r"\[\s*([^\]\s]+\.(?:sv|svh|v|vh)):(\d+)\s*\]")


@dataclass
class SimResult:
    kind: str = "unknown"          # passed | mismatch | compile_error | sim_error | timeout
    log: str = ""
    mismatches: list[dict] = field(default_factory=list)
    vcd: str = ""
    log_path: str = ""
    # Which file the compiler complained about: "testbench", "design" or "".
    # Without this the repair stage edits the design for a broken testbench.
    blame: str = ""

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
    started = time.monotonic()
    rc, output = _run_inner(command, cwd, timeout)
    _emit_tool_trace(command, rc, output, time.monotonic() - started)
    return rc, output


def _run_inner(command: list[str], cwd: Path, timeout: float) -> tuple[int, str]:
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


def blame(log: str) -> str:
    """Say which file the compiler faulted.

    A testbench that does not compile says nothing about the design, so the
    caller must regenerate the testbench instead of rewriting correct RTL. Any
    complaint about the design wins: a design error can cascade into the bench,
    never the other way round.
    """
    files = {match.group(1).rsplit("/", 1)[-1].lower() for match in _ERROR_SITE.finditer(log or "")}
    if not files:
        return ""
    if any(name in {"candidate.sv", "design.sv", "dut.sv"} for name in files):
        return "design"
    if any(name.startswith("tb") or "testbench" in name for name in files):
        return "testbench"
    return "design"


def elaborate(module: str, top: str, workdir: Path, *,
              timeout: float = 120.0) -> tuple[bool | None, str]:
    """Compile and elaborate the design alone, with no testbench.

    The grader scores L1 for exactly this: xvlog accepts the file and xelab
    describes the top. Checking it here is what lets the caller refuse to
    deliver something that can only score zero.

    ``None`` means Vivado is not installed: an unverifiable module is left
    alone, never swapped for a stub on a guess.
    """
    workdir.mkdir(parents=True, exist_ok=True)
    design = workdir / "candidate.sv"
    design.write_text(module, encoding="utf-8")
    log_file = workdir / "elaborate.log"
    xvlog, xelab = _tool("xvlog"), _tool("xelab")
    if not (xvlog and xelab):
        log_file.write_text("[tool error] Vivado xvlog/xelab not found", encoding="utf-8")
        return None, "[tool error] Vivado xvlog/xelab not found"

    code, log = _run([xvlog, "-sv", "--nolog", design.name], workdir, min(timeout, 120.0))
    if code != 0:
        log_file.write_text(log, encoding="utf-8")
        return False, log[-4000:]
    code, more = _run([xelab, "--timescale", "1ps/1ps", top, "-s", "final"],
                      workdir, min(timeout, 120.0))
    log += more
    log_file.write_text(log, encoding="utf-8")
    return code == 0, log[-4000:]


def run(module: str, testbench: str, workdir: Path, *, top: str = "TopModule",
        timeout: float = 180.0) -> SimResult:
    """Compile, elaborate and simulate. Returns the first failing stage.

    The full transcript is written to ``workdir/sim.log``: when a task goes
    wrong the log is the only way to tell a broken testbench from a broken
    design, and a trace line saying ``compile_error`` cannot be debugged.
    """
    workdir.mkdir(parents=True, exist_ok=True)
    design = workdir / "candidate.sv"
    bench = workdir / "tb.sv"
    design.write_text(module, encoding="utf-8")
    bench.write_text(with_dump(testbench), encoding="utf-8")
    log_file = workdir / "sim.log"
    xvlog, xelab, xsim = _tool("xvlog"), _tool("xelab"), _tool("xsim")
    if not (xvlog and xelab and xsim):
        log_file.write_text("[tool error] Vivado xvlog/xelab/xsim not found", encoding="utf-8")
        return SimResult(kind="sim_error", log="[tool error] Vivado xvlog/xelab/xsim not found",
                         log_path=str(log_file))

    code, log = _run([xvlog, "-sv", "--nolog", str(design.name), str(bench.name)],
                     workdir, min(timeout, 120.0))
    if code != 0:
        log_file.write_text(log, encoding="utf-8")
        return SimResult(kind="compile_error", log=log[-4000:], log_path=str(log_file),
                         blame=blame(log))

    code, elaborate = _run([xelab, "--timescale", "1ps/1ps", "--debug", "typical",
                            "tb", "-s", "sim"], workdir, min(timeout, 120.0))
    log += elaborate
    if code != 0:
        log_file.write_text(log, encoding="utf-8")
        return SimResult(kind="compile_error", log=log[-4000:], log_path=str(log_file),
                         blame=blame(log))

    code, simulate = _run([xsim, "sim", "--runall", "--nolog"], workdir, timeout)
    log += simulate
    log_file.write_text(log, encoding="utf-8")
    vcd = workdir / "wave.vcd"
    vcd_path = str(vcd) if vcd.is_file() else ""
    if code != 0:
        return SimResult(kind="timeout" if code == 124 else "sim_error",
                         log=log[-4000:], vcd=vcd_path, log_path=str(log_file))
    if PASSED.search(simulate):
        return SimResult(kind="passed", log=log[-4000:], vcd=vcd_path, log_path=str(log_file))
    mismatches = [match.groupdict() for match in MISMATCH.finditer(simulate)]
    if mismatches:
        return SimResult(kind="mismatch", log=log[-4000:], mismatches=mismatches,
                         vcd=vcd_path, log_path=str(log_file))
    return SimResult(kind="sim_error", log=log[-4000:], vcd=vcd_path, log_path=str(log_file))


def _emit_tool_trace(command: list[str], rc: int, output: str, seconds: float) -> None:
    """One JSONL line per external tool call, as the contract asks.

    The trace path comes from the entry point through the environment so this
    module does not need a new parameter on three return paths.
    """
    path = os.getenv("VC_TRACE_PATH")
    if not path:
        return
    try:
        with open(path, "a", encoding="utf-8") as handle:
            handle.write(json.dumps({
                "ts": time.time(),
                "tool": Path(str(command[0])).stem,
                "rc": rc,
                "seconds": round(seconds, 3),
                "excerpt": (output or "")[-600:],
            }, ensure_ascii=False) + "\n")
    except Exception:
        pass
