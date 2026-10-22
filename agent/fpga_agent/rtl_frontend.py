"""Offline slang frontend: typed interface facts, not a behavioral oracle.

Native objects never escape this adapter. Failure / unsupported types abstain;
Vivado is still the acceptance authority. No includes or disk source discovery.
"""
from __future__ import annotations

from functools import lru_cache
import re

FRONTEND_VERSION = "12.0.0"


def _syntax_text(node):
    """Print native syntax without comment trivia, preserving token spacing."""
    import pyslang as slang
    return slang.syntax.SyntaxPrinter().setIncludeComments(False).print(node).str().strip()


@lru_cache(maxsize=16)
def finite_next_state(source, top, control, output, clock, reset, edge):
    """Evaluate a restricted, pure next-state cone with native SV constants.

    Not a general RTL interpreter or reset proof. Only one bounded case-based
    next-state process, its state register, and a pure Moore output qualify.
    Unsupported procedural effects, incomplete paths and private dependencies
    abstain. Native syntax, symbols, widths and expression semantics are reused.
    """
    try:
        import pyslang as slang
        if slang.__version__ != FRONTEND_VERSION or len(source) > 65536 or '`' in source:
            return None
        options = slang.Bag()
        limits = slang.ast.CompilationOptions()
        limits.maxGenerateSteps = 4096
        limits.maxConstexprSteps = 4096
        limits.maxConstantSize = 4096
        limits.errorLimit = 32
        options.compilationOptions = limits
        tree = slang.syntax.SyntaxTree.fromText(source)
        compilation = slang.ast.Compilation(options)
        compilation.addSyntaxTree(tree)
        if any(d.isError() for d in compilation.getAllDiagnostics()):
            return None
        roots = [x for x in compilation.getRoot().topInstances if x.name == top]
        if len(roots) != 1:
            return None
        body = roots[0].body
        syntax_text = _syntax_text
        clean_source = syntax_text(body.syntax)
        nodes = []
        body.syntax.visit(lambda n: nodes.append(n))
        cases = [n for n in nodes if n.kind.name == 'CaseStatement']
        candidates = []
        for case in cases:
            state = syntax_text(case.expr)
            if not re.fullmatch(r'[A-Za-z_]\w*', state):
                continue
            block = case.parent
            while block is not None and block.kind.name not in ('AlwaysCombBlock', 'AlwaysBlock', 'ModuleDeclaration'):
                block = block.parent
            if block is None or block.kind.name not in ('AlwaysCombBlock', 'AlwaysBlock'):
                continue
            if block.kind.name == 'AlwaysBlock' and not re.match(r'\s*always\s*@\s*(?:\*|\(\s*\*\s*\))', syntax_text(block)):
                continue
            assignments = []
            block.visit(lambda n: assignments.append(n) if n.kind.name.endswith('AssignmentExpression') else None)
            destinations = {syntax_text(n.left) for n in assignments}
            if len(destinations) != 1 or not assignments:
                continue
            next_name = next(iter(destinations))
            if (next_name == state or not re.fullmatch(r'[A-Za-z_]\w*', next_name)
                    or any(n.kind.name != 'AssignmentExpression' or n.operatorToken.kind.name != 'Equals' for n in assignments)):
                continue
            if not any(n.kind.name == 'NonblockingAssignmentExpression'
                       and syntax_text(n.left) == state and syntax_text(n.right) == next_name
                       for n in nodes):
                continue
            candidates.append((case, block, state, next_name, assignments))
        if len(candidates) != 1:
            return None
        case, block, state, next_name, assignments = candidates[0]
        symbols = {name:body.find(name) for name in (state, next_name, control, output)}
        if any(v is None for v in symbols.values()):
            return None
        widths = {name:v.type.bitWidth for name,v in symbols.items()}
        if (widths[state] != widths[next_name] or not 1 <= widths[state] <= 8 or widths[control] != 1 or widths[output] != 1
                or any(v.type.isSigned for v in symbols.values())
                or any(re.search(rf'\b{re.escape(name)}\s*\[', clean_source) for name in symbols)):
            return None
        constants = {}
        for name in set(re.findall(r'\b[A-Za-z_]\w*\b', clean_source)):
            symbol = body.find(name)
            if symbol is not None and symbol.kind.name in ('EnumValue', 'Parameter'):
                if symbol.value.hasUnknown():
                    return None
                constants[name] = dict(width=symbol.type.bitWidth, signed=symbol.type.isSigned,
                    value=int(symbol.value.value) & ((1 << symbol.type.bitWidth)-1))
        # Establish unique state ownership. Only reset-dependent guards may
        # select a constant instead of the ordinary next-state register value.
        state_writes = [n for n in nodes if n.kind.name.endswith('AssignmentExpression') and syntax_text(n.left) == state]
        if not state_writes:
            return None
        registers, next_writes = set(), 0
        for write in state_writes:
            if write.kind.name != 'NonblockingAssignmentExpression':
                return None
            parent = write.parent
            while parent is not None and parent.kind.name not in ('AlwaysFFBlock', 'AlwaysBlock', 'ModuleDeclaration'):
                if parent.kind.name in ('ForLoopStatement', 'CaseStatement', 'WhileLoopStatement'):
                    return None
                if parent.kind.name == 'ConditionalStatement':
                    predicate = re.sub(r"\b\d+'[sS]?[bBoOdDhH][0-9a-fA-F_xXzZ?]+|'[01xXzZ]", ' ', syntax_text(parent.predicate))
                    names = set(re.findall(r'\b[A-Za-z_]\w*\b', predicate))
                    # The actual public reset name is supplied by the caller's
                    # cone eligibility below, not inferred from spelling here.
                    if not names <= ({reset} | set(constants)):
                        return None
                parent = parent.parent
            if parent is None or parent.kind.name == 'ModuleDeclaration':
                return None
            if not re.search(rf'\b{edge}\s+{re.escape(clock)}\b', syntax_text(parent)):
                return None
            registers.add(parent.sourceRange.start.offset)
            if syntax_text(write.right) == next_name:
                next_writes += 1
            elif syntax_text(write.right) not in constants:
                return None
        if len(registers) != 1 or next_writes != 1:
            return None
        all_next_writes = [n for n in nodes if n.kind.name.endswith('AssignmentExpression') and syntax_text(n.left) == next_name]
        if len(all_next_writes) != len([n for n in assignments if syntax_text(n.left) == next_name]):
            return None
        out_writes = [n for n in nodes if n.kind.name.endswith('AssignmentExpression') and syntax_text(n.left) == output]
        if not out_writes:
            return None
        out_expression, out_block = None, None
        if len(out_writes) == 1 and out_writes[0].parent.kind.name == 'ContinuousAssign':
            out_expression = syntax_text(out_writes[0].right)
        else:
            owners = {}
            for write in out_writes:
                if write.kind.name != 'AssignmentExpression' or write.operatorToken.kind.name != 'Equals':
                    return None
                owner = write.parent
                while owner is not None and owner.kind.name not in ('AlwaysCombBlock', 'AlwaysBlock', 'ModuleDeclaration'):
                    owner = owner.parent
                if owner is None or owner.kind.name == 'ModuleDeclaration':
                    return None
                if owner.kind.name == 'AlwaysBlock' and not re.match(r'\s*always\s*@\s*(?:\*|\(\s*\*\s*\))', syntax_text(owner)):
                    return None
                owners[owner.sourceRange.start.offset] = owner
            if len(owners) != 1:
                return None
            out_block = next(iter(owners.values()))
            writes = []
            out_block.visit(lambda n: writes.append(n) if n.kind.name.endswith('AssignmentExpression') else None)
            if any(n.kind.name != 'AssignmentExpression' or n.operatorToken.kind.name != 'Equals'
                   or syntax_text(n.left) != output for n in writes):
                return None
        def evaluate(expression, env, width=None):
            return constant_expression(expression, widths, env, context_width=width, constants=constants)[0]
        labels = []
        for item in case.items:
            if item.kind.name == 'StandardCaseItem':
                labels.extend(evaluate(syntax_text(expr), {}, widths[state]) for expr in item.expressions if expr.kind.name != 'Comma')
            elif item.kind.name != 'DefaultCaseItem':
                return None
        if not 2 <= len(labels) <= 8 or len(set(labels)) != len(labels):
            return None
        def execute(node, env, destination):
            kind = node.kind.name
            if kind == 'SequentialBlockStatement':
                for child in node.items:
                    execute(child, env, destination)
            elif kind == 'ExpressionStatement' and node.expr.kind.name == 'AssignmentExpression':
                if syntax_text(node.expr.left) != destination or node.expr.operatorToken.kind.name != 'Equals':
                    raise ValueError('side effect')
                env[destination] = evaluate(syntax_text(node.expr.right), env, widths[destination])
            elif kind == 'ConditionalStatement':
                if evaluate(syntax_text(node.predicate), env):
                    execute(node.statement, env, destination)
                elif node.elseClause is not None:
                    execute(node.elseClause.clause, env, destination)
            elif kind == 'TimingControlStatement' and re.fullmatch(r'@\s*(?:\*|\(\s*\*\s*\))', syntax_text(node.timingControl)):
                execute(node.statement, env, destination)
            elif (kind == 'CaseStatement' and node.caseKeyword.kind.name == 'CaseKeyword'
                  and node.matchesOrInside.kind.name == 'Unknown' and syntax_text(node.expr) == state):
                value = evaluate(syntax_text(node.expr), env)
                matches, default = [], None
                for item in node.items:
                    if item.kind.name == 'DefaultCaseItem':
                        default = item.clause
                    elif any(evaluate(syntax_text(expr), env, widths[state]) == value for expr in item.expressions if expr.kind.name != 'Comma'):
                        matches.append(item.clause)
                if len(matches) > 1:
                    raise ValueError('overlapping case')
                chosen = matches[0] if matches else default
                if chosen is not None:
                    execute(chosen, env, destination)
            elif kind != 'EmptyStatement':
                raise ValueError('unsupported statement')
        states = {}
        for code in labels:
            values = []
            for bit in (0, 1):
                env = {state:code, control:bit}
                execute(block.statement, env, next_name)
                if next_name not in env:
                    return None
                values.append(env[next_name])
            outputs = []
            for bit in (0, 1):
                env = {state:code, control:bit}
                if out_block is not None:
                    execute(out_block.statement, env, output)
                    if output not in env:
                        return None
                    outputs.append(env[output])
                else:
                    outputs.append(evaluate(out_expression, env, 1))
            zero, one = outputs
            if zero != one:
                return None
            states[code] = dict(output=zero, next=values)
        return dict(states=states, state_register=state, next_signal=next_name,
                    scope='finite_next_state_and_moore_output_only_reset_not_checked')
    except (ImportError, ValueError, TypeError, AttributeError, RuntimeError, KeyError):
        return None


