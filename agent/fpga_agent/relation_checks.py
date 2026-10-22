"""Source-bound assertion bundles: one simulation, independent oracle authority.

No DUT RTL enters construction. Legacy drivers and structured histories share
this adapter; unsupported assertion shapes remain unconfirmed, never guessed.
"""
from __future__ import annotations

import copy
import hashlib
import json
import re
from pathlib import Path


def digest(text):
    return hashlib.sha256(text.encode()).hexdigest()


def instrument(source, outputs, authority):
    """Label independent mismatch comparisons without changing their schedule.

    Wrap the complete if statement (also safe as a loop/else body). Mixed
    predicates and unsupported syntax abstain rather than moving a check out
    of its activation condition. Native syntax is only a parser here.
    """
    import pyslang as slang
    tree = slang.syntax.SyntaxTree.fromText(source)
    if any(d.isError() for d in tree.diagnostics):
        raise ValueError('invalid generated check syntax')
    printer = lambda n: slang.syntax.SyntaxPrinter().setIncludeComments(False).print(n).str().strip()
    edits, assertions = [], []
    def visit(node):
        if node.kind.name != 'ConditionalStatement' or 'SELFTEST_FAIL' not in str(node):
            return
        try:
            # predicate is a conditional predicate container; parse its text as
            # an isolated expression rather than depending on native internals.
            text = printer(node.predicate)
            negated = bool(re.fullmatch(r'!\s*\([\s\S]*\)', text))
            kinds = ({'CaseEqualityExpression','EqualityExpression'} if negated else
                     {'CaseInequalityExpression','InequalityExpression'})
            isolated = slang.syntax.SyntaxTree.fromText('module p; initial if ('+text+') ; endmodule')
            predicates = []
            isolated.root.visit(lambda x: predicates.append(x) if x.kind.name in
                kinds else None)
            # Reject extra Boolean controls, negations, calls or ternaries in
            # the predicate. Whitespace/parentheses and ORs are harmless.
            remainder = re.sub(r'^!\s*\(', '(', text, count=1) if negated else text
            for predicate in predicates:
                remainder = remainder.replace(printer(predicate), ' ', 1)
            if not predicates or re.sub(r'[\s()&]' if negated else r'[\s()|]', '', remainder):
                return
            labels, pending = [], []
            for predicate in predicates:
                left, right = printer(predicate.left), printer(predicate.right)
                match = re.fullmatch(r'([A-Za-z_]\w*)(?:\[[^\]\n]+\])?', left)
                if not match or match[1] not in outputs:
                    return
                # Expected values must not be read from another DUT output.
                dependencies = [name for name in outputs if re.search(r'\b'+re.escape(name)+r'\b', right)]
                name = 'a'+str(len(assertions)+len(pending))
                eligible = bool(authority.get(match[1], False)) and not dependencies
                pending.append(dict(id=name, output=match[1], selection=left, expected_expression=right,
                    repair_eligible=eligible, expected_dut_dependencies=dependencies,
                    activation_statement=printer(node), whole_spec_coverage='not_proven'))
                prefix = source.encode()[:node.sourceRange.start.offset].decode()
                markers = list(re.finditer(r'\$display\("SCENARIO_POINT (\d+) (\d+) ([A-Za-z_]\w*) [^;]+;', prefix))
                if markers and markers[-1][3]==match[1] and not prefix[markers[-1].end():].strip():
                    pending[-1]['scenario_point']=[int(markers[-1][1]),int(markers[-1][2]),match[1]]
                labels.append(f'$display("RELATION_ASSERT {name} %0d %h %h", ({left} === {right}), {right}, {left});')
            start, end = (len(source.encode()[:offset].decode()) for offset in
                          (node.sourceRange.start.offset, node.sourceRange.end.offset))
            edits.append((start, end, 'begin\n'+'\n'.join(labels)+'\n'+source[start:end]+'\nend'))
            assertions.extend(pending)
        except (ValueError, AttributeError, TypeError):
            return
    tree.root.visit(visit)
    if any(a[1] > b[0] for a, b in zip(sorted(edits), sorted(edits)[1:])):
        raise ValueError('overlapping generated assertions')
    for start, end, replacement in sorted(edits, reverse=True):
        source = source[:start]+replacement+source[end:]
    return source, assertions


