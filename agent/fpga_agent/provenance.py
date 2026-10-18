"""Local reproducibility evidence. Never inspect datasets, run history or secrets."""
from __future__ import annotations

from dataclasses import asdict
from functools import wraps
import hashlib
import json
from pathlib import Path
import subprocess
from urllib.parse import urlsplit, urlunsplit

from fpga_agent.config import vivado_tool_metadata
from fpga_agent.trace import record, trace_to, tracing_active


ROOT = Path(__file__).resolve().parents[2]


def runtime_profiles() -> dict:
    return json.loads((ROOT / "model" / "runtime_profiles.json").read_text(encoding="utf-8"))


def selected_service_profile(environ) -> dict:
    profiles = runtime_profiles()
    name = environ.get("MODEL_PROFILE", "gptoss")
    if name == "gptoss":
        return {key: profiles[key] for key in ("model", "service")}
    if name in profiles["alternatives"]:
        return profiles["alternatives"][name]
    raise ValueError(f"Unknown MODEL_PROFILE: {name}")


def public_endpoint(endpoint: str | None) -> str | None:
    if not endpoint:
        return None
    url = urlsplit(endpoint)
    return urlunsplit((url.scheme, (url.hostname or "") + (f":{url.port}" if url.port else ""), url.path, "", ""))


def source_snapshot(root: Path = ROOT) -> dict:
    selected = []
    for directory in ("agent", "knowledge", "skill", "serve", "scripts", "model"):
        folder = root / directory
        if folder.exists():
            selected.extend(p for p in folder.rglob("*") if p.is_file() and p.suffix in {".py", ".json", ".md", ".sh", ".ps1"}
                            and "__pycache__" not in p.parts)
    selected.extend(root / name for name in ("manifest.json", "Dockerfile", "run.sh", "run_baseline.sh", "baseline.py", "pyproject.toml") if (root / name).is_file())
    selected.extend(p for p in (root / 'agent').glob('*requirements.txt') if p.is_file())
    hashes = {p.relative_to(root).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(set(selected))}
    commit = None
    try:
        result = subprocess.run(["git", "-C", str(root), "rev-parse", "HEAD"], capture_output=True, text=True, timeout=3)
        if result.returncode == 0:
            commit = result.stdout.strip()
    except (OSError, subprocess.TimeoutExpired):
        pass
    return {"git_commit": commit, "runtime_files_sha256": hashes,
            "runtime_tree_sha256": hashlib.sha256(json.dumps(hashes, sort_keys=True).encode()).hexdigest(),
            "scope": "current runtime bytes including uncommitted edits; excludes datasets, runs, credentials and weights"}


def capture_run(*, task, generation_config, controller_config, tools, client, knowledge_base) -> dict:
    from importlib.metadata import version, PackageNotFoundError
    try:
        frontend_version = version('pyslang')
    except PackageNotFoundError:
        frontend_version = None
    return {"schema_version": 1, "source": source_snapshot(),
            "rtl_frontend": {"pyslang": frontend_version, "network_required": False,
                             "scope": "typed facts and arithmetic; Vivado acceptance unchanged"},
            "public_prompt_sha256": hashlib.sha256(task.prompt.encode()).hexdigest(),
            "generation": asdict(generation_config), "controller": asdict(controller_config),
            "knowledge_sha256": hashlib.sha256(json.dumps([asdict(x) for x in knowledge_base.entries], sort_keys=True).encode()).hexdigest(),
            "toolchain": vivado_tool_metadata(tools) if tools is not None else None,
            "endpoint": public_endpoint(getattr(client, "endpoint", None)),
            "client_timeout_seconds": getattr(client, "timeout_seconds", None),
            "model_identity": {"served_name": generation_config.model, "weight_revision": None,
                               "server_version": None, "status": "unverified_no_network_probe"}}


def recorded_agent(function):
    @wraps(function)
    def wrapper(**kwargs):
        run_dir = kwargs["run_dir"]
        run_dir.mkdir(parents=True, exist_ok=True)
        def execute():
            evidence = capture_run(**{k: kwargs[k] for k in ("task", "generation_config", "controller_config", "tools", "client", "knowledge_base")})
            (run_dir / "run_provenance.json").write_text(json.dumps(evidence, ensure_ascii=False, indent=2), encoding="utf-8")
            record("run_configuration", **evidence)
            result = function(**kwargs)
            final_file = result.get("final_rtl_file")
            record("agent_final_artifact", sha256=hashlib.sha256(Path(final_file).read_bytes()).hexdigest() if final_file else None,
                   termination_reason=result.get("termination_reason"))
            return result
        if tracing_active():
            return execute()
        with trace_to(run_dir / "trace.jsonl"):
            return execute()
    return wrapper
