"""Reset handling: a declared reset port must be honoured, and said so.

Two independent defects are covered here:

* the contract told the model ``复位：无`` even though the interface declared
  a ``reset`` port, which is how Prob136 ended up with an unreset state
  register (21 of 200 samples wrong);
* nothing in the lint rejected a module that declares ``reset`` and never
  uses it.
"""

from fpga_agent.literal_checks import reset_port_findings
from fpga_agent.rtl_checks import reset_port_issues
from understand.bridge import build_spec


FSM_WITHOUT_RESET_WORDING = """I would like you to implement a module named TopModule with the following
interface. All input and output ports are one bit unless otherwise
specified.

 - input  clk
 - input  reset
 - input  w
 - output z

The module should implement the state machine shown below:

  A (0) --0--> B
  A (0) --1--> A
  B (0) --0--> B
  B (0) --1--> A

Assume all sequential logic is triggered on the positive edge of the
clock.
"""

FSM_WITH_RESET_WORDING = """I would like you to implement a module named TopModule with the following
interface. All input and output ports are one bit unless otherwise
specified.

 - input  clk
 - input  reset
 - input  w
 - output z

The module should implement the state machine shown below:

  A (0) --0--> B
  A (0) --1--> A
  B (0) --0--> B
  B (0) --1--> A

Reset resets into state A and is synchronous active-high. Assume all
sequential logic is triggered on the positive edge of the clock.
"""


RESET_USED = """
module TopModule (input logic clk, input logic reset, input logic w, output logic z);
  logic s;
  always_ff @(posedge clk) begin
    if (reset) s <= 1'b0;
    else s <= w;
  end
  assign z = s;
endmodule
"""

RESET_UNUSED = """
module TopModule (input logic clk, input logic reset, input logic w, output logic z);
  logic s;
  always_ff @(posedge clk) begin
    s <= w;
  end
  assign z = s;
endmodule
"""

RESET_ONLY_IN_COMMENT = """
module TopModule (input logic clk, input logic reset, input logic w, output logic z);
  logic s;
  // reset is handled elsewhere
  always_ff @(posedge clk) begin
    s <= w;
  end
  assign z = s;
endmodule
"""

NO_RESET_PORT = """
module TopModule (input logic clk, input logic w, output logic z);
  logic s;
  always_ff @(posedge clk) begin
    s <= w;
  end
  assign z = s;
endmodule
"""


def test_unused_reset_port_is_an_error():
    findings = reset_port_findings(RESET_UNUSED)

    assert [item["code"] for item in findings] == ["reset_port_unused"]
    assert findings[0]["severity"] == "error"


def test_reset_mentioned_only_in_a_comment_does_not_count():
    findings = reset_port_findings(RESET_ONLY_IN_COMMENT)

    assert [item["code"] for item in findings] == ["reset_port_unused"]


def test_reset_used_in_the_sequential_block_passes():
    assert reset_port_findings(RESET_USED) == []


def test_module_without_reset_port_is_not_flagged():
    assert reset_port_findings(NO_RESET_PORT) == []


def test_reset_check_is_reachable_from_check_candidate():
    issues = reset_port_issues(RESET_UNUSED)

    assert [issue.code for issue in issues] == ["reset_port_unused"]


def test_contract_states_the_default_reset_when_the_prompt_is_silent():
    result = build_spec("fsm_reset_silent", FSM_WITHOUT_RESET_WORDING)

    assert result.ok and result.source == "fsm_contract"
    assert "题面未写明的复位" in result.spec_text
    # 时序信号不能再写"复位：无"，否则等于告诉写码步这个端口不用管。
    assert "复位：题面未写明" in result.spec_text


def test_contract_keeps_the_prompt_reset_when_it_is_written_out():
    result = build_spec("fsm_reset_written", FSM_WITH_RESET_WORDING)

    assert result.ok
    assert "题面未写明的复位" not in result.spec_text
    assert "复位：reset" in result.spec_text
