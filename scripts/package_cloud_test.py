"""Create a small source-only snapshot, excluding old runs, weights and credentials."""
from __future__ import annotations

import argparse
import hashlib
import io
import json
from pathlib import Path
import subprocess
import tarfile

ROOT = Path(__file__).resolve().parents[1]
DIRECTORIES = ("agent/fpga_agent", "knowledge", "model", "skill", "serve", "scripts", "tools/official_selftest")
FILES = ("run.sh", "run_baseline.sh", "baseline.py", "env.sh", "manifest.json", "README.md", "agent/frontend-requirements.txt")


def package(destination: Path, root: Path = ROOT) -> dict:
    selected = {}
    for directory in DIRECTORIES:
        for path in (root / directory).rglob("*"):
            relative = path.relative_to(root)
            if path.is_file() and not path.is_symlink() and not any(
                part.startswith(".") or part == "__pycache__" for part in relative.parts
            ) and path.suffix.lower() in {".py", ".json", ".md", ".sh", ".tiktoken", ".tcl", ""}:
                selected[relative.as_posix()] = path
    for name in FILES:
        selected[name] = root / name
    payloads = {}
    for name, path in selected.items():
        data = path.read_bytes()
        if path.suffix.lower() in {".py", ".json", ".md", ".sh", ".tcl", ".tiktoken"}:
            data = data.replace(b"\r\n", b"\n")
        payloads[name] = data
    for name, digest in {
        "baseline.py": "17aaa609d4dbd36a94d1390e39f769394448f8588f3ccdd2bd37db9e34ed05e2",
        "run_baseline.sh": "5c46c40d32c0cf4c4e1dc52ae12e60f8396a0deccafaa4e6f69d7316a3482e75",
    }.items():
        if hashlib.sha256(payloads[name]).hexdigest() != digest:
            raise ValueError(f"Official baseline was modified: {name}")
    vocab = json.loads(payloads["serve/tiktoken/sources.json"])["files"]
    for name, metadata in vocab.items():
        if hashlib.sha256(payloads["serve/tiktoken/" + name]).hexdigest() != metadata["sha256"]:
            raise ValueError(f"Vocabulary checksum mismatch: {name}")
    commit = subprocess.check_output(["git", "-C", str(root), "rev-parse", "HEAD"], text=True).strip()
    manifest = {"git_commit": commit, "includes_uncommitted_source": True,
                "files": {name: hashlib.sha256(data).hexdigest() for name, data in sorted(payloads.items())},
                "note": "Exact packaged source snapshot; no datasets, weights, credentials, or prior run outputs"}
    payloads["deploy_manifest.json"] = json.dumps(manifest, indent=2).encode()
    destination.parent.mkdir(parents=True, exist_ok=True)
    # Exclusive creation prevents accidentally overwriting an earlier upload archive.
    with destination.open("xb") as stream, tarfile.open(fileobj=stream, mode="w:gz") as archive:
        for name, data in sorted(payloads.items()):
            info = tarfile.TarInfo(name)
            info.size = len(data)
            info.mode = 0o755 if name.endswith(".sh") or name.endswith("veval-judge") else 0o644
            archive.addfile(info, io.BytesIO(data))
    return manifest


def verify(root: Path) -> None:
    root = root.resolve()
    manifest = json.loads((root / "deploy_manifest.json").read_text())
    for name, expected in manifest["files"].items():
        path = (root / name).resolve()
        if not path.is_relative_to(root) or hashlib.sha256(path.read_bytes()).hexdigest() != expected:
            raise ValueError(f"Package verification failed: {name}")
    print(f"Package verified: {len(manifest['files'])} source files")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--out", type=Path)
    group.add_argument("--verify", type=Path)
    args = parser.parse_args()
    if args.verify:
        verify(args.verify)
    else:
        manifest = package(args.out)
        print(f"Archive: {args.out}; source files: {len(manifest['files'])}; git base: {manifest['git_commit']}")
