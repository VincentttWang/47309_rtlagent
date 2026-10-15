# 01. 本地-云端联动实操工作流手册 (Quick Start & Workflow)

> [!NOTE]
> **历史阶段归档提示 (Historical Archive)**：  
> 本手册记录的是 2026 年 9 月团队早期在 Windows 本地 + SSH 端口转发 + Qwen-32B AWQ 阶段的实验探索。  
> **当前比赛统一运行规范请以最新云端直跑为准**：  
> 👉 **主手册请参阅：[04. 官方服务器全链路移植、持久化部署与验证规范手册](04_SERVER_END_TO_END_MIGRATION_AND_VERIFICATION.md)**，环境已完全统一在 AMD Radeon Cloud Linux 实例（`/workspace` 永久卷 + `gpt-oss-20b` MXFP4 + 原生 Vivado 2026.1）。

> **核心架构理念**：
> * **云端（AMD Radeon 32GB 单卡）**：充当“算力推理大脑”，通过 vLLM 高速并发推演 Verilog 代码，通过原生安全的 **SSH 端口隧道**直连本地；
> * **本地（Windows 工作站）**：充当“验证执行官”，本地脱网运行已安装的 **Vivado 2026.1** 执行 **Level 1 语法细化 ➜ Level 2 逐拍波形仿真 ➜ Level 3 芯片网表综合**；
> * **两阶段解耦极速省钱**：云端 2~3 分钟并发跑完 156 题后**立即关机停费**，本地 100% 离线多进程并行综合，零云端算力浪费！

---

## 🚀 完整四步使用流水线 (Standard Workflow)

```
[步骤 1: 本地建立 SSH 隧道] ───────► [步骤 2: 极速批量并发生成]
             │                                       │
             ▼                                       ▼
[步骤 4: 本地离线多进程 Vivado 综合] ◄────── [步骤 3: 云端关机停扣算力]
```

### 第一步：本地开启 SSH 安全端口隧道

云端实例启动并拉起 vLLM 后（详见 [02. AMD 云端部署手册](02_AMD_CLOUD_DEPLOYMENT.md)），在本地打开一个 PowerShell 窗口执行：

```powershell
# 语法：ssh -N -L 8000:localhost:8000 root@<云端公网IP> -p <SSH端口>
ssh -N -L 8000:localhost:8000 root@36.150.116.206 -p 32987 -o ServerAliveInterval=30
```
> **说明**：执行后窗口无输出是正常现象（`-N` 表示不进入 Shell），请**保持该窗口开启**。
> 测试连通性（另开一个终端）：执行 `curl http://127.0.0.1:8000/v1/models`，若返回 JSON 模型列表即代表隧道打通。

---

### 第二步：一键批量并发生成 Verilog 代码

在本地项目根目录下另开一个 PowerShell 终端，直接调用我们编写的 8 线程高并发生成脚本：

```powershell
# 1. 批量生成 Baseline 模式代码（纯大模型直出对照组，约 2~3 分钟）
.\generate_baseline.ps1

# 2. 批量生成 +Agent 模式代码（神经-符号形式化契约实验组，约 3~5 分钟）
.\generate_agent.ps1
```

* **产物路径**：
  * Baseline 源码保存在：`agent/outputs/baseline/<ProblemName>/top_module.sv`
  * +Agent 源码保存在：`agent/outputs/agent/<ProblemName>/top_module.sv`

---

### 第三步：云端关机停止计费（关键省钱步骤）

