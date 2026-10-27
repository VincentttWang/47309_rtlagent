from __future__ import annotations

import json
import re
import time
import urllib.parse
from collections import deque
from dataclasses import asdict, dataclass, field
from pathlib import Path

from fpga_agent.design_contract import DesignContract, extract_design_contract
from fpga_agent.fsm_table import MooreTableRow, extract_explicit_moore_table
from fpga_agent.generation import extract_rtl
from fpga_agent.llm import GenerationResponse, GenerationTimeoutError, OpenAICompatibleClient, reasoning_request_policy
from fpga_agent.rtl_checks import PortContract, extract_port_contract
from fpga_agent.public_boundaries import public_boundary_review, format_public_boundary_review
from fpga_agent.verilog_eval import PublicRTLTask
from fpga_agent.public_storage_tests import reset_duration_testbench, edge_output_stability_testbench
from fpga_agent.public_basic_logic import basic_logic_testbench
from fpga_agent.trace import record
from fpga_agent.public_binary_matrix import explicit_binary_matrix
from fpga_agent.public_waveform import explicit_combinational_observations
from fpga_agent.public_state_logic import extract_state_logic
from fpga_agent.public_arithmetic import signed_addition_testbench
from fpga_agent.public_partial_graph import partial_graph_testbench, partial_graph_facts
from fpga_agent.sampled_relations import RELATION_SANITY
from fpga_agent.test_scenarios import scenario_support, generate_scenarios


def _oracle_review_grounding_error(prompt: str, issues: list[str], source: str = "") -> str | None:
    """Reject a review's unsupported obligation, never accept its test by default."""
    ports = extract_port_contract(prompt)
    if not ports:
        return None  # Unknown interfaces cannot justify a negative assertion.
    # Explicit edge/timing prose keeps unusual clock names eligible.
    temporal = bool(re.search(r"\b(?:clock|posedge|negedge|flip.flop|sequential)\b", prompt, re.I))
    names = {port.name.lower() for port in ports}
    for issue in issues:
        for obligation, present in (
            ("clock", temporal or bool(names & {"clk", "clock"})
             or bool(re.search(r"\b(?:posedge|negedge)\b", source))),
            ("reset", bool(re.search(r"\breset\w*\b", prompt, re.I)) or bool(names & {"rst", "rst_n"})),
        ):
            # A positive description of absent signals is not a demand for
            # those signals. Match an actual obligation/missing-init claim.
            if not present and re.search(
                rf"\b(?:must|need(?:s)?(?: to)?|required to|essential to)\b[^.;]{{0,60}}\b{obligation}\b|"
                rf"\b(?:missing|uninitialized)\s+{obligation}\b|"
                rf"\b(?:does not|doesn't)\s+initialize\b[^.;]{{0,60}}\b{obligation}\b|"
                rf"\b{obligation}\b[^.;]{{0,30}}\b(?:is not initialized|must be initialized)\b",
                issue, re.I,
            ) and not re.search(r"\b(?:not required|not needed|acceptable|unnecessary)\b", issue, re.I):
                return f"Review demands {obligation}, absent from the public interface and behavior."
    if issues and all(re.search(r"\b(?:is|are) correct\b|expected output is correct", issue, re.I)
                      and not re.search(r"\b(?:incorrect|wrong|mismatch|race|undefined)\b", issue, re.I)
                      for issue in issues):
        return "Review rejects the test while describing every cited expected value as correct."
    return None


SELF_TEST_SYSTEM_PROMPT = """Generate an independent SystemVerilog self-test from the public specification only.
Return exactly one complete module named fpga_agent_selftest. Instantiate the required TopModule as the DUT.
Derive expected behavior directly from the specification; do not inspect or imitate an implementation.
Use only self-contained synthesizer-compatible SystemVerilog testbench constructs supported by Vivado xsim.
Declare testbench signals driven in initial/always blocks as logic or reg, never wire.
Do not declare TopModule or RefModule, include files, read files, use DPI/VPI, or access DUT internal hierarchy.
Exercise boundary cases, reset/clock sequencing, event priority, and representative state transitions when applicable.
For a sequence of events, compute each expected result from the state reached by the
preceding event, not from the initial state. Repeating an input need not repeat or
reverse its earlier effect. Use a small explicit expected-state model derived from
the public state-specific clauses; never replace these clauses with a global toggle.
Include the pre-event state, inputs and expected outputs in failure diagnostics.
For clocked behavior, drive inputs away from the DUT sampling edge (for example, at the opposite clock edge),
then check outputs after nonblocking assignments settle. Never drive and check a DUT input/output in the
same active-edge time slot. If the public specification requires a registered output, also change inputs
between clock edges and verify that the output does not change until the next sampling edge.
On the first failure print a line beginning SELFTEST_FAIL with useful public input/expected/actual values, then finish.
When verifying reset of a multi-bit vector specified as 'set/reset to 1', expect integer value 1 (e.g. 16'd1 or 32'd1), NEVER all-ones (65535 or ~0) unless the text explicitly states 'all ones'.
For edge capture circuits, test transitions immediately after reset deassertion to ensure input history is preserved.
Print SELFTEST_PASS only after every check succeeds. Return only SystemVerilog code, without Markdown or explanation.
"""


ORACLE_VERDICT_SCHEMA = (
    'Return JSON: {"accepted":boolean,"issues":[{"kind":"oracle_error|timing_error|'
    'test_code_error|coverage_gap","spec_quote":"exact public text",'
    '"test_quote":"exact test code","explanation":"concrete defect",'
    '"witness":{"inputs":"input sequence","expected":"required value",'
    '"test_expected":"value asserted by test"}}]}. '
    'Acceptance requires an empty issues list. Oracle errors require differing expected '
    'and test_expected values and an input witness. Timing/code errors require an actual '
    'code defect, not generic requirements. Classify missing cases ONLY as coverage_gap, '
    'not an incorrect oracle or DUT defect. Positive observations are not issues. '
    'Derive precedence from all PUBLIC examples, not an assumed convention. '
    'Report at most TWO actual defects, concisely. Unspecified behavior imposes no '
    'expected value and does not require X/Z. Check binary bit positions numerically; '
    'never call an expected value both correct and incorrect.'
) + RELATION_SANITY


def _validate_oracle_verdict(verdict: object, prompt: str, source: str) -> str | None:
    """Check rejection evidence topology; this does not prove semantic correctness."""
    if not isinstance(verdict, dict) or type(verdict.get('accepted')) is not bool:
        return 'self-test oracle review incomplete or invalid'
    issues = verdict.get('issues')
    if not isinstance(issues, list):
        return 'self-test oracle review incomplete or invalid'
    if verdict['accepted']:
        return None if not issues else 'self-test oracle review contradictory acceptance'
    if not issues:
        return 'self-test oracle review rejection lacks evidence'
    normalized = lambda text: re.sub(r'\s+', ' ', text).strip()
    kinds = []
    explanations = []
    for issue in issues:
        if not isinstance(issue, dict):
            return 'self-test oracle review invalid: rejection needs structured evidence, not prose'
        kind = issue.get('kind')
        if kind not in {'oracle_error','timing_error','test_code_error','coverage_gap'}:
            return 'self-test oracle review invalid: unknown defect kind'
        for field, original in (('spec_quote',prompt),('test_quote',source)):
            quote = issue.get(field)
            if not isinstance(quote,str) or len(quote.strip()) < 8 or normalized(quote) not in normalized(original):
                return 'self-test oracle review invalid: evidence quote is absent from ' + field
        explanation = issue.get('explanation')
        if not isinstance(explanation,str) or not explanation.strip():
            return 'self-test oracle review invalid: missing explanation'
        grounding = _oracle_review_grounding_error(prompt,[explanation],source)
        if grounding: return 'self-test oracle review invalid: ' + grounding
        if kind == 'oracle_error':
            witness = issue.get('witness')
            if not isinstance(witness,dict) or any(not isinstance(witness.get(key),str)
                or not witness[key].strip() for key in ('inputs','expected','test_expected')):
                return 'self-test oracle review invalid: missing concrete input/value witness'
            def value_key(text: str):
                literal = re.fullmatch(r"(?:\d+)?'([bdho])([0-9a-f_]+)", text.strip(), re.I)
                try:
                    if literal:
                        return int(literal.group(2).replace('_',''), {'b':2,'d':10,'h':16,'o':8}[literal.group(1).lower()])
                    if re.fullmatch(r"\d+",text.strip()): return int(text)
                except ValueError:
                    pass
                return normalized(text)
            if value_key(witness['expected']) == value_key(witness['test_expected']):
                return 'self-test oracle review invalid: alleged incorrect expected value is unchanged'
        kinds.append(kind); explanations.append(explanation)
    classification = 'coverage gap' if all(k == 'coverage_gap' for k in kinds) else 'test defect'
    return 'self-test oracle review ' + classification + ': ' + '; '.join(explanations)


@dataclass(frozen=True)
class SelfTestGenerationResult:
    accepted: bool
    reason: str
    testbench_file: str | None
    model: str | None = None
    elapsed_seconds: float = 0.0
    finish_reason: str | None = None
    usage: dict[str, int] | None = None
    source: str = "llm_public_prompt"
    confidence: str = "advisory"
    repair_eligible: bool = False
    attempts: tuple[dict, ...] = field(default_factory=tuple)
    retryable: bool = True

    def to_dict(self) -> dict:
        return asdict(self)


def _sv_type(port: PortContract) -> str:
    return "logic" if port.width == 1 else f"logic [{port.width - 1}:0]"


def _port_declarations(contract: DesignContract) -> list[str]:
    return [f"  {_sv_type(port)} {port.name};" for port in contract.ports]


def _dut_instance(contract: DesignContract) -> str:
    connections = ", ".join(f".{port.name}({port.name})" for port in contract.ports)
    return f"  {contract.design_top} dut({connections});"


def _single_io(contract: DesignContract) -> tuple[PortContract, PortContract] | None:
    inputs = [port for port in contract.ports if port.direction == "input"]
    outputs = [port for port in contract.ports if port.direction == "output"]
    if len(inputs) != 1 or len(outputs) != 1:
        return None
    return inputs[0], outputs[0]


