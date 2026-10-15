"""Count recorded public repair evidence; never open private grading artifacts."""
from __future__ import annotations

import argparse
import json
import re
from collections import Counter
from pathlib import Path


def audit(root: Path) -> dict:
    requests, contexts = [], []
    for path in sorted(root.rglob('repair_context.json')):
        if '/controller/rounds/' not in path.as_posix():
            continue
        data = json.loads(path.read_text(encoding='utf-8'))
        failure = data.get('failure') or {}
        contexts.append({'file': str(path), 'stage': failure.get('stage', 'none'),
                         'category': failure.get('category', 'none'),
                         'next_action': data.get('next_action', 'unknown')})
    for path in sorted(root.rglob('request.txt')):
        if '/model_repairs/after_round_' not in path.as_posix():
            continue
        text = path.read_text(encoding='utf-8')
        match = re.search(r'FAILURE:\s*\nstage: ([^\n]+)\ncategory: ([^\n]+)', text)
        stage, category = match.groups() if match else ('unknown', 'unknown')
        diagnostics = text.partition('DIAGNOSTICS:\n')[2].partition('\n\n')[0]
        requests.append({'file': str(path), 'stage': stage, 'category': category,
                         'has_diagnostics': bool(diagnostics.strip() and diagnostics.strip() != '- none'),
                         'has_response_record': (path.parent / 'response.json').is_file(),
                         'attempt_dir': str(path.parents[2])})
    tool_stages = {'compile', 'elaborate', 'simulate', 'synthesize'}
    tool_requests = [r for r in requests if r['stage'] in tool_stages and r['has_diagnostics']]
    return {'scope': 'recorded AWQ Agent public repair requests; retries counted separately',
            'model_repair_requests': len(requests),
            'request_stages': dict(Counter(r['stage'] for r in requests)),
            'tool_diagnostic_requests': len(tool_requests),
            'tool_diagnostic_response_records': sum(r['has_response_record'] for r in tool_requests),
            'tool_diagnostic_attempts': len({r['attempt_dir'] for r in tool_requests}),
            'all_model_repair_attempts': len({r['attempt_dir'] for r in requests}),
            'context_stages': dict(Counter(c['stage'] for c in contexts)),
            'contexts': contexts, 'requests': requests,
            'limitation': 'A request/response record proves use of feedback, not causal improvement or successful repair. Private final grades excluded.'}


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--root', type=Path, default=Path(__file__).resolve().parents[1] / 'runs/awq/agent')
    parser.add_argument('--out', type=Path)
    args = parser.parse_args()
    result = audit(args.root)
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps({k: v for k, v in result.items() if k not in {'requests', 'contexts'}}, ensure_ascii=False, indent=2))
