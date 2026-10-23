import json
import re
from pathlib import Path

# 1. Load audit
with open('docs/benchmt_extra100_audit_20261022.json', 'r', encoding='utf-8') as f:
    audit = json.load(f)

q_map = audit.get('quarantine_by_number', {})
retained_notes = audit.get('retained_notes', {})

print(f"Loaded audit: {len(q_map)} quarantined, {len(retained_notes)} retained notes")

# Let's inspect baseline_extra1, run4, run5
for name, p in [
    ('baseline_extra1', 'runs/extra/baseline_extra1/grading/grade_report.json'),
    ('extra/run4', 'runs/extra/run4/grading/grade_report.json'),
    ('extra/run5', 'runs/extra/run5/grading/grade_report.json'),
    ('run40 (Mother)', 'runs/run40/grading/grade_report.json'),
    ('run41 (Mother)', 'runs/run41/grading/grade_report.json'),
    ('run42 (Mother)', 'runs/run42/grading/grade_report.json'),
]:
    p = Path(p)
    if not p.exists():
        print(f"Skipping {name}, not found")
        continue
    with open(p, 'r', encoding='utf-8') as f:
        rep = json.load(f)
    records = rep.get('evaluated_records', [])
    print(f"\n=======================================================")
    print(f"{name}: Total {len(records)} tasks")
    
    unpassed = [r for r in records if r.get('level', 0) < 3]
    print(f"Unpassed count: {len(unpassed)}")
    for u in unpassed:
        tid = u['task_id']
        lvl = u.get('level', 0)
        mis = u.get('mismatches')
        elap = u.get('elapsed_seconds', 0)
        # determine if quarantined or active
        m_case = re.search(r'bmt_case_(\d+)', tid)
        m_prob = re.search(r'Prob(\d+)', tid)
        status_note = ""
        if m_case:
            cnum = str(int(m_case.group(1)))
            if cnum in q_map:
                status_note = f"[QUARANTINED: case {cnum} - {q_map[cnum][:35]}...]"
            else:
                status_note = f"[ACTIVE: case {cnum}]"
        elif m_prob:
            pnum = str(int(m_prob.group(1)))
            if pnum in q_map:
                status_note = f"[QUARANTINED: prob {pnum}]"
            else:
                status_note = f"[MOTHER/ACTIVE: prob {pnum}]"
        print(f"  {tid:45} | L{lvl} | mis:{str(mis):4} | {elap:4.1f}s | {status_note}")
