#!/usr/bin/env python3
"""题型路由器：只按**结构特征**分类，绝不按题名。

输出：cxd_pipeline | fpga_agent（默认）。
判别依据全部来自题面文本，可解释、可审计：
  * K-map 网格（Karnaugh / 行列 Gray 码）
  * 真值表（表头 + 全 0/1 行）
  * one-hot 状态转移边表（-->）
命中任一 → cxd_pipeline，其余 → fpga_agent。
"""
import re
import sys

KARNAUGH = re.compile(r"karnaugh|K-map|卡诺", re.I)
KMAP_GRID = re.compile(r"^\s*[01]{2}\s+\|\s*[01]\s*\|", re.M)
TRUTH_HEAD = re.compile(r"^\s*\w+\s*\|(\s*\w+\s*\|)+\s*$", re.M)
TRUTH_ROW = re.compile(r"^\s*[01]\s*\|(\s*[01]\s*\|)+\s*$", re.M)
WAVE_HEAD = re.compile(r"^\s*time\s+\w+(\s+\w+)+\s*$", re.M)
WAVE_ROW = re.compile(r"^\s*\d+ns\s+[01xX]\s", re.M)
EDGE = re.compile(r"^\s*\w+\s*\([^)]*\)\s*--.+?-->\s*\w+\s*$", re.M)


def classify(prompt: str) -> str:
    if KARNAUGH.search(prompt):
        return "cxd_pipeline"
    if len(KMAP_GRID.findall(prompt)) >= 2:
        return "cxd_pipeline"
    if TRUTH_HEAD.search(prompt) and len(TRUTH_ROW.findall(prompt)) >= 4:
        return "cxd_pipeline"
    if len(EDGE.findall(prompt)) >= 3:
        return "cxd_pipeline"
    # 波形表：表头 time + 若干 "<N>ns 0/1/x ..." 行。HVAC 的 circuit*.v 都是这种题面。
    if WAVE_HEAD.search(prompt) and len(WAVE_ROW.findall(prompt)) >= 4:
        return "cxd_pipeline"
    return "fpga_agent"


if __name__ == "__main__":
    try:
        text = open(sys.argv[1], encoding="utf-8", errors="replace").read()
    except Exception:
        print("fpga_agent")   # 读不到就回退，绝不冒险
        sys.exit(0)
    print(classify(text))
