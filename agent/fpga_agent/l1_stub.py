"""L1 兜底：模型没能给出完整模块时，用题面端口表生成一个空壳。

只在"本来就要交付空文件"（即 has_complete_top_module 失败）时启用，因此原结果
必然是 L0；空壳能过 xvlog 就是 L1（0.2 分），只有上行空间，没有降级风险。

刻意**不用** elab 失败作为触发条件：工具故障（授权、超时、磁盘）会让 elab 失败，
若据此替换设计，会把本来正确的实现降级成空壳。
"""
from __future__ import annotations

import subprocess
from pathlib import Path
import tempfile
import shutil
import os

from fpga_agent.rtl_checks import extract_port_contract


def build(prompt: str, top: str = "TopModule") -> str | None:
    try:
        ports = extract_port_contract(prompt)
    except Exception:
        return None
    if not ports:
        return None
    decls = []
    for port in ports:
        rng = ""
        if port.packed_range:
            rng = port.packed_range + " "
        elif getattr(port, "width", 1) and port.width > 1:
            rng = "[%d:0] " % (port.width - 1)
        decls.append("  %-6s %s%s" % (port.direction, rng, port.name))
    return "module %s (\n%s\n);\nendmodule\n" % (top, ",\n".join(decls))


def compiles(code: str, workdir, timeout: int = 120) -> bool:
    try:
        tmp = Path(tempfile.mkdtemp(prefix="l1stub-", dir=os.getenv("EDA_TMP", "/var/tmp")))
        cand = tmp / "stub.sv"
        cand.write_text(code, encoding="utf-8")
        cp = subprocess.run(["xvlog", "-sv", str(cand)], capture_output=True,
                            text=True, timeout=timeout, cwd=str(tmp))
        return cp.returncode == 0
    except Exception:
        return False
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def syntax_ok(code: str, workdir) -> tuple[bool, bool]:
    """xvlog 语法检查。返回 (通过与否, 是否真的检查过)。

    第二个返回值是给调用方的保险：Vivado 不可用或命令异常时返回 (False, False)，
    调用方据此保留候选而不是把它换成空壳——否则工具故障会把整批题降成 L1。
    """
    if not code.strip():
        return False, False
    # 交付目录只允许 solution.v 与 trace，语法检查必须写在临时目录里。
    tmp = Path(tempfile.mkdtemp(prefix="l1syntax-", dir=os.getenv("EDA_TMP", "/var/tmp")))
    try:
        cand = tmp / "candidate.sv"
        cand.write_text(code, encoding="utf-8")
        cp = subprocess.run(["xvlog", "-sv", str(cand)], capture_output=True,
                            text=True, timeout=180, cwd=str(tmp))
        return cp.returncode == 0, True
    except Exception:
        return False, False
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def elaborate_ok(code: str, workdir, top: str = "TopModule") -> tuple[bool, bool]:
    """xvlog 通过后再做一次 xelab 精化。返回 (通过与否, 是否真的检查过)。

    xvlog 对越界切片一类的写法连 warning 都不报（实测 float_multi 的
    Processing[63:32] 对 32 位端口），到 xelab 才失败。第二个返回值和
    syntax_ok 一样是保险：工具不可用时返回 (False, False)，调用方保留候选。
    """
    if not code or not code.strip():
        return False, False
    tmp = Path(tempfile.mkdtemp(prefix="l1elab-", dir=os.getenv("EDA_TMP", "/var/tmp")))
    try:
        (tmp / "dut.sv").write_text(code, encoding="utf-8")
        lint = subprocess.run(["xvlog", "-sv", "dut.sv"], cwd=str(tmp),
                              capture_output=True, text=True, timeout=180)
        if lint.returncode != 0:
            return False, True
        elab = subprocess.run(["xelab", "-s", "snap", top], cwd=str(tmp),
                              capture_output=True, text=True, timeout=180)
        if elab.returncode == 0:
            return True, True
        # 非零退出不一定是设计错。授权、库、快照缺失属于基础设施故障，
        # 这种情况返回"未确认"，让调用方保留候选而不是换成空壳。
        # 只认真正的授权/工具故障。曾把 "library work" 列在这里，而它出现在
        # 正常的 "Static elaboration ... in library work failed" 里，导致坏设计
        # 被判成环境问题而不拒绝。
        INFRA_HINTS = ("license", "Licensing", "feature", "Cannot checkout",
                       "Failed to checkout", "command not found")
        blob = (elab.stdout or "") + (elab.stderr or "")
        if any(h.lower() in blob.lower() for h in INFRA_HINTS):
            return False, False
        return False, True
    except Exception:
        return False, False
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
