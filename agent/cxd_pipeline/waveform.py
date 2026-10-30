"""Stage 5 evidence: the waveform table plus the traced source lines.

Ported from VerilogCoder's ``waveform_trace_tool``: it prints the signal
backtrace, a tabular view of the traced signals around the mismatch, and the
source lines that drive them. The one thing it cannot print is a ``_ref``
column, because no reference module exists here — the expected values come from
the testbench the model wrote, not from a golden RTL.
"""
from __future__ import annotations

import re
from pathlib import Path

from cxd_pipeline.graph import Graph, base_name, build, source_excerpt

_VAR = re.compile(r"\$var\s+\S+\s+(\d+)\s+(\S+)\s+([^$]+?)\s*\$end")
_SCALAR = re.compile(r"^([01xXzZ])(\S+)$")
_VECTOR = re.compile(r"^[bB]([01xXzZ]+)\s+(\S+)$")
_TIME = re.compile(r"\d+")


def read_vcd(path: str | Path) -> dict[str, list[tuple[int, str]]]:
    """Signal name -> [(time, value)]. Unknown sections are skipped, not fatal."""
    signals: dict[str, list[tuple[int, str]]] = {}
    declared: dict[str, str] = {}
    try:
        text = Path(path).read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return signals
    now = 0
    for raw in text.splitlines():
        line = raw.strip()
        if not line:
            continue
        if line.startswith("$var"):
            match = _VAR.search(line)
            if match:
                declared[match.group(2)] = match.group(3).split()[0]
            continue
        if line.startswith("#"):
            digits = line[1:].strip()
            now = int(digits) if digits.isdigit() else now
            continue
        if line.startswith("$"):
            continue
        scalar = _SCALAR.match(line)
        if scalar and scalar.group(2) in declared:
            signals.setdefault(declared[scalar.group(2)], []).append((now, scalar.group(1)))
            continue
        vector = _VECTOR.match(line)
        if vector and vector.group(2) in declared:
            signals.setdefault(declared[vector.group(2)], []).append((now, vector.group(1)))
    return signals


def value_at(changes: list[tuple[int, str]], time: int) -> str:
    value = ""
    for stamp, text in changes:
        if stamp > time:
            break
        value = text
    return value or "-"


def _numeric(text: str) -> int | None:
    match = _TIME.search(str(text or ""))
    return int(match.group(0)) if match else None


def table(signals: dict[str, list[tuple[int, str]]], columns: list[str], *,
          at: int | None, window: int = 6) -> str:
    """Rows are times, columns are signals, values in binary as the dump wrote them."""
    columns = [name for name in columns if name in signals]
    if not columns:
        return ""
    stamps = sorted({stamp for name in columns for stamp, _ in signals[name]})
    if not stamps:
        return ""
    if at is not None:
        pivot = min(range(len(stamps)), key=lambda index: abs(stamps[index] - at))
        low = max(0, pivot - 2)
        chosen = stamps[low: low + window]
    else:
        chosen = stamps[:window]
    header = " time   " + " ".join(f"{name:>10}" for name in columns)
    rows = [header, "-" * len(header)]
    for stamp in chosen:
        marker = "*" if at is not None and stamp == at else " "
        rows.append(f"{marker}{stamp:<6} " + " ".join(
            f"{value_at(signals[name], stamp):>10}" for name in columns))
    return "\n".join(rows)


def evidence(module: str, mismatches: list[dict], vcd: str = "", *, k: int = 2,
             inputs: tuple[str, ...] = ()) -> str:
    """The text the repair prompt gets instead of the raw simulator transcript."""
    if not mismatches:
        return ""
    graph: Graph = build(module)
    targets = [base_name(item.get("signal", "")) for item in mismatches]
    control, levels = graph.k_control_signals(targets, k)
    first = mismatches[0]

    parts: list[str] = []
    if levels:
        parts.append("[Signal Traces] backtrace from the mismatched signals")
        for depth, relations in enumerate(levels):
            for relation in relations:
                parts.append("  " * (depth + 1) + relation)
    parts.append("")
    parts.append(f"[Mismatch] t={first.get('time')} signal={first.get('signal')} "
                 f"expected={first.get('expected')} actual={first.get('actual')} "
                 f"({len(mismatches)} mismatch(es) reported)")

    signals = read_vcd(vcd) if vcd else {}
    if signals:
        columns = list(dict.fromkeys([*targets, *control.keys(), *inputs]))
        rendered = table(signals, columns, at=_numeric(first.get("time")))
        if rendered:
            parts.append("")
            parts.append("[Waveform table] '*' marks the mismatch time, '-' means unknown")
            parts.append(rendered)

    excerpts: list[str] = []
    seen: set[tuple[int, int]] = set()
    for name in list(dict.fromkeys([*targets, *control.keys()])):
        span = control.get(name) or graph.lines.get(name)
        if not span or span == (0, 0) or span in seen:
            continue
        seen.add(span)
        excerpts.append(f"-- driver of {name} (lines {span[0]}-{span[1]})")
        excerpts.append(source_excerpt(module, span[0], span[1]))
    if excerpts:
        parts.append("")
        parts.append("[Verilog of traced signals]")
        parts.extend(excerpts)
    return "\n".join(parts)
