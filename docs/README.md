# FPGA_SocChina_2026 文档中心 (Documentation Hub)

欢迎查阅 **FPGA_SocChina_2026**（2026 全国大学生嵌入式芯片与系统设计竞赛 · FPGA 赛道 AMD 3.1 RTL Track）团队技术文档库。

本项目面向比赛官方最新规范（基准 Commit `9df1767`）全面对齐，全链路运行于 **AMD Radeon Cloud 32GB 单卡环境**，采用 **`openai/gpt-oss-20b` (MXFP4)** 模型，实现了从自然语言题目解析到 **Vivado 2026.1 (L1编译 / L2仿真 0 失配 / L3综合)** 的自主闭环。

---

## 📚 核心文档索引与导航

### 🌟 当前核心技术规范（必读）

| 编号 | 文档名称 | 适用场景与内容 |
| :---: | :--- | :--- |
| **01** | **[04. 官方服务器全链路移植与验证手册](04_SERVER_END_TO_END_MIGRATION_AND_VERIFICATION.md)** | **【全员核心操作手册】**<br>• AMD Cloud 实例环境初始化与 `/workspace` 永久卷挂载<br>• `gpt-oss-20b` 权重永久化下载与 vLLM 32GB 显存精算配置<br>• Vivado 2026.1 工具链与 Simulator License 配置<br>• 端到端官方入口（`./run.sh` / `./run_baseline.sh`）闭环验证 |
| **02** | **[官方接口对齐与契约规范 (2026-10-15)](official_alignment_20261015.md)** | **【竞赛合规规范】**<br>• 官方 commit `9df1767` 严格对齐要求与 SHA-256 校验<br>• 官方接口契约（`task.json`、`prompt.txt`、`solution.v`）<br>• 排除 11 道官方已知缺陷题后的 145 题基准池说明 |
| **03** | **[GPT-OSS 20B 模型切换与显存配置](gptoss_switch_20261015.md)** | **【推理后端配置】**<br>• `openai/gpt-oss-20b` (MXFP4) 权重布局与离线加载<br>• ROCm vLLM 启动参数调优与 32GB 物理显存安全裕量控制<br>• 服务端单题并发限制与 KV Cache 预算 |
| **04** | **[评测与排障 FAQ 指南](Q&A.md)** | **【常见问题速查】**<br>• `0/100 匹配(通过)` 指标解释（Mismatches=0 in 100 samples）<br>• Vivado 多进程并行评测原理与 128 核高并发加速方案<br>• `xsim` Simulator 授权与设备许可排查 |
| **05** | **[覆盖度与证据规则说明](coverage_and_evidence.md)** | **【验证算法设计】**<br>• 组合逻辑与时序状态行为覆盖度审计<br>• 公共验证与自测试资格判定机制 |
| **附录** | **[FPGA 赛题指南-AMD (PDF)](FPGA_Contest_Guide_AMD.pdf)** | 官方初选赛题指南规范原件 |

---

### 🏛️ 官方标准与代码规范镜像

* **[官方标准参考工程镜像 (rtlagent2026_official)](rtlagent2026_official/README.md)**：
  - [API 契约 (API_CONTRACT.md)](rtlagent2026_official/docs/API_CONTRACT.md)
  - [提交规范 (SUBMISSION.md)](rtlagent2026_official/docs/SUBMISSION.md)
  - [分级评分标准 (SCORING.md)](rtlagent2026_official/SCORING.md)
  - [官方自测工具链 (selftest/)](rtlagent2026_official/selftest/README.md)

---

### 📦 历史开发文档归档（仅作参考）

以下文档记录了团队在早期本地 Windows / Qwen-32B AWQ / SSH 隧道阶段的探索实验，现已全面升级为云端直跑架构：
- *[01. 快速上手与本地两阶段实操流水线 (历史归档)](01_QUICK_START_WORKFLOW.md)*
- *[02. AMD 云端 32GB 单卡部署手册 (历史归档)](02_AMD_CLOUD_DEPLOYMENT.md)*
- *[03. 模型更换与智能体定制指南 (历史归档)](03_MODEL_AND_AGENT_CUSTOMIZATION.md)*
- *[实验评测记录 (2026-09-27 早期参考)](EXPERIMENT_EVALUATION_REPORT.md)*
