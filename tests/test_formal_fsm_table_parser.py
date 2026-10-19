import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "agent"))

from fpga_agent.design_contract import DesignContract
from fpga_agent.fsm_table import _parse_rows, extract_explicit_moore_table
from fpga_agent.rtl_checks import PortContract


def test_fsm_rows_accept_binary_state_names():
    rows = _parse_rows("""State | Next State (input=0, input=1) | Output
000 | 000, 001 | 0
001 | 010, 000 | 1
010 | 001, 010 | 0
""")

    assert [(row.state, row.next_zero, row.next_one, row.output) for row in rows] == [
        ("000", "000", "001", 0),
        ("001", "010", "000", 1),
        ("010", "001", "010", 0),
    ]


def test_explicit_state_table_does_not_require_moore_keyword():
    contract = DesignContract(
        design_top="TopModule",
        design_type="sequential",
        operation="finite_state_machine",
        features=(),
        ports=(
            PortContract("input", "clk"),
            PortContract("input", "x"),
            PortContract("output", "z"),
        ),
        clock_ports=("clk",),
        reset_ports=(),
        clock_edge="posedge",
        reset_style=None,
        reset_polarity=None,
        reset_target=None,
        state_required=True,
        fixed_width=True,
        latency_cycles=None,
        behavioral_checks=(),
        reasons=(),
    )
    prompt = """State transition table:
000 | 000, 001 | 0
001 | 010, 000 | 1
010 | 001, 010 | 0
"""

    table = extract_explicit_moore_table(prompt, contract)

    assert table is not None
    assert table.states == ("000", "001", "010")
    assert table.input_signal == "x"
    assert table.output_signal == "z"