def _popcount_testbench(contract: DesignContract) -> str | None:
    io = _single_io(contract)
    if contract.operation != "population_count" or io is None:
        return None
    input_port, output_port = io
    if input_port.width < 1 or output_port.width < 1:
        return None
    lines = [
        "`timescale 1ns/1ps",
        "module fpga_agent_selftest;",
        *_port_declarations(contract),
        _dut_instance(contract),
        "  integer i;",
        f"  logic [{input_port.width - 1}:0] pattern;",
        "  task automatic check_value;",
        f"    input logic [{input_port.width - 1}:0] value;",
        "    integer j;",
        "    integer expected;",
        "    begin",
        f"      {input_port.name} = value; #1;",
        "      expected = 0;",
        f"      for (j = 0; j < {input_port.width}; j = j + 1) expected = expected + value[j];",
        f"      if ({output_port.name} !== expected[{output_port.width - 1}:0]) begin",
        f'        $display("SELFTEST_FAIL input=%h expected=%0d actual=%h", value, expected, {output_port.name});',
        "        $finish;",
        "      end",
        "    end",
        "  endtask",
        "  initial begin",
        f"    check_value({input_port.width}'b0);",
        f"    check_value({{{input_port.width}{{1'b1}}}});",
        f"    for (i = 0; i < {input_port.width}; i = i + 1) begin",
        "      pattern = '0; pattern[i] = 1'b1; check_value(pattern);",
        "    end",
    ]
    if input_port.width > 1:
        alternating = sum(1 << bit for bit in range(0, input_port.width, 2))
        lines.append(f"    check_value({input_port.width}'h{alternating:x});")
    lines.extend(
        [
            '    $display("SELFTEST_PASS");',
            "    $finish;",
            "  end",
            "endmodule",
        ]
    )
    return "\n".join(lines) + "\n"


def _bit_reverse_testbench(contract: DesignContract, prompt: str) -> str | None:
    io = _single_io(contract)
    if contract.operation != "bit_permutation" or io is None:
        return None
    if not re.search(r"\breverse\s+(?:the\s+)?bit\s+order(?:ing)?\b|\bbit\s+(?:order|ordering)\s+reversal\b", prompt, re.IGNORECASE):
        return None
    input_port, output_port = io
    if input_port.width != output_port.width or input_port.width < 2:
        return None
    width = input_port.width
    lines = [
        "`timescale 1ns/1ps",
        "module fpga_agent_selftest;",
        *_port_declarations(contract),
        _dut_instance(contract),
        f"  logic [{width - 1}:0] expected;",
        f"  logic [{width - 1}:0] pattern;",
        "  task automatic check_value;",
        f"    input logic [{width - 1}:0] value;",
        "    integer j;",
        "    begin",
        f"      {input_port.name} = value;",
        f"      for (j = 0; j < {width}; j = j + 1) expected[j] = value[{width - 1}-j];",
        "      #1;",
        f"      if ({output_port.name} !== expected) begin",
        f'        $display("SELFTEST_FAIL input=%h expected=%h actual=%h", value, expected, {output_port.name});',
        "        $finish;",
        "      end",
        "    end",
        "  endtask",
        "  initial begin",
        f"    check_value({width}'b0);",
        f"    check_value({{{width}{{1'b1}}}});",
        f"    check_value({width}'b1);",
        f"    check_value(1'b1 << ({width}-1));",
    ]
    if width >= 4:
        pattern = sum(1 << bit for bit in range(0, width, 3))
        lines.append(f"    check_value({width}'h{pattern:x});")
    lines.extend(
        [
            '    $display("SELFTEST_PASS");',
            "    $finish;",
            "  end",
            "endmodule",
        ]
    )
    return "\n".join(lines) + "\n"


def _complete_karnaugh_map(
    contract: DesignContract, prompt: str
) -> tuple[PortContract, PortContract, dict[int, int | None]] | None:
    """Compatibility view of the generic explicit matrix parser."""
    parsed = explicit_binary_matrix(contract, prompt)
    if parsed is None or len(parsed[0]) != 1:
        return None
    return parsed[0][0], parsed[1], parsed[2]


def _karnaugh_map_testbench(contract: DesignContract, prompt: str, *, bindings=None) -> str | None:
    """Enumerate an explicitly labelled public binary matrix, not a solution."""

    parsed = explicit_binary_matrix(contract, prompt, bindings=bindings)
    if parsed is None:
        return None
    inputs, output_port, values = parsed
    width = sum(p.width for p in inputs)
    target = inputs[0].name if len(inputs)==1 else '{'+', '.join(p.name for p in inputs)+'}'
    lines = [
        "`timescale 1ns/1ps",
        "module fpga_agent_selftest;",
        *_port_declarations(contract),
        _dut_instance(contract),
        "  integer i;",
        "  logic expected;",
        "  logic care;",
        "  integer point_index = 0;",
        "  integer failures = 0;",
        "  initial begin",
        f"    for (i = 0; i < {1 << width}; i = i + 1) begin",
        f"      {target} = i[{width-1}:0];",
        "      care = 1'b1;",
        "      case (i)",
    ]
    lines.extend((f"        {width}'d{index}: expected = 1'b{values[index]};"
                  if values[index] is not None else
                  f"        {width}'d{index}: begin care = 1'b0; expected = 1'bx; end")
                 for index in range(1 << width))
    lines.extend([
        "        default: begin care = 1'b0; expected = 1'bx; end",
        "      endcase",
        "      #1;",
        "      if (care) begin",
        f'      $display("PUBLIC_POINT binary_matrix %0d %0d", point_index, ({output_port.name} === expected));',
        "      point_index = point_index + 1;",
        f"      if ({output_port.name} !== expected) begin",
        f'        $display("SELFTEST_FAIL input=%h expected=%b actual=%b", {target}, expected, {output_port.name});',
        "        failures = failures + 1;",
        "      end",
        "      end",
        "    end",
        f'    $display("PUBLIC_POINTS_DONE binary_matrix {sum(v is not None for v in values.values())}");',
        '    if (failures != 0) $finish;',
        '    $display("SELFTEST_PASS");',
        "    $finish;",
        "  end",
        "endmodule",
    ])
    return "\n".join(lines) + "\n"


def _combinational_waveform_testbench(contract: DesignContract, prompt: str) -> str | None:
    parsed = explicit_combinational_observations(contract, prompt)
    if parsed is None:
        return None
    inputs, outputs, points = parsed
    lines = ['`timescale 1ns/1ps', 'module fpga_agent_selftest;',
             *_port_declarations(contract), _dut_instance(contract),
             '  integer failures=0;', '  initial begin']
    index = 0
    for stimulus, expected in sorted(points.items()):
        lines += [f"    {p.name}={p.width}'d{value};" for p,value in zip(inputs,stimulus)]
        lines.append('    #1;')
        for (name,bit), value in sorted(expected.items()):
            port = next(p for p in outputs if p.name == name)
            target = name if port.width == 1 else f'{name}[{bit}]'
            lines += [f'    $display("PUBLIC_POINT waveform {index} %0d", ({target} === 1\'b{value}));',
                      f"    if ({target} !== 1'b{value}) begin",
                      f'      $display("SELFTEST_FAIL waveform input={stimulus} output={target} expected={value} actual=%b", {target});',
                      '      failures=failures+1; end']
            index += 1
    lines += [f'    $display("PUBLIC_POINTS_DONE waveform {index}");',
              '    if (failures != 0) $finish;', '    $display("SELFTEST_PASS");',
              '    $finish; end', 'endmodule']
    return '\n'.join(lines)+'\n'


def _external_state_logic_testbench(contract: DesignContract, prompt: str, *, table=None) -> str | None:
    table=extract_state_logic(contract,prompt) if table is None else table
    if table is None:return None
    from fpga_agent.state_relations import from_state_logic
    machine=from_state_logic(table,contract)
    ports={p.name:p for p in contract.ports};width=ports[table.state].width
    states=list(table.rows);count=len(states);clocks=list(contract.clock_ports)
    state_mask = 0
    for code in table.encodings.values():
        state_mask |= code
    values=(1<<count)-1 if table.multi_hot else count
    annotations=len(table.rows[states[0]][2])
    lines=['`timescale 1ns/1ps','module fpga_agent_selftest;',
           *_port_declarations(contract),_dut_instance(contract),
           f'  logic [{width-1}:0] public_codes[0:{count-1}], public_zero[0:{count-1}], public_one[0:{count-1}], expected_state;',
           f'  logic [{annotations-1}:0] public_outputs[0:{count-1}], expected_outputs;',
           '  integer failures=0,point_index=0,i,v;',
           '  task automatic check_point;',f'    input logic [{width-1}:0] value;',
           '    input logic control,clock_value;', '    integer j; begin',
           f'    {table.state}=value; {table.control}=control;',
           *[f'    {clock}=clock_value;' for clock in clocks],
           "    expected_state='0; expected_outputs='0;",
           f'    for(j=0;j<{count};j=j+1) begin']
    active='((value & public_codes[j]) != 0)' if table.one_hot else '(value == public_codes[j])'
    lines += [f'      if {active} begin',
              '        expected_state=expected_state | (control ? public_one[j] : public_zero[j]);',
              '        expected_outputs=expected_outputs | public_outputs[j]; end end', '    #1;']
    for name,kind,bit in table.bindings:
        expected=('expected_state' if kind=='next_vector' else f'expected_state[{bit}]'
                  if kind=='next' else f'expected_outputs[{bit}]')
        comparison=f'({name} === {expected})'
        lines += [f'    $display("PUBLIC_POINT state_logic %0d %0d",point_index,{comparison});',
                  '    point_index=point_index+1;',f'    if (!{comparison}) begin',
                  f'      $display("SELFTEST_FAIL state_logic state=%h input=%b output={name} expected=%h actual=%h",value,control,{expected},{name});',
                  '      failures=failures+1; end']
    lines += ['    end endtask', '  initial begin']
    for i,state in enumerate(states):
        zero=machine.step(state,{table.control:0})[0]
        one=machine.step(state,{table.control:1})[0]
        out=tuple(table.rows[state][2]);out_value=sum(value<<bit for bit,value in enumerate(out))
        lines += [f"    public_codes[{i}]={width}'d{table.encodings[state]}; public_zero[{i}]={width}'d{table.encodings[zero]}; public_one[{i}]={width}'d{table.encodings[one]}; public_outputs[{i}]={annotations}'d{out_value};"]
    loop=(f'    for(i=1;i<{1<<width};i=i+1)' if table.multi_hot else f'    for(i=0;i<{count};i=i+1)')
    value='i' if table.multi_hot else 'public_codes[i]'
    if table.multi_hot:
        loop += f" if ((i & ~{width}'d{state_mask}) == 0)"
    lines += [loop+' for(v=0;v<2;v=v+1) begin',f'      check_point({value},v,0);']
    if clocks:lines += [f'      check_point({value},v,1);']
    total_points=values*2*len(table.bindings)*(2 if clocks else 1)
    lines += ['    end',f'    $display("PUBLIC_POINTS_DONE state_logic {total_points}");',
              '    if (failures != 0) $finish;','    $display("SELFTEST_PASS");',
              '    $finish; end','endmodule']
    return '\n'.join(lines)+'\n'


