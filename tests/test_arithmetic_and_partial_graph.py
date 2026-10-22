"""Public behavior families: independent arithmetic and incomplete FSM evidence."""
import os
import json
from pathlib import Path
import tempfile
import unittest

from fpga_agent.design_contract import extract_design_contract
from fpga_agent.public_arithmetic import signed_addition_testbench, signed_addition_points
from fpga_agent.public_partial_graph import partial_graph_facts, partial_graph_testbench
from fpga_agent.self_test import _deterministic_public_tests, _validate_self_test
from fpga_agent.verilog_eval import PublicRTLTask


def adder_prompt(width=8, names=('a', 'b', 's', 'overflow')):
    a, b, s, flag = names
    return (f'Implement TopModule.\n - input {a} ({width} bits)\n - input {b} ({width} bits)\n'
            f' - output {s} ({width} bits)\n - output {flag}\n'
            f'Assume two {width}-bit 2\'s complement numbers {a} and {b}. '
            f'Add these numbers to produce {s}. Compute whether a (signed) overflow has occurred.\n')


def graph_prompt(names=('r', 'g'), states=('A', 'B', 'C', 'D')):
    r, g = names
    a, b, c, d = states
    return (f'Implement TopModule.\n - input clk\n - input resetn\n - input {r} (3 bits)\n - output {g} (3 bits)\n'
            'All sequential logic uses the positive edge of the clock.\n'
            f'Resetn is an active-low synchronous reset that resets into state {a}.\n'
            f'{a} --{r}0=0,{r}1=0,{r}2=0--> {a}\n'
            f'{a} --{r}0=1--> {b}\n'
            f'{a} --{r}0=0,{r}1=1--> {c}\n'
            # Deliberately conflicting edge and no outgoing D: never filled in.
            f'{a} --{r}0=0,{r}1=0,{r}2=0--> {d}\n'
            f'{b} ({g}0=1) --{r}0=1--> {b}\n'
            f'{b} ({g}0=1) --{r}0=0--> {a}\n'
            f'{c} ({g}1=1) --{r}1=1--> {c}\n'
            f'{c} ({g}1=1) --{r}1=0--> {a}\n')


