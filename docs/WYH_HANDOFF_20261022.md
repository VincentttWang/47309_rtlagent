# WYH Agent 分支交接：工程、实验现状与优化路线

更新：2026-10-22。对象：接手 WYH 分支、准备继续优化的队友。

本文依据当前本地源码、云端运行记录及此前逐题诊断整理。本次重新核对了 Git 状态、部署路径、run manifest 和分级报告，没有修改求解代码、上传或启动任务。历史诊断与新核对的数据分别注明；这里的测试命令是操作说明，不代表已经执行。

## 1. 先了解工程和运行方式

### 1.1 交接的究竟是哪份版本

| 对象 | 当前状态 |
| --- | --- |
| 本地仓库 | `E:\FPGA-agent-teammate\FPGA_SocChina_2026` |
| 本地分支 | `WYH` |
| 已提交的交接实现 | `1e495127fa9714dd1f406348bb881573751facd3`，提交说明：完善行为关系验证与修复闭环，补充 WYH 分支交接文档 |
| 用户认可的历史母题强版本 | `bc073f83d9b6c92362d5e50e40578f11d9db88af`，作为回归对照保留 |
| 实际待交接实现 | 上述提交已包含此前的源码修改和新增模块；核对时工作区干净，队友取得该提交即可获得完整实现 |
| 最近云端版本 | 运行了母题 `run41`、扩展 `extra/run4` 的源码 |
| 本地领先云端的已知修复 | 33 题暴露的“已确认反例复验失败被外层丢弃”修复，尚未部署 |

此前未提交的源码修改、新增核心模块与测试现已提交到上述版本。本次核对确认提交后工作区干净；本文随后更新了交接状态，文档更新本身需另行提交。远程是否已推送未在本次核实，队友拉取 WYH 后可用 `git log -1` 核对版本。Git 提交不代表云端已部署，下面的云端验证状态仍需单独看待。

旧 README 含有历史评分、8 worker、硬件规格和旧流程描述，不能作为当前运行状态的唯一依据。以本文件、当前配置和每轮 manifest 为准。`manifest.json` 仍标记 `development_not_ready`，部分 pending 字段也需交付前复核。

### 1.2 主要目录和职责

| 文件／目录 | 用途与接手时应关注的内容 |
| --- | --- |
| `run.sh` → `fpga_agent.official_entry` | Agent 单题入口；接收输入目录和输出目录。批量脚本最终调用它 |
| `run_baseline.sh`、`baseline.py` | 基线入口与基线求解；不要随 Agent 优化改动基线行为 |
| `scripts/bench.py` | 开发批测入口；串行生成题目，`--grade --stream` 将已返回题目交给并行评分 |
| `agent/fpga_agent/agent.py` | 求解编排、读题、规划／直出、测试构建和控制器衔接 |
| `read_router.py`、`reading_schema.py` | 读题结构化输出、关系提取及格式／缺字段恢复 |
| `compact_plan.py`、`plan_*` | 规划及一致性约束；不是所有题都经过完整规划 |
| `vector_relations.py`、`expression_relations.py`、`state_relations.py`、`sampled_relations.py`、`index_relations.py` | 不同行为关系的表示与执行；与当前题面的端口、范围、条件绑定 |
| `public_*.py`、`fsm_table.py` | 公开表格、图、公式或有限文本的解析与行为检查；入口能力不完全相同 |
| `relation_checks.py`、`oracle_authority.py` | 汇总检查、逐断言标记依据和授权范围；避免把默认公式当成当前题意 |
| `self_test.py`、`test_scenarios.py` | 生成／执行公开测试与场景；驱动由框架约束，预期语义仍可能出错 |
| `evaluation.py`、`rtl_frontend.py` | 接口、pyslang 与 AMD 编译／展开、仿真诊断的整合 |
| `controller.py`、`candidate.py` | 评估—修复循环和候选选择，是目前两个已定位链路缺陷的重点 |
| `counterexample_review.py`、`candidate_review.py`、`verification_evidence.py` | 反例核验、执行事实绑定、保留可信反例并复验 |
| `repair.py`、`rtl_edits.py`、`deterministic_repair.py` | 模型修复、受约束编辑及确定性修复；最后一个仍有整份重建分支，见第 8 节 |
| `verification_budget.py`、`relation_recovery.py` | 有限恢复预算与不可执行关系的局部恢复 |
| `env.sh`、`model/runtime_profiles.json`、`manifest.json` | 环境、运行参数与交付声明；配置值不等于服务已实际重启生效 |
| `serve/`、`agent/frontend-requirements.txt` | 推理服务与离线 pyslang 安装 |
| `scripts/prepare_benchmt.py`、`quarantine_benchmt.py`、`select_benchmt_subset.py` | 扩展集准备、隔离、抽样，仅供数据集／评测侧使用 |
| `tests/` | 工程回归。手工构造关系的单测只能证明执行器，不证明模型能从自然语言正确提取关系 |
| `skill/`、`knowledge/` | 技能和诊断知识。manifest 对 Ross 的描述是工作流借鉴，不是运行时注入完整 Ross/MCP |

