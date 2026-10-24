"""Evidence-grounded model routing, not a solution or semantic correctness gate."""
from __future__ import annotations

import json
import os
import time
from dataclasses import replace
from pathlib import Path

from fpga_agent.trace import record
from fpga_agent.behavior_coverage import coverage_from_reading, canonical_public_quote
from fpga_agent.public_relations import reading_relations


ROUTER_PROMPT = """Read the public RTL specification before selecting an execution path.
Return JSON only: {"route":"direct|general_plan|state_card",
"behavior":"combinational|sequential|mixed|uncertain",
"outputs":[{"name":"exact output port", "timing":"current_inputs|stored|state_based|uncertain",
"quote":"exact nonempty excerpt from the public specification",
"explanation":"why that excerpt supports this interpretation"}],
"uncertainties":["unresolved issue"], "reason":"why this route is appropriate"}.
Cover every output exactly once. Put multiple clauses for that output in an
optional behaviors list: [{"timing":"stored", "quote":"exact public clause",
"explanation":"interpretation"}]. Multiple reset/update/hold requirements for
the same output are normal, not duplicate ports. Do not drop any such clause.
A table may describe Boolean values, sampled
waveforms or transitions; its presence alone does not imply storage or an FSM.
Infer behavior from the whole specification, not a task name or familiar label.
Use direct for straightforward behavior that needs no standalone plan; this can
include a simple register. Use general_plan for interacting conditions, timing,
index/width relationships, mixed behavior, or unresolved ambiguity. Use state_card
only for a controller naturally described by states and transitions, without
auxiliary counters or a datapath. Do not write RTL implementations, simulated
answers, or testbenches. Public transitions belong only in behavior_relations,
not a proposed implementation. Do not invent clocks, resets or initialization.
Python port facts identify the interface; Python classification is only a hint
and may be corrected when your interpretation is supported by the public text.
Quotes establish provenance, not proof that your interpretation is correct.
When specification states 'set/reset to 1' for a multi-bit vector, this specifies integer value 1 (LSB=1, other bits=0), not all-ones.
Also return optional "requirements": up to eight short entries
{"kind":"state_update|hold|reset|output_relation|priority|boundary|handshake",
"outputs":["affected public output"], "timing":"combinational|clocked|asynchronous|uncertain",
"quote":"short exact public excerpt"}. Include distinct interacting behaviors
when present, not just one task label. Do not invent internal signal names,
expected test values or priorities. Requirements are short prose, not equations.
The supported behavior_relations schemas MAY contain public-output expressions;
these describe the specification, not an RTL implementation or testbench.
Complete routing fields first, then the executable behavior relations. Put the
short requirements summary afterwards so it cannot crowd out the relations.
When interface declarations conflict with functional prose, also return optional
"interface_conflicts":[{"port":"exact declared port","declared_direction":"input",
"proposed_direction":"output","behavior_quote":"exact conflicting public clause",
"explanation":"why the declarations and behavior cannot both hold"}].
Do not silently repair the interface. Record this even when outputs is empty.
This is an unresolved interpretation, not permission to change a port direction.
After core routing, assess the WHOLE public behavior, independently of script
classification. Return "relation_assessment": {"status":"extracted|no_supported_relation|uncertain|not_representable",
"quotes":["exact public excerpts"],"reason":"why relations can or cannot be extracted"}.
Use no_supported_relation only when none of the supported forms below applies,
not merely because no family keyword occurs. Use uncertain for ambiguous meaning;
not_representable for behavior outside the supplied schemas, or representation size.
For a supported unambiguous relation, extract at most ONE "behavior_relations"
entry, especially when PROGRAM CHECK INVENTORY lacks corresponding comparisons.
The inventory describes bounded applicability, NOT proof or whole-spec coverage.
Do not just repeat a family name. If extraction cannot fit, record the reason;
never silently omit it or guess missing behavior. No additional call is requested.
Each entry has kind, signals (public signal roles), parameters, quotes (1..4 exact
public excerpts). Supported relations, NOT equations or simulated answers:
sequence_match: signals {clock,reset,sample,output}; parameters
{pattern:"binary word",overlap:true|false,timing:"mealy|moore"}.
window_count: signals {clock,reset,sample,start,output}; parameters
{length:integer,count:integer,value:0|1,repeat:true,start_once:true} for repeating,
non-overlapping count windows after a one-time start. Do not guess timing.
For either temporal relation, optionally include output_active_value:0|1 only
when the public output polarity is explicit; this does not confer authority.
index_binding: signals {vector}; parameters {logical_indices:[public labels],
physical_indices:[corresponding packed indices]}. Explicit public ranges cannot
be overridden. If binding is ambiguous, record uncertainty rather than guess.
These optional interpretations are advisory, not proof or expected-value lists.
For a finite state machine, prefer kind="state_machine" instead of forcing a
sequence/window label. signals={state:public_current_state_input} for externally
supplied state, or {clock:public_clock,reset:public_reset} for stored state.
parameters={inputs:[data input names],states:{label:{outputs:{port:integer},
code:integer}},transitions:[{from:label,to:label,when:{input:integer},
outputs:{port:integer}}],next_outputs:{port:null_or_declared_state_bit},reset_state:label}.
Omit code for private stored state; reset_state only for stored state. Omit empty
next_outputs. State outputs are Moore; transition outputs are Mealy (no duplicate
owners). A condition is a partial input assignment: omitted inputs are don't-care,
not priority. Do not invent missing transitions, encodings, reset or output values.
You may omit inputs; Python derives the data-input domain from the supplied public
interface and the chosen event/state roles. If supplied, inputs must match it.
Use public excerpts for the extracted behavior; do not generate testcases or RTL.
Partial observable output maps and incomplete transition sets are permitted:
retain known observations, do not fill unknown output values or missing edges.
This relation must fit the SAME reading response; otherwise report not_representable.
"""


