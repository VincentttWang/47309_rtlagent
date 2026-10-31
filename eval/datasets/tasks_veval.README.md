# VerilogEval v2 145 题集

`agent/` 自测与报告 §6 用的 145 题，来自 VerilogEval v2 的 `dataset_spec-to-rtl`
（HDLBits 子集）。目录名 `ProbNNN_<name>`，共 145 个题 + 元数据。

```bash
mkdir -p /workspace/FPGA_SocChina_2026
tar xzf tasks_veval.tar.gz -C /workspace/FPGA_SocChina_2026
python3 scripts/bench.py --mode agent --all --grade --workers 2 \
  --tasks-dir /workspace/FPGA_SocChina_2026/tasks_veval --output-dir <out>
```

## 通用字段

每题一个目录，含 `prompt.txt`（题面）、`tb.sv`（测试台）、`ref.sv`（参考实现）、
`reference/`（参考解）、`task.json`（元数据）、`top.txt`（顶层模块名）。
