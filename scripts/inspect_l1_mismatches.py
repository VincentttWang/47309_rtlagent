import json
from pathlib import Path

tasks = [
    'Prob034_bmt_case_0042_operator_substitution',
    'Prob052_bmt_case_0059_branch_selection',
    'Prob062_bmt_case_0065_branch_selection',
    'Prob081_bmt_case_0072_register_progression',
    'Prob105_bmt_case_0084_register_progression',
    'Prob106_bmt_case_0085_branch_selection',
    'Prob107_bmt_case_0085_control_signal_behavior',
    'Prob108_bmt_case_0085_register_progression',
    'Prob123_bmt_case_0094_branch_selection',
    'Prob201_bmt_case_0127_operator_substitution',
    'Prob211_bmt_case_0132_register_progression',
    'Prob243_bmt_case_0141_operator_substitution',
    'Prob244_bmt_case_0141_register_progression',
    'Prob276_bmt_case_0151_operator_substitution',
    'Prob277_bmt_case_0151_register_progression',
    'Prob278_bmt_case_0151_state_transition_behavior'
]

for tid in tasks:
    sol_p = Path('runs/extra/baseline_extra1') / tid / 'solution.v'
    gr_p = Path('runs/extra/baseline_extra1') / 'grading' / 'results' / f'baseline.{tid}.s0.json'
    
    mis = None
    if gr_p.exists():
        with open(gr_p) as f:
            d = json.load(f)
            mis = d.get('mismatches')
            
    code = ""
    if sol_p.exists():
        code = sol_p.read_text(encoding='utf-8', errors='ignore')
        
    print(f"=== {tid} (mis: {mis}) ===")
    lines = [l for l in code.splitlines() if not l.strip().startswith('//') and l.strip()]
    print('\n'.join(lines[:12]))
