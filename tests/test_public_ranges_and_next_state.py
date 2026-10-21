"""Prompt-only range fidelity and finite FSM relation checks, not answer hints."""
import json
import os
from pathlib import Path
import tempfile
import unittest

from fpga_agent.design_contract import extract_design_contract, format_design_context
from fpga_agent.public_binary_matrix import explicit_binary_matrix
from fpga_agent.public_state_logic import audit_literal_next_state, extract_state_logic, external_state_domain, public_state_context
from fpga_agent.rtl_checks import extract_port_contract, public_interface_evidence, check_candidate
from fpga_agent.self_test import _deterministic_public_tests
from fpga_agent.verilog_eval import PublicRTLTask


def range_prompt(name='bits', packed='[4:1]', signed=False):
    left, right = map(int, packed.strip('[]').split(':'))
    width = abs(left-right)+1
    return (f'Implement TopModule.\n - input {name} ({width} bits)\n - output result\n'
            f'module TopModule(input {"signed " if signed else ""}{packed} {name}, output result);\n'
            'The output is a combinational function.\n')


def graph_prompt(labels=('Start', 'Done')):
    a,b=labels
    return ('Implement TopModule.\n - input clk\n - input reset\n - input request\n - output ready\n'
            f'{a} (0) --0--> {b}\n{a} (0) --1--> {a}\n'
            f'{b} (1) --0--> {a}\n{b} (1) --1--> {b}\n'
            'All sequential logic uses the positive edge of the clock.\n')


def graph_rtl(codes=(1,5), names=('PrivateLow','PrivateHigh'), flip=False):
    a,b=names;ca,cb=codes
    last = f'if(request) following={a}; else following={b};' if flip else f'if(request) following={b}; else following={a};'
    return ('module TopModule(input clk,reset,request,output ready); '
            f'typedef enum logic [2:0] {{{a}=3\'d{ca},{b}=3\'d{cb}}} private_t; '
            'private_t current,following; '
            f'always_comb begin following=current; case(current) '
            f'{a}:if(request==0)following={b};else following={a}; '
            f'{b}:begin {last} end default:following={a}; endcase end '
            f'always_ff @(posedge clk) if(reset)current<={a};else current<=following; '
            f'assign ready=(current=={b}); endmodule')