def routing_prompt(contract):
    """Interface capability bounds, NOT semantic classification by keywords.

    Reduce irrelevant protocols in the existing reading call. The model must
    still decide from the whole public specification whether any form applies.
    """
    base=ROUTER_PROMPT.split('Each entry has kind,')[0]
    base+='Return behavior_relations:[] unless an entry conforms to a schema below. '
    base+='extracted means at least one COMPLETE entry including its OWN quotes list, not a free-form explanation. '
    base+='If behavior_relations is empty, relation_assessment.status MUST NOT be extracted. '
    base+='Schemas are representation capabilities, not evidence that this task has that behavior.\n'
    return base+relation_capabilities(contract)+(
        '\nEach entry MUST be {kind,signals,quotes:[1..4 exact public excerpts],parameters}. '
        'Select evidence before the parameter values it supports. Quotes establish provenance only, not semantic correctness. '
        'Finish core routing first; report limits rather than truncate.')


def relation_patch_prompt(contract,fields):
    """Reuse capabilities without contradictory full-routing instructions."""
    return ('Interpret the CURRENT whole public specification and repair only the requested fields: '
        +json.dumps(fields)+'. Return exactly those JSON members; no routing decision, requirement summary, RTL or testbench. '
        'For behavior_relations, choose the supporting source excerpts before assigning concrete parameters. '
        'Do not inherit reset values, load expressions, direction or priority from a familiar family. '
        'Return relation_assessment with status extracted only with a complete supported relationship; '
        'otherwise use uncertain/not_representable and explain the missing premise. '
        'Use public role bindings, ranges and event evidence; unsupported relationships remain unknown. '
        'Schema validity and copied evidence do not prove semantics.\n'+relation_capabilities(contract))


