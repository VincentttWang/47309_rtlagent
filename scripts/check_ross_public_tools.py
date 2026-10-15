"""Small local Vivado lint smoke tests, without an LLM or benchmark assets."""
import argparse
import hashlib
import json
from pathlib import Path

from fpga_agent.models import VivadoTools
from fpga_agent.vivado_lint import run_public_lint


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--vivado-bin', type=Path, required=True)
    parser.add_argument('--out', type=Path, required=True)
    parser.add_argument('--timeout', type=float, default=90)
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    suffix = '.bat' if (args.vivado_bin/'vivado.bat').is_file() else ''
    tools = VivadoTools(*(args.vivado_bin/(name+suffix) for name in ('vivado','xvlog','xelab','xsim')))
    results = {}
    for name, text in {
        'clean': 'module TopModule(input a, output y); assign y=a; endmodule\n',
        'latch': 'module TopModule(input a, input b, output reg y); always @* if(a) y=b; endmodule\n',
    }.items():
        directory=args.out/name; directory.mkdir(exist_ok=True)
        source=directory/'candidate.sv'; source.write_text(text, encoding='utf-8')
        before=hashlib.sha256(source.read_bytes()).hexdigest()
        result=run_public_lint(tools=tools, source=source, design_top='TopModule',
            part='xczu3eg-sbva484-1-e', run_dir=directory/'lint', timeout_seconds=args.timeout)
        result['source_unchanged']=before == hashlib.sha256(source.read_bytes()).hexdigest()
        results[name]=result
        print(json.dumps({'case':name,'status':result['status'],'findings':result['findings']}, ensure_ascii=False), flush=True)
    passed=(all(r['status']=='completed' and r['source_unchanged'] for r in results.values())
            and any(f['rule_id'].startswith('INFER-1') for f in results['latch']['findings']))
    (args.out/'smoke_summary.json').write_text(json.dumps({'passed':passed,'results':results}, indent=2), encoding='utf-8')
    return 0 if passed else 1


if __name__=='__main__':
    raise SystemExit(main())
