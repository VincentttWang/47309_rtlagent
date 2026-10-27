# 部署与运行手册

## 0. 前置条件

| 项 | 要求 | 检查命令 |
|---|---|---|
| GPU | AMD Radeon PRO W7900 / R9700，32 GB | `cat /sys/class/drm/renderD135/device/mem_info_vram_used` |
| 推理栈 | `/opt/llamacpp/llama-server`（ROCm gfx110x，commit f114f91） | `/opt/llamacpp/llama-server --version` |
| EDA | Vivado 2026.1，`/tools/Xilinx/2026.1/Vivado/bin` | `which vivado` |
| 模型 | `/workspace/model/Qwen3.8-27B-GGUF/Qwen3.8-27B-Q6_K.gguf`（22.22 GiB） | `sha256sum` 对比 `model/MODEL.md` |
| 盘 | `/workspace` 25 GB（模型占 23 G），跑批产物写 `/root`（overlay 1.8 T） | `df -h /workspace /root` |

## 1. 启动

```bash
cd /workspace/WYH_FPGA_SocChina/gptoss_20261016_164859_a8636bbc
source env.sh
bash serve/start.sh          # llama-server:8000 + official_api:7860，setsid 常驻
```

健康检查：

```bash
curl -s http://127.0.0.1:8000/v1/models | head -c 200
python3 -m fpga_agent.service_health model   # rc=0 表示模型与上下文匹配
```

`serve/start.sh` 会检测"端口已开但模型/上下文不匹配"的情况并给出提示，不会盲目重启。

## 2. 单题

```bash
mkdir -p /tmp/in /tmp/out && cp 题面.txt /tmp/in/prompt.txt
./run.sh /tmp/in /tmp/out
cat /tmp/out/solution.v ; tail -5 /tmp/out/trace.jsonl
```

## 3. 三套基准

```bash
G=/workspace/WYH_FPGA_SocChina/gptoss_20261016_164859_a8636bbc
cd $G && source env.sh

# 3.1 VerilogEval 145（agent，自动判级）
python3 -u scripts/bench.py --mode agent --all --grade --workers 3 \
        --output-dir /root/run_x/agent_145

# 3.2 RTLLM 50（脚本内含真实基线）
RTLLM_OUTPUT_DIR=/root/run_x/rtllm_50 \
  python3 -u /workspace/WYH_FPGA_SocChina/run_rtllm_v3_full_50.py

# 3.3 CVDP 50（脚本内含真实基线）
CVDP_OUTPUT_DIR=/root/run_x/cvdp_50 \
  EVAL_WORKERS=2 python3 -u /workspace/FPGA_SocChina_2026/run_cvdp_50_benchmark.py
```

四阶段串行（145 baseline → 145 agent → RTLLM → CVDP → 汇总）用 `run_full_245.sh`，产物默认写 `/root/full245_<时间>`。

## 4. 失败现场（2026-10-27 起）

L3 以下的题会保留：

```
<OUTPUT_DIR>/artifacts/<task>/
  agent_run/       每轮候选与 trace
  eda_agent/       dut.sv + 1_xvlog / 2_xelab / 3_xsim / 4_synth 的完整 stdout+stderr
  eda_baseline/    基线异常时保留
```

开关：`KEEP_FAILED_DIRS=0` 关闭；`KEEP_ALL_DIRS=1` 连通过的题也留。

> 注意区分两套现场机制：
> - `artifacts/<task>/` 是 **RTLLM / CVDP 自测脚本**保留的，始终在跑批输出目录下。
> - `official_entry` 另有一套 `diagnostics/`（拷到 `output_dir`），**默认关闭**；
>   需要时 `EXPORT_DIAGNOSTICS=1 ./run.sh ...`。官方评测请保持关闭。

## 5. 常见故障

| 现象 | 原因 | 处理 |
|---|---|---|
| `curl /v1/models` 超时 | llama-server 未起或崩 | 看 `serve/logs/model.log`，重新 `bash serve/start.sh` |
| 显存不足 / 服务反复重启 | 另一个进程占卡，或 `-ngl` 过大 | `rocm-smi` 查占用，确认 26.6 GB 预算 |
| Vivado 报 license | `XILINXD_LICENSE_FILE` 未设 | `source env.sh` 后再跑；检查 `/workspace/Xilinx.lic` |
| 单题耗时接近 900 s | 该题触发多轮修复 | 看 trace 里 `finish_reason` 与各阶段 elapsed |
| 输出被截断 | `finish_reason=length` | 看 prompt_tokens；必要时提高 `LLM_MAX_TOKENS` 或降 prompt |
| 跑批中途 `No space left` | 产物写到了 `/workspace`（25 G） | 用 `--output-dir /root/...` |
| 换机器后找不到文件 | 代码里有 47 处 `/workspace/...` 绝对路径 | 见下节 |

## 6. 换机器要改的绝对路径

```bash
grep -rn "/workspace/\|/root/" agent/ scripts/ serve/ *.py *.sh | grep -v "^Binary"
```

集中在三类：

1. `serve/serve_llamacpp.sh`、`env.sh`：模型与 Vivado 路径（已用 `${VAR:-默认}` 形式，可用环境变量覆盖）。
2. `scripts/*.py` 里的开发脚本（`inspect_*`、`launch_*`）：只影响调试，不影响主链路。
3. 根目录 `run_rtllm_*.py` 与 `run_full_245.sh`：工作树与数据集路径，换机器需改常量。

## 7. 固化仓库前的清理清单

```bash
find . -name __pycache__ -prune -exec rm -rf {} +
find . -name "*.bak_*" -o -name "*.bak" -delete
rm -rf runs/ runs_*/ serve/logs/
```

`runs/`（约 7.5 M）与 `serve/logs/` 属于运行产物，已在 `.gitignore` 中排除。