def relation_capabilities(contract):
    """Single capability catalogue for initial reading and local recovery."""
    ports=list(contract.ports);inputs=[p for p in ports if p.direction=='input'];outputs=[p for p in ports if p.direction=='output']
    data=[p for p in inputs if p.name not in contract.clock_ports+contract.reset_ports]
    event=(len(contract.clock_ports)==len(contract.reset_ports)==1
           and contract.clock_edge in {'posedge','negedge'}
           and contract.reset_style in {'synchronous','asynchronous'}
           and contract.reset_polarity in {'active_high','active_low'})
    schemas=[]
    if (not contract.clock_ports and not contract.reset_ports and len(inputs)<=6 and 1<=len(outputs)<=8
            and all(p.width_known and 1<=p.width<=4096 and not p.signed for p in ports)):
        schemas.append('combinational: signals={}; parameters={expressions:{public_output:"bounded SV value expression"}}. '
            'Describe CURRENT public output relations, not textbook defaults. Operators may include +,-,&,|,^,~,comparisons, '
            'bit selects, concatenation, shifts and ?:; no statements/calls/private names. '
            'Other defined output names mean expected-value dependencies, never observed DUT values; no cycles. '
            'Omit unspecified outputs. Expressions are unconfirmed semantic proposals, not certificates or RTL modules.')
    # Offer capabilities from interface facts, never an English family phrase
    # or conventional signal name. Extraction stays in this same reading call.
    if len(outputs)==1 and all(p.width_known and 1<=p.width<=512 for p in ports):
        from fpga_agent.vector_relations import vector_schema
        if len(contract.clock_ports)<=1:
            schema=vector_schema(contract)
            if schema:schemas.append(schema)
    if any(p.width_known and 2<=p.width<=8 and p.packed_range is None for p in inputs):
        schemas.append('index_binding: signals={vector:input_name}; parameters={logical_indices:[public labels],physical_indices:[packed indices]}. A full bijection; do not guess ambiguous numbering.')
    external=[p for p in data if p.width>1]
    if ((not contract.reset_ports and len(external)==1 and sum(p.width for p in data if p!=external[0])<=4)
            or (event and sum(p.width for p in data)<=4)):
        schemas.append('state_machine (2..16 states, no datapath counter): signals={state:external_current_state_input} OR {clock:clock_name,reset:reset_name}; parameters={states:{label:{code:public_integer_for_external_state_only,outputs:{output:integer}}},transitions:[{from:label,to:label,when:{input:integer},outputs:{output:integer}}],next_outputs:{output:null_for_vector_or_declared_state_bit},reset_state:label_for_stored_state_only}. Omit inapplicable fields. Conditions are partial input assignments, not priority. Do not invent reset, codes, missing transitions or output values. Partial observable outputs are allowed. Input domains come from the interface.')
    if event and len(outputs)==1 and (not data or (len(data)==1 and data[0].width==1)):
        schemas.append('counter (unit-step bounded wrap, not a pulse/window): signals={clock:clock_name,reset:reset_name,output:counter_output,enable:optional_enable_input}; parameters={lower:integer,upper:integer,step:1_or_minus1,reset_value:integer,enable_value:0_or_1_if_enabled,reset_priority:"reset"_if_enabled}. Omit both enable parameters when no enable. '
            'Counter event timing comes from the established public contract: do NOT add an event member or vector priority/modes fields. '
            'reset_value is the counter integer, not the vector bit_fill representation. All bounds/reset/hold behavior require public evidence.')
    if event and len(outputs)==1 and outputs[0].width==1 and len(data) in (1,2) and all(p.width==1 for p in data):
        schemas.append('sequence_match: signals={clock,reset,sample,output}; parameters={pattern:"binary word",overlap:true_or_false,timing:"mealy|moore"}. window_count: signals={clock,reset,sample,start,output}; parameters={length:integer,count:integer,value:0_or_1,repeat:true,start_once:true}, ONLY non-overlapping count windows after a one-time start, not reset-triggered pulse counting.')
    return '\n'.join(schemas) if schemas else 'No listed schema can currently represent this interface; report not_representable with public evidence.'


def relation_entry_report(reading, prompt, packet, inventory):
    """Model intent versus program coverage: a gap cue, never correctness proof."""
    assessment = reading.get('relation_assessment')
    errors = []
    if not isinstance(assessment, dict):
        assessment = {}
        errors.append('relation assessment not returned')
    status = assessment.get('status')
    if status not in {'extracted', 'no_supported_relation', 'uncertain', 'not_representable'}:
        errors.append('missing or invalid relation assessment status')
    quotes = assessment.get('quotes', [])
    if not isinstance(quotes, list) or len(quotes) > 4:
        quotes = []
        errors.append('assessment excerpts must be a list of at most four')
    grounded = [canonical_public_quote(q, prompt) for q in quotes]
    if any(q is None or len(q) > 1600 for q in grounded):
        errors.append('assessment excerpt is not bounded public text')
    if status in {'extracted', 'uncertain', 'not_representable'} and not grounded:
        errors.append('relationship claim requires public evidence')
    if not isinstance(assessment.get('reason'), str) or not assessment['reason'].strip():
        errors.append('missing relation assessment explanation')
    if status == 'extracted' and not packet['relations']:
        errors.append('claimed extraction has no accepted typed relation')
    return dict(status='recorded' if not errors else 'unconfirmed',
        model_assessment=dict(assessment, quotes=[q for q in grounded if q]),
        extraction_errors=errors + packet['rejected'],
        program_checks=inventory, accepted_relations=len(packet['relations']),
        gap_status='requires_interpretation_and_execution_not_proven',
        affects_route=False, repair_authorized=False)


