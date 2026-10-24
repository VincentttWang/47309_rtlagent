"""The tool question: what it accepts, what it refuses."""
from __future__ import annotations

from verilogcoder import toolchoice

PROMPT = """Implement a state machine.

  A (0) --0--> A
  A (0) --1--> B
"""


def answer(tool, quote=""):
    return {"tool": tool, "quote": quote, "why": "because"}


def test_a_state_table_that_is_really_there_is_accepted():
    choice, problems = toolchoice.parse(
        answer("fsm", "A (0) --0--> A\n  A (0) --1--> B"), PROMPT)
    assert problems == [] and choice.tool == "fsm" and choice.quoted


def test_a_named_table_that_is_not_in_the_problem_is_dropped():
    """A table tool without a copyable row is a guess, and a guess routes nowhere."""
    choice, problems = toolchoice.parse(answer("fsm", "there is a state diagram"), PROMPT)
    assert choice.tool == "none" and not choice.quoted
    assert any("not in the problem" in item for item in problems)


def test_a_kmap_may_quote_its_axis_labels():
    """A K-map has no rows; its first line is labels like "ab"."""
    prompt = "Minimise the Karnaugh map:\n  ab\n  00 01 11 10\n"
    choice, problems = toolchoice.parse(answer("kmap", "ab"), prompt)
    assert problems == [] and choice.tool == "kmap" and choice.quoted


def test_a_short_quote_is_not_enough_for_a_state_table():
    choice, problems = toolchoice.parse(answer("fsm", "A"), PROMPT)
    assert choice.tool == "none" and problems


def test_a_tool_outside_the_list_is_refused():
    choice, problems = toolchoice.parse(answer("draw_a_picture", "x"), PROMPT)
    assert choice is None and any("not one of" in item for item in problems)


def test_prose_can_be_chosen_without_a_quote():
    prompt = "The output should follow the input after one cycle."
    choice, problems = toolchoice.parse(answer("invariants"), prompt)
    assert problems == [] and choice.tool == "invariants" and not choice.quoted
