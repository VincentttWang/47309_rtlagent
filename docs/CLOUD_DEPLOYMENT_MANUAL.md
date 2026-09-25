# AMD Radeon Cloud (ROCm 32GB 单卡) 全链路部署与上云配置手册

> **适用赛事**：全国大学生嵌入式芯片与系统设计竞赛 FPGA 赛道（AMD）—— 赛题 3.1 RTL Track  
> **适用环境**：AMD Radeon Cloud (安睿智算) / ROCm 32GB 单卡实例 (JupyterLab)  
> **目标模型**：`Qwen/Qwen2.5-Coder-32B-Instruct-AWQ`（4-bit 量化，32B 级）  
> **最后更新时间**：2026-09-25

---

## 目录
1. [系统架构与显存精算](#一-系统架构与显存精算)
2. [关键红线与生命周期法则](#二-关键红线与生命周期法则)
3. [第零步：在控制台开启“永久存储 (PVC)”](#三-第零步在控制台开启永久存储-pvc)
4. [第一步：代码极简打包与云端解压](#四-第一步代码极简打包与云端解压)
5. [第二步：32B 模型权重极速拉取 (国内源)](#五-第二步32b-模型权重极速拉取-国内源)
6. [第三步：启动 vLLM ROCm 推理服务 (8000 端口)](#六-第三步启动-vllm-rocm-推理服务-8000-端口)
7. [第四步：启动评测服务与公网穿透 (7860 端口)](#七-第四步启动评测服务与公网穿透-7860-端口)
8. [第五步：日常一键拉起与端到端联调测试](#八-第五步日常一键拉起与端到端联调测试)
9. [开发期“混合模式”与评测期“全栈模式”](#九-开发期混合模式与评测期全栈模式)
10. [常见故障排查表 (Troubleshooting)](#十-常见故障排查表-troubleshooting)

---

## 一、 系统架构与显存精算

赛题对模型与推理栈有严格的硬性规定：**模型必须在单张 32GB 显卡内完整容纳，严禁跨卡**。

### 1.1 显存数学计算
在 32GB 显存单卡上运行 32B 级别大模型，浮点精度与显存换算如下：

| 模型规格 / 量化方式 | 权重稳态占用 | 剩余 KV Cache 空间 | 32GB 单卡评估 |
| :--- | :--- | :--- | :--- |
| **32B FP16 (16-bit)** | 约 $64\text{ GB}$ | $0\text{ GB}$ (超出上限) | ❌ **无法加载，直接 OOM** |
| **32B FP8 / INT8** | 约 $32\text{ GB}$ | 接近 $0\text{ GB}$ | ❌ **加载即占满，首个推理请求即 OOM** |
| **32B 4-bit AWQ (推荐)** | **约 $18.2\text{ GB}$** | **约 $9.8 \sim 10\text{ GB}$** |  **完美支持 16K~32K 上下文** |
| **32B 4-bit GGUF (备选)**| **约 $19.0\text{ GB}$** | **约 $9.0\text{ GB}$** |  **可作为 Ollama/llama.cpp 稳定备选** |

### 1.2 推荐选型
- **首选模型**：`Qwen/Qwen2.5-Coder-32B-Instruct-AWQ`（通义千问官方发布版）。当前开源代码生成领域的顶流，其 RTL 时序逻辑、有限状态机（FSM）与 Verilog 语法能力远超 7B/14B 级模型。
- **推荐运行参数**：
  - 上下文长度：`--max-model-len 16384`（预留近 10GB 空间供 PagedAttention 动态分配 KV 缓存）；
  - 显存利用率：`--gpu-memory-utilization 0.88`（占用约 28.16 GB，留出 3.8 GB 安全余量给 ROCm 运行时与驱动）。

---

## 二、 关键红线与生命周期法则

在 AMD Radeon Cloud 平台上部署与运行，有 **四条不可逾越的规则**：

> [!CAUTION]
> 1. **严禁跨卡张量并行（Tensor Parallelism）**：Radeon 平台（W7900 / 7900XTX）无 XGMI 跨卡通信总线。若在多卡上设置 `--tensor-parallel-size > 1`，RCCL 握手会永久死锁卡死。必须单卡独立运行（`HIP_VISIBLE_DEVICES=0`）。  
> 2. **内部服务与隧道绑定规则**：  
>    - 内部推理（8000 端口）由智能体在实例内部调用，保持私密；  
>    - 外部评测（7860 端口）必须且只能绑定环回口 `127.0.0.1`。Radeon Cloud 的 `rc-tunnel` 仅劫持环回地址，绑 `0.0.0.0` 平台无法穿透，外部打入表现为“断连崩溃”。  
> 3. **端口暴露配额限制**：单个实例同时**只能暴露 1 个公网端口**（即 7860 端口）。8000 端口切勿对外暴露。  
> 4. **积分生命周期与销毁原则**：实例开机即按 **`1 积分 / GPU / 小时`** 扣费。平时不跑任务时，**必须点击右上角的 `Delete instance` 销毁实例以停止计费**！

---

## 三、 第零步：在控制台开启“永久存储 (PVC)”

为避免销毁实例后下载好的 18GB 模型与代码丢失，**必须开启持久化存储**：

1. 打开 [AMD 开发者平台控制台](https://developer.amd.com.cn/radeon/)；
2. 勾选 **「自定义」** 复选框；
3. 将 **存储模式（Storage）** 从默认的 `Ephemeral（临时）` 改为 **`Persistent (PVC) / 持久化存储`**；
4. 部署类型选择 **`Notebook`**，规格为 `1 GPU · 16 核 · 55GB`，镜像选择 `AMD OneClick Base`；
5. 点击 **「启动实例」** 进入 JupyterLab。

> [!IMPORTANT]
> 开启 PVC 后，**只有 `/workspace` 目录下的数据会在销毁后持久保存**。所有的代码、模型权重均须存放在 `/workspace` 下。

---

## 四、 第一步：代码极简打包与云端解压

本地代码仓库中包含大量临时缓存与工程文件，直接上传会非常缓慢。我们已为你提供了过滤打包脚本：

### 4.1 本地打包（生成 0.23 MB 极简包）
在本地电脑的项目根目录下打开终端执行：
```powershell
python agent\tools\pack_cloud.py
```
该命令会自动剔除 `.git`、`.env`、`outputs/`、`runs/`、`__pycache__/`，在项目根目录生成：
`agent_cloud_deploy.zip`（仅约 230 KB）。

### 4.2 上传至 JupyterLab
1. 打开浏览器进入 JupyterLab 界面；
2. 直接将本地的 `agent_cloud_deploy.zip` **拖拽**至左侧文件列表空白区域（或点击左上角向上箭头 ⭡ 上传）。

### 4.3 云端 Terminal 解压与持久化依赖安装
在 JupyterLab 点击下方 **`$_ Terminal`** 终端图标，执行：
```bash
# 1. 使用 Python 原生 zipfile 解压（避免系统缺少 unzip 工具）
python3 -m zipfile -e agent_cloud_deploy.zip /workspace/

# 2. 在 /workspace 下创建持久化虚拟环境（仅需执行一次！重启实例依赖永久保存）
python3 -m venv --system-site-packages /workspace/venv
source /workspace/venv/bin/activate

# 3. 将虚拟环境自动激活写入 bash 配置（以后开机打开终端自动生效，无需手动敲 activate）
echo "source /workspace/venv/bin/activate" >> ~/.bashrc

# 4. 进入项目目录并安装所需依赖（全部持久化安装进 /workspace/venv）
cd /workspace/agent
pip install -r requirements.txt
pip install modelscope
```

> [!IMPORTANT]
> **为什么必须在 `/workspace` 下建虚拟环境？**
> AMD Radeon Cloud 实例销毁重开后，系统根盘（`/root`、`/usr`）会被镜像全部重置还原，**只有 `/workspace` 持久化卷（PVC）中的数据会保留**！  
> 如果直接裸跑 `pip install`，依赖会被写进临时根盘，下次开机又得重新下载！  
> 按照上述步骤把虚拟环境建在 `/workspace/venv`，**依赖终身保存在 PVC 硬盘上，一次安装，永久免装**！


---

## 五、 第二步：32B 模型权重极速拉取 (国内源)

32B 模型的 4-bit 量化权重约 18GB。通过魔搭（ModelScope）从国内数据中心拉取，通常仅需 2~3 分钟：

在云端 Terminal 中执行：
```bash
python3 -c "
from modelscope import snapshot_download
model_dir = snapshot_download(
    'Qwen/Qwen2.5-Coder-32B-Instruct-AWQ',
    local_dir='/workspace/models/Qwen2.5-Coder-32B-Instruct-AWQ'
)
print('模型已就绪于:', model_dir)
"
```

下载完成后，运行 `ls -lh /workspace/models/Qwen2.5-Coder-32B-Instruct-AWQ`，确认包含 `.safetensors` 权重及 `config.json`。

---

## 六、 第三步：启动 vLLM ROCm 推理服务 (8000 端口)

我们在代码中已调优了针对单卡 32GB 的启动脚本 [`serve/vllm.sh`](file:///C:/Users/14437/Desktop/FPGA_SocChina_2026/agent/serve/vllm.sh)：

```bash
cd /workspace/agent
chmod +x serve/vllm.sh
nohup ./serve/vllm.sh > /workspace/vllm.log 2>&1 &
```

### 观察与验证
```bash
# 查看实时日志
tail -f /workspace/vllm.log
```
- 等待 1~2 分钟，直到日志最后输出 `Application startup complete`。
- 此时查看 JupyterLab 顶部状态栏，**`VRAM`** 会从 `0.1%` 跃升至约 `65%~75%`（稳态占用约 20GB~24GB）。
- 测试本地接口响应：
  ```bash
  curl http://127.0.0.1:8000/v1/models
  ```

---

## 七、 第四步：启动评测服务与公网穿透 (7860 端口)

赛事方投题端点基于 FastAPI 开发，运行在 7860 端口上，并通过 `rc-tunnel` 穿透：

```bash
cd /workspace/agent

# 1. 设定安全令牌并启动后台接口（使用 /workspace/venv 依赖）
export FPGACHINA_TOKEN="my_secret_token_123"
export MODEL_NAME="Qwen/Qwen2.5-Coder-32B-Instruct-AWQ"
nohup /workspace/venv/bin/uvicorn serve.serve_api:app --host 127.0.0.1 --port 7860 > /workspace/serve_api.log 2>&1 &

# 2. 启动平台专用反向穿透
/var/run/secrets/frp-self-service/install
"$HOME/.local/bin/rc-tunnel" expose --port 7860
```
运行成功后，终端屏幕将打印分配的公网 URL，格式如下：
```text
Tunnel URL: https://rc-xxxxxx.radeon.firstdg.ai
```

---

## 八、 第五步：日常一键拉起与端到端联调测试

为了日常使用省心，我们已为你写好了一键总控脚本 [`serve/start_all.sh`](file:///C:/Users/14437/Desktop/FPGA_SocChina_2026/agent/serve/start_all.sh)。

### 8.1 日常一键拉起
下次开机进入 JupyterLab 终端后，仅需一条命令：
```bash
cd /workspace/agent && chmod +x serve/start_all.sh && ./serve/start_all.sh
```
该脚本会自动检测并拉起 vLLM、拉起 `serve_api.py` 并建立公网穿透！

### 8.2 全链路自测命令
在本地电脑终端（PowerShell）或云端终端，执行自测：

```bash
# 1. 健康检查验证（必须返回 ready: true, track: rtl）
curl -H "Authorization: Bearer my_secret_token_123" https://rc-xxxxxx.radeon.firstdg.ai/v1/health

# 2. 投题自测（模拟赛事方下发一道 8 位计数器设计题）
curl -X POST https://rc-xxxxxx.radeon.firstdg.ai/v1/solve \
  -H "Authorization: Bearer my_secret_token_123" \
  -H "Content-Type: application/json" \
  -d '{
    "task_id": "test_popcount",
    "mode": "agent",
    "prompt": "实现一个 8 位累加器 TopModule，高电平同步复位",
    "interface": "",
    "deadline_s": 120
  }'
```
当返回的 JSON 中带有完整的 `solution`（包含 `module TopModule` 的 Verilog 源码）和完整的 `trace`（工具调用日志）时，表明**整套上云与评测架构彻底打通**！

---

## 九、 开发期“混合模式”与评测期“全栈模式”

在整个备赛周期中，推荐灵活使用以下两种模式：

### 模式 A：敏捷开发混合模式（日常本地题集刷题推荐）
- **云端**：作为你的专用 32B 大模型算力池（运行 ROCm vLLM，并通过 `rc-tunnel --port 8000` 映射）；
- **本地**：运行智能体控制流与本地安装好的 Vivado 2026.1（`D:/Application/Xilinx/2026.1/Vivado/bin`）；
- **连接方式**：将本地 `agent/.env` 的 `LLM_BASE_URL` 改为云端隧道地址；
- **一键运行**：本地根目录下直接运行 `run_local_vivado.bat Prob001_zero` 或 `run_local_vivado.bat --limit 5`；
- **详尽操作指南**：请查阅专门编写的 [docs/LOCAL_CLOUD_WORKFLOW.md](LOCAL_CLOUD_WORKFLOW.md)。
- **优势**：本地随时用 IDE 修改提示词、修改工具编排，本地 Vivado 秒级跑 L1 编译、L2 逐拍比对和 L3 综合判定，支持报错自修复，无需来回上传文件，体验极其流畅！

### 模式 B：官方评测全栈模式（提交日/联调日）
- 按照本文第三至七步，整套智能体源码和推理栈均置于云端；
- 通过 `rc-tunnel` 将 7860 端口暴露给赛事方投题系统，等待官方自动化判卷。

---

## 十、 常见故障与实战避坑排查表 (Troubleshooting & FAQ)

以下汇总了在 AMD Radeon Cloud 部署与调试过程中最具代表性的实操问题：

| 症状 / 用户提问 / 报错 | 产生根因 | 官方永久解决方案 |
| :--- | :--- | :--- |
| **“我每次开机都要 pip install，不能保存到 workspace 吗？”** | 默认 `pip install` 装在系统的 `/root/.local` 或 `/usr/local` 路径。实例销毁重开时，**只有 `/workspace` 挂载卷会保留**，系统根目录都会重置。 | **在 `/workspace` 创建虚拟环境**：<br>`python3 -m venv --system-site-packages /workspace/venv`<br>`source /workspace/venv/bin/activate`<br>`pip install -r /workspace/agent/requirements.txt`<br>以后开机只需执行 `source /workspace/venv/bin/activate`（或写入 `~/.bashrc`），依赖终身永久保存，再也不用重复下载！ |
| **“创建实例几分钟内就会自动销毁，显示 403 forbidden”** | 1. 账号算力积分（Credits）耗尽被平台强制下线；<br>2. 浏览器 Token/Cookie 超时导致 JupyterLab WebSocket 断连；<br>3. 未选 PVC 导致闲置容器被云平台看门狗回收。 | 1. 检查控制台账户算力余额；<br>2. 务必选择 **`Persistent (PVC)`** 存储模式创建实例；<br>3. 若网页报 403，刷新平台主站控制台重新点击进入 JupyterLab。 |
| **磁盘突然爆满 (`No space left on device`)，`du` 查看发现 `17G /workspace/.Trash-0`** | 在 JupyterLab 网页文件列表中**右键删除**大文件或模型时，系统不会物理释放磁盘，而是将文件移入了隐藏的回收站 `/workspace/.Trash-0/`！ | 在终端执行以下命令彻底清空回收站：<br>`rm -rf /workspace/.Trash-0/*`<br>瞬间腾出几十 GB 磁盘空间。 |
| **vLLM 启动报 `ModuleNotFoundError: No module named 'vllm'`** | 平台镜像将 ROCm 编译的专用 vLLM 装在 `/opt/venv/bin/vllm`，而默认的 Python 路径未指向该环境。 | 我们更新后的 `serve/vllm.sh` 已支持自动探测 `/opt/venv/bin/vllm`。<br>若手动创建环境，使用 `python3 -m venv --system-site-packages /workspace/venv` 即可自动继承 `/opt/venv`。 |
| **“为什么感觉基线写得更对？（代码眼熟但仿真挂掉）”** | 裸大模型（基线）习惯性幻觉写出课本式的异步复位 `always @(posedge clk or posedge reset)`。<br>当题目明确要求 **synchronously**（同步复位）时，必须写 `always_ff @(posedge clk)`。 | 裸大模型因异步复位导致波形提前清零，在 Vivado `xsim` 逐拍仿真中会被判定为 0 分。<br>Agent 通过第一步契约锁定，强制生成同步复位，才能 100% 达成 `pass`。 |
| `bash: unzip: command not found` | 容器基础镜像精简，缺少 unzip 命令行工具 | 使用 Python 原生解压：<br>`python3 -m zipfile -e <zip> <target>` |
| 无法通过公网 URL 访问 7860 端口 | 服务错误绑定了 `0.0.0.0` | `serve_api.py` 必须严格绑定 `127.0.0.1`，平台穿透只劫持环回口 |
| vLLM 启动报 `CUDA/HIP Out of Memory` | 显存利用率过高或未启用量化 | 确保使用 AWQ 权重，并设置 `--gpu-memory-utilization 0.88`、`--max-model-len 16384` |
| vLLM 启动后卡死在初始化阶段 | 触发了跨卡张量并行（无 XGMI 死锁） | 启动脚本强制声明 `export HIP_VISIBLE_DEVICES=0` 单卡运行 |
| 重启实例后 `/workspace` 文件消失 | 启动实例时未开启持久化 PVC 卷 | 必须在创建模板或自定义启动时选择 `Persistent (PVC)` 存储模式 |
| `rc-tunnel` 报错端口已被占用 | 上一次隧道未正常关闭 | 执行 `$HOME/.local/bin/rc-tunnel stop` 释放后重试 |

