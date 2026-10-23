from fpga_agent.rtl_checks import (
    case_coverage_issues,
    declared_signal_widths,
    literal_width_issues,
)
from understand.bridge import build_spec
from understand.table_contract import _normalize_bit_selects


KMAP_ONE_BASED = """I would like you to implement a module named TopModule with the following
interface. All input and output ports are one bit unless otherwise
specified.

 - input  x (4 bits)
 - output f

The module should implement the function f shown in the Karnaugh map
below. d is don't-care, which means you may choose to output whatever
value is convenient.

                x[1]x[2]
  x[3]x[4]   00  01  11  10
        00 | d | 0 | d | d |
        01 | 0 | d | 1 | 0 |
        11 | 1 | 1 | d | d |
        10 | 1 | 1 | 0 | d |
"""


def test_kmap_one_based_bit_labels_map_to_port_bits():
    result = build_spec("kmap_one_based", KMAP_ONE_BASED)

    assert result.ok and result.source == "table"
    # x[1]..x[4] 是 1 起编号：x[i] 对应端口位 i-1，行 x[3]x[4] → x[2]x[3]，
    # 列 x[1]x[2] → x[0]x[1]。守卫必须用真实存在的位号。
    guard = "{x[2],x[3],x[0],x[1]}"
    assert guard in result.spec_text
    for bits, value in {
        "0001": "0",
        "0100": "0",
        "0111": "1",
        "0110": "0",
        "1100": "1",
        "1101": "1",
        "1000": "1",
        "1001": "1",
        "1011": "0",
    }.items():
        assert f"{guard} == 4'b{bits}` 时 → `f = {value}" in result.spec_text


def test_kmap_zero_based_bit_labels_are_kept():
    # 0 起编号不含位号 == 位宽，不能被误判成 1 起而整体减一。
    assert _normalize_bit_selects(["x[2]", "x[3]", "x[0]", "x[1]"], {"x": 4}) == [
        "x[2]",
        "x[3]",
        "x[0]",
        "x[1]",
    ]
    assert _normalize_bit_selects(["x[0]", "x[1]"], {"x": 2}) == ["x[0]", "x[1]"]


def test_kmap_label_beyond_port_width_is_still_rejected():
    prompt = """I would like you to implement a module named TopModule with the following
interface.

 - input  x (4 bits)
 - output f

                x[1]x[2]
  x[3]x[5]   00  01  11  10
        00 | d | 0 | d | d |
        01 | 0 | d | 1 | 0 |
        11 | 1 | 1 | d | d |
        10 | 1 | 1 | 0 | d |
"""

    result = build_spec("kmap_out_of_range", prompt)

    assert not result.ok
    assert any("超出端口位宽" in note for note in result.notes)


def test_sized_literal_overflow_is_an_error():
    source = """
module TopModule (input [7:0] sel, input a, output reg y);
  always @(*) begin
    if (sel < 8'd256) y = a;
    else y = 0;
  end
endmodule
"""
    issues = literal_width_issues(source)

    assert [issue.code for issue in issues] == ["literal_width_overflow"]
    assert issues[0].severity == "error"
    assert "8'd256" in issues[0].message


def test_fitting_literals_and_unknown_bits_are_left_alone():
    source = """
module TopModule (input [7:0] sel, output reg y);
  initial y = 8'hff;
  always @(*) y = (sel == 8'd255) | (8'bx1 == 8'bx1);
endmodule
"""
    assert literal_width_issues(source) == []


def test_case_coverage_gap_is_reported():
    source = """
module TopModule (input [1:0] s, output reg y);
  always @(*) begin
    case (s)
      2'd0: y = 0;
      2'd1: y = 1;
    endcase
  end
endmodule
"""
    issues = case_coverage_issues(source, {"s": 2})

    assert [issue.code for issue in issues] == ["case_coverage_gap"]
    assert "covers 2 of 4 values" in issues[0].message


def test_case_with_default_or_full_coverage_is_left_alone():
    with_default = """
module TopModule (input [1:0] s, output reg y);
  always @(*) begin
    case (s)
      2'd0: y = 0;
      default: y = 1;
    endcase
  end
endmodule
"""
    full = """
module TopModule (input [1:0] s, output reg y);
  always @(*) begin
    case (s)
      2'd0: y = 0;
      2'd1: y = 1;
      2'd2: y = 0;
      2'd3: y = 1;
    endcase
  end
endmodule
"""
    assert case_coverage_issues(with_default, {"s": 2}) == []
    assert case_coverage_issues(full, {"s": 2}) == []


def test_declared_widths_fallback_without_frontend():
    source = """
module TopModule (
  input logic [7:0] sel,
  input [1:0] mode,
  input clk,
  output reg y
);
endmodule
"""
    widths = declared_signal_widths(source)

    assert widths["sel"] == 8
    assert widths["mode"] == 2
    assert widths["clk"] == 1
    assert widths["y"] == 1
