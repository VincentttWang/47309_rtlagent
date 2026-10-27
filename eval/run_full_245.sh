#!/bin/bash
# ============================================================================
# 245 题全量：145 (tasks_veval) + 50 (RTLLM) + 50 (CVDP)，baseline + agent，串行
#
#   Phase 1  145 题 baseline（单次直出）      -> $OUT/baseline_145
#   Phase 2  145 题 agent（--stream 默认开）   -> $OUT/agent_145
#   Phase 3  RTLLM 50（脚本内含真实基线）      -> $OUT/rtllm_50
#   Phase 4  CVDP  50（脚本内含真实基线）      -> $OUT/cvdp_50
#   Phase 5  汇总三套基准的能力分 / 增益分     -> $OUT/SUMMARY.md
#
# 用法：  setsid nohup bash run_full_245.sh > /tmp/full245.out 2>&1 < /dev/null &
# 监控：  tail -f $OUT/pipeline.log
# ============================================================================
set -uo pipefail

G=/workspace/WYH_FPGA_SocChina/gptoss_20261016_164859_a8636bbc
# 注意：/workspace 是 25GB 的 NFS 卷，模型自己占 22.2GB，只剩约 2.7GB。
# 因此产物默认写到根分区（overlay，1.6TB 可用），避免跑到一半 Enospc。
OUT=${FULL245_OUT:-/root/full245_$(date +%m%d_%H%M)}
LOG="$OUT/pipeline.log"
mkdir -p "$OUT"
cd "$G" || exit 1
export PATH=/opt/python/bin:$PATH
source env.sh >/dev/null 2>&1

log(){ echo "[$(date '+%m-%d %H:%M:%S')] $*" | tee -a "$LOG"; }
phase(){ log "==================== $* ===================="; }

# ---------------------------------------------------------------- preflight
phase "PREFLIGHT"
if ! curl -sf -m 10 http://127.0.0.1:8000/v1/models >/dev/null; then
    log "FATAL 推理服务未就绪（127.0.0.1:8000）"; exit 1
fi
python3 -m fpga_agent.service_health model >/dev/null 2>&1 || { log "FATAL service_health model 失败"; exit 1; }
python3 scripts/verify_declaration.py >/dev/null 2>&1 || { log "FATAL 声明自检失败"; exit 1; }
TFREE=$(df -P "$OUT" | awk 'NR==2{print int($4/1048576)}')
log "preflight ok: 产物分区剩余 ${TFREE}GB  OUT=$OUT"
if [ "$TFREE" -lt 5 ]; then log "FATAL 产物分区不足 5GB"; exit 1; fi
VRAM=$(awk "BEGIN{printf \"%.1f\", $(cat /sys/class/drm/renderD135/device/mem_info_vram_used)/1073741824}")
log "显存占用 ${VRAM} GB（上限 32）"

T0=$(date +%s)

# ------------------------------------------------------- Phase 1: baseline 145
phase "PHASE 1/4  baseline 145"
python3 -u scripts/bench.py --mode baseline --all --grade --workers 3 \
        --output-dir "$OUT/baseline_145" >> "$OUT/phase1_baseline145.log" 2>&1
RC1=$?
log "PHASE 1 rc=$RC1  用时 $(( $(date +%s) - T0 ))s"

# ---------------------------------------------------------- Phase 2: agent 145
phase "PHASE 2/4  agent 145 (--stream 默认开启)"
T1=$(date +%s)
python3 -u scripts/bench.py --mode agent --all --grade --workers 3 \
        --output-dir "$OUT/agent_145" >> "$OUT/phase2_agent145.log" 2>&1
RC2=$?
log "PHASE 2 rc=$RC2  用时 $(( $(date +%s) - T1 ))s"

# ------------------------------------------------------------- Phase 3: RTLLM 50
phase "PHASE 3/4  RTLLM 50（脚本内含真实基线采集）"
T2=$(date +%s)
RTLLM_OUTPUT_DIR="$OUT/rtllm_50" \
    python3 -u /workspace/WYH_FPGA_SocChina/run_rtllm_v3_full_50.py >> "$OUT/phase3_rtllm50.log" 2>&1
RC3=$?
log "PHASE 3 rc=$RC3  用时 $(( $(date +%s) - T2 ))s"

# --------------------------------------------------------------- Phase 4: CVDP 50
phase "PHASE 4/4  CVDP 50（脚本内含真实基线采集）"
T3=$(date +%s)
CVDP_OUTPUT_DIR="$OUT/cvdp_50" \
    python3 -u /workspace/FPGA_SocChina_2026/run_cvdp_50_benchmark.py >> "$OUT/phase4_cvdp50.log" 2>&1
RC4=$?
log "PHASE 4 rc=$RC4  用时 $(( $(date +%s) - T3 ))s"

