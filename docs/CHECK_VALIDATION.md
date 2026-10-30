# 检查器的验证流程

> 本文规定：任何新加的确定性检查，在进入 `rtl_checks.py` 之前必须走完这套验证。
> 起因：2026-10-27 写了一条"one-hot 次态互斥"检查，在**参考实现**上就报了 32 处违规——
> 判据本身是错的。如果直接入库，所有正确设计都会被误判。

## 一、四条硬性门槛

| # | 门槛 | 方法 | 不通过的后果 |
|---|---|---|---|
| 1 | **真阳性** | 在已知有缺陷的候选上必须报出 | 检查无效 |
| 2 | **参考实现零误报** | 在 `tasks_veval/<task>/ref.sv` 上必须 0 issue | 会误伤正确设计 |
| 3 | **同类题零误报** | 至少 30 份其他题的正确解上 0 issue | 会跨题误伤 |
| 4 | **能驱动修复** | `severity` 必须为 `error` 才进修复轮；`warning` 只记录 | 形同虚设 |

第 4 条是实测结论：skid 检查设成 `warning` 时，agent 完全没改；设成 `error` 后，
它把 `s_ready` 改成了与参考实现一字不差的 `!skid_valid`。

## 二、标准流程

```bash
cd /workspace/WYH_FPGA_SocChina/gptoss_20261016_164859_a8636bbc
export PATH=/opt/python/bin:/tools/Xilinx/2026.1/Vivado/bin:$PATH
source env.sh

python3 - <<PY
import sys; sys.path.insert(0,"agent")
from fpga_agent.rtl_checks import check_candidate
from pathlib import Path

task = Path("/workspace/FPGA_SocChina_2026/tasks_veval/Prob064_vector3")
prompt = (task/"prompt.txt").read_text()
ref = (task/"ref.sv").read_text().replace("RefModule","TopModule")

print("ref issues:", [i.code for i in check_candidate(ref, prompt, "TopModule").issues])   # 必须为 []
PY
```

门槛 1 与 3 的写法见 `docs/REVIEW_20261027.md` 的复现命令；核心是拿
`/root/artifacts_145/<task>/eda/dut.sv`（已知失败解）和
`/root/run_1027_cvdp145/agent_145/*/solution.v`（30 份其他正确解）做对照。

## 三、已通过验证的检查

| 检查 | 触发条件 | 验证结果 | 严重度 |
|---|---|---|---|
| 端口契约（`missing_port` / `extra_port` / `port_width_mismatch` / `port_signedness_mismatch` / `port_index_range_mismatch`） | 题面含接口块 | ref 0 issue；故意改宽度/删端口均精确报出 | `error` |
| `skid_ready_gated_by_downstream` | 源码含 `skid_*` 且 ready 依赖 `m_ready`/`main_valid` | ref 0 issue；145 的 30 份解 0 误报；命中后 agent 精确修复 | `error` |

## 四、未通过验证、已弃用的检查

| 检查 | 为什么弃用 |
|---|---|
| one-hot 次态互斥（`sum(*_next) == 1`） | 参考实现自身 32 处违规——题面只暴露部分次态信号，其余隐含 |

## 五、验证记录模板

新增检查时在 PR/提交说明里附：

```
检查名：
触发条件：
真阳性样本：可复现命令 + 输出
参考实现误报：0（命令）
跨题误报：0/30（命令）
严重度：error / warning
是否驱动修复：是/否（附改动后的代码行）
```

## 六、两条经验

1. **判据看起来天经地义 ≠ 正确**。先跑参考实现，再谈覆盖。
2. **`warning` 基本等于没做**。检查要发挥作用必须是 `error`；而 `error` 会阻塞交付，
   所以门槛 2/3 必须过，否则误伤比不做更糟。
