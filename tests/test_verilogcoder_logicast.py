"""Drawing a described logic function, then computing it instead of writing it."""
from __future__ import annotations

from verilogcoder import interface, logicast

AND_PROMPT = """ - input  a
 - input  b
 - output out

The output is the logical AND of the two input signals, with no clock involved.
"""
AND_PORTS = interface.parse(AND_PROMPT)
AND_SENTENCE = "The output is the logical AND of the two input signals, with no clock involved."


def and_payload(**overrides):
    data = {
        "kind": "logic",
        "nodes": [{"id": "n1", "op": "and", "args": ["a", "b"], "quote": AND_SENTENCE}],
        "outputs": {"out": "n1"},
        "sentences": [{"text": AND_SENTENCE, "used_by": ["n1"]}],
    }
    data.update(overrides)
    return data


def test_a_drawn_node_becomes_dead_logic():
    spec, problems = logicast.parse(and_payload(), AND_PORTS, AND_PROMPT)
    assert problems == [] and spec is not None
    stimuli, values = logicast.evaluate(spec, AND_PORTS)
    assert len(stimuli) == 4
    text = logicast.module(spec, AND_PORTS, stimuli, values)
    assert text.startswith("module TopModule(")
    assert "assign out = a & b;" in text


def test_the_bench_comes_from_the_same_table():
    spec, _ = logicast.parse(and_payload(), AND_PORTS, AND_PROMPT)
    stimuli, values = logicast.evaluate(spec, AND_PORTS)
    bench = logicast.bench(spec, AND_PORTS, stimuli, values)
    assert "TEST PASSED" in bench and "MISMATCH" in bench
    assert bench.count("if (out") == 4          # one comparison per input row


TWO_LEVEL_PROMPT = """ - input  a
 - input  b
 - input  c
 - output y

The output is high whenever both a and b are high, or whenever c is high.
"""
TWO_LEVEL_PORTS = interface.parse(TWO_LEVEL_PROMPT)
TWO_LEVEL_SENTENCE = "The output is high whenever both a and b are high, or whenever c is high."


def two_level_payload():
    return {
        "kind": "logic",
        "nodes": [
            {"id": "n1", "op": "and", "args": ["a", "b"],
             "quote": "both a and b are high"},
            {"id": "n2", "op": "or", "args": ["n1", "c"], "quote": TWO_LEVEL_SENTENCE}],
        "outputs": {"y": "n2"},
        "sentences": [{"text": TWO_LEVEL_SENTENCE, "used_by": ["n1", "n2"]}],
    }


def test_a_two_level_network_is_flattened_and_minimised():
    spec, problems = logicast.parse(two_level_payload(), TWO_LEVEL_PORTS, TWO_LEVEL_PROMPT)
    assert problems == [] and spec is not None
    stimuli, values = logicast.evaluate(spec, TWO_LEVEL_PORTS)
    text = logicast.module(spec, TWO_LEVEL_PORTS, stimuli, values)
    assert "assign y = " in text
    # (a & b) | c is already minimal; the flattening must not change its meaning
    assert set(logicast.expressions(spec, TWO_LEVEL_PORTS, stimuli, values)) == {"y"}


def test_a_sentence_nobody_used_is_refused():
    """The point of the sentence list: nothing may be silently dropped."""
    data = two_level_payload()
    data["sentences"] = []
    spec, problems = logicast.parse(data, TWO_LEVEL_PORTS, TWO_LEVEL_PROMPT)
    assert spec is None and any("not accounted for" in item for item in problems)


def test_a_missing_output_node_is_refused():
    data = two_level_payload()
    data["outputs"] = {}
    spec, problems = logicast.parse(data, TWO_LEVEL_PORTS, TWO_LEVEL_PROMPT)
    assert spec is None and any("not driven" in item for item in problems)


