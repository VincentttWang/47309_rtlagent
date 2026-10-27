import json
from pathlib import Path

def print_sim(path):
    print("=== SIMS FOR:", path)
    for line in open(path):
        d = json.loads(line)
        if d.get('tool') == 'simulate':
            excerpt = d.get('excerpt', '')
            print("SIM EXCERPT:", excerpt[-300:].replace('\n', ' '))
        if d.get('tool') == 'agent_final_artifact':
            print("FINAL ARTIFACT:", d)

print_sim('/workspace/WYH_FPGA_SocChina/gptoss_20261016_164859_a8636bbc/runs/verify_prob081/Prob081_bmt_case_0072_register_progression/trace.jsonl')
print_sim('/workspace/WYH_FPGA_SocChina/gptoss_20261016_164859_a8636bbc/runs/extra/run8/Prob081_bmt_case_0072_register_progression/trace.jsonl')
