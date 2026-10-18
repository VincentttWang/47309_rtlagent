#!/usr/bin/env bash
# Explicit deployment/build step, NEVER called by run.sh or inference startup.
# Supply an offline wheelhouse matching the target Python/OS/architecture.
set -euo pipefail
root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
wheelhouse="${1:?Usage: bash serve/install_frontend.sh /absolute/offline/wheelhouse}"
test -d "$wheelhouse"
python3 -m pip install --no-index --find-links "$wheelhouse" -r "$root/agent/frontend-requirements.txt"
PYTHONPATH="$root/agent${PYTHONPATH:+:$PYTHONPATH}" python3 - <<'PY'
from fpga_agent.rtl_frontend import analyze_interface, constant_expression
facts = analyze_interface('module TopModule(input [3:0] a, output [3:0] q); assign q=a; endmodule')
assert facts['status'] == 'parsed' and facts['version'] == '12.0.0', facts
assert constant_expression("a+1'b1", {'a': 4}, {'a': 15}) == (0, 4)
print('Offline pyslang frontend validated; AMD acceptance remains separate.')
PY