def test_a_cycle_is_refused():
    data = two_level_payload()
    data["nodes"][0]["args"] = ["n2", "b"]
    spec, problems = logicast.parse(data, TWO_LEVEL_PORTS, TWO_LEVEL_PROMPT)
    assert spec is None and any("cycle" in item for item in problems)


def test_a_node_without_its_sentence_is_refused():
    data = two_level_payload()
    data["nodes"][0]["quote"] = "the output should probably go high"
    spec, problems = logicast.parse(data, TWO_LEVEL_PORTS, TWO_LEVEL_PROMPT)
    assert spec is None and any("quote does not appear" in item for item in problems)


def test_an_operand_that_is_neither_port_nor_node_is_refused():
    data = two_level_payload()
    data["nodes"][0]["args"] = ["a", "d"]
    spec, problems = logicast.parse(data, TWO_LEVEL_PORTS, TWO_LEVEL_PROMPT)
    assert spec is None and any("neither a port nor a node" in item for item in problems)


ADD_PROMPT = """ - input  a (4 bits)
 - input  b (4 bits)
 - output s (4 bits)

The output is the sum of the two inputs, truncated to four bits on overflow.
"""
ADD_PORTS = interface.parse(ADD_PROMPT)
ADD_SENTENCE = "The output is the sum of the two inputs, truncated to four bits on overflow."
ADD_PAYLOAD = {
    "kind": "logic",
    "nodes": [{"id": "n1", "op": "add", "args": ["a", "b"], "quote": ADD_SENTENCE}],
    "outputs": {"s": "n1"},
    "sentences": [{"text": ADD_SENTENCE, "used_by": ["n1"]}],
}


def test_a_word_operator_is_emitted_as_itself_not_as_a_truth_table():
    """A 4-bit adder has no readable sum-of-products; the operator is the answer."""
    spec, problems = logicast.parse(ADD_PAYLOAD, ADD_PORTS, ADD_PROMPT)
    assert problems == [] and spec is not None
    stimuli, values = logicast.evaluate(spec, ADD_PORTS)
    assert len(stimuli) == 256                    # 8 input bits
    assert values[-1] == {"s": (15 + 15) & 0xF}   # the last row is a=15, b=15
    text = logicast.module(spec, ADD_PORTS, stimuli, values)
    assert "assign s = (a + b);" in text


def test_a_reduced_spec_drops_the_sentences_that_were_drawn():
    spec, _ = logicast.parse(two_level_payload(), TWO_LEVEL_PORTS, TWO_LEVEL_PROMPT)
    stimuli, values = logicast.evaluate(spec, TWO_LEVEL_PORTS)
    text = logicast.reduced_spec(spec, TWO_LEVEL_PROMPT, TWO_LEVEL_PORTS, stimuli, values)
    assert "whenever both a and b are high" not in text
    assert "[Logic extracted from the description]" in text
    assert "y = " in text


def test_the_loop_draws_the_network_instead_of_writing_rtl(monkeypatch, tmp_path):
    """When the description is drawn, neither a plan nor a module write happens."""
    from verilogcoder import extract, loop, planner, simulate, toolchoice
    from verilogcoder.task import Budget, TaskState

    spec, _ = logicast.parse(two_level_payload(), TWO_LEVEL_PORTS, TWO_LEVEL_PROMPT)
    monkeypatch.setattr(toolchoice, "choose", lambda *a, **k: (
        toolchoice.Choice(tool="none", why="stub"), "stub"))
    monkeypatch.setattr(extract, "logic", lambda *a, **k: (spec, "2 nodes"))
    monkeypatch.setattr(planner, "make_plan", lambda *a, **k: (_ for _ in ()).throw(
        AssertionError("a drawn network needs no plan")))
    monkeypatch.setattr(planner, "write_module", lambda *a, **k: (_ for _ in ()).throw(
        AssertionError("the model must not write RTL for a drawn network")))
    monkeypatch.setattr(simulate, "run", lambda *a, **k: simulate.SimResult(kind="passed"))
    monkeypatch.setattr(simulate, "elaborate", lambda *a, **k: (True, ""))

    task = TaskState(task_id="t", prompt=TWO_LEVEL_PROMPT)
    result = loop.solve(task, object(), Budget(total_seconds=300), tmp_path, max_debug=0)

    assert result.passed is True
    assert "assign y =" in result.module
    names = [stage.name for stage in task.attempts]
    assert "logic_synth" in names and "testbench_table" in names
    assert "plan" not in names and "complete" not in names


