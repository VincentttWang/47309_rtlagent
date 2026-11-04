# 部署与运维手册 (Runbook)

面向 AMD Radeon PRO W7900（单卡 32 GB）离线环境的完整部署、服务拉起、单题测试、批量跑批与故障恢复指南。

---

## 0. 环境前置条件

| 组件 | 规范要求 | 状态核查命令 |
|---|---|---|
| **GPU 设备** | AMD Radeon PRO W7900（单卡 32 GB 显存） | `rocm-smi` 或 `cat /sys/class/drm/renderD*/device/mem_info_vram_used` |
| **推理后端** | `/opt/llamacpp/llama-server`（ROCm gfx110x 预编译版） | `/opt/llamacpp/llama-server --version` |
| **EDA 工具** | AMD Vivado 2026.1（`/tools/Xilinx/2026.1/Vivado/bin`） | `which vivado` |
| **浮动许可** | `2100@vivado-lic.fpgachina.svc.cluster.local` | 确保 `xsim` 仿真授权可正常签出 |
| **模型文件** | `Qwen3.8-27B-Q6_K.gguf`（23,860,565,728 字节，22.22 GiB） | `sha256sum /workspace/model/Qwen3.8-27B-GGUF/Qwen3.8-27B-Q6_K.gguf`（匹配 `539041d2...`） |
| **持久存储** | `/workspace` 挂载卷（存放模型与持久环境变量）；跑批产物写本地 `/root` 或 `/var/tmp` | `df -h /workspace /root` |

---

## 1. 快速启动与服务托管

```bash
# 进入代码主目录并加载全局环境
cd /workspace/rtlagent && source env.sh

# 1.1 启动底层推理服务 (llama-server, 端口 8000)
START_API=0 bash serve/start.sh

# 1.2 启动线上投题 API 托管服务 (端口 7860，自带 supervisor 自动拉起)
rm -f /tmp/fpga-agent-serve/api.*.pid
bash serve/run_api.sh start
```

### 服务健康检查

```bash
# 检查底层 llama-server 是否就绪 (端口 8000)
curl -s http://127.0.0.1:8000/v1/models | head -c 200

# 验证模型名与上下文容量契约
python3 -m fpga_agent.service_health model

# 检查 7860 投题接口 (未携带 Token 应严格返回 401 Unauthorized)
curl -s -o /dev/null -w "%{http_code}\n" --noproxy '*' http://127.0.0.1:7860/v1/health
```

---

## 2. 官方公网隧道配置 (`rc-tunnel`)

赛事方远程投题依赖平台的 `rc-tunnel` 反向穿透暴露 `127.0.0.1:7860`：

```bash
# 实例重建或重启后需重新安装客户端
/var/run/secrets/frp-self-service/install

# 暴露 7860 投题端口到公网
env -u http_proxy -u https_proxy -u HTTP_PROXY -u HTTPS_PROXY \
  "$HOME/.local/bin/rc-tunnel" expose --port 7860

# 查看隧道状态并获取公网 URL
sleep 10 && "$HOME/.local/bin/rc-tunnel" status
```

**外部健康探针（请在本地开发机执行）**：
```bash
curl -H "Authorization: Bearer <FPGACHINA_TOKEN>" https://<rc-tunnel-url>/v1/health
# 预期返回: {"ready": true, "track": "rtl", "model": "qwen3.8-27b", "vram_gb": 26.7}
```

---

## 3. 单题测试流程

```bash
# 准备测试目录与输入题面
mkdir -p /tmp/task_in /tmp/task_out
cp /path/to/prompt.txt /tmp/task_in/prompt.txt

# 执行官方单题设计入口
./run.sh /tmp/task_in /tmp/task_out

# 查看生成 RTL 与详细追溯记录
head -n 30 /tmp/task_out/solution.v
tail -n 10 /tmp/task_out/trace.jsonl
```

若需对比同环境官方单发基线：
```bash
./run_baseline.sh /tmp/task_in /tmp/task_out_base
```

---

## 4. 三套基准跑批与自动判级

```bash
cd /workspace/rtlagent && source env.sh

# 4.1 VerilogEval 145 题（自测主集，并发度 2 与 -np 2 槽位对齐）
python3 -u scripts/bench.py --mode agent --all --grade --workers 2 \
        --tasks-dir tasks_veval --output-dir /root/runs/agent_145

# 4.2 RTLLM v2.1 50 题（脚本内置同源基线与智能体跑批）
RTLLM_OUTPUT_DIR=/root/runs/rtllm_50 \
  python3 -u eval/run_rtllm_v3_full_50.py

# 4.3 CVDP 50 题（自建题集，内置同源基线跑批）
CVDP_OUTPUT_DIR=/root/runs/cvdp_50 \
  EVAL_WORKERS=2 python3 -u eval/run_cvdp_50_benchmark.py

# 4.4 四阶段串行流水线 (145 baseline → 145 agent → RTLLM → CVDP → 自动汇总)
FULL245_OUT=/root/full245_$(date +%m%d_%H%M) bash eval/run_full_245.sh
```

---

## 5. 失败现场与诊断证据机制

当题目未达到满级 L3 时，系统会自动保留现场以供归因分析：
```
<OUTPUT_DIR>/artifacts/<task>/
  ├── agent_run/       各轮候选代码 (candidate.sv) 与请求 trace
  ├── eda_agent/       dut.sv + 1_xvlog / 2_xelab / 3_xsim / 4_synth 完整输出
  └── eda_baseline/    基线跑批异常时保留
```

- `KEEP_FAILED_DIRS=0`：关闭现场保留。
- `KEEP_ALL_DIRS=1`：对所有题目（含 L3）保留完整现场。
- `EXPORT_DIAGNOSTICS=1`：单题执行时导出完整诊断日志到输出目录（官方评测默认关闭）。

---

## 6. 常见故障排查 SOP

| 现象 | 根因定位 | 处理步骤 |
|---|---|---|
| `curl 127.0.0.1:8000` 连接拒绝 | `llama-server` 未启动或因 OOM 退出 | 查看 `serve/logs/model.log`；检查是否被多余进程占卡；执行 `START_API=0 bash serve/start.sh` 重启 |
| 显存不足（超出 32 GB） | 并发槽位或上下文超标，或残留进程 | `fuser -v /dev/kfd` 查杀僵尸进程；确认启动参数为 `-c 36864 -np 2`（单卡 26.7 GB） |
| Vivado 报 License 错误 | 默认文件授权未涵盖 Simulator 特性 | 检查 `env.sh` 中 `XILINXD_LICENSE_FILE` 是否指向 `2100@vivado-lic.fpgachina.svc.cluster.local` |
| 单题耗时过长或接近 900 s | 复杂状态机触发多轮修复 | 检查 `trace.jsonl` 中各阶段 `elapsed_s`；系统 45s 死线看门狗会自动保护交付，无需人工干预 |
| 生成代码被截断 (`finish_reason=length`) | 输出触碰 token 申报上限 | 确认 `manifest.json` 与 `env.sh` 中 `AGENT_MAX_TOKENS=8192`，每槽容量设为 18432 |
| 跑批提示 `No space left on device` | 产物直接写入容量有限的 `/workspace` (25G) | 将跑批输出目录 `--output-dir` 切换至 `/root` 或 `/var/tmp` 本地卷 |
