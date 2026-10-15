# 模型声明（开发中，尚不可用于正式提交）

本文件记录当前可核实的信息与正式提交前必须补齐的证据。以下「待验证」不是已满足赛事要求的声明；最终模型、推理后端或量化配置变更时，须同步更新本文件、`manifest.json` 和 `REPORT.md`。

## 1. 当前开发模型（2026-10-09）

当前主要开发链路为云端Linux vLLM/ROCm上的Qwen3-14B AWQ，服务ID
`qwen3-14b-awq`，权重目录`/workspace/models/qwen3-14b-awq`；Windows通过
SSH转发访问`http://127.0.0.1:8000/v1`。精确下载仓库、许可证、revision、
文件SHA-256以及实际量化配置仍须锁定，不能从AWQ名称推定最终来源。

开发启动使用`--dtype half --quantization awq --reasoning-parser qwen3`，
`--max-model-len 16384 --max-num-seqs 1 --gpu-memory-utilization 0.85 --enforce-eager`。
默认聊天模板开启思考，请求可单独关闭；Qwen3是二值开关，不是真正高/中/低档位。
当前AWQ Agent脚本设置代码/规划/自测输出上限各8192，六轮、总3600秒；
具体阶段可能采用更短预算。单卡32GB服务峰值显存与Linux离线复现尚未验证。
当前EDA为Windows Vivado 2026.1，历史2025.2数据不改标版本。

**配置差异待处理**：`manifest.json`仍记录历史GPT-OSS/MXFP4及旧预算。
本次只更新Markdown，未改变清单、推理启动脚本或正式入口；不能直接据此声明
AWQ正式提交配置已对齐。导出前须核验`serve/vllm.sh`和入口默认值。

### 历史GPT-OSS/Ollama信息，不代表当前默认

### 2026-10-02 部署记录更新

当时主要开发链路切换为云端 Hugging Face 格式的 `openai/gpt-oss-20b`
根目录权重，vLLM 服务 ID 为 `gpt-oss-20b`，上下文 16384。用户提供过的
云端后端版本为 `0.16.1.dev0+g89a77b108.d20260317.rocm721`；它是开发镜像
记录，仍须重新核验最终赛事镜像。模型加载日志报告权重加载占用 14.3 GiB，
**不包含整个服务的显存占用，不能用作 32GB 合规证明**。

`manifest.json` 中 revision 和实测显存留为 null，明确不是最终声明。
下载日志中的 revision 尚未以本地文件清单/校验和核实，故不直接填为最终版本。
当前权重采用 MXFP4 路径；须保留最终 config、文件校验和及实际加载证据。
以下Ollama及GPT-OSS信息均为历史开发记录，不代表当前AWQ推理服务。

| 项目 | 当前信息 |
| --- | --- |
| 本机 Ollama 模型 ID | `gpt-oss:20b` |
| 参数量 | Ollama 本机 `show` 报告为 20.9B |
| 本机权重量化 | Ollama 本机 `show` 报告为 MXFP4 |
| 许可证 | Ollama 本机 `show` 报告为 Apache License 2.0 |
| 公开权重来源 | 候选：`https://huggingface.co/openai/gpt-oss-20b`；最终部署文件与版本仍待锁定 |
| 版本 / revision | 待锁定最终权重的 commit、版本或 SHA-256 校验和 |
| 是否微调 | 当前工程没有微调步骤；最终提交前再次核对 |

这些是 Windows 开发机上的模型信息，**不能**证明 ROCm 上的模型格式、加载方式或显存占用。项目里的 `models/gpt-oss-20b-rtl-8k.Modelfile` 设置 `num_ctx 8192`，它只是当前 Ollama 开发配置，不等于最终服务必然支持或实际使用该长度。

## 2. 最终部署待验证项

| 项目 | 要求与待填证据 |
| --- | --- |
| 单卡显存 | 在赛事指定 AMD GPU 上加载最终模型后，用 `rocm-smi --showmemuse` 实测稳态占用；必须不超过 32 GB |
| 量化 | 记录最终权重文件格式、量化工具及版本，不能直接把 Windows Ollama 的 MXFP4 信息当作 ROCm 实测 |
| 上下文 | 当前AWQ云端开发值16384；历史Ollama为8192；最终须实测锁定 |
| 单次输出上限 | 当前AWQ开发脚本输出8192；正式入口历史默认4096尚须对齐；规划/自测各有独立上限 |
| RoPE 配置 | 待核对最终推理服务的实际参数 |
| 推理后端与版本 | 当前为云端vLLM/ROCm；历史GPT-OSS构建记录不能代替当前AWQ镜像核验 |
| 启动命令 | `serve/vllm.sh` 已提供离线加载脚本；尚未在目标 GPU 上验证 |
| 权重可用性 | 模型文件必须在断网前进入容器或已挂载的本地路径，启动时不得下载 |

## 3. 基线一致性

赛事基线 `run_baseline.sh` 必须与 `run.sh` 访问同一个推理服务、同一模型、同一量化和上下文配置。当前接口适配已让两条链路共用 `LLM_BASE_URL`/`MODEL_NAME`；最终仍需在 ROCm 环境对实际启动参数和请求记录做核验。

## 4. 正式提交前核对

- [ ] 填入可核查的模型来源和精确版本 / 校验和。
- [ ] 填入最终量化、后端、版本与启动参数。
- [ ] 在目标 AMD 单卡上记录稳态显存、上下文与输出长度。
- [ ] 证明 Agent 和原版 baseline 使用相同服务配置。
- [ ] 将上述值与 `manifest.json`、`REPORT.md` 完全对齐。

本地PyYAML仅用于技能文档格式检查，不是模型推理依赖。