def test_a_clocked_problem_is_not_drawn(monkeypatch, tmp_path):
    from verilogcoder import loop

    ports = interface.parse(" - input clk\n - input a\n - output q\n")
    assert not loop._logic_hint("q follows a on the clock edge.", ports)


def test_an_apostrophe_is_read_as_a_not_node():
    """The first real attempt wrote ["a'", "b'", "c", "d'"]: right logic, wrong notation."""
    data = two_level_payload()
    data["nodes"][0]["args"] = ["a'", "b"]
    spec, problems = logicast.parse(data, TWO_LEVEL_PORTS, TWO_LEVEL_PROMPT)
    assert problems == [] and spec is not None
    stimuli, values = logicast.evaluate(spec, TWO_LEVEL_PORTS)
    text = logicast.module(spec, TWO_LEVEL_PORTS, stimuli, values)
    assert "~a & b" in text or "b & ~a" in text


def test_sop_is_an_operator_of_its_own():
    """070 named the minterm OR "sop": a shape of its own, not a spelling of or."""
    data = two_level_payload()
    data["nodes"][1]["op"] = "sop"
    spec, problems = logicast.parse(data, TWO_LEVEL_PORTS, TWO_LEVEL_PROMPT)
    assert problems == [] and spec is not None
    assert spec.nodes["n2"].op == "sop"
    as_or, _ = logicast.parse(two_level_payload(), TWO_LEVEL_PORTS, TWO_LEVEL_PROMPT)
    assert (logicast.evaluate(spec, TWO_LEVEL_PORTS)
            == logicast.evaluate(as_or, TWO_LEVEL_PORTS))


def test_a_priority_encoder_is_an_operator():
    """112 asks for the index of the highest set bit; there is no gate for that."""
    prompt = """ - input  in (4 bits)
 - output pos (2 bits)

The output is the index of the highest set bit of the input.
"""
    ports = interface.parse(prompt)
    data = {"kind": "logic",
            "nodes": [{"id": "n1", "op": "prio", "args": ["in"],
                       "quote": "The output is the index of the highest set bit of the input."}],
            "outputs": {"pos": "n1"},
            "sentences": [{"text": "The output is the index of the highest set bit "
                                   "of the input.", "used_by": ["n1"]}]}
    spec, problems = logicast.parse(data, ports, prompt)
    assert problems == [] and spec is not None
    stimuli, values = logicast.evaluate(spec, ports)
    assert values[-1] == {"pos": 3}          # in = 1111 -> 3
    assert values[8] == {"pos": 3}           # in = 1000 -> 3
    text = logicast.module(spec, ports, stimuli, values)
    assert "in[3] ? 2'd3" in text


def test_the_preamble_and_port_list_are_not_requirements():
    """005 spent a retry copying "I would like you to implement a module..." back."""
    prompt = """I would like you to implement a module named TopModule with the following
interface. All input and output ports are one bit unless otherwise specified.

 - input  in
 - output out

The module should implement a NOT gate.
"""
    assert logicast.sentences_of(prompt) == ["The module should implement a NOT gate."]


PARITY_PROMPT = """ - input  in (8 bits)
 - output parity

We will use "even" parity, where the parity bit is just the XOR of all 8 data bits.
"""
PARITY_PORTS = interface.parse(PARITY_PROMPT)
PARITY_SENTENCE = "We will use \"even\" parity, where the parity bit is just the XOR of all 8 data bits."
PARITY_PAYLOAD = {
    "kind": "logic",
    "nodes": [{"id": "n1", "op": "xor_reduce", "args": ["in"], "quote": PARITY_SENTENCE}],
    "outputs": {"parity": "n1"},
    "sentences": [{"text": PARITY_SENTENCE, "used_by": ["n1"]}],
}