def program_check_inventory(prompt, contract):
    # Reuse exactly the execution-stage builders. No parallel keyword router,
    # model call, EDA launch or generated expected-value list is introduced.
    from fpga_agent.self_test import _deterministic_public_tests
    from fpga_agent.verilog_eval import PublicRTLTask
    _, inventory = _deterministic_public_tests(PublicRTLTask('public_reading', prompt,
                                                           design_top=contract.design_top))
    from fpga_agent.public_relations import literal_temporal_relation
    temporal=literal_temporal_relation(prompt,contract)
    if temporal is not None:
        inventory.append(dict(check=temporal.kind+'_public_history',status='applicable',
            semantic_authority=temporal.source,scope=dict(output_comparisons={temporal.signals['output']:{}},
                outputs_without_identified_comparison=[p.name for p in contract.ports
                    if p.direction=='output' and p.name!=temporal.signals['output']])))
    from fpga_agent.public_state_logic import extract_state_logic
    state=extract_state_logic(contract,prompt)
    scope_facts=(dict(state_input=state.state,control_input=state.control,
        output_bindings=state.bindings,module_owns_state_storage=False,
        responsibility='combinational outputs of the externally supplied current state') if state else None)
    return dict(public_scope_facts=scope_facts,applicable_checks=[dict(check=item['check'],
        authority=item.get('semantic_authority', 'not_established'),
        compared_outputs=sorted(item.get('scope', {}).get('output_comparisons', {})),
        outputs_without_comparison=item.get('scope', {}).get('outputs_without_identified_comparison', []))
        for item in inventory if item['status']=='applicable'],
        unselected_checks=[item['check'] for item in inventory if item['status']!='applicable'],
        whole_spec_coverage='not_proven')


def normalize_reading_outputs(value):
    """Group same-name rows without choosing, rewriting or discarding behavior."""
    if not isinstance(value, dict) or not isinstance(value.get("outputs"), list):
        return value, []
    groups, rows, notes = {}, [], []
    for row in value["outputs"]:
        if not isinstance(row, dict) or not isinstance(row.get("name"), str):
            rows.append(row)
            continue
        name = row["name"]
        if name not in groups:
            groups[name] = dict(row)
            rows.append(groups[name])
        else:
            target = groups[name]
            if "behaviors" not in target:
                target["behaviors"] = [{k: v for k, v in target.items() if k != "name"}]
            extra = row.get("behaviors", [{k: v for k, v in row.items() if k != "name"}])
            # Invalid nested shapes remain invalid, never silently discarded.
            if isinstance(target["behaviors"], list) and isinstance(extra, list):
                target["behaviors"].extend(extra)
            else:
                target["behaviors"] = None
            notes.append("grouped repeated output " + name + "; all interpretations retained")
    return dict(value, outputs=rows), notes


def parse_reading_payload(text):
    """Keep complete fields when a later optional member is truncated.

    No missing routing value, quote or proposal is reconstructed. A broken
    required member still takes the established bounded recovery path.
    """
    try:return json.loads(text),[]
    except ValueError:pass
    decoder=json.JSONDecoder();offset=0;core={}
    def space(i):
        while i<len(text) and text[i].isspace():i+=1
        return i
    offset=space(offset)
    if offset>=len(text) or text[offset]!='{':raise ValueError('not a reading object')
    offset+=1
    while True:
        offset=space(offset);key,end=decoder.raw_decode(text,offset)
        if not isinstance(key,str) or key in core:raise ValueError('invalid or duplicate reading member')
        offset=space(end)
        if offset>=len(text) or text[offset]!=':':raise ValueError('missing member value')
        offset=space(offset+1)
        optional=key in {'behavior_relations','relation_assessment','requirements','interface_conflicts'}
        complete={'route','behavior','outputs','uncertainties','reason'}<=set(core)
        try:value,end=decoder.raw_decode(text,offset)
        except ValueError:
            if optional and complete:
                return core,['incomplete optional relation tail omitted; complete core retained',
                             'truncated_optional_member:'+key]
            raise
        core[key]=value;offset=space(end)
        if offset>=len(text) or text[offset]!=',':
            if optional and complete:
                return core,['incomplete optional relation tail omitted; complete core retained',
                             'truncated_optional_member:'+key]
            raise ValueError('incomplete core reading')
        offset+=1


def output_behaviors(row):
    return row.get("behaviors", [row])


