"""VerilogCoder-style RTL agent.

Five stages, in order: plan -> retrieve -> complete -> simulate -> trace/repair.
No rule reader, no per-family testbench, no prompt regex: the model reads the
spec, the EDA tool says whether it works, and the waveform says which line to
look at.

Ported from VerilogCoder (NVIDIA, arXiv 2408.08927). The differences are forced
by this competition: SystemVerilog output (so the dependency graph is built with
pyslang instead of pyverilog), Vivado instead of iverilog, and a hard per-task
deadline.
"""
from __future__ import annotations

__all__ = ["entry", "loop"]

VERSION = "1.0"
