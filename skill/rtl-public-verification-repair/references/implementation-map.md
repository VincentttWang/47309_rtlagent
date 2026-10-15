# Existing workflow and integration boundaries

Both development and exported paths start at `agent/fpga_agent/`.
Python module names remain the same; the legacy `src/` loader redirects here.

| Responsibility | Existing module | Evidence / boundary |
| --- | --- | --- |
| Public-only evaluation | `evaluation.py::evaluate_public_candidate` | `evaluation.json`; accepts `PublicRTLTask`, not an evaluation bundle |
| Private final scoring | `evaluation.py::score_candidate_with_private_oracle` | `repair_eligible=false`; not callable as a repair oracle |
| Repair selection and budgets | `controller.py` | per-round `repair_context.json`, candidate hashes and termination |
| Model-written and specification-derived tests | `self_test.py` | records origin, confidence and repair eligibility |
| Selective storage public checks | `public_storage_tests.py` | explicit per-bit sticky transitions and independently enabled slices; suppress unknown-history events and establish storage by full write; no DUT or private-asset input |
| Evidence-grounded oracle review | `self_test.py::_validate_oracle_verdict` | distinguishes actual test defects, coverage gaps and invalid claims; quoted public/test evidence and value witnesses; not a semantic proof |
| Public priority direction | `public_vector_contracts.py::public_priority_direction`, `public_boundaries.py`, `self_test.py` | explicit clauses or discriminating public examples; ambiguity/conflict abstains; exhaustive small-input tests, no DUT generation |
| Shared public vector behavior | `public_vector_contracts.py`, `design_contract.py`, `public_boundaries.py`, `self_test.py` | behavior evidence versus keyword hints; unnamed feedback shifts and complete local truth tables; no DUT generation |
| Truncated test recovery | `self_test.py::generate_public_self_test` | at most two attempts share one deadline; thoughts are not testbench code |
| Explicit asynchronous reset check | `rtl_checks.py::_check_explicit_async_reset` | opt-in public Agent check; no baseline/private-grading policy change |
| Behavioral validation status | `evaluation.py`, `controller.py`, `agent.py` | distinguish structural success, public test evidence and unverified behavior |
| Compact-plan output ownership | `rtl_checks.py`, `evaluation.py`, `controller.py` | combinational output versus exclusively clocked assignment; applies to repair preflight too |
| Missing/advisory test recovery | `controller.py`, `agent.py` | at most two public-only recoveries, retained test/review diagnostics and shared global deadline; never use missing tests as DUT defects |
| Actual RTL semantic review | `candidate_review.py`, `controller.py`, `agent.py` | actual/required arithmetic, independent public-only continuous-assignment relation coverage and confirmation; bounded probes never emit RTL; unknown abstains, no pass or private evidence |
| Literal public index-example grounding | `index_relations.py`, `candidate_review.py` | model-derived indexed relations checked against complete numeric-example sentences and source dependencies, then queried scalar/vector expressions; unsupported or inconsistent abstains; no direction-word answer parser, no DUT generation; `tests/test_index_relations.py` |
| Independent-recovery plan consistency | `plan_review.py`, `repair.py` | two distinct real plan quotes, fallible model contradiction review and existing bounded revision; no task family/answer lookup, no semantic proof from acceptance |
| Explicit rotation mode checks | `public_rotation_tests.py` | complete literal public load/rotation/hold table; names, widths and mappings from prose; only testbenches, no DUT/private input |
| Mandatory enumerated-mode review | `semantic_review.py` | each literal enumerated clause requires model evidence even without if/when; no inferred answers |
| Planning objection arithmetic | `review_evidence.py`, `semantic_review.py` | optional supplied numeric witnesses checked for any compact card; verifies planned value only, not public interpretation; invalid objections do not revise the plan |
| Grounded state-card rejection | `semantic_review.py::_card_rejection_evidence` | bounded actual state/input cases; model-derived required target and exact public quote; unsupported objections abstain, previous conclusions withheld in recheck; `tests/test_card_review_evidence.py`; no reference transition table or DUT generation |
| State-card acceptance coverage | `semantic_review.py::_card_acceptance_evidence`, `agent.py`, `self_test.py`, `candidate_review.py` | full bounded binary-case coverage and actual/required comparison; quotes are grounded but expectations remain fallible model interpretations; `behavior_coverage.json`; downstream cues omit expected targets/old equations, no automatic DUT/test generation or semantic proof; auxiliary temporal history abstains |
| Plan-expression observations | `review_evidence.py::packed_plan_observations`, `semantic_review.py` | bounded endpoint calculations of model-authored concatenations; explicit descending-range assumption; no required equation, auto-rejection or DUT generation |
| Repair-expression observations | `review_evidence.py::packed_repair_observations`, `repair.py` | supported literal unsigned descending declarations; current RTL/proposal endpoint probes, no expected equation or DUT edits; `expression_observations.json` and `code_generation_request.txt`; rejected-code probes omitted in clean regeneration |
| Shared index-relation audit | `public_boundaries.py`, `review_evidence.py::index_witness_audit`, `semantic_review.py`, `repair.py` | vector-interface routing; model-authored quoted arithmetic witnesses with conflict/consistent/unknown status, scalar/word expression observations; no English-phrase wiring gate, inferred answer, DUT edit or private input; consistent arithmetic is not semantic proof |
| Public regression probes and causal repair | `controller.py`, `repair.py` | up to eight bounded executed public failures, including changing inputs; Qwen thinking escalation reserves time for final RTL; old-candidate observations are not private feedback or proof of current failure |
| Conditional proposal recovery | `semantic_review.py::unconfirmed_plan_can_continue`, `compact_plan.py`, `agent.py` | shared across task families/card formats; complete validated plan, enabled public testing and no known mechanical conflict; no test-family gate; record unconfirmed status, never freeze proposal/IR as accepted repair context |
| Conditional semantic boundary review | `public_boundaries.py` | public-only review obligations; not a private oracle or asserted missing behavior |
| Compiler/simulator/synthesis | `vivado.py`, `process.py` | bounded stages, isolated run directories and process traces |
| Evaluator-only watchdog accommodation | `testbench_timing.py`, `verilog_eval.py` | bounded literal stimulus timing; staged copy only; hashes and explicit grading variant; no private feedback to Agent |
| Diagnostic ownership | `diagnostics.py`, `evaluation.py`, `controller.py` | first causal message, explicit infrastructure/crash guard, source-location and DUT-only isolation; unknown abstains, reproducible tool defects not proven automatically |
| Offline advisory lint | `vivado_lint.py`, `evaluation.py`, `repair.py` | public-only Vivado 2026.1 CSV, exact count/hash/location validation, bounded diagnosis-on-failure; no warning-only repair gate or private feedback |
| Retrieval | `knowledge.py` | pattern match required; at most three default results |
| HTTP and task entry | `official_api.py`, `official_entry.py` | loopback, bearer auth, public prompt and solution/trace outputs |

## Future MCP adapter, not active

Keep the existing path while evaluating a local Vivado MCP adapter. Require
actual tool discovery, explicit timeouts/cancellation, separate workspaces and
trace records. Serialize execution within each shared Vivado session. Map tool
results into existing evidence structures; do not alter RTL generation or
repair policy in the same change. Do not connect MCP to the baseline.

For competition use, disable online documentation search and prepackage any
licensed local resources. Skill availability does not prove MCP availability.