def test_a_reduction_sees_every_bit_of_its_operand():
    """025 in vc157 shipped ``assign parity = in[0];``.

    The node's own width is one bit (that is the width of the result), and the
    evaluation reused it for the operand, so every reduction masked its input
    down to bit 0. 025 and 051 both caught it — ``(^in)`` only agreed with
    ``in[0]`` when every other bit was zero — and both still scored L1 because
    the bench came from the same wrong evaluation.
    """
    spec, problems = logicast.parse(PARITY_PAYLOAD, PARITY_PORTS, PARITY_PROMPT)
    assert problems == [] and spec is not None
    stimuli, values = logicast.evaluate(spec, PARITY_PORTS)
    for stimulus, value in zip(stimuli, values):
        assert value["parity"] == bin(stimulus["in"]).count("1") % 2
    text = logicast.module(spec, PARITY_PORTS, stimuli, values)
    assert "assign parity = (^in);" in text


def test_every_reduction_operator_reads_its_whole_operand():
    """and/or/xor reduce, and their negations, all share the same masking bug."""
    for four_bits, expected in [(0b0000, 0), (0b1000, 0), (0b1111, 1), (0b0001, 0)]:
        assert logicast._apply("and_reduce", [four_bits], 4) == expected
    for four_bits, expected in [(0b0000, 0), (0b1000, 1), (0b0001, 1)]:
        assert logicast._apply("or_reduce", [four_bits], 4) == expected
    for four_bits, expected in [(0b0000, 0), (0b1000, 1), (0b0011, 0), (0b0111, 1)]:
        assert logicast._apply("xor_reduce", [four_bits], 4) == expected


def test_a_wide_reduction_is_written_as_the_operator_not_a_128_term_sop():
    """Both forms are correct; a reader has to be able to check one of them."""
    spec, _ = logicast.parse(PARITY_PAYLOAD, PARITY_PORTS, PARITY_PROMPT)
    stimuli, values = logicast.evaluate(spec, PARITY_PORTS)
    expression = logicast.expressions(spec, PARITY_PORTS, stimuli, values)["parity"]
    assert expression == "(^in)"
    assert len(expression) < 40          # the minimised SOP is ~4000 characters


XOR_PROMPT = """ - input  a
 - input  b
 - output out

The output is high when exactly one of a and b is high.
"""
XOR_PORTS = interface.parse(XOR_PROMPT)
XOR_SENTENCE = "The output is high when exactly one of a and b is high."


def _gate_payload(op):
    return {"kind": "logic",
            "nodes": [{"id": "n1", "op": op, "args": ["a", "b"], "quote": XOR_SENTENCE}],
            "outputs": {"out": "n1"},
            "sentences": [{"text": XOR_SENTENCE, "used_by": ["n1"]}]}


def test_a_gate_is_rendered_with_verilog_operators_not_their_prose_names():
    """``a xor b`` and ``~(a xno b)`` are what the operator table calls them.

    The chain is only used when it beats the minimised SOP on length, so a word
    spelling here stayed hidden until the shorter form was chosen — 012 then
    re-rendered as ``assign out = ~(a xno b);``, which does not compile.
    """
    for op, expected in [("xor", "(a ^ b)"), ("xnor", "~(a ^ b)"),
                         ("and", "(a & b)"), ("nand", "~(a & b)"),
                         ("or", "(a | b)"), ("nor", "~(a | b)")]:
        spec, problems = logicast.parse(_gate_payload(op), XOR_PORTS, XOR_PROMPT)
        assert problems == [] and spec is not None, op
        chain = logicast._render_node(spec, "n1", XOR_PORTS)
        assert chain == expected, (op, chain)
        assert " xor " not in chain and " xno " not in chain and " and " not in chain