class ArithmeticAndPartialGraph(unittest.TestCase):
    def test_arithmetic_renaming_widths_and_independent_expected_values(self):
        for width in (2, 3, 4, 8, 16, 64):
            prompt = adder_prompt(width, ('left_word', 'right_word', 'answer', 'fault'))
            contract = extract_design_contract(prompt)
            source = signed_addition_testbench(contract, prompt)
            self.assertIsNotNone(source)
            self.assertIsNone(_validate_self_test(source, 'TopModule'))
            points = list(signed_addition_points(width))
            self.assertLessEqual(len(points), 1500)
            for a, b, result, overflow in points:
                # Independent bit-sign rule, distinct from the integer-range oracle.
                sign = 1 << (width - 1)
                self.assertEqual(result, (a + b) % (1 << width))
                self.assertEqual(overflow, int(bool(~(a ^ b) & (a ^ result) & sign)))
            if width <= 4:
                self.assertEqual(len(points), 1 << (2 * width))

    def test_arithmetic_abstains_on_different_or_ambiguous_functions(self):
        original = adder_prompt()
        for prompt in (original.replace('Add', 'Subtract'),
                       original.replace("2's complement", 'unsigned').replace('(signed)', ''),
                       original + 'The result saturates on overflow.',
                       original + 'The flag is inverted.',
                       original.replace(' - output overflow', ' - output overflow\n - input carry_in'),
                       original.replace(' - output s (8 bits)', ' - output s (9 bits)')):
            self.assertIsNone(signed_addition_testbench(extract_design_contract(prompt), prompt))

    def test_native_interface_ranges_preserved(self):
        from dataclasses import replace
        contract = extract_design_contract(adder_prompt())
        contract = replace(contract, ports=tuple(replace(p, packed_range='[3:10]', signed=True)
                          if p.width == 8 else p for p in contract.ports))
        source = signed_addition_testbench(contract, adder_prompt())
        self.assertIn('logic [3:10] a;', source)
        self.assertIn("s !== 8'd", source)
        collision = adder_prompt(3, ('public_dut', 'right', 'result', 'public_check_failed'))
        source = signed_addition_testbench(extract_design_contract(collision), collision)
        self.assertIn('TopModule public_dut_(', source)
        self.assertIn('bit public_check_failed_=0;', source)

    def test_partial_graph_conflicts_are_local_and_outputs_not_invented(self):
        for names, states in [(('r', 'g'), ('A', 'B', 'C', 'D')),
                               (('request', 'grant'), ('Idle', 'Own0', 'Own1', 'Own2'))]:
            prompt = graph_prompt(names, states)
            contract = extract_design_contract(prompt)
            facts = partial_graph_facts(contract, prompt)
            self.assertIsNotNone(facts)
            self.assertEqual(len(facts['conflicts']), 1)
            self.assertNotIn((states[0], 0), facts['transitions'])
            self.assertNotIn(states[3], facts['annotations'])
            for sequence in facts['witnesses']:
                state = facts['reset_state']
                for index in sequence:
                    state = facts['transitions'][state, index]
                self.assertIn(state, facts['annotations'])
            # Leave B for A while another request is high, then request B while
            # that other input remains high: direct handoff must not be masked
            # by choosing only the first valuation that reaches B.
            self.assertIn((1, 2, 3), facts['witnesses'])
            source = partial_graph_testbench(contract, prompt)
            self.assertIsNone(_validate_self_test(source, 'TopModule'))
            self.assertIn(f'{names[1]}[0] !==', source)
            self.assertNotIn(f'{names[1]}[2] !==', source)
            self.assertNotIn('dut.state', source)

    def test_partial_graph_refuses_unknown_reset_and_unbound_or_unsupported_edges(self):
        prompt = graph_prompt()
        for unclear in [prompt.replace('active-low synchronous', 'active-low'),
                        prompt.replace('that resets into state A', ''),
                        prompt.replace('(g0=1)', '(not_a_port=1)'),
                        prompt.replace('(g0=1)', '(g0=0)', 1)]:
            self.assertIsNone(partial_graph_testbench(extract_design_contract(unclear), unclear))
        unsupported = prompt + 'B --r[0] != 1--> C\n'
        facts = partial_graph_facts(extract_design_contract(unsupported), unsupported)
        self.assertIn('B', facts['blocked_states'])
        self.assertFalse(any(s == 'B' for s, i in facts['transitions']))

    def test_partial_binding_handles_index_syntax_and_alias_ambiguity(self):
        prompt = graph_prompt().replace('r0', 'r[0]').replace('r1', 'r[1]').replace('r2', 'r[2]')
        self.assertIsNotNone(partial_graph_testbench(extract_design_contract(prompt), prompt))
        ambiguous = graph_prompt().replace(' - input r (3 bits)', ' - input r (3 bits)\n - input r0')
        self.assertIsNone(partial_graph_testbench(extract_design_contract(ambiguous), ambiguous))

    def test_pipeline_dispatch_and_partial_scope(self):
        for prompt, name in [(adder_prompt(), 'signed_addition_boundaries'),
                             (graph_prompt(), 'literal_partial_graph_histories')]:
            checks, inventory = _deterministic_public_tests(PublicRTLTask('unseen', prompt))
            self.assertIn(name, [reason for source, reason in checks])
            item = next(x for x in inventory if x['check'] == name)
            self.assertEqual(item['semantic_authority'], 'unconfirmed_public_interpretation')
            self.assertFalse(item['repair_eligible'])
            self.assertEqual(item['scope']['whole_spec_coverage'], 'not_proven')
            if name == 'literal_partial_graph_histories':
                self.assertTrue(item['conflicts'])

    def simulate(self, prompt, source, directory):
        from fpga_agent.config import resolve_vivado_tools
        from fpga_agent.controller import ControllerConfig, run_controller
        from fpga_agent.knowledge import VivadoKnowledgeBase
        from fpga_agent.self_test import _deterministic_public_testbench
        directory.mkdir()
        task = PublicRTLTask('unseen', prompt)
        tb = directory/'test.sv'
        tb.write_text(_deterministic_public_testbench(task)[0])
        candidate = directory/'candidate.sv'
        candidate.write_text(source)
        result = run_controller(task=task, initial_candidate_file=candidate, run_dir=directory/'controller',
            tools=resolve_vivado_tools(), config=ControllerConfig(max_rounds=1, total_timeout_seconds=90),
            knowledge_base=VivadoKnowledgeBase([]), repair_provider=None, self_testbench_file=tb,
            self_test_repair_eligible=True, require_behavioral_verification=True)
        evaluation = json.loads((directory/'controller/rounds/round_00/evaluation.json').read_text())
        self.assertEqual(evaluation['executed_public_points']['status'], 'complete', evaluation)
        self.assertEqual(evaluation['executed_public_points']['whole_spec_coverage'], 'not_proven')
        return result

    @unittest.skipUnless(os.environ.get('FPGA_AGENT_REAL_VIVADO') == '1', 'actual AMD opt-in')
    def test_actual_arithmetic_correct_and_carry_confusion_mutant(self):
        with tempfile.TemporaryDirectory() as tmp:
            for width in (3, 8):
                good = (f'module TopModule(input [{width-1}:0] a,b,output [{width-1}:0] s,output overflow); '
                        f'wire [{width}:0] total={{1\'b0,a}}+{{1\'b0,b}}; assign s=total; '
                        f'assign overflow=(a[{width-1}]==b[{width-1}]) && (s[{width-1}]!=a[{width-1}]); endmodule')
                bad = good.replace(f's[{width-1}]!=a[{width-1}]', f'total[{width}]!=a[{width-1}]')
                for name, rtl, expected in [('good', good, True), ('bad', bad, False)]:
                    result = self.simulate(adder_prompt(width), rtl, Path(tmp)/f'{width}_{name}')
                    self.assertEqual(result['passed'], expected, result)
                    if not expected:
                        self.assertEqual(result['attempts'][0]['failure']['category'], 'functional_mismatch')
                        self.assertTrue(result['attempts'][0]['failure']['rtl_repair_allowed'])

    @unittest.skipUnless(os.environ.get('FPGA_AGENT_REAL_VIVADO') == '1', 'actual AMD opt-in')
    def test_actual_partial_graph_detects_direct_regrant_without_guessing_missing_state(self):
        with tempfile.TemporaryDirectory() as tmp:
            good = ('module TopModule(input clk,resetn,input [2:0] r,output reg [2:0] g); '
                    'reg [1:0] state=0; always @(posedge clk) if(!resetn)state<=0; else case(state) '
                    '0:if(r[0])state<=1;else if(r[1])state<=2;else if(r[2])state<=3; '
                    '1:if(!r[0])state<=0; 2:if(!r[1])state<=0; 3:if(!r[2])state<=0; endcase '
                    'always @* case(state) 1:g=1; 2:g=2; 3:g=4; default:g=0; endcase endmodule')
            # C is held with r1=1 after the wrong direct handoff; a later A->B
            # obligation therefore becomes observable using only annotated g0.
            bad = good.replace('1:if(!r[0])state<=0;', '1:if(!r[0])state<=r[1]?2:0;')
            bidirectional = bad.replace('2:if(!r[1])state<=0;', '2:if(!r[1])state<=r[0]?1:0;')
            for name, rtl, expected in [('good', good, True), ('bad', bad, False),
                                        ('bidirectional', bidirectional, False)]:
                result = self.simulate(graph_prompt(), rtl, Path(tmp)/name)
                self.assertEqual(result['passed'], expected, result)
                if not expected:
                    self.assertEqual(result['attempts'][0]['failure']['category'], 'functional_mismatch')
                    self.assertTrue(result['attempts'][0]['failure']['rtl_repair_allowed'])


if __name__ == '__main__':
    unittest.main()
