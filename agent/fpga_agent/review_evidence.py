"""Check a reviewer's arithmetic witness, never infer or generate DUT behavior.

This bounded interpreter only evaluates explicit unsigned packed expressions.
Unsupported expressions or missing evidence are unconfirmed, not accepted.
"""
from __future__ import annotations

import json
import re


def literal(value) -> int:
    if type(value) is int and value >= 0 and value.bit_length() <= 4096:
        return value
    if not isinstance(value, str):
        raise ValueError('expected an unsigned numeric witness')
    match = re.fullmatch(r"(\d+)'([bdho])([0-9a-f_]+)", value.strip(), re.I)
    if match:
        width = int(match[1])
        if not 1 <= width <= 4096:
            raise ValueError('unbounded literal')
        number = int(match[3].replace('_',''), {'b':2,'d':10,'h':16,'o':8}[match[2].lower()])
        if number >= 1 << width:
            raise ValueError('overflowing literal')
        return number
    if re.fullmatch(r'0x[0-9a-f]+|\d+', value.strip(), re.I):
        number = int(value, 16 if value.lower().startswith('0x') else 10)
        if number.bit_length() <= 4096:
            return number
    raise ValueError('unsupported numeric witness')


def assigned_value(expression: str, widths: dict, values: dict, destination: str, *, source: str | None = None) -> tuple[int, int]:
    """Context-sized assignment arithmetic, not a whole DUT simulation."""
    match = re.fullmatch(r'([A-Za-z_]\w*)(?:\[(\d+)(?::(\d+))?\])?', destination)
    if not match or match[1] not in widths:
        raise ValueError('unsupported destination type')
    width = widths[match[1]]
    if match[2] is not None:
        hi, lo = int(match[2]), int(match[3] or match[2])
        if not 0 <= lo <= hi < width:
            raise ValueError('invalid destination slice')
        width = hi-lo+1
    from fpga_agent.rtl_frontend import constant_expression, analyze_interface
    constants = {}
    if source is not None:
        facts = analyze_interface(source)
        if facts['status'] != 'parsed':
            raise ValueError('original declaration context unavailable')
        constants = facts['constants']
    return constant_expression(expression, widths, {name: literal(value) for name, value in values.items()},
                               context_width=width, constants=constants)