def _serial_count_testbench(contract: DesignContract, prompt: str) -> str | None:
    """Serial load + modular decrement; control overlap is never exercised."""
    text=re.sub(r'\s+',' ',prompt)
    if (not re.search(r'\bshift register\b',text,re.I)
            or not re.search(r'\bdown counter\b',text,re.I)
            or re.search(r'\b(?:saturat\w*|underflow|overflow|minimum|maximum)\b',text,re.I)
            or len(contract.clock_ports)!=1 or contract.reset_ports
            or contract.clock_edge not in {'posedge','negedge'}):return None
    outputs=[p for p in contract.ports if p.direction=='output']
    inputs=[p for p in contract.ports if p.direction=='input' and p.name not in contract.clock_ports]
    if len(outputs)!=1 or len(inputs)!=3 or any(p.width!=1 for p in inputs):return None
    output=outputs[0]; n=output.width
    if not 2<=n<=16:return None
    load=re.search(r'\bData is shifted in (most|least)[- ]significant[- ]bit first when\s+([A-Za-z_]\w*)\s+is\s+1\b',text,re.I)
    count=re.search(r'\bdecremented when\s+([A-Za-z_]\w*)\s+is\s+1\b',text,re.I)
    if not load or not count:return None
    shift,count=load[2],count[1]
    names={p.name for p in inputs}
    if shift==count or not {shift,count}<=names:return None
    serial=next(iter(names-{shift,count})); clock=contract.clock_ports[0]
    edge=contract.clock_edge;drive='negedge' if edge=='posedge' else 'posedge'
    bit_order=f'{n}-1-j' if load[1].lower()=='most' else 'j'
    patterns=[0,(1<<n)-1,1,1<<(n-1),sum(1<<i for i in range(n) if i%3==0)]
    lines=['`timescale 1ns/1ps','module fpga_agent_selftest;',
           *_port_declarations(contract),_dut_instance(contract),
           f'  logic [{n-1}:0] expected, pattern;',
           '  integer j,k,point_index=0,failures=0;',
           f'  initial {clock}=0; always #5 {clock}=~{clock};',
           '  task automatic check_value; begin',
           f'    $display("PUBLIC_POINT serial_count %0d %0d", point_index, ({output.name} === expected));',
           '    point_index=point_index+1;',
           f'    if ({output.name} !== expected) begin',
           f'      $display("SELFTEST_FAIL serial_count shift=%b count=%b expected=%h actual=%h", {shift},{count},expected,{output.name});',
           '      failures=failures+1; end', '  end endtask',
           '  task automatic exercise;',f'    input logic [{n-1}:0] value; begin',
           '    pattern=value;',f'    for(j=0;j<{n};j=j+1) begin',
           f'      @({drive} {clock}); {shift}=1; {count}=0; {serial}=pattern[{bit_order}];',
           f'      @({edge} {clock}); #1; end',
           '    expected=value; check_value();',
           '    for(k=0;k<4;k=k+1) begin',
           f'      @({drive} {clock}); {shift}=0; {count}=0; {serial}=~{serial};',
           f'      @({edge} {clock}); #1; check_value();',
           f'      @({drive} {clock}); {count}=1; expected=expected-1\'b1;',
           f'      @({edge} {clock}); #1; check_value();',
           '    end', '  end endtask', '  initial begin',
           f'    {shift}=0; {count}=0; {serial}=0;']
    lines += [f"    exercise({n}'d{value});" for value in dict.fromkeys(patterns)]
    lines += ['    $display("PUBLIC_POINTS_DONE serial_count %0d",point_index);',
              '    if(failures!=0) $finish;','    $display("SELFTEST_PASS");',
              '    $finish; end','endmodule']
    return '\n'.join(lines)+'\n'


def _bcd_count_testbench(contract: DesignContract, prompt: str) -> str | None:
    """Check decimal recurrence/carry; no unspecified reset value is invented."""
    text=re.sub(r'\s+',' ',prompt)
    digits=re.search(r'\b(\d+)[- ]digit\s+BCD\b',text,re.I)
    if (not digits or len(contract.clock_ports)!=1 or len(contract.reset_ports)!=1
            or contract.clock_edge not in {'posedge','negedge'}
            or contract.reset_style!='synchronous'
            or contract.reset_polarity not in {'active_high','active_low'}):return None
    n=int(digits[1])
    if not 2<=n<=6:return None
    clock=contract.clock_ports[0];reset=contract.reset_ports[0]
    inputs=[p for p in contract.ports if p.direction=='input']
    outputs=[p for p in contract.ports if p.direction=='output']
    if len(inputs)!=2 or {p.name for p in inputs}!={clock,reset} or any(p.width!=1 for p in inputs) or len(outputs)!=2:return None
    packed=[p for p in outputs if p.width==4*n];enables=[p for p in outputs if p.width==n-1]
    if len(packed)!=1 or len(enables)!=1:return None
    word=packed[0].name
    enable=enables[0].name
    if (not re.search(rf'\b{re.escape(word)}\[3:0\]\s+is the ones digit',text,re.I)
            or not re.search(rf'\b{re.escape(word)}\[7:4\]\s+is the tens digit',text,re.I)
            or not re.search(rf'For digits\s*\[{n-1}:1\].*?enable signal indicating when each of the upper[^.]{{0,60}}\bshould be incremented\b',text,re.I)):
        return None
    edge=contract.clock_edge;drive='negedge' if edge=='posedge' else 'posedge'
    asserted=1 if contract.reset_polarity=='active_high' else 0
    cycles=min(10**n+1,10001)
    lines=['`timescale 1ns/1ps','module fpga_agent_selftest;',
           *_port_declarations(contract),_dut_instance(contract),
           f'  logic [{4*n-1}:0] previous, expected;',
           '  logic carry,valid;', '  integer i,j,point_index=0,failures=0;',
           f'  initial {clock}=0; always #5 {clock}=~{clock};',
           '  task automatic check_enables;',
           '    integer digit, expected_count; reg prefix_nines; begin',
           "      prefix_nines=1'b1; expected_count=0;",
           f'      for(digit=0;digit<{n-1};digit=digit+1) begin',
           f"        prefix_nines=prefix_nines && ({word}[digit*4+:4]==4'd9);",
           '        if(prefix_nines) expected_count=expected_count+1; end',
           f'      $display("PUBLIC_POINT decimal_count %0d %0d",point_index,(!$isunknown({enable}) && $countones({enable})==expected_count));',
           '      point_index=point_index+1;',
           f'      if($isunknown({enable}) || $countones({enable})!=expected_count) begin',
           f'        $display("SELFTEST_FAIL decimal_enable current=%h expected_count=%0d actual=%h",{word},expected_count,{enable});',
           '        failures=failures+1; end',
           '    end endtask',
           '  initial begin',f'    {reset}=1\'b{asserted};',
           f'    @({edge} {clock}); #1;',f'    @({drive} {clock}); {reset}=1\'b{1-asserted}; #1;',
           f'    for(i=0;i<{cycles};i=i+1) begin',
           f'      previous={word}; valid=!$isunknown(previous);',
           f"      for(j=0;j<{n};j=j+1) if(previous[j*4+:4]>9) valid=0;",
           '      if(!valid) begin $display("PUBLIC_CHECK_UNAVAILABLE decimal state not established"); $finish; end',
           '      check_enables();',
           # Check the recurrence from an observed legal state. Do not infer
           # unspecified reset values or the bit order of the enable output.
           "      carry=1'b1; expected=previous;",
           f'      for(j=0;j<{n};j=j+1) begin',
           "        if(carry) expected[j*4+:4]=(previous[j*4+:4]==9) ? 4'd0 : previous[j*4+:4]+4'd1;",
           '        carry=carry && (previous[j*4+:4]==9); end',
           f'      @({edge} {clock}); #1;',
           f'      $display("PUBLIC_POINT decimal_count %0d %0d",point_index,({word} === expected));',
           '      point_index=point_index+1;',
           f'      if({word} !== expected) begin',
           f'        $display("SELFTEST_FAIL decimal_update previous=%h expected=%h actual=%h",previous,expected,{word});',
           '        failures=failures+1; end',
           '      check_enables();',
           f'      @({drive} {clock}); #1; end',
           '    $display("PUBLIC_POINTS_DONE decimal_count %0d",point_index);',
           '    if(failures!=0) $finish;','    $display("SELFTEST_PASS");',
           '    $finish; end','endmodule']
    return '\n'.join(lines)+'\n'


