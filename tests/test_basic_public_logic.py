"""Finite Boolean checking with complete public behavior, not generated designs."""
import os
import re
import tempfile
import unittest
from pathlib import Path

from fpga_agent.design_contract import extract_design_contract
from fpga_agent.public_basic_logic import basic_logic_testbench
from fpga_agent.verilog_eval import PublicRTLTask


def prompt(behavior,inputs=('left','right'),output='answer'):
    return 'Implement TopModule.\n'+''.join(f' - input {p}\n' for p in inputs)+f' - output {output}\n'+behavior


class BasicPublicLogic(unittest.TestCase):
    def test_complete_scalar_gate_families_and_renamed_signals(self):
        expected={'and':[0,0,0,1],'or':[0,1,1,1],'xor':[0,1,1,0],
                  'nand':[1,1,1,0],'nor':[1,0,0,0],'xnor':[1,0,0,1]}
        for gate,values in expected.items():
            for names in [('left','right'),('payload','mask')]:
                text=prompt(f'The circuit must implement a two-input {gate.upper()} gate.',names,'flag')
                tb=basic_logic_testbench(extract_design_contract(text),text)
                self.assertIsNotNone(tb)
                self.assertEqual([int(x) for x in re.findall(r'point=\d+ output=flag expected=([01])',tb)],values)
        for name in ['NOT','buffer']:
            text=prompt(f'The design shall implement a {name} gate.',('datum',))
            self.assertIsNotNone(basic_logic_testbench(extract_design_contract(text),text))
        for behavior in ['The module should always outputs a LOW.',
                         'The module should always drive 1 (or logic high).']:
            text=prompt(behavior,())
            self.assertIsNotNone(basic_logic_testbench(extract_design_contract(text),text))

    def test_extra_or_contradictory_requirements_abstain(self):
        for behavior in ['The circuit must not implement a NOR gate.',
                         'The circuit must implement a NOR gate. Invert the result.',
                         'For example, the circuit must implement a NOR gate.',
                         'The circuit must implement a NOR gate when enabled.']:
            text=prompt(behavior)
            self.assertIsNone(basic_logic_testbench(extract_design_contract(text),text))
        for text in [prompt('The module should always drive 1 (or logic low).',()),
                     prompt('The module should implement a two-input NOT gate.',('datum',)),
                     prompt('The module should implement a NOR gate.').replace('input left','input left (8 bits)')]:
            self.assertIsNone(basic_logic_testbench(extract_design_contract(text),text))

    @unittest.skipUnless(os.environ.get('FPGA_AGENT_REAL_VIVADO')=='1','actual AMD opt-in')
    def test_actual_boolean_gate_checker_accepts_correct_rejects_wrong(self):
        from fpga_agent.config import resolve_vivado_tools
        from fpga_agent.evaluation import evaluate_public_candidate
        with tempfile.TemporaryDirectory() as temporary:
            root=Path(temporary)
            for gate,expression in [('NOR','~(left|right)'),('XNOR','~(left^right)')]:
                text=prompt(f'The module should implement a {gate} gate.')
                test=basic_logic_testbench(extract_design_contract(text),text)
                for wrong in [False,True]:
                    directory=root/(gate+str(wrong));directory.mkdir()
                    tb=directory/'self_test.sv';tb.write_text(test)
                    dut=directory/'dut.sv';dut.write_text('module TopModule(input left,right,output answer);'
                        f'assign answer={"left & right" if wrong else expression};endmodule')
                    result=evaluate_public_candidate(task=PublicRTLTask('unseen',text),candidate_file=dut,
                        run_dir=directory/'evaluation',tools=resolve_vivado_tools(),self_testbench_file=tb,
                        self_test_repair_eligible=True,defer_synthesis=True,lint_enabled=False,total_timeout=90)
                    self.assertEqual(result['passed'],not wrong,result)


if __name__=='__main__':unittest.main()