def packed_value(expression: str, widths: dict, values: dict) -> tuple[int, int]:
    """Return actual value and width of a literal/word/slice/concatenation."""
    if not isinstance(expression, str) or len(expression) > 8192:
        raise ValueError('expression too large')
    visits = [0]
    def visit(text, depth=0):
        visits[0] += 1
        if depth > 12 or visits[0] > 256:
            raise ValueError('expression too complex')
        text = text.strip()
        # Bounded packed bitwise/shift expressions, not Python eval. Split at
        # the lowest-precedence top-level operator; unknown SV semantics abstain.
        if text.startswith('(') and text.endswith(')'):
            level = 0
            enclosed = True
            for index, char in enumerate(text):
                level += (char == '(') - (char == ')')
                if level == 0 and index < len(text)-1:
                    enclosed = False
                    break
            if enclosed:
                return visit(text[1:-1], depth+1)
        for operators in (('|',), ('^',), ('&',), ('<<', '>>')):
            level = 0
            positions = []
            for index, char in enumerate(text):
                level += (char in '({[') - (char in ')}]')
                if level == 0:
                    for operator in operators:
                        if text.startswith(operator, index):
                            if operator in ('|','&') and (text[max(0,index-1):index] == operator or text[index+1:index+2] == operator):
                                continue
                            if operator in ('<<','>>') and (text[max(0,index-1):index] == operator[0] or text[index+2:index+3] == operator[0]):
                                continue
                            positions.append((index, operator))
            if positions:
                index, operator = positions[-1]
                left, lw = visit(text[:index], depth+1)
                if operator in ('<<','>>'):
                    distance = text[index+2:].strip()
                    if not re.fullmatch(r'\d+', distance) or int(distance) > 4096:
                        raise ValueError('unsupported shift distance')
                    value = left << int(distance) if operator == '<<' else left >> int(distance)
                    return value & ((1 << lw)-1), lw
                right, rw = visit(text[index+1:], depth+1)
                value = {'|': lambda: left | right, '^': lambda: left ^ right,
                         '&': lambda: left & right}[operator]()
                return value, max(lw,rw)
        if text.startswith('~'):
            value, width = visit(text[1:],depth+1)
            return (~value) & ((1 << width)-1), width
        if text.startswith('{') and text.endswith('}'):
            inner=text[1:-1]; parts=[]; start=0; nesting=0
            for i, char in enumerate(inner):
                nesting += (char == '{') - (char == '}')
                if nesting < 0:
                    raise ValueError('unbalanced concatenation')
                if char == ',' and nesting == 0:
                    parts.append(inner[start:i]); start=i+1
            if nesting:
                raise ValueError('unbalanced concatenation')
            parts.append(inner[start:])
            if len(parts) < 2:
                raise ValueError('replication or unknown concatenation')
            value=0; width=0
            for part in parts:
                word, size=visit(part,depth+1)
                width += size
                if width > 4096:
                    raise ValueError('unbounded concatenation')
                value=(value << size) | word
            return value,width
        match=re.fullmatch(r'(\w+)(?:\[(\d+)(?::(\d+))?\])?',text)
        if match and match[1] in widths:
            name=match[1]; width=widths[name]
            if type(width) is not int or not 1 <= width <= 4096 or name not in values:
                raise ValueError('missing or unbounded operand')
            value=literal(values[name])
            if value >= 1 << width:
                raise ValueError('operand outside declared width')
            if match[2] is None:
                return value,width
            hi=int(match[2]); lo=int(match[3]) if match[3] is not None else hi
            if not 0 <= lo <= hi < width:
                raise ValueError('invalid packed slice')
            return (value >> lo) & ((1 << (hi-lo+1))-1),hi-lo+1
        sized=re.fullmatch(r"(\d+)'[bdho][0-9a-f_]+",text,re.I)
        if sized:
            return literal(text),int(sized[1])
        raise ValueError('unsupported expression')
    try:
        return visit(expression)
    except ValueError:
        from fpga_agent.rtl_frontend import constant_expression
        return constant_expression(expression, widths, {name: literal(value) for name, value in values.items()})


def packed_plan_observations(plan: str) -> tuple[dict, ...]:
    """Describe explicit concatenations; never infer required design equations.

    The compact schema supplies widths, not packed range direction. Calculations
    explicitly assume descending [width-1:0] ranges; failure under that assumption
    is a review obligation, not an automatic rejection of an ascending declaration.
    """
    try:
        card = json.loads(plan)
        if not isinstance(card, dict) or card.get('schema_version') != 1:
            return ()
        widths = {row['name']:row['width'] for key in ('ports','registers')
                  for row in card.get(key,[]) if isinstance(row,dict)
                  and isinstance(row.get('name'),str) and type(row.get('width')) is int
                  and 1 <= row['width'] <= 4096}
    except (ValueError,TypeError,KeyError):
        return ()
    facts=[]
    for key,field in (('registers','update'),('outputs','expression')):
        for row in card.get(key,[]):
            if not isinstance(row,dict) or not isinstance(row.get(field),str):
                continue
            expression = row[field].strip()
            if not expression.startswith('{'):
                fact = expression_observation(expression, widths, target=row.get('name',''))
                if 'calculation_unavailable' not in fact:
                    fact['field'] = field
                    facts.append(fact)
                    if len(facts) >= 6:
                        return tuple(facts)
            for match in re.finditer(r'\{[^{}]{1,2048}\}',row[field]):
                expression=match.group()
                if '=' in expression or ',' not in expression:
                    continue
                operands = list(dict.fromkeys(name for name in re.findall(r'\b[A-Za-z_]\w*\b',expression)
                                              if name in widths))
                values = {name:0 for name in operands}
                fact={'target':row.get('name'),'field':field,'expression':expression,
                      'assumption':'unsigned descending packed operand ranges [width-1:0]; not a public reference answer'}
                try:
                    _,size=packed_value(expression,widths,values)
                    samples=[]
                    for name in operands[:4]:
                        for bit in sorted({0,widths[name]-1}):
                            probe={**values,name:1 << bit}
                            result,_=packed_value(expression,widths,probe)
                            samples.append({'pre_edge_values':probe,'expression_value':result})
                    fact.update(expression_width=size,endpoint_probes=samples)
                except (ValueError,TypeError,KeyError) as error:
                    fact['calculation_unavailable']=str(error)
                facts.append(fact)
                if len(facts)>=6:
                    return tuple(facts)
    return tuple(facts)


