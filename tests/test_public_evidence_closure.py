"""Pipeline failures replayed with renamed public contracts, never task answers."""
import hashlib
import json
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from fpga_agent.counterexample_review import _validate_bound, public_evidence_spans
from fpga_agent.design_contract import extract_design_contract
from fpga_agent.public_state_logic import stored_graph_facts, stored_graph_context
from vector_relation_fixtures import capture_testbench
from fpga_agent.self_test import _deterministic_public_tests
from fpga_agent.verilog_eval import PublicRTLTask
from fpga_agent.llm import GenerationResponse
from fpga_agent.repair import LLMRepairProvider, RepairModelConfig
from fpga_agent.controller import RepairRequest
from fpga_agent.verification_evidence import repair_regression_points


def graph_prompt(reset=True, names=('Dormant', 'Busy', 'Ready')):
    a, b, c = names
    text = ('Implement TopModule.\n - input clk\n - input reset\n - input request\n'
            ' - output flag\nA state machine samples on the positive edge of clk.\n')
    if reset:
        text += f'Reset is active high synchronous. The reset state is {a}.\n'
    for state, output, zero, one in [(a, 0, b, a), (b, 1, c, a), (c, 1, c, b)]:
        text += f'{state} ({output}) --0--> {zero}\n{state} ({output}) --1--> {one}\n'
    return text


def sticky_prompt(width=5, rising=False, negative=False):
    first, last = (0, 1) if rising else (1, 0)
    edge = 'negative' if negative else 'positive'
    return (f'Implement TopModule.\n - input clk\n - input reset\n - input data ({width} bits)\n'
            f' - output caught ({width} bits)\nThe module examines each bit and must capture '
            f'when it changes from {first} in one clock cycle to {last} the next. '
            'The output will remain 1 until the register is reset (active high synchronous reset). '
            f'All sequential logic is triggered on the {edge} edge of the clock.')


