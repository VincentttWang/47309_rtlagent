"""K-map path: transcription checks, deterministic synthesis, bench, wiring."""
from __future__ import annotations

import pytest

from verilogcoder import boolmin, interface, kmap, tablebench

PORTS = (interface.Port("input", "a", 1), interface.Port("input", "b", 1),
         interface.Port("output", "out", 1))

PROMPT = """I would like you to implement a module named TopModule with the following
interface.

 - input  a
 - input  b
 - output out

The module should implement the Karnaugh map below.

        ab
      0   1
   0 | 0 | 1 |
   1 | 1 | 1 |
"""

TABLE_2X2 = """        ab
      0   1
   0 | 0 | 1 |
   1 | 1 | 1 |"""


def table_2x2(cells=None, quote=TABLE_2X2, cols=("0", "1")):
    cells = cells or [("0", "0", "0"), ("0", "1", "1"),
                      ("1", "0", "1"), ("1", "1", "1")]
    return {"kind": "kmap", "quote": quote,
            "row_vars": ["b"], "col_vars": ["a"],
            "rows": ["0", "1"], "cols": list(cols),
            "cells": [{"row": r, "col": c, "value": v} for r, c, v in cells],
            "output": "out"}


def test_a_two_by_two_map_is_accepted_and_stimulated():
    spec, problems = kmap.parse(table_2x2(), PORTS, PROMPT)
    assert problems == [] and spec is not None
    cases = kmap.cases(spec, PORTS)
    assert cases == [({"a": 0, "b": 0}, 0), ({"a": 1, "b": 0}, 1),
                     ({"a": 0, "b": 1}, 1), ({"a": 1, "b": 1}, 1)]


def test_a_single_output_takes_its_name_from_the_ports():
    """Models write "out" from habit; with one output the name is not a guess."""
    ports = (interface.Port("input", "a", 1), interface.Port("input", "b", 1),
             interface.Port("output", "f", 1))
    spec, problems = kmap.parse(table_2x2(), ports, PROMPT)
    assert problems == [] and spec is not None and spec.output == "f"


def test_a_hallucinated_quote_is_refused():
    payload = table_2x2(quote="   ab\n 0   9   9\n 1   9   9")
    spec, problems = kmap.parse(payload, PORTS, PROMPT)
    assert spec is None and any("does not appear" in item for item in problems)


def test_a_missing_cell_is_refused():
    payload = table_2x2(cells=[("0", "0", "0"), ("0", "1", "1"), ("1", "0", "1")])
    spec, problems = kmap.parse(payload, PORTS, PROMPT)
    assert spec is None and any("missing" in item for item in problems)


def test_labels_out_of_gray_order_are_refused():
    ports = (interface.Port("input", "a", 1), interface.Port("input", "c", 1),
             interface.Port("input", "d", 1), interface.Port("output", "out", 1))
    payload = {
        "kind": "kmap", "quote": "ANY",
        "row_vars": ["c", "d"], "col_vars": ["a"],
        "rows": ["00", "01", "10", "11"], "cols": ["0", "1"],
        "cells": [{"row": r, "col": c, "value": "0"}
                  for r in ["00", "01", "10", "11"] for c in ["0", "1"]],
        "output": "out"}
    spec, problems = kmap.parse(payload, ports, "ANY")
    assert spec is None and any("differ in more than one bit" in item for item in problems)


def test_a_label_that_is_not_a_port_is_refused():
    payload = table_2x2()
    payload["col_vars"] = ["z"]
    spec, problems = kmap.parse(payload, PORTS, PROMPT)
    assert spec is None and any("z" in item for item in problems)


def test_the_minimised_expression_really_implements_the_map():
    spec, _ = kmap.parse(table_2x2(), PORTS, PROMPT)
    expression, problems = kmap.synthesize(spec, PORTS)
    assert problems == []
    # out = a | b for this table
    assert expression in {"a | b", "b | a"}


def test_synthesis_writes_a_complete_module():
    spec, _ = kmap.parse(table_2x2(), PORTS, PROMPT)
    text = kmap.module(spec, PORTS)
    assert text.startswith("module TopModule(input logic a, input logic b, output logic out);")
    assert "assign out =" in text and text.rstrip().endswith("endmodule")


