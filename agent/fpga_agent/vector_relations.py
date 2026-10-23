"""Typed vector behavior -> bounded histories, never design RTL or a prose router.

The reader supplies semantics, the interface supplies widths/physical indices.
Valid schema/quotes are NOT semantic confirmation. All histories stay advisory.
"""
from __future__ import annotations

import itertools


KINDS = {'vector_modes', 'sticky_event', 'enabled_slices', 'galois_feedback',
         'cell_update', 'priority_encode'}

def vector_schema(contract):
    """Prune unrelated forms by interface shape, not behavior keywords.

    Each offered form repeats the COMPLETE roles/fields. Implicit inheritance
    made real readers omit clock/reset/priority, so don't use it as a protocol.
    """
    inputs=[p for p in contract.ports if p.direction=='input']
    outputs=[p for p in contract.ports if p.direction=='output']
    if len(outputs)!=1 or any(not p.width_known or not 1<=p.width<=512 for p in contract.ports):return ''
    if not contract.clock_ports and len(inputs)==1:
        return ('When the public behavior selects a set-bit index, return a complete behavior_relations entry with kind="priority_encode", '
            'signals={data:input_name,output:output_name}; parameters={direction:"lowest|highest",'
            'empty:integer_or_null,index_origin:"physical|zero_based"}. Select the minimum/maximum numeric asserted-bit index; '
            'null omits the unspecified empty-input case. No conventional port names or default zero.\n') if len(inputs)==1 else ''
    if len(contract.clock_ports)>1 or not any(p.width==1 for p in inputs):return ''
    data=[p for p in inputs if p.name not in contract.clock_ports+contract.reset_ports]
    n=outputs[0].width;words=[p for p in data if p.width==n]
    forms=[]
    forms.append('For reset_value in the vector relations below, use an explicit value representation: '
        '{encoding:"whole_value",value:integer} for a numeric value of the complete output, or '
        '{encoding:"bit_fill",value:0|1} when the specification assigns the same bit to every output bit. '
        'Do not calculate a replicated mask yourself or substitute the number of bits as the value. '
        'The framework expands bit_fill using the current public output width. '
        'Choosing an encoding still requires public semantic evidence; it is not inferred from a family name. '
        'Whole-vector numeric 1 is distinct from replicating a one-bit value to every bit. '
        'When the public text states "set/reset to 1" for a multi-bit vector without words like "all bits", "every bit" or replication, '
        'it means numeric integer 1 ({encoding:"whole_value", value:1}), NOT bit_fill. '
        'Include the excerpt specifying the reset DATA VALUE in this entry\'s quotes, not just the reset event/polarity. '
        'Do not replace a stated value with a conventional zero reset; if the value is unresolved, abstain.')
    controls=[p for p in data if p not in words]
    if words and controls:
        forms += [
            'vector_modes: signals={clock:clock_name,output:output_name,load:load_control,data:word_input,selector:mode_control}; '
            'parameters={event:{clock_edge:"posedge|negedge"},priority:["load","update"],load_active:0|1,modes:[{code:integer,operation:"hold|rotate_left|rotate_right|logical_left|logical_right|arithmetic_right",distance:integer}]}. '
            'Include ALL selector codes once. hold distance=0; other distances positive. '
            'Directions refer to packed numeric significance: left moves bits toward MORE significant positions; '
            'right moves toward LESS significant positions, independently of ascending/descending physical index labels. '
            'Rotation wraps outgoing bits; logical shifts insert zero; arithmetic_right copies the old most significant bit. '
            'Omit load/data/load_active together when no load exists; omit selector for one unconditional code=0 mode. '
            'With load, load_expression is REQUIRED: a bounded value expression over the actual public data port only, '
            'evaluated at output width. Write the data port itself for unchanged loading; never omit a changed expression. '
            'Loading is a separate priority branch, NOT an operation in modes: when the load control equals load_active, '
            'the next word is load_expression. modes describes ONLY the remaining update branch. '
            'Conditional replacement with otherwise HOLD is representable without a selector: one code=0 hold mode, distance=0. '
            'If loading behavior is unresolved, abstain on this relation instead of inserting textbook loading.',
            'cell_update: signals={clock:clock_name,output:output_name,load:load_control,data:word_input}; '
            'parameters={event:{clock_edge:"posedge|negedge"},priority:["load","update"],load_active:0|1,table:[8 output bits for 000..111],boundary:"zero|one|wrap"}. '
            'Table input order is greater-significance neighbor, center, lesser-significance neighbor. '
            'Bind diagram orientation from the public text, never infer from a rule number. '
            'With load, load_expression is REQUIRED, including the bare data port for unchanged loading.'
        ]
        if any(p not in words and p.width>=1 and n%p.width==0 for p in data):
            forms.append('enabled_slices: signals={clock:clock_name,data:word_input,enable:lane_control,output:output_name}; '
                'parameters={event:{clock_edge:"posedge|negedge"},priority:["update"],slice_width:integer,enable_value:0|1,lane_order:[physical enable indices]}. '
                'lane_order lists enable indices for output slices from least to most significant. '
                'Each listed enable bit updates that slice from matching packed data, otherwise HOLD; not a whole-word selector.')
            if contract.reset_ports:
                forms[-1] += (' With reset, ALSO include signals.reset and parameters.reset_value; '
                    'event includes reset_style and reset_polarity; priority=["reset","update"]. '
                    'The byte/lane enable mapping and a synchronous or asynchronous reset CAN coexist in this schema.')
    if words and len(inputs)>=3:
        forms.append('sticky_event: signals={clock:clock_name,reset:reset_name,data:word_input,output:output_name}; '
            'parameters={event:{clock_edge:"posedge|negedge",reset_style:"synchronous|asynchronous",reset_polarity:"active_high|active_low"},'
            'priority:["reset","update"],reset_value:value_representation,from:0|1,to:0|1,history_reset:"sample|zero|one|preserve|unspecified"}. '
            'from is the PREVIOUS sampled INPUT bit level; to is the CURRENT sampled INPUT bit level, not the stored flag value. '
            'Accumulate per-bit sampled transitions until reset. Output reset does NOT imply input-history reset. '
            'Unspecified history IS representable: use unspecified, the executor omits unknown expectations.')
    if not words and len(inputs)<=2:
        forms.append('galois_feedback: signals={clock:clock_name,reset:reset_name,output:output_name}; '
            'parameters={event:{clock_edge:"posedge|negedge",reset_style:"synchronous|asynchronous",reset_polarity:"active_high|active_low"},'
            'priority:["reset","update"],reset_value:value_representation,direction:"left|right",taps:[physical destination indices]}. '
            'Zero-fill shift then XOR the OLD shifted-out endpoint into these destinations. Not Fibonacci feedback. '
            'Translate public one-based tap labels only if their convention is established.')
    if not forms:return ''
    return ('VECTOR RELATIONS ONLY: Extract ONE complete {kind,signals,parameters,quotes} from these vector forms when applicable. '
        'The role names clock/reset/output and all required parameters MUST occur INSIDE the entry, '
        'not only in prose/requirements. Every interface port must be accounted for. '
        'Do not claim extracted with behavior_relations:[].\n'+'\n'.join(forms)+'\n'
        'kind must be EXACTLY a listed schema name, not a newly invented name for similar behavior. '
        'load_active is the BINARY LOGIC LEVEL of the load CONTROL that causes loading; it is NOT the data being loaded. '
        'For an explicit load control, supply integer 0 or 1, never null or "data". '
        'OPERATOR DEFINITIONS: packed position 0 is the least significant bit, independent of physical index labels. '
        'For right-moving operations, NEW position i reads OLD position i+distance; for left-moving operations it reads i-distance. '
        'Rotation wraps that source modulo the word width. Logical shifts fill out-of-range sources with zero; '
        'arithmetic_right fills them with the OLD most significant bit. Choose by this source/destination relation, '
        'not by diagram orientation or a familiar shift label. These are definitions of the executable protocol, not a proposed answer. '
        'For optional reset add signals.reset and parameters.reset_value and insert "reset" into priority in the publicly specified order. '
        'For optional scalar enable add signals.enable and parameters.enable_value; inactive means HOLD for updates, not load/reset. '
        'priority lists all present reset/load branches followed by update, in stated order; never guess a conflict priority. '
        'For the vector kinds listed in THIS section only, every sequential entry must include parameters.event={clock_edge:"posedge|negedge",'
        'reset_style:"synchronous|asynchronous",reset_polarity:"active_high|active_low"}, omitting reset fields only when there is no reset. '
        'Extract these from the public event/reset clauses; never invent a default edge or polarity. '
        'Public clock edge and reset style/polarity must be established. Unknown initial state is not zero. '
        'These vector field rules do not apply to counter, state_machine or other independently defined kinds. '
        'The reader describes behavior, not tests or RTL. Missing/ambiguous prerequisites mean uncertain or not_representable, not guesses. '
        'END VECTOR RELATIONS.\n')


