# 04. 官方云端服务器全链路操作、持久化部署与验证规范总手册

> **更新时间**：2026-10-16  
> **适用环境**：AMD Radeon Cloud 32GB 单卡环境（ROCm 10.0 + PyTorch 2.12 + vLLM 0.27 + Vivado 2026.1）  
> **官方基线规范**：全面对齐赛事官方最新标准（Commit `9df1767`）  
> **核心模型**：`openai/gpt-oss-20b` (MXFP4) 硬件加速量化模型  
> **存储架构**：`/workspace` 永久卷挂载（持久化保存模型与核心代码） + `/tmp/eda` 节点高速 SSD 隔离临时盘  

---

## 目录
1. [官方核心规则与环境红线速查](#一-官方核心规则与环境红线速查)
2. [服务器存储规划与目录拓扑](#二-服务器存储规划与目录拓扑)
3. [阶段零：AMD 云端算力自动抢占 (Auto Preemption)](#三-阶段零amd-云端算力自动抢占-auto-preemption)
4. [阶段一：云端环境初始化与 Git 鉴权同步](#四-阶段一云端环境初始化与-git-鉴权同步)
5. [阶段二：GPT-OSS 20B 模型持久化与 vLLM 推理服务](#五-阶段二gpt-oss-20b-模型持久化与-vllm-推理服务)
6. [阶段三：官方 Baseline 批量求解与基准分确立](#六-阶段三官方-baseline-批量求解与基准分确立)
7. [阶段四：Agent 自动化闭环求解与 8 线程极速并发评测](#七-阶段四agent-自动化闭环求解与-8-线程极速并发评测)
8. [阶段五：官方评测分级与算法增益结算](#八-阶段五官方评测分级与算法增益结算)
9. [阶段六：常驻服务暴露与官方投题对接 (10月31日)](#九-阶段六常驻服务暴露与官方投题对接-10月31日)
10. [高频雷区与故障应急排障 (FAQ)](#十-高频雷区与故障应急排障-faq)

---

## 一、 官方核心规则与环境红线速查

在服务器进行任何调试前，务必严格遵守官方最新技术契约（`API_CONTRACT.md` 与 `SUBMISSION.md`）：

| 约束项 | 官方指标与硬性红线 | 方案对应实现与避坑策略 |
| :--- | :--- | :--- |
| **显存红线** | **单卡 32GB 物理显存**，严禁跨卡，超出即 L0。 | 使用 `openai/gpt-oss-20b` (MXFP4)，显存常驻仅 ~13GB，vLLM 显存分配率控制在安全预算内，预留足量 KV Cache。 |
| **Vivado 布局** | **`/tools/Xilinx/2026.1/Vivado`**。 | 严禁硬编码旧版路径，统一读取 `$XILINX_VIVADO`，`xelab` 必须带 `-timescale 1ps/1ps`。 |
| **存储划分** | `/workspace` 为网络 NFS，高频 IO 极慢且有配额限制。 | 模型持久化存放于 `/workspace/models`；EDA 仿真临时文件强制落在本地 SSD **`EDA_TMP=/tmp/eda`**。 |
| **题面契约** | RTL 评测集中的 **`interface.txt` 为恒空串**。 | 智能体直接从 `prompt.txt` 结构化提取端口列表、位宽与时序契约。 |
| **入参独立性** | `./run.sh <task_path> <out_dir>` 必须独立可用。 | 脚本内部自动加载 `source env.sh`，兜底 `MODEL_NAME="gpt-oss-20b"`，防止子进程环境变量缺失。 |
| **评测投题** | 采用**异步 HTTP 投题**（7860 端口），网关 60s 超时截断。 | 服务必须在 1 秒内返回 202 并下发 `job_id`，赛事方每 2 秒轮询一次 `/v1/jobs/<id>`。 |
| **端口规则** | `rc-tunnel` 仅支持暴露单个端口，且服务必须绑 `127.0.0.1`。 | **7860 端口（投题服务）对外暴露**；**8000 端口（推理引擎）严格内网回环，绝不暴露**。 |

---

## 二、 服务器存储规划与目录拓扑

AMD Radeon Cloud 实例具备网络持久化能力，全栈目录划分如下：

```
/
├── workspace/                     <--- 【永久存储 PVC，跨开关机持久保留】
│   ├── FPGA_SocChina_2026/       <--- 本团队参赛核心工程
│   │   ├── env.sh                <--- 环境统一总控 (Vivado/LLM_BASE_URL/EDA_TMP)
│   │   ├── run.sh                <--- 官方 Agent 单题入口
│   │   ├── run_baseline.sh       <--- 官方 Baseline 单题入口
│   │   ├── auto_agent_pipeline.py<--- 自动化流水线总调度 (等待基线/启动Agent/并发评测)
│   │   ├── serve/                <--- 推理服务启动脚本 (start.sh, vllm.sh)
│   │   ├── scripts/              <--- 8 线程并发评测与批量执行套件
│   │   └── tools/                <--- 辅助运维与自动抢占工具集
│   │
│   └── models/                   <--- 预下载的大模型权重 (持久化，开机免下)
│       └── gpt-oss-20b/          <--- openai/gpt-oss-20b MXFP4 权重
│
├── tmp/                           <--- 【节点本地高速 NVMe SSD，临时盘，重启释放】
│   ├── eda/                      <--- Vivado 仿真与综合沙箱隔离区 (EDA_TMP)
│   └── fpga-agent-serve/         <--- vLLM 推理引擎日志与 API 服务日志
│
└── tools/Xilinx/                  <--- 【镜像层只读预装目录】
    └── 2026.1/Vivado/bin/        <--- xvlog, xelab, xsim, vivado
```

---

## 三、 阶段零：AMD 云端算力自动抢占 (Auto Preemption)

当算力紧张、平台频繁提示 `“No available GPU resources in China or Global cluster”` 时，使用项目自带的自动抢占助手：

1. **工具位置**：[`tools/amd_cloud_autolaunch/amd_cloud_autolaunch.user.js`](../tools/amd_cloud_autolaunch/amd_cloud_autolaunch.user.js)
2. **核心机制**：
   - 自动检测并点击 `FPGA_SocChina_vLLM` 容器的 `Launch` 按钮；
   - 监听调度弹窗：若因无资源报错，**自动关闭错误窗口**，清空状态并执行 `location.reload()` 绕过前端调度锁（`window.oneclickCaptcha`）；
   - 页面刷新后利用 `sessionStorage` 记忆状态，3 秒后自动发起下一次 Launch；
   - 抢占成功（状态转为 `Ready` / `Starting`）后**立即停止并播放 Web Audio 庆祝提示音**。
3. **使用方式**：
   - **推荐**：在 Chrome / Edge 安装 Tampermonkey 扩展，添加该脚本，打开 [AMD Radeon Cloud 实例列表页](https://developer.amd.com.cn/radeon/profile) 即可。
   - **备选**：直接在浏览器 F12 控制台（Console）粘贴运行。

---

## 四、 阶段一：云端环境初始化与 Git 鉴权同步

实例启动后，通过 SSH 登录云端节点：

### 1. 配置 Git 访问私有仓库凭证
由于项目为 GitHub 私有仓库，云端无交互终端，必须预置 Personal Access Token (PAT) 避免 403 / 503 报错：

```bash
cd /workspace/FPGA_SocChina_2026

# 忽略 Linux/Windows 文件权限模式变动 (避免 git pull 冲突)
git config core.fileMode false

# 配置带 PAT 的持久化远程仓库地址 (替换实际使用的 PAT)
git remote set-url origin https://VincentttWang:<YOUR_PAT_TOKEN>@github.com/VincentttWang/FPGA_SocChina_2026.git

# 同步最新代码
git checkout -- .
git pull origin main
```

### 2. 检查并清洗脚本权限
确保脚本具备 Linux 可执行权限并清除 Windows 换行符（CRLF）：
```bash
sed -i 's/\r$//' env.sh run.sh run_baseline.sh serve/*.sh scripts/*.sh
chmod +x env.sh run.sh run_baseline.sh serve/*.sh scripts/*.sh
```

### 3. 加载环境总控
```bash
source env.sh
```
终端将输出：
```text
[*] 环境加载完毕: Vivado=/tools/Xilinx/2026.1/Vivado/bin/vivado, 模型后端=http://127.0.0.1:8000/v1, 临时盘=/tmp/eda
```

---

## 五、 阶段二：GPT-OSS 20B 模型持久化与 vLLM 推理服务

### 1. 启动常驻推理服务
项目内置的 `serve/start.sh` 会自动拉起 vLLM 并守护 8000 端口：

```bash
cd /workspace/FPGA_SocChina_2026
./serve/start.sh
```

### 2. 验证模型健康状态
```bash
# 验证模型列表
curl -s http://127.0.0.1:8000/v1/models | jq .

# 快速推理连通性测试
curl -s http://127.0.0.1:8000/v1/chat/completions \
  -H "Content-Type: application/json" \
  -d '{
    "model": "gpt-oss-20b",
    "messages": [{"role": "user", "content": "Write a 1-bit full adder in SystemVerilog"}],
    "max_tokens": 100
  }' | jq .choices[0].message.content
```

---

## 六、 阶段三：官方 Baseline 批量求解与基准分确立

官方基线用于确立对照组成绩。在全量有效题集（排除官方确认缺陷的 11 道题目，共 145 题）上执行：

### 1. 运行单线程批量 Baseline 生成
```bash
cd /workspace/FPGA_SocChina_2026
source env.sh

# 启动批量直出（断点续跑，默认输出至 runs/baseline_all/）
bash scripts/run_batch_baseline.sh
```

### 2. 基线测试基准成绩（已完全实测验证）
当前团队在 `openai/gpt-oss-20b` (MXFP4) 上的基准成绩：
- **有效题目数**：145 题（134 道完整产出代码，11 道已确认官方环境缺陷）
- **L3 (可综合通过数)**：107 题
- **L2 (仿真通过数)**：107 题
- **L1 (语法通过数)**：124 题
- **Baseline Pass@1**：`0.8299`
- **能力分 (满分30.0)**：$S_{cap} = 0.8299 \times 30.0 = \mathbf{24.90}$ 分

---

## 七、 阶段四：Agent 自动化闭环求解与 8 线程极速并发评测

当 Baseline 生成执行期间或完成后，无需人工守候，可以通过全自动化流水线无缝衔接 Agent 生成与评测。

### 方式 A：自动化接力脚本（推荐）
在 tmux 或后台执行 `run_agent_after_baseline.sh`：
```bash
cd /workspace/FPGA_SocChina_2026
source env.sh

# 后台运行自动化接力：监控 baseline 完成 -> 自动启动 agent 生成 -> 伴随 8 线程实时判级
nohup bash scripts/run_agent_after_baseline.sh > /tmp/agent_pipeline.log 2>&1 &

# 实时查看接力进度
tail -f /tmp/agent_pipeline.log
```

### 方式 B：全功能 Python 调度器 (`auto_agent_pipeline.py`)
```bash
python3 auto_agent_pipeline.py \
    --mode auto \
    --workers 8 \
    --tasks-dir tasks_veval \
    --baseline-dir runs/baseline_all \
    --agent-dir runs/agent_all
```

### 极速评测核心机制：8 进程并行 Vivado 判级
由于 AMD Radeon Cloud 实例搭载了 **128 核高规格 AMD EPYC CPU**，单线程跑 Vivado 综合需要 1.5 小时，而使用我们实现的 8 进程独立沙箱判级，仅需 **10~15 分钟**：

```bash
# 单独对已生成的目录开启 8 进程极速判级
python3 scripts/grade_solutions.py \
    --tasks-dir tasks_veval \
    --solutions-dir runs/agent_all \
    --workers 8
```

---

## 八、 阶段五：官方评测分级与算法增益结算

评测完成后，使用官方汇总脚本统计最终分值：

```bash
python3 scripts/summarize_official_baseline.py \
    --baseline-summary runs/baseline_all/summary.json \
    --agent-summary runs/agent_all/summary.json
```

### 官方计分标准（对齐 Commit `9df1767`）

1. **单题等级与系数**：
   - **L0 (未通过)**：系数 `0.0`
   - **L1 (语法编译通过)**：`xvlog` + `xelab` 通过，系数 `0.2`
   - **L2 (仿真时钟逐拍比对无失配)**：`xsim` 100 采样无误差（`0/100 匹配`），系数 `0.7`
   - **L3 (目标器件逻辑综合通过)**：`synth_design` 5ns 时钟约束通过，系数 `1.0`

2. **能力项得分 (30 分制)**：
   $$\text{Pass@1} = \frac{1}{145} \sum_{i=1}^{145} \text{Coeff}_i$$
   $$S_{cap} = \text{Pass@1} \times 30.0$$

3. **归一化算法增益得分 (40 分制)**：
   $$g = \frac{p_{agent} - p_{baseline}}{1 - p_{baseline}} = \frac{p_{agent} - 0.8299}{0.1701}$$
   - 当增益 $g \ge 0.60$ 时，增益得分拿满 **40.0 分**；
   - **总分** = 能力得分 $S_{cap}$ (30分) + 增益得分 $S_{gain}$ (40分)，满分 70.0 分。

---

## 九、 阶段六：常驻服务暴露与官方投题对接 (10月31日)

在正式投题评测日，平台将通过 HTTP 向参赛队伍下发考题：

### 1. 启动官方标准 HTTP API 服务
```bash
cd /workspace/FPGA_SocChina_2026
source env.sh

# 暴露 127.0.0.1:7860
./serve/start_api.sh
```

### 2. 本地健康检查
```bash
curl -s http://127.0.0.1:7860/v1/health | jq .
```
预期返回：`{"status": "healthy", "model": "gpt-oss-20b"}`。

### 3. 配置 rc-tunnel 反向隧道
按照官方规范，将云端内网的 7860 端口映射到公网：
```bash
rc-tunnel --port 7860
```
将控制台打印出的公网 URL 提交至赛事评测系统。

---

## 十、 高频雷区与故障应急排障 (FAQ)

### Q1: `git pull` 提示 `overwritten by merge: scripts/...` 导致更新中断？
- **原因**：Linux 环境下文件执行权限变动（`chmod +x`）或本地生成了同名冲突文件。
- **解法**：
  ```bash
  git config core.fileMode false
  git checkout -- .
  git pull origin main
  ```

### Q2: Agent 运行 0.1 秒即结束，输出 0 字节文件，得分全部为 L0？
- **原因**：在非当前 Shell 环境下拉起 `run.sh` 时，未自动加载 `env.sh` 导致 `MODEL_NAME` 环境变量缺失。
- **解法**：最新工程已在 `run.sh` 首部内置 `source "$ROOT/env.sh" 2>/dev/null || true` 并设置安全兜底 `MODEL_NAME="${MODEL_NAME:-gpt-oss-20b}"`，拉取最新 main 分支即可永久杜绝。

### Q3: 评测中出现 `0/100 匹配(通过)` 是什么意思？
- **说明**：这是官方 `judge.py` 的格式化输出，分母为采样时钟周期数（100 个周期），分子为**失配周期数（Mismatches）**。`0/100 匹配` 意为 **0 个周期失配，100% 仿真完全一致**，代表仿真测试**通过**！

### Q4: Vivado 评测提示 License 缺失？
- **解法**：`env.sh` 中已统一配置：
  ```bash
  export XILINXD_LICENSE_FILE="/workspace/Xilinx.lic"
  ```
  如果容器重启后许可证丢失，执行 `ls -la /workspace/Xilinx.lic` 确认文件存在即可。

### Q5: 抢占助手刷新网页后未自动弹出或继续运行？
- **解法**：
  1. 确认使用的是 Tampermonkey 并且处于“已启用”状态；
  2. 确认在 Chrome 扩展管理中开启了 **“开发者模式”**（Chrome 120+ 强制要求）；
  3. **必须开启“允许用户脚本 (Allow User Scripts)”**：进入 `chrome://extensions/` -> 点击 Tampermonkey **详细信息** -> 开启 **“允许用户脚本”** 开关，否则 Chrome MV3 安全机制会阻止脚本注入；
  4. 抢占助手设计为在发生无资源报错后**等待 3 秒**再自动点击 Launch，以确保网页 DOM 树完全渲染。
