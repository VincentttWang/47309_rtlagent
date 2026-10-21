"""Executable observations of literal, *partial* public FSM edge lists.

Conflicting/unknown transitions are never filled in. Only paths reachable from
an explicit reset state, and only explicitly annotated output bits, are checked.
This does not construct a replacement FSM or prove a complete specification.
"""
from __future__ import annotations

from collections import deque
import re

from fpga_agent.public_binary_matrix import _indices
from fpga_agent.public_arithmetic import _header, _failure_flag


def _bit_binding(token, ports):
    candidates = []
    for p in ports:
        if p.width == 1 and token == p.name:
            candidates.append((p.name, None))
        if p.width > 1:
            for index in _indices(p) or []:
                if token in (f'{p.name}[{index}]', f'{p.name}{index}'):
                    candidates.append((p.name, index))
    return candidates[0] if len(candidates) == 1 else None


def _assignments(text, ports):
    result = {}
    for clause in re.split(r'\s*(?:,|&&|\band\b)\s*', text):
        match = re.fullmatch(r'\s*([A-Za-z_]\w*(?:\[\s*-?\d+\s*\])?)\s*=\s*([01])\s*', clause)
        if not match:
            return None
        binding = _bit_binding(re.sub(r'\s+', '', match[1]), ports)
        if binding is None or (binding in result and result[binding] != int(match[2])):
            return None
        result[binding] = int(match[2])
    return result or None


def partial_graph_facts(contract, prompt):
    if (len(contract.clock_ports) != 1 or len(contract.reset_ports) != 1
            or contract.clock_edge not in {'posedge', 'negedge'}
            or contract.reset_style not in {'synchronous', 'asynchronous'}
            or contract.reset_polarity not in {'active_high', 'active_low'}):
        return None
    names = set(contract.clock_ports + contract.reset_ports)
    inputs = [p for p in contract.ports if p.direction == 'input' and p.name not in names]
    outputs = [p for p in contract.ports if p.direction == 'output']
    if (not inputs or not outputs or sum(p.width for p in inputs) > 4
            or sum(p.width for p in outputs) > 64
            or any(not p.width_known or p.signed for p in contract.ports)
            or any(p.width != 1 for p in contract.ports if p.name in names)):
        return None
    rows, annotations, blocked, states = [], {}, set(), set()
    for line in prompt.splitlines():
        edge = re.fullmatch(r'\s*([A-Za-z_]\w*)\s*(?:\(([^()]*)\))?\s*-{2,}\s*(.*?)\s*-+>\s*([A-Za-z_]\w*)\s*', line)
        if edge is None:
            # An unsupported outgoing edge may overlap every understood edge.
            prefix = re.match(r'\s*([A-Za-z_]\w*)\b.*--.*>', line)
            if prefix:
                blocked.add(prefix[1])
            continue
        state, output, condition, target = edge.groups()
        states.update((state, target))
        predicate = _assignments(condition, inputs)
        if predicate is None:
            blocked.add(state)
        else:
            rows.append((state, predicate, target))
        if output is not None:
            facts = _assignments(output, outputs)
            if facts is None:
                return None
            store = annotations.setdefault(state, {})
            for bit, value in facts.items():
                if bit in store and store[bit] != value:
                    return None
                store[bit] = value
    if not 2 <= len(states) <= 16 or not annotations:
        return None
    reset_states = set(re.findall(r'\breset\s+state\s+(?:is|=)\s+([A-Za-z_]\w*)\b', prompt, re.I))
    reset_states.update(re.findall(r'\bresets?\s+(?:into|to)\s+(?:the\s+)?state\s+([A-Za-z_]\w*)\b', prompt, re.I))
    if contract.reset_target is not None:
        reset_states.add(contract.reset_target)
    if len(reset_states) != 1 or not reset_states <= states:
        return None
    reset_state = next(iter(reset_states))
    valuations = []
    for code in range(1 << sum(p.width for p in inputs)):
        shift, value = 0, {}
        for p in inputs:
            value[p.name] = (code >> shift) & ((1 << p.width) - 1)
            shift += p.width
        valuations.append(value)
    def holds(predicate, value):
        for (name, index), expected in predicate.items():
            port = next(p for p in inputs if p.name == name)
            offset = 0 if index is None else list(reversed(_indices(port))).index(index)
            if (value[name] >> offset) & 1 != expected:
                return False
        return True
    transitions, conflicts = {}, []
    for state in sorted(states - blocked):
        for i, value in enumerate(valuations):
            targets = {t for s, pred, t in rows if s == state and holds(pred, value)}
            if len(targets) == 1:
                transitions[state, i] = next(iter(targets))
            elif len(targets) > 1:
                conflicts.append(dict(state=state, inputs=value, targets=sorted(targets)))
    # Find paths using only uniquely determined public transitions.
    def paths_from(start):
        paths = {start: ()}
        pending = deque([start])
        while pending:
            state = pending.popleft()
            for i in range(len(valuations)):
                target = transitions.get((state, i))
                if target is not None and target not in paths:
                    paths[target] = paths[state] + (i,)
                    pending.append(target)
        return paths
    paths = paths_from(reset_state)
    witness_groups = []
    for (state, i), target in sorted(transitions.items()):
        if state not in paths:
            continue
        # Unannotated states are traversable, but never acquire guessed outputs.
        if annotations.get(target):
            suffixes = [()]
        else:
            # Different valuations reaching the same annotated state can keep
            # a *wrong* implementation in a different state. Retain each such
            # guard valuation, rather than one BFS representative per target.
            suffixes = []
            for intermediate, prefix in paths_from(target).items():
                for value in range(len(valuations)):
                    destination = transitions.get((intermediate, value))
                    if annotations.get(destination):
                        suffixes.append(prefix + (value,))
            if suffixes:
                shortest = min(map(len, suffixes))
                suffixes = [s for s in suffixes if len(s) == shortest]
        if suffixes:
            witness_groups.append(sorted({paths[state] + (i,) + suffix for suffix in suffixes}))
    # Fair bounded selection retains a witness per edge before spending the
    # remaining capacity on alternate guard valuations. Omitted paths are not
    # promoted to covered or used to infer otherwise unspecified outputs.
    all_witnesses = {s for group in witness_groups for s in group}
    witnesses = set()
    for offset in range(max(map(len, witness_groups), default=0)):
        for group in witness_groups:
            if offset < len(group):
                witnesses.add(group[offset])
            if len(witnesses) == 512:
                break
        if len(witnesses) == 512:
            break
    if not witnesses:
        return None
    return dict(inputs=inputs, annotations=annotations, reset_state=reset_state,
                valuations=valuations, transitions=transitions, witnesses=sorted(witnesses),
                conflicts=conflicts, blocked_states=sorted(blocked),
                omitted_witnesses=len(all_witnesses) - len(witnesses),
                whole_spec_coverage='not_proven')


