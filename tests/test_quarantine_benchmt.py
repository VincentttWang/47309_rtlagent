import json

import pytest

from scripts.quarantine_benchmt import quarantine


def test_isolation_preserves_artifacts_and_manifest(tmp_path):
    name = 'Prob001_bmt_case_0001_branch_selection'
    source = tmp_path / name
    source.mkdir()
    (source / 'prompt.txt').write_text('unchanged')
    manifest = {'cases': [{'task_id': name, 'status': 'prepared_fixture_validation_pending'}],
                'prepared_count': 1, 'quarantined_count': 0}
    (tmp_path / 'dataset_manifest.json').write_text(json.dumps(manifest))
    (tmp_path / 'quarantine.json').write_text('[]')
    assert quarantine(tmp_path, {name: 'Audited conflict'})['active_after'] == 0
    assert source.is_dir()
    result = quarantine(tmp_path, {name: 'Audited conflict'}, apply=True)
    assert not source.exists()
    assert (tmp_path / 'quarantined_fixtures' / name / 'prompt.txt').read_text() == 'unchanged'
    updated = json.loads((tmp_path / 'dataset_manifest.json').read_text())
    assert updated['prepared_count'] == 0 and updated['quarantined_count'] == 1
    assert json.loads((tmp_path / 'quarantine.json').read_text())[0]['reasons'] == ['Audited conflict']
    assert json.loads((__import__('pathlib').Path(result['audit_directory']) / 'dataset_manifest.before.json').read_text()) == manifest
    with pytest.raises(ValueError):
        quarantine(tmp_path, {name: 'Already isolated'}, apply=True)


def test_subset_indexes_and_strata_follow_active_tasks(tmp_path):
    names = ['Prob001_bmt_case_0001_branch_selection', 'Prob002_bmt_case_0002_operator_substitution']
    for name in names:
        (tmp_path / name).mkdir()
    rows = [dict(task_id=name, status='prepared_fixture_validation_pending',
                 category=category, function_family=family, parent_name=parent)
            for name, category, family, parent in zip(names, ['branch_selection', 'operator_substitution'],
                                                     ['state_machine', 'arithmetic'], ['fsm', 'adder'])]
    (tmp_path / 'dataset_manifest.json').write_text(json.dumps(dict(cases=rows, prepared_count=2,
        quarantined_count=0, category_counts={}, function_counts={}, unique_parents=2)))
    (tmp_path / 'quarantine.json').write_text('[]')
    (tmp_path / 'task_ids.txt').write_text('\n'.join(names) + '\n')
    report = quarantine(tmp_path, {names[0]: 'Contradictory public transition'}, apply=True)
    result = json.loads((tmp_path / 'dataset_manifest.json').read_text())
    assert result['category_counts'] == {'operator_substitution': 1}
    assert result['function_counts'] == {'arithmetic': 1}
    assert result['unique_parents'] == 1
    assert (tmp_path / 'task_ids.txt').read_text() == names[1] + '\n'
    from pathlib import Path
    assert (Path(report['audit_directory']) / 'task_ids.before.txt').read_text() == '\n'.join(names) + '\n'
