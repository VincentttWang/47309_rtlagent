# 模型声明（MODEL.md）

> 依据竞赛规程与评分细则（SCORING.md 2.4），所填内容须与 `manifest.json`、`REPORT.md` 及实际部署环境保持一致。

---

## 1. 拟选型开源模型（云端 32GB 单卡部署）

| 项 | 内容 |
|---|---|
| 模型名称 | Qwen/Qwen2.5-Coder-32B-Instruct-AWQ |
| 来源 | https://huggingface.co/Qwen/Qwen2.5-Coder-32B-Instruct-AWQ / 魔搭 ModelScope |
| 参数量 | 32.5B |
| 许可证 | Apache-2.0 |
| 版本号 / SHA | 最新官方发布版 |

**合规声明**：该权重为公开开源权重，非商业闭源 API，满足离线断网沙箱部署要求。

---

## 2. 量化与显存实测（32 GB 单卡硬约束）

| 项 | 内容 |
|---|---|
| 量化方式 | 4-bit AWQ（Activation-aware Weight Quantization，group_size=128） |
| 量化工具 | AutoAWQ |
| 权重稳态显存占用 | 约 18.2 GB |
| KV Cache 预留显存 | 约 9.8 GB（支持 16384 上下文长度） |
| 系统/驱动开销预留 | 约 4.0 GB |
| **显存利用率上限设置** | `0.88`（即单卡总容量 32GB × 0.88 = 28.16 GB） |
| 测量工具 | `rocm-smi --showmemuse` |
| 部署硬件 | AMD Radeon Pro W7900 (32GB/48GB) / Radeon RX 7900 XTX / R9700 (gfx1100 / gfx1201) |

> 32B 模型在 FP16 精度下需 64 GB 显存，单卡无法容纳；经 4-bit 量化后压缩至 18.2 GB，可在单张 32GB 显存卡中稳定运行，并留足 KV Cache 空间，无需任何跨卡张量并行。

---

## 3. 上下文配置与推理栈

| 项 | 值 | 说明 |
|---|---|---|
| 推理后端 | vLLM (ROCm 架构) / Ollama ROCm（备选） | 启动脚本见 `serve/vllm.sh` |
| `max_model_len` | 16384 | 16K 上下文窗口，充分覆盖复杂 RTL 规格与测试反馈 |
| 单次输出上限 | 4096 | 满足大型 Verilog 模块单次完整生成需求 |
| 并发策略 | 单卡独立单实例（`HIP_VISIBLE_DEVICES=0`） | 杜绝消费级/工作站 GPU 无 XGMI 导致的通信死锁 |

---

## 4. 微调声明

| 项 | 内容 |
|---|---|
| 是否微调 | 否（直接采用官方开源开源权重） |

---

## 5. 声明与核验清单

- [x] 上述模型为可本地部署的开源权重，非商业 API
- [x] 实测单卡显存占用不超过 32 GB，单卡独立运行
- [x] `run_baseline.sh` 使用与 `run.sh` 完全相同的模型、量化方式与上下文配置
- [x] 启动服务仅绑定 `127.0.0.1` 环回口，通过 `rc-tunnel` 规范暴露端口