def render_bundle(components):
    modules, ports = [], []
    for index, component in enumerate(components):
        source = component['instrumented_source']
        names = re.findall(r'\bmodule\s+([A-Za-z_]\w*)', source)
        if len(names) != len(set(names)) or names.count('fpga_agent_selftest') != 1:
            raise ValueError('unsupported check module layout')
        mapping = {name: f'relation_{index}_{name}' for name in names}
        # Rename identifiers, never strings/comments or public DUT port names.
        token = r'"(?:\\.|[^"\\])*"|//[^\n]*|/\*[\s\S]*?\*/|\b[A-Za-z_]\w*\b'
        source = re.sub(token, lambda m: mapping.get(m[0], m[0]), source)
        root = mapping['fpga_agent_selftest']
        done = f'relation_{index}_completed'
        while re.search(r'\b'+done+r'\b', source):
            done += '_'
        header = rf'\bmodule\s+{root}\s*;'
        if len(re.findall(header, source)) != 1 or not re.search(r'\$finish\s*;', source):
            raise ValueError('check lacks a supported completion point')
        source = re.sub(header, f'module {root}(output reg {done});\ninitial {done}=0;', source)
        finish = f'begin $display("RELATION_DONE {index}"); {done}=1; wait(1\'b0); end'
        source = re.sub(r'"(?:\\.|[^"\\])*"|//[^\n]*|/\*[\s\S]*?\*/|\$finish\s*;',
                        lambda m: finish if m[0].startswith('$finish') else m[0], source)
        source = source.replace('$display("', f'$display("RELATION_LOG {index} ')
        modules.append(source)
        ports.append((root, done))
    top = ['module fpga_agent_selftest;', f'wire [{len(ports)-1}:0] completed;']
    top += [f'{root} check_{i}(.{port}(completed[{i}]));' for i, (root, port) in enumerate(ports)]
    top += ['initial begin wait (&completed); $display("SELFTEST_PASS"); $finish; end', 'endmodule']
    contract_hash = digest(json.dumps(components, sort_keys=True))
    return '// RELATION_CONTRACT '+contract_hash+'\n'+'\n'.join(modules+top)+'\n'


def write_bundle(directory, task, contract, components):
    directory = Path(directory)
    built, rejected = [], []
    outputs = {p.name for p in contract.ports if p.direction == 'output'}
    public_names={p.name for p in contract.ports}
    for value in components:
        index = len(built)
        component = copy.deepcopy(value)
        source = component.pop('source')
        if public_names & set(re.findall(r'\bmodule\s+([A-Za-z_]\w*)',source)):
            rejected.append(dict(check=component['name'],reason='public port collides with internal check module'))
            continue
        authority = component.pop('output_authority', {name: component.get('repair_eligible', False) for name in outputs})
        try:
            instrumented, assertions = instrument(source, outputs, authority)
        except (ValueError, ImportError, RuntimeError) as error:
            rejected.append(dict(check=component['name'], reason=str(error)))
            continue
        component.update(source=source, source_sha256=digest(source), instrumented_source=instrumented,
                         assertions=assertions, assertion_authority=authority,
                         id=str(index), whole_spec_coverage='not_proven')
        history = component.get('sidecars', {}).get('scenarios.json')
        if history:
            for assertion in assertions:
                if 'scenario_point' in assertion:
                    trace, step, output = assertion['scenario_point']
                    sequence = history['traces'][trace]['steps'][:step+1]
                    assertion['input_history']=[{k:s[k] for k in ('inputs','phase','cycles')} for s in sequence]
                    assertion['expected_value']=sequence[-1]['expect'][output]
                    assertion['evidence_quote']=sequence[-1]['spec_quote']
        built.append(component)
        child = directory/('component_'+str(index))
        child.mkdir(exist_ok=True)
        (child/'self_test.sv').write_text(source, encoding='utf-8', newline='\n')
        for name, value in component.get('sidecars', {}).items():
            if name in {'scenarios.json','vector_relation.json','public_matrix.json'}:
                (child/name).write_text(json.dumps(value, indent=2), encoding='utf-8')
    (directory/'relation_suite_rejections.json').write_text(json.dumps(rejected, indent=2), encoding='utf-8')
    if not built:
        raise ValueError('no valid relation driver')
    source = render_bundle(built)
    packet = dict(schema_version=1, prompt_sha256=digest(task.prompt), test_sha256=digest(source),
                  components=built, authority_scope='individual_assertions', whole_spec_coverage='not_proven')
    (directory/'relation_suite.json').write_text(json.dumps(packet, indent=2), encoding='utf-8')
    path = directory/'self_test.sv'
    path.write_text(source, encoding='utf-8', newline='\n')
    if len(built)==1:
        for name,value in built[0].get('sidecars',{}).items():
            if name in {'scenarios.json','vector_relation.json','public_matrix.json'}:
                (directory/name).write_text(json.dumps(value,indent=2),encoding='utf-8')
    return path, packet


