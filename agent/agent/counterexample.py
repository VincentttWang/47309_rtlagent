"""首个失配反例注入（移植自队友实现 YH_Wang 的思路）。

VerilogEval v2 的 test.sv 在首个失配时刻执行
`if (stats1.errors == 0) stats1.errortime = $time;`。本模块在该位置注入一条
$display，把当时的公共输入与 期望/实际 输出打印出来（FIRST_MISMATCH 行），
修复轮把它喂给模型——"X/Y 个采样点不匹配"的汇总数字换成具体反例，
差几点的题一轮就能修准。

testbench 的信号命名是 VerilogEval 固定约定：<out>_ref / <out>_dut；
任一必需信号缺失时返回 None（不注入，按原 testbench 跑）。
"""

from __future__ import annotations

import re


def build_counterexample_tb(testbench_source: str, prompt: str) -> str | None:
    """返回注入反例显示后的 testbench 文本；无法注入返回 None。"""
    from .rtl_checks import extract_port_contract

    ports = extract_port_contract(prompt)
    inputs = [p.name for p in ports if p.direction == "input"]
    outputs = [p.name for p in ports if p.direction == "output"]
    if not inputs or not outputs:
        return None

    required = [*inputs]
    for out in outputs:
        required.extend((f"{out}_ref", f"{out}_dut"))
    if any(
        not re.search(rf"\b{re.escape(sig)}\b", testbench_source)
        for sig in required
    ):
        return None

    marker = re.search(
        r"(?m)^(?P<indent>\s*)if\s*\(\s*stats1\.errors\s*==\s*0\s*\)"
        r"\s*stats1\.errortime\s*=\s*\$time\s*;",
        testbench_source,
    )
    if not marker:
        return None

    fmt = " | ".join(
        [*(f"input {n}=%h" for n in inputs),
         *(f"expected {n}=%h" for n in outputs),
         *(f"actual {n}=%h" for n in outputs)]
    )
    args = ", ".join(
        [*inputs, *(f"{n}_ref" for n in outputs), *(f"{n}_dut" for n in outputs)]
    )
    indent = marker.group("indent")
    injected = "\n".join(
        [
            indent + "if (stats1.errors == 0) begin",
            indent + '  $display("FIRST_MISMATCH: ' + fmt + '", ' + args + ");",
            indent + "end",
        ]
    )
    return (
        testbench_source[: marker.start()]
        + injected
        + "\n"
        + testbench_source[marker.start():]
    )
