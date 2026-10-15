---
name: rtl-module-interface-contract
description: Check a generated RTL module against the public module and port contract before running Vivado.
---

# Agent Skill: RTL Module Interface Contract

## Skill Metadata

- **Name:** `rtl-module-interface-contract`
- **Trigger:** A generated Verilog/SystemVerilog candidate is ready for preflight, and the public task prompt provides a module interface.
- **Implementation:** `agent/fpga_agent/rtl_checks.py::check_candidate`, called by `agent/fpga_agent/controller.py`.
- **Inputs:** Public task prompt, expected top-module name, generated candidate RTL. No reference implementation or evaluator testbench.

## Rules

1. Require exactly one declaration of the requested top module. Report missing or duplicate declarations.
2. Compare port names against a public interface only when one can be extracted. Report missing and extra ports.
3. Check directions and widths only when the public interface is authoritative. A broken implementation embedded in a bug-fix prompt is not authoritative for its own direction or width.
4. If the public port contract cannot be parsed reliably, issue a warning and defer to the compiler. Do not invent port shapes.
5. Do not change behavioral RTL or infer a hidden expected output from module names, task IDs, or dataset labels.
6. Preserve explicit packed bounds and signedness: equal widths do not make `[0:7]`, `[15:8]`, and `[7:0]` interchangeable. Report reliable differences; do not silently reindex candidate ports.
7. Unresolved parameterized widths are unknown, not scalar. Checks or test builders requiring canonical indexing must decline unsupported interfaces rather than manufacture an interpretation.

## Steps

1. Parse the public prompt for a declarative port list or a visible ANSI module header.
2. Parse the generated candidate's requested top-module header.
3. Emit structured issue codes for reliable mismatches. Keep uncertain findings as warnings.
4. Let the normal controller pass findings into its repair loop, then recheck the revised candidate.

## Evidence and Limits

The deterministic checks are implemented and covered by `tests/test_rtl_checks.py`. The official single-task entry calls the existing Agent controller, so this check is part of that path. Official-dataset effectiveness and ROCm/Vivado 2026.1 results have **not** been measured yet; this file makes no pass-rate claim.

The parser is deliberately conservative and is not a full Verilog parser. Valid interfaces with complex parameters or preprocessor macros may be unparsed; Vivado compilation remains the authority for syntax and elaboration. A passing interface check does not imply functional correctness.

## Output Format

The implementation emits `StaticCheckResult` issues with severity, code, and explanatory text. It does not generate a replacement module.

## Behavioral Constraints

- Never use a reference RTL file or private testbench to derive the expected interface.
- Never force an inferred width or direction when the prompt is ambiguous.
- Never treat an embedded buggy module as an authoritative shape when the task asks to repair that module.
- Never claim a task passed simulation or synthesis based on this preflight alone.
