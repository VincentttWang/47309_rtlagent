from __future__ import annotations

import os
import re
import shutil
from pathlib import Path

from fpga_agent.models import VivadoTools


# Development-machine fallback only; explicit settings and container paths win.
WINDOWS_DEFAULT_VIVADO_BIN = Path("E:/xilinx/2026.1/Vivado/bin")


def _executable_name(name: str) -> str:
    return f"{name}.bat" if os.name == "nt" else name


def _resolve_tool(name: str, explicit_bin: Path | None) -> Path:
    executable = _executable_name(name)
    if explicit_bin is not None:
        candidate = explicit_bin / executable
        if candidate.is_file():
            return candidate
        raise FileNotFoundError(f"Vivado tool not found: {candidate}")

    discovered = shutil.which(name) or shutil.which(executable)
    if discovered:
        return Path(discovered)

    raise FileNotFoundError(
        f"Could not find {name}. Set VIVADO_BIN_DIR to the selected Vivado bin "
        "directory, pass --vivado-bin-dir, or add Vivado to PATH."
    )


def resolve_vivado_tools(vivado_bin_dir: str | Path | None = None) -> VivadoTools:
    configured = vivado_bin_dir or os.getenv("VIVADO_BIN_DIR")
    if not configured and os.getenv("XILINX_VIVADO"):
        configured = Path(os.environ["XILINX_VIVADO"]) / "bin"
    if not configured and os.name == "nt" and WINDOWS_DEFAULT_VIVADO_BIN.is_dir():
        configured = WINDOWS_DEFAULT_VIVADO_BIN
    bin_dir = Path(configured).expanduser().resolve() if configured else None
    tools = VivadoTools(
        vivado=_resolve_tool("vivado", bin_dir),
        xvlog=_resolve_tool("xvlog", bin_dir),
        xelab=_resolve_tool("xelab", bin_dir),
        xsim=_resolve_tool("xsim", bin_dir),
    )
    roots = {getattr(tools, name).resolve().parent for name in ("vivado", "xvlog", "xelab", "xsim")}
    if len(roots) != 1:
        raise ValueError("Mixed Vivado tool installations detected. Set one VIVADO_BIN_DIR for all four tools.")
    return tools


def vivado_tool_metadata(tools: VivadoTools) -> dict:
    """Record installation evidence without launching EDA or checking out a license."""
    paths = {name: str(getattr(tools, name).resolve()) for name in ("vivado", "xvlog", "xelab", "xsim")}
    version_file = tools.vivado.resolve().parent.parent / "scripts" / "sim" / "data" / "version.dat"
    version = None
    if version_file.is_file():
        match = re.search(r"(?m)^xsim_prod_sim:\s*(\d{4}\.\d+)", version_file.read_text(encoding="utf-8", errors="replace"))
        version = match.group(1) if match else None
    return {"paths": paths, "installation_version": version,
            "version_source": str(version_file) if version is not None else None}