def _serial_shift_mux_testbench(contract: DesignContract, prompt: str) -> str | None:
    """Check a fully specified serial shift register with indexed mux readout."""

    if (
        contract.operation != "shift_datapath"
        or contract.clock_edge != "posedge"
        or len(contract.clock_ports) != 1
        or contract.reset_ports
    ):
        return None
    width_match = re.search(r"\b(\d+)-bit shift register\b", prompt, re.IGNORECASE)
    state_match = re.search(
        r"\b([A-Za-z_]\w*)\[0\]\s*\.\.\.\s*\1\[(\d+)\]", prompt
    )
    if not width_match or not state_match:
        return None
    width = int(width_match.group(1))
    state = state_match.group(1)
    if width < 2 or width > 64 or int(state_match.group(2)) != width - 1:
        return None
    serial_match = re.search(
        rf"input should be called\s+([A-Za-z_]\w*),\s*which feeds the input of\s+{re.escape(state)}\[0\]",
        prompt, re.IGNORECASE,
    )
    enable_match = re.search(
        r"\b([A-Za-z_]\w*) input is synchronous active high\s+and controls whether to shift",
        prompt, re.IGNORECASE,
    )
    read_match = re.search(
        rf"when\s+([A-Za-z_]\w*)\s+is\s+(0+)\s*,\s*([A-Za-z_]\w*)\s*=\s*{re.escape(state)}\[0\]\s*,\s*"
        rf"when\s+\1\s+is\s+(0*1)\s*,\s*\3\s*=\s*{re.escape(state)}\[1\]",
        prompt, re.IGNORECASE,
    )
    if not serial_match or not enable_match or not read_match:
        return None
    serial = serial_match.group(1)
    enable = enable_match.group(1)
    address = read_match.group(1)
    output = read_match.group(3)
    address_width = len(read_match.group(2))
    if width != 1 << address_width or len(read_match.group(4)) != address_width:
        return None
    ports = {port.name: port for port in contract.ports}
    clock = contract.clock_ports[0]
    if (
        serial not in ports or ports[serial].direction != "input" or ports[serial].width != 1
        or enable not in ports or ports[enable].direction != "input" or ports[enable].width != 1
        or output not in ports or ports[output].direction != "output" or ports[output].width != 1
    ):
        return None
    if address in ports and ports[address].direction == "input" and ports[address].width == address_width:
        address_expr = address
        address_names = {address}
    elif len(address) == address_width and all(
        char in ports and ports[char].direction == "input" and ports[char].width == 1
        for char in address
    ):
        address_expr = "{" + ",".join(address) + "}"
        address_names = set(address)
    else:
        return None
    expected_inputs = {clock, enable, serial} | address_names
    if {port.name for port in contract.ports if port.direction == "input"} != expected_inputs:
        return None
    pattern = sum(1 << bit for bit in range(width) if bit % 4 in {0, 1})
    lines = [
        "`timescale 1ns/1ps",
        "module fpga_agent_selftest;",
        *_port_declarations(contract),
        _dut_instance(contract),
        f"  logic [{width - 1}:0] expected;",
        f"  logic [{width - 1}:0] pattern;",
        "  integer i;",
        "  task automatic tick(input logic shift_enable, input logic serial_bit);",
        "    begin",
        f"      {clock} = 0; {enable} = shift_enable; {serial} = serial_bit; #2;",
        f"      {clock} = 1; #1;",
        f"      if (shift_enable) expected = {{expected[{width - 2}:0], serial_bit}};",
        f"      {clock} = 0; #1;",
        "    end",
        "  endtask",
        "  task automatic check_all_addresses;",
        "    integer address_index;",
        "    begin",
        f"      for (address_index = 0; address_index < {width}; address_index = address_index + 1) begin",
        f"        {address_expr} = address_index[{address_width - 1}:0]; #1;",
        f"        if ({output} !== expected[address_index]) begin",
        f'          $display("SELFTEST_FAIL address=%0d expected=%b actual=%b", address_index, expected[address_index], {output});',
        "          $finish;",
        "        end",
        "      end",
        "    end",
        "  endtask",
        "  initial begin",
        f"    {clock} = 0; {enable} = 0; {serial} = 0; {address_expr} = '0; expected = '0;",
        f"    pattern = {width}'h{pattern:x};",
        f"    for (i = 0; i < {width}; i = i + 1) begin",
        f"      tick(1'b1, pattern[{width - 1}-i]);",
        "    end",
        "    check_all_addresses();",
        "    for (i = 0; i < 3; i = i + 1) begin",
        f"      tick(1'b0, i[0]); check_all_addresses();",
        "    end",
        f"    for (i = 0; i < {width}; i = i + 1) begin",
        "      tick(1'b1, (i % 3) == 0); check_all_addresses();",
        "    end",
        '    $display("SELFTEST_PASS");',
        "    $finish;",
        "  end",
        "endmodule",
    ]
    return "\n".join(lines) + "\n"


def _registered_edge_testbench(contract: DesignContract, prompt: str) -> str | None:
    """Test a public, per-bit edge pulse only when its cycle timing is explicit."""

    if (
        contract.design_type != "sequential"
        or contract.operation != "edge_detection"
        or contract.clock_edge != "posedge"
        or len(contract.clock_ports) != 1
        or contract.reset_ports
        or contract.latency_cycles not in {None, 1}
    ):
        return None
    clock = contract.clock_ports[0]
    data_inputs = [
        port
        for port in contract.ports
        if port.direction == "input" and port.name != clock
    ]
    outputs = [port for port in contract.ports if port.direction == "output"]
    if (
        len(data_inputs) != 1
        or len(outputs) != 1
        or data_inputs[0].width != outputs[0].width
    ):
        return None

    prose = re.sub(r"\s+", " ", prompt).lower()
    # A phrase such as "positive edge detection" describes the data signal,
    # not necessarily the active clock edge. Require the clock edge itself to
    # be explicit before producing authoritative timing feedback.
    if not re.search(
        r"\b(?:positive|rising)[- ]edge triggered\b|"
        r"\bposedge\s+\w+\b|"
        r"\b(?:positive|rising) edge of (?:the )?clock\b",
        prose,
    ):
        return None
    if not re.search(r"\b(?:the|one) (?:clock )?cycle after\b", prose):
        return None
    # Captured/sticky flags are not one-cycle pulses. A reset or extra control
    # signal also needs a separate public contract rather than this template.
    if re.search(r"\b(?:capture|latched?|remain(?:s|ing)?|sticky|until reset)\b", prose):
        return None
    rise = bool(re.search(r"\b0\s*(?:to|->)\s*1\b", prose))
    fall = bool(re.search(r"\b1\s*(?:to|->)\s*0\b", prose))
    if not (rise or fall):
        return None

    input_port, output_port = data_inputs[0], outputs[0]
    width = input_port.width
    if rise and fall:
        expected_expr = "value ^ previous_sample"
        mode = "both"
    elif rise:
        expected_expr = "value & ~previous_sample"
        mode = "rising"
    else:
        expected_expr = "~value & previous_sample"
        mode = "falling"
    lines = [
        "`timescale 1ns/1ps",
        "module fpga_agent_selftest;",
        *_port_declarations(contract),
        _dut_instance(contract),
        f"  logic [{width - 1}:0] previous_sample;",
        "  integer bit_index;",
        f"  logic [{width - 1}:0] pattern;",
        f"  always #5 {clock} = ~{clock};",
        "  task automatic step_and_check;",
        f"    input logic [{width - 1}:0] value;",
        f"    logic [{width - 1}:0] expected;",
        "    begin",
        f"      @(negedge {clock});",
        f"      {input_port.name} = value;",
        f"      expected = {expected_expr};",
        f"      @(posedge {clock}); #1;",
        f"      if ({output_port.name} !== expected) begin",
        f'        $display("SELFTEST_FAIL {mode} input=%h previous=%h expected=%h actual=%h", value, previous_sample, expected, {output_port.name});',
        "        $finish;",
        "      end",
        "      // A registered output must hold even when the input changes mid-cycle.",
        f"      {input_port.name} = ~value; #1;",
        f"      if ({output_port.name} !== expected) begin",
        f'        $display("SELFTEST_FAIL midcycle input=%h expected=%h actual=%h", {input_port.name}, expected, {output_port.name});',
        "        $finish;",
        "      end",
        "      previous_sample = value;",
        "    end",
        "  endtask",
        "  initial begin",
        f"    {clock} = 1'b0; {input_port.name} = '0; previous_sample = '0;",
        "    // Prime the DUT's unreset history; the first output may be unknown.",
        f"    @(posedge {clock}); #1;",
        "    step_and_check('0);",
        "    step_and_check('1);",
        "    step_and_check('0);",
        "    for (bit_index = 0; bit_index < " + str(width) + "; bit_index = bit_index + 1) begin",
        "      pattern = '0; pattern[bit_index] = 1'b1;",
        "      step_and_check(pattern);",
        "      step_and_check('0);",
        "    end",
        '    $display("SELFTEST_PASS");',
        "    $finish;",
        "  end",
        "endmodule",
    ]
    return "\n".join(lines) + "\n"


def _combinational_moore_testbench(
    contract: DesignContract,
    rows: tuple[MooreTableRow, ...],
    encodings: dict[str, str],
) -> str | None:
    if contract.design_type != "combinational" and (contract.clock_ports or contract.reset_ports):
        return None
    if not encodings:
        return None
    from fpga_agent.fsm_table import external_moore_ports
    from fpga_agent.public_state_logic import StateLogic
    state_port,next_port=external_moore_ports(contract,encodings)
    data_inputs = [p for p in contract.ports if p.direction == "input" and p is not state_port]
    data_outputs = [p for p in contract.ports if p.direction == "output" and p is not next_port]
    if state_port is None or next_port is None or len(data_inputs) != 1 or len(data_outputs) != 1:
        return None
    input_port, output_port = data_inputs[0], data_outputs[0]
    if input_port.width != 1 or output_port.width != 1 or state_port.width != next_port.width:
        return None
    table=StateLogic(state_port.name,input_port.name,
        {name:int(bits.split('b')[1],2) for name,bits in encodings.items()},
        {r.state:(r.next_zero,r.next_one,(r.output,)) for r in rows},
        ((next_port.name,'next_vector',0),(output_port.name,'moore',0)),False,False)
    return _external_state_logic_testbench(contract,'',table=table)


def _paths_from_reset(
    rows: tuple[MooreTableRow, ...], reset_state: str
) -> dict[str, list[int]]:
    table = {row.state: row for row in rows}
    paths: dict[str, list[int]] = {reset_state: []}
    queue: deque[str] = deque([reset_state])
    while queue:
        state = queue.popleft()
        row = table[state]
        for value, target in ((0, row.next_zero), (1, row.next_one)):
            if target not in paths:
                paths[target] = paths[state] + [value]
                queue.append(target)
    return paths


def _sequential_moore_testbench(
    contract: DesignContract, rows: tuple[MooreTableRow, ...]
) -> str | None:
    if contract.design_type != "sequential":
        return None
    if len(contract.clock_ports) != 1 or len(contract.reset_ports) != 1:
        return None
    if contract.clock_edge != "posedge":
        return None
    if contract.reset_style not in {"synchronous", "asynchronous"}:
        return None
    if contract.reset_polarity not in {"active_high", "active_low"}:
        return None
    states = {row.state for row in rows}
    reset_state = contract.reset_target
    if reset_state not in states:
        return None
    data_inputs = [p for p in contract.ports if p.direction == "input" and p.name not in set(contract.clock_ports + contract.reset_ports)]
    outputs = [p for p in contract.ports if p.direction == "output"]
    if len(data_inputs) != 1 or len(outputs) != 1 or data_inputs[0].width != 1 or outputs[0].width != 1:
        return None
    paths = _paths_from_reset(rows, reset_state)
    if set(paths) != states:
        return None
    input_port, output_port = data_inputs[0], outputs[0]
    from fpga_agent.state_relations import from_moore_rows
    machine=from_moore_rows(rows,contract)
    def state_output(state):return machine.states[state]['outputs'][output_port.name]
    clock = contract.clock_ports[0]
    reset = contract.reset_ports[0]
    asserted = "1'b1" if contract.reset_polarity == "active_high" else "1'b0"
    deasserted = "1'b0" if contract.reset_polarity == "active_high" else "1'b1"
    lines = [
        "`timescale 1ns/1ps",
        "module fpga_agent_selftest;",
        *_port_declarations(contract),
        _dut_instance(contract),
        f"  always #5 {clock} = ~{clock};",
        "  task automatic expect_output;",
        "    input logic expected_value;",
        "    begin",
        "      #1;",
        f"      if ({output_port.name} !== expected_value) begin",
        f'        $display("SELFTEST_FAIL input=%b expected_out=%b actual_out=%b", {input_port.name}, expected_value, {output_port.name});',
        "        $finish;",
        "      end",
        "    end",
        "  endtask",
        "  task automatic reset_dut;",
        "    begin",
        f"      {reset} = {asserted}; {input_port.name} = 1'b0;",
    ]
    if contract.reset_style == "asynchronous":
        lines.extend(["      #2;", f"      {reset} = {deasserted};", "      #1;"])
    else:
        lines.extend([f"      @(posedge {clock}); #1;", f"      {reset} = {deasserted};", "      #1;"])
    lines.extend([f"      expect_output(1'b{state_output(reset_state)});", "    end", "  endtask"])
    lines.extend(
        [
            "  task automatic step_and_expect;",
            "    input logic input_value;",
            "    input logic expected_value;",
            "    begin",
            f"      {input_port.name} = input_value;",
            f"      @(posedge {clock});",
            "      expect_output(expected_value);",
            "    end",
            "  endtask",
            "  initial begin",
            f"    {clock} = 1'b0; {reset} = {deasserted}; {input_port.name} = 1'b0;",
        ]
    )
    for row in rows:
        for value, target in ((0, row.next_zero), (1, row.next_one)):
            lines.append("    reset_dut();")
            current = reset_state
            for path_value in paths[row.state]:
                current=machine.step(current,{input_port.name:path_value})[0]
                lines.append(f"    step_and_expect(1'b{path_value}, 1'b{state_output(current)});")
            target=machine.step(row.state,{input_port.name:value})[0]
            lines.append(f"    step_and_expect(1'b{value}, 1'b{state_output(target)});")
    lines.extend(
        [
            '    $display("SELFTEST_PASS");',
            "    $finish;",
            "  end",
            "endmodule",
        ]
    )
    return "\n".join(lines) + "\n"