### 1.3 当前求解链路

```text
公开输入 → 接口契约／读题路由 → 直接 RTL 或规划后 RTL
                            ↓
                 公开关系解析、模型提取关系
                            ↓
              关系执行器构造测试与逐点依据
                            ↓
          结构检查 + AMD 编译／展开 + 可用功能检查
                            ↓
       确认结构错误或有效功能反例 → 修复 → 复验 → 候选比较
                            ↓
                       返回 solution
                            ↓
                   开发评分器独立判 L0～L3
```

实际路径是条件分支，不保证每题都有可用的功能检查。`unverified` 表示内部没有足够功能结论，不等于外部 L0；内部测试通过也不等于外部 L3。

Agent 默认不进行完整交付综合；外部评分仍进行综合。`solve_elapsed_s`／生成行的 `elapsed` 是求解子进程返回耗时，评分行的秒数是评分耗时。二者可重叠，不能相加后当成单题 Agent 时间。

### 1.4 云端布局

SSH 别名：`amd-fpga-cloud`。本地凭据不要写入文档、源码或远程 URL。

```text
/workspace/
├── WYH_FPGA_SocChina/
│   ├── gptoss_20261016_164859_a8636bbc/     ← 自己的源码 ROOT
│   │   ├── agent/ scripts/ serve/ ...
│   │   └── runs/
│   │       ├── baseline_low/               ← 母题历史基线
│   │       ├── run30/ run38/ run40/ run41/  ← 母题测试
│   │       └── extra/
│   │           ├── run1/ run3/ run4/       ← 扩展 Agent 测试
│   │           └── baseline_extraN/       ← 后续扩展基线命名
│   └── datasets/benchmt_extra100_v1/       ← 冻结的 100 道扩展题
├── FPGA_SocChina_2026/
│   ├── tasks_veval/                        ← 母题公共数据集，当前有效 145 道
│   └── runs/ ...                          ← 队长原工程产物，不覆盖
├── models/gpt-oss-20b/                     ← 模型权重
└── offline_wheels/pyslang/                 ← 离线依赖包
```

旧的 `/workspace/fpga_agent_releases/...` 已改为上述 WYH 路径，后续命令使用新路径。其他队友还可能在 `/workspace/impl_p0p1` 测试，不要按宽泛进程名停服务或覆盖其文件。

当前实验约定：GPT-OSS 20B MXFP4、统一 `low`、单题 900 秒、上下文 24576、评分 3 workers。`run41` 和 `extra/run4` 的 manifest 记录读题输出上限 4096。此前实际服务使用 `max-num-seqs=1`；共用模型服务的其他任务会造成排队，必须记录并发条件，不能只看还有多少显存。

### 1.5 上手命令

先在本地查看分支及未提交文件；上传脚本包含工作区源码，覆盖的是自己的固定源码目录，保留 runs。它检查目标是否有生成／评分在跑，拒绝时先核实任务，不能删除保护来强行覆盖。

```powershell
cd E:\FPGA-agent-teammate\FPGA_SocChina_2026
git status --short
git branch --show-current
powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\upload_cloud_test.ps1
```

上传不会重启模型、安装依赖或启动测试。脚本的 `-Tasks` 只影响打印的建议测试指令，不是只上传某几题。新机器离线安装前端：