def _indices(port):
    import re
    if port.packed_range:
        m = re.fullmatch(r'\[\s*(-?\d+)\s*:\s*(-?\d+)\s*\]', port.packed_range)
        if not m:
            raise ValueError('unsupported packed range')
        left, right = map(int, m.groups())
        return tuple(range(right, left + (1 if left >= right else -1), 1 if left >= right else -1))
    return tuple(range(port.width))


def vector_contract(signals, parameters, contract):
    """Bind advisory event roles without overriding an established event fact."""
    from dataclasses import replace
    if 'clock' not in signals:return contract
    event=parameters.get('event',{})
    allowed={'clock_edge'} | ({'reset_style','reset_polarity'} if 'reset' in signals else set())
    if not isinstance(event,dict) or set(event)-allowed:
        raise ValueError('invalid event packet')
    updates={'clock_ports':(signals['clock'],),'reset_ports':((signals['reset'],) if 'reset' in signals else ())}
    for role in ('clock','reset'):
        established=getattr(contract,role+'_ports')
        if established and established!=updates[role+'_ports']:
            raise ValueError('event role conflicts with public interface facts')
    domains={'clock_edge':{'posedge','negedge'},'reset_style':{'synchronous','asynchronous'},'reset_polarity':{'active_high','active_low'}}
    for field in allowed:
        known=getattr(contract,field);proposed=event.get(field)
        if proposed is not None and (proposed not in domains[field] or known is not None and proposed!=known):
            raise ValueError('event interpretation conflicts with public evidence')
        updates[field]=proposed if proposed is not None else known
    return replace(contract,**updates)