def _plain_dff_testbench(contract: DesignContract, prompt: str) -> str | None:
    """Narrow direct-DFF contract: no reset/feedback/enable or hidden initial value."""
    prose = re.sub(r"\s+", " ", prompt).lower()
    if not re.search(r"\b(?:d flip[- ]flops?|dffs?)\b", prose):
        return None
    # Require a complete, simple behavioral clause rather than a DFF mentioned
    # inside a larger circuit. Any unrecognized prose falls back to advisory tests.
    behavior = re.sub(r"^.*?(?:the module should|the module must)\s+", "", prose)
    if not re.fullmatch(
        r"(?:include|contain)\s+(?:\d+\s+)?d flip[- ]flops?\.\s*"
        r"all dffs should be triggered by the (?:positive|negative) edge of clock\.?",
        behavior,
    ):
        return None
    if contract.reset_ports or len(contract.clock_ports) != 1:
        return None
    clock = contract.clock_ports[0]
    inputs = [p for p in contract.ports if p.direction == "input" and p.name != clock]
    outputs = [p for p in contract.ports if p.direction == "output"]
    if len(inputs) != 1 or len(outputs) != 1 or inputs[0].width != outputs[0].width:
        return None
    data, output = inputs[0], outputs[0]
    if data.width < 1 or data.width > 1024:
        return None
    count = re.search(r"(?:include|contain)\s+(\d+)\s+d flip", behavior)
    if count and int(count.group(1)) != data.width:
        return None
    edge = "posedge" if "positive edge" in behavior else "negedge"
    opposite = "negedge" if edge == "posedge" else "posedge"
    lines = ["`timescale 1ns/1ps", "module fpga_agent_selftest;",
             *_port_declarations(contract), _dut_instance(contract),
             f"  always #5 {clock} = ~{clock};", "  integer j;",
             f"  logic [{data.width - 1}:0] pattern;",
             "  task automatic check_sample;",
             f"    input logic [{data.width - 1}:0] value;", "    begin",
             f"      @({opposite} {clock}); {data.name} = value;",
             f"      @({edge} {clock}); #1;",
             f"      if ({output.name} !== value) begin",
             '        $display("SELFTEST_FAIL DFF sampling"); $finish; end',
             f"      {data.name} = ~value; #1;",
             f"      if ({output.name} !== value) begin",
             '        $display("SELFTEST_FAIL DFF between-edge hold"); $finish; end',
             "    end", "  endtask", "  initial begin",
             f"    {clock} = 0; {data.name} = '0;",
             "    // No power-up assertion: public text supplies no initial value.",
             "    check_sample('0); check_sample('1);",
             f"    for (j = 0; j < {data.width}; j = j + 1) begin",
             "      pattern = '0; pattern[j] = 1'b1; check_sample(pattern);",
             "      check_sample(~pattern);", "    end",
             '    $display("SELFTEST_PASS"); $finish;', "  end", "endmodule"]
    return "\n".join(lines) + "\n"


def _neighbor_vectors_testbench(contract: DesignContract, prompt: str) -> str | None:
    """Recognize fully specified neighbor operators, never infer an omitted boundary."""
    inputs = [p for p in contract.ports if p.direction == "input"]
    outputs = [p for p in contract.ports if p.direction == "output"]
    if len(inputs) != 1 or len(outputs) != 3 or inputs[0].width < 2:
        return None
    n = inputs[0].width
    if any(p.width != n for p in outputs):
        return None
    text = re.sub(r"\s+", " ", prompt.lower())
    sections = re.findall(r"\(\d+\)\s*(\w+)\s*:\s*(.*?)(?=\(\d+\)|$)", text)
    expressions = {}
    for name, clause in sections:
        if name not in {p.name.lower() for p in outputs}:
            continue
        if "both" in clause and "neighbour to the left" in clause and re.search(r"set .*? to be zero", clause):
            expressions[name] = f"(j == {n-1}) ? 1'b0 : value[j] & value[j+1]"
        elif "any" in clause and "neighbour to the right" in clause and re.search(r"set .*? to be zero", clause):
            expressions[name] = "(j == 0) ? 1'b0 : value[j] | value[j-1]"
        elif "different" in clause and "neighbour to the left" in clause and "wrapping around" in clause:
            expressions[name] = f"value[j] ^ value[(j == {n-1}) ? 0 : j+1]"
    if len(expressions) != 3:
        return None
    lines = ["`timescale 1ns/1ps", "module fpga_agent_selftest;", *_port_declarations(contract), _dut_instance(contract),
             f"  logic [{n-1}:0] pattern; integer i;", "  task automatic check_value;",
             f"    input logic [{n-1}:0] value; integer j; logic expected; begin",
             f"      {inputs[0].name} = value; #1;", f"      for (j=0; j<{n}; j=j+1) begin"]
    for p in outputs:
        lines += [f"        expected = {expressions[p.name.lower()]};",
                  f'        if ({p.name}[j] !== expected) begin $display("SELFTEST_FAIL neighbor output={p.name} bit=%0d input=%h expected=%b actual=%b", j, value, expected, {p.name}[j]); $finish; end']
    lines += ["      end end endtask", "  initial begin", "    check_value('0); check_value('1);",
              f"    for (i=0; i<{n}; i=i+1) begin pattern='0; pattern[i]=1'b1; check_value(pattern); check_value(~pattern); end",
              f"    for (i=0; i<{n}; i=i+1) pattern[i]=(i%2); check_value(pattern); check_value(~pattern);",
              '    $display("SELFTEST_PASS"); $finish; end', "endmodule"]
    return "\n".join(lines) + "\n"


def _deterministic_public_tests(task: PublicRTLTask, *, bindings=None) -> tuple[list[tuple[str, str]], list[dict]]:
    """Retain each builder's applicability gate; inspect all, not first-match."""
    contract = extract_design_contract(task.prompt, design_top=task.design_top)
    from fpga_agent.rtl_checks import public_interface_evidence
    interface = public_interface_evidence(task.prompt)
    if interface['conflicts']:
        return [], [dict(check='public_interface_consistency', status='unsupported',
                         reason='conflicting public declarations', conflicts=interface['conflicts'])]
    legacy_indices_supported = not any(not p.canonical_indexing or p.signed for p in contract.ports)
    checks, inventory = [], []
    from fpga_agent.public_state_logic import stored_graph_facts
    graph = stored_graph_facts(contract, task.prompt)
    if graph is not None:
        # Reuse the existing state interpreter and driver. No reset is inferred
        # from state ordering or labels when the public graph omits it.
        rows = tuple(MooreTableRow(s, row['next'][0], row['next'][1], row['output'])
                     for s, row in graph['states'].items())
        from dataclasses import replace
        source = _sequential_moore_testbench(replace(contract, reset_target=graph['reset_state']), rows)
        reason = 'literal_sequential_graph'
        inventory.append(dict(check=reason, status='applicable' if source else 'unsupported',
            reason=None if source else 'public sampling/reset relation not established',
            coverage='public_graph_reachable_histories_only'))
        if source:
            checks.append((source, reason))
    builders = ((basic_logic_testbench, "basic_scalar_logic_public_contract"),
                            (signed_addition_testbench, "signed_addition_boundaries"),
                            (reset_duration_testbench, "reset_duration_public_contract"),
                            (partial_graph_testbench, "literal_partial_graph_histories"),
                            (_neighbor_vectors_testbench, "neighbor_vectors_public_contract"),
                            (_plain_dff_testbench, "direct_dff_public_sampling_contract"),
                            (lambda c, p: _popcount_testbench(c), "population_count_public_contract"),
                            (_bit_reverse_testbench, "bit_reverse_public_contract"),
                            (_karnaugh_map_testbench, "complete_public_karnaugh_map"),
                            (_combinational_waveform_testbench, "literal_combinational_waveform"),
                            (_external_state_logic_testbench, "explicit_external_state_logic"),
                            (_serial_count_testbench, "serial_load_modular_decrement"),
                            (_bcd_count_testbench, "decimal_counter_recurrence"),
                            (_registered_edge_testbench, "registered_edge_public_contract"),
                            (edge_output_stability_testbench, "edge_output_stability_public_contract"),
                            (_serial_shift_mux_testbench, "serial_shift_mux_public_contract"),
                            )
    for builder, reason in builders:
        if not legacy_indices_supported and builder not in (_karnaugh_map_testbench, signed_addition_testbench, partial_graph_testbench):
            inventory.append({"check": reason, "status": "unsupported",
                              "reason": "builder requires unsigned zero-based descending port indices"})
            continue
        source = (builder(contract, task.prompt,bindings=bindings) if builder is _karnaugh_map_testbench
                  else builder(contract, task.prompt))
        inventory.append({"check": reason, "status": "applicable" if source else "not_applicable",
                          "coverage": "builder_contract_only_not_whole_spec_proof"})
        if source and builder is edge_output_stability_testbench:
            inventory[-1].update(coverage='inter_edge_output_hold_only',
                active_clock_edge='not_inferred',pulse_values='not_checked',whole_spec_coverage='not_proven')
        if source and builder is partial_graph_testbench:
            facts = partial_graph_facts(contract, task.prompt)
            inventory[-1].update(coverage='unambiguous_reachable_graph_histories_only',
                conflicts=facts['conflicts'], blocked_states=facts['blocked_states'],
                witness_count=len(facts['witnesses']), whole_spec_coverage='not_proven')
            inventory[-1]['omitted_witnesses'] = facts['omitted_witnesses']
        if source and builder is _external_state_logic_testbench:
            from fpga_agent.public_state_logic import external_state_domain
            inventory[-1]['input_domain'] = external_state_domain(extract_state_logic(contract, task.prompt))
        if source:
            checks.append((source, reason))
    table = extract_explicit_moore_table(task.prompt, contract) if legacy_indices_supported else None
    if table is not None:
        for source, reason in ((_combinational_moore_testbench(contract, table.rows, table.encoding_map), "complete_combinational_moore_table"),
                               (_sequential_moore_testbench(contract, table.rows), "complete_reachable_sequential_moore_table")):
            inventory.append({"check": reason, "status": "applicable" if source else "not_applicable",
                              "coverage": "builder_contract_only_not_whole_spec_proof"})
            if source:
                checks.append((source, reason))
    from fpga_agent.behavior_coverage import comparison_scope
    sources = {name: source for source, name in checks}
    for item in inventory:
        if item['check'] in sources:
            item['scope'] = comparison_scope(sources[item['check']], contract)
            item['semantic_authority'] = 'literal_public_contract'
    matrix = next((item for item in inventory if item['check'] == 'complete_public_karnaugh_map'
                   and item['status'] == 'applicable'), None)
    if matrix is not None:
        evidence = {}
        explicit_binary_matrix(contract, task.prompt, evidence=evidence, bindings=bindings)
        matrix['semantic_authority'] = ('literal_public_contract' if evidence.get('public_indices_verified')
                                        else 'unconfirmed_axis_mapping')
        matrix['mapping_basis'] = evidence.get('mapping_basis')
        matrix['binding_confirmed'] = bool(evidence.get('public_indices_verified'))
    from fpga_agent.oracle_authority import check_authority
    for item in inventory:
        if item['check'] in sources:
            item.update(check_authority(item))
    return checks, inventory


