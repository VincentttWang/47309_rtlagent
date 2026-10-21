"""Public invariants and reset-history boundaries; no task-specific answers."""
import os
import tempfile
import unittest
from pathlib import Path

from fpga_agent.design_contract import extract_design_contract
from fpga_agent.public_storage_tests import edge_output_stability_testbench
from fpga_agent.self_test import _deterministic_public_tests
from vector_relation_fixtures import capture_testbench
from fpga_agent.verilog_eval import PublicRTLTask


def delayed_edge_prompt(width=5, data='sample', output='pulse'):
    return (f'Implement TopModule.\n - input clk\n - input {data} ({width} bits)\n'
            f' - output {output} ({width} bits)\nThe module should examine each bit and detect '
            'when the input signal changes from 0 in one clock cycle to 1 the next. '
            'The output bit should be set the cycle after a 0 to 1 transition occurs.')


def capture_prompt(width=5, rising=False, negative=False):
    before,after=(0,1) if rising else (1,0)
    return (f'Implement TopModule.\n - input clk\n - input reset\n - input data ({width} bits)\n'
            f' - output captured ({width} bits)\nExamine each bit and capture when it changes '
            f'from {before} in one clock cycle to {after} the next. The output will remain 1 until '
            'the register is reset (active high synchronous reset). All sequential logic uses the '
            f'{"negative" if negative else "positive"} edge of the clock.')


class PublicVerificationBoundaries(unittest.TestCase):
    def setUp(self):
        self.temporary=tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root=Path(self.temporary.name)

    def evaluate(self,prompt,source,test,name):
        from fpga_agent.config import resolve_vivado_tools
        from fpga_agent.evaluation import evaluate_public_candidate
        directory=self.root/name;directory.mkdir()
        dut=directory/'dut.sv';dut.write_text(source)
        tb=directory/'self_test.sv';tb.write_text(test)
        return evaluate_public_candidate(task=PublicRTLTask('unseen',prompt),candidate_file=dut,
            run_dir=directory/'evaluation',tools=resolve_vivado_tools(),self_testbench_file=tb,
            self_test_repair_eligible=True,defer_synthesis=True,lint_enabled=False,total_timeout=90)

    def test_stability_has_no_assumed_active_edge_or_expected_pulse(self):
        for width,data,output in [(1,'datum','flag'),(7,'word','events')]:
            text=delayed_edge_prompt(width,data,output)
            source=edge_output_stability_testbench(extract_design_contract(text),text)
            self.assertIsNotNone(source)
            self.assertNotIn('@(posedge',source)
            self.assertNotIn('@(negedge',source)
            self.assertIn('!== snapshot',source)
            checks,_=_deterministic_public_tests(PublicRTLTask('unseen',text))
            self.assertIn('edge_output_stability_public_contract',[name for _,name in checks])
        text=delayed_edge_prompt()+' All sequential logic uses the positive edge of the clock.'
        self.assertIsNone(edge_output_stability_testbench(extract_design_contract(text),text))
        text=delayed_edge_prompt().replace('should be set the cycle after','changes immediately on')
        self.assertIsNone(edge_output_stability_testbench(extract_design_contract(text),text))

    @unittest.skipUnless(os.environ.get('FPGA_AGENT_REAL_VIVADO')=='1','actual AMD opt-in')
    def test_actual_registered_outputs_both_edges_pass_combinational_glitch_fails(self):
        text=delayed_edge_prompt();test=edge_output_stability_testbench(extract_design_contract(text),text)
        for edge in ['posedge','negedge']:
            good=(f'module TopModule(input clk,input[4:0]sample,output reg[4:0]pulse); reg[4:0]previous; '
                  f'always @({edge} clk) begin previous<=sample;pulse<=sample & ~previous;end endmodule')
            result=self.evaluate(text,good,test,edge)
            self.assertTrue(result['passed'],result)
        wrong=('module TopModule(input clk,input[4:0]sample,output wire[4:0]pulse);reg[4:0]previous;'
               'always @(posedge clk)previous<=sample;assign pulse=sample & ~previous;endmodule')
        result=self.evaluate(text,wrong,test,'glitch')
        self.assertEqual(result['failure']['category'],'functional_mismatch',result)
        self.assertTrue(result['failure'].get('rtl_repair_allowed'),result)

    @unittest.skipUnless(os.environ.get('FPGA_AGENT_REAL_VIVADO')=='1','actual AMD opt-in')
    def test_actual_capture_checks_defined_pairs_not_private_reset_history(self):
        for width,rising,negative in [(3,False,False),(7,True,True)]:
            text=capture_prompt(width,rising,negative)
            test=capture_testbench(extract_design_contract(text),text,rising=rising)
            edge='negedge' if negative else 'posedge'
            expression='~previous & data' if rising else 'previous & ~data'
            for policy in ['sample','zero','ones','frozen','wrong_direction','no_hold','no_clear']:
                reset_history={'sample':'previous<=data;','zero':"previous<='0;",
                               'ones':"previous<='1;",'frozen':''}.get(policy,'previous<=data;')
                reset_output="captured<='0;" if policy!='no_clear' else "captured<='1;"
                rhs=expression
                if policy=='wrong_direction':rhs='previous & ~data' if rising else '~previous & data'
                if policy!='no_hold':rhs='captured | ('+rhs+')'
                source=(f'module TopModule(input clk,reset,input[{width-1}:0]data,output reg[{width-1}:0]captured);'
                        f'reg[{width-1}:0]previous;always @({edge} clk) begin if(reset)begin '
                        f'{reset_output}{reset_history} end else begin previous<=data;captured<={rhs};end end endmodule')
                result=self.evaluate(text,source,test,f'{width}_{policy}')
                self.assertEqual(result['passed'],policy in ['sample','zero','ones','frozen'],(policy,result))


if __name__=='__main__':unittest.main()
