"""Offline slang frontend: typed interface facts, not a behavioral oracle.

Native objects never escape this adapter. Failure / unsupported types abstain;
Vivado is still the acceptance authority. No includes or disk source discovery.
"""
from __future__ import annotations

from functools import lru_cache
import re

FRONTEND_VERSION = "12.0.0"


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
                        guards.append(dict(expression=str(parent.predicate).strip(),
                                           truth=child.kind.name != 'ElseClause'))
                    elif kind == 'TimingControlStatement':
                        timing = str(parent.timingControl).strip()
                    elif kind == 'InitialBlock':
                        initial = True
                    elif kind in ('CaseStatement', 'ForLoopStatement', 'ForeachLoopStatement',
                                  'WhileLoopStatement', 'RepeatLoopStatement'):
                        supported = False
                    child, parent = parent, parent.parent
                assignments.append({"destination": str(node.left).strip(),
                                    "expression": str(node.right).strip(),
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
                        constants: dict | None = None) -> tuple[int, int]:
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
            if not re.fullmatch(r"[A-Za-z_]\w*", name) or type(width) is not int or not 1 <= width <= 256:
                raise ValueError("unsupported operand")
            if name in values and name not in constants:
                number = values[name]
                if type(number) is not int or not 0 <= number < 1 << width:
                    raise ValueError("operand outside declared width")
                declarations.append(f"localparam logic [{width-1}:0] {name}={width}'d{number};")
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