# ----------------------------------------------------------------- Phase 5: 汇总
phase "PHASE 5/5  汇总"
TOTAL=$(( $(date +%s) - T0 ))
python3 - "$OUT" <<'PY' 2>&1 | tee -a "$LOG"
import json, os, sys
out = sys.argv[1]
COEFF = {0: 0.0, 1: 0.2, 2: 0.7, 3: 1.0}

def fmt(x): return "—" if x is None else f"{x:.4f}"

def levels(p):
    """grade_report.json -> {task_id: level}"""
    if not os.path.isfile(p):
        return {}
    d = json.load(open(p))
    return {r.get("task_id"): r.get("level") for r in (d.get("evaluated_records") or [])}

def final_report(p):
    if not os.path.isfile(p):
        return None
    d = json.load(open(p))
    s, tasks = d.get("summary") or {}, d.get("tasks") or []
    # 官方口径（SCORING.md 3.1）：题集得分 = Σ(题目系数)/题数，即 mean_coefficient。
    # pass_at_1 只是 L3 占比，会把 L1(0.2)/L2(0.7) 的分数整段丢掉，不能用来当 b/a。
    a = s.get("agent_mean_coefficient")
    b = s.get("baseline_mean_coefficient")
    if a is None:
        a = s.get("agent_pass_at_1")
    if b is None:
        b = s.get("baseline_pass_at_1")
    if a is None and tasks:
        a = sum(COEFF.get(t.get("agent_level"), 0.0) for t in tasks) / len(tasks)
    if b is None and tasks:
        b = sum(COEFF.get(t.get("baseline_level"), 0.0) for t in tasks) / len(tasks)
    return (s.get("total_tasks") or len(tasks), b, a,
            sum(1 for t in tasks if t.get("baseline_level") == 3),
            sum(1 for t in tasks if t.get("agent_level") == 3))

rows = []

# ---- 145 母题：agent 与 baseline 是两次独立跑，按 task_id 合并 ----
A = levels(os.path.join(out, "agent_145", "grading", "grade_report.json"))
B = levels(os.path.join(out, "baseline_145", "grading", "grade_report.json"))
if A:
    keys = [k for k in A if A.get(k) is not None]
    a = sum(COEFF.get(A[k], 0.0) for k in keys) / len(keys)
    bk = [k for k in keys if k in B]
    b = sum(COEFF.get(B[k], 0.0) for k in bk) / len(bk) if bk else None
    rows.append(("145 母题", len(keys), b, a,
                 sum(1 for k in bk if B[k] == 3) if bk else None,
                 sum(1 for k in keys if A[k] == 3),
                 f"baseline 覆盖 {len(bk)}/{len(keys)} 题"))

for name, sub, fname in [("RTLLM 50", "rtllm_50", "rtllm_v3_full_50_final_report.json"),
                         ("CVDP 50", "cvdp_50", "cvdp_50_final_report.json")]:
    r = final_report(os.path.join(out, sub, fname))
    if r:
        rows.append((name, *r, ""))

lines = ["# 245 题全量汇总", "",
         "| 基准 | 题数 | 基线 L3 | Agent L3 | 基线 b | 方案 a | g | 增益分/40 | 能力分/30 | 备注 |",
         "|---|---|---|---|---|---|---|---|---|---|"]
tot_n = tot_b = tot_a = 0.0
for name, n, b, a, bl3, al3, note in rows:
    g = None if (a is None or b is None or b >= 1) else (a - b) / (1 - b)
    gain = None if g is None else 40 * min(g / 0.6, 1.0)
    cap = None if a is None else 30 * a
    lines.append(f"| {name} | {n} | {bl3 if bl3 is not None else '—'} | {al3 if al3 is not None else '—'} "
                 f"| {fmt(b)} | {fmt(a)} | {fmt(g)} | "
                 f"{'—' if gain is None else f'{gain:.2f}'} | {'—' if cap is None else f'{cap:.2f}'} | {note} |")
    if n and b is not None and a is not None:
        tot_n += n; tot_b += b * n; tot_a += a * n

if tot_n:
    Bt, At = tot_b / tot_n, tot_a / tot_n
    G = (At - Bt) / (1 - Bt) if Bt < 1 else None
    lines += ["", f"**三套合并（按题数加权，n={int(tot_n)}）**：b={Bt:.4f}  a={At:.4f}  "
                  f"g={('—' if G is None else f'{G:.4f}')}  "
                  f"增益分={('—' if G is None else f'{40*min(G/0.6,1.0):.2f}')}/40  "
                  f"能力分={30*At:.2f}/30",
              "", "> 增益项满分线 g=0.6；能力项 = 30 × 加权通过率（L0=0/L1=0.2/L2=0.7/L3=1.0）"]
md = "\n".join(lines)
open(os.path.join(out, "SUMMARY.md"), "w").write(md + "\n")
print(md)
PY

log "PHASE 5 完成"
log "TOTAL 用时 $(( TOTAL / 60 )) 分钟；产物：$OUT/SUMMARY.md"
log "ALL DONE rc=[$RC1,$RC2,$RC3,$RC4]"