def test_one_based_vector_labels_resolve_without_guessing():
    ports = (interface.Port("input", "x", 4), interface.Port("output", "out", 1))
    payload = {
        "kind": "kmap", "quote": "ANY",
        "row_vars": ["x[4]", "x[3]"], "col_vars": ["x[2]", "x[1]"],
        "rows": ["00", "01", "11", "10"], "cols": ["00", "01", "11", "10"],
        "cells": [{"row": r, "col": c, "value": "0"}
                  for r in ["00", "01", "11", "10"] for c in ["00", "01", "11", "10"]],
        "output": "out"}
    spec, problems = kmap.parse(payload, ports, "ANY")
    assert problems == []
    # x[1] is the least significant bit under the 1..w convention.
    assert {"x": 1} in [values for values, _ in kmap.cases(spec, ports)]


def test_zero_based_vector_labels_also_resolve():
    ports = (interface.Port("input", "x", 4), interface.Port("output", "out", 1))
    payload = {
        "kind": "kmap", "quote": "ANY",
        "row_vars": ["x[3]", "x[2]"], "col_vars": ["x[1]", "x[0]"],
        "rows": ["00", "01", "11", "10"], "cols": ["00", "01", "11", "10"],
        "cells": [{"row": r, "col": c, "value": "1"}
                  for r in ["00", "01", "11", "10"] for c in ["00", "01", "11", "10"]],
        "output": "out"}
    spec, problems = kmap.parse(payload, ports, "ANY")
    assert problems == []


def test_an_ambiguous_bit_numbering_is_refused():
    ports = (interface.Port("input", "x", 4), interface.Port("output", "out", 1))
    payload = {
        "kind": "kmap", "quote": "ANY",
        "row_vars": ["x[3]", "x[2]"], "col_vars": ["x[1]", "x[5]"],
        "rows": ["00", "01", "11", "10"], "cols": ["00", "01", "11", "10"],
        "cells": [{"row": r, "col": c, "value": "0"}
                  for r in ["00", "01", "11", "10"] for c in ["00", "01", "11", "10"]],
        "output": "out"}
    spec, problems = kmap.parse(payload, ports, "ANY")
    assert spec is None and any("neither" in item or "bits wide" in item for item in problems)


def test_the_bench_drives_whole_signals_and_checks_every_cell():
    spec, _ = kmap.parse(table_2x2(), PORTS, PROMPT)
    bench = tablebench.from_kmap(spec, PORTS)
    assert "TopModule dut (.a(a), .b(b), .out(out));" in bench
    assert bench.count("MISMATCH") == 4
    assert "a = 1'd1; b = 1'd0;" in bench


def test_the_loop_uses_the_map_instead_of_asking_for_rtl(monkeypatch, tmp_path):
    from verilogcoder import entities as entity_stage
    from verilogcoder import extract, loop, planner, simulate
    from verilogcoder.task import Budget, TaskState

    spec, _ = kmap.parse(table_2x2(), PORTS, PROMPT)
    monkeypatch.setattr(extract, "kmap", lambda *a, **k: (spec, "2x2 map"))
    monkeypatch.setattr(planner, "make_plan", lambda *a, **k: ([], 0.0, "0 subtasks"))
    monkeypatch.setattr(entity_stage, "extract", lambda *a, **k: (
        {"signals": [], "state_transitions": "", "examples": ""}, 0.0))
    monkeypatch.setattr(planner, "write_module", lambda *a, **k: (_ for _ in ()).throw(
        AssertionError("the model must not write RTL for a checked map")))
    monkeypatch.setattr(simulate, "run", lambda *a, **k: simulate.SimResult(kind="passed"))
    monkeypatch.setattr(simulate, "elaborate", lambda *a, **k: (True, ""))

    task = TaskState(task_id="t", prompt=PROMPT)
    result = loop.solve(task, object(), Budget(total_seconds=300), tmp_path, max_debug=0)

    assert result.passed is True
    assert "assign out =" in result.module
    names = [stage.name for stage in task.attempts]
    assert "kmap_spec" in names and "kmap_synth" in names and "testbench_table" in names
    assert "complete" not in names


def test_boolmin_covers_exactly_the_ones_and_dont_cares():
    ones, dont_cares = {0, 1, 3}, {2}
    expression = boolmin.sop(ones, dont_cares, ["a", "b"])
    covered = {index for index in range(4)
               if boolmin.evaluate(expression, {"a": index >> 1, "b": index & 1}, []) == 1}
    assert covered <= ones | dont_cares and ones <= covered
