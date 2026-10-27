import subprocess, json

cmd = '''python3 -c "
import json
d = json.load(open('/workspace/WYH_FPGA_SocChina/gptoss_20261016_164859_a8636bbc/runs/verify_prob066/grading/grade_report.json'))
print(list(d.keys())[:10])
for k, v in d.items():
    if '066' in k:
        print(k, v)
"'''

out = subprocess.check_output(['ssh', 'amd-cloud', cmd]).decode('utf-8', errors='ignore')
print(out)
