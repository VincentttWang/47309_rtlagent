# 文档索引

本目录只保留**评审会看**与**复现会用**的文档。过程记录、历史交接、旧版本审计等已移入 `archive/`，仍可查阅，但不再占据首屏。

## 一、先读这三份

| 文档 | 内容 | 什么时候读 |
|---|---|---|
| [`../submission/47309_report.md`](../submission/47309_report.md) | 设计报告（官方 13 节模板）：方案、实测、失败分析、大模型协作记录 | 想了解"做了什么、结果如何" |
| [`../README.md`](../README.md) | 仓库总览：目录结构、构建与运行、评测入口 | 想上手跑起来 |
| [`ARCHITECTURE.md`](ARCHITECTURE.md) | 总体架构：读题 → 规划 → 生成 → EDA → 修复的完整数据流 | 想理解"为什么这样设计" |

## 二、复现与运维

| 文档 | 内容 |
|---|---|
| [`RUNBOOK.md`](RUNBOOK.md) | 实例重建后的恢复步骤：权重、令牌、服务、隧道 |
| [`OFFICIAL_SUBMISSION_AND_TUNNEL_GUIDE.md`](OFFICIAL_SUBMISSION_AND_TUNNEL_GUIDE.md) | 投题服务与隧道配置，含常见故障判别 |
| [`../model/MODEL.md`](../model/MODEL.md) | 权重来源、revision、量化、显存与上下文预算 |
| [`../serve/README.md`](../serve/README.md) | 推理服务启动方式与后端选择 |

## 三、验证与质量

| 文档 | 内容 |
|---|---|
| [`CHECK_VALIDATION.md`](CHECK_VALIDATION.md) | 新增确定性检查必须通过的四个硬门槛（误报率、真阳性、回归） |
| [`TESTING.md`](TESTING.md) | 自测分层：单元、单题、题集、跨题集 |
| [`MODULE_MAP.md`](MODULE_MAP.md) | `agent/fpga_agent/` 的模块职责地图 |
| [`../eval/README.md`](../eval/README.md) | RTLLM / CVDP / 245 三套评测入口与配置差异 |

## 四、技能包

| 路径 | 内容 |
|---|---|
| [`../skill/README.md`](../skill/README.md) | 四个技能的索引与适用条件 |
| `../skill/*/SKILL.md` | 每个技能的触发条件、输入输出、references |

## 五、变更与归档

| 文档 | 内容 |
|---|---|
| [`CHANGELOG.md`](CHANGELOG.md) | 面向评审的变更摘要（不含逐条提交） |
| [`archive/`](archive/) | 历史交接、旧版本审计、过程记录、课程材料 |

## 六、官方依据（只读，请勿修改）

`rtlagent2026_official/` 下为赛事方发布的 README、SCORING、API_CONTRACT、SUBMISSION 与 FAQ 副本，仅作对照依据。`baseline.py` 与 `run_baseline.sh` 同为官方原样，未经修改。

---

## 文档维护约定

1. **一份文档只回答一个问题**；跨文档重复的内容只在一处维护，其余引用。
2. **数字必须带出处**：题集、样本数、跑批日期、代码提交。
3. **未验证的不写成已验证**；未做的写"未做"，失败的写"失败"。
4. 过程性记录写进 `archive/`，不进首屏。