def _deterministic_public_testbench(task: PublicRTLTask) -> tuple[str, str] | None:
    from fpga_agent.behavior_coverage import combine_deterministic_tests
    checks, _ = _deterministic_public_tests(task)
    if not checks:
        return None
    return combine_deterministic_tests(checks), checks[0][1] if len(checks) == 1 else "composed_public_contracts"


def _validate_self_test(source: str, design_top: str) -> str | None:
    if not re.search(r"\bmodule\s+fpga_agent_selftest\b", source):
        return "missing module fpga_agent_selftest"
    if not re.search(r"\bendmodule\b", source):
        return "incomplete self-test module"
    if re.search(rf"\bmodule\s+{re.escape(design_top)}\b", source):
        return "self-test illegally declares the DUT implementation"
    if re.search(r"\bRefModule\b", source):
        return "self-test references a private reference module"
    if not re.search(rf"\b{re.escape(design_top)}\b\s+\w+\s*\(", source):
        return f"self-test does not instantiate {design_top}"
    if "SELFTEST_PASS" not in source:
        return "self-test has no SELFTEST_PASS terminal marker"
    if "SELFTEST_FAIL" not in source and "$fatal" not in source:
        return "self-test has no failure marker"
    forbidden = re.search(
        r"`include|\$(?:readmem|fopen|fread|fscanf)|\b(?:import|export)\s+\"DPI|"
        r"\bvpi_|\b(?:force|release)\b",
        source,
        re.IGNORECASE,
    )
    if forbidden:
        return f"self-test uses forbidden external mechanism: {forbidden.group(0)}"
    hierarchy_code = re.sub(
        r'"(?:\\.|[^"\\])*"|//[^\n]*|/\*[\s\S]*?\*/',
        lambda match: " " * len(match.group(0)), source,
    )
    if re.search(r"\b[A-Za-z_]\w*\s*\.\s*[A-Za-z_]\w*", hierarchy_code):
        # Named port connections are ``.port(...)`` and do not have an identifier
        # before the dot.  This catches hierarchical reads such as ``dut.state``.
        return "self-test accesses DUT or simulator internals hierarchically"
    return None


def _build_relation_suite(task, contract, run_dir, checks, inventory, histories, bindings, coverage_scenarios):
    """One common adapter for every built-in check and extracted relationship."""
    from fpga_agent.oracle_authority import check_authority
    from fpga_agent.relation_checks import write_bundle
    from fpga_agent.test_scenarios import render_scenarios, validate_scenarios
    from fpga_agent.behavior_coverage import comparison_scope, coverage_summary, CHECK_CAPABILITIES
    components = []
    current_expressions=[relation for _,relation,_,_ in histories if relation.kind=='combinational']
    definitions={}
    for relation in current_expressions:
        for output,expression in relation.parameters['expressions'].items():
            definitions.setdefault(output,set()).add(re.sub(r'\s+','',expression))
    ambiguous_outputs={output for output,values in definitions.items() if len(values)>1}
    by_name = {item['check']: item for item in inventory}
    for source, name in checks:
        item = by_name.setdefault(name, dict(check=name))
        authority = check_authority(item)
        sidecars, output_authority = {}, {}
        if name == 'signed_addition_boundaries':
            from fpga_agent.public_arithmetic import signed_addition_scenarios, addition_result_evidence
            history = signed_addition_scenarios(contract, task.prompt)
            if history is not None and not validate_scenarios(history, contract, task.prompt):
                source = render_scenarios(history, contract)
                sidecars['scenarios.json'] = history
                evidence = addition_result_evidence(contract, task.prompt)
                output_authority = {p.name: p.name in evidence for p in contract.ports if p.direction=='output'}
                item['output_obligations'] = evidence
                # Reuse the SAME boundary inputs and the proven sum. Replace
                # only unconfirmed default expectations with current reading
                # expressions; they remain advisory until point adjudication.
                for relation in current_expressions:
                    from fpga_agent.expression_relations import compile_expressions, expected_values
                    expressions=relation.parameters['expressions']
                    compiled=compile_expressions(expressions,contract)
                    rebound=[]
                    for trace in history['traces']:
                        for step in trace['steps']:
                            values=expected_values(expressions,step['inputs'],compiled)
                            for output in set(values)&set(step['expect']):
                                if not output_authority.get(output,False) and output not in ambiguous_outputs:
                                    step['expect'][output]=values[output]
                                    if output not in rebound: rebound.append(output)
                    for output in rebound:
                        item['output_obligations'][output]=dict(source='model_reading_unconfirmed',
                            expression=expressions[output],quotes=list(relation.quotes),repair_eligible=False)
                source=render_scenarios(history,contract)
                sidecars['scenarios.json']=history
        if name == 'complete_public_karnaugh_map':
            from fpga_agent.public_temporal import matrix_scenarios
            matrix = {}
            parsed = explicit_binary_matrix(contract, task.prompt, evidence=matrix, bindings=bindings)
            authority['repair_eligible'] = bool(matrix.get('public_indices_verified') or matrix.get('status') == 'parsed')
            matrix['execution_status']='composed_with_independent_assertion_authority'
            sidecars['public_matrix.json'] = matrix
            (run_dir/'public_matrix.json').write_text(json.dumps(matrix, indent=2), encoding='utf-8')
            if parsed is not None:
                history = matrix_scenarios(parsed, task.prompt)
                if not validate_scenarios(history, contract, task.prompt):
                    source = render_scenarios(history, contract)
                    sidecars['scenarios.json'] = history
        if name == 'explicit_external_state_logic':
            state_logic=extract_state_logic(contract,task.prompt)
            if state_logic is not None:
                (run_dir/'public_state_logic.json').write_text(json.dumps(state_logic.to_dict(),indent=2),encoding='utf-8')
        if name == 'literal_combinational_waveform':
            observations=explicit_combinational_observations(contract,task.prompt)
            if observations:
                inputs,_,points=observations
                data=dict(source='literal_public_waveform',whole_spec_coverage='not_proven',
                    points=[dict(inputs=dict(zip((p.name for p in inputs),stimulus)),
                        known_output_bits=[dict(port=n,bit=b,value=v) for (n,b),v in sorted(expected.items())])
                        for stimulus,expected in sorted(points.items())])
                (run_dir/'public_observations.json').write_text(json.dumps(data,indent=2),encoding='utf-8')
        component = dict(name=name, source=source, repair_eligible=authority['repair_eligible'], sidecars=sidecars,
                         evidence=dict(authority, scope=item.get('scope'), output_obligations=item.get('output_obligations', {})))
        if output_authority:
            component['output_authority'] = output_authority
        components.append(component)
    for history, relation, execution_contract, sidecars in histories:
        name = relation.kind+'_public_history'
        components.append(dict(name=name, source=render_scenarios(history, execution_contract),
            repair_eligible=relation.source=='literal_public_relation',
            sidecars=dict(sidecars, **{'scenarios.json':history}),
            evidence=dict(source=relation.source, quotes=list(relation.quotes), relation=relation.to_dict(),
                          authority_scope='individual_observations', whole_spec_coverage='not_proven')))
        if relation.kind=='combinational':
            from fpga_agent.expression_relations import literal_expression_authority
            components[-1]['output_authority']=literal_expression_authority(relation, contract, task.prompt)
    if not components:
        return None
    try:
        path, packet = write_bundle(run_dir, task, contract, components)
    except (ValueError, ImportError, RuntimeError) as error:
        result=SelfTestGenerationResult(False, 'relation driver unavailable: '+str(error), None,
            source='public_relation_suite', retryable=False)
        (run_dir/'result.json').write_text(json.dumps(result.to_dict(), indent=2), encoding='utf-8')
        return result
    selected = [component['name'] for component in packet['components']]
    for component in components:
        item = by_name.setdefault(component['name'], dict(check=component['name']))
        item.update(status='applicable' if component['name'] in selected else 'unsupported', scope=comparison_scope(component['source'], contract),
                    capabilities=CHECK_CAPABILITIES.get(component['name'], []), authority_scope='individual_assertions')
        bound=next((c for c in packet['components'] if c['name']==component['name']),None)
        item['assertion_binding'] = 'source_bound' if bound and bound['assertions'] else 'unsupported_or_unobserved'
    inventory = list(by_name.values())
    (run_dir/'coverage_inventory.json').write_text(json.dumps(dict(schema_version=2, checks=inventory,
        selected_checks=selected, requested_scenarios=coverage_scenarios or [],
        output_coverage=coverage_summary(contract, inventory, selected), requirement_coverage='not_proven',
        model_generation_enabled=False, candidate_supplied=False, private_assets_supplied=False,
        execution_policy='one_simulation_independent_assertion_authority'), indent=2), encoding='utf-8')
    trusted = any(a['repair_eligible'] for component in packet['components'] for a in component['assertions'])
    source_kind='public_relation_suite'
    if len(packet['components'])==1:
        origin=packet['components'][0]['evidence'].get('source')
        source_kind=('reading_relation_history' if origin=='model_reading_unconfirmed' else
                     'literal_relation_history' if origin and origin!='literal_public_relation' else 'deterministic_public_contract')
    result = SelfTestGenerationResult(True, selected[0] if len(selected)==1 else 'composed_public_contracts', str(path.resolve()),
        source=source_kind, confidence='per_assertion_authority', repair_eligible=trusted, retryable=False)
    (run_dir/'result.json').write_text(json.dumps(result.to_dict(), indent=2), encoding='utf-8')
    return result


