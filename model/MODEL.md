# 模型声明（定版）

本文件描述**实际部署并用于评测**的模型与推理配置，与 `manifest.json`、`model/runtime_profiles.json`、
`serve/serve_llamacpp.sh` 逐项一致。任何一处变更必须同步其余三处。

## 1. 部署模型

| 项 | 值 |
|---|---|
| 服务模型名（`/v1/models` 的 `id`） | `qwen3.8-27b` |
| 权重文件 | `/workspace/model/Qwen3.8-27B-GGUF/Qwen3.8-27B-Q6_K.gguf` |
| 权重校验 | `sha256:539041d2cf400b02f53a53cae54339ea65103d276645a34a68eac1c8d69a9db3` |
| 权重仓库 | `https://huggingface.co/bartowski/Qwen3.8-27B-GGUF` |
| 权重文件名 | `Qwen3.8-27B-Q6_K.gguf`（23860565728 B） |
| 权重版本（revision） | `87410e7b9a5c21e6ca70c0c9cc5237de909fe621` |
| 权重下载地址（固定版本） | `https://huggingface.co/bartowski/Qwen3.8-27B-GGUF/resolve/87410e7b9a5c21e6ca70c0c9cc5237de909fe621/Qwen3.8-27B-Q6_K.gguf` |
| 国内镜像下载地址 | `https://hf-mirror.com/bartowski/Qwen3.8-27B-GGUF/resolve/87410e7b9a5c21e6ca70c0c9cc5237de909fe621/Qwen3.8-27B-Q6_K.gguf` |
| 文件体积 | 22.22 GiB |
| 量化 | GGUF Q6_K |
| 架构（GGUF `general.architecture`） | `qwen35`（混合注意力 + SSM） |
| 参数规模 | Qwen3.8 27B 级，dense 解码路径 |
| 许可证（GGUF `general.license`） | `apache-2.0` |
| 微调 | 否。上游发布权重，未做微调或权重合并 |


