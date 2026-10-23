# FPGA_SocChina_2026 文档中心 (Documentation Hub)

> 2026-10-22 WYH 分支交接请先读 [工程与实验交接说明](WYH_HANDOFF_20261022.md)：包含当前云端目录、测试命令、历史强版本与当前缺陷、已改未部署项及优化顺序。下文部分硬件、并发与评分描述属于历史记录。

欢迎查阅 **FPGA_SocChina_2026**（2026 全国大学生嵌入式芯片与系统设计竞赛 · FPGA 赛道 AMD 3.1 RTL Track）团队技术文档库。

本项目面向比赛官方最新规范（基准 Commit `9df1767`）全面对齐，全链路运行于 **AMD Radeon Cloud 32GB 单卡环境**，采用 **`openai/gpt-oss-20b` (MXFP4)** 模型，实现了从算力抢占、自然语言题目解析到 **Vivado 2026.1 (L1编译 / L2仿真 0 失配 / L3综合)** 的自主闭环。

---

## 📚 核心技术文档索引

| 编号 | 文档名称 | 核心内容与适用场景 |
| :---: | :--- | :--- |
| **⭐ NEW** | **[官方投题服务与公网隧道配置测通手册 (47309队)](OFFICIAL_SUBMISSION_AND_TUNNEL_GUIDE.md)** | **【最新官方令测通 · 必跑】**<br>• 47309 队专属 Token 持久化配置 (`/workspace/env.sh`)<br>• 投题接收服务 (7860) 与推理后端后台常驻启动 (`setsid`)<br>• rc-tunnel 隧道工具安装、端口暴露与状态核验<br>• 外部测试机真实联通性验证与 1 分钟断线防回收守则 |
| **01** | **[04. 官方服务器全链路部署与验证总手册](04_SERVER_END_TO_END_MIGRATION_AND_VERIFICATION.md)** | **【全员必读 · 全栈操作指南】**<br>• AMD Cloud 算力自动抢占与实例初始化<br>• GitHub 私有仓库 PAT 鉴权与自动同步避坑<br>• `gpt-oss-20b` (MXFP4) 权重持久化与 vLLM 部署<br>• Baseline 基准评测、Agent 闭环求解与 8 线程极速并发判级 |
| **02** | **[算力自动抢占助手使用说明](../tools/amd_cloud_autolaunch/README.md)** | **【抢占利器 · 无人值守】**<br>• 油猴脚本 (Tampermonkey) 安装与控制台使用<br>• 失败自动关窗、刷新清除前端调度锁、3s 自动 Launch 闭环机制<br>• Web Audio API 原生庆祝提示音与悬浮控制面板 |
| **03** | **[官方接口对齐与契约规范 (2026-10-15)](official_alignment_20261015.md)** | **【竞赛合规规范】**<br>• 官方 commit `9df1767` 严格对齐要求与 SHA-256 校验<br>• 官方接口契约（`task.json`、`prompt.txt`、`solution.v`）<br>• 排除 11 道官方已知缺陷题后的 145 题基准池说明 |
| **04** | **[GPT-OSS 20B 模型切换与显存配置](gptoss_switch_20261015.md)** | **【推理后端配置】**<br>• `openai/gpt-oss-20b` (MXFP4) 权重布局与离线加载<br>• ROCm vLLM 启动参数调优与 32GB 物理显存安全裕量控制<br>• 服务端单题并发限制与 KV Cache 预算 |
| **05** | **[评测与排障 FAQ 指南](Q&A.md)** | **【常见问题速查】**<br>• `0/100 匹配(通过)` 指标解释（Mismatches=0 in 100 samples）<br>• Vivado 多进程并行评测原理与 128 核高并发加速方案<br>• `xsim` Simulator 授权与设备许可排查 |
| **06** | **[覆盖度与证据规则说明](coverage_and_evidence.md)** | **【验证算法设计】**<br>• 组合逻辑与时序状态行为覆盖度审计<br>• 公共验证与自测试资格判定机制 |
| **附录** | **[FPGA 赛题指南-AMD (PDF)](FPGA_Contest_Guide_AMD.pdf)** | 官方初选赛题指南规范原件 |

---

## 🏛️ 官方标准与代码规范镜像

* **[官方标准参考工程镜像 (rtlagent2026_official)](rtlagent2026_official/README.md)**：
  - [API 契约 (API_CONTRACT.md)](rtlagent2026_official/docs/API_CONTRACT.md)
  - [提交规范 (SUBMISSION.md)](rtlagent2026_official/docs/SUBMISSION.md)
  - [分级评分标准 (SCORING.md)](rtlagent2026_official/SCORING.md)
  - [官方自测工具链 (selftest/)](rtlagent2026_official/selftest/README.md)
