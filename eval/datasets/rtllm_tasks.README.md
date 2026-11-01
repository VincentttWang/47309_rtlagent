# RTLLM 50 题集（145 同构版）

上游 `github.com/hkust-zhiyao/RTLLM` v2.1 的 50 题，转换成本仓库 `tasks_veval` 同一套目录结构，
以便用 `scripts/bench.py` + `run.sh`（正式入口）评测，而不是另走一条脚本。

## 为什么要改名

RTLLM 的测试台实例化的是题目专名，例如：

```
accu  uut ( ... );        // tb.sv 期望模块名 accu
module verified_accu ...  // 参考实现
```

而 `run.sh → official_entry` 固定产出 `module TopModule`。两者不匹配时编译必然失败，
与模型能力无关。转换脚本对 `tb.sv` 与 `ref.sv` 做**整词替换**（`\b<design_name>\b` → `TopModule`），
50 题全部匹配成功；替换只发生在测试台与参考实现内部，不改变题面 `prompt.txt`。

## 目录

```
tasks_rtllm/
  ProbR01_accu/{prompt.txt, tb.sv, ref.sv, reference/solution.sv, top.txt, task.json}
  ...
  ProbR50_...
```

`task.json` 里 `note` 字段记录了本条被替换的专名，便于追溯。

## 复现

```bash
python3 make_rtllm_tasks.py          # 从 rtllm_v2.1.tar.gz 解压后的 JSON 生成 50 个目录
python3 scripts/bench.py --mode agent --all --grade --workers 2 \
  --tasks-dir /workspace/FPGA_SocChina_2026/tasks_rtllm --output-dir <out>
```

## 声明

改名仅用于**统一评测口径**（让 RTLLM 与 VerilogEval 走同一条 `official_entry` 链路，从而带上
L1 兜底等全部内部机制）。它不改变题面，也不降低判级标准；若不改名，RTLLM 的 L0 会因模块名
不匹配而虚高，与模型能力无关。
