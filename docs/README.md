# 文档地图

| 文档 | 读者 | 内容 |
|---|---|---|
| [../README.md](../README.md) | 所有人 | 项目是什么、怎么跑起来、当前成绩 |
| [ARCHITECTURE.md](ARCHITECTURE.md) | 想改代码的人 | 数据流、阶段划分、时间预算、失败路径 |
| [RUNBOOK.md](RUNBOOK.md) | 要在新机器上部署的人 | 环境准备、启动、跑批、排障 |
| [MODULE_MAP.md](MODULE_MAP.md) | 接手代码的人 | 105 个模块各自干什么、哪些还活着 |
| [TESTING.md](TESTING.md) | 要做评测的人 | 三套基准的口径、如何复现、结果怎么读 |
| [CHANGELOG.md](CHANGELOG.md) | 所有人 | 近期改了什么、为什么 |
| [BACKLOG_OPTIMIZATION.md](BACKLOG_OPTIMIZATION.md) | 想做优化的人 | 想过但没做的改动，以及前置证据 |
| [REVIEW_20261027.md](REVIEW_20261027.md) | 接手前 | 仓库审核结论与未处理项 |
| [../REPORT.md](../REPORT.md) | 评审 | 工程报告（设计决策与失败分析） |
| [../model/MODEL.md](../model/MODEL.md) | 评审 | 模型声明与推理配置 |
| [../skill/README.md](../skill/README.md) | 想扩展能力的人 | 四个技能包 |
| [archive/README_20261018.md](archive/README_20261018.md) | 追溯 | 旧版 README（gpt-oss + vLLM 时期，已过时） |

## 读代码的建议顺序

1. `run.sh` → `agent/fpga_agent/official_entry.py`（官方入口，最短路径）
2. `agent/fpga_agent/controller.py`（主循环：什么时候修、修几轮、什么时候放弃）
3. `agent/fpga_agent/agent.py`（单轮内部：读题 → 规划 → 生成）
4. `agent/fpga_agent/rtl_checks.py` + `self_test.py`（验证到底查了什么）
5. `scripts/bench.py`（自测跑批与判分）
