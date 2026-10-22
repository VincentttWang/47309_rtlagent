"""Read-only deployment guard scoped to one resolved source directory."""
from pathlib import Path
import re
import sys


JOB = re.compile(r'(?:auto_agent_pipeline\.py|(?:scripts/)?bench\.py|run_batch_baseline\.py|watch_and_grade\.py|grade_solutions\.py|fpga_agent\.official_(?:entry|api)|veval-judge)')


def belongs_to_target(cwd: Path, argv: list[str], target: Path) -> bool:
    command = ' '.join(argv)
    if not JOB.search(command):
        return False
    if cwd == target or target in cwd.parents:
        return True
    # Grading workers may use a scratch cwd but still import the target tree.
    return str(target) + '/' in command


def main(target: Path) -> int:
    target = target.resolve(strict=True)
    if not target.is_dir():
        raise ValueError('Deployment target is not a directory')
    active = []
    for proc in Path('/proc').iterdir():
        if not proc.name.isdigit() or int(proc.name) == __import__('os').getpid():
            continue
        try:
            argv = [x.decode(errors='replace') for x in (proc/'cmdline').read_bytes().split(b'\0') if x]
            if not argv:
                continue
            cwd = (proc/'cwd').resolve(strict=True)
            if belongs_to_target(cwd, argv, target):
                active.append((proc.name, str(cwd)))
        except FileNotFoundError:
            continue  # Exited while inspecting the process table.
    if active:
        for pid, cwd in active:
            print(f'Active target job: pid={pid} cwd={cwd}', file=sys.stderr)
        return 1
    print('Target directory idle: ' + str(target))
    return 0


if __name__ == '__main__':
    raise SystemExit(main(Path(sys.argv[1])))
