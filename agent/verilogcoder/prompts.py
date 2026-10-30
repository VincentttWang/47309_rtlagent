"""Prompts, ported from VerilogCoder's OS_prompt_templates.py.

Kept close to the original wording because the structure is what makes the
method work: plan by signal, extract the source line of each subtask, complete
one subtask at a time carrying the previous code forward. Trimmed where the
original assumes tools this pipeline does not expose (K-map extraction tool,
waveform classification tool), and retargeted from Verilog to SystemVerilog for
Vivado.
"""
from __future__ import annotations

PLAN = """You are a Verilog RTL designer. Break the problem into a sequential implementation plan.

[Target Problem]
### Problem

{spec}

[Instruction]
Think step by step. Each subtask should implement one signal or one small block at a time.
For each subtask, copy the exact sentences or table rows of the problem it comes from into "source".
If the problem has a truth table, waveform, or state table, one subtask per row group, and quote the rows.

Output one JSON object and nothing else:
{{"subtasks": [{{"id": "1", "content": "what to implement", "source": "quoted problem text"}}]}}

Rules:
- at most {max_subtasks} subtasks, each implementable in one short always_comb/always_ff or assign
- the first subtask declares the module header and every port exactly as the problem lists them
- do not invent ports, reset signals, or clock edges the problem does not state
"""

COMPLETE = """You are a Verilog RTL designer writing SystemVerilog for Vivado 2026.1.

[Examples of the expected answer]
{examples}

[Problem]
{spec}

[Completed module so far]
```systemverilog
{previous}
```

[Current subtask]
{task}

[Source from the problem]
{source}

[Rules]
- Output the COMPLETE module, not a diff: keep the finished parts exactly as they are.
- Only ports listed in the problem. No extra reset/clock. No typedef enum.
- Synthesizable SystemVerilog: logic, always_comb, always_ff, assign. No delays, no initial blocks, no $display in the design.
- One block of code in a ```systemverilog fence, nothing else.
"""

TESTBENCH = """Write a self-checking SystemVerilog testbench for the module below, for Vivado xsim.

[Problem]
{spec}

[Module]
```systemverilog
{module}
```

[Rules]
- Module name must be `tb`. Instantiate `{top}` and drive every input.
- Assert ONLY what the problem states explicitly: a truth table, a waveform, a state
  diagram, a worked example, a reset value. Do not invent expected values for cases
  the problem leaves open - an oracle guessed from your own reading proves nothing.
- If the problem states nothing concrete, just drive the inputs and assert that no
  output is X.
- When a comparison fails, print exactly one line and stop:
  `MISMATCH t=<time> signal=<name> expected=<value> actual=<value>`
- When everything matches, print exactly: `TEST PASSED`
- Keep it under 120 lines. One code block in a ```systemverilog fence.
"""

DEBUG = """The module below fails its testbench. Fix it using the waveform evidence.

[Problem]
{spec}

[Module]
```systemverilog
{module}
```

[Failure]
{diagnosis}

[Waveform and traced source lines]
{evidence}

[Rules]
- Find the first output that diverges, and change only the logic that feeds it.
- Signals listed as testbench inputs cannot be changed.
- Output the complete corrected module in one ```systemverilog fence, nothing else.
- Do not write or repeat a testbench: the module is the answer.
"""

TESTBENCH_RETRY = """The testbench you wrote does not compile. Write a much simpler one.

[Compiler errors]
{error}

[Problem]
{spec}

[Module]
```systemverilog
{module}
```

[Rules]
- Module name must be `tb`. Instantiate `{top}` and connect ONLY the ports it declares, with exact names and widths.
- At most 40 lines, one `initial` block. No task, function, class, generate or interface.
- Drive the inputs, compare the outputs one step at a time.
- On a mismatch print `MISMATCH t=<time> signal=<name> expected=<value> actual=<value>` then `$finish`.
- Print `TEST PASSED` when everything matched.
- One code block in a ```systemverilog fence.
"""