def _compile_load_expression(signals, parameters, contract):
    from dataclasses import replace
    from fpga_agent.expression_relations import compile_expressions
    pure=replace(contract,ports=tuple(p for p in contract.ports if p.name in
        {signals['data'],signals['output']}),clock_ports=(),reset_ports=())
    expressions={signals['output']:parameters['load_expression']}
    return expressions,compile_expressions(expressions,pure)


def validate_vector(kind, signals, p, contract):
    contract=vector_contract(signals,p,contract)
    ports = {port.name: port for port in contract.ports}
    s = signals
    if kind not in KINDS or set(s) - {'clock','reset','load','data','selector','enable','output'}:
        raise ValueError('unsupported vector roles')
    if set(s.values()) != set(ports) or 'output' not in s:
        raise ValueError('vector relation must account for the complete interface')
    if any(not port.width_known or not 1 <= port.width <= 512 for port in ports.values()):
        raise ValueError('unsupported vector widths')
    if any(port.direction != ('output' if role == 'output' else 'input') for role, name in s.items() for port in [ports[name]]):
        raise ValueError('incorrect vector role direction')
    n = ports[s['output']].width
    mask = (1 << n) - 1
    def bit(key):
        if type(p.get(key)) is not int or p[key] not in (0, 1):
            raise ValueError('explicit binary control value required: '+key)
    if kind == 'priority_encode':
        if (set(s) != {'data','output'} or set(p) != {'direction','empty','index_origin'}
                or p['direction'] not in {'lowest','highest'} or p['index_origin'] not in {'physical','zero_based'}
                or contract.clock_ports or contract.reset_ports):
            raise ValueError('unsupported priority relation')
        indices = _indices(ports[s['data']]) if p['index_origin'] == 'physical' else range(ports[s['data']].width)
        if any(not 0 <= i <= mask for i in indices):
            raise ValueError('priority indices do not fit output')
        if p['empty'] is not None and (type(p['empty']) is not int or not 0 <= p['empty'] <= mask):
            raise ValueError('invalid empty-input value')
        return
    if ('clock' not in s or tuple(contract.clock_ports) != (s['clock'],)
            or contract.clock_edge not in {'posedge','negedge'} or ports[s['clock']].width != 1):
        raise ValueError('public sampling edge not established')
    if tuple(contract.reset_ports) != ((s['reset'],) if 'reset' in s else ()):
        raise ValueError('unmodeled reset')
    common = {'priority'} | ({'event'} if 'event' in p else set())
    if 'reset' in s:
        common.add('reset_value')
        if (ports[s['reset']].width != 1 or contract.reset_style not in {'synchronous','asynchronous'}
                or contract.reset_polarity not in {'active_high','active_low'}
                or type(p.get('reset_value')) is not int or not 0 <= p['reset_value'] <= mask):
            raise ValueError('explicit reset semantics required')
    if 'load' in s:
        common.add('load_active'); bit('load_active')
        if 'data' not in s or ports[s['load']].width != 1:
            raise ValueError('load needs scalar control and data')
        if 'load_expression' in p:
            if kind not in {'vector_modes','cell_update'}:raise ValueError('unsupported load expression owner')
            common.add('load_expression')
            _compile_load_expression(s,p,contract)
    if 'enable' in s:
        common.add('enable_value'); bit('enable_value')
        if kind != 'enabled_slices' and ports[s['enable']].width != 1:
            raise ValueError('whole-word enable must be scalar')
    branches = [role for role in ('reset','load') if role in s] + ['update']
    if (not isinstance(p.get('priority'), list) or len(p['priority']) != len(branches)
            or set(p['priority']) != set(branches) or p['priority'][-1] != 'update'):
        raise ValueError('explicit control priority required')
    if 'data' in s and ports[s['data']].width != n:
        raise ValueError('data/output width mismatch')
    required = {
        'vector_modes': {'modes'}, 'sticky_event': {'from','to','history_reset'},
        'enabled_slices': {'slice_width','lane_order'}, 'galois_feedback': {'direction','taps'},
        'cell_update': {'table','boundary'},
    }[kind]
    if set(p) != common | required:
        raise ValueError('missing or unsupported vector parameters')
    allowed = {'clock','reset','output','load','enable'}
    if kind in {'vector_modes','cell_update'} and 'load' in s:
        allowed.add('data')
    if kind == 'vector_modes':
        allowed.add('selector')
        width = ports[s['selector']].width if 'selector' in s else 0
        modes = p['modes']
        if width > 4 or not isinstance(modes, list) or len(modes) != 1 << width:
            raise ValueError('complete bounded selector domain required')
        codes = set()
        for mode in modes:
            if not isinstance(mode, dict) or set(mode) != {'code','operation','distance'}:
                raise ValueError('invalid vector mode')
            code, op, distance = (mode[k] for k in ('code','operation','distance'))
            if (type(code) is not int or not 0 <= code < 1 << width or code in codes
                    or op not in {'hold','rotate_left','rotate_right','logical_left','logical_right','arithmetic_right'}
                    or type(distance) is not int or not 0 <= distance <= 512
                    or (op == 'hold') != (distance == 0)):
                raise ValueError('invalid or duplicate mode semantics')
            codes.add(code)
    elif kind == 'sticky_event':
        allowed.add('data'); bit('from'); bit('to')
        if ('data' not in s or 'reset' not in s or 'load' in s or 'enable' in s or p['from'] == p['to']
                or p['history_reset'] not in {'sample','zero','one','preserve','unspecified'}):
            raise ValueError('unsupported sampled-event semantics')
        if p['history_reset']=='sample' and contract.reset_style!='synchronous':
            raise ValueError('asynchronous reset does not establish a sampling event')
    elif kind == 'enabled_slices':
        allowed.add('data')
        size = p['slice_width']
        if ('data' not in s or 'enable' not in s or 'load' in s or type(size) is not int
                or size < 1 or ports[s['enable']].width * size != n):
            raise ValueError('enable/slice domain mismatch')
        lanes=p['lane_order']
        if (not isinstance(lanes,list) or any(type(i) is not int for i in lanes)
                or len(lanes)!=ports[s['enable']].width or set(lanes)!=set(_indices(ports[s['enable']]))):
            raise ValueError('explicit physical enable-to-slice bijection required')
    elif kind == 'galois_feedback':
        if (p['direction'] not in {'left','right'} or not isinstance(p['taps'], list) or not p['taps']
                or any(type(i) is not int or i not in _indices(ports[s['output']]) for i in p['taps'])
                or len(set(p['taps'])) != len(p['taps'])):
            raise ValueError('invalid physical feedback destinations')
    elif kind == 'cell_update':
        if (not isinstance(p['table'], list) or len(p['table']) != 8
                or any(type(x) is not int or x not in (0,1) for x in p['table'])
                or p['boundary'] not in {'zero','one','wrap'}):
            raise ValueError('complete oriented cell table and boundary required')
    if set(s) - allowed:
        raise ValueError('unsupported roles for vector operation')
    if not {'reset','load'} & set(s) and kind != 'enabled_slices':
        raise ValueError('no publicly specified way to establish state')


