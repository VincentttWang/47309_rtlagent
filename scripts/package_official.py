"""Export the required official layout without editing the development runtime."""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import re
import shutil

ROOT = Path(__file__).resolve().parents[1]
BASELINE_HASHES = {
    "baseline.py": "17aaa609d4dbd36a94d1390e39f769394448f8588f3ccdd2bd37db9e34ed05e2",
    "run_baseline.sh": "5c46c40d32c0cf4c4e1dc52ae12e60f8396a0deccafaa4e6f69d7316a3482e75",
}


def export_package(source: Path, destination: Path, *, team_name: str) -> Path:
    if not (re.fullmatch(r"[a-z0-9]+(?:[_-][a-z0-9]+)*", team_name)
            or re.fullmatch(r"T[0-9]+", team_name)):
        raise ValueError("team_name must contain lowercase English letters/digits, underscores or hyphens")
    package = destination.resolve() / f"{team_name}_rtlagent"
    for name, digest in BASELINE_HASHES.items():
        if hashlib.sha256((source / name).read_bytes()).hexdigest() != digest:
            raise ValueError(f"Official baseline changed: {name}")
    if package.exists():
        raise FileExistsError(f"Refusing to overwrite an existing package: {package}")
    # Source allowlists exclude datasets, answer files, test fixtures and caches.
    files: dict[str, Path] = {}
    for folder, target, pattern in (
        ("agent/fpga_agent", "agent/fpga_agent", "*.py"),
        ("skill", "skill", "*"),
        ("serve", "serve", "*"),
        ("model", "model", "*.md"),
    ):
        for path in (source / folder).rglob(pattern):
            if path.is_file() and "__pycache__" not in path.parts:
                files[f"{target}/{path.relative_to(source / folder).as_posix()}"] = path
    # The existing runtime resolves this path from its package root. Keeping it
    # preserves retrieval behavior; additional directories are not forbidden by
    # the official required layout.
    files["knowledge/vivado_errors.json"] = source / "knowledge/vivado_errors.json"
    files["knowledge/README.md"] = source / "knowledge/README.md"
    files["model/runtime_profiles.json"] = source / "model/runtime_profiles.json"
    files["agent/frontend-requirements.txt"] = source / "agent/frontend-requirements.txt"
    for name in ("Dockerfile", "manifest.json", "REPORT.md", "baseline.py", "run_baseline.sh", "run.sh"):
        files[name] = source / name
    for relative, path in files.items():
        if not path.is_file():
            raise FileNotFoundError(path)
        for component in Path(relative).parts:
            if not re.fullmatch(r"[A-Za-z0-9_.-]+", component):
                raise ValueError(f"Non-English package path: {relative}")
    for required in ("agent/fpga_agent/official_entry.py", "agent/fpga_agent/official_api.py", "model/MODEL.md", "serve/start.sh", "serve/vllm.sh", "skill/README.md"):
        if required not in files:
            raise ValueError(f"Required file missing: {required}")
    package.mkdir(parents=True)
    for relative, path in files.items():
        target = package / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(path, target)
        if relative in ("run.sh", "serve/start.sh"):
            text = target.read_text(encoding="utf-8")
            target.write_text(text, encoding="utf-8", newline="\n")
        elif target.suffix == ".sh" and relative != "run_baseline.sh":
            target.write_text(target.read_text(encoding="utf-8"), encoding="utf-8", newline="\n")
        if target.suffix == ".sh":
            target.chmod(0o755)
    provenance = {
        "official_revision": "f7a8bd465c2a820e006c7a00ecc7df468974635b",
        "status": "structural_export_not_offline_validation",
        "files": {name: hashlib.sha256((package / name).read_bytes()).hexdigest() for name in sorted(files)},
    }
    (package / "package_checksums.json").write_text(json.dumps(provenance, indent=2) + "\n", encoding="utf-8")
    return package


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    identity = parser.add_mutually_exclusive_group(required=True)
    identity.add_argument("--team-number", dest="team_name", help="Official team identifier, e.g. T042")
    identity.add_argument("--team-name", dest="team_name", help="Legacy lowercase development label")
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    package = export_package(ROOT, args.out, team_name=args.team_name)
    print(f"Exported: {package}")
    print("Not submission-ready: complete manifest evidence and offline target-image validation.")


if __name__ == "__main__":
    main()
