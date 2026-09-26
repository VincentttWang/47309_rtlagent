# FPGA_SocChina_2026 · RTL Agent 核心引擎与评测流水线

本项目为 **FPGA_SocChina_2026** 项目在 2026 全国大学生嵌入式芯片与系统设计竞赛 FPGA 赛道（AMD）—— 赛题 3.1 RTL Track 的核心算法与运行载体。

---

## 模块结构

```
agent/
├── run.sh                  # 官方单题评测入口 (走智能体与技能包)
├── run_baseline.sh         # 官方单题评测入口 (基线直出，用于计量模型增益)
├── requirements.txt        # Python 核心运行依赖
├── agent/                  # 智能体控制流
│   ├── config.py           #   全模块运行与模型配置参数
│   ├── llm.py              #   大模型通信出口 (OpenAI 协议兼容 + 轮询重试)
│   ├── prompts.py          #   契约提取、RTL 写码、代码自愈提示词模板
│   ├── pipeline.py         #   核心两步求解流程 (契约理解 -> 写码 -> 校验自愈)
│   ├── runner.py           #   多进程/多线程批量并发与报表统计
│   ├── verify.py           #   校验调度器 (支持 iverilog 与 vivado 双后端)
│   └── vivado_verify.py    #   赛题正式判定口径 (xvlog+xsim+synth_design 三级闭环)
├── understand/             # 硬件规格契约提取与守卫审计流水线
├── serve/                  # 在线服务接入层 (vllm.sh, serve_api.py, start_all.sh)
├── eval/                   # 契约打分与自动化基准工具
└── tools/                  # 辅助工具 (check_local_env.py, pack_cloud.py)
```

---

## 运行方式

### 1. 竞赛官方评测契约调用
当评测系统调用时，脚本支持按官方目录协议输入输出：
```bash
# 智能体路径
./run.sh <input_dir> <output_dir>

# 基线路径
./run_baseline.sh <input_dir> <output_dir>
```
运行后将在 `<output_dir>` 目录下产出 `solution.v` 与 `trace.jsonl`。

### 2. 本地开发与批量测试调用
在 `agent` 目录下执行命令行工具：
```bash
# 单题测试 (带 Vivado 实时三级校验与 2 轮自修复)
python -m agent.cli --problem Prob001_zero --verify --verify-backend vivado --repair 2

# 批量测试前 10 题
python -m agent.cli --all --limit 10 --verify --verify-backend vivado

# 极速轻量测试 (使用 iverilog 前两级近似)
python -m agent.cli --problem Prob001_zero --verify --verify-backend iverilog
```

---

## 验证与自修复机制

校验后端支持在 `.env` 中通过 `VERIFY_BACKEND` 配置：
* **`vivado`（推荐）**：赛题正式判定口径。
  - 第一级：`xvlog --sv` + `xelab` 编译细化；
  - 第二级：`xsim` 逐拍时钟仿真比对（比对 `_ref.sv` Golden Model）；
  - 第三级：`synth_design`（器件 `xczu3eg-sbva484-1-e`，5ns 时钟约束综合）。
* **`iverilog`（开发期秒级快筛）**：通过 `iverilog -g2012` 与 `vvp` 快速比对输出失配数。
