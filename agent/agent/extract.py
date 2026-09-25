"""从大模型回复中提取并规整代码文本。

提取采用三级回退：
  1) ```verilog / systemverilog / sv / v 标记的代码块
  2) 任意无语言标记的代码块
  3) 从 module 到最后一个 endmodule 的裸文本

规整：
  - 丢弃仅由反引号/波浪号组成的残留行（模型常把结束围栏写坏）
  - 顶层模块名强制对齐为 TopModule（赛题测试台固定实例化该名）
"""

from __future__ import annotations

import logging
import re

logger = logging.getLogger(__name__)

_FENCED = re.compile(
    r"```[ \t]*(?:verilog|systemverilog|sv|v|verilog\.sv)?[ \t]*\r?\n(.*?)```",
    re.DOTALL | re.IGNORECASE,
)
_MODULE_SPAN = re.compile(r"\bmodule\b.*\bendmodule\b", re.DOTALL)
_MODULE_DECL = re.compile(r"(\bmodule\s+)([A-Za-z_]\w*)")
_FENCE_ONLY = re.compile(r"^[`~]+\s*$")

DEFAULT_TOP = "TopModule"


def _strip_fence_noise(code: str) -> str:
    """去掉残留的代码围栏行与尾部游离反引号。"""
    lines = [ln for ln in code.splitlines() if not _FENCE_ONLY.match(ln.strip())]
    cleaned = "\n".join(lines).strip()
    cleaned = re.sub(r"[`~]+\s*$", "", cleaned).rstrip()
    return cleaned


def extract_code(text: str) -> str:
    """返回提取到的代码；失败时返回空串。"""
    if not text:
        return ""

    match = _FENCED.search(text)
    if match:
        return _strip_fence_noise(match.group(1))

    match = _MODULE_SPAN.search(text)
    if match:
        return _strip_fence_noise(match.group(0))

    logger.warning("未能从模型输出中提取到代码块")
    return ""


def module_name_of(code: str) -> str:
    """从代码中解析顶层模块名。"""
    match = _MODULE_DECL.search(code)
    return match.group(2) if match else ""


def ensure_module_name(code: str, expected: str = DEFAULT_TOP) -> tuple[str, str]:
    """把顶层模块名强制改为 expected，返回 (新代码, 原名)。

    赛题测试台固定实例化 TopModule，模型偶尔自作主张改名，
    这里是确定性的后置修正，不需要消耗一次模型调用。
    """
    match = _MODULE_DECL.search(code)
    if not match:
        return code, ""
    original = match.group(2)
    if original == expected:
        return code, original
    code = code[: match.start(2)] + expected + code[match.end(2) :]
    logger.info("顶层模块名 %s 已修正为 %s", original, expected)
    return code, original


def looks_synthesizable(code: str) -> bool:
    """粗筛不可综合结构，仅作本地提示，不作为判定依据（正式判定以 Vivado 为准）。"""
    if not code:
        return False
    banned = [
        r"^\s*initial\b",
        r"#\s*\d",
        r"\$display",
        r"\$monitor",
        r"\bfork\b",
    ]
    return not any(re.search(p, code, re.MULTILINE) for p in banned)
