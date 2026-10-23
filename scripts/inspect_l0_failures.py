import json
from pathlib import Path

for tid in [
    'Prob022_bmt_case_0036_register_progression',
    'Prob110_bmt_case_0087_branch_selection',
    'Prob136_bmt_case_0099_state_transition_behavior',
    'Prob165_bmt_case_0113_branch_selection',
    'Prob166_bmt_case_0113_control_signal_behavior',
    'Prob197_bmt_case_0126_operator_substitution',
    'Prob253_bmt_case_0145_control_signal_behavior',
    'Prob268_bmt_case_0149_state_transition_behavior',
]:
    gr_p = Path('runs/extra/baseline_extra1') / 'grading' / 'results' / f'baseline.{tid}.s0.json'
    if gr_p.exists():
        with open(gr_p) as f:
            d = json.load(f)
        log_txt = d.get('sim_log') or d.get('log') or str(d.get('tool_error'))
        print(f"=== {tid} ===")
        # print error lines
        if log_txt:
            err_lines = [l for l in log_txt.splitlines() if 'error' in l.lower() or 'fatal' in l.lower() or 'fail' in l.lower()]
            print('\n'.join(err_lines[:5]))
            if not err_lines:
                print(log_txt[:300])
        else:
            print("No log")
    else:
        print("Missing file:", gr_p)
