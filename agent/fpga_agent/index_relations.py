"""Ground model-authored index relations in literal public examples.

No prose direction is translated into an answer here. Unsupported extraction
abstains; a match establishes dependency consistency, not semantic proof.
"""
from __future__ import annotations

import ast
import re

from fpga_agent.review_evidence import packed_value

INDEX_RELATION_PROTOCOL = '''
For any indexed output with explicit numeric bit examples in the public text,
also return indexed_relations, an object keyed by the output signal name:
{"output_name":{"variable":"idx","expression":"model-derived scalar RHS as a function of idx",
"examples":[{"spec_quote":"exact complete public sentence containing the numeric example",
"destination":"output_name[n]","specified":true}]}}.
The expression uses declared signal names and integer index arithmetic (+,-,*,%,/).
Include EVERY numeric destination example for this output, including exceptions;
mark an explicitly unspecified example specified:false. Do not invent a mapping
or change widths for unspecified bits. Derive the relation independently of RTL.
Instantiate the SAME relation at each public example and requested destination.
Check source indices against literal numeric examples, not just left/right words.
If one expression cannot represent the stated behavior, mark it unresolved rather
than guessing. These are model-authored relations, not authoritative answers.
'''

_BIT = re.compile(r'\b([A-Za-z_]\w*)\s*\[\s*(\d+)\s*\]')


def public_index_examples(prompt, destination, widths):
    match = re.fullmatch(r'([A-Za-z_]\w*)(?:\[\s*(\d+)\s*\])?', destination.strip())
    if not match:
        return []
    name = match[1]
    examples = []
    # Numeric examples need not use an English keyword. No directional prose
    # is parsed; only literal references in a complete sentence are collected.
    for clause in re.split(r'(?<=[.!?])\s+', prompt):
        refs = [(m[1], int(m[2])) for m in _BIT.finditer(clause) if m[1] in widths]
        targets = {(n, i) for n, i in refs if n == name}
        sources = {(n, i) for n, i in refs if n != name}
        if len(targets) == 1 and sources:
            examples.append({'quote': clause.strip(), 'destination': next(iter(targets)),
                             'sources': sources})
    return examples


def index_example_context(prompt, destinations, widths):
    rows = {}
    for destination in destinations:
        for example in public_index_examples(prompt,destination,widths):
            target = f"{example['destination'][0]}[{example['destination'][1]}]"
            rows[(target,example['quote'])] = {'destination':target,'spec_quote':example['quote']}
    return list(rows.values())


def _index_integer(text, variable, value):
    if len(text) > 128:
        raise ValueError('unbounded index arithmetic')
    tree = ast.parse(text, mode='eval')
    def visit(node, depth=0):
        if depth > 10:
            raise ValueError('unbounded index arithmetic')
        if isinstance(node, ast.Constant) and type(node.value) is int:
            result = node.value
        elif isinstance(node, ast.Name) and node.id == variable:
            result = value
        elif isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.UAdd, ast.USub)):
            result = visit(node.operand, depth+1) * (-1 if isinstance(node.op, ast.USub) else 1)
        elif isinstance(node, ast.BinOp):
            a, b = visit(node.left, depth+1), visit(node.right, depth+1)
            if isinstance(node.op, ast.Add): result = a+b
            elif isinstance(node.op, ast.Sub): result = a-b
            elif isinstance(node.op, ast.Mult): result = a*b
            elif isinstance(node.op, ast.Mod) and a >= 0 and b > 0: result = a%b
            elif isinstance(node.op, (ast.Div, ast.FloorDiv)) and a >= 0 and b > 0: result = a//b
            else: raise ValueError('unsupported index arithmetic')
        else:
            raise ValueError('unsupported index arithmetic')
        if abs(result) > 4096:
            raise ValueError('unbounded index arithmetic')
        return result
    return visit(tree.body)


def instantiate_relation(relation, index, widths):
    variable, expression = relation['variable'], relation['expression']
    if not isinstance(variable, str) or not re.fullmatch(r'[A-Za-z_]\w*', variable):
        raise ValueError('invalid relation variable')
    if not isinstance(expression, str) or len(expression) > 2048:
        raise ValueError('invalid relation expression')
    def replace(match):
        name = match[1]
        bit = _index_integer(match[2], variable, index)
        if name not in widths or not 0 <= bit < widths[name]:
            raise ValueError('relation index outside declared width')
        return f'{name}[{bit}]'
    return re.sub(r'\b([A-Za-z_]\w*)\[([^\[\]]+)\]', replace, expression)


def check_index_relation(prompt, destination, expected, relation, widths):
    examples = public_index_examples(prompt, destination, widths)
    if not examples:
        return {'status':'not_applicable'}
    try:
        if not isinstance(relation, dict) or not isinstance(relation.get('examples'), list):
            raise ValueError('missing public numeric-example relation evidence')
        norm = lambda s: re.sub(r'\s+', ' ', s).strip()
        query = re.fullmatch(r'([A-Za-z_]\w*)(?:\[\s*(\d+)\s*\])?', destination.strip())
        checked = []
        for example in examples:
            target = f"{example['destination'][0]}[{example['destination'][1]}]"
            rows = [r for r in relation['examples'] if isinstance(r,dict)
                    and r.get('destination') == target and isinstance(r.get('spec_quote'),str)
                    and norm(example['quote']) == norm(r['spec_quote'])]
            if len(rows) != 1 or type(rows[0].get('specified')) is not bool:
                raise ValueError('missing or ambiguous explicit public index example')
            if not rows[0]['specified']:
                if target == destination or query[2] is None:
                    raise ValueError('review requests a value at an unspecified example')
                # This is a model interpretation of an exception, not proof.
                checked.append({'destination':target,'status':'model_unspecified'})
                continue
            concrete = instantiate_relation(relation, example['destination'][1], widths)
            actual_sources = {(m[1], int(m[2])) for m in _BIT.finditer(concrete)}
            if actual_sources != example['sources']:
                raise ValueError('model relation contradicts literal source indices in public example')
            checked.append({'destination':target,'expression':concrete,'status':'dependency_consistent'})
        indices = [int(query[2])] if query[2] is not None else range(widths[query[1]])
        if query[2] is None and widths[query[1]] > 64:
            raise ValueError('unbounded vector relation')
        concrete = {i:instantiate_relation(relation,i,widths) for i in indices}
        names = set(re.findall(r'\b[A-Za-z_]\w*\b', ' '.join(concrete.values())+' '+expected)) & widths.keys()
        zero = {n:0 for n in names}
        probes = [zero, {n:(1 << widths[n])-1 for n in names}]
        for name in sorted(names)[:4]:
            bits = range(widths[name]) if widths[name] <= 32 else (0,widths[name]//2,widths[name]-1)
            probes.extend({**zero,name:1 << bit} for bit in bits)
        for i, expression in concrete.items():
            for values in probes:
                actual = packed_value(expected,widths,values)[0]
                if query[2] is None:
                    actual = (actual >> i) & 1
                if packed_value(expression,widths,values)[0] != actual:
                    raise ValueError('requested expression differs from the example-checked relation')
        return {'status':'dependency_consistent','examples':checked,'query_expression':concrete}
    except (ValueError,TypeError,KeyError,AttributeError,SyntaxError):
        return {'status':'unknown','reason':'missing, unsupported or contradictory public index relation'}