def _packing_source_widths(candidate: str) -> tuple[str, dict[str, int]]:
    """Shared conservative declaration parser for observations and conflicts."""
    source = re.sub(r'//[^\n]*|/\*.*?\*/|"(?:\\.|[^"\\])*"', ' ', candidate,
                    flags=re.DOTALL)
    from fpga_agent.rtl_frontend import analyze_interface
    facts = analyze_interface(candidate)
    if facts['status'] == 'parsed':
        return source, facts['signal_widths']
    widths = {}
    ambiguous = set()
    declarations = re.finditer(
        r'\b(?:input|output|inout|wire|reg|logic|bit)\s+'
        r'(?:(?:wire|reg|logic|bit)\s+)?(?P<signed>signed\s+)?'
        r'(?:\[(?P<hi>\d+)\s*:\s*(?P<lo>\d+)\]\s*)?'
        r'(?P<name>[A-Za-z_]\w*)\s*(?P<tail>[,;)=])', source)
    for declaration in declarations:
        name = declaration['name']
        hi, lo = declaration['hi'], declaration['lo']
        if name in widths or declaration['signed'] or (hi is not None and int(lo) != 0):
            ambiguous.add(name)
            continue
        width = int(hi) + 1 if hi is not None else 1
        if 1 <= width <= 256:
            widths[name] = width
    for name in ambiguous:
        widths.pop(name, None)
    # Reuse the interface parser for ANSI inherited declarations (input a,b),
    # rather than guessing the width of b or treating an ordinary spelling as
    # unsupported arithmetic. Signed/noncanonical/parameterized ranges abstain.
    from fpga_agent.rtl_checks import _header_port_contracts, _header_signedness
    headers = list(re.finditer(r'\bmodule\s+[A-Za-z_]\w*\s*\(([^;]*?)\)\s*;', source, re.S))
    if len(headers) == 1 and '=' not in headers[0][1]:
        header = headers[0][1]
        signedness = _header_signedness(header)
        for name, (direction, width, packed_range) in _header_port_contracts(header).items():
            if (name in ambiguous or direction is None or signedness.get(name)
                    or type(width) is not int or not 1 <= width <= 256
                    or (packed_range and not re.fullmatch(r'\[\s*\d+\s*:\s*0\s*\]', packed_range))):
                widths.pop(name, None)
                continue
            if name in widths and widths[name] != width:
                widths.pop(name, None)
            else:
                widths[name] = width
    return source, widths