def relocate_late_declarations(source):
    """Move only uninitialized scalar integer declarations within their own block.

    Caller must have a compile/static declaration-order diagnosis.
    Native source positions are UTF-8 byte offsets, including Unicode comments.
    Uses/shadowing before a declaration, initializers, macros and complex types
    abstain. This is a syntax correction, never functional proof.
    """
    if len(source) > 262144 or '`' in source:
        return None
    try:
        import pyslang as slang
        if slang.__version__ != FRONTEND_VERSION:
            return None
        tree = slang.syntax.SyntaxTree.fromText(source)
        raw = source.encode('utf-8')
        edits = []
        def block(node):
            if node.kind.name != 'SequentialBlockStatement':
                return
            items = list(node.items)
            if not items:
                return
            insertion = items[0].sourceRange.start.offset
            moved = []
            executable = False
            for item in items:
                if item.kind.name != 'DataDeclaration':
                    executable = True
                    continue
                if not executable:
                    continue
                start, end = item.sourceRange.start.offset, item.sourceRange.end.offset
                declaration = raw[start:end].decode('utf-8')
                match = re.fullmatch(r'(?:integer|int)\s+([A-Za-z_]\w*(?:\s*,\s*[A-Za-z_]\w*)*)\s*;', declaration)
                if not match:
                    continue
                names = [n.strip() for n in match[1].split(',')]
                prefix = raw[insertion:start].decode('utf-8')
                if any(re.search(r'\b'+re.escape(name)+r'\b', prefix) for name in names):
                    continue
                moved.append(raw[start:end] + b'\n')
                edits.append((start, end, b''))
            if moved:
                edits.append((insertion, insertion, b''.join(moved)))
        tree.root.visit(block)
        if not edits:
            return None
        for start, end, replacement in sorted(edits, reverse=True):
            raw = raw[:start] + replacement + raw[end:]
        return raw.decode('utf-8')
    except (ImportError, ValueError, TypeError, AttributeError, RuntimeError):
        return None