def generate_public_self_test(
    *,
    task: PublicRTLTask,
    client: OpenAICompatibleClient,
    model: str,
    run_dir: Path,
    max_tokens: int,
    timeout_seconds: float,
    seed: int | None,
    previous_source: str | None = None,
    recovery_feedback: str | None = None,
    coverage_scenarios: list[dict] | None = None,
    scenario_mode: bool = False,
    allow_model_generation: bool = False,
    reading_relation_rows: list[dict] | None = None,
    syntax_checker=None,
) -> SelfTestGenerationResult:
    """Generate a testbench from public text only; candidate RTL is not an input."""

    run_dir.mkdir(parents=True, exist_ok=True)
    boundary_review = public_boundary_review(task.prompt)
    (run_dir / "public_boundary_review.json").write_text(
        json.dumps(boundary_review, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    from fpga_agent.public_relations import resolve_relations
    from fpga_agent.public_temporal import temporal_scenarios
    from fpga_agent.test_scenarios import validate_scenarios
    contract=extract_design_contract(task.prompt,design_top=task.design_top)
    bindings,temporal,resolution=resolve_relations(reading_relation_rows,task.prompt,contract)
    (run_dir/'public_behavior_resolution.json').write_text(json.dumps(resolution,ensure_ascii=False,indent=2),encoding='utf-8')
    checks, inventory = _deterministic_public_tests(task,bindings=bindings)
    histories = []
    for row in resolution.get('selected_combinational', []):
        from fpga_agent.public_relations import validate_relation
        from fpga_agent.expression_relations import expression_scenarios
        relation=validate_relation(row, task.prompt, contract)
        history=expression_scenarios(relation, contract)
        if not validate_scenarios(history, contract, task.prompt):
            histories.append((history, relation, contract, {}))
    # Retired original-sentence builders are not fallback oracles. Their
    # replacements use the existing advisory relation execution/review policy.
    vector_row=resolution.get('selected_vector')
    vector_history=None
    if vector_row:
        from fpga_agent.public_relations import validate_relation
        from fpga_agent.vector_relations import vector_scenarios, vector_contract
        vector_relation=validate_relation(vector_row,task.prompt,contract)
        vector_execution_contract=vector_contract(vector_relation.signals,vector_relation.parameters,contract)
        vector_history=vector_scenarios(vector_relation,contract)
        errors=validate_scenarios(vector_history,vector_execution_contract,task.prompt)
        inventory.append(dict(check=vector_relation.kind+'_public_history',
            status='unsupported' if errors else 'advisory',reason=errors,
            semantic_authority='model_reading_unconfirmed'))
        if errors:vector_history=None
        else: histories.append((vector_history, vector_relation, vector_execution_contract,
            {'vector_relation.json':dict(prompt_sha256=resolution['prompt_sha256'],relation=vector_row)}))
    state_row=resolution.get('selected_state_machine')
    state_history=None
    machine=None
    if state_row:
        from fpga_agent.state_relations import compile_state_machine, state_machine_scenarios
        try:
            machine=compile_state_machine(state_row['signals'],state_row['parameters'],contract)
        except (ValueError,TypeError,KeyError,IndexError,RuntimeError) as error:
            # 关系编译失败只降级为“无状态机自测”，绝不能让整题 0 字节退出
            resolution['state_relation_error']=f'{type(error).__name__}: {error}'[:400]
            state_row=None
    if state_row and machine is not None:
        literal_state=extract_state_logic(contract,task.prompt)
        if literal_state is not None:
            from fpga_agent.state_relations import compare_literal_state_logic
            resolution['state_relation_comparison']=compare_literal_state_logic(machine,literal_state,contract)
            (run_dir/'public_behavior_resolution.json').write_text(json.dumps(resolution,indent=2),encoding='utf-8')
        state_history=state_machine_scenarios(machine,contract,state_row['quotes'])
        errors=validate_scenarios(state_history,contract,task.prompt)
        inventory.append({'check':'state_machine_public_history','status':'unsupported' if errors else 'advisory',
                          'reason':errors,'semantic_authority':'model_reading_unconfirmed',
                          'missing_state_input_cases':len(machine.missing)})
        (run_dir/'public_state_relation.json').write_text(json.dumps(dict(state_row,
            structural_validation='passed_not_semantic_proof',missing_cases=machine.missing),indent=2),encoding='utf-8')
        if errors:state_history=None
        else:
            from fpga_agent.public_relations import validate_relation
            histories.append((state_history, validate_relation(state_row, task.prompt, contract), contract, {}))
    relation_history=None
    if temporal:
        relation_history=temporal_scenarios(temporal,contract)
        errors=validate_scenarios(relation_history,contract,task.prompt)
        inventory.append({'check':temporal.kind+'_public_history',
                          'status':'unsupported' if errors else 'applicable',
                          'reason':errors,'semantic_authority':temporal.source})
        if errors:relation_history=None
        else: histories.append((relation_history, temporal, contract, {}))
    result = _build_relation_suite(task, contract, run_dir, checks, inventory, histories, bindings, coverage_scenarios)
    if result is not None:
        return result

    if not allow_model_generation:
        result=SelfTestGenerationResult(False,
            'no applicable deterministic public test; model-generated self-tests disabled',
            None,source='deterministic_only',retryable=False)
        (run_dir/'result.json').write_text(json.dumps(dict(result.to_dict(),
            model_called=False,rtl_repair_authorized=False),indent=2),encoding='utf-8')
        return result

    if scenario_mode:
        contract=extract_design_contract(task.prompt,design_top=task.design_top)
        supported,reason=scenario_support(contract)
        (run_dir/'scenario_support.json').write_text(json.dumps({'supported':supported,'reason':reason}),encoding='utf-8')
        if supported:
            data=generate_scenarios(task=task,contract=contract,client=client,model=model,run_dir=run_dir,
                max_tokens=max_tokens,timeout_seconds=timeout_seconds,seed=seed,syntax_checker=syntax_checker,
                recovery_feedback=recovery_feedback,coverage_scenarios=coverage_scenarios)
            result=SelfTestGenerationResult(**{k:v for k,v in data.items() if k in SelfTestGenerationResult.__dataclass_fields__})
            (run_dir/'result.json').write_text(json.dumps({**result.to_dict(),'scenario_metadata':data},indent=2),encoding='utf-8')
            record('public_scenario_validation',accepted=result.accepted,reason=result.reason,
                   elapsed_seconds=result.elapsed_seconds,repair_eligible=False,driver_source='framework')
            return result
        # A different model-written driver cannot establish an unsupported
        # public interface or clock contract. Do not silently fall through to
        # the legacy SV-generator/oracle-review loop in scenario mode.
        result=SelfTestGenerationResult(False,'public scenario representation unsupported: '+reason,
            None,source='model_public_scenarios',retryable=False)
        (run_dir/'result.json').write_text(json.dumps(dict(result.to_dict(),
            model_called=False,legacy_fallback_used=False),indent=2),encoding='utf-8')
        return result

    request = {
        "system": SELF_TEST_SYSTEM_PROMPT,
        "public_task": task.to_dict(),
        "candidate_supplied": False,
        "private_assets_supplied": False,
        "boundary_review": boundary_review,
        "coverage_scenarios": coverage_scenarios or [],
    }
    (run_dir / "request.json").write_text(
        json.dumps(request, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    native_r1 = reasoning_request_policy(model, None)["mode"] == "native_r1_reasoning"
    endpoint = getattr(client, "endpoint", None)
    qwen_thinking = bool(endpoint and "qwen3" in model.lower() and not native_r1
                         and urllib.parse.urlparse(endpoint).port != 11434)
    started = time.monotonic()
    budget = max(0.0, timeout_seconds)
    attempts: list[dict] = []
    response = None
    rejection = "self-test generation deadline exhausted"
    source = ""
    retained_source = previous_source
    retained_reason = recovery_feedback or ""
    coverage = (
        "\n\nPUBLIC BOUNDARY COVERAGE: Check specified reset timing, including between-clock "
        "assertion for an asynchronous reset. For each public state, distinguish no event, "
        "each event alone, and simultaneous events; do not replace input-specific effects "
        "with a generic toggle. Drive inputs away from the sampling edge and check after "
        "settling. Exercise all combinations of small control input sets when practical. "
        "Never invent behavior for a public ambiguity. Keep reasoning concise and finish "
        "the complete testbench within the output budget."
    )
    if coverage_scenarios:
        coverage += ('\nADDITIONAL SCENARIO COVERAGE CUES (not expected values or DUT states):\n'
            + json.dumps(coverage_scenarios, ensure_ascii=False)
            + '\nIndependently derive expected behavior from PUBLIC text. Context labels are '
              'abstract narrative states, not DUT internals; establish them by public stimulus. '
              'Do not read internal state or copy a planning oracle. If context cannot be '
              'established or justified, report the coverage limit instead of inventing assertions.')
    for attempt_index in range(2):
        remaining = budget - (time.monotonic() - started)
        if remaining < 15 or (attempt_index == 0 and remaining < 30):
            if not attempts:
                rejection = "self-test generation deadline insufficient for a useful generation and review"
            break
        prompt = task.prompt + "\n\n" + format_public_boundary_review(boundary_review) + coverage
        if retained_source:
            prompt += ("\n\nPREVIOUS PUBLIC-ONLY TEST:\n" + retained_source
                       + "\n\nTEST-OWNED DIAGNOSTIC:\n" + retained_reason
                       + "\nRepair this test only when a concrete test defect is established. "
                       "Preserve unrelated checks. Reviewer protocol failures are NOT test or DUT defects.")
        if attempt_index:
            prompt += (
                "\n\nSELF-TEST OUTPUT RETRY: The previous test generation failed: " + rejection
                + ". This is not evidence of a DUT defect. Generate a fresh concise complete "
                "testbench with at most six short directed traces covering the stated "
                "boundaries; small combinational interfaces may enumerate all inputs in a loop. "
                "Treat coverage gaps by adding missing cases, not changing correct expected values. "
                "No lengthy commentary or repeated reasoning. "
                "Do not weaken checks or assume unspecified behavior."
            )
        timed_out = False
        def persist_self_test(snapshot: GenerationResponse) -> None:
            (run_dir / f"attempt_{attempt_index + 1:02d}_partial_content.txt").write_text(snapshot.text, encoding="utf-8")
            (run_dir / f"attempt_{attempt_index + 1:02d}_partial_reasoning.txt").write_text(snapshot.reasoning or "", encoding="utf-8")
        # An invalid/timed-out reviewer owns its protocol failure. Reuse the
        # same lexically complete test for review, rather than spending another
        # generation call that changes its oracle and loses the causal evidence.
        reuse_for_review = bool(retained_source
            and _validate_self_test(retained_source, task.design_top) is None
            and retained_reason.startswith(("self-test oracle review invalid:",
                "self-test oracle review contradictory", "self-test oracle review rejection lacks",
                "self-test oracle review unavailable:", "self-test oracle review incomplete",
                "self-test oracle review deadline")))
        try:
            response = (GenerationResponse(text=retained_source, model=model,
                elapsed_seconds=0, finish_reason="stop") if reuse_for_review else client.generate(
                model=model,
                messages=[
                    {"role": "system", "content": SELF_TEST_SYSTEM_PROMPT + RELATION_SANITY},
                    {"role": "user", "content": prompt},
                ],
                temperature=0.6 if native_r1 or qwen_thinking else 0.0,
                top_p=0.95 if native_r1 or qwen_thinking else 0.01,
                max_tokens=max_tokens,
                seed=None if seed is None else seed + 104729 + attempt_index,
                # Independent expected-value derivation needs reasoning too.
                # Qwen has a binary switch, not a graded effort setting.
                reasoning_effort="low" if qwen_thinking and attempt_index == 0 else "none",
                timeout_seconds=min(remaining, budget / 2) if attempt_index == 0 else remaining,
                stream=True,
                stream_callback=persist_self_test,
            ))
        except GenerationTimeoutError as error:
            response = error.partial_response
            timed_out = True
        (run_dir / f"attempt_{attempt_index + 1:02d}_content.txt").write_text(response.text, encoding="utf-8")
        (run_dir / f"attempt_{attempt_index + 1:02d}_reasoning.txt").write_text(response.reasoning or "", encoding="utf-8")
        (run_dir / "response_raw.txt").write_text(response.text, encoding="utf-8")
        source = extract_rtl(response.text)
        rejection = _validate_self_test(source, task.design_top)
        if rejection is None and not timed_out and response.finish_reason not in ("length", "timeout"):
            (run_dir / "review_candidate.sv").write_text(source, encoding="utf-8")
        if timed_out or response.finish_reason in ("length", "timeout"):
            rejection = "self-test output truncated or timed out"
        syntax_result=None
        if rejection is None and syntax_checker is not None:
            remaining=budget-(time.monotonic()-started)
            if remaining<5:
                rejection='self-test syntax-check budget exhausted'
            else:
                syntax_result=syntax_checker(source,run_dir/f'syntax_{attempt_index+1}',min(10.0,remaining))
                if syntax_result.get('status')!='passed':
                    rejection='self-test compiler diagnosis: '+json.dumps(syntax_result.get('diagnostics',[]))
        oracle_review = None
        if rejection is None:
            # Syntax acceptance is not an oracle correctness check. Review the
            # public-only test separately; never supply candidate RTL or scorer
            # feedback, and never promote this judgement to authoritative.
            remaining = budget - (time.monotonic() - started)
            if remaining < 15:
                rejection = "self-test oracle review deadline exhausted"
            else:
                try:
                    reviewed = client.generate(
                        model=model,
                        messages=[
                            {"role": "system", "content": (
                                "Review a SystemVerilog testbench against ONLY its public specification. "
                                "Check expected values through each full state/input trace, output encoding "
                                "and widths, initialized clock ONLY if a clock is specified, reset polarity ONLY "
                                "if reset is specified, drive/check races and settled "
                                "sampling. A syntactically valid test can have a wrong oracle. "
                                "Reject with a concrete trace or code defect, not stylistic concerns. "
                                "A combinational design needs neither clock nor reset. Never invent either. "
                                "An expected value you describe as correct is not a reason to reject. "
                                "An independent reference state updated from PUBLIC inputs is correct methodology; "
                                "it must NOT read DUT internal state. Do not reject merely for using a reference counter. "
                                "For a timing rejection identify the actual drive edge, sampling edge and check time; "
                                "a check between edges after NBA settling is valid. For a reference-model defect "
                                "give the input sequence and the incorrect expected value, not speculation about DUT state. "
                                + ORACLE_VERDICT_SCHEMA )},
                            {"role": "user", "content": "PUBLIC SPECIFICATION:\n" + task.prompt
                             + "\n\n" + format_public_boundary_review(boundary_review)
                             + "\n\nPUBLIC-ONLY SELF-TEST TO REVIEW:\n" + source},
                        ],
                        temperature=0.0, top_p=0.01, max_tokens=min(max_tokens, 2048),
                        # A second complete public-only verdict must not repeat
                        # the same open-ended thinking timeout. All validity and
                        # concrete-counterexample requirements remain unchanged.
                        reasoning_effort="none", response_format={"type": "json_object"},
                        seed=None if seed is None else seed + 15485863 + attempt_index,
                        timeout_seconds=min(remaining, 60.0), stream=True,
                    )
                    oracle_review = {"raw_response": reviewed.text,
                                     "raw_reasoning": reviewed.reasoning,
                                     "finish_reason": reviewed.finish_reason,
                                     "request_policy": reviewed.request_policy}
                    verdict = json.loads(reviewed.text)
                    issues = verdict.get("issues")
                    grounding_error = (_oracle_review_grounding_error(task.prompt, issues, source)
                                       if isinstance(issues, list) and all(isinstance(i, str) for i in issues)
                                       else None)
                    validation_error = _validate_oracle_verdict(verdict, task.prompt, source)
                    if validation_error and validation_error.startswith((
                        "self-test oracle review invalid:",
                        "self-test oracle review contradictory",
                        "self-test oracle review rejection lacks",
                    )):
                        grounding_error = grounding_error or validation_error
                    if grounding_error:
                        # Re-review the SAME test. Do not weaken its assertions,
                        # modify the DUT, or convert an invalid review into a pass.
                        oracle_review["invalid_grounding"] = grounding_error
                        remaining = budget - (time.monotonic() - started)
                        if remaining < 15:
                            raise ValueError("Ungrounded oracle review; no time to re-review")
                        corrected = client.generate(
                            model=model,
                            messages=[
                                {"role": "system", "content": "Review only the public specification and test below. "
                                 "A previous review was invalid: " + grounding_error
                                 + " Re-derive a verdict independently. Require an actual incorrect expected value "
                                 "with input sequence, or a concrete test code/timing defect. "
                                 "Do not invent ports or require clock/reset for combinational logic. "
                                 + ORACLE_VERDICT_SCHEMA},
                                {"role": "user", "content": "PUBLIC SPECIFICATION:\n" + task.prompt
                                 + "\n\n" + format_public_boundary_review(boundary_review)
                                 + "\n\nPUBLIC-ONLY SELF-TEST TO REVIEW:\n" + source},
                            ],
                            temperature=0.0, top_p=0.01, max_tokens=min(max_tokens, 2048),
                            reasoning_effort="none", response_format={"type": "json_object"},
                            seed=None if seed is None else seed + 32452843 + attempt_index,
                            timeout_seconds=min(remaining, 60.0), stream=True,
                        )
                        oracle_review["grounding_retry"] = {"raw_response": corrected.text,
                                                           "finish_reason": corrected.finish_reason}
                        reviewed = corrected
                        verdict = json.loads(reviewed.text)
                        issues = verdict.get("issues")
                        if isinstance(issues, list) and all(isinstance(i, str) for i in issues):
                            if _oracle_review_grounding_error(task.prompt, issues, source):
                                raise ValueError("Oracle re-review still invents public obligations")
                    if reviewed.finish_reason in ("length", "timeout"):
                        rejection = "self-test oracle review incomplete or invalid"
                    else:
                        rejection = _validate_oracle_verdict(verdict, task.prompt, source)
                except (GenerationTimeoutError, ValueError, TypeError, AttributeError) as error:
                    rejection = "self-test oracle review unavailable: " + type(error).__name__
        attempts.append({
            "attempt": attempt_index + 1, "accepted": rejection is None,
            "reason": rejection, "finish_reason": response.finish_reason,
            "elapsed_seconds": response.elapsed_seconds, "usage": response.usage,
            "request_policy": response.request_policy,
            "oracle_review": oracle_review,
            "reused_test_for_review": reuse_for_review,
            "syntax_check": syntax_result,
        })
        record("public_self_test_validation", attempt=attempt_index + 1,
               accepted=rejection is None, reason=rejection,
               finish_reason=response.finish_reason, oracle_review_performed=oracle_review is not None,
               content_characters=len(response.text), reasoning_characters=len(response.reasoning or ""))
        if rejection is None:
            break
        retained_source, retained_reason = source, rejection
    if response is None:
        result = SelfTestGenerationResult(
            accepted=False, reason=rejection or "no self-test", testbench_file=None,
            attempts=tuple(attempts),
        )
    elif rejection:
        result = SelfTestGenerationResult(
            accepted=False,
            reason=rejection,
            testbench_file=None,
            model=response.model,
            elapsed_seconds=round(time.monotonic() - started, 3),
            finish_reason=response.finish_reason,
            usage=response.usage,
            source="llm_public_prompt",
            confidence="advisory",
            repair_eligible=False,
            attempts=tuple(attempts),
        )
    else:
        path = run_dir / "self_test.sv"
        path.write_text(source, encoding="utf-8")
        result = SelfTestGenerationResult(
            accepted=True,
            reason="accepted public-only self-test",
            testbench_file=str(path.resolve()),
            model=response.model,
            elapsed_seconds=round(time.monotonic() - started, 3),
            finish_reason=response.finish_reason,
            usage=response.usage,
            source="llm_public_prompt",
            confidence="advisory",
            repair_eligible=False,
            attempts=tuple(attempts),
        )
    (run_dir / "result.json").write_text(
        json.dumps(result.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return result
