"""Public-only realization and diagnosis repair; no benchmark-specific answers."""
import json
import os
import re
import tempfile
import unittest
from pathlib import Path

from fpga_agent.design_contract import extract_design_contract
from fpga_agent.public_binary_matrix import canonical_matrix_rtl
from fpga_agent.public_temporal import canonical_window_rtl
from fpga_agent.public_storage_tests import canonical_sticky_rtl
from fpga_agent.rtl_frontend import relocate_late_declarations
from fpga_agent.deterministic_repair import apply_deterministic_repairs
from fpga_agent.verilog_eval import PublicRTLTask


def matrix_prompt(vector='bits', result='answer', ordinal=False):
    hi, lo = (2, 1) if ordinal else (1, 0)
    return (f'Implement TopModule.\n - input {vector} (2 bits)\n - output {result}\n'
            "Implement the function in this Karnaugh map. d is don't-care.\n"
            f'        {vector}[{hi}]\n{vector}[{lo}]  0  1\n'
            '0 | 0 | 1 |\n1 | 1 | d |\n')


def window_prompt(length=3, count=2, names=('rst', 'kick', 'sample', 'pulse')):
    reset, start, sample, output = names
    return (f'Implement TopModule.\n - input clk\n - input {reset}\n - input {start}\n'
            f' - input {sample}\n - output {output}\nThe module should begin in reset state WAIT. '
            f'It moves to state RUN when {start} = 1. '
            f'It examines the value of the input {sample} in the next {length} clock cycles. '
            f'If {sample} = 1 in exactly {count} of these clock cycles, assert {output} in the following clock cycle, otherwise zero. '
            f'It continues checking the next groups. The {start} input is used only in state WAIT. '
            'The reset input is active high synchronous. All sequential logic uses the positive edge of the clock.')