```bash
cd /workspace/WYH_FPGA_SocChina/gptoss_20261016_164859_a8636bbc
export PATH=/opt/python/bin:$PATH
bash serve/install_frontend.sh /workspace/offline_wheels/pyslang
```

下方是一条可配置的运行命令。在云端终端完整粘贴。修改最前面的 `MODE`、`DATASET`、`TASKS` 即可；每次自动分配新输出目录，终端直接显示每题进度，断开终端不停止后台测试。母题基线也分配新 run，具体模式看 manifest，不覆盖历史 `baseline_low`。

```bash
bash <<'BASH'
set -e
cd /workspace/WYH_FPGA_SocChina/gptoss_20261016_164859_a8636bbc
MODE=agent                 # agent 或 baseline
DATASET=mother             # mother 或 extra
TASKS=all                  # all 或空格分隔的精确题号，例如 '16 21 31 33 37 66 105 115 116 135'
mkdir -p runs
log="$(mktemp "$PWD/runs/launch_XXXXXX.log")"
nohup bash -s -- "$MODE" "$DATASET" "$TASKS" >"$log" 2>&1 <<'JOB' &
set -eo pipefail
trap 'rc=$?; echo "JOB_EXIT rc=$rc time=$(date -Is)"' EXIT
mode="$1"; dataset="$2"; tasks="$3"
export PATH=/opt/python/bin:$PATH
export FPGA_DEADLINE_S=900 MAX_MODEL_LEN=24576 READING_OUTPUT_FORMAT=json_schema
export EDA_TMP=/var/tmp/eda AGENT_TMP=/var/tmp SELFTEST_TMP=/var/tmp
source ./env.sh
python3 - <<'PY'
import json, os, urllib.request
assert json.load(open('manifest.json'))['generation']['reasoning_effort'] == 'low'
req = urllib.request.Request(os.environ['LLM_BASE_URL'].rstrip('/') + '/models',
    headers={'Authorization': 'Bearer ' + os.environ['LOCAL_LLM_API_KEY']})
with urllib.request.urlopen(req, timeout=12) as f:
    models = json.load(f)['data']
assert any(m.get('id') == os.environ['MODEL_NAME'] and
           int(m.get('max_model_len') or 0) >= 24576 for m in models), '模型或上下文未确认'
PY
if [ "$dataset" = extra ]; then
  data=/workspace/WYH_FPGA_SocChina/datasets/benchmt_extra100_v1
  root=runs/extra
else
  data=/workspace/FPGA_SocChina_2026/tasks_veval
  root=runs
fi
prefix=run
if [ "$dataset" = extra ] && [ "$mode" = baseline ]; then prefix=baseline_extra; fi
out="$(python3 -c 'import sys; from pathlib import Path; from scripts.bench import allocate_run_directory; print(allocate_run_directory(Path(sys.argv[1]), sys.argv[2]))' "$root" "$prefix")"
echo "OUTPUT=$out MODE=$mode DATASET=$dataset"
if [ "$tasks" = all ]; then
  selection=(--all)
else
  read -r -a ids <<< "$tasks"
  selection=(--tasks "${ids[@]}")
fi
python3 -u scripts/bench.py --mode "$mode" "${selection[@]}" \
  --timeout 900 --grade --stream --workers 3 \
  --tasks-dir "$data" --output-dir "$out" 2>&1 | tee "$out/pipeline.log"
JOB
echo "队列 PID=$!；日志=$log"
tail -n 50 -f "$log"
BASH
```

`Ctrl+C` 在这里仅结束 `tail`。需要停止测试时，先按命令行和工作目录核对具体任务，再处理其进程树；不要 `pkill python`。若服务连接失败，先检查现有服务和日志，避免重复启动占 GPU 的模型实例。

常用选择：母题针对性集合 `16 21 31 33 37 66 105 115 116 135`；扩展集合 `13 47 65 81 142 168 169 218`。先跑定位回归，再母题 145／扩展 100。两套题号各自独立，例如扩展 81 不是母题 81。`--all` 是当前题库全部有效任务；题号不连续，不能假定 1～145 都存在。

### 1.6 读产物的最短路径

所有相对路径都以该轮输出目录为根：