def validate_reading(value, prompt, contract):
    errors = []
    if not isinstance(value, dict):
        return ["reading must be an object"]
    if value.get("route") not in {"direct", "general_plan", "state_card"}:
        errors.append("unsupported route")
    if value.get("behavior") not in {"combinational", "sequential", "mixed", "uncertain"}:
        errors.append("unsupported behavior")
    if not isinstance(value.get("reason"), str) or not value["reason"].strip():
        errors.append("missing route explanation")
    uncertainties = value.get("uncertainties")
    if not isinstance(uncertainties, list) or any(not isinstance(x, str) or not x.strip() for x in uncertainties):
        errors.append("uncertainties must be a list of nonempty strings")
    expected = {p.name for p in contract.ports if p.direction == "output"}
    if not expected:
        errors.append("public output interface could not be verified")
    rows = value.get("outputs")
    if not isinstance(rows, list):
        return errors + ["missing output readings"]
    seen = []
    for row in rows:
        if not isinstance(row, dict):
            errors.append("output reading must be an object")
            continue
        seen.append(row.get("name"))
        behaviors = output_behaviors(row)
        if not isinstance(behaviors, list) or not behaviors or len(behaviors) > 8:
            errors.append("output behaviors must contain one to eight interpretations")
            continue
        # If both a legacy summary and nested behaviors are present, validate
        # both: adding a list must not hide an invalid quote or timing claim.
        checked = behaviors + ([row] if "behaviors" in row and "quote" in row else [])
        for behavior in checked:
            if not isinstance(behavior, dict):
                errors.append("output behavior must be an object")
                continue
            if canonical_public_quote(behavior.get("quote"), prompt) is None:
                errors.append("output evidence is not an exact public quote")
            if behavior.get("timing") not in {"current_inputs", "stored", "state_based", "uncertain"}:
                errors.append("unsupported output timing")
            if not isinstance(behavior.get("explanation"), str) or not behavior["explanation"].strip():
                errors.append("missing output interpretation")
    if len(seen) != len(expected) or set(x for x in seen if isinstance(x, str)) != expected:
        errors.append("each public output must occur exactly once")
    from fpga_agent.public_state_logic import extract_state_logic
    external=extract_state_logic(contract,prompt)
    if external is not None and (value.get('behavior') in {'sequential','mixed'} or any(
            isinstance(b,dict) and b.get('timing') in {'stored','state_based'}
            for row in rows if isinstance(row,dict) for b in (output_behaviors(row) if isinstance(output_behaviors(row),list) else []))):
        errors.append('reading contradicts literal external-state scope; input state is not owned storage')
    return errors


def apply_reading(decision, reading, *, card_supported):
    """Validated interpretation can override either direction of script scoring."""
    route = reading["route"]
    reasons = []
    behavior_uncertain = (reading["behavior"] == "uncertain"
                          or any(b["timing"] == "uncertain" for r in reading["outputs"] for b in output_behaviors(r)))
    inconsistent = (reading["behavior"] == "combinational"
                    and any(b["timing"] in {"stored", "state_based"} for r in reading["outputs"] for b in output_behaviors(r)))
    if behavior_uncertain or inconsistent or (reading["uncertainties"] and route != "direct"):
        route = "general_plan"
        reasons.append("unresolved or inconsistent interpretation requires a general plan, not a specialized template")
    if route == "state_card" and reading["behavior"] == "combinational":
        route = "general_plan"
        reasons.append("state-card selection contradicts the model's combinational interpretation")
    if route == "state_card" and not card_supported:
        route = "general_plan"
        reasons.append("state-card schema cannot safely represent this controller; use the general schema")
    enabled = route != "direct"
    # Preserve factual complexity rather than manufacture a higher effort score.
    updated = replace(decision, enabled=enabled, tier="complex" if enabled else "simple",
                      reasons=decision.reasons + ("model reading: " + reading["reason"],) + tuple(reasons))
    return updated, route, reasons


def _reading_generate(client, **kwargs):
    """Close the response stream on deadline; retain only a parseable core."""
    try:
        return client.generate(stream=True, **kwargs)
    except Exception as error:
        partial=getattr(error,'partial_response',None)
        if partial is not None and partial.text:
            try:
                decoded,_=parse_reading_payload(partial.text)
                if isinstance(decoded,dict) and {'route','behavior','outputs','uncertainties','reason'}<=set(decoded):
                    # Preserve the real timeout/interrupted finish reason.
                    # Normal validators still decide whether fields are usable.
                    return partial
            except (ValueError,TypeError):
                pass
        raise