# --- bit assembly: the two shapes whose width grows ----------------------
VEC_PORTS = (interface.Port("input", "a", 3), interface.Port("input", "b", 3),
             interface.Port("output", "out_not", 6))


def _assembled(nodes, outputs, ports):
    widths = {port.name: port.width for port in ports}
    order = tuple(nodes)
    logicast._annotate_widths(nodes, order, widths)
    graph = logicast.Logic(nodes=nodes, order=order, outputs=outputs)
    stimuli, values = logicast.evaluate(graph, ports)
    return nodes, logicast.expressions(graph, ports, stimuli, values), values, stimuli


def test_concat_widens_and_renders_as_a_brace():
    """044's out_not = {~b, ~a}: 3+3 bits out of two 3-bit inversions."""
    nodes = {"n1": logicast.Node("n1", "not", ("b",)),
             "n2": logicast.Node("n2", "not", ("a",)),
             "n3": logicast.Node("n3", "concat", ("n1", "n2"))}
    nodes, text, values, stimuli = _assembled(nodes, {"out_not": "n3"}, VEC_PORTS)
    assert nodes["n3"].width == 6
    assert text["out_not"] == "{~b, ~a}"
    for row, stim in zip(values, stimuli):
        assert row["out_not"] == ((~stim["b"] & 7) << 3) | (~stim["a"] & 7)


def test_replicate_repeats_a_value():
    """042's out = {4{in}}."""
    ports = (interface.Port("input", "in", 8), interface.Port("output", "out", 32))
    nodes = {"n1": logicast.Node("n1", "replicate", ("in", "4"))}
    nodes, text, values, stimuli = _assembled(nodes, {"out": "n1"}, ports)
    assert nodes["n1"].width == 32
    assert text["out"] == "{4{in}}"
    for row, stim in zip(values, stimuli):
        assert row["out"] == int(format(stim["in"], "08b") * 4, 2)


def test_slice_takes_a_bit_range():
    ports = (interface.Port("input", "in", 8), interface.Port("output", "out", 4))
    nodes = {"n1": logicast.Node("n1", "slice", ("in", "7", "4"))}
    nodes, text, values, stimuli = _assembled(nodes, {"out": "n1"}, ports)
    assert nodes["n1"].width == 4
    assert text["out"] == "in[7:4]"
    for row, stim in zip(values, stimuli):
        assert row["out"] == (stim["in"] >> 4) & 0xF


def test_a_count_is_not_read_as_a_signal():
    """`4` in replicate args is a number, so parse must not call it unknown."""
    prompt = (" - input  in  (8 bits)\n - output out (32 bits)\n\n"
              "Replicate the 8-bit input four times.\n")
    ports = interface.parse(prompt)
    payload = {"kind": "logic",
               "nodes": [{"id": "n1", "op": "replicate", "args": ["in", "4"],
                          "quote": "Replicate the 8-bit input four times."}],
               "outputs": {"out": "n1"},
               "sentences": [{"text": "Replicate the 8-bit input four times.",
                              "used_by": ["n1"]}]}
    spec, problems = logicast.parse(payload, ports, prompt)
    assert spec is not None, problems
    assert spec.nodes["n1"].width == 32


def test_logical_or_reads_every_bit():
    """044: `a || b` is not `a[0] || b[0]`; a=0, b=2 has to come out 1."""
    ports = (interface.Port("input", "a", 3), interface.Port("input", "b", 3),
             interface.Port("output", "out", 1))
    nodes = {"n1": logicast.Node("n1", "lor", ("a", "b"))}
    nodes, text, values, stimuli = _assembled(nodes, {"out": "n1"}, ports)
    assert text["out"] == "(a || b)"
    for row, stim in zip(values, stimuli):
        assert row["out"] == int(bool(stim["a"]) or bool(stim["b"]))
