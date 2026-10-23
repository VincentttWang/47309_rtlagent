import json
from pathlib import Path
import re

with open('docs/benchmt_extra100_audit_20261022.json', 'r', encoding='utf-8') as f:
    audit = json.load(f)
q_map = audit.get('quarantine_by_number', {})

with open('runs/extra/baseline_extra1/grading/grade_report.json', 'r', encoding='utf-8') as f:
    base = json.load(f)

records = base.get('evaluated_records', [])

unpassed = []
for r in records:
    if r.get('level', 0) < 3:
        tid = r['task_id']
        m_case = re.search(r'bmt_case_(\d+)', tid)
        cnum = str(int(m_case.group(1))) if m_case else ""
        if cnum in q_map:
            continue # skip quarantined
        unpassed.append(r)

print(f"Total active unpassed in baseline: {len(unpassed)}")

summary_data = []

for u in sorted(unpassed, key=lambda x: x['task_id']):
    tid = u['task_id']
    lvl = u.get('level', 0)
    mis = u.get('mismatches')
    stages = u.get('stages', {})
    
    tp = Path('runs/extra/baseline_extra1') / tid
    sol_snippet = ""
    error_snippet = ""
    
    # read solution
    sol_f = tp / 'solution.v'
    if sol_f.exists():
        lines = sol_f.read_text(encoding='utf-8', errors='ignore').splitlines()
        sol_snippet = '\n'.join(lines[:20])
        
    # read grading result
    gr_p = Path('runs/extra/baseline_extra1') / 'grading' / 'results' / f'agent.{tid}.s0.json'
    if gr_p.exists():
        try:
            with open(gr_p, 'r', encoding='utf-8') as gf:
                gd = json.load(gf)
            if 'sim_log' in gd and gd['sim_log']:
                error_snippet = gd['sim_log'][-500:]
            elif 'log' in gd and gd['log']:
                error_snippet = gd['log'][-500:]
            elif 'tool_error' in gd and gd['tool_error']:
                error_snippet = str(gd['tool_error'])
        except:
            pass

    # read trace public reading or prompt
    reading_reason = ""
    trace_f = tp / 'trace.jsonl'
    if trace_f.exists():
        with open(trace_f, 'r', encoding='utf-8') as tf:
            for l in tf:
                row = json.loads(l)
                if row.get('tool') == 'public_reading':
                    reading_reason = row.get('reading', {}).get('reason', '')
                    break

    summary_data.append({
        'task_id': tid,
        'level': lvl,
        'mismatches': mis,
        'stages': stages,
        'sol_snippet': sol_snippet,
        'error_snippet': error_snippet,
        'reading_reason': reading_reason,
    })

print(f"Collected {len(summary_data)} active unpassed tasks details.")
with open('scripts/baseline_unpassed_summary.json', 'w', encoding='utf-8') as out_f:
    json.dump(summary_data, out_f, indent=2, ensure_ascii=False)
print("Saved to scripts/baseline_unpassed_summary.json")

print(f"\nTotal active unpassed baseline tasks: {len(summary_data)}")
l0 = [d for d in summary_data if d['level'] == 0]
l1 = [d for d in summary_data if d['level'] == 1]
print(f"Level 0 (Compile / Elaborate fail): {len(l0)}")
for d in l0:
    print(f"  {d['task_id']:48} | stages: {d['stages']}")
    if d['error_snippet']:
        print("    Error:", d['error_snippet'].strip().splitlines()[-1])

print(f"\nLevel 1 (Simulation mismatch): {len(l1)}")
for d in l1:
    print(f"  {d['task_id']:48} | mis: {d['mismatches']}")