def _update(kind, p, old, data, selector, enable, n, indices, previous, enable_indices=()):
    mask = (1 << n) - 1
    if kind == 'vector_modes':
        mode = next(m for m in p['modes'] if m['code'] == selector)
        op, d = mode['operation'], mode['distance']
        if op == 'hold': return old
        if op.startswith('rotate'):
            d %= n
            return ((old << d) | (old >> (n-d))) & mask if op.endswith('left') else ((old >> d) | (old << (n-d))) & mask
        if op == 'logical_left': return (old << d) & mask
        if op == 'logical_right': return old >> d
        signed = old - (1 << n) if old & (1 << (n-1)) else old
        return (signed >> d) & mask
    if kind == 'enabled_slices':
        result = old; width = p['slice_width']
        for bit in range(n // width):
            control_bit=enable_indices.index(p['lane_order'][bit])
            if (enable >> control_bit) & 1 == p['enable_value']:
                part = ((1 << width)-1) << (bit*width)
                result = (result & ~part) | (data & part)
        return result
    if kind == 'sticky_event':
        event = ((previous if p['from'] else ~previous) & (data if p['to'] else ~data)) & mask
        return old | event
    if kind == 'galois_feedback':
        shifted = old >> 1 if p['direction'] == 'right' else old << 1
        feedback = old & 1 if p['direction'] == 'right' else (old >> (n-1)) & 1
        taps = sum(1 << indices.index(i) for i in p['taps'])
        return (shifted ^ (taps if feedback else 0)) & mask
    result = 0
    for bit in range(n):
        high = ((old >> (bit+1)) & 1) if bit+1 < n else ((old & 1) if p['boundary']=='wrap' else int(p['boundary']=='one'))
        low = ((old >> (bit-1)) & 1) if bit else (((old >> (n-1)) & 1) if p['boundary']=='wrap' else int(p['boundary']=='one'))
        result |= p['table'][4*high+2*((old >> bit)&1)+low] << bit
    return result


def vector_scenarios(relation, contract):
    """Bounded systematic probes; all reset/load/history comes from the relation."""
    from fpga_agent.public_temporal import _step
    s, p, kind = relation.signals, relation.parameters, relation.kind
    contract=vector_contract(s,p,contract)
    ports = {port.name: port for port in contract.ports}
    n = ports[s['output']].width; mask = (1 << n)-1
    # Quote remains one exact excerpt per assertion. Full excerpts stay in the
    # relation artifact/review packet, rather than a non-public concatenation.
    quote = relation.quotes[0]
    if kind == 'priority_encode':
        size = ports[s['data']].width; indices = _indices(ports[s['data']])
        probes = list(dict.fromkeys([0, (1 << size)-1, *[1 << i for i in range(size)],
                                    *[(1 << i)|1 for i in range(1,size)]]))
        traces = []
        for group in range(3):
            steps = []
            for value in probes[group*24:(group+1)*24]:
                active = [i for i in range(size) if value >> i & 1]
                labels = [indices[i] if p['index_origin']=='physical' else i for i in active]
                answer = (min(labels) if p['direction']=='lowest' else max(labels)) if labels else p['empty']
                steps.append(_step({s['data']:value}, 'settled', 0,
                                   {} if answer is None else {s['output']:answer}, quote))
            if steps: traces.append(dict(name=f'priority_{group}',steps=steps))
        return dict(schema_version=1,supported=True,traces=traces,limitations=['Bounded single/multiple-active probes; not exhaustive or semantic proof.'])
    base = {port.name:0 for port in contract.ports if port.direction=='input' and port.name != s['clock']}
    active_reset = int(contract.reset_polarity=='active_high')
    if 'reset' in s: base[s['reset']] = 1-active_reset
    if 'load' in s: base[s['load']] = 1-p['load_active']
    if 'enable' in s: base[s['enable']] = p['enable_value'] if kind != 'enabled_slices' else ((1 << ports[s['enable']].width)-1 if p['enable_value'] else 0)
    modes = range(1 << ports[s['selector']].width) if 'selector' in s else (0,)
    patterns = list(dict.fromkeys([0, mask, 0x96 & mask, 1, 1 << (n-1), mask ^ 1]))
    load_compiled=_compile_load_expression(s,p,contract) if 'load_expression' in p else None
    def load_value(data):
        if load_compiled is None:return data
        from fpga_agent.expression_relations import expected_values
        expressions,compiled=load_compiled
        return expected_values(expressions,{s['data']:data},compiled)[s['output']]
    controls = list(itertools.product(modes, patterns))
    if kind=='vector_modes':
        # Visit every selector before spending the finite driver budget on
        # additional data patterns. Mode-major products silently starved the
        # last selectors when the domain had more than a few entries.
        controls=[(mode,pattern) for pattern in (mask ^ 1 if n>1 else mask,0x29 & mask) for mode in modes]
    traces = []
    for group in range(3):
        steps = []; old = 0; known = False; previous = None
        def emit(drive, expect=None, phase='edge'):
            steps.append(_step(drive,phase,0 if phase=='settled' else 1,expect,quote))
        if 'reset' in s:
            drive = dict(base); drive[s['reset']] = active_reset
            if kind=='sticky_event':drive[s['data']]=mask if group%2 else 0
            old = p['reset_value']; known = True
            emit(drive,{s['output']:old},'settled' if contract.reset_style=='asynchronous' else 'edge')
            if kind == 'sticky_event':
                previous = {'sample':drive[s['data']],'zero':0,'one':mask}.get(p['history_reset'])
        if 'load' in s:
            drive = dict(base); drive[s['load']] = p['load_active']; drive[s['data']] = patterns[(group+2)%len(patterns)]
            old = load_value(drive[s['data']]); known = True; emit(drive,{s['output']:old})
        if kind == 'enabled_slices' and not known:
            drive = dict(base); drive[s['data']] = patterns[(group+2)%len(patterns)]
            old = drive[s['data']]; known = True; emit(drive,{s['output']:old})
        # Each trace keeps its own initialization. Never split a state history
        # into chunks without resetting/reloading the expected state.
        probes = controls[group::3]
        if kind in {'galois_feedback','cell_update','sticky_event','enabled_slices'}:
            probes = probes * 3
        for selector, data in probes:
            if len(steps) >= 21: break
            if kind=='sticky_event' and len(steps)==10:
                # Exercise reset with a nonzero input history, independently
                # of output reset. Unknown history policy stays unknown.
                reset_drive=dict(base);reset_drive[s['reset']]=active_reset;reset_drive[s['data']]=mask
                old=p['reset_value'];known=True
                emit(reset_drive,{s['output']:old},'settled' if contract.reset_style=='asynchronous' else 'edge')
                previous={'sample':mask,'zero':0,'one':mask,'preserve':previous}.get(p['history_reset'])
            drive = dict(base)
            if 'selector' in s: drive[s['selector']] = selector
            if 'data' in s: drive[s['data']] = data
            if kind=='vector_modes' and 'load' in s:
                # Re-establish a discriminating word for EACH mode; otherwise
                # preceding zero-fill shifts can hide arithmetic/logic errors.
                preload=dict(drive);preload[s['load']]=p['load_active']
                old=load_value(data);known=True;emit(preload,{s['output']:old})
            if 'enable' in s:
                w = ports[s['enable']].width
                drive[s['enable']] = (len(steps) % (1 << min(w,4))) if kind=='enabled_slices' else (len(steps) % 2)
            if kind == 'sticky_event' and previous is None:
                # Unknown history can set an unknown subset. All-one saturation
                # can recover knowledge; otherwise omit, never manufacture q=0.
                if (p['to']==1 and data==0) or (p['to']==0 and data==mask):
                    pass  # no bit can have the requested event
                else: known = old == mask
            else:
                if not ('enable' in s and kind!='enabled_slices' and drive[s['enable']]!=p['enable_value']):
                    new = _update(kind,p,old,data,selector,drive.get(s.get('enable'),0),n,_indices(ports[s['output']]),previous or 0,
                                  _indices(ports[s['enable']]) if 'enable' in s else ())
                    if kind == 'sticky_event' and not known and new==mask: known=True
                    old = new
            previous = data
            emit(drive,{s['output']:old} if known else {})
        traces.append(dict(name=f'{kind}_{group}',steps=steps))
    return dict(schema_version=1,supported=True,traces=traces,limitations=['Bounded reset/load/mode/data histories; omitted unknown history and unvisited domains are not proven.'])
