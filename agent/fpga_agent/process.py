from __future__ import annotations

import os
import signal
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path

from fpga_agent.trace import record


@dataclass
class ProcessResult:
    return_code: int | None
    elapsed_seconds: float
    output: str
    timed_out: bool = False


def _terminate_process_tree(process: subprocess.Popen) -> None:
    if process.poll() is not None:
        return
    if os.name == "nt":
        subprocess.run(
            ["taskkill", "/PID", str(process.pid), "/T", "/F"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=False,
        )
    else:
        if os.getpgid(process.pid) == process.pid:
            os.killpg(process.pid, signal.SIGKILL)
        else:
            # Official task children share run.sh's group. End only this tool's
            # subtree on its local timeout; the API owns the whole task group.
            pending, descendants = [process.pid], []
            while pending:
                parent = pending.pop()
                try:
                    children = [int(x) for x in Path(f"/proc/{parent}/task/{parent}/children").read_text().split()]
                except OSError:
                    children = []
                descendants.extend(children)
                pending.extend(children)
            for pid in reversed(descendants):
                try:
                    os.kill(pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
            process.kill()


def run_command(command: list[str], cwd: Path, timeout_seconds: float) -> ProcessResult:
    start = time.monotonic()
    actual = [str(item) for item in command]
    if os.name == "nt" and Path(actual[0]).suffix.lower() in {".bat", ".cmd"}:
        actual = [os.environ.get("COMSPEC", "cmd.exe"), "/d", "/s", "/c", *actual]

    popen_options: dict = {}
    if os.name == "nt":
        popen_options["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP
    else:
        popen_options["start_new_session"] = os.getenv("FPGA_TASK_PROCESS_GROUP") != "1"
    tool = Path(str(command[0])).stem.lower()
    if tool in {"xvlog", "xelab", "xsim", "vivado"}:
        tool_path = Path(str(command[0])).resolve()
        # Child-process-only isolation: an older settings script must not select
        # simulation libraries or helper executables from another installation.
        if tool_path.parent.name.lower() == "bin":
            tool_env = os.environ.copy()
            tool_env["XILINX_VIVADO"] = str(tool_path.parent.parent)
            tool_env["PATH"] = str(tool_path.parent) + os.pathsep + tool_env.get("PATH", "")
            popen_options["env"] = tool_env
        trace_tool = {"xvlog": "lint", "xelab": "elaborate", "xsim": "simulate", "vivado": "synth"}[tool]
    else:
        trace_tool = tool
    try:
        process = subprocess.Popen(
            actual,
            cwd=cwd,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            errors="replace",
            **popen_options,
        )
    except OSError as error:
        record(trace_tool, rc=None, error=type(error).__name__, excerpt=str(error)[:2048])
        raise
    try:
        output, _ = process.communicate(timeout=timeout_seconds)
        result = ProcessResult(
            return_code=process.returncode,
            elapsed_seconds=time.monotonic() - start,
            output=output,
        )
    except subprocess.TimeoutExpired:
        _terminate_process_tree(process)
        output, _ = process.communicate()
        result = ProcessResult(
            return_code=None,
            elapsed_seconds=time.monotonic() - start,
            output=output or "",
            timed_out=True,
        )
    except KeyboardInterrupt:
        _terminate_process_tree(process)
        process.communicate()
        raise
    record(
        trace_tool,
        rc=result.return_code,
        timed_out=result.timed_out,
        elapsed_s=round(result.elapsed_seconds, 3),
        excerpt=result.output[-2048:],
    )
    return result