当第二步在终端打印 `[*] 全量代码已成功生成落盘！` 之后：
1. 本地可以直接按 `Ctrl + C` 关闭第一步的 SSH 端口转发窗口；
2. 登录 AMD Radeon Cloud 网页控制台，直接点击 **“停止”或“删除实例”**，立即停止算力扣费；
3. **⚠️ 存储特性说明（必读）**：
   * **当前现状（非持久卷）**：目前算力平台**暂不支持挂载 PVC 持久卷**，使用的是临时无状态容器。因此关机/删除实例后，容器内的环境与模型会被清空。下次开机时需重新执行极简配置（拉起 sshd ➜ 安装依赖 ➜ ModelScope 下载模型，详见文档 02，约 3~5 分钟）；
   * **未来建议**：若后续官方平台开放了 PVC 持久化功能，**强烈建议开通并挂载 PVC 至 `/workspace`**，即可实现模型持久保留免重复拉取。


---

### 第四步：本地离线 Vivado 自动化仿真与综合打分

在本地 Windows 终端脱网执行，自动调用本地已安装的 Vivado 2026.1 进行标准三级 EDA 验证。

#### ⚡ 推荐：开启 4 线程并发高速评测（提速 400%！）
```powershell
# 评测 Baseline 对照组全量题目 (开启 4 个并发 Worker)
.\evaluate_all.ps1 -Mode baseline -Workers 4

# 评测 +Agent 实验组全量题目 (开启 4 个并发 Worker)
.\evaluate_all.ps1 -Mode agent -Workers 4
```

* **安全与断点机制**：
  * 每个并发 Worker 拥有独立的沙盒临时目录（`tempDir`），杜绝 Vivado 文件锁争用；
  * 每完成一题，系统会自动落盘写入断点文件（`agent/outputs/checkpoint_<mode>.json`），中途关闭随时可以接着断点继续跑！
* **生成消融报告**：
  两组跑完后，运行 `python agent/tools/generate_report.py` 即可在 `docs/EXPERIMENT_EVALUATION_REPORT.md` 生成包含同题严格对比的 Pass@1 增益报告！

---

## 🛠️ 单题开发、调试与自修复模式

如果队友正在开发新规则或针对某一道题进行算法调优，无需跑全量题集，使用单题调试命令：

```powershell
# 单题运行测试（包含 L1语法分析 + L2逐拍仿真 + L3芯片综合）
.\run_local_vivado.ps1 Prob001_zero

# 跑前 5 题快速抽检
.\run_local_vivado.ps1 --limit 5
```

### 终端判定阶段解读 (`阶段=...`)：
| 阶段显示 | 含义 | 对应赛题等级 | 调试说明 |
| :--- | :--- | :--- | :--- |
| `阶段=none` | 语法解析失败 | Level 0 | 存在词法/语法错误，可在日志查看具体报错行。 |
| `阶段=compile` | 编译分析通过 | Level 1 | `xvlog` 语法分析和 `xelab` 细化成功。 |
| `阶段=sim` | 仿真完成（有失配） | Level 1+ | `xsim` 跑了测试台，但输出波形与参考模型有 Mismatch。 |
| `阶段=synth` | 逐拍仿真完全匹配 | Level 2 | 逐拍比对 0 失配（功能正确），但综合未通过。 |
| `阶段=pass` | **全部通过（满分）** | **Level 3** | **逐拍比对 0 失配 + Vivado synth_design 综合成功（5ns 时钟收敛）**。 |

---

## 常见报错与排查排障

1. **`ssh: connect to host ... port ...: Connection refused`**
   * **排查**：云端实例开机后默认没有运行 SSH 后台进程，请进入云端 JupyterLab 终端执行：
     ```bash
     mkdir -p /run/sshd && /usr/sbin/sshd
     ```
2. **`curl http://127.0.0.1:8000/v1/models` 无法访问**
   * **排查**：检查云端 vLLM 是否仍在加载大模型，在云端运行 `tail -f /workspace/vllm.log`，等待出现 `Application startup complete.` 提示。
3. **本地 Vivado 报错找不到工具路径**
   * **排查**：检查 `agent/.env` 中的 `VIVADO_BIN_DIR` 是否指向正确的路径，例如：
     ```ini
     VIVADO_BIN_DIR=D:/Application/Xilinx/2026.1/Vivado/bin
     ```