def route_public_reading(*, prompt, contract, decision, card_supported, client,
                         config, run_dir: Path, timeout_seconds, recovery_budget=None):
    # A failed retry must not inherit coverage from an earlier reading.
    (run_dir / "reading_coverage.json").unlink(missing_ok=True)
    (run_dir / "reading_behavior_relations.json").unlink(missing_ok=True)
    (run_dir / "reading_relation_entry.json").unlink(missing_ok=True)
    inventory = program_check_inventory(prompt, contract)
    from fpga_agent.public_numeric_evidence import literal_numeric_facts
    numeric_facts=literal_numeric_facts(prompt)
    system_prompt=routing_prompt(contract)
    from fpga_agent.reading_schema import reading_response_format,public_evidence_catalog,expand_evidence_references
    evidence_catalog=public_evidence_catalog(prompt)
    (run_dir/'reading_evidence_catalog.json').write_text(json.dumps(evidence_catalog,ensure_ascii=False,indent=2),encoding='utf-8')
    output_format=os.environ.get('READING_OUTPUT_FORMAT','json_schema')
    if output_format not in {'json_schema','json_object'}:
        raise ValueError('READING_OUTPUT_FORMAT must be json_schema or json_object')
    response_format=(reading_response_format(contract,system_prompt,public_prompt=prompt) if output_format=='json_schema'
                     else {'type':'json_object'})
    (run_dir/'reading_schema.json').write_text(json.dumps(response_format,ensure_ascii=False,indent=2),encoding='utf-8')
    metadata = {"script_decision": decision.to_dict(), "status": "unavailable",
                "selected_route": "script", "semantic_correctness": "not_proven",
                "reading_max_tokens": config.reading_max_tokens,
                "reading_output_format":output_format,
                "format_authority":"representation_only_not_semantic_confirmation",
                "timeout_seconds": timeout_seconds}
    started = time.monotonic()
    if timeout_seconds <= 0:
        metadata["error"] = "no routing budget remains"
    else:
        try:
            response = _reading_generate(client,
                model=config.model,
                messages=[{"role": "system", "content": system_prompt},
                          {"role": "user", "content": "PUBLIC SPECIFICATION:\n" + prompt
                           + "\nINTERFACE FACTS:\n" + json.dumps([{"name": p.name, "direction": p.direction,
                               "width": p.width if p.width_known else None,
                               "packed_range": p.packed_range, "signed": p.signed}
                               for p in contract.ports])
                           + "\nPROVISIONAL SCRIPT HINTS:\n" + json.dumps(decision.to_dict())
                           + "\nPROGRAM CHECK INVENTORY:\n" + json.dumps(inventory)
                           + "\nLITERAL NUMERIC CONSTRAINTS (not a complete behavior interpretation):\n" + json.dumps(numeric_facts)
                           + "\nPUBLIC EVIDENCE CATALOG:\n" + json.dumps(evidence_catalog)
                           + "\nFor quote/quotes select @public: IDs from this catalogue instead of copying source text. "
                             "The framework binds each ID to its exact source span. Use short explanations; do not repeat the specification."}],
                temperature=0.0, top_p=1.0, max_tokens=config.reading_max_tokens, seed=config.seed,
                reasoning_effort="none", response_format=response_format,
                timeout_seconds=timeout_seconds,
            )
            (run_dir / "reading_response.txt").write_text(response.text, encoding="utf-8")
            metadata.update(model=response.model, elapsed_seconds=response.elapsed_seconds,
                            usage=response.usage, finish_reason=response.finish_reason,
                            request_policy=response.request_policy)
            optional_notes=[]
            try:
                decoded,optional_notes=parse_reading_payload(response.text)
                decoded=expand_evidence_references(decoded,evidence_catalog)
                reading, normalizations = normalize_reading_outputs(decoded)
                metadata["normalizations"] = normalizations+optional_notes
                errors = validate_reading(reading, prompt, contract)
            except (ValueError, TypeError):
                reading, errors = None, ["reading must be one complete valid JSON object"]
            if response.finish_reason == "length" and optional_notes:
                metadata['optional_tail_unavailable']=True
            elif response.finish_reason == "length":
                errors.append("truncated reading")
            metadata.update(reading=reading, validation_errors=errors)
            metadata["attempts"] = [{"validation_errors": errors, "finish_reason": response.finish_reason}]
            remaining = timeout_seconds - (time.monotonic() - started)
            packet=reading_relations(reading,prompt,contract) if isinstance(reading,dict) else {'relations':[], 'rejected':[]}
            relation_errors = (relation_entry_report(reading,prompt,packet,inventory)['extraction_errors']
                               if isinstance(reading,dict) else [])
            # Replace the old full-response retry with a field-local patch.
            # Optional relation recovery must not discard a valid routing core.
            patch_fields=[]
            if errors and set(errors)=={'output evidence is not an exact public quote'}:
                patch_fields.append('outputs')
            assessment=(reading.get('relation_assessment') or {}) if isinstance(reading,dict) else {}
            status=assessment.get('status') if isinstance(assessment,dict) else None
            incomplete_relation=(response.finish_reason in {'timeout','length'} and any(
                note in {'truncated_optional_member:relation_assessment','truncated_optional_member:behavior_relations'}
                for note in optional_notes))
            recover_relations=(isinstance(reading,dict) and (
                status=='extracted' and (bool(packet['rejected']) or recovery_budget is not None and not packet['relations'])
                or recovery_budget is not None and incomplete_relation and not packet['relations']
                and status not in {'uncertain','no_supported_relation','not_representable'}))
            # An absent relationship is not an encoding error. Do not turn a
            # field repair into another whole-behavior generation request.
            if (isinstance(reading, dict) and not packet['relations']
                    and not reading.get('behavior_relations') and not recover_relations):
                metadata['relation_recovery_skipped'] = 'no relation payload; valid routing retained without semantic regeneration'
            if recover_relations:
                patch_fields += ['relation_assessment','behavior_relations']
            metadata['relation_recovery_errors']=relation_errors
            # Missing/conflicting public interface facts cannot be repaired by
            # silently changing port directions; retain that uncertainty.
            if (patch_fields and (remaining > 10 or recovery_budget is not None and
                    recovery_budget.available('reading_fields',45)>10) and isinstance(reading,dict)
                    and 'public output interface could not be verified' not in errors
                    and not any(e.startswith('reading contradicts literal external-state scope') for e in errors)):
                full_schema=reading_response_format(contract,system_prompt,public_prompt=prompt)['json_schema']['schema']
                patch_schema=dict(type='object',properties={k:full_schema['properties'][k] for k in patch_fields},
                                  required=patch_fields,additionalProperties=False)
                patch_format=dict(type='json_schema',json_schema=dict(name='reading_patch',strict=True,schema=patch_schema))
                try:
                    def repair_fields(seconds):
                        return _reading_generate(client,
                    model=config.model,
                    messages=[{"role": "system", "content": relation_patch_prompt(contract,patch_fields)},
                              {"role": "user", "content": "PUBLIC SPECIFICATION:\n" + prompt
                               + "\nPUBLIC OUTPUT NAMES:\n" + json.dumps([p.name for p in contract.ports if p.direction == "output"])
                               + "\nPUBLIC INTERFACE FACTS:\n" + json.dumps([dict(name=p.name,direction=p.direction,width=p.width,
                                    packed_range=p.packed_range) for p in contract.ports])
                               + "\nPROGRAM CHECK INVENTORY:\n" + json.dumps(inventory)
                               + "\nPREVIOUS FIELDS:\n" + json.dumps({k:reading.get(k) for k in patch_fields})
                               + "\nREADING FORMAT/EVIDENCE ERRORS (field-local):\n" + json.dumps(errors+relation_errors)
                               + "\nLITERAL NUMERIC CONSTRAINTS:\n" + json.dumps(numeric_facts)
                               + "\nPUBLIC EVIDENCE CATALOG:\n" + json.dumps(evidence_catalog)
                               + "\nReturn ONLY these fields: " + json.dumps(patch_fields)
                               + ". Do not repeat route/reason/requirements. Select @public: evidence IDs without rewriting quotations. "
                                 "For extracted, return a complete supported relation; otherwise explicitly report the unresolved prerequisite. "
                                 "Reset and per-lane enable may coexist; load+enable+mode operations are representable. Never guess semantics."}],
                    temperature=0.0, top_p=1.0, max_tokens=min(config.reading_max_tokens,2048), seed=config.seed,
                    reasoning_effort="none", response_format=patch_format if output_format=='json_schema' else {'type':'json_object'},
                    timeout_seconds=seconds,
                )
                    corrected=(recovery_budget.call('reading_fields',45,repair_fields) if recovery_budget is not None
                               else repair_fields(min(remaining,30.0)))
                    (run_dir / "reading_repair_response.txt").write_text(corrected.text, encoding="utf-8")
                    patch=json.loads(corrected.text)
                    patch=expand_evidence_references(patch,evidence_catalog)
                    if not isinstance(patch,dict) or not set(patch_fields)<=set(patch) or corrected.finish_reason=='length':
                        raise ValueError('Incomplete or unexpected reading patch fields')
                    # Legacy transports may return a full object despite the
                    # patch request. Never apply their unrelated fields.
                    patch={key:patch[key] for key in patch_fields}
                    merged=dict(reading,**patch)
                    repaired_packet=reading_relations(merged,prompt,contract)
                    if (merged.get('relation_assessment',{}).get('status')=='extracted'
                            and not repaired_packet['relations']):
                        raise ValueError('extracted requires at least one accepted complete relation')
                    merged,normalizations=normalize_reading_outputs(merged)
                    new_errors=validate_reading(merged,prompt,contract)
                    if not new_errors or new_errors==errors:
                        reading,errors=merged,new_errors
                    metadata['normalizations']+=normalizations
                    metadata['attempts'].append(dict(fields=patch_fields,validation_errors=new_errors,finish_reason=corrected.finish_reason))
                except Exception as error:
                    metadata['patch_failure']=dict(error_type=type(error).__name__,error=str(error),preserved_core=not bool(errors))
                metadata.update(reading=reading,validation_errors=errors)
            if errors and isinstance(reading,dict):
                # A failed output-summary quotation must not erase separately
                # grounded, type-checked behavior relations. They remain
                # advisory and do not authorize a route or RTL repair.
                salvage=reading_relations(reading,prompt,contract)
                if salvage['relations']:
                    (run_dir/'reading_behavior_relations.json').write_text(json.dumps(salvage,ensure_ascii=False,indent=2),encoding='utf-8')
                    metadata['partial_relation_salvage']=dict(accepted=len(salvage['relations']),
                        core_reading_accepted=False,semantic_correctness='not_proven')
            if not errors:
                for row in reading["outputs"]:
                    for behavior in output_behaviors(row) + ([row] if "behaviors" in row and "quote" in row else []):
                        behavior["quote"] = canonical_public_quote(behavior["quote"], prompt)
                coverage = coverage_from_reading(reading, prompt, {p.name for p in contract.ports if p.direction == "output"})
                (run_dir / "reading_coverage.json").write_text(json.dumps(coverage, ensure_ascii=False, indent=2), encoding="utf-8")
                relations=reading_relations(reading,prompt,contract)
                entry = relation_entry_report(reading, prompt, relations, inventory)
                (run_dir/'reading_relation_entry.json').write_text(json.dumps(entry,ensure_ascii=False,indent=2),encoding='utf-8')
                metadata['relation_entry'] = dict(status=entry['status'],
                    accepted_relations=entry['accepted_relations'], errors=entry['extraction_errors'])
                (run_dir/'reading_behavior_relations.json').write_text(json.dumps(relations,ensure_ascii=False,indent=2),encoding='utf-8')
                metadata['optional_relations']={'accepted':len(relations['relations']),'rejected':relations['rejected'],
                                                'semantic_correctness':'not_proven'}
                # Invalid optional rows cannot poison established routing or be
                # forwarded as if they were grounded interpretation.
                # Keep inferred verification parameters out of RTL/planning
                # context. The execution stage consumes the separate packet.
                reading = dict({k:v for k,v in reading.items() if k not in {'behavior_relations','relation_assessment'}}, requirements=coverage["requirements"])
                metadata['reading']=reading
                metadata["coverage_status"] = coverage["status"]
                decision, route, adjustments = apply_reading(decision, reading, card_supported=card_supported)
                metadata.update(status="selected", selected_route=route,
                                adjustments=adjustments, final_decision=decision.to_dict())
                forwarded=reading
                if inventory.get('public_scope_facts'):
                    # This complete literal binding already establishes module
                    # responsibility. A routing model's prose must not reframe
                    # next-state outputs as copies of current-state bits.
                    forwarded=dict(route=reading['route'],public_scope_facts=inventory['public_scope_facts'],
                        output_quotes=[dict(name=row['name'],quotes=[b['quote'] for b in output_behaviors(row)])
                                       for row in reading['outputs']],uncertainties=reading['uncertainties'])
                    metadata['forwarding_policy']='literal_scope_facts_and_public_quotes_only'
                context = ("LITERAL NUMERIC CONSTRAINTS (source values only; not complete behavior):\n"+json.dumps(numeric_facts)+"\n"
                           + "MODEL PUBLIC READING (provisional; independently check against the full specification):\n"
                           + json.dumps(forwarded, ensure_ascii=False)
                           + "\nScript classifications are routing hints, not authoritative behavior requirements.")
                (run_dir / "reading.json").write_text(json.dumps(metadata, ensure_ascii=False, indent=2), encoding="utf-8")
                record("public_reading", rc=0, **metadata)
                return decision, route, context
            metadata["status"] = "invalid"
            metadata["failure_kind"] = ("public_interface_unverified" if "public output interface could not be verified" in errors
                                        else "reading_schema_or_evidence_invalid")
        except Exception as error:
            metadata.update(error_type=type(error).__name__, error=str(error))
            metadata["failure_kind"] = "reading_call_or_protocol_failure"
    # Transport/schema failure is not evidence of behavioral ambiguity. Preserve
    # the old route explicitly, without claiming the model agreed with it.
    (run_dir / "reading.json").write_text(json.dumps(metadata, ensure_ascii=False, indent=2), encoding="utf-8")
    record("public_reading", rc=1, **metadata)
    facts_context=("LITERAL NUMERIC CONSTRAINTS (source values only; not a model reading or complete behavior):\n"
                   +json.dumps(numeric_facts)) if numeric_facts['binary_tables'] or numeric_facts['priority_examples'] else ""
    return decision, "script", facts_context