def partial_graph_testbench(contract, prompt):
    facts = partial_graph_facts(contract, prompt)
    if facts is None:
        return None
    clock, reset = contract.clock_ports[0], contract.reset_ports[0]
    active = int(contract.reset_polarity == 'active_high')
    edge = contract.clock_edge
    opposite = 'negedge' if edge == 'posedge' else 'posedge'
    failed = _failure_flag(contract)
    lines = _header(contract) + [f'  bit {failed}=0;',
        f'  initial {clock}=0; always #5 {clock}=~{clock};', '  initial begin']
    lines += [f"    {p.name}='0;" for p in facts['inputs']]
    lines += [f'    {reset}={1-active};']
    count = 0
    for trace, sequence in enumerate(facts['witnesses']):
        lines += [f'    @({opposite} {clock}); {reset}={active};', f'    @({edge} {clock}); #1;',
                  f'    @({opposite} {clock}); {reset}={1-active};']
        state = facts['reset_state']
        history = []
        for step, value_index in enumerate(sequence):
            if step:
                lines.append(f'    @({opposite} {clock});')
            value = facts['valuations'][value_index]
            history.append(','.join(f'{p.name}={value[p.name]}' for p in facts['inputs']))
            lines += [f"    {p.name}={p.width}'d{value[p.name]};" for p in facts['inputs']]
            state = facts['transitions'][state, value_index]
            lines.append(f'    @({edge} {clock}); #1;')
            for (name, bit), expected in sorted(facts['annotations'].get(state, {}).items(), key=str):
                expression = name if bit is None else f'{name}[{bit}]'
                lines += [f'    $display("PUBLIC_POINT partial_graph {count} %0d", ({expression} === 1\'b{expected}));',
                          f"    if ({expression} !== 1'b{expected}) begin",
                          f'      if (!{failed}) $display("SELFTEST_FAIL partial_graph trace={trace} step={step} state={state} output={expression} expected={expected} actual=%b reset={reset}:{active}/{1-active} edge={edge} history={";".join(history)}",{expression});',
                          f'      {failed}=1;', '    end']
                count += 1
    lines += [f'    $display("PUBLIC_POINTS_DONE partial_graph {count}");',
              f'    if ({failed}) $display("SELFTEST_DONE with failures"); else $display("SELFTEST_PASS");',
              '    $finish;', '  end', 'endmodule']
    return '\n'.join(lines) + '\n'
