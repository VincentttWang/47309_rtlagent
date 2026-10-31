# RTL skill package

This directory documents reusable, task-independent RTL checks that are implemented in the Agent. A skill is included only when its behavior can be traced to source code and tested without a hidden reference solution. The current package is small on purpose; additional skills require evidence from multiple tasks and a clear applicability boundary.

| Skill | Active implementation | When used |
| --- | --- | --- |
| `rtl-module-interface-contract` | `agent/fpga_agent/rtl_checks.py::check_candidate` | Candidate preflight before Vivado; compares only the public prompt/interface with generated RTL |
| `rtl-public-verification-repair` | `controller.py`, `evaluation.py`, `self_test.py`, `vivado.py` | Bounded validation and repair from eligible public evidence only |
| `vivado-diagnostic-retrieval` | `knowledge.py::VivadoKnowledgeBase.retrieve` | Actual diagnostic signature matches; category alone never selects guidance |
| `rtl-semantic-planning` | `design_contract.py`, `semantic_contract.py`, `semantic_ir.py`, `generation.py` | Public timing/state obligations and structured plan quality |

### Files per skill

Every skill ships a `SKILL.md`. Only `rtl-public-verification-repair` also carries
`references/implementation-map.md`, which maps each claim to the Python function that
implements it. The other three are self-contained: their bodies name the implementing
module and the activation condition directly, so a separate reference file would
duplicate code that changes more often than the prose. Absence of a `references/`
directory is therefore intentional, not an incomplete bundle.

The prose in `SKILL.md` is documentation of an existing deterministic check, not a second prompt injected into the model. This avoids silently changing generation behavior. The Agent's controller calls the implementation directly and its issues can enter the normal repair feedback. No evaluator reference RTL or hidden testbench is used by this skill.

Before submission, add measured evidence and a reproducible enable/disable comparison to `REPORT.md`; do not claim a score improvement from the existence of a skill file alone.

## Separation of responsibilities

Python contracts/checkers enforce machine-checkable obligations. Skills explain
applicability, workflow, evidence and limitations. The local knowledge library
explains specific observed error signatures; see `knowledge/README.md`.
Do not inject all three indiscriminately into every prompt.

## ROSS provenance and current status

The workflow documentation borrows the organization of AMD ROSS skills
(trigger, required evidence, preflight, verdict, conditional references), not
their entire content or default online/multi-simulator workflows. No upstream
ROSS scripts or skill text are vendored in this change. The upstream skills
repository is MIT-licensed; retain its license/copyright if files are copied in
future. Document bundles and MCP binaries require their own terms to be checked.

The 2026-10-12 adaptation also implements first-causal-error/repair-owner triage
and public-only advisory Vivado lint in the existing repair skill. This is
active Python behavior, not only prose, and not an installed MCP service.
Lint runs only on eligible failed candidates, within the remaining deadline.
Vendor lint recommendations are constrained by the public interface/timing;
there is no automatic widening/removal of ports or default reset insertion.

Official sources: https://github.com/Xilinx/ross-ai-assistant and
https://github.com/Xilinx/ross-ai-assistant/tree/main/skills/vivado-simulate-rtl

MCP integration and ROSS document indexing are **not implemented**. These files
do not automatically load into the custom Agent or baseline. The baseline must
remain a single official model call without skills, retrieval, tools or MCP.
