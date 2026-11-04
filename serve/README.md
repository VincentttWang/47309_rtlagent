# 本地模型推理与投题服务架构 (Inference & Serving)

本目录包含离线断网环境下运行大语言模型推理后端及官方 HTTP 投题接口的启动、托管与守护脚本。

---

## 1. 服务拓扑结构

系统在本地实例内同时运行两个关键服务：

```
[官方远程测试机 / rc-tunnel 反向穿透]
                │
                ▼
      ┌──────────────────┐
      │ 端口 7860 (HTTP) │  ──► 投题 API 服务 (fpga_agent.official_api)
      └─────────┬────────┘      由 serve/run_api.sh 托管 (supervisor 自动重启)
                │
                ▼ 本地回环 (127.0.0.1)
      ┌──────────────────┐
      │ 端口 8000 (HTTP) │  ──► llama-server 推理服务 (llama.cpp ROCm gfx110x)
      └──────────────────┘      模型: Qwen3.8-27B-Q6_K.gguf (单卡 26.7 GB 显存)
```

> [!CAUTION]
> - **端口 8000** 仅限智能体内部通过 `127.0.0.1` 环回访问，**严禁通过隧道暴露到公网**。
> - **端口 7860** 为官方比赛唯一接口，通过官方 `rc-tunnel expose --port 7860` 暴露。

---

## 2. 脚本清单与职责说明

| 脚本文件 | 核心职责说明 | 典型调用方式 |
|---|---|---|
| `serve_llamacpp.sh` | **正式提交推理服务**：启动 `llama-server`（ROCm gfx110x），全量加载 Q6_K 权重至单卡 W7900，开启 MTP 投机解码与 512 思考预算 | 由 `start.sh` 自动调用，或单独 `bash serve/serve_llamacpp.sh` |
| `start.sh` | **基础服务拉起脚本**：读取 `env.sh` 统一配置，以独立会话常驻启动推理服务，并轮询等待端口就绪 | `bash serve/start.sh`（支持 `START_API=0` 仅启动推理） |
| `run_api.sh` | **投题服务 Supervisor 守护进程**：托管 7860 端口的 `official_api`，子进程异常退出后 2 秒内自动重启 | `bash serve/run_api.sh start` / `restart` / `status` / `stop` |
| `start_api.sh` | 单次前台启动投题 API 服务（供调试使用） | `bash serve/start_api.sh` |
| `vllm.sh` / `serve_vllm_qwen.sh` | 备用 vLLM 推理后端启动脚本（仅作归档对照，正式评测锁定 llama.cpp） | 备用 |
| `install_frontend.sh` | 离线安装 `pyslang` 静态语法分析前端的辅助工具 | 部署期显式调用 |

---

## 3. 正式推理参数规范

与 `manifest.json`、`model/MODEL.md` 及 `env.sh` 严格逐项对应：

```bash
/opt/llamacpp/llama-server \
    -m /workspace/model/Qwen3.8-27B-GGUF/Qwen3.8-27B-Q6_K.gguf \
    --host 127.0.0.1 \
    --port 8000 \
    --alias qwen3.8-27b \
    -ngl 99 \
    --jinja \
    -c 36864 \
    -np 2 \
    -t 8 -tb 8 \
    -b 2048 -ub 2048 \
    --flash-attn on \
    --spec-type draft-mtp \
    --reasoning-effort low \
    --reasoning-budget 512
```

### 关键配置依据
1. **单槽容量 18432 token**（`-c 36864 -np 2`）：完整容纳官方基线 16384 token 输出预算，杜绝长代码截断。
2. **MTP 自投机解码**（`--spec-type draft-mtp`）：调用权重自带的 `blk.64.nextn.*` 头，将解码吞吐从 25.2 提升至 **54.9 tok/s**。
3. **显存预算严格受控**：实测占用 **26.7 GB / 32 GB**，留有 5.3 GB 充裕安全缓冲。
