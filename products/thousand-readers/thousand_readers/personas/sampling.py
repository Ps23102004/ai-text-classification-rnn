"""Stratified persona sampling across the axis product.

Why stratified and not uniform random over the 324 cells (required
justification, per SPEC.md M1): with n=32 uniform draws over 324 cells,
individual axis levels routinely end up with 5-vs-16 imbalances -- ordinary
multinomial noise (e.g. drawing "skeptical" only 5 times out of 32 when the
even split would be ~11 is well within one standard deviation for a 3-level
axis at n=32). Panel means then overweight whatever disposition happened to
be overdrawn on a given seed, which inflates between-run variance in the
measured effects and breaks the symmetry split-half reliability assumes (a
reliability check that randomly splits an already-imbalanced panel just
measures how the imbalance itself split, not how stable the underlying
ranking is). Stratifying every axis independently to within-1 marginals
removes that whole failure mode without biasing any level's representation.
"""
from __future__ import annotations

import logging
from typing import Mapping, Sequence

import numpy as np

from thousand_readers.types import Persona, PersonaAxis, stable_seed

from .axes import DEFAULT_AXES
from .render import persona_id, persona_seed, render_system_prompt

logger = logging.getLogger("thousand_readers.personas")

#: Bounded repair budget for the deduplication step (SPEC.md M1 section 3).
#: Practically unreachable for n <= 64 given axes this size; existing purely
#: as a loud failure mode instead of an infinite loop if that ever changes.
_MAX_DEDUPE_SWAPS: int = 500


def _stratified_column(n: int, axis: PersonaAxis, panel_seed: int) -> list[str]:
    """One axis's level assignment for all n rows: each level appears
    floor(n/L) or ceil(n/L) times (as equal as possible), then the column is
    shuffled so which row gets which level is unpredictable without breaking
    the count balance a shuffle-in-place preserves exactly."""
    levels = axis.level_names
    l_count = len(levels)
    base, remainder = divmod(n, l_count)
    column: list[str] = []
    for i, level in enumerate(levels):
        count = base + (1 if i < remainder else 0)
        column.extend([level] * count)
    rng = np.random.default_rng(stable_seed("axis-column", panel_seed, axis.name))
    order = rng.permutation(len(column))
    return [column[i] for i in order]


def _assignment_for_row(
    columns: Mapping[str, list[str]], axes: Sequence[PersonaAxis], row: int
) -> tuple[tuple[str, str], ...]:
    return tuple((axis.name, columns[axis.name][row]) for axis in axes)


def _repair_duplicates(
    columns: dict[str, list[str]], axes: Sequence[PersonaAxis], n: int, panel_seed: int
) -> None:
    """Swap one axis column's value between a duplicated row and another row,
    chosen via the rng, until no two rows share an assignment. A column swap
    exchanges two existing values within that column, so the axis's marginal
    count is untouched by construction -- only which row holds which level
    changes."""
    rng = np.random.default_rng(stable_seed("dedupe-repair", panel_seed))
    swaps = 0
    while True:
        assignments = [_assignment_for_row(columns, axes, row) for row in range(n)]
        seen: dict[tuple[tuple[str, str], ...], int] = {}
        dup_row: int | None = None
        for row, a in enumerate(assignments):
            if a in seen:
                dup_row = row
                break
            seen[a] = row
        if dup_row is None:
            return
        if swaps >= _MAX_DEDUPE_SWAPS:
            raise RuntimeError(
                f"could not de-duplicate {n} persona assignments within "
                f"{_MAX_DEDUPE_SWAPS} column swaps (panel_seed={panel_seed})"
            )
        other_row = dup_row
        while other_row == dup_row:
            other_row = int(rng.integers(0, n))
        axis_name = axes[int(rng.integers(0, len(axes)))].name
        col = columns[axis_name]
        col[dup_row], col[other_row] = col[other_row], col[dup_row]
        swaps += 1


def sample_personas(
    n: int, panel_seed: int, axes: Sequence[PersonaAxis] = DEFAULT_AXES
) -> tuple[Persona, ...]:
    """Stratified sample of n personas across the product of ``axes``,
    deterministic in (n, panel_seed, axes). See module docstring for why
    stratified sampling is required and the algorithm docstring above for the
    de-duplication repair step. Raises ValueError outside 2 <= n <= 324."""
    if not (2 <= n <= 324):
        raise ValueError(f"n must be in [2, 324], got {n}")

    columns: dict[str, list[str]] = {
        axis.name: _stratified_column(n, axis, panel_seed) for axis in axes
    }
    _repair_duplicates(columns, axes, n, panel_seed)

    personas: list[Persona] = []
    for row in range(n):
        assignment = dict(_assignment_for_row(columns, axes, row))
        personas.append(
            Persona(
                id=persona_id(row, assignment),
                assignment=tuple(assignment.items()),
                system_prompt=render_system_prompt(assignment, axes),
                seed=persona_seed(panel_seed, assignment),
            )
        )
    return tuple(personas)


def axis_marginals(
    personas: Sequence[Persona], axes: Sequence[PersonaAxis] = DEFAULT_AXES
) -> dict[str, dict[str, int]]:
    """Level counts per axis across ``personas``: {axis_name: {level_name: count}}.
    Every level of every axis is present in the result (with count 0 if
    unsampled) so a caller can spot a missing level, not just an imbalance."""
    marginals: dict[str, dict[str, int]] = {
        axis.name: {level: 0 for level in axis.level_names} for axis in axes
    }
    for persona in personas:
        for axis_name, level_name in persona.assignment:
            if axis_name in marginals and level_name in marginals[axis_name]:
                marginals[axis_name][level_name] += 1
    return marginals
