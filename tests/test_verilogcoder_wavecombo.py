"""Combinational waveform tables: rows are a truth table, not a trace."""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "agent"))

from verilogcoder import interface, wavecombo

PROMPT = """ - input  a ( 3 bits)
 - output q (16 bits)

Read the simulation waveforms to determine what the circuit does.
"""

PORTS = interface.parse(PROMPT)

# Prob126_circuit6, verbatim: eight rows, eight inputs, hexadecimal outputs.
HEX_ROWS = [("x", "x"), ("x", "x"), ("x", "x"),
            ("0", "1232"), ("1", "aee0"), ("2", "27d4"), ("3", "5a0e"),
            ("4", "2066"), ("5", "64ce"), ("6", "c526"), ("7", "2f19")]

# Prob130_circuit5: four inputs print their own names, and q refers to them.
LETTER_ROWS = [("a", "b", "0", "d", "e", "b"), ("a", "b", "1", "d", "e", "e"),
               ("a", "b", "2", "d", "e", "a"), ("a", "b", "3", "d", "e", "d"),
               ("a", "b", "4", "d", "e", "f")]


def payload(rows, clock=None, quote="- output q (16 bits)"):
    names = ["a", "q"] if len(rows[0]) == 2 else ["a", "b", "c", "d", "e", "q"]
    body = {"kind": "waveform", "quote": quote, "clock": clock,
            "time": [index * 5 for index in range(len(rows))]}
    for position, name in enumerate(names):
        body[name] = [row[position] for row in rows]
    return body


def test_hex_values_are_read_at_the_port_width():
    spec, problems = wavecombo.parse(payload(HEX_ROWS), PORTS, PROMPT)
    assert problems == [] and spec is not None
    assert spec.rows[3]["a"] == 0 and spec.rows[3]["q"] == 0x1232
    assert spec.rows[10]["q"] == 0x2f19          # 0x2f19 fits in 16 bits


def test_eight_rows_covering_three_bits_are_a_complete_table():
    spec, _ = wavecombo.parse(payload(HEX_ROWS), PORTS, PROMPT)
    assert wavecombo.exhaustive(spec, PORTS) is True
    text = wavecombo.module(spec, PORTS)
    assert "case (a)" in text and "16'h1232" in text and "16'h2f19" in text
    assert "q = 16'h1232" in text


def test_the_bench_drives_every_observed_row():
    spec, _ = wavecombo.parse(payload(HEX_ROWS), PORTS, PROMPT)
    bench = wavecombo.bench(spec, PORTS)
    assert bench.count("MISMATCH") == 8
    assert "16'd4658" in bench                    # 0x1232 as decimal


def test_a_table_with_a_clock_is_not_combinational():
    spec, problems = wavecombo.parse(payload(HEX_ROWS, clock="clk"), PORTS, PROMPT)
    assert spec is None and any("clock" in item for item in problems)


def test_a_column_named_like_itself_is_a_placeholder_and_blocks_the_table():
    """130 prints ``a`` under ``a``, and ``q`` refers to it — unusable."""
    prompt = """ - input  a (4 bits)
 - input  b (4 bits)
 - input  c (4 bits)
 - input  d (4 bits)
 - input  e (4 bits)
 - output q (4 bits)
"""
    ports = interface.parse(prompt)
    spec, problems = wavecombo.parse(payload(LETTER_ROWS, quote="- output q (4 bits)"),
                                    ports, prompt)
    assert spec is None
    assert any("never gives its value" in item for item in problems)


def test_a_sample_that_does_not_cover_the_space_is_not_synthesised():
    rows = [("0", "0"), ("1", "1")]               # 3-bit input, 2 of 8 covered
    spec, _ = wavecombo.parse(payload(rows), PORTS, PROMPT)
    assert spec is not None
    assert wavecombo.exhaustive(spec, PORTS) is False
    assert wavecombo.module(spec, PORTS) == ""


def test_one_bit_ports_use_a_plain_key():
    prompt = " - input  x\n - input  y\n - output z\n"
    ports = interface.parse(prompt)
    rows = [("0", "0", "0"), ("0", "1", "1"), ("1", "0", "1"), ("1", "1", "1")]
    body = {"kind": "waveform", "quote": "- output z", "clock": None,
            "time": [0, 5, 10, 15],
            "x": [r[0] for r in rows], "y": [r[1] for r in rows], "z": [r[2] for r in rows]}
    spec, problems = wavecombo.parse(body, ports, prompt)
    assert problems == []
    text = wavecombo.module(spec, ports)
    assert "case ({x, y})" in text and "z = 1'h1" in text
