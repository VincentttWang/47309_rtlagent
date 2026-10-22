"""Public-only, bounded recovery of executable relationship representations.

No candidate RTL, reference implementation or test verdict enters this path.
Successful encoding never promotes a model interpretation to an oracle.
"""
import json


def execution_errors(rows, task):
    from fpga_agent.design_contract import extract_design_contract
    from fpga_agent.public_relations import validate_relation
    from fpga_agent.test_scenarios import validate_scenarios
    from fpga_agent.vector_relations import KINDS, vector_scenarios, vector_contract
    contract=extract_design_contract(task.prompt,design_top=task.design_top)
    errors=[]
    for index,row in enumerate(rows):
        try:
            relation=validate_relation(row,task.prompt,contract)
            execution_contract=contract
            if relation.kind=='index_binding':continue
            if relation.kind=='combinational':
                from fpga_agent.expression_relations import expression_scenarios
                history=expression_scenarios(relation,contract)
            elif relation.kind in KINDS:
                history=vector_scenarios(relation,contract)
                execution_contract=vector_contract(relation.signals,relation.parameters,contract)
            elif relation.kind=='state_machine':
                from fpga_agent.state_relations import compile_state_machine,state_machine_scenarios
                history=state_machine_scenarios(compile_state_machine(relation.signals,relation.parameters,contract),
                                              contract,relation.quotes)
            else:
                from fpga_agent.public_temporal import temporal_scenarios
                history=temporal_scenarios(relation,contract)
            failures=validate_scenarios(history,execution_contract,task.prompt)
            if failures:raise ValueError('; '.join(failures[:5]))
        except (ValueError,TypeError,KeyError,IndexError,RuntimeError) as error:
            errors.append(dict(index=index,kind=row.get('kind'),reason=str(error)[:1000]))
    return errors


def repair_execution_relations(*, rows, errors, task, client, model, directory, budget, seed=None):
    from fpga_agent.design_contract import extract_design_contract
    from fpga_agent.read_router import relation_patch_prompt
    from fpga_agent.reading_schema import reading_response_format,public_evidence_catalog,expand_evidence_references
    from fpga_agent.public_relations import reading_relations
    directory.mkdir(parents=True,exist_ok=True)
    bad={e['index'] for e in errors}
    retained=[row for i,row in enumerate(rows) if i not in bad]
    contract=extract_design_contract(task.prompt,design_top=task.design_top)
    system=relation_patch_prompt(contract,['relation_assessment','behavior_relations'])
    schema=reading_response_format(contract,system,public_prompt=task.prompt)['json_schema']['schema']
    fields=['relation_assessment','behavior_relations']
    patch=dict(type='object',properties={k:schema['properties'][k] for k in fields},required=fields,additionalProperties=False)
    request=dict(public_prompt=task.prompt,interface=[dict(name=p.name,width=p.width,packed_range=p.packed_range,
        direction=p.direction) for p in contract.ports],failed_relations=[row for i,row in enumerate(rows) if i in bad],
        execution_errors=errors,evidence_catalog=public_evidence_catalog(task.prompt),
        instruction='Repair only the failed public relation representations using the schemas. '
        'Do not invent a packed range, change port roles or shift logical labels to fit guessed numbering. '
        'If binding or meaning is unresolved return uncertain/not_representable and an empty relationship list. '
        'No candidate or private answer is supplied; do not output RTL or test values.')
    (directory/'request.json').write_text(json.dumps(request,indent=2),encoding='utf-8')
    result=dict(status='unresolved',errors=errors,repair_authorized=False)
    try:
        response=budget.call('relation_execution',60,lambda seconds:client.generate(model=model,
            messages=[dict(role='system',content=system),dict(role='user',content=json.dumps(request))],
            temperature=0,top_p=.01,max_tokens=4096,reasoning_effort='none',seed=seed,stream=True,
            timeout_seconds=seconds,response_format=dict(type='json_schema',json_schema=dict(name='relation_patch',strict=True,schema=patch))))
        (directory/'response.txt').write_text(response.text,encoding='utf-8')
        if response.finish_reason in {'timeout','length'}:raise ValueError('incomplete relation patch')
        payload=expand_evidence_references(json.loads(response.text),request['evidence_catalog'])
        packet=reading_relations(payload,task.prompt,contract)
        if packet['rejected'] or not packet['relations']:raise ValueError('no complete accepted replacement relation')
        replacement=packet['relations']
        failures=execution_errors(replacement,task)
        if failures:raise ValueError(json.dumps(failures))
        result.update(status='executable_unconfirmed',relations=replacement)
        retained+=replacement
    except (TimeoutError,ConnectionError,ValueError,TypeError,KeyError,OSError,RuntimeError) as error:
        result['reason']=str(error)[:2000]
    (directory/'result.json').write_text(json.dumps(result,indent=2),encoding='utf-8')
    # Failed rows stay in the audit, not in executable checks. Valid siblings
    # remain unchanged, including their original evidence and authority.
    return retained