def packed_repair_observations(candidate: str, proposal: str = '', *, include_current: bool = True) -> tuple[dict, ...]:
    """Explain model-authored packing, never infer or emit required RTL.

    Ambiguous names, signed/ascending ranges and parameterized widths abstain.
    """
    source, widths = _packing_source_widths(candidate)
    ports = [{'name': name, 'width': width} for name, width in widths.items()]
    facts = []
    for assignment in re.finditer(r'\b(?P<name>[A-Za-z_]\w*)\s*(?:<=|=(?!=))\s*'
                                  r'(?P<expression>\{[^;]{1,2048}\})\s*;', source):
        if not include_current:
            break
        if assignment['name'] not in widths:
            continue
        card = {'schema_version': 1, 'ports': ports, 'outputs': [
            {'name': assignment['name'], 'expression': assignment['expression']}]}
        for fact in packed_plan_observations(json.dumps(card)):
            fact['origin'] = 'current model RTL'
            fact['destination_width'] = widths[assignment['name']]
            for probe in fact.get('endpoint_probes', []):
                value = probe['expression_value'] & ((1 << widths[assignment['name']]) - 1)
                probe['destination_bits_set'] = [bit for bit in range(widths[assignment['name']])
                                                 if value & (1 << bit)]
            facts.append(fact)
            if len(facts) >= 4:
                break
        if len(facts) >= 4:
            break
    if proposal:
        card = {'schema_version': 1, 'ports': ports,
                'outputs': [{'name': 'proposed expression', 'expression': proposal[:12000]}]}
        for fact in packed_plan_observations(json.dumps(card))[:2]:
            fact['origin'] = 'model repair proposal; widths from current RTL only'
            facts.append(fact)
    if include_current:
        seen = {fact['expression'] for fact in facts}
        for assignment in re.finditer(r'\b([A-Za-z_]\w*)(?:\[(\d+)\])?\s*(?:<=|=(?!=))\s*([^;\n]{1,2048});', source):
            name, bit, expression = assignment.groups()
            if name not in widths or expression in seen or len(facts) >= 12:
                continue
            fact = expression_observation(expression, widths, target=name)
            if 'calculation_unavailable' in fact:
                continue
            destination_width = 1 if bit is not None else widths[name]
            fact.update(origin='current model RTL', destination_width=destination_width,
                        destination_bit=int(bit) if bit is not None else None)
            facts.append(fact)
            seen.add(expression)
    return tuple(facts)


