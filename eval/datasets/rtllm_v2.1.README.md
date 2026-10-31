# RTLLM v2.1 50 题集

上游 `github.com/hkust-zhiyao/RTLLM`（v2.1）的 50 题打包为单个 JSON。字段与跑批一致：
`design_name / design_id / design_prompt / makefile / testbench / verified / ambiguity_fixed`。

`eval/run_rtllm_v3_full_50.py` 读取
`/workspace/datasets/rtllm/RTL-BenchMT-<hash>/datasets/rtllm_v2.1.json`：

```bash
mkdir -p /workspace/datasets/rtllm
tar xzf rtllm_v2.1.tar.gz -C /workspace/datasets/rtllm
RTLLM_OUTPUT_DIR=<out> python3 eval/run_rtllm_v3_full_50.py
```

题序校验：索引 0 = `accu`，43 = `ROM`，与历史跑批日志一致。
