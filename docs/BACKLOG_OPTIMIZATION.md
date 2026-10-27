# 优化待办（BACKLOG）

> 记录"想过但暂不采纳"的改动，避免同一议题反复讨论。每条必须写清：现象、分数口径、
> 为什么不现在做、需要什么证据才能做、落点在哪。

## 已采纳（2026-10-27）

### A1 · 失败题现场保留
- `run_rtllm_v3_full_50.py` 与 `run_cvdp_50_benchmark.py` 不再用 `TemporaryDirectory` 丢弃现场。
- L3 以下的题保留 `artifacts/<task>/agent_run/`（初始生成 + 每轮修复）与 `eda_agent/`
  （`dut.sv` + 各阶段 `*.stdout.txt` / `*.stderr.txt`）。基线异常时额外保留 `eda_baseline/`。
- 开关：`KEEP_FAILED_DIRS=0` 关闭；`KEEP_ALL_DIRS=1` 连通过的题也留。
- 记录里新增 `artifact_dir` 字段，指向保留下来的目录（通过则为 null）。

### A2 · Token 预算（原建议 D 的安全子集）
- `LLM_MAX_TOKENS` 7680 → 8192；`READING_MAX_TOKENS` 4096 → 8192；
  `PLANNING_MAX_TOKENS` 4096 → 8192（并改为可被环境变量覆盖）。
- 依据：`llm.py` 实际取 `min(申报值, headroom)`，`headroom = 16384 − prompt − 512`。
  抬高申报值对长 prompt 无副作用，只对小 prompt 生效。
- 实测证据：145 跑批 1597 次调用中 7 次 `finish_reason=length`，集中在
  `Prob070`（生成 7680）、`Prob144`（planning 4096）、`Prob154`（reading 4096）。

---

## B1 · 抑制"把对的改错"（原建议 C —— 暂不采纳）

**现象（真实）**：三套里共 7 次回退。

| 基准 | 题目 | 回退 |
|---|---|---|
| RTLLM | `float_multi` | L1 → L0 |
| RTLLM | `right_shifter` | L3 → L1 |
| RTLLM | `ROM` | L3 → L0 |
| VE 145 | `Prob064_vector3` | L3 → L1 |
| VE 145 | `Prob084_ece241_2013_q12` | L3 → L1 |
| VE 145 | `Prob102_circuit3` | L3 → L1 |
| CVDP | `cvdp_47_axi4_register_slice_pipeline` | L3 → L1 |

**分数口径**：RTLLM 三个回退的系数损失合计 2.0。

- 只恢复到基线水平：+7.10 分（能力 +1.20、增益 +5.90）
- 三题都做到 L3：+9.94 分
- 常见转述的"+9.8"是**后者**，不是"消除回退"的收益。

**为什么不现在做**

1. 被点名的"拼接规则"在 `repair.py:126-152`，触发条件是
   `semantic_identity_for_required_permutation` + `contract.operation == "bit_permutation"`
   + 题面有 `explicit_reversal` + 无 scoped/conflicting 词。三个回退题（浮点乘、移位器、ROM）
   都不满足这个条件，规则与回退之间没有对得上的机制。
2. 旧跑批用 `TemporaryDirectory`，三题的 trace 已删除，**无法归因**。在没有证据前改提示词，
   可能把当初专门修好的 bit-permutation 类题再弄坏。

**需要什么证据才能做**：用保留现场的新版重跑 RTLLM 50，检查这三题的
`artifacts/<task>/agent_run/` 各轮候选与 `eda_agent/*.stdout.txt`，确认是"模型自己改坏"
还是"校验器强制改写"。

**候选落点（待证据）**：`repair.py:890` 的 `STRUCTURAL REGENERATION MODE` 进入条件。
原则：只有在拿到**新的失败证据**（新的 mismatch / 新的编译错）时才允许放弃当前候选重写；
`behavior_unverified` 状态下只允许局部编辑。

**预期收益**：RTLLM +7.1 ~ +9.9；VE 侧 +0.5 能力分（增益已封顶）。

---

## B2 · 上下文再扩（原建议 D 的遗留项）

- 现状：`-c 32768 -np 2` → 每槽 16384；最坏 prompt 8240，实际生成上限被 headroom 截到 7632。
- 若改 `-c 36864`（18432/槽），可把 `LLM_MAX_TOKENS` 提到 16384，与官方 `baseline.py` 完全对齐。
- 风险：KV cache 约 +12.5% 显存；当前 26.6 / 32 GB，余量约 5.4 GB，需要实测。
- 前置：重启推理服务会打断正在跑的批，必须等跑批结束。

## B3 · RTLLM 基线漂移

- 同一脚本两轮：基线题集得分 0.592（10-26 23:33）vs 0.548（10-27 02:36），差 0.044。
- 直接影响增益分（约 ±6 分）。需确认是基线缓存复用、并发抢占，还是采样噪声。
- 办法：同一批里对基线做 2 次重复采样，比较离散度。

## B4 · CVDP 判分的参考解依赖

- 自测 CVDP 的 L2 判定是"DUT 与自写 `ref.sv` 逐拍一致"，不是官方 harness。
- 若 `ref.sv` 本身有误，判分与官方口径都会偏。
- 已在 `/root/cvdp_heldout/` 准备 84 题官方 held-out（与自测集零设计族重叠），
  走官方 cocotb+icarus 判分，可用于交叉验证。
