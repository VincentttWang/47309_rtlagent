"""Package BenchMT variants for the existing bench.py / AMD scorer.

Dataset preparation only: never changes a prompt, design logic, test stimulus,
solver or grading policy. Reference RTL is evaluator-only. No model is called.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'agent'))
from fpga_agent.rtl_frontend import analyze_interface


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def reference_copy(source: str) -> str:
    """Rename only the evaluator copy's module identifier, not its behavior."""
    masked = re.sub(r'//[^\n]*|/\*[\s\S]*?\*/|"(?:\\.|[^"\\])*"',
                    lambda m: re.sub(r'[^\n]', ' ', m[0]), source)
    if re.search(r'\bmodule\s+(?:(?:automatic|static)\s+)?RefModule\b', masked):
        raise ValueError('reference already contains a RefModule declaration')
    matches = list(re.finditer(
        r'\bmodule\s+(?:(?:automatic|static)\s+)?(?P<name>TopModule)\b', masked))
    if len(matches) != 1:
        raise ValueError('exactly one TopModule declaration required')
    edits = [matches[0].span('name')]
    edits += [m.span('name') for m in re.finditer(r'\bendmodule\s*:\s*(?P<name>TopModule)\b', masked)]
    for start, end in sorted(edits, reverse=True):
        source = source[:start] + 'RefModule' + source[end:]
    return source


def prepare(source: Path, destination: Path) -> dict:
    source, destination = source.resolve(), destination.resolve()
    if destination.exists():
        raise FileExistsError('Existing output preserved: ' + str(destination))
    if source == destination or source in destination.parents:
        raise ValueError('Output must be separate from the immutable source dataset')
    parent_file = source / 'datasets/verilogeval_human_v2.json'
    parent_bytes = parent_file.read_bytes()
    parents = json.loads(parent_bytes)
    by_name = {r['name']: r for r in parents}
    if len(by_name) != len(parents):
        raise ValueError('duplicate parent dataset names')
    cases = sorted((source / 'expanded_cases/by_source/verilogeval_v2').glob('*/variants/*/case.json'))
    if not cases:
        raise ValueError('No VerilogEval variants found; refusing an empty task pool')
    rows, payloads, seen = [], [], set()
    for index, metadata_path in enumerate(cases, 1):
        metadata_bytes = metadata_path.read_bytes()
        meta = json.loads(metadata_bytes)
        case_id = meta.get('case_id', '')
        if not re.fullmatch(r'VE2_case_\d+_[a-z_]+', case_id) or case_id in seen:
            raise ValueError('invalid or duplicate variant identity')
        seen.add(case_id)
        name = meta.get('task_id', '').removeprefix('VerilogEvalHumanV2-')
        parent = by_name.get(name)
        prompt = (metadata_path.parent / 'description.txt').read_bytes()
        rtl = (metadata_path.parent / 'golden_rtl.sv').read_bytes()
        task_id = f'Prob{index:03d}_bmt_' + case_id.removeprefix('VE2_')
        row = dict(task_id=task_id, variant_id=case_id, parent_name=name,
                   category=meta.get('shift_category'), source_directory=str(metadata_path.parent),
                   prompt_sha256=sha(prompt), reference_source_sha256=sha(rtl),
                   metadata_sha256=sha(metadata_bytes), status='quarantined', reasons=[])
        if not parent or not parent.get('test') or not parent.get('reference'):
            row['reasons'].append('parent evaluator assets missing')
        elif not prompt.strip() or meta.get('top_module') != 'TopModule':
            row['reasons'].append('empty prompt or unsupported module identity')
        else:
            original = analyze_interface(parent['reference'], 'RefModule')
            variant = analyze_interface(rtl.decode('utf-8'), 'TopModule')
            if 'unavailable' in (original['status'], variant['status']):
                raise RuntimeError('Pinned pyslang frontend unavailable; no dataset written')
            if original['status'] != 'parsed' or variant['status'] != 'parsed':
                row['reasons'].append('interface parsing failed')
                row['frontend_status'] = dict(parent=original['status'], variant=variant['status'],
                                              variant_reason=variant.get('reason'))
            elif original['ports'] != variant['ports']:
                row['reasons'].append('variant and parent public interfaces differ')
                row['interface_comparison'] = dict(parent=original['ports'], variant=variant['ports'])
            elif 'RefModule' not in parent['test']:
                row['reasons'].append('parent test does not bind an external reference')
            else:
                try:
                    reference = reference_copy(rtl.decode('utf-8')).encode('utf-8')
                except ValueError as error:
                    row['reasons'].append(str(error))
                else:
                    test = parent['test'].encode('utf-8')
                    row.update(status='prepared_fixture_validation_pending',
                               testbench_sha256=sha(test), reference_evaluator_sha256=sha(reference),
                               transformations=['evaluator copy: TopModule identifier -> RefModule'])
                    task = dict(task_id=task_id, top='TopModule', part='xczu3eg-sbva484-1-e',
                                period_ns=5, reference_module='ref.sv', testbench='tb.sv',
                                tb_top='tb', extra_files=[], source='RTL-BenchMT/VerilogEval-v2/expanded',
                                variant_id=case_id, parent_name=name)
                    payloads.append((task_id, prompt, rtl, reference, test, task))
        rows.append(row)
    # All discovery/validation completes before creating a fresh output.
    destination.mkdir(parents=True, exist_ok=False)
    for task_id, prompt, rtl, reference, test, task in payloads:
        directory = destination / task_id
        directory.mkdir()
        (directory / 'prompt.txt').write_bytes(prompt)  # Byte-for-byte original public prompt.
        (directory / 'ref.sv').write_bytes(reference)
        (directory / 'tb.sv').write_bytes(test)  # Original differential test, no behavior edits.
        (directory / 'reference').mkdir()
        (directory / 'reference/solution.sv').write_bytes(rtl)  # Fixture self-check only.
        (directory / 'task.json').write_text(json.dumps(task, indent=2), encoding='utf-8')
    manifest = dict(source_root=str(source), parent_dataset_sha256=sha(parent_bytes),
                    variant_count=len(rows), prepared_count=len(payloads),
                    quarantined_count=len(rows)-len(payloads),
                    prompt_policy='description.txt copied byte-for-byte; no interface or answer added',
                    solver_changed=False, scorer_changed=False,
                    fixture_validation='pending; static interface agreement is not an execution verdict',
                    test_coverage='inherited parent stimulus; completeness for changed behavior not proven',
                    cases=rows)
    (destination / 'dataset_manifest.json').write_text(json.dumps(manifest, indent=2), encoding='utf-8')
    (destination / 'quarantine.json').write_text(json.dumps(
        [r for r in rows if r['status']=='quarantined'], indent=2), encoding='utf-8')
    return manifest


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    result = prepare(args.source, args.output)
    print(json.dumps({k:result[k] for k in ('variant_count','prepared_count','quarantined_count')}, indent=2))


if __name__ == '__main__':
    main()
