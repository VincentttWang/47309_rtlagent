"""本地校验：用 Icarus Verilog 近似赛题的三级判定。

赛题正式判定用 Vivado（xvlog+xelab → xsim 逐拍比对 → synth_design），
本机没有 Vivado，故用 iverilog 做前两级的等价近似，用于开发期迭代：
  - 可编译：iverilog -g2012 分析 + 展开（对应 xvlog + xelab）
  - 仿真通过：vvp 跑官方测试台，解析 "Mismatches: X in Y samples"（对应 xsim 逐拍比对）
第三级 synth_design 本机无法执行，留空。

测试台结构（VerilogEval v2）：
  test.sv 中同时实例化 RefModule（来自 _ref.sv）与 TopModule（我们的产物），
  逐拍比对两者输出，最终打印 "Mismatches: X in Y samples"。
"""

from __future__ import annotations

import logging
import re
import shutil
import subprocess
import tempfile
from dataclasses import asdict, dataclass, field
from pathlib import Path

logger = logging.getLogger(__name__)

IVERILOG_BIN = shutil.which("iverilog") or "iverilog"
VVP_BIN = shutil.which("vvp") or "vvp"

_MISMATCH_RE = re.compile(r"Mismatches:\s*(\d+)\s+in\s+(\d+)\s+samples")


@dataclass
class VerifyResult:
    """单题校验结果。stage 表示通过到的最高级。

    stage 语义按后端：
      iverilog（开发期近似）：none < compile < sim < pass（pass= 逐拍比对 0 失配，
        不含综合——本机无 Vivado，synth 恒为 False）
      vivado（赛题正式判定）：none < compile < sim < synth < pass
        （pass= 逐拍比对 0 失配且 synth_design 通过，synth=True）
    """

    stage: str = "none"  # none | compile | sim | synth | pass
    compiled: bool = False
    simulated: bool = False
    synth: bool = False
    mismatches: int = -1
    samples: int = -1
    log: str = ""
    backend: str = "iverilog"

    @property
    def passed(self) -> bool:
        return self.stage == "pass"

    def as_dict(self) -> dict:
        return asdict(self)


def _run(cmd: list[str], cwd: Path, timeout: int) -> tuple[int, str]:
    try:
        proc = subprocess.run(
            cmd,
            cwd=str(cwd),
            capture_output=True,
            text=True,
            timeout=timeout,
            encoding="utf-8",
            errors="replace",
        )
    except subprocess.TimeoutExpired:
        return -1, f"TIMEOUT after {timeout}s: {' '.join(cmd)}"
    except FileNotFoundError as exc:
        return -1, f"找不到可执行文件：{exc}"
    out = (proc.stdout or "") + (proc.stderr or "")
    return proc.returncode, out


def verify(
    problem_test: Path,
    problem_ref: Path,
    dut: Path,
    *,
    backend: str = "iverilog",
    timeout: int = 120,
    vivado_bin_dir: str | None = None,
    synth_timeout: int = 900,
    prompt: str | None = None,
) -> VerifyResult:
    """编译并用官方测试台仿真，返回分级结果。

    backend:
      - "iverilog"（默认，开发期）：Icarus Verilog 快速近似，秒级
      - "vivado"（正式判定）：xvlog/xelab/xsim/synth_design 四级，分钟级
    prompt 非空时物化反例注入 testbench（首个失配时刻打印输入与期望/实际值）。
    """
    # 反例注入：改造 testbench 写入独立临时目录（不污染数据集目录），
    # 数据集目录保持只读——运行时不得触碰任何题面文件之外的内容
    injected_dir: Path | None = None
    if prompt:
        try:
            import tempfile

            from .counterexample import build_counterexample_tb

            tb = build_counterexample_tb(
                problem_test.read_text(encoding="utf-8", errors="replace"), prompt
            )
            if tb:
                injected_dir = Path(tempfile.mkdtemp(prefix="rtl_cx_"))
                injected_path = injected_dir / problem_test.name
                injected_path.write_text(tb, encoding="utf-8")
                problem_test = injected_path
        except Exception:  # 注入失败不影响校验本身
            injected_dir = None
    try:
        if backend == "vivado":
            # 延迟导入：vivado_verify 依赖本模块的 VerifyResult
            from .vivado_verify import verify_vivado

            return verify_vivado(
                problem_test, problem_ref, dut,
                bin_dir=vivado_bin_dir, timeout=timeout, synth_timeout=synth_timeout,
            )
        return _verify_iverilog(problem_test, problem_ref, dut, timeout=timeout)
    finally:
        if injected_dir is not None:
            shutil.rmtree(injected_dir, ignore_errors=True)


def _verify_iverilog(problem_test: Path, problem_ref: Path, dut: Path, *, timeout: int = 120) -> VerifyResult:
    """iverilog 后端：编译并用官方测试台仿真，返回分级结果。"""
    result = VerifyResult()

    if not dut.exists() or not dut.read_text(encoding="utf-8", errors="replace").strip():
        result.log = "产物为空"
        return result

    with tempfile.TemporaryDirectory(prefix="rtl_verify_") as tmp:
        workdir = Path(tmp)

        # ---------------- 第一级：可编译 ---------------- #
        sim_exe = workdir / "sim.vvp"
        code, log = _run(
            [
                IVERILOG_BIN,
                "-g2012",
                "-o",
                str(sim_exe),
                str(problem_test),
                str(problem_ref),
                str(dut),
            ],
            workdir,
            timeout,
        )
        result.log = log.strip()
        if code != 0 or not sim_exe.exists():
            result.stage = "none"
            result.compiled = False
            return result

        result.compiled = True
        result.stage = "compile"

        # ---------------- 第二级：仿真通过 ---------------- #
        code, log = _run([VVP_BIN, str(sim_exe)], workdir, timeout)
        result.log = (result.log + "\n" + log).strip()
        if code != 0:
            result.simulated = False
            return result

        if "TIMEOUT" in log:
            result.log += "\n[verify] 仿真超时，判定失败"
            return result

        match = _MISMATCH_RE.search(log)
        if not match:
            result.log += "\n[verify] 未解析到 Mismatches 行，无法判定"
            return result

        result.simulated = True
        result.mismatches = int(match.group(1))
        result.samples = int(match.group(2))
        result.stage = "pass" if result.mismatches == 0 else "sim"
        return result


def summarize(results: list[VerifyResult]) -> dict:
    total = len(results)
    compiled = sum(1 for r in results if r.compiled)
    simulated = sum(1 for r in results if r.simulated)
    passed = sum(1 for r in results if r.passed)
    return {
        "total": total,
        "compiled": compiled,
        "simulated": simulated,
        "passed": passed,
        "compile_rate": round(compiled / total, 4) if total else 0.0,
        "pass_rate": round(passed / total, 4) if total else 0.0,
    }


# 便于在 skill/check_scripts 中被单独调用
if __name__ == "__main__":
    import argparse

    ap = argparse.ArgumentParser(description="用 iverilog 校验单个 Verilog 产物")
    ap.add_argument("--test", required=True, type=Path)
    ap.add_argument("--ref", required=True, type=Path)
    ap.add_argument("--dut", required=True, type=Path)
    args = ap.parse_args()
    r = verify(args.test, args.ref, args.dut)
    print(r.stage, r.mismatches, r.samples)
    print(r.log[:3000])
