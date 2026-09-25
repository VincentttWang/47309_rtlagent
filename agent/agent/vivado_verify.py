"""Vivado 后端：赛题正式判定的四级校验（移植自队友实现 YH_Wang，见 PROVENANCE）。

判定口径（赛题三级递进）：
  1. 可编译   —— xvlog --sv（分析）+ xelab（细化），对应赛题第一级
  2. 逐拍比对 —— xsim 跑官方测试台，解析 "Mismatches: X in Y samples"
  3. 综合     —— synth_design -top TopModule -part xczu3eg-sbva484-1-e，5 ns 时钟

与 iverilog 后端的 stage 语义对齐：
  none < compile < sim < synth < pass；本后端 pass 要求综合通过。

本机没有 Vivado 时工具检测失败，返回 stage=none 与说明性 log，
调用方（cli/runner）自行决定是否回落 iverilog。
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

from .verify import VerifyResult

PART = "xczu3eg-sbva484-1-e"
CLOCK_PERIOD_NS = 5.0
DEFAULT_TB_TOP = "tb"
DESIGN_TOP = "TopModule"

_MISMATCH_RE = re.compile(r"Mismatches:\s*(\d+)\s+in\s+(\d+)\s+samples")
_SIM_FAIL_PATTERNS = (r"\$fatal", r"(?m)^MISMATCH(?:\s|$)", r"(?m)^TEST_FAIL(?:\s|$)")
_TIMESCALE_RE = re.compile(
    r"`timescale\s+(\d+)\s*(s|ms|us|ns|ps|fs)\s*/\s*(\d+)\s*(s|ms|us|ns|ps|fs)",
    re.IGNORECASE,
)
# VerilogEval 测试台中的波形 dump 块包含 forward reference (tb_mismatch)，iverilog 容忍但 xvlog 会报错
_DUMP_BLOCK = re.compile(
    r"\n[ \t]*initial[ \t]+begin[ \t]*\n"
    r"[ \t]*\$dumpfile\([^\n]*\n"
    r"[ \t]*\$dumpvars\([^\n]*\n"
    r"[ \t]*end[ \t]*\n"
)


def _tools(bin_dir: str | None) -> dict[str, str] | None:
    """定位 xvlog / xelab / xsim / vivado。找不到返回 None。"""
    names = ("xvlog", "xelab", "xsim", "vivado")
    tools: dict[str, str] = {}
    for name in names:
        found = None
        if bin_dir:
            cand = Path(bin_dir) / f"{name}.bat"
            if cand.exists():
                found = str(cand)
        if not found:
            found = shutil.which(name)
        if not found:
            return None
        tools[name] = found
    return tools


def _run(cmd: list[str], cwd: Path, timeout: int) -> tuple[int, str, bool]:
    try:
        proc = subprocess.run(
            cmd, cwd=str(cwd), capture_output=True, text=True,
            stdin=subprocess.DEVNULL,
            timeout=timeout, encoding="utf-8", errors="replace",
        )
    except subprocess.TimeoutExpired:
        return -1, f"TIMEOUT after {timeout}s: {' '.join(cmd)}", True
    except FileNotFoundError as exc:
        return -1, f"找不到可执行文件：{exc}", False
    out = (proc.stdout or "") + (proc.stderr or "")
    return proc.returncode, out, False


def _tb_timescale(test_path: Path) -> str:
    try:
        m = _TIMESCALE_RE.search(test_path.read_text(encoding="utf-8", errors="replace"))
    except OSError:
        m = None
    if m:
        return f"1ns/1ps"
    return "1ns/1ps"


def _write_synth_tcl(run_dir: Path, dut: Path, clock_hint: str | None) -> Path:
    """综合 TCL：synth_design + 5 ns 时钟约束 + 利用率/时序报告。"""
    lines = [
        f"create_project -in_memory -part {PART}",
        f"read_verilog -sv {{{dut.resolve().as_posix()}}}",
    ]
    if clock_hint:
        xdc = run_dir / "constraints.xdc"
        xdc.write_text(
            f"create_clock -name {clock_hint} -period {CLOCK_PERIOD_NS:.3f} "
            f"[get_ports {clock_hint}]\n",
            encoding="utf-8",
        )
        lines.append(f"read_xdc {{{xdc.resolve().as_posix()}}}")
    lines += [
        "if {[catch {",
        f"    synth_design -top {DESIGN_TOP} -mode out_of_context -part {PART}",
        "} synthesis_error]} {",
        '    puts "SYNTHESIS_FAILED"',
        "    puts $synthesis_error",
        "    exit 1",
        "}",
        'puts "SYNTHESIS_PASS"',
        "exit 0",
    ]
    tcl = run_dir / "synthesize.tcl"
    tcl.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return tcl


def _detect_clock(dut: Path) -> str | None:
    """从 DUT 源码里探测时钟端口名（赛题时序题几乎都是 clk）。"""
    try:
        src = dut.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    for cand in ("clk", "clock", "i_clk", "aclk"):
        if re.search(rf"\b{re.escape(cand)}\b", src, flags=re.IGNORECASE):
            return cand
    return None


def verify_vivado(
    problem_test: Path,
    problem_ref: Path,
    dut: Path,
    *,
    bin_dir: str | None = None,
    timeout: int = 600,
    synth_timeout: int = 900,
) -> VerifyResult:
    """Vivado 四级判定。本机无 Vivado 时返回带说明的 stage=none。"""
    result = VerifyResult(backend="vivado")

    tools = _tools(bin_dir or os.environ.get("VIVADO_BIN_DIR"))
    if tools is None:
        result.log = (
            "未检测到 Vivado 工具链（xvlog/xelab/xsim/vivado）。"
            "设置 VIVADO_BIN_DIR 指向 Vivado 2026.1 的 bin 目录，"
            "或改用 --verify-backend iverilog 做开发期近似判定。"
        )
        return result

    if not dut.exists() or not dut.read_text(encoding="utf-8", errors="replace").strip():
        result.log = "产物为空"
        return result

    with tempfile.TemporaryDirectory(prefix="vivado_verify_") as tmp:
        work = Path(tmp)
        # 官方测试台含 forward reference ($dumpvars 引用了后声明的 tb_mismatch)，
        # iverilog 容忍但 Vivado xvlog 会报错退出。此处运行时自动剔除 waveform dump 块。
        clean_tb = _DUMP_BLOCK.sub("\n", problem_test.read_text(encoding="utf-8", errors="replace"))
        clean_tb_path = work / problem_test.name
        clean_tb_path.write_text(clean_tb, encoding="utf-8")

        # ---------- 第一级：xvlog 分析 + xelab 细化 → compile ---------- #
        code, log, _ = _run(
            [tools["xvlog"], "--sv", str(dut), str(problem_ref), str(clean_tb_path)],
            work, timeout,
        )
        result.log = log.strip()
        if code != 0:
            return result
        result.compiled = True

        timescale = _tb_timescale(problem_test)
        code, log, _ = _run(
            [tools["xelab"], DEFAULT_TB_TOP, "-s", "agent_snapshot",
             "--debug", "typical", "--timescale", timescale],
            work, timeout,
        )
        result.log = (result.log + "\n" + log).strip()
        if code != 0:
            return result
        result.stage = "compile"

        # ---------- 第二级：xsim 逐拍比对 → sim / pass 候选 ---------- #
        code, log, timed_out = _run(
            [tools["xsim"], "agent_snapshot", "--runall"], work, timeout,
        )
        result.log = (result.log + "\n" + log).strip()
        if code != 0 or timed_out:
            return result
        if any(re.search(p, log, flags=re.IGNORECASE) for p in _SIM_FAIL_PATTERNS):
            result.simulated = True
            result.stage = "sim"
            return result
        match = _MISMATCH_RE.search(log)
        if not match:
            result.log += "\n[vivado] 未解析到 Mismatches 行，无法判定"
            result.simulated = True
            result.stage = "sim"
            return result
        result.simulated = True
        result.mismatches = int(match.group(1))
        result.samples = int(match.group(2))
        if result.mismatches != 0:
            result.stage = "sim"
            return result

        # ---------- 第三级：synth_design → synth / pass ---------- #
        clock = _detect_clock(dut)
        tcl = _write_synth_tcl(work, dut, clock)
        code, log, _ = _run(
            [tools["vivado"], "-mode", "batch", "-nolog", "-nojournal",
             "-source", str(tcl)],
            work, synth_timeout,
        )
        result.log = (result.log + "\n" + log).strip()
        if code == 0 and "SYNTHESIS_PASS" in log:
            result.synth = True
            result.stage = "pass"
        else:
            result.stage = "synth"
        return result
