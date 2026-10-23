import json
from pathlib import Path

runs = [
    ('run40 (母题)', 'runs/run40/grading/grade_report.json'),
    ('run41 (母题)', 'runs/run41/grading/grade_report.json'),
    ('run42 (母题最新 10/23 16:25)', 'runs/run42/grading/grade_report.json'),
    ('extra/baseline_extra1 (扩展基线 10/23 16:26)', 'runs/extra/baseline_extra1/grading/grade_report.json'),
    ('extra/run4 (扩展 10/22)', 'runs/extra/run4/grading/grade_report.json'),
    ('extra/run5 (扩展最新 10/23 13:21)', 'runs/extra/run5/grading/grade_report.json'),
]

for name, path in runs:
    p = Path(path)
    if not p.exists():
        continue
    d = json.loads(p.read_text(encoding='utf-8'))
    print('========================================================================')
    print(f'REPORT: {name}')
    print(f'Total tasks: {d.get("tasks_total")}, Valid: {d.get("valid_count")}')
    print(f'Level counts: {d.get("level_counts")}')
    print(f'Pass@1 mean: {d.get("pass_at_1_mean")}, Capability score (30 max): {d.get("capability_score_30")}')
    print('Task records:')
    for rec in d.get('evaluated_records', []):
        tid = rec.get('task_id')
        lvl = rec.get('level')
        coef = rec.get('coefficient')
        el = rec.get('elapsed_s')
        mis = rec.get('mismatches')
        stages = rec.get('stages', {})
        print(f'  {tid:45s} | L{lvl} (coef {coef}) | mis: {str(mis):5s} | elap: {el}s | stages: {stages}')
