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
5. [阶段二：Vivado 2026.1 License 授权激活与避坑须知](#五-阶段二vivado-20261-license-授权激活与避坑须知)
6. [阶段三：GPT-OSS 20B 模型持久化与 vLLM 推理服务](#六-阶段三gpt-oss-20b-模型持久化与-vllm-推理服务)
7. [阶段四：官方 Baseline 批量求解与基准分确立](#七-阶段四官方-baseline-批量求解与基准分确立)
8. [阶段五：Agent 自动化闭环求解与单题耗时控制 (含10分代价项优化)](#八-阶段五agent-自动化闭环求解与单题耗时控制-含10分代价项优化)
9. [阶段六：官方评测分级、成绩汇总与 Markdown 报告导出](#九-阶段六官方评测分级成绩汇总与-markdown-报告导出)
10. [阶段七：常驻服务暴露与官方投题对接 (10月31日)](#十-阶段七常驻服务暴露与官方投题对接-10月31日)
11. [高频雷区与故障应急排障 (FAQ)](#十一-高频雷区与故障应急排障-faq)

---

## 一、 官方核心规则与环境红线速查

在服务器进行任何调试前，务必严格遵守官方最新技术契约（`API_CONTRACT.md` 与 `SUBMISSION.md`）：

| 约束项 | 官方指标与硬性红线 | 方案对应实现与避坑策略 |
| :--- | :--- | :--- |
| **单题耗时红线** | **请求携带 `deadline_s`（基准 360 秒）**，超时 +20s 强杀记 **L0 (0分)**。 | 限制 `AGENT_MAX_ROUNDS=2`、`FPGA_DEADLINE_S=300`，倒计时前主动写入最优候选，绝不超 360 秒。 |
| **显存红线** | **单卡 32GB 物理显存**，严禁跨卡，超出即 L0。 | 使用 `openai/gpt-oss-20b` (MXFP4)，显存常驻仅 ~13GB，vLLM 显存分配率控制在安全预算内，预留足量 KV Cache。 |
| **Vivado 授权** | **`xsim` 仿真与综合需要独立的席位授权**。 | 统一配置 `/workspace/Xilinx.lic`，针对新容器网卡 MAC 激活，杜绝 `LICENSE_ERROR`。 |
| **Vivado 布局** | **`/tools/Xilinx/2026.1/Vivado`**。 | 严禁硬编码旧版路径，统一读取 `$XILINX_VIVADO`，`xelab` 必须带 `-timescale 1ps/1ps`。 |
| **存储划分** | `/workspace` 为网络 NFS，高频 IO 极慢且有配额限制。 | 模型持久化存放于 `/workspace/models`；EDA 仿真临时文件强制落在本地 SSD **`EDA_TMP=/tmp/eda`**。 |
| **题面契约** | RTL 评测集中的 **`interface.txt` 为恒空串**。 | 智能体直接从 `prompt.txt` 结构化提取端口列表、位宽与时序契约。 |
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
│   │   ├── serve/                <--- 推理服务启动脚本 (start.sh, vllm.sh)
│   │   ├── scripts/              <--- 统一流水线 (bench.py)、8进程判级与报告导出套件
│   │   └── tools/                <--- 辅助运维与自动抢占工具集
│   │
│   ├── Xilinx.lic                <--- 【核心】Vivado 2026.1 节点锁定许可证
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
3. **安装与使用须知**：
   - **必选设置**：在 Chrome 扩展管理页 `chrome://extensions/` 中，进入 Tampermonkey 详情，必须勾选 **“允许用户脚本 (Allow User Scripts)”** 与开启 **“开发者模式”**；
   - 打开 [AMD Radeon Cloud 实例列表页](https://developer.amd.com.cn/radeon/profile) 点击 **【⚡ 立即启动自动抢占】** 即可。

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

---

## 五、 阶段二：Vivado 2026.1 License 授权激活与避坑须知

### 1. 为什么必须配置 Xilinx License？
- 在 Vivado 2026.1 工具链中，`xvlog` 与 `xelab`（L1 语法编译）属于免费基础工具，无需授权席位；
- **但是 `xsim`（L2 仿真比对）与 `synth_design`（L3 逻辑综合）强制要求有效的席位授权 (Seat)**；
- 如果缺少授权，`xsim` 会在没有错误提示的情况下静默退出 0，但无法产出比对波形。官方评测判题机会明确识别为：  
  `[xsim 未能签出 Simulator 授权，本次判定无效]` (`LICENSE_ERROR`)，使得整道题目无法计入 L2/L3 有效分！

### 2. 核心坑点：为什么昨天配好的授权，今天开机又失效了？
- **Node-Locked 机制**：Xilinx 官网申请的免费许可证（WebPACK / Evaluation）是**绑定网卡物理 MAC 地址（Host ID）**的；
- **容器虚拟网卡动态变动**：AMD Radeon Cloud 底层基于 Kubernetes 调度。每次重新抢占实例或容器重新拉起时，分配给容器的虚拟网卡 `eth0` 的 **MAC 地址是随机生成并且变化的**；
- 昨天生成的 `Xilinx.lic` 绑定了旧容器的 MAC，新容器启动后当前 MAC 与证书不符，FlexLM 立即校验失败！

### 3. 一分钟极速申请与更新流程

1. **在云端终端获取当前新容器的 12 位网卡 MAC 地址**：
   ```bash
   cat /sys/class/net/eth0/address 2>/dev/null | tr -d ':'
   ```
   *（将终端输出的 12 位字符复制，例如 `02420a050a0c`）*

2. **登录 Xilinx 官网生成新许可证**：
   - 登录 [Xilinx Product Licensing 页面](https://www.xilinx.com/getlicense)；
   - 勾选免费的 Vivado WebPACK / Evaluation 证书；
   - 在 **Host ID Type** 选择 **`Ethernet MAC`**；
   - 在 **Host ID Value** 粘贴第一步查出来的 12 位新 MAC 地址，点击生成并下载 `Xilinx.lic`。

3. **上传覆盖并生效**：
   - 打开云端 JupyterLab，直接把新的 `Xilinx.lic` 拖拽上传覆盖到 `/workspace/Xilinx.lic`；
   - 项目脚本已内置自动探测逻辑，`env.sh` 中也已关联 `export XILINXD_LICENSE_FILE=/workspace/Xilinx.lic`。

4. **5 秒极速验证命令**：
   ```bash
   source /workspace/FPGA_SocChina_2026/env.sh
   python3 docs/rtlagent2026_official/selftest/judge.py \
       --task docs/rtlagent2026_official/tasks/ex01_popcount8 \
       --solution docs/rtlagent2026_official/tasks/ex01_popcount8/reference/solution.sv
   ```
   只要终端末尾输出 **`L3 CMS coeff=1.0`** 且无任何 `LICENSE_ERROR`，即代表当前实例的 L2 仿真与 L3 综合权限已全部就绪！

---

## 六、 阶段三：GPT-OSS 20B 模型持久化与 vLLM 推理服务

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

## 七、 阶段四：官方 Baseline 批量求解与基准分确立

官方基线用于确立对照组成绩。在全量有效题集（排除官方确认缺陷的 11 道题目，共 145 题）上执行：

### 1. 运行批量 Baseline 生成与 8 进程并发判级
```bash
cd /workspace/FPGA_SocChina_2026
source env.sh

# 统一运行器：批量直出 145 题并开启 8 进程极速判级 (默认输出至 runs/baseline_all/)
python3 scripts/bench.py --mode baseline --all --grade --workers 8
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

## 八、 阶段五：Agent 自动化闭环求解与单题耗时控制 (含10分代价项分析)

### 1. 比赛单题耗时要求与代价项（满分 10 分）红线
- **硬性超时强杀**：官方投题协议带有 `deadline_s: 360`（6 分钟），若在 380 秒内未返回结果，赛事方直接发送 `SIGKILL` 强杀并**按 L0 (0分) 计**！
- **代价项打分 (10分)**：$$\text{Score}_{cost} = 10 \times \min\left(\frac{\text{基准时长}}{\text{实测时长}}, 1\right)$$
- **当前环境默认配置（保持 WYH 原始基准设定）**：
  - `env.sh` 中默认保持原始参数：`FPGA_DEADLINE_S="360"`、`AGENT_MAX_ROUNDS="4"`、`AGENT_MAX_TOKENS="4096"`、`PLANNING_MAX_TOKENS="4096"`。
- **后续负责 Agent 同学可参考的耗时优化建议**：
  - 若实测遇到复杂题自修复耗时逼近 360 秒红线，可评估微调自修复轮数（如 `AGENT_MAX_ROUNDS=2`）和精简思考 Token 预算（如 `AGENT_MAX_TOKENS=2048`），在维持高 L3 通过率的前提下缩短平均运行时间，从而提升代价项得分。

### 2. 启动统一运行器 (按需选择单题或全量)
通过 `scripts/bench.py` 灵活调度 Agent：
```bash
cd /workspace/FPGA_SocChina_2026
source env.sh

# 模式 A：单题验证 (例如测试第 38 题并立即用 Vivado 判级)
python3 scripts/bench.py --mode agent --task 38 --grade

# 模式 B：全量 145 题 + 边生成边流式实时判级
nohup python3 scripts/bench.py --mode agent --all --grade --stream --workers 8 > /tmp/agent_pipeline.log 2>&1 &

# 模式 C：全自动无人值守闭环流水线 (等待 Baseline -> 运行 Agent -> 实时评测 -> 导出终局对比报告)
nohup python3 scripts/bench.py --mode auto --workers 8 > /tmp/bench_auto.log 2>&1 &

# 实时查看进度日志
tail -f /tmp/agent_pipeline.log
```

---

## 九、 阶段六：官方评测分级、成绩汇总与 Markdown 报告导出

评测完成后，使用官方汇总工具计算最终分值，并一键导出团队报告：

### 1. 一键导出精美 Markdown 对比报告
```bash
cd /workspace/FPGA_SocChina_2026

# 运行报告导出工具
python3 scripts/export_experiment_report.py

# 提交推送到 GitHub，团队全员免登录随时查看
git add docs/EXPERIMENT_REPORT.md
git commit -m "docs: sync latest benchmark evaluation report"
git push origin main
```

### 2. 官方计分标准（对齐 Commit `9df1767`）

1. **单题等级与系数**：
   - **L0 (未通过)**：系数 `0.0`
   - **L1 (语法编译通过)**：`xvlog` + `xelab` 通过，系数 `0.2`
   - **L2 (仿真时钟逐拍比对无失配)**：`xsim` 100 采样无误差（`0/100 匹配`），系数 `0.7`
   - **L3 (目标器件逻辑综合通过)**：`synth_design` 5ns 时钟约束通过，系数 `1.0`

2. **能力项得分 (30 分制)**：
   $$\text{Pass@1} = \frac{1}{145} \sum_{i=1}^{145} \text{Coeff}_i, \quad S_{cap} = \text{Pass@1} \times 30.0$$

3. **归一化算法增益得分 (40 分制)**：
   $$g = \frac{p_{agent} - p_{baseline}}{1 - p_{baseline}} = \frac{p_{agent} - 0.8299}{0.1701}$$
   - 当增益 $g \ge 0.60$ 时，增益得分拿满 **40.0 分**；
   - **总分** = 能力得分 $S_{cap}$ (30分) + 增益得分 $S_{gain}$ (40分) + 代价得分 $S_{cost}$ (10分)。

---

## 十、 阶段七：常驻服务暴露与官方投题对接 (官方 47309 队标准指南)

> 详细配置与单题联调说明请参阅专项手册：[官方投题服务与公网隧道配置测通手册](OFFICIAL_SUBMISSION_AND_TUNNEL_GUIDE.md)。

正式评测采用远程异步投题：队伍在 AMD Radeon Cloud 实例上守住 `127.0.0.1:7860` 端口，经平台 `rc-tunnel` 反向隧道对外暴露，赛事方从外部通过 HTTP POST 下发题目并轮询提取 Verilog 产物。

### 1. 持久化写入本队令牌 (Token)
在云端实例终端执行（`/workspace` 为持久卷，重启后配置不丢）：
```bash
echo 'export FPGACHINA_TOKEN=fc26_45f3ecb17e1cf7b65e3d2feafbffdd0e' >> /workspace/env.sh
source /workspace/env.sh
```

### 2. 启动常驻服务（顺序红线：必须先起服务，再暴露端口）
使用 `setsid` 后台会话隔离启动推理后端与 7860 投题 API，严禁在会被关闭的前台终端或 Notebook 中启动：
```bash
cd /workspace/FPGA_SocChina_2026
source /workspace/env.sh
source env.sh

# 一键后台启动 vLLM 与 official_api
./serve/start.sh
```

### 3. 本地健康检查验证
```bash
# ① 未授权访问拦截测试 (必须返回 401)
curl -s -o /dev/null -w "%{http_code}\n" --noproxy '*' http://127.0.0.1:7860/v1/health

# ② 携带 Token 测试 (返回 ready: true 且 track: rtl)
curl -H "Authorization: Bearer fc26_45f3ecb17e1cf7b65e3d2feafbffdd0e" http://127.0.0.1:7860/v1/health
```

### 4. 安装隧道工具并暴露公网端口 (官方原生命令)
每次 AMD Radeon 云端实例重启后都要重新安装：
```bash
/var/run/secrets/frp-self-service/install
env -u http_proxy -u https_proxy -u HTTP_PROXY -u HTTPS_PROXY \
  "$HOME/.local/bin/rc-tunnel" expose --port 7860
sleep 15; "$HOME/.local/bin/rc-tunnel" status
```
- 控制台输出的 `URL: https://rc-xxxx.radeon.firstdg.ai` 即为公网网址，`Status` 必须为 `active`。

### 5. 从外部个人电脑进行整体验证
在队伍个人电脑（非云端实例）终端中执行：
- Windows PowerShell 环境**必须运行 `curl.exe`**（避免被映射为 `Invoke-WebRequest` 报错）：
```powershell
curl.exe -H "Authorization: Bearer fc26_45f3ecb17e1cf7b65e3d2feafbffdd0e" <你们的公网网址>/v1/health
```
- 返回中包含 `"ready": true` 且 `"track": "rtl"`、`"model": "gpt-oss-20b"` 即代表全链路彻底测通！

### 6. 更换实例与断线异常处置 (SOP)
- **如果更换实例或实例重启**：`/workspace` 上的数据和 Token 仍在，但内存进程与隧道工具已重置。必须按顺序：1. `source /workspace/env.sh`；2. `./serve/start.sh`；3. 重新运行 `/var/run/secrets/frp-self-service/install` 与 `rc-tunnel expose --port 7860` 暴露新网址。
- **如果服务中断约 1 分钟**：平台会自动收回隧道导致原网址失效，且不会自动重连。必须先重新后台拉起 7860 服务（`setsid python3 -m fpga_agent.official_api > /tmp/fpga-agent-serve/api.log 2>&1 </dev/null &`），再重新执行 `rc-tunnel expose` 获得新网址。
- **公网网址报送**：官方下周另行通知报送渠道，当前测试测通后无需报送。

---

## 十一、 高频雷区与故障应急排障 (FAQ)

### Q1: `[xsim 未能签出 Simulator 授权，本次判定无效]`？
- **原因**：云端容器实例重建后，虚拟网卡 MAC 发生了变动，导致 `/workspace/Xilinx.lic` 绑定的 HostID 失配。
- **解法**：运行 `cat /sys/class/net/eth0/address | tr -d ':'`，用输出的 12 位新 MAC 在 Xilinx 官网重新生成一份免费 License，覆盖到 `/workspace/Xilinx.lic` 即可（详见第五节）。

### Q2: `git pull` 提示 `overwritten by merge: scripts/...` 导致更新中断？
- **原因**：Linux 环境下文件执行权限变动（`chmod +x`）或本地生成了同名冲突文件。
- **解法**：
  ```bash
  git config core.fileMode false
  git checkout -- .
  git pull origin main
  ```

### Q3: Agent 单题运行很慢，甚至超过 5~6 分钟？
- **原因**：大模型思考 Token 预算过大，或自修复轮数过多并在每轮都触发了耗时极长的 Vivado 逻辑综合。
- **解法**：在 `env.sh` 中设置 `export AGENT_MAX_ROUNDS=2` 与 `export AGENT_MAX_TOKENS=2048`，将单题耗时控制在 1~2 分钟以内。

### Q4: 评测中出现 `0/100 匹配(通过)` 是什么意思？
- **说明**：这是官方 `judge.py` 的格式化输出，分母为采样时钟周期数（100 个周期），分子为**失配周期数（Mismatches）**。`0/100 匹配` 意为 **0 个周期失配，100% 仿真完全一致**，代表仿真测试**通过**！

### Q5: 抢占助手刷新网页后未自动弹出或继续运行？
- **解法**：进入 `chrome://extensions/` -> 点击 Tampermonkey **详细信息** -> 开启 **“允许用户脚本 (Allow User Scripts)”** 开关，并确保开启右上角 **“开发者模式”**。
