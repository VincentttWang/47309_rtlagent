"""Official RTL HTTP endpoint around the two competition entry scripts."""

from __future__ import annotations

import ctypes
import hashlib
import hmac
import json
import math
import os
import queue
import signal
import subprocess
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parents[2]
MAX_REQUEST_BYTES = 2 * 1024 * 1024


def _model_service() -> tuple[bool, str | None]:
    """Verify that the configured inference service is serving this model."""
    expected = os.environ.get("MODEL_NAME", "").strip()
    if not expected:
        return False, None
    base = os.environ.get("LLM_BASE_URL", "http://127.0.0.1:8000/v1").rstrip("/")
    headers: dict[str, str] = {}
    key = os.environ.get("LOCAL_LLM_API_KEY")
    if key:
        headers["Authorization"] = f"Bearer {key}"
    try:
        request = urllib.request.Request(f"{base}/models", headers=headers)
        with urllib.request.urlopen(request, timeout=3) as response:
            models = json.load(response).get("data", [])
        ids = [item.get("id") for item in models if isinstance(item, dict)]
        if expected not in ids:
            return False, ids[0] if ids else None
        # Ollama's /v1/models lists downloaded models, including unloaded ones.
        parsed = urllib.parse.urlparse(base)
        if parsed.port == 11434:
            ps = urllib.request.Request(
                f"{parsed.scheme}://{parsed.netloc}/api/ps", headers=headers
            )
            with urllib.request.urlopen(ps, timeout=3) as response:
                loaded = json.load(response).get("models", [])
            names = {
                name for item in loaded if isinstance(item, dict)
                for name in (item.get("name"), item.get("model"))
            }
            if expected not in names:
                return False, expected
        return True, expected
    except (OSError, ValueError, KeyError, TypeError, AttributeError, urllib.error.URLError):
        return False, None


def _vram_gb() -> float:
    """Read used AMD VRAM when ROCm tools are available."""
    try:
        result = subprocess.run(
            ["rocm-smi", "--showmeminfo", "vram", "--json"],
            capture_output=True, text=True, timeout=4, check=False,
        )
        data = json.loads(result.stdout)
    except (OSError, subprocess.SubprocessError, ValueError):
        return 0.0

    def used_bytes(value: Any) -> int:
        if isinstance(value, dict):
            for key, entry in value.items():
                label = str(key).lower()
                if "vram" in label and "used" in label and isinstance(entry, (int, float, str)):
                    try:
                        amount = float(str(entry).replace(",", "").split()[0])
                    except ValueError:
                        continue
                    if "(mb)" in label:
                        return int(amount * 1024**2)
                    if "(gb)" in label:
                        return int(amount * 1024**3)
                    return int(amount)
            return max((used_bytes(item) for item in value.values()), default=0)
        if isinstance(value, list):
            return max((used_bytes(item) for item in value), default=0)
        return 0

    return round(used_bytes(data) / 1024**3, 2)


