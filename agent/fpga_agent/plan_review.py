"""Fallible model review of a repair plan's internal contradictions, public only."""
import json
import re

from fpga_agent.llm import GenerationTimeoutError
from fpga_agent.plan_quality import PlanIssue


def review_plan_consistency(*, client, model, prompt, plan, run_dir, timeout_seconds, seed):
    messages=[{'role':'system','content':
        'Review INTERNAL consistency of the proposed plan, not style or implementation preference. '
        'Check general equations/ranges/control priorities against its concrete examples and endpoint exceptions. '
        'Return JSON {"issues":[{"first_quote":"exact plan text", "second_quote":"exact plan text", '
        '"explanation":"why these impose incompatible behavior on the same destination under the same conditions"}]}. '
        'Use an empty list when no concrete contradiction is found. At most two short issues. '
        'Do not invent a public requirement or replacement equation. Distinct controls/times are not contradictions.'},
        {'role':'user','content':'PUBLIC SPECIFICATION:\n'+prompt+'\nPROPOSED PLAN:\n'+plan}]
    run_dir.mkdir(parents=True,exist_ok=True)
    (run_dir/'request.json').write_text(json.dumps(messages,indent=2),encoding='utf-8')
    issues=[]; metadata={'status':'unknown','scope':'fallible internal-consistency review, not semantic proof'}
    norm=lambda s:re.sub(r'\s+',' ',s).strip()
    try:
        response=client.generate(model=model,messages=messages,temperature=0.0,top_p=0.01,
            max_tokens=1536,reasoning_effort='none',response_format={'type':'json_object'},
            timeout_seconds=timeout_seconds,seed=seed,stream=True)
        metadata.update(text=response.text,finish_reason=response.finish_reason)
        if response.finish_reason in ('length','timeout'):
            raise ValueError('incomplete consistency review')
        rows=json.loads(response.text)['issues']
        if not isinstance(rows,list) or len(rows)>2:
            raise ValueError('invalid consistency issues')
        for row in rows:
            a,b,explanation=(row[k] for k in ('first_quote','second_quote','explanation'))
            if (not all(isinstance(v,str) and len(v.strip())>=8 for v in (a,b,explanation))
                    or norm(a)==norm(b) or norm(a) not in norm(plan) or norm(b) not in norm(plan)):
                raise ValueError('contradiction lacks two distinct actual plan quotes')
            issues.append(PlanIssue('error','model_plan_internal_conflict',
                f'Fallible model consistency objection: {a!r} versus {b!r}. {explanation} '
                'Reconcile these statements against public text before generating RTL.'))
        metadata['status']='conflict_reported' if issues else 'no_conflict_reported'
    except (GenerationTimeoutError,ConnectionError,ValueError,TypeError,KeyError):
        issues=[]
    (run_dir/'result.json').write_text(json.dumps(metadata,indent=2),encoding='utf-8')
    return issues