| 路径 | 能回答什么 |
| --- | --- |
| `run_manifest.json` | 模式、题目集合、预算、上下文配置、思考设置；不能单凭它证明所有源码哈希或实际服务配置 |
| `pipeline.log` | 求解与评分进度；区分返回和判分 |
| `grading/grade_report.json` | 总题数、缺失／空输出、L0～L3、加权均值 |
| `grading/results/*.json` | 单题外部分级、失配数、样本数、评分耗时 |
| `Prob.../solve_return.json` | 求解秒数、是否超时、输出字节数 |
| `Prob.../diagnostics/initial_generation/candidate.sv` | 初稿，用于区分首稿正确与修复贡献 |
| `Prob.../diagnostics/reading*.json` | 是否提取关系、为什么拒绝／恢复 |
| `Prob.../diagnostics/public_self_test/` | `relation_suite.json`、覆盖清单、测试构建结果 |
| `Prob.../diagnostics/controller/agent_result.json` | 所有轮次、best_round、候选比较原因、下一步动作 |
| `Prob.../diagnostics/controller/rounds/round_XX/evaluation.json` | 结构结果、断言执行、核验、授权及已确认反例 |
| `Prob.../diagnostics/controller/candidates/`、`solution.v` | 各候选与真正交付代码是否一致 |
| `Prob.../trace.jsonl` | 模型／工具调用、阶段耗时与失败上下文 |

调查顺序：外部判分 → 初稿／最终代码 → 每轮评估 → 测试来源／核验 → 候选选择。不要看到 L1 就先加提示词，也不要读参考实现或私有测试来给 Agent 补答案。

## 2. 已有结果：高分、退化和证据边界

以下分数是本地开发判级的单次采样加权均值。L0=0、L1=0.2、L2=0.7、L3=1；“能力分”是均值乘 30。不是五次独立采样后的正式总分，也未加增益和时间项。

| 运行 | 范围 | L0 / L1 / L2 / L3 | 均值 | 能力分 |
| --- | --- | --- | --- | --- |
| `baseline_low` | 母题 145 | 5 / 36 / 0 / 104 | 0.7669 | 23.01 |
| `run30` | 母题 145 | 0 / 21 / 0 / 124 | 0.8841 | 26.52 |
| `run38` | 母题 145 | 1 / 29 / 0 / 115 | 0.8331 | 24.99 |
| `run40` | 母题 10 | 0 / 3 / 0 / 7 | 0.76 | 22.80（子集） |
| `run41` | 同母题 10 | 0 / 4 / 0 / 6 | 0.68 | 20.40（子集） |
| `extra/run1` | 扩展 100 | 0 / 51 / 0 / 49 | 0.592 | 17.76 |
| `extra/run3` | 扩展 8 | 0 / 6 / 0 / 2 | 0.40 | 12.00（子集） |
| `extra/run4` | 同扩展 8 | 0 / 5 / 0 / 3 | 0.50 | 15.00（子集） |

历史扩展基线 100 题记录曾统计为 52 L3、44 L1、4 L0，均值 0.608；来源是 run34 中的同题 baseline 记录。使用该对照前要重新按完整 task ID、mode 和 prompt 哈希匹配，不能仅凭数字题号合并。母题高分没有迁移成扩展集稳定增益。

用户将 `bc073f8...` 视为母题最佳版本。本次确认它确实存在窄句式实现；但 **run30 的高分不能只凭时间或提交标题，直接证明对应精确的 bc073f8 源码**。旧 run manifest 主要记录配置，若缺完整源码快照，版本归因应标为待核实。建议把该提交作为独立 A/B 对照，使用单独目录保留当前交接版本。

已有高分不是“全部假的”：外部分级是实际观测结果。但不能从“公开母题高分”推出“陌生题泛化好”，也不能把初稿正确归功于后来执行过的检查。单次运行差异还混有采样／服务排队和配置变化，无法把所有退步归因于某一补丁。

## 3. 历史强版本的问题与当前改变

### 3.1 bc073f8 的可确认局限

本次直接读取该提交的 `public_rotation_tests.py`：入口要求 `Chooses whether and which direction to rotate` 等固定文本，同时约束固定结构的 load 描述、模式句式、端口数量和范围。它从文本读取方向／距离，不等于预置整题 RTL；但同义改写可能完全失去检查，说明其提取入口明显过窄。