@lru_cache(maxsize=64)
def _analyze(source: str, top: str) -> dict:
    try:
        import pyslang as slang
    except ImportError:
        return {"status": "unavailable", "reason": "pyslang_not_installed", "ports": []}
    if slang.__version__ != FRONTEND_VERSION:
        return {"status": "unavailable", "reason": "pyslang_version_mismatch", "ports": []}
    # Bound native work on generated/untrusted inputs. Never load local includes.
    if len(source) > 262144:
        return {"status": "unsupported", "reason": "source_size_limit", "ports": []}
    try:
        options = slang.Bag()
        preprocessor = slang.parsing.PreprocessorOptions()
        preprocessor.maxIncludeDepth = 0
        options.preprocessorOptions = preprocessor
        parser = slang.parsing.ParserOptions()
        parser.maxRecursionDepth = 256
        options.parserOptions = parser
        compilation_options = slang.ast.CompilationOptions()
        compilation_options.topModules = {top}
        compilation_options.maxInstanceDepth = 32
        compilation_options.maxGenerateSteps = 4096
        compilation_options.maxConstexprSteps = 10000
        compilation_options.maxConstantSize = 65536
        compilation_options.errorLimit = 32
        options.compilationOptions = compilation_options
        manager = slang.SourceManager()
        tree = slang.syntax.SyntaxTree.fromText(source, manager, options=options)
        compilation = slang.ast.Compilation(options)
        compilation.addSyntaxTree(tree)
        all_diagnostics = list(compilation.getAllDiagnostics())
        diagnostics = []
        for d in all_diagnostics[:32]:
            diagnostics.append(dict(code=str(d.code), error=d.isError(),
                line=manager.getLineNumber(d.location), column=manager.getColumnNumber(d.location),
                message=slang.DiagnosticEngine.reportAll(manager, [d]).strip()[:2000]))
        if any(d.isError() for d in all_diagnostics):
            return {"status": "unsupported", "reason": "native_diagnostics", "ports": [], "diagnostics": diagnostics}
        root = compilation.getRoot()
        matches = [instance for instance in root.topInstances if instance.name == top]
        if len(matches) != 1:
            return {"status": "unsupported", "reason": "top_not_resolved", "ports": [], "diagnostics": diagnostics}
        ports = []
        for port in matches[0].body.portList:
            typ = port.type
            direction = {"In": "input", "Out": "output", "InOut": "inout"}.get(port.direction.name)
            # Unpacked arrays, structs/interfaces and multidimensional packed
            # ports are not flattened into apparently equivalent bit vectors.
            simple = typ.isIntegral and (typ.isScalar or (typ.isPackedArray and typ.elementType.isScalar))
            if typ.isError or not simple or not direction:
                return {"status": "unsupported", "reason": "non_scalar_vector_port", "ports": [], "diagnostics": diagnostics}
            ports.append({"name": port.name, "direction": direction, "width": typ.bitWidth,
                          "signed": typ.isSigned,
                          "packed_range": str(typ.range) if typ.isPackedArray else None})
        # A syntax error may leave plausible partial symbols. Do not let them
        # replace a complete interface; semantic diagnostics remain advisory.
        if any(d.isError() for d in tree.diagnostics):
            return {"status": "unsupported", "reason": "syntax_incomplete", "ports": [], "diagnostics": diagnostics}
        widths = {}
        constants = {}
        initializers = []
        for symbol in matches[0].body:
            if symbol.kind.name == 'Variable' and symbol.initializer is not None:
                initializers.append(symbol.name)
            if symbol.kind.name in ('Parameter', 'EnumValue'):
                typ = symbol.type
                if typ.isIntegral and 1 <= typ.bitWidth <= 4096 and not symbol.value.hasUnknown():
                    constants[symbol.name] = dict(width=typ.bitWidth, signed=typ.isSigned,
                        value=int(symbol.value.value) & ((1 << typ.bitWidth)-1))
            if symbol.kind.name not in ("Port", "Net", "Variable"):
                continue
            typ = symbol.type
            canonical = (typ.isScalar or (typ.isPackedArray and typ.elementType.isScalar
                         and str(typ.range) == f"[{typ.bitWidth-1}:0]"))
            if canonical and not typ.isSigned and 1 <= typ.bitWidth <= 256:
                widths[symbol.name] = typ.bitWidth
        assignments = []
        scoped_declarations = []
        def assignment(node):
            if node.kind.name == 'Declarator':
                parent = node.parent
                while parent is not None and parent.kind.name != 'ModuleDeclaration':
                    if parent.kind.name in ('SequentialBlockStatement', 'FunctionDeclaration',
                                            'TaskDeclaration', 'GenerateBlock'):
                        scoped_declarations.append(True)
                        break
                    parent = parent.parent
            if node.kind.name in ("AssignmentExpression", "NonblockingAssignmentExpression"):
                guards, timing, supported, initial = [], None, True, False
                child, parent = node, node.parent
                while parent is not None and parent.kind.name != 'ModuleDeclaration':
                    kind = parent.kind.name
                    if kind == 'ConditionalStatement':
                        guards.append(dict(expression=_syntax_text(parent.predicate),
                                           truth=child.kind.name != 'ElseClause'))
                    elif kind == 'TimingControlStatement':
                        timing = _syntax_text(parent.timingControl)
                    elif kind == 'InitialBlock':
                        initial = True
                    elif kind in ('CaseStatement', 'ForLoopStatement', 'ForeachLoopStatement',
                                  'WhileLoopStatement', 'RepeatLoopStatement'):
                        supported = False
                    child, parent = parent, parent.parent
                assignments.append({"destination": _syntax_text(node.left),
                                    "expression": _syntax_text(node.right),
                                    "guards": guards, "timing": timing,
                                    "initial_block": initial,
                                    "context_supported": supported})
        # Syntax traversal does not execute procedural code or infer guards.
        matches[0].body.syntax.visit(assignment)
        if scoped_declarations or len(assignments) > 32:
            # A flattened top-level constant map cannot resolve shadowed local
            # declarations or establish unique drivers from a truncated list.
            # Keep interface facts, but abstain from arithmetic grounding.
            for item in assignments:
                item['context_supported'] = False
        return {"status": "parsed", "backend": "pyslang", "version": slang.__version__,
                "ports": ports, "signal_widths": widths, "constants": constants,
                "declaration_initializers": initializers,
                "assignments": assignments[:32],
                "diagnostics": diagnostics, "behavioral_proof": False}
    except (RuntimeError, ValueError, TypeError, AttributeError) as error:
        return {"status": "unsupported", "reason": type(error).__name__, "ports": []}


