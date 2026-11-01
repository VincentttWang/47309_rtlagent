"""RTLLM/CVDP → 145 同构题目录。

RTLLM 的 tb 实例化的模块名是题目专名（accu / adder_16bit …），而 145 管线固定产出
module TopModule。这里把 tb 里的专名替换为 TopModule，并把参考实现也改名为 TopModule，
使两者能走同一条 run.sh 链路。替换只做整词匹配，且仅在 tb.sv / ref.sv 内进行。
"""
import json, re, shutil
from pathlib import Path

SRC = Path("/workspace/datasets/rtllm/RTL-BenchMT-4a773170f80b80a216a6ecb6b5948f53684eee22/datasets/rtllm_v2.1.json")
DST = Path("/workspace/FPGA_SocChina_2026/tasks_rtllm")
data = json.loads(SRC.read_text(encoding="utf-8"))
if DST.exists():
    shutil.rmtree(DST)
DST.mkdir(parents=True)

log = []
for i, item in enumerate(data, 1):
    name = item["design_name"]
    tb = item.get("testbench") or ""
    ref = item.get("verified") or ""
    # 整词替换：专名 → TopModule
    tb2 = re.sub(r"\b%s\b" % re.escape(name), "TopModule", tb)
    ref2 = re.sub(r"module\s+verified_%s\b" % re.escape(name), "module TopModule", ref)
    if not re.search(r"\bmodule\s+TopModule\b", ref2):
        ref2 = re.sub(r"module\s+\w+", "module TopModule", ref, count=1)
    renamed = (tb2 != tb) or (ref2 != ref)
    d = DST / ("ProbR%02d_%s" % (i, name))
    d.mkdir()
    (d / "prompt.txt").write_text(item.get("design_prompt") or "", encoding="utf-8")
    (d / "tb.sv").write_text(tb2, encoding="utf-8")
    (d / "ref.sv").write_text(ref2, encoding="utf-8")
    (d / "reference").mkdir()
    (d / "reference" / "solution.sv").write_text(ref2, encoding="utf-8")
    (d / "top.txt").write_text("TopModule\n", encoding="utf-8")
    (d / "task.json").write_text(json.dumps({
        "task_id": d.name, "name": name, "category": item.get("design_id") or "",
        "difficulty": "", "top": "TopModule", "part": "xczu3eg-sbva484-1-e", "period_ns": 5,
        "reference_module": "ref.sv", "testbench": "tb.sv", "tb_top": "tb",
        "extra_files": [], "reference": "reference/solution.sv",
        "source": "RTLLM v2.1", "note": "tb/ref 中 %s 已整词替换为 TopModule" % name,
    }, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    log.append((d.name, renamed))

# CVDP 复制为 ProbC*
src = Path("/workspace/FPGA_SocChina_2026/tasks_cvdp")
dst = Path("/workspace/FPGA_SocChina_2026/tasks_cvdp_bench")
if dst.exists():
    shutil.rmtree(dst)
dst.mkdir(parents=True)
nc = 0
for d in sorted(p for p in src.iterdir() if p.is_dir() and p.name.startswith("cvdp_")):
    num = d.name.split("_")[1]
    new = dst / ("ProbC%s_%s" % (num, d.name.split("_", 2)[2]))
    shutil.copytree(d, new)
    tj = new / "task.json"
    if tj.is_file():
        m = json.loads(tj.read_text(encoding="utf-8")); m["task_id"] = new.name
        tj.write_text(json.dumps(m, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    nc += 1

print("RTLLM %d 题（改名成功 %d）→ %s" % (len(log), sum(1 for _, r in log if r), DST))
print("CVDP %d 题 → %s" % (nc, dst))
print("未改名的:", [n for n, r in log if not r][:5])
