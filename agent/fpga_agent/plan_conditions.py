"""Typed plan predicates, not a second RTL language or a behavioral oracle."""
from fpga_agent.behavior_coverage import canonical_public_quote

PREDICATE_PROTOCOL = """
For relationships not expressible by binary input events use optional guard on
a transition or output. Never put a transition string in asserted_in.
Nodes: {"state":"state_id"}, {"ref":"symbol"}, {"const":20,"width":5},
or {"op":"eq|ne|lt|le|gt|ge|and|or|not","args":[nodes]}.
Comparisons take two equal-width unsigned operands. and/or take 2..8 Boolean
operands; not takes one. One-bit references are Boolean. Values are pre-event;
the existing clock/reset fields and output latency still specify timing.
Internal storage needs symbols:[{"id":"name","width":5,"quote":"exact public
clause","meaning":"what history it stores"}]. Public ports are already declared.
These symbols are proposals, not prescribed RTL names or known initial values.
Use either guard or legacy when/asserted_in for a relationship, not both.
Keep unexpressible requirements in unstructured_requirements:[{"quote":"exact
public clause","reason":"why not structured"}]. Do not invent an expression.
"""


def validate_predicates(ir, ports, states, prompt):
    """Type-check one bounded representation for output and transition guards."""
    issues, public_refs = [], set()
    widths = {name: p.width for name, p in ports.items() if p.width_known and not p.signed}
    def issue(code, message, severity='error'):
        issues.append((severity, code, message))
    symbols = ir.get('symbols', [])
    if not isinstance(symbols, list) or len(symbols) > 32:
        issue('semantic_ir_symbol_schema', 'symbols must be a bounded list.')
        symbols = []
    for item in symbols:
        if (not isinstance(item, dict) or not isinstance(item.get('id'), str)
                or not item['id'].isidentifier() or item['id'] in widths or item['id'] in ports
                or type(item.get('width')) is not int or not 1 <= item['width'] <= 256
                or not isinstance(item.get('meaning'), str) or not item['meaning'].strip()
                or canonical_public_quote(item.get('quote'), prompt) is None):
            issue('semantic_ir_symbol_schema', 'Storage needs a unique name, width, meaning and exact public evidence.')
            continue
        widths[item['id']] = item['width']
    def expression(node, depth=0):
        if depth > 8 or not isinstance(node, dict):
            raise ValueError('predicate must be a bounded typed object')
        if set(node) == {'state'}:
            if not isinstance(node['state'], str) or node['state'] not in states:
                raise ValueError('unknown state')
            return 1
        if set(node) == {'ref'}:
            name = node['ref']
            if isinstance(name, str) and name in ports and (ports[name].signed or not ports[name].width_known):
                public_refs.add(name)
                raise NotImplementedError('signed or unresolved-width predicates are unsupported')
            if not isinstance(name, str) or name not in widths:
                raise ValueError('unknown, signed or unresolved-width symbol')
            if name in ports:
                public_refs.add(name)
            return widths[name]
        if set(node) == {'const', 'width'}:
            value, width = node['const'], node['width']
            if type(value) is not int or type(width) is not int or not 1 <= width <= 256 or not 0 <= value < 2**width:
                raise ValueError('constant does not fit its unsigned width')
            return width
        if set(node) != {'op', 'args'} or not isinstance(node['args'], list):
            raise ValueError('expected a typed predicate node')
        op, args = node['op'], node['args']
        if not isinstance(op, str):
            raise ValueError('operation must be a string')
        if op not in {'and', 'or', 'not', 'eq', 'ne', 'lt', 'le', 'gt', 'ge'}:
            raise NotImplementedError('predicate operation unsupported')
        if len(args) > 8:
            raise ValueError('operand limit exceeded')
        types = [expression(arg, depth+1) for arg in args]
        if op in {'and', 'or', 'not'}:
            if not ((len(types) == 1 if op == 'not' else 2 <= len(types) <= 8) and all(t == 1 for t in types)):
                raise ValueError('logical operation needs Boolean operands')
        elif len(types) != 2 or types[0] != types[1]:
            raise ValueError('comparison needs two equal-width operands')
        return 1
    for group in ('transitions', 'outputs'):
        rows = ir.get(group, [])
        if not isinstance(rows, list):
            continue
        for i, row in enumerate(rows):
            if not isinstance(row, dict) or 'guard' not in row:
                continue
            if row.get('when') or row.get('asserted_in'):
                issue('semantic_ir_predicate_schema', f'{group}[{i}] duplicates guard and legacy conditions.')
                continue
            try:
                if expression(row['guard']) != 1:
                    raise ValueError('guard is not Boolean')
            except NotImplementedError as error:
                issue('semantic_ir_predicate_unsupported', str(error), 'warning')
            except (ValueError, TypeError, KeyError) as error:
                issue('semantic_ir_predicate_schema', f'{group}[{i}]: {error}')
    pending = ir.get('unstructured_requirements', [])
    if not isinstance(pending, list) or len(pending) > 16:
        issue('semantic_ir_unstructured_schema', 'unstructured_requirements must be a bounded list.')
    else:
        for row in pending:
            if (not isinstance(row, dict) or canonical_public_quote(row.get('quote'), prompt) is None
                    or not isinstance(row.get('reason'), str) or not row['reason'].strip()):
                issue('semantic_ir_unstructured_schema', 'Unstructured requirement needs evidence and a reason.')
            else:
                issue('semantic_ir_behavior_not_structured', row['reason'], 'warning')
    return issues, public_refs
