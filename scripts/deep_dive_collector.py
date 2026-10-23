import json
import re
from pathlib import Path

# Load audit
with open('docs/benchmt_extra100_audit_20261022.json', 'r', encoding='utf-8') as f:
    audit = json.load(f)
q_map = audit.get('quarantine_by_number', {})
retained_notes = audit.get('retained_notes', {})

def analyze_task(run_name, run_dir, task_id):
    tp = Path(run_dir) / task_id
    res = {'task_id': task_id, 'run': run_name}
    
    # grading result
    gr_p = Path(run_dir) / 'grading' / 'results' / f'agent.{task_id}.s0.json'
    if gr_p.exists():
        with open(gr_p, 'r', encoding='utf-8') as f:
            gr = json.load(f)
        res['level'] = gr.get('level')
        res['mismatches'] = gr.get('mismatches')
        res['stages'] = gr.get('stages')
    
    # solution
    sol_p = tp / 'solution.v'
    if sol_p.exists():
        res['solution_v'] = sol_p.read_text(encoding='utf-8', errors='ignore')
    
    # trace / prompt
    trace_p = tp / 'trace.jsonl'
    if trace_p.exists():
        with open(trace_p, 'r', encoding='utf-8') as f:
            for line in f:
                row = json.loads(line)
                if row.get('tool') == 'public_reading':
                    res['reading'] = row.get('reading')
                elif row.get('tool') == 'agent_result':
                    res['termination_reason'] = row.get('termination_reason')

    return res

# Focus tasks:
# 1. Mother tasks in run42
mother_tasks = ['Prob066_edgecapture', 'Prob116_m2014_q3', 'Prob115_shift18', 'Prob033_ece241_2014_q1c']

# 2. Extra tasks in run5 and run4
extra_agent_tasks = [
    'Prob065_bmt_case_0065_register_progression',
    'Prob081_bmt_case_0072_register_progression',
    'Prob013_bmt_case_0032_operator_substitution',
    'Prob047_bmt_case_0053_register_progression',
    'Prob169_bmt_case_0115_branch_selection',
]

print("=== MOTHER TASKS ANALYSIS ===")
for tid in mother_tasks:
    # check run42
    info = analyze_task('run42', 'runs/run42', tid)
    print(f"\n--- {tid} (run42) ---")
    print(f"Level: {info.get('level')}, Mismatches: {info.get('mismatches')}, Term: {info.get('termination_reason')}")
    if info.get('solution_v'):
        print("Generated Solution snippet:")
        print('\n'.join(info['solution_v'].strip().splitlines()[:25]))

print("\n=== EXTRA AGENT TASKS ANALYSIS ===")
for tid in extra_agent_tasks:
    # check run5 first then run4
    run_dir = 'runs/extra/run5' if (Path('runs/extra/run5') / tid).exists() else 'runs/extra/run4'
    run_name = 'extra/run5' if run_dir == 'runs/extra/run5' else 'extra/run4'
    info = analyze_task(run_name, run_dir, tid)
    print(f"\n--- {tid} ({run_name}) ---")
    print(f"Level: {info.get('level')}, Mismatches: {info.get('mismatches')}, Term: {info.get('termination_reason')}")
    if info.get('solution_v'):
        print("Generated Solution snippet:")
        print('\n'.join(info['solution_v'].strip().splitlines()[:25]))
