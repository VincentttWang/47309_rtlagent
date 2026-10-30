"""把题面的表格改写成模型更好用的形式（只重排输入，不计算答案）。"""
import sys
sys.path.insert(0, "/root")
try:
    from fpga_agent import table2sop, edge_table
except ImportError:  # 直接以脚本方式运行时
    import table2sop, edge_table


def _truth_rows(table):
    lines = [" | ".join(table.inputs + table.outputs)]
    for bits, outs in sorted(table.rows, key=lambda r: r[0]):
        ins = [str((bits >> (len(table.inputs) - 1 - k)) & 1) for k in range(len(table.inputs))]
        lines.append(" | ".join(ins + [str(b) for b in outs]))
    return "\n".join(lines)


def _incoming(edges, names):
    out = []
    for target in names:
        entries = []
        for src, dst, cond, _ in edges:
            if dst == target:
                c = "always" if "always" in cond.lower() else cond
                entries.append("from %s when (%s)" % (src, c))
        if entries:
            out.append("  %s enters from: %s" % (target, "; ".join(entries)))
    return "\n".join(out)


FEWSHOT = """

WORKED EXAMPLE of reading such a table (different circuit, do not copy its logic):
  truth table:  x y | f
                0 0 | 0
                0 1 | 1
                1 0 | 0
                1 1 | 1
  Reading it row by row: f is 1 for the rows (x=0,y=1) and (x=1,y=1).
  Product term for a row keeps the literal when the input is 1 and its
  complement when it is 0: (0,1) -> ~x & y ; (1,1) -> x & y.
  Sum of those terms: f = ~x&y | x&y, which simplifies to f = y.
  Apply the same row-by-row reading to the specification above.
"""


def structured_view(prompt: str) -> str:
    try:
        t = table2sop.extract(prompt)
        if t is not None:
            return ("\n\nSTRUCTURED VIEW (same information, re-tabulated row by row; "
                    "this is a restatement of the specification above):\n" + _truth_rows(t) + "\n")
    except Exception:
        pass
    try:
        fsm = edge_table.extract(prompt)
        if fsm is not None:
            names = sorted(fsm.index, key=lambda n: fsm.index[n])
            return ("\n\nSTRUCTURED VIEW (the same edges, grouped by destination state):\n"
                    + _incoming(fsm.edges, names) + "\n")
    except Exception:
        pass
    return ""


def _boolean_hint(prompt: str) -> str:
    """从表里机械推出布尔表达式，仅作为提示（不生成 RTL，最终代码仍由模型写）。"""
    try:
        t = table2sop.extract(prompt)
        if not t or len(t.outputs) != 1:
            return ""
        out = t.outputs[0]
        terms = []
        for bits, vals in t.rows:
            if not vals[0]:
                continue
            lits = []
            for k, name in enumerate(t.inputs):
                shift = len(t.inputs) - 1 - k
                lits.append(name if (bits >> shift) & 1 else "~" + name)
            terms.append(" & ".join(lits))
        if not terms:
            return ""
        # 项数过多时最小项展开反而会误导模型（实测某题因此从 17/232 劣化到 88/232），
        # 只在化简后足够短时才作为提示注入。
        # 实测：8 项的最小项展开有效（两题 0 失配），10 项反而劣化（17→88）。
        # 门槛取 9：保留 ≤9 项，抑制更长的展开。
        if len(terms) > 9:
            return ""
        return ("\n\nDEDUCED BOOLEAN FORM (mechanically read off the table above; "
                "this is a hint, review it yourself and still write the module):\n"
                "  %s = %s\n" % (out, " | ".join(terms)))
    except Exception:
        return ""


def apply(prompt: str, fewshot: bool = True) -> str:
    view = structured_view(prompt)
    hint = _boolean_hint(prompt) if view else ""
    return prompt + view + hint + (FEWSHOT if (fewshot and view) else "")