此前同类问题还涉及逐位捕获句式、算术移位角色固定名称、部分布尔／优先编码表达和图表格式。队友截图是其分支某版本的审计，不应直接当成本分支当前源码的完整清单；可按文件和 diff 逐项核对。

更严重的风险是“识别到熟悉行为族后，默认使用母题公式”。扩展题会改复位值、加载表达式、边沿、状态行为：此时仅名称或模式相似，不能证明原公式仍适用。可复用的是算法和执行方法，当前关系必须由当前公开题面提供。

### 3.2 当前已经做了什么

- 模型读题输出类型化关系，包括接口角色、控制编码、位宽、事件、复位及表达式，再交给共享执行器；不再只依靠旧旋转句式入口。
- 对公开字面表格／公式与模型提取关系区分依据。默认行为族公式主要作为待核验建议，不能自动授权 RTL 改写。
- 统一按断言记录输入历史、采样点、输出、依据和授权范围；局部通过不宣称整题证明。
- 用 pyslang 保留实际端口范围、常量、signed 与位选结构；结合 AMD 诊断处理确认的越界等结构问题。
- 已确认的执行反例放入保留集合，在修复候选上重放，并参与候选比较。
- 读题缺失关系、关系不可执行时有有限恢复预算；场景格式由框架约束，减少重复抄写执行事实。

这些是工程方向上的改善，不是泛化已完成。关系 schema 仍只表达有限行为，模型仍会漏角色、误读数值、套常见默认值；公开图表解析仍有格式边界。当前不能表述成“所有题型均可按语义正确选择和验证”。

## 4. 最新母题 run41：具体退化在哪里

| 母题 | run40 → run41 | run41 求解 / 评分秒数 | 已确认的链路情况 |
| --- | --- | --- | --- |
| 16 | L3 → L3 | 183.8 / 28.5 | AMD 确认 carry 位选越界后修复，下一轮再修结构问题，最终 L3；本轮有实际结构修复贡献 |
| 21 | L3 → L3 | 80.1 / 29.2 | 首稿正确；提取出索引切片关系，不是修复得分 |
| 31 | L3 → L3 | 58.7 / 34.1 | 首稿正确；内部仍有 specification_conflict，没有有效功能自测，守卫可能过严 |
| 33 | L3 → L1，55/116 失配 | 498.4 / 9.9 | 已发现并确认溢出反例，但修复链路丢掉持续失败义务；本地刚修，未云测 |
| 37 | L3 → L3 | 80.9 / 42.5 | 首稿正确；接受 0～999 的计数关系 |
| 66 | L1 → L1，97/266 | 229.9 / 10.0 | 捕获关系可提取，但历史位在复位期间如何更新未确定；9 点检查通过不能覆盖该问题 |
| 105 | L3 → L3 | 176.4 / 42.4 | 新关系入口成功、首稿正确；只能证明入口和执行，不证明纠错增益 |
| 115 | L1 → L1，1400/4041 | 156.6 / 10.0 | 读题超时后关系恢复不完整，没有有效移位检查；错误 RTL 直接交付 |
| 116 | L1 → L1，33/100 | 273.7 / 9.9 | 恢复关系使用未绑定的 x1/x2 等名字；卡诺图映射未确认，失败点核验又超时，未修复 |
| 135 | L3 → L3 | 186.5 / 28.9 | 本轮首稿正确；run40 则有功能检查发现问题并推动修复的案例 |

同题对照：run30 在这 10 题中 9 L3，只有 66 是 L1；baseline_low 是 7 L3，66／115／135 为 L1。当前相对基线改善 135，退化 33 和 116。相对 run40，本轮只有 33 的等级下降。

### 4.1 33：反例已经找到，为什么仍交错代码

读题已提取正确的 signed overflow 关系。初稿将溢出错误地依赖扩展和的最高位；实际执行 `a=1,b=127`，预期 overflow=1、实际=0，独立核验确认为 RTL 错。

