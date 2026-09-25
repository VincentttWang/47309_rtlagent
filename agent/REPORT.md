# 设计报告（REPORT.md）

> 占位骨架，赛后按下列提纲补全。评分项「智能体与技能包的工程质量」权重 20。

## 1. 方案总体架构与设计依据

TODO

## 2. 模型选择的理由

包括曾评估过并放弃的候选及原因。选型要点：单卡 32 GB 显存约束；7B 级可 FP16 直装，32B 级需 4-bit 量化。

TODO

## 3. 智能体设计

- 控制流：读题（Step 1）→ 写代码（Step 2）；修复轮次已预留，待接入编译反馈后启用
- 重试与回退策略：LLM 调用层 tenacity 指数退避（最多 3 次）；题目级失败不影响整批
- 上下文管理方式：系统层（领域约束）/ 任务层（题目原文）/ 历史层（需求规格）三层拼装，见 `agent/agent/prompts.py`

TODO

## 4. 技能包的提炼过程

从哪些失败中总结、如何验证有效。见 `skill/README.md`。

TODO

## 5. 在所选数据集上的实测结果

数据集：VerilogEval v2（`dataset_spec-to-rtl`，156 题）。
分级判定：可编译 → 仿真通过 → 可综合；同时报告 pass@1 与 pass@5。

| Track | pass@1 | pass@5 | 可编译 | 仿真通过 | 可综合 |
|---|---|---|---|---|---|
| RTL (agent) | TODO | TODO | TODO | TODO | TODO |
| RTL (baseline) | TODO | TODO | TODO | TODO | TODO |

## 6. 失败分析

哪一类题目仍然做不出来，原因是什么。

TODO

## 7. 复现说明

TODO

```bash
conda activate fpga-agent
pip install -r requirements.txt
cp .env.example .env    # 填入 LLM_BASE_URL / LLM_API_KEY / LLM_MODEL
./run.sh Prob001_zero           # 单题（智能体）
./run_baseline.sh Prob001_zero  # 单题（基线）
python -m agent.cli --all --limit 10
```
