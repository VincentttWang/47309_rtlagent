# 架构与数据流

## 1. 入口契约

```
run.sh <input_dir> <output_dir>
  → python3 -m fpga_agent.official_entry  (source env.sh 之后)
  → solve(input_dir, output_dir)
      读 <input_dir>/prompt.txt（可选 interface.txt 追加到题面）
      写 <output_dir>/solution.v   （必须含 TopModule；失败写空文件）
      写 <output_dir>/trace.jsonl  （每次 LLM / 工具调用一行）
      trace 通过 contextmanager 采集，进程内单例
```

**硬约束**：任何异常都不能让进程非零退出。`solve()` 先把两个产物写成空文件，再在 `try/finally` 里填充；
`except Exception` 兜底记录 `agent_error` 后正常返回，`main()` 恒返回 0。

## 2. 单题内部阶段

| # | 阶段 | 主要模块 | 输入 → 输出 | 失败去向 | 调 LLM |
|---|---|---|---|---|---|
| 1 | 读题 | `understand/`（CLI 侧）、`deterministic_context`、`reading_schema` | prompt → 接口契约 / 语义 IR | 退回正则解析 | 是（结构化 JSON） |
| 2 | 规划 | `compact_plan`、`plan_conditions` | 契约 → 实现步骤 | 跳过规划直接生成 | 是（low effort） |
| 3 | 生成 | `rtl_frontend`、`generation`、`agent` | 契约+计划 → `candidate.sv` | 重试 / 走修复 | 是 |
| 4 | 验证 | `vivado`、`rtl_checks`、`self_test` | RTL → L1/L2/L3 | 生成诊断 → 修复 | 否（纯 EDA） |
| 5 | 修复 | `controller`、`repair`、`knowledge` | 诊断 + 候选 → 新候选 | 最多 4 轮；重复失败 ≤2 次 | 是 |
| 6 | 交付 | `official_entry` | 最终候选 → solution.v | 无有效模块则写空文件 | 否 |

## 3. 时间预算（单题 900 s）

```
deadline = start + 900 − 5            # 预留 5 s 收尾
每次 LLM 调用 timeout = min(模型默认, deadline − now − 2)
controller.total_timeout_seconds = deadline − start
  ├─ compile_timeout    180 s
  ├─ simulation_timeout 180 s
  ├─ synthesis_timeout  600 s
  └─ planning_timeout   240 s（首轮 90 s）
```

`TracedClient.generate()` 在调用前检查剩余时间，耗尽即抛 `TimeoutError` 并记 `request_deadline_exhausted`。
`ControllerConfig.max_rounds=4` 是**轮数**上限，与时间上限互相独立，先到者生效。

## 4. 上下文与 token 预算

每槽上下文 = `-c 36864 / -np 2 = 18432`。

```
实际输出上限 = min(LLM_MAX_TOKENS(8192), 18432 − prompt_tokens − 512)
```

`llm.py:estimate_prompt_tokens()` 通过服务端 `/tokenize` 拿真实 prompt 长度（注意端点在服务根路径，不在 `/v1` 下）。
读题/规划各自有独立上限（默认跟随 `LLM_MAX_TOKENS`）。

实测 tok/s：生成 中位 49.3（MTP 接受率 0.78–0.98），prefill 中位 621。

## 5. 验证闭环到底查了什么

| 层 | 判定 | 实现 |
|---|---|---|
| L1 | `xvlog` 无错 **且** `xelab` 无错 | `vivado.py` 子进程，超时见上 |
| L2 | `xsim` 与参考逐拍一致（`Mismatches: 0`） | `self_test.py` + 生成的 testbench |
| L3 | `synth_design` 无 ERROR | `synth.tcl`，器件 `xczu3eg-sbva484-1-e` |

`rtl_checks.py` / `public_*.py` / `state_relations.py` 属于**确定性校验**：只做检查与告警，
不改写设计本身；越界与否见 `docs/BACKLOG_OPTIMIZATION.md` 的合规讨论。

## 6. trace.jsonl 事件

| event | 字段 | 含义 |
|---|---|---|
| `llm` | rc / elapsed_s / tokens_in / tokens_out / finish_reason | 每次模型调用 |
| `agent_result` | passed / termination_reason / solution_bytes | 正常结束 |
| `agent_error` | error / excerpt | 异常兜底 |
| `diagnostics_preserved` | files / total_bytes / skipped | 诊断导出 |

`finish_reason=length` 表示撞到输出上限，是排查"为什么这题没做完"的第一信号。

## 7. 并发模型

跑批层（`scripts/bench.py`、`run_rtllm_v3_full_50.py`、`run_cvdp_50_benchmark.py`）用线程池，
并发数应等于推理服务槽位数（`-np 2`）。**超过槽位数不会提高吞吐**，只会让单题墙钟变长。
单题内部是串行的：一次只在做一个阶段。