class PublicEvidenceClosure(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def test_evidence_ids_bind_exact_source_without_retyping_or_expected_leak(self):
        prompt = 'The prior history is shifted left.\n\nThe incoming bit enters at bit zero, because it is newest.'
        packet = dict(witness_id='bound', width=8, actual=64, test_expected=128,
                      failure_quote='observed', history=[dict(inputs={'history': 32}, phase='edge', cycles=1)])
        spans = public_evidence_spans(prompt)
        response = dict(status='determined', expected=64, evidence_ids=[x['id'] for x in spans],
                        explanation='Shift then append zero.', unresolved=[])
        result = _validate_bound(response, packet, prompt)
        self.assertEqual(result['verdict'], 'test_defect')
        self.assertEqual(result['spec_quotes'], [x['text'] for x in spans])
        for defect in ['stale', 'duplicate', 'unresolved']:
            value = dict(response)
            if defect == 'stale': value['evidence_ids'] = ['not-from-this-prompt']
            if defect == 'duplicate': value['evidence_ids'] = [spans[0]['id']] * 2
            if defect == 'unresolved': value['unresolved'] = ['No prior sample']
            self.assertIsNone(_validate_bound(value, packet, prompt))

    def test_public_graph_does_not_depend_on_private_encoding_or_reset_guess(self):
        for names in [('A', 'E', 'F'), ('Sleeping', 'Working', 'Done')]:
            prompt = graph_prompt(False, names)
            contract = extract_design_contract(prompt)
            facts = stored_graph_facts(contract, prompt)
            self.assertEqual(facts['states'][names[1]]['output'], 1)
            self.assertIsNone(facts['reset_state'])
            self.assertIn('planning is unavailable', stored_graph_context(contract, prompt))
            checks, _ = _deterministic_public_tests(PublicRTLTask('unseen', prompt))
            self.assertNotIn('literal_sequential_graph', [name for _, name in checks])
            broken = prompt + f'{names[0]} (0) --0--> {names[1]}\n'
            self.assertIsNone(stored_graph_facts(contract, broken))

    def test_graph_facts_survive_independent_generation_after_rejected_plan(self):
        import fpga_agent.agent as module
        from fpga_agent.generation import GenerationConfig
        from fpga_agent.controller import ControllerConfig
        from fpga_agent.knowledge import VivadoKnowledgeBase
        prompt = graph_prompt(False)
        rtl = 'module TopModule(input clk,reset,request,output flag); assign flag=0; endmodule'
        best = self.root/'best.sv'; best.write_text(rtl)
        calls = []
        def generate(**kw):
            calls.append(kw)
            return GenerationResponse(rtl, 'local', 0, 'stop')
        rejected = (None, None, {'status': 'semantic_card_rejected'}, 'semantic_card_invalid')
        with patch.object(module, '_build_compact_semantic_card', return_value=rejected), \
             patch.object(module, 'run_controller', return_value=dict(passed=False,
                 termination_reason='behavior_unverified', best_candidate_file=str(best))):
            module.run_agent(task=PublicRTLTask('unseen', prompt), run_dir=self.root/'agent', tools=None,
                client=SimpleNamespace(generate=generate),
                generation_config=GenerationConfig('local', read_routing='script', self_test_enabled=False),
                controller_config=ControllerConfig(total_timeout_seconds=300), knowledge_base=VivadoKnowledgeBase([]))
        self.assertTrue(calls)
        code_call = calls[-1]['messages'][1]['content']
        self.assertIn('PUBLIC STORED-STATE GRAPH FACTS', code_call)
        self.assertIn('"Busy": {"output": 1', code_call)

    def test_final_diagnostic_retry_changes_representation_and_keeps_noop_guard(self):
        bad = 'module TopModule(input a,b,output y); assign y=a ? b; endmodule'
        good = bad.replace('a ? b', 'a ? b : 0')
        calls = []
        def generate(**kw):
            calls.append(kw)
            return GenerationResponse(good, 'local', 0, 'stop')
        provider = LLMRepairProvider(client=SimpleNamespace(generate=generate),
            config=RepairModelConfig('local'), artifact_dir=self.root)
        request = RepairRequest(task=PublicRTLTask('unseen', 'Implement TopModule.'), round_index=0,
            candidate=bad, failure=dict(category='compile_error', diagnostics=['syntax error near ;']),
            static_issues=[], knowledge=[], retry_index=2, retry_reason='invalid_edit', remaining_seconds=60)
        self.assertEqual(provider.repair(request).strip(), good)
        self.assertIsNone(calls[0]['response_format'])
        self.assertLessEqual(calls[0]['timeout_seconds'], 36)
        from dataclasses import replace
        provider.client.generate = lambda **kw: GenerationResponse(bad, 'local', 0, 'stop')
        from fpga_agent.rtl_edits import InvalidRepairEdit
        with self.assertRaises(InvalidRepairEdit): provider.repair(replace(request, round_index=1))

    def test_fail_and_pass_packets_require_executed_same_suite(self):
        prompt = ('Implement TopModule.\n - input a\n - input b\n - output y\n'
                  'Implement combinational logic.\ntime a b y\n0ns 0 0 0\n1ns 1 0 1\n')
        task = PublicRTLTask('unseen', prompt)
        source = self.root/'test.sv'; source.write_text('exact executed driver')
        digest = hashlib.sha256(source.read_bytes()).hexdigest()
        evidence = dict(candidate_sha256='candidate', verification=dict(testbench_file=str(source)),
            executed_public_points=dict(status='complete', suite_sha256=digest,
                failed=[f'sim:{digest}:waveform:0'], passed=[f'sim:{digest}:waveform:1']))
        result = repair_regression_points(evidence, task)
        self.assertEqual([x['observed_status'] for x in result], ['failed', 'passed'])
        self.assertEqual(result[1]['inputs'], {'a': 1, 'b': 0})
        source.write_text('changed driver')
        self.assertEqual(repair_regression_points(evidence, task), [])

    @unittest.skipUnless(os.environ.get('FPGA_AGENT_REAL_VIVADO') == '1', 'actual AMD opt-in')
    def test_actual_amd_literal_graph_uses_existing_driver_and_catches_missing_output(self):
        from fpga_agent.config import resolve_vivado_tools
        from fpga_agent.evaluation import evaluate_public_candidate
        prompt = graph_prompt(True)
        checks, _ = _deterministic_public_tests(PublicRTLTask('unseen', prompt))
        source = next(code for code, reason in checks if reason == 'literal_sequential_graph')
        for wrong in (False, True):
            directory = self.root/f'graph_{wrong}'; directory.mkdir()
            tb = directory/'self_test.sv'; tb.write_text(source)
            output = '(state==2)' if wrong else '(state==1 || state==2)'
            rtl = ('module TopModule(input clk,reset,request,output flag); reg [1:0] state; '
                   'always @(posedge clk) if(reset) state<=0; else case(state) '
                   '0:state<=request?0:1; 1:state<=request?0:2; 2:state<=request?1:2; '
                   'default:state<=0; endcase assign flag='+output+'; endmodule')
            dut = directory/'dut.sv'; dut.write_text(rtl)
            result = evaluate_public_candidate(task=PublicRTLTask('unseen', prompt), candidate_file=dut,
                run_dir=directory/'evaluation', tools=resolve_vivado_tools(), self_testbench_file=tb,
                self_test_repair_eligible=True, defer_synthesis=True, total_timeout=120)
            self.assertEqual(result['passed'], not wrong, result)

    @unittest.skipUnless(os.environ.get('FPGA_AGENT_REAL_VIVADO') == '1', 'actual AMD opt-in')
    def test_actual_amd_noop_edits_recover_within_same_controller_retry_budget(self):
        from fpga_agent.config import resolve_vivado_tools
        from fpga_agent.controller import ControllerConfig, run_controller
        from fpga_agent.knowledge import VivadoKnowledgeBase
        bad = ('module TopModule(input clk,a,output reg [3:0] result); '
               'always @(posedge clk) begin result<=0; integer k; '
               'for(k=0;k<4;k=k+1) result[k]<=a; end endmodule')
        good = bad.replace('result<=0; integer k;', 'integer k; result<=0;')
        calls = []
        def generate(**kw):
            calls.append(kw)
            digest = hashlib.sha256(bad.encode()).hexdigest()
            if len(calls) == 1:
                text = json.dumps(dict(schema_version=1, base_sha256=digest,
                    edits=[dict(old='result<=0;', new='result<=0;')]))
            elif len(calls) == 2:
                text = json.dumps(dict(schema_version=1, base_sha256=digest,
                    replacement=dict(start_line=1, end_line=1, new=bad)))
            else: text = good
            return GenerationResponse(text, 'local', 0, 'stop')
        initial = self.root/'initial.sv'; initial.write_text(bad)
        provider = LLMRepairProvider(client=SimpleNamespace(generate=generate),
            config=RepairModelConfig('local'), artifact_dir=self.root/'repairs')
        task = PublicRTLTask('unseen', 'Implement TopModule.\n - input clk\n - input a\n'
                            ' - output result (4 bits)\nSample a into each bit on the positive edge.')
        result = run_controller(task=task, initial_candidate_file=initial, run_dir=self.root/'controller',
            tools=resolve_vivado_tools(), config=ControllerConfig(max_rounds=2, total_timeout_seconds=180),
            knowledge_base=VivadoKnowledgeBase([]), repair_provider=provider)
        self.assertEqual(len(calls), 3, result)
        self.assertEqual(result['best_round'], 1, result)
        self.assertEqual(Path(result['best_candidate_file']).read_text().strip(), good)

    @unittest.skipUnless(os.environ.get('FPGA_AGENT_REAL_VIVADO') == '1', 'actual AMD opt-in')
    def test_actual_amd_sticky_checks_released_history_without_prescribing_reset_history(self):
        from fpga_agent.config import resolve_vivado_tools
        from fpga_agent.evaluation import evaluate_public_candidate
        for width, rising, negative in [(3, False, False), (7, True, True)]:
            prompt = sticky_prompt(width, rising, negative)
            contract = extract_design_contract(prompt)
            source = capture_testbench(contract,prompt,rising=rising,output='caught')
            self.assertIsNotNone(source)
            edge = 'negedge' if negative else 'posedge'
            relation = '~prev & data' if rising else 'prev & ~data'
            for mode in ['reset_history', 'sample_history', 'miss_first_sample']:
                directory = self.root/f'{width}_{mode}'; directory.mkdir()
                tb = directory/'self_test.sv'; tb.write_text(source)
                reset_prev = ("prev<='1;" if rising else "prev<='0;") if mode != 'sample_history' else 'prev<=data;'
                normal = 'prev<=data;'
                if mode == 'miss_first_sample': normal = 'if(!released) prev<=data; released<=0;'
                rtl = (f'module TopModule(input clk,reset,input [{width-1}:0] data,output reg [{width-1}:0] caught); '
                    f'reg [{width-1}:0] prev; reg released; always @({edge} clk) begin '
                    f"if(reset) begin caught<='0; {reset_prev} released<=1; end "
                    f'else begin {normal} caught<=caught | ({relation}); end end endmodule')
                dut = directory/'dut.sv'; dut.write_text(rtl)
                result = evaluate_public_candidate(task=PublicRTLTask('unseen', prompt), candidate_file=dut,
                    run_dir=directory/'evaluation', tools=resolve_vivado_tools(), self_testbench_file=tb,
                    self_test_repair_eligible=True, defer_synthesis=True, total_timeout=120)
                self.assertEqual(result['passed'], mode != 'miss_first_sample', result)


if __name__ == '__main__':
    unittest.main()
