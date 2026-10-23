from pathlib import Path

for tid in ['Prob197_bmt_case_0126_operator_substitution', 'Prob253_bmt_case_0145_control_signal_behavior', 'Prob268_bmt_case_0149_state_transition_behavior']:
    p = Path('runs/extra/baseline_extra1') / tid / 'solution.v'
    print(f"=== {tid} ===")
    lines = p.read_text(encoding='utf-8', errors='ignore').splitlines()
    print('\n'.join(lines[:30]))