后续候选只修好了另一个 `-128 + -128` 点，原 `1+127` 仍错。内层识别“保留反例仍失败”，返回 failure；外层却只在带 `counterexample_review.status=rtl_defect` 时接纳 failure。保留反例路径缺这个状态，外层丢掉义务，停止并交付错误候选。

这是控制器适配缺陷，不是再多一句“确认反例才修复”可以解决。应追踪同一反例从确认、保存、复验、选择到停止条件的完整生命周期。

### 4.2 66／115／116：三个不同缺口

- **66：验证覆盖不够。** `history_reset=unspecified` 时，检查没有约束输入历史在复位中的演进；RTL 将 prev_in 清零仍能通过当前点集。需要从题面明确历史状态更新与输出锁存复位的区别，无法确定就标记范围，而不是宣布充分验证。
- **115：入口没恢复出来。** 首稿的右移 8 位符号填充有误，但没有有效关系进入执行器。改 signed 算法提示词不能替代修复读题／角色恢复。
- **116：图变量到实际端口位绑定未闭合。** 不能把 `x1` 当 `x[1]`，也不能按熟悉题号补 `[4:1]`；需使用本次公开输入允许提供的声明和明确变量映射。don’t-care 格子可不强制输出，但确定格子的映射必须正确。正确化简器无法补救错误变量绑定。

## 5. 最新扩展 extra/run4：为什么没有明显增益

扩展题不是只换同义句，还改变实际行为。历史 100 道集合来自 BenchMT 准备／隔离／分层抽样流程；不是另外手写了 100 套答案。评测准备复用母题测试驱动并配合变体评测参考，代码见 `prepare_benchmt.py`。接口兼容只是必要条件，不能保证复用的激励覆盖新行为，也不能保证变体文字无歧义。疑似问题应在独立的评测审计中处理，不能给 Agent 读取参考实现来倒推。

| 扩展 ID | run3 → run4 | run4 失配 | 求解 / 评分秒数 | 主要问题 |
| --- | --- | --- | --- | --- |
| 13 | L1 → L1 | 59/116 | 179.6 / 10.0 | 否定范围和运算优先级解释存在差异；核验超时 |
| 47 | L1 → L1 | 158/227 | 231.0 / 10.0 | 只检查边沿之间保持；变体的历史寄存器／输出依赖没有得到有效验证 |
| 65 | L1 → L1 | 133/266 | 258.6 / 10.1 | 题面复位到 1，RTL 仍到 0；无可用主测试形成修复闭环 |
| 81 | L1 → L1 | 10/443 | 224.5 / 10.9 | 读题和测试预期数值 1；两个核验回答却都误解释为全 1，拒绝正确反例 |
| 142 | L1 → L3 | 0/4005 | 271.7 / 44.7 | 首稿写出 load=data+1；提取关系仍遗漏该表达式，内部测试反而不适用 |
| 168 | L3 → L3 | 0/4041 | 188.0 / 43.3 | 首稿正确；没有有效主功能测试，不能归功于自修复 |
| 169 | L1 → L1 | 25/100 | 183.0 / 10.5 | 修复候选消除越界，但候选比较因功能测试键变化而保留旧越界代码 |
| 218 | L3 → L3 | 0/200 | 244.1 / 42.9 | 首稿正确；缺可用主关系验证，未验证交付后外部通过 |

这 8 道的最终交付均未体现“功能测试驱动修复后得到 L3”的贡献：142／168／218 是首稿正确；169 产生了修复候选但没有交付。相比 extra/run1 的同 8 道曾有 4 L3，本轮 3 L3，81 仍是退化。

### 5.1 81：同模型的两次一致意见不是可靠裁判

公开描述是 `When resetn is low, set q to 1.`，q 为 16 位。关系提取的 reset_value=1、执行测试预期 1，RTL 却是 `16'hFFFF`。核验两次都将“设 q 为 1”解释成“每个触发器全为 1”，给出 test_defect，阻断修复。

优化目标是建立“向量数值赋值”和“各位复制”的表示区分，绑定原文、位宽、事件与采样事实。不要通过强制核验赞同测试来解决，也不要简单增加第三次同模型投票。若原文明说 each bit／all bits，才是另一种语义；有歧义应明确保留分歧。

### 5.2 169：候选比较又一次挡住真实进展

