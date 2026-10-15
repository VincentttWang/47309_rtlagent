# 03. 模型更换与智能体深度定制指南 (Customization & Dev Guide)

> [!NOTE]
> **历史阶段归档提示 (Historical Archive)**：  
> 本手册记录的是 2026 年 9 月早期在 Windows 本地环境下修改 `agent/` 目录中旧版架构的指导说明。  
> **当前竞赛官方基线模型已锁定为 `openai/gpt-oss-20b` (MXFP4)**：  
> 👉 **模型切换与运行时参数配置请查阅：[GPT-OSS 20B 切换与显存配置说明](gptoss_switch_20261015.md)** 与 **[官方服务器全链路移植手册](04_SERVER_END_TO_END_MIGRATION_AND_VERIFICATION.md)**。

本文档面向进行算法迭代、Prompt 调优以及需要更换底座大模型的团队成员。

---

## 一、 核心代码目录与模块职责

整个 Agent 系统采用松耦合架构，修改特定模块不会影响整体流水线：

```
agent/
├── .env                       # 【环境配置文件】大模型地址、API Key、Vivado 路径
├── agent/
│   ├── config.py              # 全局配置类 (RunConfig)，读取 .env 参数
│   ├── llm.py                 # 大模型通信客户端（基于标准 OpenAI 兼容接口）
│   ├── pipeline.py            # 单题求解、迭代自修复 (Self-Repair) 主控制流
│   ├── verify.py              # 仿真验证调度器
│   └── vivado_verify.py       # Vivado 四级联动验证 (xvlog -> xelab -> xsim -> synth_design)
├── understand/
│   ├── contract.py            # 形式化行为契约提取核心（抽取端口、时钟沿、同步复位、状态机语义）
│   └── syntax.py              # 语法规则与 AST 静态分析
└── tools/
    ├── check_local_env.py     # 环境与模型连通性一键诊断脚本
    ├── evaluate_batch_resumable.py # 离线多进程批量评测引擎 (支持 -Workers 并发)
    └── generate_report.py     # 自动生成消融对比科研报告
```

---

## 二、 如何更换不同的底座大模型 (Switching LLMs)

本项目采用**标准 OpenAI 兼容协议（OpenAI-compatible API）**，支持无缝切换任何大模型。

### 场景 1：切换为其他云端开源模型（如 Qwen2.5-Coder-14B 或 DeepSeek）
若在云端想要测试其他模型参数（如 14B 或其他开源权重）：
1. **云端启动对应模型**：
   ```bash
   nohup vllm serve /workspace/models/<Your-New-Model-Path> \
     --host 0.0.0.0 --port 8000 \
     --gpu-memory-utilization 0.90 \
     --trust-remote-code > /workspace/vllm.log 2>&1 &
   ```
2. **本地修改配置文件 `agent/.env`**：
   ```ini
   LLM_BASE_URL=http://localhost:8000/v1
   LLM_API_KEY=EMPTY
   LLM_MODEL=/workspace/models/<Your-New-Model-Path>   # 填写云端实际加载的模型路径或名称
   ```

### 场景 2：切换为本地电脑部署的小模型（如本地 Ollama）
若想在本地离线单机跑轻量级模型（如通过 Ollama 跑 `qwen2.5-coder:14b`）：
1. 本地启动 Ollama 服务并拉取模型：
   ```bash
   ollama run qwen2.5-coder:14b
   ```
2. 修改 `agent/.env`：
   ```ini
   LLM_BASE_URL=http://localhost:11434/v1
   LLM_API_KEY=ollama
   LLM_MODEL=qwen2.5-coder:14b
   ```

### 场景 3：切换为商用公网 API（如 DeepSeek 官方 API）
若想测试商用 API 的性能：
1. 修改 `agent/.env`：
   ```ini
   LLM_BASE_URL=https://api.deepseek.com/v1
   LLM_API_KEY=sk-xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx
   LLM_MODEL=deepseek-coder
   ```

### 验证新模型是否生效：
在本地终端执行：
```powershell
python agent/tools/check_local_env.py
```
若屏幕显示 `[OK] 大模型推理连通性正常`，说明新模型已经装配就绪！

---

## 三、 如何修改 Agent 核心逻辑并重新生效 (Modifying Agent Logic)

本项目为**纯 Python 动态解释架构，无需任何编译、打包或重启**。修改代码后保存文件，下一次执行生成或评测时**自动实时生效**。

### 1. 修改/增强形式化行为契约（Contract Rules）
* **核心文件**：[agent/understand/contract.py](file:///C:/Users/14437/Desktop/FPGA_SocChina_2026/agent/understand/contract.py)
* **典型修改场景**：
  * **增强同步复位识别**：若发现某些题目的复位描述被漏判，可在 `extract_reset_type()` 函数中补充自然语言关键词匹配规则；
  * **增加状态机守卫规则**：在 `BehaviorContract` 数据结构中新增字段（例如 `default_state_safe`），约束所有 FSM 必须显式声明安全复位态。

### 2. 修改代码生成 Prompt 与 SystemVerilog 规则守卫
* **核心文件**：[agent/agent/cli.py](file:///C:/Users/14437/Desktop/FPGA_SocChina_2026/agent/agent/cli.py)
* **典型修改场景**：
  * **优化 SystemVerilog 代码风格**：在 Prompt 模板中强化 IEEE 1800 语法指示，例如强制禁止使用经典 Verilog 的 `reg`/`wire`，全部改用现代 `logic`，强制将时序块规范为 `always_ff @(posedge clk)`，组合逻辑规范为 `always_comb`。

### 3. 调整 Vivado 自动纠错（Self-Repair Loop）轮数
* **核心文件**：[agent/agent/pipeline.py](file:///C:/Users/14437/Desktop/FPGA_SocChina_2026/agent/agent/pipeline.py)
* **典型修改场景**：
  * 默认自修复轮数为 0（Zero-shot 直出）。若需开启自适应纠错，在调用脚本时指定 `--repair 2`，或在 `pipeline.py` 的 `solve()` 函数中调整最大反思轮数 `max_repair_rounds`。

### 4. 即时验证修改效果（单题沙盒测试）
修改完 Python 逻辑后，直接对典型题目运行单题验证：
```powershell
# 测试 D 触发器同步复位修复效果
.\run_local_vivado.ps1 Prob041_dff8r

# 测试 1000 进制分频计数器
.\run_local_vivado.ps1 Prob037_review2015_count1k
```
终端会实时显示抽取的行为契约 JSON、模型生成的最新 SV 源码，以及 Vivado 的逐拍比对结果。

---

## 四、 Vivado 仿真与综合参数微调 (EDA Tuning)

如需对齐不同比赛规则或不同 FPGA 目标芯片，可在 [agent/agent/vivado_verify.py](file:///C:/Users/14437/Desktop/FPGA_SocChina_2026/agent/agent/vivado_verify.py) 顶部直接修改以下常量：

```python
# 1. 目标芯片型号（默认对齐 AMD Zynq UltraScale+）
PART = "xczu3eg-sbva484-1-e"

# 2. 综合时钟约束周期（默认 5.0 ns，对应 200 MHz 严苛时序）
CLOCK_PERIOD_NS = 5.0

# 3. 仿真与综合超时控制（秒）
TIMEOUT = 120          # xvlog/xsim 超时时间
SYNTH_TIMEOUT = 900    # synth_design 芯片网表综合最长耗时
```

修改后无需做任何配置迁移，下一次运行评测时将自动应用全新时序与器件约束！
