"""Cubes and the expand-only path: the sparse case a wide state vector creates.

143 names 10 of its 1024 state codes and leaves the rest unnamed. Feeding every
unnamed code in as a don't-care makes the merge pool 2048 items, and comparing
items in pairs never finished a round in 180 seconds. These tests pin the two
pieces that replace it: a set can be covered by far fewer cubes than it has
elements, and a function can be minimised by growing from its ones towards a
boundary instead of merging a pool.
"""
from __future__ import annotations

import random

from verilogcoder import boolmin


def expand(cubes, n_vars):
    """Every minterm the cube cover touches."""

    out = set()
    for cube in cubes:
        free = [position for position, bit in enumerate(cube) if bit is None]
        for mask in range(1 << len(free)):
            index = 0
            for position, bit in enumerate(cube):
                value = bit if bit is not None else (mask >> free.index(position)) & 1
                index = (index << 1) | value
            out.add(index)
    return out


def test_cubes_cover_exactly_the_indices_they_are_given():
    random.seed(11)
    for _ in range(40):
        n_vars = random.choice([3, 4, 6, 9, 11])
        size = random.choice([1, 4, 20, 100, 400])
        indices = set(random.sample(range(1 << min(n_vars, 10)),
                                    min(size, 1 << min(n_vars, 10))))
        assert expand(boolmin.cubes(indices, n_vars), n_vars) == indices


def test_a_run_of_consecutive_codes_takes_few_cubes():
    """143's unnamed codes are one run: 1014 of them, and 8 cubes hold them."""

    unnamed = set(range(10, 1024))
    assert len(boolmin.cubes(unnamed, 10)) == 8
    assert expand(boolmin.cubes(unnamed, 10), 10) == unnamed


def test_a_scattered_set_does_not_compress():
    """The 150 shape: ten one-hot codes taken out of 1024 leaves ten runs."""

    one_hot = {1 << bit for bit in range(10)}
    unnamed = set(range(1024)) - one_hot
    assert len(boolmin.cubes(unnamed, 10)) == 46


def test_expand_covers_every_one_and_touches_no_zero():
    random.seed(5)
    for _ in range(40):
        n_vars = random.choice([3, 4, 6])
        space = 1 << n_vars
        picks = random.sample(range(space), random.randint(1, space // 2))
        ones = set(picks[: len(picks) // 2]) or {picks[0]}
        zeros = set(picks[len(picks) // 2:]) - ones
        primes = boolmin.prime_implicants_expand(ones, zeros, n_vars)
        cover = boolmin.minimum_cover(primes, ones, n_vars)
        touched = expand(cover, n_vars)
        assert ones <= touched, (n_vars, ones, touched)
        assert not (touched & zeros), (n_vars, zeros, touched)


def test_expand_agrees_with_the_merge_on_a_table_small_enough_for_both():
    """Same function, two routes: both must cover the ones and miss the zeros."""

    random.seed(9)
    for _ in range(20):
        n_vars = 4
        ones = set(random.sample(range(16), 4))
        zeros = set(random.sample(sorted(set(range(16)) - ones), 3))
        free = set(range(16)) - ones - zeros
        merged = boolmin.prime_implicants(ones, free, n_vars)
        grown = boolmin.prime_implicants_expand(ones, zeros, n_vars)
        for primes in (merged, grown):
            cover = boolmin.minimum_cover(primes, ones, n_vars)
            touched = expand(cover, n_vars)
            assert ones <= touched and not (touched & zeros)
