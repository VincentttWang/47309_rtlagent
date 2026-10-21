"""Reset-started finite intervals: boundaries, terminal hold and restart."""
import json
import os
from pathlib import Path
import tempfile
import unittest

from fpga_agent.design_contract import extract_design_contract
from fpga_agent.public_storage_tests import reset_duration_contract, reset_duration_testbench
from fpga_agent.self_test import _deterministic_public_tests, _validate_self_test
from fpga_agent.verilog_eval import PublicRTLTask


def prompt(length=4, output='enable_out', low_reset=False, negative=False, asynchronous=False, low_output=False):
    polarity = 'low' if low_reset else 'high'
    timing = 'asynchronous' if asynchronous else 'synchronous'
    edge = 'negative' if negative else 'positive'
    state = 'low' if low_output else 'high'
    final = '1' if low_output else '0'
    return (f'Implement TopModule.\n - input clk\n - input reset\n - output {output}\n'
            f'On reset, {output} is {state} for {length} clock cycles, then remains {final} until the next reset. '
            f'Reset is active-{polarity} {timing}. All sequential logic uses the {edge} edge of the clock.')


class ResetDuration(unittest.TestCase):
    def test_renaming_duration_polarity_and_edge_do_not_change_applicability(self):
        for length in (1, 2, 4, 7, 64):
            for low_reset, negative, asynchronous, low_output in [
                    (False, False, False, False), (True, True, True, True)]:
                text = prompt(length, 'result_flag', low_reset, negative, asynchronous, low_output)
                contract = extract_design_contract(text)
                facts = reset_duration_contract(contract, text)
                self.assertIsNotNone(facts)
                self.assertEqual(facts['length'], length)
                self.assertEqual(facts['active_value'], 0 if low_output else 1)
                source = reset_duration_testbench(contract, text)
                self.assertIsNone(_validate_self_test(source, 'TopModule'))
                self.assertIn('terminal_released_edges=', source)
                self.assertIn('restarted_interval_edge=', source)
                self.assertIn('PUBLIC_POINTS_DONE reset_duration', source)
                self.assertNotIn('dut.state', source)

    def test_public_assertion_wording_and_number_words(self):
        text = ('Implement TopModule.\n - input clk\n - input reset\n - output shift_ena\n'
                'Whenever the FSM is reset, assert shift_ena for four cycles, then 0 forever (until reset). '
                'Reset should be active high synchronous. All sequential logic uses the positive edge of the clock.')
        facts = reset_duration_contract(extract_design_contract(text), text)
        self.assertEqual(facts['length'], 4)
        checks, _ = _deterministic_public_tests(PublicRTLTask('unseen', text))
        self.assertIn('reset_duration_public_contract', [reason for source, reason in checks])
        renamed = ('Implement TopModule.\n - input strobe\n - input clear\n - output ready\n'
            'Upon reset, ready is high for 3 cycles, then remains low indefinitely. '
            'clear is the active-high synchronous reset. '
            'All logic uses posedge strobe, the positive edge of the clock.')
        facts = reset_duration_contract(extract_design_contract(renamed), renamed)
        self.assertEqual((facts['clock'], facts['reset'], facts['output']), ('strobe', 'clear', 'ready'))

    def test_different_semantics_and_ambiguous_contracts_abstain(self):
        original = prompt()
        alternatives = [
            original.replace('On reset,', 'After reset is released,'),
            original.replace('until the next reset', 'for two cycles'),
            original.replace('then remains 0 until the next reset', 'then repeats indefinitely'),
            original.replace('for 4', 'for 0'), original.replace('for 4', 'for 65'),
            original.replace('On reset,', 'On trigger,'),
            original.replace(' - input reset', ' - input reset\n - input trigger'),
            original.replace(' - output enable_out', ' - output enable_out (2 bits)'),
            original.replace('active-high synchronous', 'active-high'),
            original + ' On reset, enable_out is high for 3 clock cycles, then remains 0 until reset.',
            original + ' On reset, enable_out is high for 100 clock cycles, then remains 0 until reset.',
        ]
        for text in alternatives:
            self.assertIsNone(reset_duration_contract(extract_design_contract(text), text), text)

    def run_actual(self, text, rtl, destination):
        from fpga_agent.config import resolve_vivado_tools
        from fpga_agent.controller import ControllerConfig, run_controller
        from fpga_agent.knowledge import VivadoKnowledgeBase
        destination.mkdir()
        tb = destination/'test.sv'
        tb.write_text(reset_duration_testbench(extract_design_contract(text), text))
        dut = destination/'candidate.sv'; dut.write_text(rtl)
        result = run_controller(task=PublicRTLTask('unseen', text), initial_candidate_file=dut,
            run_dir=destination/'controller', tools=resolve_vivado_tools(),
            config=ControllerConfig(max_rounds=1, total_timeout_seconds=90),
            knowledge_base=VivadoKnowledgeBase([]), repair_provider=None,
            self_testbench_file=tb, self_test_repair_eligible=True, require_behavioral_verification=True)
        evaluation = json.loads((destination/'controller/rounds/round_00/evaluation.json').read_text())
        self.assertEqual(evaluation['executed_public_points']['status'], 'complete',
            dict(points=evaluation['executed_public_points'], failure=evaluation.get('failure'),
                 verification=evaluation.get('verification')))
        return result

    @unittest.skipUnless(os.environ.get('FPGA_AGENT_REAL_VIVADO') == '1', 'actual AMD opt-in')
    def test_actual_good_off_by_one_periodic_and_no_restart_mutants(self):
        with tempfile.TemporaryDirectory() as directory:
            for length, low_reset, negative, asynchronous, low_output in [
                    (1, False, False, False, False), (4, False, False, False, False),
                    (3, True, True, True, True)]:
                text = prompt(length, 'result_flag', low_reset, negative, asynchronous, low_output)
                event = 'negedge clk' if negative else 'posedge clk'
                if asynchronous:
                    event += ' or negedge reset' if low_reset else ' or posedge reset'
                condition = '!reset' if low_reset else 'reset'
                active, final = int(not low_output), int(low_output)
                good = (f'module TopModule(input clk,reset,output result_flag); integer age; '
                        f'always @({event}) if({condition}) age<=0; else if(age<{length}) age<=age+1; '
                        f'assign result_flag=(age<{length})?1\'b{active}:1\'b{final}; endmodule')
                mutants = [('good', good, True),
                    ('periodic', good.replace(f'else if(age<{length}) age<=age+1;',
                        f'else if(age<{length}) age<=age+1; else age<=0;'), False),
                    ('late_boundary', good.replace(f'(age<{length})?', f'(age<={length})?'), False),
                    ('no_restart', good.replace('integer age;', 'integer age; bit used=0;').replace(
                        f'if({condition}) age<=0;', f'if({condition}) begin if(!used) begin age<=0; used<=1; end end'), False)]
                for name, rtl, expected in mutants:
                    result = self.run_actual(text, rtl, Path(directory)/f'{length}_{name}')
                    self.assertEqual(result['passed'], expected, result)
                    if not expected:
                        failure = result['attempts'][0]['failure']
                        self.assertEqual(failure['category'], 'functional_mismatch')
                        self.assertTrue(failure['rtl_repair_allowed'])


if __name__ == '__main__':
    unittest.main()
