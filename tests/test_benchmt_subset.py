from collections import Counter

from scripts.select_benchmt_subset import choose


def test_subset_is_reproducible_balanced_and_outcome_blind():
    rows = [dict(task_id=f'{category}_{i}', category=category,
                 parent_name=f'parent{i}', function_family=f'family{i % 3}')
            for category in ('a', 'b', 'c') for i in range(12)]
    selected = choose(rows, per_category=3, seed='fixed')
    assert selected == choose(list(reversed(rows)), per_category=3, seed='fixed')
    assert Counter(row['category'] for row in selected) == {'a': 3, 'b': 3, 'c': 3}
    assert len({row['parent_name'] for row in selected}) == 9
    assert len({row['function_family'] for row in selected}) == 3
    altered = [dict(row, grade=0, baseline='ignored', agent='ignored') for row in rows]
    assert [r['task_id'] for r in selected] == [r['task_id'] for r in choose(altered, per_category=3, seed='fixed')]
