"""题目理解模块（独立轮子，暂不接入 pipeline）。

输入只有 `_prompt.txt`，输出结构化理解产物。
不生成 RTL、不调 Vivado、不做修复、不做采样。

对外（模型）用 DSL 文本，对内（审计/落盘）用 dataclass/JSON。
本包内任何文件都不得读取 `_ref.sv` 或 `_test.sv`；
golden 反推工具放在 `agent/tools/`，与运行时物理隔离。
"""
