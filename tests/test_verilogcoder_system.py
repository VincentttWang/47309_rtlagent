"""Replaying a printed waveform: the problem's own data as the bench."""
from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "agent"))

from verilogcoder import interface, system

# Prob154_fsm_ps2data, first three messages of the printed trace. The output
# column is read one cycle *before* the edge it sits on: done is low at 35ns,
# the edge that moves the machine into DONE, and high at 45ns.
PS2 = """ - input  clk
 - input  reset
 - input  in (8 bits)
 - output out_bytes (24 bits)
 - output done

Here is an example waveform:

  time   clk rst in  done out_bytes
  0ns    0   1    0  x         x
  5ns    1   1    0  0         x
  10ns   0   1    0  0         x
  15ns   1   0   2c  0         x
  20ns   0   0   2c  0         x
  25ns   1   0   81  0         x
  30ns   0   0   81  0         x
  35ns   1   0    9  0         x
  40ns   0   0    9  0         x
  45ns   1   0   6b  1    2c8109
  50ns   0   0   6b  1    2c8109
  55ns   1   0    d  0         x
  60ns   0   0    d  0         x
"""

# A self-consistent trace for a register: q samples a on every edge.
SHIFT = """ - input  clk
 - input  a
 - output q (2 bits)

  time  clk a   q
  0ns   0   0   x
  5ns   1   0   0
  10ns  0   0   0
  15ns  1   1   0
  20ns  0   1   0
  25ns  1   0   1
  30ns  0   0   1
  35ns  1   1   0
  40ns  0   1   0
  45ns  1   0   1
  50ns  0   0   1
"""

SHIFT_DUT = """module TopModule(input clk, input a, output logic [1:0] q);
  always_ff @(posedge clk) q <= {1'b0, a};
endmodule
"""

SHIFT_WRONG = """module TopModule(input clk, input a, output logic [1:0] q);
  always_ff @(posedge clk) q <= {1'b0, ~a};
endmodule
"""


def test_the_printed_columns_are_resolved_to_ports():
    """154 prints ``rst`` for the port ``reset``: not a prefix, an abbreviation."""
    ports = interface.parse(PS2)
    trace, problems = system.parse_trace(PS2, ports)
    assert trace is not None, problems
    assert trace.columns == ("time", "clk", "reset", "in", "done", "out_bytes")
    assert trace.clock == "clk"
    assert len(trace.rising()) == 6


def test_hexadecimal_columns_are_detected_per_column():
    ports = interface.parse(PS2)
    trace, _ = system.parse_trace(PS2, ports)
    base = trace.base()
    assert base["in"] == 16 and base["out_bytes"] == 16
    assert base["done"] == 10 and base["clk"] == 10


def test_a_dont_care_output_is_not_checked():
    ports = interface.parse(PS2)
    trace, _ = system.parse_trace(PS2, ports)
    bench = system.bench(trace, ports)
    assert "2c8109" in bench
    # The first rising row is the reset edge: no compare against an x state.
    assert bench.count("signal=done") == 5
    assert bench.count("signal=out_bytes") == 1


def test_a_column_that_is_not_a_port_is_refused():
    """A protocol sample that carries signals this module does not have is an
    illustration, not a specification."""
    prompt = PS2.replace("time   clk rst in  done out_bytes",
                         "time   clk rst in  frame_error done out_bytes")
    ports = interface.parse(prompt)
    trace, problems = system.parse_trace(prompt, ports)
    assert trace is None
    assert any("frame_error" in item for item in problems)


def _run(dut: str, bench: str, tmp_path: Path) -> str:
    if shutil.which("iverilog") is None:
        pytest.skip("iverilog is not installed")
    (tmp_path / "dut.sv").write_text(dut, encoding="utf-8")
    (tmp_path / "tb.sv").write_text(bench, encoding="utf-8")
    build = subprocess.run(["iverilog", "-g2012", "-o", "sim", "dut.sv", "tb.sv"],
                           cwd=tmp_path, capture_output=True, text=True)
    assert not build.stderr, build.stderr
    return subprocess.run(["vvp", "sim"], cwd=tmp_path,
                          capture_output=True, text=True).stdout


def test_the_replay_passes_a_correct_register_and_fails_a_flipped_one(tmp_path):
    ports = interface.parse(SHIFT)
    trace, problems = system.parse_trace(SHIFT, ports)
    assert trace is not None, problems
    bench = system.bench(trace, ports)
    assert "TEST PASSED" in _run(SHIFT_DUT, bench, tmp_path)
    assert "MISMATCH" in _run(SHIFT_WRONG, bench, tmp_path)