> **版本说明**：上游仓库只有 `main` 一个分支、无 tag，因此按官方要求使用 **commit 哈希**
> `87410e7b9a5c21e6ca70c0c9cc5237de909fe621` 作为 revision（2026-10-13 的最后一次提交）。上面的下载地址已把 `main`
> 替换为该哈希，指向不可变版本；下载后请校验 `sha256` 与第 1 节一致。
>
> ```bash
> curl -L -o Qwen3.8-27B-Q6_K.gguf "https://huggingface.co/bartowski/Qwen3.8-27B-GGUF/resolve/87410e7b9a5c21e6ca70c0c9cc5237de909fe621/Qwen3.8-27B-Q6_K.gguf"
> sha256sum Qwen3.8-27B-Q6_K.gguf   # 必须等于 539041d2cf400b02f53a53cae54339ea65103d276645a34a68eac1c8d69a9db3
> ls -l Qwen3.8-27B-Q6_K.gguf       # 必须等于 23860565728 字节
> \`\`\`

## 2. 推理后端

| 项 | 值 |
|---|---|
| 后端 | llama.cpp（ROCm gfx110x 预编译版），非 vLLM |
| 可执行文件 | `/opt/llamacpp/llama-server` |
| 启动入口 | `./serve/serve_llamacpp.sh`（由 `serve/start.sh` 调用） |
| 绑定地址 | `127.0.0.1:8000`（不对外暴露） |
| 设备可见性 | `HIP_VISIBLE_DEVICES=0`，只打开 1 个 render 节点 |

实际启动参数（与脚本逐字段一致）：

```bash
-m /workspace/model/Qwen3.8-27B-GGUF/Qwen3.8-27B-Q6_K.gguf \
--host 127.0.0.1 --port 8000 --alias qwen3.8-27b \
-ngl 99 -c 36864 -np 2 -t 8 -tb 8 -b 2048 -ub 2048 --flash-attn on \
--spec-type draft-mtp --reasoning-effort low --reasoning-budget 512
```

> `-c` 是**所有 slot 的总上下文**。`-np 2` 时单请求可用上下文为 `36864 / 2 = 18432`，
> 与 `manifest.json` 的 `context.max_model_len` 一致（完整容纳官方基线的 16384 输出预算 + prompt 余量）。`-np` 必须等于评测脚本的 `max_workers`，
> 否则请求排队会把单题墙钟拉长 2~3 倍并撞上客户端超时。

## 3. 显存占用（单卡 32 GB 限制）

| 组成 | 显存 |
|---|---|
| 权重（Q6_K, 22.22 GiB） | 22.22 GB |
| KV / SSM state（2 slot × 18432 ctx，flash-attn） | ≈ 1.1 GB |
| HIP 上下文与计算缓冲 | ≈ 1.0 GB |
| **合计（实测，服务自报 `vram_gb`）** | **26.7 GB（`-c 36864 / -np 2`，`/v1/health` 实测）（< 32 GB）** |

实测方式：

```bash
cat /sys/class/drm/renderD135/device/mem_info_vram_used    # 该卡上本进程占用
ls -l /proc/$(pgrep -f llama-server)/fd | grep -c renderD  # 必须为 1，证明未跨卡
```

单实例单卡，未使用第二张 GPU。

## 4. 思考（thinking）设置

- 服务端：`--reasoning-effort low --reasoning-budget 512`（进程级全局）。
- 客户端：`manifest.json` 的 `generation` 段为 `{"reasoning_effort": "low"}`；
  `OpenAICompatibleClient` 在每次请求上用该段**覆盖**单次调用参数，
  因此**方案（agent）与基线（baseline）使用完全相同的推理配置**，满足细则 3.2「同源」要求。
- 未使用 `chat_template_kwargs.enable_thinking`：本后端由 `--reasoning-budget` 统一约束，
  比按请求开关更易审计。

## 5. 上下文与输出预算

| 项 | 值 | 依据 |
|---|---|---|
| 单请求上下文 `max_model_len` | 18432 | `-c 36864 / -np 2` |
| agent 单次输出上限 | 8192 tok | `AGENT_MAX_TOKENS`（= `LLM_MAX_TOKENS`） |
| 基线单次输出上限 | 16384 tok | `baseline.py` 单次直出 |
| prompt 预留 | 2048 tok | `prompt_reserve_tokens` |
| 实测 prompt 长度 | p50 1177 / p90 2880 / max 5799 tok | `llama_server.log` 232 次 prompt eval |

## 6. 单题时间预算

| 项 | 值 |
|---|---|
| 官方单题上限 | 900 s（`FPGA_DEADLINE_S`） |
| agent 控制器总预算 | 600 s（RTLLM / CVDP 的 `total_timeout_seconds`） |
| 客户端单次超时 | 700 s（必须 ≥ 控制器总预算） |
| 控制器单次下限 | 60 s（`DeadlineClient.MIN_CALL_SECONDS`） |
| 实测单题墙钟 | 159.6 s（thinking off）/ 227.2 s（low），约为上限的 18~25 % |

预算到期的调用不会被当作语义通过；但单次调用不会再被压缩到「几分钟预算只剩 8 秒」的必超时状态。

## 7. 合规自检

- [x] 声明模型名 == `/v1/models` 返回的 `id`（`--alias qwen3.8-27b`）
- [x] 声明量化 == 权重实际量化（Q6_K）
- [x] 实测显存 < 32 GB，且单进程只打开 1 个 render 节点
- [x] 方案与基线使用同一 `generation` 配置
- [x] 无外网依赖：权重在持久卷，推理服务在 `127.0.0.1`
- [x] `serve/start.sh` 在干净容器内可自启动（显式注入 `PATH`，不依赖 shell profile）

## 8. 变更历史

- 2026-10-15 ~ 10-25：声明 `openai/gpt-oss-20b` (MXFP4, vLLM)，实际评测模型与之不一致。
- **2026-10-26：定为 `qwen3.8-27b` (GGUF Q6_K, llama.cpp)。** 同步修正 `manifest.json`、
  `model/runtime_profiles.json`、`serve/start.sh`、`serve/serve_llamacpp.sh`、`run.sh`、`env.sh`。