旧候选输入声明 x[3:0] 却引用 x[4]；修复后越界消失。两轮 `width_diagnostic_check_complete=True`，`structural_key` 相同，只有功能 `verification_key` 不同。当前 `candidate.py` 的告警消除分支要求同时 `same_structure and same_suite`，导致 `incomparable_preserve_incumbent`，仍交旧代码。

应在共同的结构证据域判断越界是否消除，再独立检查已知功能反例／通过点是否退步。不同测试集的失配数量仍不能直接比较。修复版没有外部单独判级，不能提前声称选择它就会 L3。

### 5.3 13／47／142：规格冲突和默认公式必须分开处理

- 13 的变体文本对 `not` 和 `XOR/AND` 的作用范围不够清楚，提取式与 RTL 括号不同。不能拿通常的加法溢出公式直接覆盖变体要求，也不能据此断定评分器错。
- 47 要求记录 input+1 到历史寄存器，但输出如何依赖该历史的解释需核实。当前 RTL 新增了 d_last，却未用于输出；仅检查时钟间稳定性无法判断这一修改。
- 142 同时出现新条款“加载 data+1”和保留旧 bullet“加载 data”。本轮首稿按新条款通过外评，关系却默认 data，19 个失败点并不自动成为有效 RTL 反例。协议已支持 `load_expression`，但这次模型没有填写，因此不能声称该功能已端到端生效。

## 6. 已修改、未验证和仍未修改：不要混淆

| 项目 | 当前完成程度 | 还缺什么 |
| --- | --- | --- |
| 33 保留反例失败跨层传播 | **本地已修，云端未部署**；本次再次确认云端无 `retained_bound_witness_still_fails` 标记 | 上传后真实模型同题重测；不保证模型下一次必修对 |
| 读题“声称提取但关系为空”的局部恢复 | 已部署 run41／extra4，部分关系成功恢复 | 115／116 仍失败，恢复质量未解决 |
| RecoveryBudget 共享预算 | 已部署；恢复池为总预算 20% 与 180 秒取小值，且保留后续求解时间 | 评估哪些恢复确有贡献，避免花预算修无价值格式 |
| 关系可执行性局部修复 | 已部署；保留合法兄弟关系，不直接授予正确性 | 含时序和不确定映射的端到端成功率仍不足 |
| 场景 JSON schema／驱动约束 | 已部署；输入与采样字段受框架约束 | 不能防止 81 这类语义误判 |
| vector load_expression | 支持泛化表达式、位宽和端口范围，工程回归通过 | 142 本轮漏提取，真实链路贡献未证实 |
| 原生 + AMD 确认位选诊断 | 已部署；16 有结构修复贡献 | 169 比较器仍挡住新候选 |
| 169 结构证据与功能测试键解耦 | **未修改** | 先复现与反退步回归，再实现 |
| 81 数值 1／全 1 语义区分 | **未修改** | 设计源依据与数值编码边界，防止误授权 |
| 66 历史状态、115 角色恢复、116 变量绑定 | 仍有缺口 | 需完整行为和表达覆盖，不按题号补规则 |

33 本地改动位于 `controller.py`、`verification_evidence.py`，测试在 `test_relation_controller_closure.py`。只重用与当前候选执行绑定、相同 test SHA、相同 trace/step/output 的已确认失败；明确回传 rtl_defect 状态，优先处理保留失败，并过滤未确认诊断。不会把同组件其他失败一并授权。

上一轮修复后工程测试记录为 **1018 passed / 102 skipped**，`git diff --check` 通过。本次文档编写没有重跑全部测试。该数字说明工程回归通过，102 个跳过项不是通过，也不代表真实 GPT 的语义正确率。

## 7. 接手后的建议顺序与验收标准

### P0：先把已有证据完整用起来

1. **冻结交接版本与运行快照。** 以 `1e495127fa9714dd1f406348bb881573751facd3` 为当前实现基点，保存运行时源码、配置、依赖与哈希；模型服务参数也单独记录。旧强版本建立独立对照目录，避免覆盖工作区或正在跑的源码。
2. **部署并验证 33 已有修复。** 必须确认第一次可信失败在后续候选仍失败时继续参与决策；若模型仍修错，如实区分模型质量和控制器正确性。
3. **修 169 候选比较。** 在共同结构检查完成时允许确认的越界消除形成结构进展；回放已有功能点拒绝已知退步；测试集不同不比较失配数量。加“结构更好但已知功能变坏”的反例测试。
4. **修 81 数值解释链路。** 明确字面数值、位复制、位宽截断及事件条件；加入 reset=1、reset=全1、改位宽／改名和相反行为对照，不依赖固定英文句子。

