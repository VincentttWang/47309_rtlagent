# 04. 官方服务器全链路移植、持久化部署与验证规范手册

> **更新时间**：2026-10-15  
> **适用目标**：基于赛事官方最新规范（`rtlagent2026_official` 2026-10-15 最新版），将团队在 Windows 本地打磨的 **WYH 智能体闭环体系（混合读题路由 + 紧凑规划行为卡 + Vivado 2026.1 Lint 建议 + 多轮自修复）** 完整迁移至 **AMD Radeon Cloud 官方镜像服务器（ROCm 10.0 + PyTorch 2.12 + vLLM 0.27 + Llamacpp server gfx110x 预编译版 + Vivado 2026.1）**。  
> **核心优势**：结合云端 `/workspace` **永久存储（PVC 挂载，模型持久化免重复下载）**，在单张 32GB 显卡限制下实现高稳定性、低延迟的全闭环自测试、自修复与远程投题应答。

---

## 目录
1. [官方核心规则与环境红线速查](#一-官方核心规则与环境红线速查)
2. [服务器存储与架构规划（永久卷+本地Scratch）](#二-服务器存储与架构规划永久卷本地scratch)
3. [第一步：工作区代码与环境配置](#三-第一步工作区代码与环境配置)
4. [第二步：模型永久化下载与推理栈部署 (32GB 显存精算)](#四-第二步模型永久化下载与推理栈部署-32gb-显存精算)
5. [第三步：常驻服务拉起 (对齐官方 Section 8 契约)](#五-第三步常驻服务拉起-对齐官方-section-8-契约)
6. [第四步：阶梯式全链路闭环验证 (单题 -> 自测 -> 批量)](#六-第四步阶梯式全链路闭环验证-单题---自测---批量)
7. [第五步：正式远程投题服务暴露与 rc-tunnel 配置](#七-第五步正式远程投题服务暴露与-rc-tunnel-配置)
8. [第六步：代码封存、打包导出与 Gitee 提交 (10月31日截止)](#八-第六步代码封存打包导出与-gitee-提交-10月31日截止)
9. [高频雷区与故障应急预案 (FAQ)](#九-高频雷区与故障应急预案-faq)

---

## 一、 官方核心规则与环境红线速查

在服务器操作前，务必牢记官方最新技术契约（`API_CONTRACT.md` 与 `SUBMISSION.md`）中的关键指标：

| 约束项 | 官方指标与硬性红线 | 方案对应实现与避坑策略 |
| :--- | :--- | :--- |
| **显存红线** | **单卡 32GB 物理显存**，严禁跨卡，实测超出计 L0。 | 限制模型总显存利用率（vLLM 设为 0.82~0.85，或使用 Llamacpp 仅占 20GB），留足显存给 KV Cache。 |
| **Vivado 布局** | **`/tools/Xilinx/2026.1/Vivado`**（版本在前，工具在后）。 | 严禁硬编码旧版路径，统一读取 `$XILINX_VIVADO`，`xelab` 必须带 `-timescale 1ps/1ps`。 |
| **存储划分** | `/workspace` 为网络 NFS，小文件性能极差且有配额限制。 | 模型存 `/workspace/models`（永久）；EDA 仿真临时文件强制落在本地盘 **`EDA_TMP=/tmp/eda`**。 |
| **评测投题** | 采用**异步 HTTP 投题**（7860 端口），网关 60s 超时截断。 | 服务必须在 1 秒内返回 202 并下发 `job_id`，赛事方每 2 秒轮询一次 `/v1/jobs/<id>`。 |
| **端口规则** | `rc-tunnel` 仅支持暴露单个端口，且服务必须绑 `127.0.0.1`。 | **7860 端口（投题服务）对外暴露**；**8000 端口（推理引擎）严格内网回环，绝不暴露**。 |
| **题面契约** | RTL 评测集中的 **`interface.txt` 为恒空串**。 | 智能体依赖 `read_router.py` 与文本正则直接从 `prompt.txt` 提取端口、位宽等契约事实。 |
| **进程管理** | 实例 PID 1 为 JupyterLab，不回收孤儿进程。 | 投题服务必须注册为 Child Subreaper（`prctl(36, 1...)`），单题超时杀整组进程组。 |

---

## 二、 服务器存储与架构规划（永久卷+本地Scratch）

平台已支持永久卷挂载，服务器存储划分为以下两个物理区域：

```
/
├── workspace/                     <--- 【永久存储 PVC，跨开机持久保留】
│   ├── FPGA_SocChina_2026/       <--- 参赛方案核心工程代码 (已克隆就绪)
│   └── models/                   <--- 预下载的大模型权重 (永久保留，开机无需再下载！)
│       ├── Qwen2.5-Coder-14B-Instruct-AWQ/
│       └── Qwen2.5-Coder-32B-Instruct-Q4_K_M.gguf
│
├── tmp/                           <--- 【节点本地 SSD，极速 IO，重启释放】
│   ├── eda/                      <--- Vivado 仿真与综合工作区 (EDA_TMP)
│   └── serve-logs/               <--- 服务端后台日志与 trace 临时转储
│
└── tools/Xilinx/                  <--- 【镜像层只读目录】
    └── 2026.1/Vivado/bin/        <--- xvlog, xelab, xsim, vivado
```

---

## 三、 第一步：工作区代码与环境配置

### 1. 确认工作区代码就绪
在服务器 JupyterLab 终端中，代码已经克隆在 `/workspace/FPGA_SocChina_2026/`：

```bash
cd /workspace/FPGA_SocChina_2026
ls -la
```

### 2. 清理 Windows 换行符与权限赋权
Windows 上编辑的文本文件可能带有 `\r`（CRLF），在 Linux 执行会报语法错误，必须清洗：
```bash
cd /workspace/FPGA_SocChina_2026
sed -i 's/\r$//' env.sh run.sh run_baseline.sh serve/*.sh
chmod +x env.sh run.sh run_baseline.sh serve/*.sh
```

### 3. 加载环境总控文件
每次进入终端或调试前，执行一次 `source env.sh`：
```bash
cd /workspace/FPGA_SocChina_2026
source env.sh
```
终端将自动打印：
```text
[*] 环境加载完毕: Vivado=/tools/Xilinx/2026.1/Vivado/bin/vivado, 模型后端=http://127.0.0.1:8000/v1, 临时盘=/tmp/eda
```

---

## 四、 第二步：模型永久化下载与推理栈部署 (32GB 显存精算)

由于 `/workspace` 具备持久化能力，**模型只需下载一次**！

### 1. 建立永久模型存放目录
```bash
mkdir -p /workspace/models
```

### 2. 下载推荐开源模型 (国内 ModelScope 极速通道)
针对单卡 32GB 显存上限，推荐以下两款经过实战验证的模型方案（任选其一）：

#### 方案 A：Qwen2.5-Coder-14B-Instruct-AWQ (搭配 vLLM 0.27)
* 静态显存：约 9.5 GB
* 运行时显存：分配 82% 显存（约 26GB），剩余 6GB 物理余量，高并发推理极度安全。
```bash
python3 -c "import modelscope; modelscope.snapshot_download('Qwen/Qwen2.5-Coder-14B-Instruct-AWQ', cache_dir='/workspace/models')"
# 权重落盘于: /workspace/models/Qwen/Qwen2.5-Coder-14B-Instruct-AWQ
```

#### 方案 B：Qwen2.5-Coder-32B-Instruct Q4_K_M.gguf (搭配官方预编译 Llamacpp server) —— ⭐终极推荐
* 静态显存：约 19.8 GB
* 运行时显存：动态按需申请 KV Cache（约 1.5GB），整卡常驻仅占 21.3GB！
* 优势：**超大 32B 参数的代码推理能力，却仅占用约 21GB 显存**，无 PyTorch 显存碎片，针对 RDNA3（gfx110x）有原生汇编加速。
```bash
# 从 ModelScope 或 HuggingFace 镜像拉取预量化 GGUF
python3 -c "import modelscope; modelscope.snapshot_download('Qwen/Qwen2.5-Coder-32B-Instruct-GGUF', allow_patterns=['*q4_k_m.gguf'], cache_dir='/workspace/models')"
```

---

## 五、 第三步：常驻服务拉起 (对齐官方 Section 8 契约)

官方规定：**`serve/start.sh` 是常驻服务的唯一入口**。该脚本必须满足：
1. 成功就绪返回 0，失败返回非 0；
2. 具有幂等性（重复执行不报错、不重复启动）；
3. 必须通过 `setsid` 脱离父进程组，防止超时杀死子任务时误杀服务。

### 1. 启动并测试常驻推理服务
在终端执行：
```bash
cd /workspace/FPGA_SocChina_2026
./serve/start.sh
```
* 脚本会自动检查 8000 端口服务状态；
* 若未启动，将以后台独立会话（`setsid`）拉起模型，并轮询 `http://127.0.0.1:8000/v1/models` 直至返回 200；
* 启动后台 `/tmp/eda` 孤儿文件自动清理循环（每 10 分钟自动清除超 2 小时的无用目录）；
* 终端输出：`start.sh: 全部常驻服务已启动就绪 (Return 0)`。

### 2. 验证模型健康
```bash
curl http://127.0.0.1:8000/v1/models
```
确认返回 JSON 列表中包含声明的 `MODEL_NAME`。

---

## 六、 第四步：阶梯式全链路闭环验证 (单题 -> 自测 -> 批量)

### 阶段 1：Vivado 2026.1 本地编译/仿真冒烟测试
验证服务器上的 AMD 工具链许可与组件无故障：
```bash
source /workspace/FPGA_SocChina_2026/env.sh

# 检查可执行命令
which xvlog xelab xsim vivado

# 验证版本
xvlog -version
vivado -version
```

### 阶段 2：单题官方 Baseline 验证 (直接直出)
```bash
source /workspace/FPGA_SocChina_2026/env.sh
mkdir -p /tmp/test_out_baseline

./run_baseline.sh docs/rtlagent2026_official/tasks/ex01_popcount8 /tmp/test_out_baseline

# 检查产物 (应包含 solution.v)
ls -lh /tmp/test_out_baseline/solution.v
head -n 20 /tmp/test_out_baseline/solution.v
```

### 阶段 3：单题完整 Agent 验证 (混合读题 + 闭环自修复)
这是检验 WYH 移植核心是否生效的最关键一步：
```bash
source /workspace/FPGA_SocChina_2026/env.sh
mkdir -p /tmp/test_out_agent

./run.sh docs/rtlagent2026_official/tasks/ex01_popcount8 /tmp/test_out_agent

# 检查关键输出
ls -lh /tmp/test_out_agent/
# 必须同时存在 solution.v 与 trace.jsonl
test -s /tmp/test_out_agent/solution.v && echo "[√] solution.v 产出正常"
test -s /tmp/test_out_agent/trace.jsonl && echo "[√] trace.jsonl 审计日志记录正常"

# 查看 trace 中工具调用详情 (应看到 read_routing, lint, xsim 等记录)
cat /tmp/test_out_agent/trace.jsonl
```

### 阶段 4：官方 Selftest 评测沙箱验证
官方提供了标准自测脚本，通过逐拍比对和综合来判定是否能达到 **Level 3 满分**：
```bash
cd /workspace/FPGA_SocChina_2026/docs/rtlagent2026_official/selftest
bash run_selftest.sh
```
观察终端输出，确认样例题目完成：
* `L1 (Compile & Elaborate)` 通过
* `L2 (Simulation Compare)` 逐拍比对 0 Mismatches
* `L3 (Synthesis)` 5ns 时钟网表综合收敛！

---

## 七、 第五步：正式远程投题服务暴露与 rc-tunnel 配置

评测当天（10月31日 10:00 起），赛事方将通过公网 HTTP 向各队发送异步题目。

### 1. 启动 7860 投题接收服务
```bash
cd /workspace/FPGA_SocChina_2026
source env.sh

# 启动官方投题服务 (守 127.0.0.1:7860)
./serve/start_api.sh
```

### 2. 本地测试 `/v1/health` 接口
在另一个终端执行：
```bash
curl -H "Authorization: Bearer $FPGACHINA_TOKEN" http://127.0.0.1:7860/v1/health
```
**严格核对返回数据**：
```json
{
  "ready": true,
  "track": "rtl",
  "model": "qwen-14b-awq",
  "vram_gb": 18.5
}
```
> **⚠️ 致命红线**：`track` 必须严格等于 `"rtl"`！若显示为 `"hls"` 或其他值，赛事方投题机会当场拒投并判 0 分。

### 3. 本地模拟一次异步投题流程
```bash
# 1. 发起投题 (返回 202 与 job_id)
curl -X POST http://127.0.0.1:7860/v1/solve \
  -H "Authorization: Bearer $FPGACHINA_TOKEN" \
  -H "Content-Type: application/json" \
  -d '{
    "task_id": "test_popcount",
    "nonce": "test-nonce-001",
    "mode": "agent",
    "prompt": "实现一个 8 位 popcount 模块 TopModule...",
    "interface": "",
    "deadline_s": 120
  }'

# 2. 查询结果 (将 <job_id> 替换为实际返回的哈希)
curl -H "Authorization: Bearer $FPGACHINA_TOKEN" http://127.0.0.1:7860/v1/jobs/<job_id>
# 初始返回 {"status": "running"}，完成后返回 {"status": "done", "solution": "...", "trace": "..."}
```

### 4. 开启公网隧道（报送赛事方网址）
通过 Radeon Cloud 内置的 `rc-tunnel` 暴露 7860 端口：
```bash
# 安装/更新穿透组件
/var/run/secrets/frp-self-service/install

# 必须带 env -u 绕过实例内部代理
env -u http_proxy -u https_proxy -u HTTP_PROXY -u HTTPS_PROXY \
    "$HOME/.local/bin/rc-tunnel" expose --port 7860

# 查看状态
"$HOME/.local/bin/rc-tunnel" status
```
* 当终端显示 `Status: active` 时，会生成一个公网 URL，例如：`https://rc-abc123xyz.radeon.firstdg.ai`；
* **按赛事方要求，在评测系统或指定表格中提交该公网 URL 和队伍信息**；
* **注意**：重新执行 `expose` 网址会变动，报送后切勿随意重启 `rc-tunnel`！

---

## 八、 第六步：代码封存、打包导出与 Gitee 提交 (10月31日截止)

在 **10月31日 10:00 代码封存** 之前，完成合规版本提交：

### 1. 运行官方导出与校验工具
WYH 编写的 [`scripts/package_official.py`](file:///c:/Users/14437/Desktop/FPGA_SocChina_2026/scripts/package_official.py) 会强制校验 `baseline.py` 和 `run_baseline.sh` 的官方哈希，剔除所有临时缓存与日志：

```bash
cd /workspace/FPGA_SocChina_2026
python3 scripts/package_official.py --team-name <你的队伍编号> --out /workspace/dist
```
* 输出产物为 `/workspace/dist/<你的队伍编号>-agent/`；
* 内含合规验证清单 `package_checksums.json`。

### 2. 提交到 Gitee 私有仓库
1. 在 Gitee 新建**私有仓库**，命名严格遵循：**`<队伍编号>_rtlagent`**（例如 `T042_rtlagent`）；
2. 将导出的代码推送到该 Gitee 私有仓库的 `main`（或 `master`）默认分支；
3. **关键操作**：在 Gitee 仓库的【管理】➜【仓库成员管理】中，添加协作者 **`Vickyiii`**（邮箱：`daisycw@126.com`），授予只读或以上权限；
4. **检查 `model/MODEL.md`**：大模型权重不得上传至 git，必须在 `MODEL.md` 中写明权重的公开可访问下载链接与精确版本 commit 哈希。

---

## 九、 高频雷区与故障应急预案 (FAQ)

### Q1：执行脚本突然闪退，没有任何报错信息？
* **排查**：检查脚本中是否包含了 `set -u`。AMD 官方的 `.settings64-Vitis.sh` 内部引用了未定义的 `MATLABPATH`，在 `set -u` 模式下 Bash 会当场退出。
* **解决**：全局使用 `set -eo pipefail`，严禁加入 `-u`。

### Q2：Vivado 报 License 错误，或仿真直接退出且没有波形匹配信息？
* **原因**：自 Vivado 2026.1 起，`xsim` 仿真与 `synth_design` 综合都需要签出授权 Seat。若拿不到授权，`xsim` 会以返回值 0 退出，但不会输出 `Mismatches` 行。
* **解决**：检查环境变量 `XILINXD_LICENSE_FILE` 或官方提供的浮动授权服务器地址，确保 `vivado -mode batch` 可正常调通。

### Q3：运行多道题后，系统提示 `fork: retry: Resource temporarily unavailable`？
* **原因**：JupyterLab 作为 1 号进程不会回收子进程，退出的 Vivado 变成了僵尸进程（Zombie），最终耗尽系统 PID 配额。
* **解决**：
  1. 确认投题服务是通过 `serve_api.py` 启动的（内部实现了 `prctl(PR_SET_CHILD_SUBREAPER)` 自动回收子进程）；
  2. 运行 `ps -eo stat | grep -c '^Z'` 监控僵尸进程数量，该数值应当稳定不增长。

### Q4：`rc-tunnel` 报 404 或 `start proxy failed`？
* **排查**：查看 `/root/.local/state/rc-tunnel/frpc.log`。
* **解决**：
  1. 确认 7860 端口服务正在运行（`netstat -tlpn | grep 7860`）；
  2. 确认服务是绑定在 `127.0.0.1` 而不是 `0.0.0.0`；
  3. 执行 `pkill -f rc-tunnel` 杀死残留，重新执行 `env -u ... rc-tunnel expose --port 7860`。