def load_bundle(path, task):
    """Bind both sidecars and generated executable bytes to this public task."""
    try:
        path = Path(path)
        packet = json.loads((path.parent/'relation_suite.json').read_text(encoding='utf-8'))
        source = path.read_text(encoding='utf-8')
        if (packet.get('schema_version') != 1 or packet.get('prompt_sha256') != digest(task.prompt)
                or packet.get('test_sha256') != digest(source) or not 1 <= len(packet['components']) <= 32):
            return None
        from fpga_agent.design_contract import extract_design_contract
        outputs = {p.name for p in extract_design_contract(task.prompt).ports if p.direction=='output'}
        for component in packet['components']:
            expected, assertions = instrument(component['source'],
                outputs, component['assertion_authority'])
            core = [{k:v for k,v in a.items() if k not in {'input_history','expected_value','evidence_quote'}}
                    for a in component['assertions']]
            if expected != component['instrumented_source'] or assertions != core:
                return None
        return packet if render_bundle(packet['components']) == source else None
    except (OSError, ValueError, KeyError, TypeError, ImportError, AttributeError):
        return None


def collect_bundle(verification, path, task, candidate_sha256, directory):
    if not (Path(path).parent/'relation_suite.json').is_file():
        return None  # Legacy caller without a relation contract.
    packet = load_bundle(path, task)
    if packet is None:
        return dict(status='unavailable',reason='relation_bundle_binding_invalid',assertions=[],components=[],
            passed=[],failed=[],advisory_failures=[],scenario_executions=[],whole_spec_coverage='not_proven')
    stages = verification.get('stages', {})
    simulation = stages.get('simulate', {})
    result = dict(status='unavailable', assertions=[], components=[], passed=[], failed=[], unresolved_components=[],
                  advisory_failures=[], scenario_executions=[], whole_spec_coverage='not_proven')
    candidate=Path(verification.get('rtl_file') or '')
    if not candidate.is_file() or hashlib.sha256(candidate.read_bytes()).hexdigest()!=candidate_sha256:
        return dict(result,reason='candidate_evidence_mismatch')
    if (not all(stages.get(s, {}).get('status')=='passed' for s in ('compile','elaborate'))
            or simulation.get('status') not in {'passed','failed'} or simulation.get('return_code') != 0
            or not simulation.get('log_file') or not Path(simulation['log_file']).is_file()):
        return result
    logs = {str(i): [] for i in range(len(packet['components']))}
    for line in Path(simulation['log_file']).read_text(encoding='utf-8', errors='replace').splitlines():
        match = re.fullmatch(r'RELATION_LOG (\d+) (.*)', line.strip())
        if match and match[1] in logs:
            logs[match[1]].append(match[2])
    result['status'] = 'observed'
    for component in packet['components']:
        index = component['id']
        lines = logs[index]
        finished = f'RELATION_DONE {index}' in lines
        values = {}
        for line in lines:
            match = re.fullmatch(r'RELATION_ASSERT (a\d+) ([01]) ([0-9a-fA-FxXzZ]+) ([0-9a-fA-FxXzZ]+)', line)
            if match:
                if match[1] not in {a['id'] for a in component['assertions']}:
                    return dict(status='unavailable',assertions=[],components=[],passed=[],failed=[],
                        advisory_failures=[],scenario_executions=[],reason='unknown_assertion_id',whole_spec_coverage='not_proven')
                values.setdefault(match[1], []).append(dict(passed=match[2]=='1', expected=match[3], actual=match[4]))
        trusted_failed, trusted_passed, advisory_failed = [], [], []
        for assertion in component['assertions']:
            observations = values.get(assertion['id'], [])
            state = ('failed' if any(not p['passed'] for p in observations) else
                     'passed' if observations and finished else 'unverified')
            point = f"sim:{packet['test_sha256']}:relation:{index}:{assertion['id']}:n{len(observations)}"
            row = dict(assertion, component=index, check=component['name'], status=state,
                       observations=observations, candidate_sha256=candidate_sha256, point_id=point)
            if assertion.get('scenario_point'):
                trace,step,output=assertion['scenario_point']
                row['scenario_witness_id']=f"sim:{component['source_sha256']}:scenario:{trace}:{step}:{output}"
            result['assertions'].append(row)
            if assertion['repair_eligible']:
                if state=='failed': trusted_failed.append(row); result['failed'].append(point)
                if state=='passed': trusted_passed.append(row); result['passed'].append(point)
            elif state=='failed': advisory_failed.append(row)
        result['components'].append(dict(id=index, check=component['name'], finished=finished,
            trusted_failed=len(trusted_failed), trusted_passed=len(trusted_passed), advisory_failed=len(advisory_failed)))
        if not trusted_failed and not advisory_failed and any(line.startswith('SELFTEST_FAIL') for line in lines):
            result['unresolved_components'].append(dict(component=index, reason='unbound_check_failure'))
        if trusted_failed:
            for row in trusted_failed:
                failure = next(p for p in row['observations'] if not p['passed'])
                result.setdefault('trusted_diagnostics', []).append(
                    f"SELFTEST_FAIL check={component['name']} assertion={row['id']} output={row['output']} "
                    f"expected={failure['expected']} actual={failure['actual']}")
        if advisory_failed or component.get('sidecars',{}).get('scenarios.json'):
            # Reconstitute the original component's bound history/log, without
            # another EDA process or showing the candidate to the reviewer.
            child = Path(directory)/('component_'+index)
            child.mkdir(parents=True, exist_ok=True)
            test = child/'self_test.sv'; test.write_text(component['source'], encoding='utf-8', newline='\n')
            for name, value in component.get('sidecars', {}).items():
                if name in {'scenarios.json','vector_relation.json','public_matrix.json'}:
                    (child/name).write_text(json.dumps(value, indent=2), encoding='utf-8')
            log = child/'simulate.log'; log.write_text('\n'.join(lines)+'\n', encoding='utf-8')
            child_verification = copy.deepcopy(verification)
            child_verification['testbench_file'] = str(test)
            child_failed=bool(trusted_failed or advisory_failed)
            child_verification.update(passed=not child_failed,
                stop_reason='simulate_failed' if child_failed else 'simulation_checks_passed')
            child_verification['stages']['simulate'].update(log_file=str(log),
                status='failed' if child_failed else 'passed', return_code=0)
            from fpga_agent.verification_evidence import scenario_observations
            observations=scenario_observations(child_verification,testbench=test,task=task)
            result['scenario_executions'].append(observations)
            for assertion in advisory_failed:
                point = assertion.get('scenario_point')
                prefix = (f'SELFTEST_FAIL trace={point[0]} step={point[1]} output={point[2]} '
                          if point else 'SELFTEST_FAIL')
                diagnostics = [line for line in lines if line.startswith(prefix)]
                if diagnostics:
                    result['advisory_failures'].append(dict(testbench_file=str(test), verification=child_verification,
                        test_sha256=digest(component['source']), candidate_sha256=candidate_sha256,
                        failure=dict(stage='simulate', category='functional_mismatch', diagnostics=diagnostics,
                                     rtl_repair_allowed=False, repair_target='testbench'),
                        component=index, assertion=assertion['id'], evidence_scope='this_executed_assertion_only'))
    return result
