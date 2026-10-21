"""Freeze a reproducible, outcome-blind extra-dataset comparison subset."""
from __future__ import annotations

import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path
import re
import shutil


def family(row: dict, prompt: str) -> str:
    """Reporting strata only, never used by the solving Agent."""
    name = row['parent_name'].lower()
    text = prompt.lower()
    if name.startswith(('kmap', 'truthtable')) or 'karnaugh' in text:
        return 'truth_table_kmap'
    if 'fsm' in name or 'lemmings' in name or 'state machine' in text:
        return 'state_machine'
    if name == 'gshare' or 'branch predictor' in text:
        return 'prediction_memory'
    if 'count' in name or name == 'timer' or 'counter' in text:
        return 'counter_timer'
    if name.startswith(('edgecapture', 'edgedetect')) or name == 'dualedge':
        return 'edge_capture'
    if any(word in name for word in ('shift', 'lfsr', 'rotate', 'rule', 'conway')):
        return 'shift_feedback_cell'
    if 'dff' in name or 'flip-flop' in text:
        return 'register_flipflop'
    if 'adder' in text or 'addsub' in name or 'overflow' in text or 'population count' in text:
        return 'arithmetic'
    if 'mux' in name or 'multiplexer' in text or 'priority encoder' in text:
        return 'selection_encoding'
    return 'combinational_logic'


def choose(rows: list[dict], *, per_category: int, seed: str) -> list[dict]:
    categories = sorted({row['category'] for row in rows})
    if any(sum(row['category'] == cat for row in rows) < per_category for cat in categories):
        raise ValueError('Insufficient active tasks for equal category quotas')
    selected, counts, parents, families = [], Counter(), Counter(), Counter()
    remaining = list(rows)
    while len(selected) < per_category * len(categories):
        eligible = [row for row in remaining if counts[row['category']] < per_category]
        best = min(eligible, key=lambda row: (
            bool(parents[row['parent_name']]), families[row['function_family']],
            counts[row['category']], parents[row['parent_name']],
            hashlib.sha256((seed + ':' + row['task_id']).encode()).hexdigest()))
        selected.append(best)
        remaining.remove(best)
        counts[best['category']] += 1
        parents[best['parent_name']] += 1
        families[best['function_family']] += 1
    return sorted(selected, key=lambda row: row['task_id'])


def prepare_subset(source: Path, output: Path, *, per_category: int = 20,
                   seed: str = 'benchmt-extra100-v1') -> dict:
    source = source.resolve(strict=True)
    output = output.resolve()
    if output.exists() or output == source or source in output.parents:
        raise ValueError('Use a new sibling output directory; existing datasets are preserved')
    manifest_bytes = (source / 'dataset_manifest.json').read_bytes()
    original = json.loads(manifest_bytes)
    rows = []
    for row in original['cases']:
        name = row['task_id']
        if not re.fullmatch(r'Prob\d+_bmt_case_\d+_[a-z_]+', name):
            raise ValueError('Unsafe task identity')
        directory = source / name
        if row.get('status') == 'quarantined' or not directory.is_dir():
            continue
        if directory.is_symlink() or directory.resolve().parent != source:
            raise ValueError('Unexpected task location')
        prompt = (directory / 'prompt.txt').read_bytes()
        if hashlib.sha256(prompt).hexdigest() != row['prompt_sha256']:
            raise ValueError('Prompt changed since source manifest: ' + name)
        rows.append(dict(row, function_family=family(row, prompt.decode('utf-8'))))
    selected = choose(rows, per_category=per_category, seed=seed)
    if len({row['function_family'] for row in selected}) != len({row['function_family'] for row in rows}):
        raise ValueError('Selection failed to cover every available functional stratum')
    output.mkdir(parents=True, exist_ok=False)
    for row in selected:
        src, dst = source / row['task_id'], output / row['task_id']
        shutil.copytree(src, dst)
        before = {str(p.relative_to(src)): hashlib.sha256(p.read_bytes()).hexdigest()
                  for p in src.rglob('*') if p.is_file()}
        after = {str(p.relative_to(dst)): hashlib.sha256(p.read_bytes()).hexdigest()
                 for p in dst.rglob('*') if p.is_file()}
        if before != after:
            raise RuntimeError('Copy integrity failure; do not use partial subset')
    result = dict(source_dataset=str(source),
                  source_manifest_sha256=hashlib.sha256(manifest_bytes).hexdigest(),
                  selection_seed=seed, selection_policy='equal mutation categories; prefer distinct parents; balance functional strata; no grades or solutions consulted',
                  prepared_count=len(selected), quarantined_count=0,
                  category_counts=dict(Counter(row['category'] for row in selected)),
                  function_counts=dict(Counter(row['function_family'] for row in selected)),
                  unique_parents=len({row['parent_name'] for row in selected}),
                  fixture_validation=original.get('fixture_validation'),
                  test_coverage=original.get('test_coverage'), cases=selected)
    (output / 'dataset_manifest.json').write_text(json.dumps(result, indent=2) + '\n', encoding='utf-8')
    (output / 'quarantine.json').write_text('[]\n', encoding='utf-8')
    (output / 'task_ids.txt').write_text('\n'.join(row['task_id'] for row in selected) + '\n', encoding='utf-8')
    return {key: value for key, value in result.items() if key != 'cases'}


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    print(json.dumps(prepare_subset(args.source, args.output), indent=2))