def _read_text(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return ""


def _descendants_linux(pid: int) -> list[int]:
    """Find child groups before terminating a timed-out entry process."""
    found: list[int] = []
    pending = [pid]
    while pending:
        parent = pending.pop()
        children = Path(f"/proc/{parent}/task/{parent}/children")
        try:
            child_ids = [int(item) for item in children.read_text().split()]
        except (OSError, ValueError):
            continue
        found.extend(child_ids)
        pending.extend(child_ids)
    return found


def _terminate_tree(process: subprocess.Popen[bytes]) -> None:
    if process.poll() is not None:
        return
    if os.name == "nt":
        subprocess.run(
            ["taskkill", "/PID", str(process.pid), "/T", "/F"],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False,
        )
    else:
        for child in reversed(_descendants_linux(process.pid)):
            try:
                if os.getpgid(child) == child:
                    os.killpg(child, signal.SIGKILL)
                else:
                    os.kill(child, signal.SIGKILL)
            except (OSError, ProcessLookupError):
                pass
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except (OSError, ProcessLookupError):
            pass
    try:
        process.wait(timeout=3)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait()


def _become_subreaper() -> bool:
    if os.name != "posix":
        return False
    try:
        return ctypes.CDLL(None, use_errno=True).prctl(36, 1, 0, 0, 0) == 0
    except (OSError, AttributeError):
        return False


def _cleanup_task_group(process) -> None:
    """Sweep/reap only this task group, including after a normal parent exit."""
    pid = getattr(process, "pid", None)
    if os.name != "posix" or pid is None:
        return
    try:
        os.killpg(pid, signal.SIGKILL)
    except ProcessLookupError:
        pass
    deadline = time.monotonic() + 2
    while True:
        try:
            child, _ = os.waitpid(-pid, os.WNOHANG)
        except ChildProcessError:
            return
        if child == 0:
            if time.monotonic() >= deadline:
                return
            time.sleep(0.02)


def solve_request(request: dict[str, Any]) -> dict[str, Any]:
    """Execute one independent official request and return protocol fields."""
    task_id = request["task_id"]
    mode = request["mode"]
    started = request.get("_submitted_monotonic", time.monotonic())
    deadline = float(request["deadline_s"]) - (time.monotonic() - started)
    if deadline <= 15:
        return {"task_id": task_id, "solution": "",
                "trace": json.dumps({"ts": time.time(), "tool": "queue_deadline", "rc": 1}) + "\n",
                "elapsed_s": round(time.monotonic() - started, 3)}
    script = ROOT / ("run.sh" if mode == "agent" else "run_baseline.sh")
    scratch_root = Path(os.environ.get("EDA_TMP", tempfile.gettempdir()))
    scratch_root.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="rtl-request-", dir=scratch_root) as temp:
        workspace = Path(temp)
        input_dir = workspace / "input"
        output_dir = workspace / "output"
        input_dir.mkdir()
        output_dir.mkdir()
        (input_dir / "prompt.txt").write_text(request["prompt"], encoding="utf-8")
        interface = request.get("interface", "")
        if interface:
            (input_dir / "interface.txt").write_text(interface, encoding="utf-8")
        env = os.environ.copy()
        env["FPGA_TASK_ID"] = task_id
        env["FPGA_NONCE"] = request.get("nonce", "")
        # The Agent stops before the API's group watchdog, leaving time to
        # write its retained candidate and trace before forced cleanup.
        env["FPGA_DEADLINE_S"] = str(deadline - 10.0)
        env["FPGA_TASK_PROCESS_GROUP"] = "1"
        process = None
        try:
            options: dict[str, Any] = {}
            if os.name == "nt":
                options["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP
            else:
                options["start_new_session"] = True
            process = subprocess.Popen(
                [os.environ.get("BASH_BIN", "bash"), str(script), str(input_dir), str(output_dir)],
                cwd=ROOT, env=env, stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL, **options,
            )
            try:
                process.wait(timeout=max(0.1, deadline - 10.0))
            except subprocess.TimeoutExpired:
                _terminate_tree(process)
        except OSError:
            pass
        finally:
            if process is not None:
                _cleanup_task_group(process)
        solution = _read_text(output_dir / "solution.v")
        trace = _read_text(output_dir / "trace.jsonl")
    return {
        "task_id": task_id,
        "solution": solution,
        "trace": trace,
        "elapsed_s": round(time.monotonic() - started, 3),
    }


class NonceConflict(ValueError):
    pass


class JobManager:
    """One serial worker per server; deadlines begin when requests are accepted."""
    def __init__(self):
        self.jobs: dict[str, dict] = {}
        self.by_nonce: dict[str, str] = {}
        self.lock = threading.Lock()
        self.pending = queue.Queue()
        self.worker = threading.Thread(target=self._work, daemon=True)
        self.worker.start()

    @staticmethod
    def _public(job):
        result = {key: job[key] for key in ("job_id", "task_id", "status")}
        if job["status"] == "done":
            result.update(job["result"])
        return result

    def submit(self, request):
        request = dict(request)
        digest = hashlib.sha256(json.dumps(request, sort_keys=True).encode()).hexdigest()
        nonce = request.get("nonce")
        with self.lock:
            if nonce and nonce in self.by_nonce:
                job = self.jobs[self.by_nonce[nonce]]
                if job["digest"] != digest:
                    raise NonceConflict("nonce already belongs to a different request")
                return self._public(job)
            job_id = uuid.uuid4().hex
            job = {"job_id": job_id, "task_id": request["task_id"], "status": "queued",
                   "request": request, "digest": digest, "submitted": time.monotonic()}
            self.jobs[job_id] = job
            if nonce:
                self.by_nonce[nonce] = job_id
            response = self._public(job)
            self.pending.put(job_id)
            return response

    def get(self, job_id):
        with self.lock:
            job = self.jobs.get(job_id)
            return self._public(job) if job else None

    def close(self):
        self.pending.put(None)
        self.worker.join(timeout=5)

    def _work(self):
        while True:
            job_id = self.pending.get()
            if job_id is None:
                return
            with self.lock:
                job = self.jobs[job_id]
                job["status"] = "running"
                request = dict(job["request"], _submitted_monotonic=job["submitted"])
            try:
                result = solve_request(request)
            except Exception as error:
                result = {"task_id": job["task_id"], "solution": "",
                          "trace": json.dumps({"ts": time.time(), "tool": "service_error",
                                               "rc": 1, "error": type(error).__name__}) + "\n"}
            result = {"task_id": job["task_id"], "solution": result.get("solution", ""),
                      "trace": result.get("trace", ""),
                      "elapsed_s": round(time.monotonic() - job["submitted"], 3)}
            with self.lock:
                job.update(status="done", result=result)
                job.pop("request", None)


def _jobs(server):
    # Tests can use ordinary HTTPServer; initialize lazily without import effects.
    with _MANAGER_LOCK:
        if not hasattr(server, "job_manager"):
            server.job_manager = JobManager()
        return server.job_manager


_MANAGER_LOCK = threading.Lock()


class OfficialHandler(BaseHTTPRequestHandler):
    def _json(self, status: HTTPStatus, payload: dict[str, Any]) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _authorized(self) -> bool:
        token = os.environ.get("FPGACHINA_TOKEN", "")
        if not token:
            self._json(HTTPStatus.INTERNAL_SERVER_ERROR, {"detail": "FPGACHINA_TOKEN not set"})
            return False
        supplied = self.headers.get("Authorization", "")
        if not hmac.compare_digest(supplied, f"Bearer {token}"):
            self._json(HTTPStatus.UNAUTHORIZED, {"detail": "bad token"})
            return False
        return True

    def do_GET(self) -> None:
        if self.path != "/v1/health" and not self.path.startswith("/v1/jobs/"):
            self._json(HTTPStatus.NOT_FOUND, {"detail": "not found"})
            return
        if not self._authorized():
            return
        if self.path.startswith("/v1/jobs/"):
            job = _jobs(self.server).get(self.path[len("/v1/jobs/"):])
            self._json(HTTPStatus.OK if job else HTTPStatus.NOT_FOUND,
                       job or {"detail": "unknown job_id"})
            return
        ready, actual = _model_service()
        self._json(HTTPStatus.OK, {
            "ready": ready,
            "track": "rtl",
            "model": actual or os.environ.get("MODEL_NAME", ""),
            "vram_gb": _vram_gb(),
        })

    def do_POST(self) -> None:
        if self.path != "/v1/solve":
            self._json(HTTPStatus.NOT_FOUND, {"detail": "not found"})
            return
        if not self._authorized():
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if not 0 < length <= MAX_REQUEST_BYTES:
                raise ValueError("invalid request size")
            request = json.loads(self.rfile.read(length))
            if not isinstance(request, dict):
                raise ValueError("request must be a JSON object")
            for field in ("task_id", "nonce", "prompt", "interface"):
                if not isinstance(request.get(field, ""), str):
                    raise ValueError(f"{field} must be a string")
            if not request.get("task_id") or not request.get("prompt"):
                raise ValueError("task_id and prompt are required")
            if request.get("mode") not in ("agent", "baseline"):
                raise ValueError("mode must be agent or baseline")
            deadline = request.get("deadline_s")
            if isinstance(deadline, bool) or not isinstance(deadline, (int, float)):
                raise ValueError("deadline_s must be a positive number")
            if not math.isfinite(deadline) or deadline <= 0:
                raise ValueError("deadline_s must be a positive number")
        except (OSError, ValueError, json.JSONDecodeError) as error:
            self._json(HTTPStatus.BAD_REQUEST, {"detail": str(error)[:300]})
            return
        try:
            response = _jobs(self.server).submit(request)
        except NonceConflict as error:
            self._json(HTTPStatus.CONFLICT, {"detail": str(error)})
            return
        self._json(HTTPStatus.ACCEPTED, response)


def main() -> None:
    if not os.environ.get("FPGACHINA_TOKEN"):
        raise SystemExit("FPGACHINA_TOKEN is required")
    if not os.environ.get("MODEL_NAME"):
        raise SystemExit("MODEL_NAME is required")
    if os.name == "posix" and not _become_subreaper():
        raise SystemExit("Cannot enable child subreaper; use an init wrapper with child reaping")
    port = int(os.environ.get("FPGA_API_PORT", "7860"))
    server = ThreadingHTTPServer(("127.0.0.1", port), OfficialHandler)
    try:
        server.serve_forever(poll_interval=0.5)
    finally:
        server.server_close()
        if hasattr(server, "job_manager"):
            server.job_manager.close()


if __name__ == "__main__":
    main()
