"""Prepare and verify a non-destructive run-layout migration.

Directory moves are performed separately with native PowerShell Move-Item.
This utility performs only inventory and bulk mechanical path relocation.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
import zipfile
from pathlib import Path


def digest(data):
    return hashlib.sha256(data).hexdigest()


def relocate(path, moves):
    for move in sorted(moves, key=lambda m: len(m['old']), reverse=True):
        if path == move['old'] or path.startswith(move['old'] + '/'):
            return move['new'] + path[len(move['old']):]
    return path


def replacements(moves):
    pairs = {}
    for move in moves:
        old, new = move['old'], move['new']
        pairs[old.encode()] = new.encode()
        pairs[old.replace('/', '\\').encode()] = new.replace('/', '\\').encode()
        pairs[old.replace('/', '\\\\').encode()] = new.replace('/', '\\\\').encode()
    ordered = sorted(pairs, key=len, reverse=True)
    regex = re.compile(b'|'.join(re.escape(k) + rb'(?=$|[/\\\s\x22\x27`)])' for k in ordered), re.I)
    folded = {k.lower(): v for k, v in pairs.items()}
    return lambda data: regex.sub(lambda m: folded[m[0].lower()], data)


def markdown_links(data, old_file, new_file, root, moves):
    """Relocate relative links when the document itself also changes depth."""
    def replace_link(match):
        target = match[1].decode('utf-8')
        if not target or re.match(r'^[a-zA-Z]+:', target) or target.startswith(('/', '#', '<')):
            return match[0]
        path, separator, fragment = target.partition('#')
        if '?' in path or ' ' in path:
            return match[0]
        resolved = (old_file.parent / path).resolve()
        if not resolved.is_relative_to(root):
            return match[0]
        relocated = root / relocate(resolved.relative_to(root).as_posix(), moves)
        if not relocated.exists():
            return match[0]  # Existing broken links are not invented or repaired by guessing.
        relative = Path(os.path.relpath(relocated, new_file.parent)).as_posix()
        return b'](' + (relative + (separator + fragment if separator else '')).encode('utf-8') + b')'
    try:
        return re.sub(rb'\]\(([^)\r\n]*)\)', replace_link, data)
    except UnicodeDecodeError:
        return data


def prepare(root, manifest):
    if manifest.exists():
        raise RuntimeError('Migration manifest already exists; never replace an existing inventory')
    runs = root / 'runs'
    moves = []
    def add(source, dest):
        if not source.resolve().is_relative_to(runs.resolve()) or not dest.resolve().is_relative_to(runs.resolve()):
            raise RuntimeError('Move outside runs')
        if source.is_symlink() or dest.exists():
            raise RuntimeError(f'Unsafe or occupied destination: {dest}')
        moves.append({'old': source.relative_to(root).as_posix(), 'new': dest.relative_to(root).as_posix()})
    for source in sorted(runs.iterdir()):
        if not source.is_dir() or source.name in {'awq', 'archive', 'development', 'migration'}:
            continue
        if source.name in {'benchmarks', 'official_baseline'}:
            category = 'agent' if source.name == 'benchmarks' else 'baseline'
            for child in sorted(source.iterdir()):
                if child.name.startswith('qwen3_14b_awq'):
                    add(child, runs / 'awq' / category / child.name)
                else:
                    add(child, runs / 'archive' / category / child.name)
        elif source.name == '080_rescore_20261006':
            add(source, runs / 'awq' / 'regrading' / source.name)
        elif source.name == 'experiment_index':
            add(source, runs / 'awq' / 'index')
        else:
            add(source, runs / 'development' / source.name)
    files = []
    for move in moves:
        source = root / move['old']
        for file in ([source] if source.is_file() else source.rglob('*')):
            if file.is_file():
                relative = file.relative_to(root).as_posix()
                files.append({'old': relative, 'new': relocate(relative, moves), 'sha256': digest(file.read_bytes())})
    manifest.parent.mkdir(parents=True, exist_ok=True)
    manifest.write_text(json.dumps({'root': str(root), 'moves': moves, 'files': files}, indent=2), encoding='utf-8')
    print(json.dumps({'moves': len(moves), 'files': len(files), 'manifest': str(manifest)}))


def rewrite(root, manifest):
    plan = json.loads(manifest.read_text(encoding='utf-8'))
    transform = replacements(plan['moves'])
    # Raw transcripts and executable/generated RTL are immutable evidence.
    suffixes = {'.json', '.jsonl', '.csv', '.md', '.txt', '.tcl', '.xml', '.xdc', '.yaml', '.yml'}
    files = {root / f['new'] for f in plan['files'] if Path(f['new']).suffix.lower() in suffixes}
    tracked = subprocess.check_output(['git', 'ls-files', '-z'], cwd=root).decode('utf-8').split('\0')
    files.update(root / p for p in tracked if p and not p.startswith('runs/')
                 and Path(p).suffix.lower() in {'.md', '.json', '.yaml', '.yml', '.ps1', '.sh'})
    backup = manifest.with_name('original_path_records.zip')
    if backup.exists():
        raise RuntimeError('Backup already exists; do not replay a completed rewrite')
    changed = []
    original_paths = {f['new']: f['old'] for f in plan['files']}
    with zipfile.ZipFile(backup, 'w', zipfile.ZIP_DEFLATED) as archive:
        for file in sorted(files):
            if not file.is_file():
                continue
            data = file.read_bytes()
            if b'\0' in data:
                continue
            name = file.relative_to(root).as_posix()
            updated = markdown_links(data, root / original_paths.get(name, name), file, root, plan['moves']) if file.suffix == '.md' else data
            updated = transform(updated)
            if data != updated:
                original_stat = file.stat()
                name = file.relative_to(root).as_posix()
                archive.writestr(name, data)
                file.write_bytes(updated)
                os.utime(file, ns=(original_stat.st_atime_ns, original_stat.st_mtime_ns))
                changed.append({'file': name, 'before': digest(data), 'after': digest(updated)})
    manifest.with_name('relocated_records.json').write_text(json.dumps(changed, indent=2), encoding='utf-8')
    print(json.dumps({'relocated_records': len(changed), 'backup': str(backup)}))


def verify(root, manifest):
    plan = json.loads(manifest.read_text(encoding='utf-8'))
    changed = {r['file']: r for r in json.loads(manifest.with_name('relocated_records.json').read_text())}
    errors = []
    for item in plan['files']:
        file = root / item['new']
        if not file.is_file():
            errors.append('missing: ' + item['new'])
            continue
        expected = changed.get(item['new'], {}).get('after', item['sha256'])
        if digest(file.read_bytes()) != expected:
            errors.append('hash mismatch: ' + item['new'])
    with zipfile.ZipFile(manifest.with_name('original_path_records.zip')) as archive:
        originals = {f['new']: f['sha256'] for f in plan['files']}
        for name in archive.namelist():
            expected = originals.get(name, changed[name]['before'])
            if digest(archive.read(name)) != expected:
                errors.append('backup mismatch: ' + name)
    for move in plan['moves']:
        if (root / move['old']).exists():
            errors.append('old path still exists: ' + move['old'])
    result = {'verified_files': len(plan['files']), 'relocated_records': len(changed), 'errors': errors}
    manifest.with_name('verification.json').write_text(json.dumps(result, indent=2), encoding='utf-8')
    print(json.dumps(result))
    if errors:
        raise RuntimeError('Migration integrity verification failed')


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('action', choices=['prepare', 'rewrite', 'verify'])
    parser.add_argument('--root', type=Path, default=Path(__file__).resolve().parents[1])
    args = parser.parse_args()
    root = args.root.resolve()
    manifest = root / 'runs' / 'migration' / 'layout_20261010.json'
    globals()[args.action](root, manifest)
