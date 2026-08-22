"""Tests for M1 personas: axes, stratified sampling, prompt rendering.

See SPEC.md section "M1 personas" for the six required tests this file
implements (identically named/parametrized).
"""
from __future__ import annotations

import pytest

from thousand_readers.personas import (
    DEFAULT_AXES,
    axis_marginals,
    persona_id,
    persona_seed,
    render_system_prompt,
    sample_personas,
)
from thousand_readers.personas.render import _HEADER


@pytest.mark.parametrize("n", [24, 32, 40])
def test_marginal_balance(n: int) -> None:
    personas = sample_personas(n, panel_seed=101)
    assert len(personas) == n
    marginals = axis_marginals(personas, DEFAULT_AXES)
    for axis in DEFAULT_AXES:
        counts = marginals[axis.name]
        assert set(counts) == set(axis.level_names)
        assert sum(counts.values()) == n
        assert max(counts.values()) - min(counts.values()) <= 1


def test_deterministic_in_seed() -> None:
    a1 = sample_personas(24, panel_seed=7)
    a2 = sample_personas(24, panel_seed=7)
    assert a1 == a2
    for p1, p2 in zip(a1, a2):
        assert p1.id == p2.id
        assert p1.assignment == p2.assignment
        assert p1.system_prompt == p2.system_prompt
        assert p1.seed == p2.seed

    b = sample_personas(24, panel_seed=8)
    assert tuple(p.assignment for p in a1) != tuple(p.assignment for p in b)


@pytest.mark.parametrize("seed", [1, 2, 3])
def test_no_duplicate_assignments(seed: int) -> None:
    personas = sample_personas(64, panel_seed=seed)
    assignments = [p.assignment for p in personas]
    assert len(set(assignments)) == 64


def test_prompt_contains_all_five_fragments_in_order() -> None:
    personas = sample_personas(16, panel_seed=42)
    assert len(DEFAULT_AXES) == 5
    for p in personas:
        prompt = p.system_prompt
        assert prompt.startswith(_HEADER)

        indices: list[int] = []
        for axis in DEFAULT_AXES:
            level_name = p.level(axis.name)
            fragment = axis.level(level_name).prompt_fragment
            idx = prompt.find(fragment)
            assert idx != -1, f"missing fragment for {axis.name}={level_name}"
            indices.append(idx)
        assert indices == sorted(indices), "fragments must appear in fixed axis order"

        # byte-identical for equal assignments: re-rendering from the (sorted)
        # assignment reproduces the exact stored prompt.
        assert render_system_prompt(dict(p.assignment)) == prompt


def test_persona_seed_position_independent() -> None:
    assignment = {
        "role": "gatekeeper",
        "seniority": "mid",
        "skepticism": "neutral",
        "time_pressure": "rushed",
        "domain_familiarity": "novice",
    }
    panel_seed = 555

    # Direct property: persona_seed is a pure function of (panel_seed, assignment).
    assert persona_seed(panel_seed, assignment) == persona_seed(panel_seed, dict(reversed(list(assignment.items()))))

    id_low = persona_id(5, assignment)
    id_high = persona_id(17, assignment)
    assert id_low.startswith("p05-")
    assert id_high.startswith("p17-")
    assert id_low.split("-", 1)[1] == id_high.split("-", 1)[1]
    assert id_low != id_high

    # In-context sanity check: two differently-sized panels that happen to
    # share an assignment give it the identical persona_seed.
    panel_a = sample_personas(24, panel_seed=panel_seed)
    panel_b = sample_personas(40, panel_seed=panel_seed)
    seeds_by_assignment_a = {p.assignment: p.seed for p in panel_a}
    seeds_by_assignment_b = {p.assignment: p.seed for p in panel_b}
    shared = set(seeds_by_assignment_a) & set(seeds_by_assignment_b)
    assert shared, "expected at least one shared assignment between a 24- and 40-panel at the same seed"
    for a in shared:
        assert seeds_by_assignment_a[a] == seeds_by_assignment_b[a]


def test_bounds() -> None:
    with pytest.raises(ValueError):
        sample_personas(1, panel_seed=1)
    with pytest.raises(ValueError):
        sample_personas(325, panel_seed=1)