def analyze_interface(source: str, top: str = "TopModule") -> dict:
    # Callers annotate evidence; do not allow mutation of cached facts.
    import copy
    return copy.deepcopy(_analyze(source, top))


def constant_expression(expression: str, widths: dict, values: dict, *, context_width: int | None = None,
                        constants: dict | None = None, packed_ranges: dict | None = None) -> tuple[int, int]:
    """Evaluate supplied unsigned packed operands with SV constant semantics.

    This is an arithmetic witness, NOT a temporal simulator or public oracle.
    Only a bounded expression is accepted: no statements, calls or directives.
    """
    if (not isinstance(expression, str) or len(expression) > 2048
            or re.search(r"[^a-zA-Z0-9_\s'(){}\[\]:?~!&|^+*/%<>=.,-]", expression)
            or re.search(r"//|/\*|\b[A-Za-z_]\w*\s*\(", expression)):
        raise ValueError("unsupported native constant expression")
    try:
        import pyslang as slang
        if slang.__version__ != FRONTEND_VERSION:
            raise ValueError("native frontend version mismatch")
        declarations = []
        constants = constants or {}
        if set(constants) & set(values):
            raise ValueError('witness cannot override a declared constant')
        for name, fact in constants.items():
            if (not re.fullmatch(r'[A-Za-z_]\w*', name) or type(fact.get('width')) is not int
                    or not 1 <= fact['width'] <= 4096 or type(fact.get('value')) is not int
                    or not 0 <= fact['value'] < 1 << fact['width']):
                raise ValueError('unsupported constant fact')
            signed = 'signed ' if fact['signed'] else ''
            declarations.append(f"localparam logic {signed}[{fact['width']-1}:0] {name}={fact['width']}'h{fact['value']:x};")
        for name, width in widths.items():
            if not re.fullmatch(r"[A-Za-z_]\w*", name) or type(width) is not int or not 1 <= width <= 4096:
                raise ValueError("unsupported operand")
            if name in values and name not in constants:
                number = values[name]
                if type(number) is not int or not 0 <= number < 1 << width:
                    raise ValueError("operand outside declared width")
                packed=(packed_ranges or {}).get(name) or f'[{width-1}:0]'
                bounds=re.fullmatch(r'\[\s*(-?\d+)\s*:\s*(-?\d+)\s*\]',packed)
                if not bounds or abs(int(bounds[1])-int(bounds[2]))+1!=width:
                    raise ValueError('operand packed range does not match public width')
                declarations.append(f"localparam logic {packed} {name}={width}'d{number};")
        # A fresh identifier cannot collide with supplied names.
        name = "__fpga_probe"
        while name in widths or name in constants:
            name += "_"
        if context_width is not None and (type(context_width) is not int or not 1 <= context_width <= 4096):
            raise ValueError('unsupported assignment context')
        context = f"logic [{context_width-1}:0] " if context_width is not None else ""
        source = "module probe;" + "".join(declarations) + f"localparam {context}{name}=({expression}); endmodule"
        options = slang.Bag()
        limits = slang.ast.CompilationOptions()
        limits.maxConstantSize = 4096
        limits.maxConstexprSteps = 4096
        options.compilationOptions = limits
        tree = slang.syntax.SyntaxTree.fromText(source)
        compilation = slang.ast.Compilation(options)
        compilation.addSyntaxTree(tree)
        if any(d.isError() for d in compilation.getAllDiagnostics()):
            raise ValueError("native expression diagnostic")
        symbol = compilation.getRoot().topInstances[0].body.find(name)
        if not symbol.type.isIntegral or symbol.value.hasUnknown() or not 1 <= symbol.type.bitWidth <= 4096:
            raise ValueError("unknown or unbounded native expression")
        return int(symbol.value.value) & ((1 << symbol.type.bitWidth)-1), symbol.type.bitWidth
    except (ImportError, RuntimeError, TypeError, AttributeError) as error:
        raise ValueError("native expression unavailable") from error