### P1：扩大真实可验证范围

5. **时序契约完整性。** 区分输出状态与输入历史，复位优先级、保持、加载表达式、更新前／后采样；重点回归 66／65／47／142。支持未知项，不将常见写法补成规格。
6. **变量／角色绑定一次建立、全链共享。** 使用公开接口真实 packed range，关系、测试和反馈复用同一绑定；重点 115／116／169。不能靠名字 x1→x[1] 猜测。
7. **规格歧义先记为证据不足。** 表达式 AST 和原文范围对齐；发现新旧条款冲突时记录冲突位置。评测侧另行审计，不改变参考答案迎合 Agent。
8. **审查只处理尚未确定的语义。** 已执行输入、输出、时序和数值编码由框架传入；相同候选和依据的超时不重复原样调用。新增调用需说明能消除哪项不确定性。

### P2：在结果稳定后评估成本与泛化

9. **不以“平均只用 100 秒”判定效率最佳。** 900 秒内可增加有明确收益的局部恢复／反例修复，但需预留交付时间。统计读题、规划、测试、核验、修复耗时；区分模型排队与实际推理。不要直接放大全部超时。
10. **做受控 A/B 和消融。** 固定模型、数据集哈希、服务负载和评分配置；比较旧强版本、当前版本、单项修复。报告首稿 L3 数、结构修复 L3 数、功能修复 L3 数、误拒／误修数与耗时，不只报总分。

泛化验收必须从原始公开 prompt 经真实读题到执行完成，至少包含：改端口名、变位宽／上下标、同义表达，以及保留类似措辞但改变复位值／加载表达式／事件／输出行为。手工向执行器喂正确关系只作为单元层验收，不能代替该测试。

推荐阶段：精确复现 33／169／81 → 同行为正反变体 → 上述母题 10 与扩展 8 → 母题 145 与扩展 100。子集有改进再全测；不把子集分数外推成全量增益。

## 8. 必须继续审计的整份脚本重建与规则风险

当前 `deterministic_repair.py` **仍存在**以下分支：公开题面存在、failure 为 functional_mismatch 且 `rtl_repair_allowed=True` 时，调用 `canonical_matrix_rtl` 或 `canonical_window_rtl`，可能替换整份 RTL，设置 `public_rebuild=True`。控制器会清除旧规划约束并重新执行检查。

这与模型逐行修复不同，不能在报告中隐去。本次没有发现该函数继续调用旧 `canonical_sticky_rtl`，也没有因此做删除。具体使用次数需统计各轮 `deterministic_repair.json` 的 public_rebuild 与实际最终候选，不能从函数存在推断每题都用过。

赛方允许通用模板不等于自动认可任何脚本整份重建。交接者应完整描述“模型作用、公共关系来源、何时授权、脚本生成整份 RTL、trace 如何对应”向赛方确认；本文件不作合规保证。不要为维持分数偷偷保留题号答案或按私有参考实现补模板。

## 9. 交接后的第一天建议

先读 `run41/Prob033...` 与 `extra/run4/Prob169...` 的 controller 记录，能最快理解“测试找到错误，但交付仍错”的两类问题；再读扩展 81 的两份核验回答，理解为何模型一致意见不能自动提升权威。

保留旧强版本作为真实母题基准，同时承认其窄入口。当前版本有可复用的表示、执行与证据管理基础，但尚未建立稳定的泛化增益。下一步最有价值的是让已找到的正确证据闭环、消除错误授权，并度量每一条修复路径的贡献，而不是增加更多看起来覆盖题型的分支。

**交接完成标准：队友拿到上述提交中的完整源码及新增模块、知道 Git 版本与云端部署的差异、能运行并找到产物、能按证据复现缺陷、不会把历史分数或工程单测误当当前全量实测。**