class LiteralImplementationRepair(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def test_matrix_realization_respects_coordinates_and_care_mask(self):
        for names in [('bits', 'answer'), ('address', 'found')]:
            prompt = matrix_prompt(*names)
            source = canonical_matrix_rtl(extract_design_contract(prompt), prompt)
            self.assertIsNotNone(source)
            self.assertEqual(re.findall(r"2'd(\d+):", source), ['1', '2'])
            self.assertNotIn("2'd3:", source)
        ordinal = matrix_prompt(ordinal=True)
        self.assertIsNone(canonical_matrix_rtl(extract_design_contract(ordinal), ordinal))
        broken = matrix_prompt().replace('1 | 1 | d |', '1 | 1 | ? |')
        self.assertIsNone(canonical_matrix_rtl(extract_design_contract(broken), broken))

    def test_waveform_lookup_requires_every_input_and_output_bit(self):
        prompt = ('Implement TopModule.\n - input left\n - input right\n - output parity\n'
                  'Implement combinational logic.\ntime left right parity\n'
                  '0ns 0 0 0\n1ns 0 1 1\n2ns 1 0 1\n3ns 1 1 0\n')
        source = canonical_matrix_rtl(extract_design_contract(prompt), prompt)
        self.assertIsNotNone(source)
        self.assertEqual(re.findall(r"2'd(\d+):", source), ['1', '2'])
        for unclear in [prompt.replace('3ns 1 1 0\n', ''), prompt.replace('2ns 1 0 1', '2ns 1 0 x')]:
            self.assertIsNone(canonical_matrix_rtl(extract_design_contract(unclear), unclear))

    def test_structural_move_is_scope_bound_and_handles_utf8_positions(self):
        bad = ('module TopModule(input c,output reg x); // \u4e2d\u6587\n'
               'always @(posedge c) begin x<=0; integer index; '
               'for(index=0;index<3;index=index+1) x<=1; end endmodule')
        fixed = relocate_late_declarations(bad)
        self.assertIsNotNone(fixed)
        self.assertIn('// \u4e2d\u6587', fixed)
        self.assertLess(fixed.index('integer index;'), fixed.index('x<=0;'))
        self.assertIsNone(relocate_late_declarations(bad.replace('integer index;', 'integer index=2;')))
        self.assertIsNone(relocate_late_declarations(bad.replace('x<=0;', 'x<=index;')))
        self.assertIsNone(relocate_late_declarations('`define N 3\n'+bad))
        result = apply_deterministic_repairs(bad, failure=dict(category='compile_error', diagnostics=['syntax error']),
            static_issues=[dict(message='pyslang DeclarationsAtStart')])
        self.assertTrue(result.changed)
        self.assertFalse(result.public_rebuild)

    def test_public_realization_needs_execution_authority_and_literal_semantics(self):
        prompt = window_prompt(5, 3, ('reset', 'trigger', 'data', 'match'))
        contract = extract_design_contract(prompt)
        source = canonical_window_rtl(contract, prompt)
        self.assertIsNotNone(source)
        self.assertIn('public_phase == 4', source)
        self.assertIn("match <= 1'b0;", source)
        bad = 'module TopModule; endmodule'
        for category, allowed in [('verification_unavailable', True), ('functional_mismatch', False)]:
            result = apply_deterministic_repairs(bad, failure=dict(category=category, rtl_repair_allowed=allowed),
                static_issues=[], public_prompt=prompt)
            self.assertFalse(result.public_rebuild)
        result = apply_deterministic_repairs(bad, failure=dict(category='functional_mismatch', rtl_repair_allowed=True),
            static_issues=[], public_prompt=prompt)
        self.assertTrue(result.public_rebuild)
        unclear = prompt.replace('otherwise zero', 'otherwise unspecified')
        self.assertIsNone(canonical_window_rtl(extract_design_contract(unclear), unclear))

    def actual_controller(self, prompt, bad, directory, tb=None):
        from fpga_agent.config import resolve_vivado_tools
        from fpga_agent.controller import run_controller, ControllerConfig
        from fpga_agent.knowledge import VivadoKnowledgeBase
        from fpga_agent.self_test import generate_public_self_test
        directory.mkdir()
        task = PublicRTLTask('unseen', prompt)
        if tb is None:
            from types import SimpleNamespace
            test = generate_public_self_test(task=task, client=SimpleNamespace(generate=lambda **kw: self.fail('No model test call')),
                model='local', run_dir=directory/'test', max_tokens=2048, timeout_seconds=0, seed=0,
                allow_model_generation=False)
            self.assertTrue(test.accepted, test.to_dict())
            tb = Path(test.testbench_file)
        else:
            path = directory/'self_test.sv'; path.write_text(tb); tb = path
        initial = directory/'initial.sv'; initial.write_text(bad)
        result = run_controller(task=task, initial_candidate_file=initial, run_dir=directory/'controller',
            tools=resolve_vivado_tools(), config=ControllerConfig(max_rounds=2, total_timeout_seconds=120),
            knowledge_base=VivadoKnowledgeBase([]), repair_provider=None, self_testbench_file=tb,
            self_test_repair_eligible=True, require_behavioral_verification=True)
        self.assertEqual(result['best_round'], 1, result)
        self.assertTrue(result['passed'], result)
        self.assertEqual(result['attempts'][0]['next_action'], 'deterministic_repair')
        return result

    @unittest.skipUnless(os.environ.get('FPGA_AGENT_REAL_VIVADO') == '1', 'actual AMD opt-in')
    def test_actual_matrix_failure_repaired_without_model(self):
        for vector, result in [('bits', 'answer'), ('request', 'response')]:
            prompt = matrix_prompt(vector, result)
            bad = f'module TopModule(input [1:0] {vector},output {result}); assign {result}=0; endmodule'
            self.actual_controller(prompt, bad, self.root/vector)

    @unittest.skipUnless(os.environ.get('FPGA_AGENT_REAL_VIVADO') == '1', 'actual AMD opt-in')
    def test_actual_window_pulse_repair_and_independent_exhaustive_inputs(self):
        for length, count in [(2, 1), (3, 2), (5, 3)]:
            names = ('reset', 'launch', 'bit_in', 'result')
            prompt = window_prompt(length, count, names)
            bad = canonical_window_rtl(extract_design_contract(prompt), prompt)
            self.assertIsNotNone(bad)
            bad = bad.replace("\n      result <= 1'b0;", '\n      result <= result;')
            # Independent finite enumeration: every N-bit window, then a second
            # opposite window. Check pulse clearing and start ignored after entry.
            lines = ['module fpga_agent_selftest;', 'reg clk=0,reset,launch,bit_in; wire result;',
                     'TopModule dut(clk,reset,launch,bit_in,result); always #5 clk=~clk;',
                     'task tick(input r,input s,input w,input expected); begin',
                     '@(negedge clk); reset=r; launch=s; bit_in=w; @(posedge clk); #1;',
                     'if(result!==expected) begin $display("SELFTEST_FAIL pulse expected=%b actual=%b",expected,result); $finish; end',
                     'end endtask', 'initial begin reset=1;launch=0;bit_in=0;']
            for pattern in range(1 << length):
                lines += ['tick(1,0,0,0);', 'tick(0,0,0,0);', 'tick(0,1,0,0);']
                for window in (pattern, pattern ^ ((1 << length)-1)):
                    match = window.bit_count() == count
                    for bit in range(length):
                        lines.append(f'tick(0,{bit%2},{(window>>bit)&1},{int(match and bit==length-1)});')
            lines += ['$display("SELFTEST_PASS"); $finish; end endmodule']
            self.actual_controller(prompt, bad, self.root/f'window_{length}', '\n'.join(lines))

    @unittest.skipUnless(os.environ.get('FPGA_AGENT_REAL_VIVADO') == '1', 'actual AMD opt-in')
    def test_actual_complete_waveform_uses_the_same_lookup_repair(self):
        prompt = ('Implement TopModule.\n - input left\n - input right\n - output parity\n'
                  'Implement combinational logic.\ntime left right parity\n'
                  '0ns 0 0 0\n1ns 0 1 1\n2ns 1 0 1\n3ns 1 1 0\n')
        bad = 'module TopModule(input left,right,output parity); assign parity=left & right; endmodule'
        self.actual_controller(prompt, bad, self.root/'waveform')

    @unittest.skipUnless(os.environ.get('FPGA_AGENT_REAL_VIVADO') == '1', 'actual AMD opt-in')
    def test_actual_declaration_move_enters_existing_controller_without_llm(self):
        prompt = ('Implement TopModule.\n - input clk\n - input data\n - output value (4 bits)\n'
                  'Sample data into every bit on the positive edge of clk.')
        bad = ('module TopModule(input clk,data,output reg [3:0] value); always @(posedge clk) begin '
               'value<=0; integer index; for(index=0;index<4;index=index+1) value[index]<=data; end endmodule')
        tb = ('module fpga_agent_selftest; reg clk=0,data=0; wire [3:0] value; '
              'TopModule dut(clk,data,value); always #5 clk=~clk; initial begin '
              '@(posedge clk); #1; if(value!==0) begin $display("SELFTEST_FAIL"); $finish; end '
              '@(negedge clk);data=1;@(posedge clk);#1;if(value!==15) begin $display("SELFTEST_FAIL"); $finish; end '
              '$display("SELFTEST_PASS");$finish;end endmodule')
        self.actual_controller(prompt, bad, self.root/'declaration', tb)

    @unittest.skipUnless(os.environ.get('FPGA_AGENT_REAL_VIVADO') == '1', 'actual AMD opt-in')
    def test_actual_capture_reset_boundary_failure_and_repair(self):
        for width, before, after in [(3, 1, 0), (7, 0, 1)]:
            prompt = (f'Implement TopModule.\n - input clk\n - input reset\n - input data ({width} bits)\n'
                f' - output captured ({width} bits)\nExamine each bit and capture when it changes '
                f'from {before} in one clock cycle to {after} the next. The output will remain 1 until '
                'the register is reset (active high synchronous reset). All sequential logic uses the positive edge of the clock.')
            expression = 'previous & ~data' if before else '~previous & data'
            reset_value = '0' if before else "'1"
            bad = (f'module TopModule(input clk,reset,input [{width-1}:0] data,output reg [{width-1}:0] captured); '
                   f'reg [{width-1}:0] previous; always @(posedge clk) if(reset) begin captured<=0; '
                   f'previous<={reset_value}; end else begin previous<=data; captured<=captured | ({expression}); end endmodule')
            self.actual_controller(prompt, bad, self.root/f'capture_{width}')


if __name__ == '__main__':
    unittest.main()
