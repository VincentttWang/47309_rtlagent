"""Submission endpoint.

A thin HTTP shell around run.sh / run_baseline.sh. The agent itself does not
change -- it still reads a directory and writes a file.

    export FPGACHINA_TOKEN=<token issued by the organisers>
    export MODEL_NAME=Qwen/Qwen2.5-Coder-32B-Instruct-AWQ
    uvicorn serve.serve_api:app --host 127.0.0.1 --port 7860

Bind 127.0.0.1, not 0.0.0.0. Radeon Cloud's rc-tunnel only picks up HTTP
services bound to the loopback interface; a service on 0.0.0.0 is never
exposed, and from the organisers' side that is indistinguishable from a
crash. Expose it with `rc-tunnel expose --port 7860`; only one port per
notebook can be exposed, so leave vLLM's 8000 internal.

The public app URL carries no platform-level auth, so the token check below is
not optional -- without it anyone who learns the URL can submit tasks.

See docs/API_CONTRACT.md for the full contract.
"""

from __future__ import annotations

import os
import subprocess
import tempfile
import time

from fastapi import FastAPI, Header, HTTPException
from pydantic import BaseModel

app = FastAPI(title="rtlagent2026 submission endpoint")

TOKEN = os.environ.get("FPGACHINA_TOKEN", "")
MODEL_NAME = os.environ.get("MODEL_NAME", os.environ.get("LLM_MODEL", "Qwen/Qwen2.5-Coder-32B-Instruct-AWQ"))
TRACK = "rtl"

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
SCRATCH = os.environ.get("AGENT_TMP", os.environ.get("EDA_TMP", "/tmp"))


class SolveRequest(BaseModel):
    task_id: str
    nonce: str = ""
    mode: str = "agent"           # "agent" or "baseline"
    prompt: str
    interface: str = ""
    deadline_s: int = 360


def _check_token(authorization: str | None) -> None:
    if not TOKEN:
        # 开发自测阶段若未设 TOKEN 则跳过校验；评测时必须设置
        return
    if authorization != f"Bearer {TOKEN}":
        raise HTTPException(status_code=401, detail="bad token")


@app.get("/v1/health")
def health(authorization: str | None = Header(default=None)):
    _check_token(authorization)
    return {
        "ready": True,
        "track": TRACK,          # mismatched track => the organisers refuse to submit
        "model": MODEL_NAME,
        "vram_gb": _vram_gb(),
    }


@app.post("/v1/solve")
def solve(req: SolveRequest, authorization: str | None = Header(default=None)):
    _check_token(authorization)

    # Windows 下兼容 .sh 与 Python 直接执行
    is_windows = os.name == "nt"
    script = "run.sh" if req.mode != "baseline" else "run_baseline.sh"
    t0 = time.time()

    with tempfile.TemporaryDirectory(dir=SCRATCH if os.path.exists(SCRATCH) else None) as work:
        in_dir = os.path.join(work, "in")
        out_dir = os.path.join(work, "out")
        os.makedirs(in_dir, exist_ok=True)
        os.makedirs(out_dir, exist_ok=True)

        with open(os.path.join(in_dir, "prompt.txt"), "w", encoding="utf-8") as fh:
            fh.write(req.prompt)
        with open(os.path.join(in_dir, "interface.txt"), "w", encoding="utf-8") as fh:
            fh.write(req.interface)

        env = dict(os.environ, AGENT_DEADLINE_S=str(req.deadline_s))
        cmd = [os.path.join(ROOT, script), in_dir, out_dir]
        if is_windows:
            # 原生 Windows 下直接调用 python -m agent.cli
            python_exe = os.environ.get("PYTHON", "python")
            cmd = [python_exe, "-m", "agent.cli", "--input", in_dir, "--output", out_dir]
            if req.mode == "baseline":
                cmd.append("--baseline")

        try:
            subprocess.run(
                cmd,
                cwd=ROOT,
                env=env,
                # 在赛事方超时之前自行停止并返回已有结果。
                timeout=max(req.deadline_s - 5, 5),
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        except subprocess.TimeoutExpired:
            pass  # fall through and return whatever the agent managed to write

        solution = _read(os.path.join(out_dir, "solution.v"))
        trace = _read(os.path.join(out_dir, "trace.jsonl"))

    return {
        "task_id": req.task_id,
        "solution": solution,       # empty string means "could not solve it"
        "trace": trace,
        "elapsed_s": round(time.time() - t0, 1),
    }


def _read(path: str) -> str:
    try:
        with open(path, encoding="utf-8") as fh:
            return fh.read()
    except (OSError, UnicodeDecodeError):
        return ""


def _vram_gb() -> float:
    """Best-effort VRAM reading. Reported in health, not used for scoring."""
    try:
        out = subprocess.run(
            ["rocm-smi", "--showmemuse", "--csv"],
            capture_output=True, text=True, timeout=10,
        ).stdout
        for line in out.splitlines():
            parts = line.split(",")
            if len(parts) >= 2 and parts[-1].strip().isdigit():
                return round(int(parts[-1]) / (1024 ** 3), 1)
    except (OSError, subprocess.SubprocessError):
        pass
    # Windows / NVIDIA fallback
    try:
        out = subprocess.run(
            ["nvidia-smi", "--query-gpu=memory.used", "--format=csv,noheader,nounits"],
            capture_output=True, text=True, timeout=5,
        ).stdout.strip()
        if out and out.isdigit():
            return round(int(out) / 1024, 1)
    except (OSError, subprocess.SubprocessError):
        pass
    return 0.0
