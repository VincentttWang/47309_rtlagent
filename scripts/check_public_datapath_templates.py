"""Local Vivado forward-check of public datapath test generators, not an Agent run."""
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "agent"))
sys.path.insert(0, str(ROOT / "tests"))
from test_public_datapath_templates import NEIGHBOR, SHIFT
from test_public_vector_contracts import cell_prompt, GALOIS
from fpga_agent.config import resolve_vivado_tools
from fpga_agent.design_contract import extract_design_contract
from fpga_agent.self_test import _neighbor_vectors_testbench, _arithmetic_shift_testbench, _cellular_testbench, _galois_lfsr_testbench
from fpga_agent.vivado import verify_rtl

NEIGHBOR_RTL = """module TopModule(input [6:0] bits, output [6:0] both_out,any_out,diff_out);
assign both_out={1'b0,bits[5:0]&bits[6:1]};
assign any_out={bits[6:1]|bits[5:0],1'b0};
assign diff_out=bits^{bits[0],bits[6:1]};
endmodule
"""
SHIFT_RTL = """module TopModule(input clk,load,ena,input [1:0] amount,input [15:0] data,output reg [15:0] q);
always @(posedge clk) if(load) q<=data; else if(ena) case(amount)
0:q<=q<<1; 1:q<=q<<3; 2:q<=$signed(q)>>>1; 3:q<=$signed(q)>>>3;
endcase
endmodule
"""
CELL_RTL = """module TopModule(input clock,reload,input [6:0] value,output reg [6:0] cells);
reg [6:0] next_cells;
integer i;
always @* begin
 for(i=0;i<7;i=i+1)
  next_cells[i]=cells[i] ^ ((i==0)?1'b0:cells[i-1]) ^ ((i==6)?1'b0:cells[i+1]);
end
always @(posedge clock) if(reload) cells<=value; else cells<=next_cells;
endmodule
"""
CELL_STALE_RTL = """module TopModule(input clock,reload,input [6:0] value,output reg [6:0] cells);
reg [6:0] next_cells;
integer i;
always @(posedge clock) begin
 if(reload) cells<=value;
 else begin
  for(i=0;i<7;i=i+1)
   next_cells[i]<=cells[i] ^ ((i==0)?1'b0:cells[i-1]) ^ ((i==6)?1'b0:cells[i+1]);
  cells<=next_cells;
 end
end
endmodule
"""
GALOIS_RTL = """module TopModule(input clk,reset,output reg [8:0] state);
always @(posedge clk) if(reset) state<=9'h1;
else state<=(state>>1) ^ (state[0]?9'h109:9'h0);
endmodule
"""


def main():
    output = ROOT / "runs" / "development" / "public_datapath_preflight" / datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S_%fZ")
    output.mkdir(parents=True)
    tools = resolve_vivado_tools("E:/xilinx/2026.1/Vivado/bin")
    cases = [
        ("neighbor_good", NEIGHBOR, NEIGHBOR_RTL, True, _neighbor_vectors_testbench),
        ("neighbor_wrong_direction", NEIGHBOR, NEIGHBOR_RTL.replace('{bits[0],bits[6:1]}', '{bits[5:0],bits[6]}'), False, _neighbor_vectors_testbench),
        ("shift_good", SHIFT, SHIFT_RTL, True, _arithmetic_shift_testbench),
        ("shift_unsigned_right", SHIFT, SHIFT_RTL.replace('$signed(q)', 'q'), False, _arithmetic_shift_testbench),
        ("cell_public_parity_good", cell_prompt().replace('cellular automaton', 'local update circuit'), CELL_RTL, True, _cellular_testbench),
        ("cell_stale_temporary", cell_prompt().replace('cellular automaton', 'local update circuit'), CELL_STALE_RTL, False, _cellular_testbench),
        ("galois_public_parameters_good", GALOIS.replace('Galois LFSR', 'state vector'), GALOIS_RTL, True, _galois_lfsr_testbench),
        ("galois_wrong_direction", GALOIS.replace('Galois LFSR', 'state vector'), GALOIS_RTL.replace('state>>1', 'state<<1'), False, _galois_lfsr_testbench),
        ("galois_left_public_parameters_good", GALOIS.replace('Galois LFSR', 'state vector').replace('shifts right', 'shifts left').replace('LSB output bit (state[0])', 'MSB output bit (state[8])'), GALOIS_RTL.replace('state>>1', 'state<<1').replace('state[0]?', 'state[8]?'), True, _galois_lfsr_testbench),
    ]
    if "--vectors-only" in sys.argv:
        cases = [case for case in cases if case[0].startswith(("cell_", "galois_"))]
    results = []
    for name, prompt, rtl, expected, builder in cases:
        directory = output / name
        directory.mkdir()
        candidate, tb = directory / "candidate.sv", directory / "selftest.sv"
        candidate.write_text(rtl, encoding="utf-8")
        source = builder(extract_design_contract(prompt), prompt)
        if source is None:
            raise AssertionError(name + " template rejected")
        tb.write_text(source, encoding="utf-8")
        result = verify_rtl(tools=tools, rtl_file=candidate, testbench_file=tb,
            design_top="TopModule", testbench_top="fpga_agent_selftest", run_dir=directory / "verify",
            task_id=name, clock_name="auto", pass_marker="SELFTEST_PASS",
            simulation_fail_patterns=(r"(?m)^SELFTEST_FAIL",), total_timeout=300)
        matched = result.passed if expected else result.stop_reason == "simulate_failed"
        results.append({"case":name, "matched":matched, "result":result.to_dict()})
        print(name, result.stop_reason, "matched=", matched, flush=True)
    (output / "summary.json").write_text(json.dumps(results, indent=2), encoding="utf-8")
    print("Evidence:", output, flush=True)
    return 0 if all(row["matched"] for row in results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
