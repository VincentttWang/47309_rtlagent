"""Shape checks: an unused input or an undriven output, decidable from text."""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "agent"))

from verilogcoder import interface, structure

# Prob085_shift4: what the unit template emitted in vc157. ``ena`` is declared
# and never read, so the design shifted on every clock.
SHIFT4 = """module TopModule(
  input clk,
  input areset,
  input load,
  input ena,
  input [3:0] data,
  output logic [3:0] q);
  logic [15:0] pipe;
  always_ff @(posedge clk or posedge areset) begin
    if (areset) pipe <= 16'd0;
    else if (load) pipe <= {data, pipe[15:4]};
    else pipe <= {pipe[11:0], data};
  end
  assign q = pipe[15:12];
endmodule
"""

SHIFT4_PROMPT = """ - input clk
 - input areset
 - input load
 - input ena
 - input [3:0] data
 - output [3:0] q
"""

# Prob066_edgecapture: every port does a job.
EDGE = """module TopModule(input clk, input reset, input [31:0] in,
                 output logic [31:0] out);
  logic [31:0] previous;
  logic [31:0] held;
  always_ff @(posedge clk) begin
    previous <= in;
    if (reset) begin
      held <= 32'd0;
    end else begin
      held <= held | (~in & previous);
    end
  end
  assign out = held;
endmodule
"""

EDGE_PROMPT = """ - input clk
 - input reset
 - input [31:0] in
 - output [31:0] out
"""

# A one-letter port that is a prefix of a keyword: ``in`` must not be found
# inside ``input`` once the port list is removed.
TINY = """module TopModule(input in, output out);
  assign out = in;
endmodule
"""


def test_an_input_that_is_never_read_is_reported():
    ports = interface.parse(SHIFT4_PROMPT)
    assert structure.unused_inputs(SHIFT4, ports) == ["ena"]
    assert structure.diagnose(SHIFT4, ports) == ["input ena is never read"]


def test_a_module_that_uses_every_port_has_no_complaint():
    ports = interface.parse(EDGE_PROMPT)
    assert structure.diagnose(EDGE, ports) == []


def test_the_port_list_itself_does_not_count_as_a_mention():
    """Every port is named in the header; counting that would report nothing."""
    ports = interface.parse(TINY_PROMPT)
    assert structure.diagnose(TINY, ports) == []
    assert structure._body(TINY).strip().startswith("assign")


def test_a_port_name_that_is_a_prefix_of_a_keyword_is_read_correctly():
    ports = interface.parse(TINY_PROMPT)
    assert structure.unused_inputs(TINY, ports) == []
    assert structure.undriven_outputs(TINY, ports) == []


def test_an_output_that_is_never_assigned_is_reported():
    ports = interface.parse(TINY_PROMPT)
    silent = "module TopModule(input in, output out);\n  logic x;\n  assign x = in;\nendmodule\n"
    assert structure.undriven_outputs(silent, ports) == ["out"]
    assert structure.diagnose(silent, ports) == ["output out is never driven"]


def test_a_bit_select_assignment_counts_as_driving_the_output():
    ports = interface.parse(" - input clk\n - output [1:0] q\n")
    module = ("module TopModule(input clk, output logic [1:0] q);\n"
              "  always_ff @(posedge clk) begin\n"
              "    q[0] <= ~q[0];\n"
              "    q[1] <= q[0];\n"
              "  end\nendmodule\n")
    assert structure.undriven_outputs(module, ports) == []


TINY_PROMPT = """ - input in
 - output out
"""


# Prob125_kmap3: "d is don't-care, which means you may choose to output
# whatever value is convenient". The L3 answer never reads d, and it is right.
KMAP3_PROMPT = """ - input a
 - input b
 - input c
 - input d
 - output out

The module should implement the Karnaugh map below. d is don't-care,
which means you may choose to output whatever value is convenient.
"""

KMAP3 = """module TopModule(input a, input b, input c, input d, output logic out);
  assign out = ~b & c | a;
endmodule
"""


def test_a_dont_care_input_may_be_left_unread():
    """125 scored L3 with a module that never reads d: the problem gave it away."""
    ports = interface.parse(KMAP3_PROMPT)
    assert structure.diagnose(KMAP3, ports) == ["input d is never read"]
    assert structure.diagnose(KMAP3, ports, KMAP3_PROMPT) == []
    # Without the sentence, the same module is a dropped requirement.
    stripped = "\n".join(line for line in KMAP3_PROMPT.splitlines()
                         if "don't-care" not in line and "which means" not in line)
    assert structure.unused_inputs(KMAP3, ports, stripped) == ["d"]


SHIFT4_TASK = """ - input clk
 - input areset
 - input load
 - input ena
 - input [3:0] data
 - output [3:0] q

The module implements a 4-bit shift register: load loads data, ena shifts it.
"""


def test_an_expert_module_that_drops_an_input_is_refused(monkeypatch, tmp_path):
    """085: the unit template never read ena, and its own bench shifted with it.

    The module is refused after synthesis and the prose path writes it instead,
    so the bench that would have passed the wrong reading is never built.
    """
    from verilogcoder import extract, loop, planner
    from verilogcoder import units as unit_model
    from verilogcoder.task import Budget, TaskState

    good = ("module TopModule(input clk, input areset, input load, input ena,\n"
            "                 input [3:0] data, output logic [3:0] q);\n"
            "  always_ff @(posedge clk or posedge areset) begin\n"
            "    if (areset) q <= 4'd0;\n"
            "    else if (load) q <= data;\n"
            "    else if (ena) q <= q[3:1];\n"
            "  end\nendmodule\n")

    class StubUnit:
        def summary(self):
            return "stub unit"

    monkeypatch.setattr(extract, "units", lambda *a, **k: (StubUnit(), "stub unit"))
    monkeypatch.setattr(unit_model, "module", lambda *a, **k: SHIFT4)
    monkeypatch.setattr(unit_model, "bench", lambda *a, **k: "module tb; endmodule\n")
    monkeypatch.setattr(extract, "invariants", lambda *a, **k: (None, "unused here"))
    monkeypatch.setattr(planner, "baseline_write", lambda *a, **k: (good, 0.0))

    task = TaskState(task_id="t", prompt=SHIFT4_TASK)
    result = loop.solve(task, object(), Budget(total_seconds=300), tmp_path, max_debug=0)

    stages = {stage.name: stage.ok for stage in task.attempts}
    assert stages.get("structure") is False
    assert result.module == good
