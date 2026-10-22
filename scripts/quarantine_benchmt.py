"""Recoverably isolate manually audited dataset fixtures, never solver results."""
from __future__ import annotations

import argparse
from collections import Counter
from datetime import datetime, timezone
import json
from pathlib import Path
import re
import shutil


def quarantine(root: Path, entries: dict[str, str], *, apply: bool = False) -> dict:
    root = root.resolve(strict=True)
    manifest_path = root / 'dataset_manifest.json'
    quarantine_path = root / 'quarantine.json'
    task_ids_path = root / 'task_ids.txt'
    manifest = json.loads(manifest_path.read_text(encoding='utf-8'))
    previous = json.loads(quarantine_path.read_text(encoding='utf-8'))
    rows = {row['task_id']: row for row in manifest['cases']}
    targets = []
    for task_id, reason in entries.items():
        if not re.fullmatch(r'Prob\d+_bmt_case_\d+_[a-z_]+', task_id) or not reason.strip():
            raise ValueError('Invalid identity or empty audit reason')
        source = root / task_id
        destination = root / 'quarantined_fixtures' / task_id
        if task_id not in rows or not source.is_dir() or source.is_symlink() or destination.exists():
            raise ValueError('Task is unavailable or already isolated: ' + task_id)
        if source.resolve().parent != root:
            raise ValueError('Task outside the intended dataset')
        targets.append((task_id, source, destination, reason))
    report = {'dataset': str(root), 'apply': apply, 'entries': entries,
              'active_before': sum((root / name).is_dir() for name in rows),
              'isolated_now': len(targets)}
    report['active_after'] = report['active_before'] - len(targets)
    if not apply:
        return report
    stamp = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')
    audit = root / 'fixture_validation' / ('quarantine_' + stamp)
    audit.mkdir(parents=True, exist_ok=False)
    shutil.copy2(manifest_path, audit / 'dataset_manifest.before.json')
    shutil.copy2(quarantine_path, audit / 'quarantine.before.json')
    if task_ids_path.exists():
        shutil.copy2(task_ids_path, audit / 'task_ids.before.txt')
    (root / 'quarantined_fixtures').mkdir(exist_ok=True)
    moved = []
    try:
        for task_id, source, destination, reason in targets:
            source.rename(destination)
            moved.append((source, destination))
            row = rows[task_id]
            row['status'] = 'quarantined'
            row['reasons'] = [reason]
            row['quarantine_directory'] = str(destination)
            row['fixture_evidence'] = str(audit.relative_to(root) / 'audit.json')
        manifest['prepared_count'] = report['active_after']
        manifest['quarantined_count'] = sum(row.get('status') == 'quarantined' for row in rows.values())
        active = [row for row in manifest['cases'] if (root / row['task_id']).is_dir()
                  and row.get('status') != 'quarantined']
        for key, field in (('category_counts', 'category'), ('function_counts', 'function_family')):
            if key in manifest:
                manifest[key] = dict(Counter(row.get(field, 'unknown') for row in active))
        if 'unique_parents' in manifest:
            manifest['unique_parents'] = len({row.get('parent_name') for row in active})
        isolated = [row for row in manifest['cases'] if row.get('status') == 'quarantined']
        for path, value in ((manifest_path, manifest), (quarantine_path, isolated)):
            pending = audit / (path.name + '.pending')
            pending.write_text(json.dumps(value, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
            pending.replace(path)
        if task_ids_path.exists():
            pending = audit / 'task_ids.pending.txt'
            pending.write_text(''.join(row['task_id'] + '\n' for row in active), encoding='utf-8')
            pending.replace(task_ids_path)
        report['audit_directory'] = str(audit)
        (audit / 'audit.json').write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    except Exception:
        for source, destination in reversed(moved):
            destination.rename(source)
        shutil.copy2(audit / 'dataset_manifest.before.json', manifest_path)
        shutil.copy2(audit / 'quarantine.before.json', quarantine_path)
        if (audit / 'task_ids.before.txt').exists():
            shutil.copy2(audit / 'task_ids.before.txt', task_ids_path)
        raise
    return report


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('dataset', type=Path)
    parser.add_argument('--entry', action='append', required=True, help='exact task_id=audit reason')
    parser.add_argument('--apply', action='store_true')
    args = parser.parse_args()
    entries = dict(entry.split('=', 1) for entry in args.entry)
    if len(entries) != len(args.entry):
        parser.error('Duplicate task IDs')
    print(json.dumps(quarantine(args.dataset, entries, apply=args.apply), ensure_ascii=False, indent=2))
