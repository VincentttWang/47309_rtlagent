# 模型声明

本文件声明方案实际部署的模型、推理后端、量化方式、上下文配置与实测显存占用。
`manifest.json` 的 `model`、`serving`、`context`、`generation` 四段与本文件一致。

## 1. 主模型

| 项目 | 值 |
| --- | --- |
| 模型 | Qwen3.8-27B |
| 权重文件 | `/workspace/model/Qwen3.8-27B-GGUF/Qwen3.8-27B-Q6_K.gguf` |
| 文件大小 | 23,860,565,728 字节（22.22 GiB） |
| SHA-256 | `539041d2cf400b02f53a53cae54339ea65103d276645a34a68eac1c8d69a9db3` |
| GGUF 架构标识 | `qwen35`（文件内 `general.architecture`） |
| 量化 | Q6_K（GGUF 块量化，量化权重 6 bit，关键张量保留更高精度） |
| 参数量 | 27B（按权重发布名与文件内张量尺寸） |
| 是否微调 | 否。未在本项目内训练、蒸馏或适配，权重原样加载 |
| 许可证 | 随上游发布方，见上游仓库 |
| 部署位置 | 本地单卡，断网可用；容器内不含下载步骤 |

权重以上面的 SHA-256 作为唯一定位依据。上游发布仓库的准确地址与 commit 尚未在本环境内
核对，故不在此填写未经核实的 URL。

## 2. 推理后端

| 项目 | 值 |
| --- | --- |
| 引擎 | llama.cpp `llama-server` |
| 版本 | `0.4.0-dev (build 1, commit f114f91)`，Clang 23.0.0 构建 |
| 可执行文件 | `/opt/llamacpp/llama-server` |
| 启动命令 | `llama-server -m /workspace/model/Qwen3.8-27B-GGUF/Qwen3.8-27B-Q6_K.gguf --host 127.0.0.1 --port 8000 --alias qwen3.8-27b -c 24576 -np 1 -ngl 99 --threads 8` |
| 服务地址 | `http://127.0.0.1:8000/v1`，仅监听本机回环 |
| 服务 ID | `qwen3.8-27b` |
| 并发槽位 | 1（`-np 1`），请求串行执行 |
| GPU 卸载 | 全部层卸载到 GPU（`-ngl 99`） |

`serve/serve_llamacpp.sh` 用同一组参数拉起服务，默认值指向本权重与本上下文长度。

## 3. 显存与上下文

| 项目 | 值 | 实测方式 |
| --- | --- | --- |
| 单卡显存占用（稳态） | 25,252,196,352 字节 = **23.52 GiB** | 模型加载完成、服务空闲时读 `/sys/class/drm/card8/device/mem_info_vram_used` |
| 显卡总显存 | 51,522,830,336 字节 = 47.98 GiB | 同目录 `mem_info_vram_total` |
| 显存余量 | 约 24.5 GiB | 差值 |
| 上下文长度 | 24576 tokens（`-c 24576`，单槽独占） | 服务启动参数 |
| 单次输出上限 | agent 8192（`context.max_output_tokens`）；baseline 16384（赛事方 `baseline.py` 固定） | `manifest.json` |
| 提示预留 | 2048 tokens（`prompt_reserve_tokens`） | `manifest.json` |
| RoPE 外推 | 未启用（`rope_scaling: null`） | `manifest.json` |

上述显存读数包含权重、KV cache 与运行时开销，单卡总计远低于 32 GB 上限。
读数在服务加载完成后取稳态值；该卡的显存计数为设备级累计值，测试期间只有本服务在卡上运行。

## 4. 生成设置

```json
"generation": {"chat_template_kwargs": {"enable_thinking": false}}
```

- 思考关闭，且为**全局单一设置**：agent 的每一次调用与官方 baseline 都使用同一组值，
  不做逐题、逐请求切换，不按题面难度改变思考强度。
- agent 侧由 `client.py` 把该段原样附在每次请求上；`baseline.py` 读取同一段。
- 温度、采样、单次输出上限等由官方 baseline 与 `manifest.json` 固定，方案侧不覆盖。

## 5. 辅助模型

无。方案只有主模型一次部署，不使用判别、打分、检索或嵌入等辅助模型，也不调用任何
外部商用 API。全部推理在本机单卡完成，运行期间无网络出流量。

## 6. 已知待核实项

- 上游发布仓库地址与 commit：当前以文件 SHA-256 定位，未在本环境核对上游 URL。
- 赛事最终镜像内 `llama-server` 的构建是否与本机一致（当前为 `f114f91`）。
- 若更换权重、量化档位、上下文长度或后端版本，须同步更新本文件、`manifest.json`
  与 `REPORT.md`，并重新实测显存。

## 7. 历史记录

本文件此前记录的 `openai/gpt-oss-20b` + vLLM/ROCm 部署方案属于早期开发配置，
已被当前部署取代，相关配置和数据不再代表本方案。