class PublicRangesAndNextState(unittest.TestCase):
    def test_prompt_header_refines_width_without_guessing_bounds(self):
        for name in ('bits','payload','word_data'):
            for packed in ('[3:0]','[4:1]','[0:3]','[-2:1]'):
                for signed in (False,True):
                    text=range_prompt(name,packed,signed)
                    port=extract_port_contract(text)[0]
                    self.assertEqual(port.width,4)
                    self.assertEqual(port.packed_range,packed)
                    self.assertEqual(port.signed,signed)
                    contract=extract_design_contract(text)
                    self.assertIn(packed,format_design_context(contract))
                    actual=f'module TopModule(input {"signed " if signed else ""}{packed} {name},output result);assign result=0;endmodule'
                    self.assertTrue(check_candidate(actual,text,'TopModule').passed)
        width_only='Implement TopModule.\n - input bits (4 bits)\n - output result'
        self.assertIsNone(extract_port_contract(width_only)[0].packed_range)
        self.assertEqual(public_interface_evidence(width_only)['source'],'public_bullets')

    def test_conflicts_do_not_silently_change_public_api(self):
        text=range_prompt().replace('input [4:1] bits','input [5:1] bits')
        evidence=public_interface_evidence(text)
        self.assertTrue(evidence['conflicts'])
        checks,inventory=_deterministic_public_tests(PublicRTLTask('unseen',text))
        self.assertEqual(checks,[])
        result=check_candidate('module TopModule(input [3:0] bits,output result);assign result=0;endmodule',text,'TopModule')
        self.assertTrue(result.specification_conflicts)
        buggy=range_prompt()+' Fix the buggy implementation.'
        self.assertIsNone(extract_port_contract(buggy)[0].packed_range)

    def test_range_fidelity_reaches_mapping_and_rtl_checks(self):
        for packed,indices in [('[4:1]',[4,3,2,1]),('[0:3]',[0,1,2,3]),('[-2:1]',[-2,-1,0,1])]:
            prompt=range_prompt('data',packed)
            prompt+=f'Karnaugh map.\n data[{indices[2]}]data[{indices[3]}]\n data[{indices[0]}]data[{indices[1]}] 00 01 11 10\n'
            prompt+='00 | 0 | 1 | 0 | 1 |\n01 | 1 | 0 | 1 | 0 |\n11 | 0 | 1 | 0 | 1 |\n10 | 1 | 0 | 1 | 0 |\n'
            evidence={}
            parsed=explicit_binary_matrix(extract_design_contract(prompt),prompt,evidence=evidence)
            if indices[0] >= 0:
                self.assertIsNotNone(parsed)
                self.assertTrue(evidence['public_indices_verified'])
            wrong='module TopModule(input [3:0] data,output result);assign result=0;endmodule'
            result=check_candidate(wrong,prompt,'TopModule')
            self.assertTrue(any(x.code=='port_index_range_mismatch' for x in result.issues),result.to_dict())

    def test_next_state_modulo_private_names_and_encodings(self):
        for labels in [('A','B'),('Sleeping','Working')]:
            prompt=graph_prompt(labels);contract=extract_design_contract(prompt)
            self.assertIsNone(contract.reset_style)
            for codes,names in [((1,5),('PrivateLow','PrivateHigh')),((6,2),('Idle','Busy'))]:
                good=audit_literal_next_state(graph_rtl(codes,names),contract,prompt)
                self.assertEqual(good['status'],'matched',good)
                self.assertFalse(good['reset_checked'])
                bad=audit_literal_next_state(graph_rtl(codes,names,True),contract,prompt)
                self.assertEqual(bad['status'],'conflict',bad)
                check=check_candidate(graph_rtl(codes,names,True),prompt,'TopModule')
                self.assertTrue(any(x.code=='public_next_state_conflict' for x in check.issues))
        renamed_prompt = graph_prompt()
        renamed_source = graph_rtl()
        for old,new in [('clk','clock'),('reset','rst'),('request','bit_in'),('ready','flag')]:
            import re
            renamed_prompt = re.sub(r'\b'+old+r'\b',new,renamed_prompt)
            renamed_source = re.sub(r'\b'+old+r'\b',new,renamed_source)
        self.assertEqual(audit_literal_next_state(renamed_source,
            extract_design_contract(renamed_prompt),renamed_prompt)['status'],'matched')

    def test_unsupported_dependencies_abstain_not_reject(self):
        text=graph_prompt();contract=extract_design_contract(text);good=graph_rtl()
        for source in (good.replace('following=current;', 'integer k; for(k=0;k<2;k=k+1) following=current;'),
                       good.replace('if(reset)current', 'if(request)current'),
                       good.replace('following=current;', '').replace('else following=PrivateLow;', 'else ;'),
                       good.replace('enum logic [2:0]', 'enum logic signed [2:0]'),
                       good.replace('(current==PrivateHigh)', 'current[0]')):
            result=audit_literal_next_state(source,contract,text)
            self.assertEqual(result['status'],'unsupported',result)
        redundant=text.replace('Done (1)', 'Done (0)')
        result=audit_literal_next_state(good,extract_design_contract(redundant),redundant)
        self.assertEqual(result['status'],'unsupported')
        unreachable=text.replace('Start (0) --0--> Done', 'Start (0) --0--> Start')
        result=audit_literal_next_state(good,extract_design_contract(unreachable),unreachable)
        self.assertEqual(result['status'],'unsupported')

    def test_combinational_output_process_uses_same_finite_evaluator(self):
        text=graph_prompt();contract=extract_design_contract(text)
        for timing in ('always_comb', 'always @*'):
            for flipped in (False, True):
                source=graph_rtl(flip=flipped).replace('output ready', 'output logic ready')
                source=source.replace('assign ready=(current==PrivateHigh);',
                    timing+' begin /* output decode */ case(current) PrivateLow, 3\'d0:ready=0; PrivateHigh:ready=1; default:ready=0; endcase end')
                result=audit_literal_next_state(source,contract,text)
                self.assertEqual(result['status'],'conflict' if flipped else 'matched',result)
                for broken in (
                    source.replace('PrivateHigh:ready=1;', 'PrivateHigh:;'),
                    source.replace('PrivateHigh:ready=1;', 'PrivateHigh:ready=request;'),
                    source.replace('ready=1;', 'ready<=1;'),
                    source.replace('endmodule','always_comb ready=0; endmodule'),
                    source.replace('case(current) PrivateLow,', 'casez(current) PrivateLow,')):
                    result=audit_literal_next_state(broken,contract,text)
                    self.assertEqual(result['status'],'unsupported',result)

    def test_native_relation_is_invariant_to_comments_not_blind_to_writes(self):
        text=graph_prompt();contract=extract_design_contract(text)
        for bad in (False,True):
            source=graph_rtl(flip=bad)
            expected='conflict' if bad else 'matched'
            variants=[source,
                source.replace('following=', '/* current[0] is only a comment */ following /*lhs*/ = /*rhs*/ '),
                source.replace('current<=', '// state owner\n current /*lhs*/ <= /*rhs*/ '),
                source.replace('case(current)', 'case(/* selector */ current)'),
                source.replace('assign ready=', '/* owner */ assign /*lhs*/ ready = /*rhs*/ ')]
            for variant in variants:
                self.assertEqual(audit_literal_next_state(variant,contract,text)['status'],expected)
        holding=graph_rtl().replace('current<=PrivateLow;', 'current<=current;')
        for variant in (holding,holding.replace('current<=current;', '// no reset value is known\n current<=current;')):
            self.assertEqual(audit_literal_next_state(variant,contract,text)['status'],'unsupported')
        from fpga_agent.rtl_frontend import analyze_interface
        plain='module TopModule(input clk,d,output reg q);always @(posedge clk)if(d)q<=d;endmodule'
        commented=plain.replace('if(d)q<=d;', 'if(/*control*/ d) /*owner*/ q /*lhs*/ <= /*rhs*/ d;')
        left=analyze_interface(plain,'TopModule')['assignments']
        right=analyze_interface(commented,'TopModule')['assignments']
        self.assertEqual(left,right)

    def test_external_input_domain_is_not_expanded_by_assumption(self):
        prompt=('Implement TopModule.\n - input state (2 bits)\n - input request\n - output next_bit\n'
                'A (0) --0--> B\nA (0) --1--> A\nB (1) --0--> A\nB (1) --1--> B\n'
                'Use one-hot encoding: 01(A), 10(B). The output next_bit is state[1].')
        table=extract_state_logic(extract_design_contract(prompt),prompt)
        domain=external_state_domain(table)
        self.assertEqual(domain['established_codes'],[1,2])
        self.assertEqual(domain['multiple_active_states'],'not_established')
        self.assertEqual(domain['zero_state'],'not_established')
        context=public_state_context(extract_design_contract(prompt),prompt)
        self.assertIn('ONE-HOT IMPLEMENTATION CHOICE',context)
        self.assertIn('NOT an added correctness requirement',context)
        # Generation guidance does not expand the executable verifier's domain.
        checks,inventory=_deterministic_public_tests(PublicRTLTask('unseen',prompt))
        row=next(x for x in inventory if x['check']=='explicit_external_state_logic')
        self.assertEqual(row['input_domain']['multiple_active_states'],'not_established')
        sparse=prompt.replace('state (2 bits)','state (3 bits)').replace('01(A), 10(B)','001(A), 100(B)')
        sparse+=' Support any combination of multiple states.'
        checks,_=_deterministic_public_tests(PublicRTLTask('unseen',sparse))
        source=next(source for source,reason in checks if reason=='explicit_external_state_logic')
        self.assertIn("if ((i & ~3'd5) == 0)",source)
        self.assertIn('PUBLIC_POINTS_DONE state_logic 6',source)

    @unittest.skipUnless(os.environ.get('FPGA_AGENT_REAL_VIVADO')=='1','actual AMD opt-in')
    def test_actual_static_relation_failure_enters_repair_and_compiles_corrected_code(self):
        from types import SimpleNamespace
        from fpga_agent.config import resolve_vivado_tools
        from fpga_agent.controller import ControllerConfig,run_controller
        from fpga_agent.knowledge import VivadoKnowledgeBase
        seen=[]
        def repair(request):
            seen.append(request.failure)
            return graph_rtl()
        with tempfile.TemporaryDirectory() as temporary:
            root=Path(temporary);bad=root/'bad.sv';bad.write_text(graph_rtl(flip=True))
            result=run_controller(task=PublicRTLTask('unseen',graph_prompt()),initial_candidate_file=bad,
                run_dir=root/'controller',tools=resolve_vivado_tools(),
                config=ControllerConfig(max_rounds=2,total_timeout_seconds=120),
                knowledge_base=VivadoKnowledgeBase([]),repair_provider=SimpleNamespace(repair=repair),
                require_behavioral_verification=True)
            self.assertTrue(seen)
            self.assertEqual(result['best_round'],1,result)
            evaluation=json.loads((root/'controller/rounds/round_01/evaluation.json').read_text())
            self.assertEqual(evaluation['static_check']['state_relation_audit']['status'],'matched')
            self.assertEqual(evaluation['verification']['stages']['compile']['status'],'passed')
            self.assertEqual(result['behavioral_verification'],'unverified')


if __name__=='__main__':unittest.main()