def expression_observation(expression: str, widths: dict, *, target: str = '') -> dict:
    """Actual expression probes only; no natural-language expected answer."""
    fact = {'target': target, 'expression': expression,
            'assumption': 'unsigned descending packed ranges; pre-edge values for storage'}
    names = sorted(set(re.findall(r'\b[A-Za-z_]\w*\b',expression)) & widths.keys())
    try:
        values = {name:0 for name in names}
        _, width = packed_value(expression,widths,values)
        samples = []
        probes = [values, {name:(1 << widths[name])-1 for name in names}]
        for name in names[:4]:
            for bit in sorted({0,widths[name]//2,widths[name]-1}):
                probes.append({**values,name:1 << bit})
        for probe in probes:
            value, _ = packed_value(expression,widths,probe)
            samples.append({'pre_edge_values':probe,'expression_value':value})
        fact.update(expression_width=width, endpoint_probes=samples,
                    scope='observations, not exhaustive equivalence or semantic acceptance')
    except (ValueError,TypeError,KeyError) as error:
        fact['calculation_unavailable'] = str(error)
    return fact


def index_witness_audit(plan: str, candidate: str, public_prompt: str) -> tuple[dict, ...]:
    """Check model-authored INDEX_CHECK arithmetic, not public interpretation.

    Same marker can live in compact boundary_checks or a prose repair plan.
    Quotes ground the interpretation for independent review; they cannot prove it.
    Invalid/unsupported rows remain unknown, never a candidate failure.
    """
    _, widths = _packing_source_widths(candidate)
    card = None
    try:
        card = json.loads(plan)
        if isinstance(card,dict):
            widths.update({r['name']:r['width'] for key in ('ports','registers')
                for r in card.get(key,[]) if isinstance(r,dict) and isinstance(r.get('name'),str)
                and type(r.get('width')) is int and 1 <= r['width'] <= 256})
            lines = card.get('boundary_checks',[])
        else:
            lines = []
    except (ValueError,TypeError):
        lines = plan.splitlines()
    if not isinstance(lines,list):
        return ({'status':'unknown','reason':'boundary_checks is not a list'},)
    results = []
    for line in lines[:32]:
        if not isinstance(line,dict) and (not isinstance(line,str) or not line.startswith('INDEX_CHECK ')):
            continue
        result = {'status':'unknown', 'scope':'model assertion arithmetic only; not semantic proof'}
        try:
            row = line if isinstance(line,dict) else json.loads(line[len('INDEX_CHECK '):])
            quote = row['spec_quote']
            if not isinstance(quote,str) or len(quote.strip()) < 8 or re.sub(r'\s+',' ',quote).strip() not in re.sub(r'\s+',' ',public_prompt):
                raise ValueError('missing public clause quote')
            expression = row['expression']
            if not isinstance(expression, str) or not expression.strip():
                raise ValueError('expression must be a nonempty string')
            # The witness must exercise an equation actually proposed elsewhere,
            # not manufacture an unrelated expression solely inside its check.
            without_check = plan.replace(line,'') if not isinstance(card,dict) else json.dumps({k:v for k,v in card.items() if k != 'boundary_checks'})
            if re.sub(r'\s+','',expression) not in re.sub(r'\s+','',without_check):
                raise ValueError('expression absent outside the witness')
            value, _ = packed_value(expression,widths,row['values'])
            expected = literal(row['expected'])
            result.update(expression=expression,values=row['values'],computed=value,
                          model_expected=expected,status='arithmetic_consistent')
            if value != expected:
                result.update(status='arithmetic_conflict',message=f'Index witness contradicts proposed expression {expression}: '
                    f'values {row["values"]} evaluate to {value}, but the model claims {expected}. '
                    'Reconcile the public clause, mapping and witness; no replacement RTL is supplied.')
        except (ValueError,TypeError,KeyError,AttributeError) as error:
            result['reason'] = str(error)
        results.append(result)
    return tuple(results) or ({'status':'unknown','reason':'no structured index witness supplied',
                              'scope':'no assertion of semantic correctness'},)


def index_witness_conflicts(plan: str, candidate: str, public_prompt: str) -> tuple[str, ...]:
    return tuple(row['message'] for row in index_witness_audit(plan,candidate,public_prompt)
                 if row['status'] == 'arithmetic_conflict')




def verify_objections(raw: str, plan: str, public_prompt: str) -> tuple[dict, ...]:
    """Verify reviewer-supplied witnesses against a compact plan.

    Required values still come from model interpretation of quoted public text;
    calculating the planned value does NOT prove that interpretation correct.
    """
    try:
        card=json.loads(plan)
        if not isinstance(card,dict) or card.get('schema_version') != 1:
            return ()  # Legacy/noncompact review interface is unchanged.
        verdict=json.loads(raw.strip().removeprefix('```json').removesuffix('```').strip())
    except (ValueError,TypeError):
        return ({'verified':False,'reason':'no complete verdict/card'},)
    if not isinstance(verdict,dict):
        return ({'verified':False,'reason':'verdict must be an object'},)
    if verdict.get('accepted') is True:
        return ()
    witnesses=verdict.get('counterexamples',[])
    if not isinstance(witnesses,list) or not 1 <= len(witnesses) <= 3:
        return ({'verified':False,'reason':'rejection needs one to three concrete public counterexamples'},)
    widths={r.get('name'):r.get('width') for key in ('ports','registers')
            for r in card.get(key,[]) if isinstance(r,dict)}
    strings=[]
    def collect(value):
        if isinstance(value,str): strings.append(value)
        elif isinstance(value,list):
            for v in value: collect(v)
        elif isinstance(value,dict):
            for v in value.values(): collect(v)
    collect(card)
    normalize=lambda text: re.sub(r'\s+','',text)
    results=[]
    for witness in witnesses:
        try:
            if not isinstance(witness,dict): raise ValueError('invalid witness')
            quote=witness.get('spec_quote')
            if not isinstance(quote,str) or len(quote.strip()) < 8 or re.sub(r'\s+',' ',quote).strip() not in re.sub(r'\s+',' ',public_prompt):
                raise ValueError('missing public clause quote')
            expression=witness.get('expression')
            if not isinstance(expression,str) or not any(normalize(expression) in normalize(s) for s in strings):
                raise ValueError('expression absent from the model plan')
            if not isinstance(witness.get('values'),dict): raise ValueError('missing pre-edge values')
            actual,width=packed_value(expression,widths,witness['values'])
            if actual != literal(witness.get('planned')):
                raise ValueError('reviewer miscomputed the planned expression')
            if actual == literal(witness.get('required')):
                raise ValueError('claimed counterexample has no differing result')
            results.append({'verified':True,'expression':expression,'computed_planned':actual,
                            'expression_width':width,'required':witness['required'],
                            'scope':'planned value verified; public interpretation still requires model review'})
        except (ValueError,TypeError,KeyError) as error:
            results.append({'verified':False,'reason':str(error)})
    return tuple(results)
