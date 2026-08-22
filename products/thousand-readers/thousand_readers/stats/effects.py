"""Per-sentence effect estimation: the measured cost of deleting each sentence.

The pipeline in this file is the product's central claim. It never asks a model
which sentence hurt; it takes the reads of the ablated documents, expresses each
one on its own persona's z-scale, and reports the mean shift with an interval
and a corrected q-value.

Sign convention (types.py, normative): ``mean_z_delta > 0`` means the panel
scored the document HIGHER without the sentence, i.e. the sentence is costing
the writer. The baseline z is 0 by construction, so the ablated mean IS the
delta; nothing is subtracted twice and no sign is flipped anywhere.
"""
from __future__ import annotations

import math
import re
from typing import Mapping, Sequence

import numpy as np
import numpy.typing as npt
from scipy import stats as scipy_stats

from thousand_readers.stats.fdr import benjamini_hochberg
from thousand_readers.types import (
    BASELINE_VARIANT_ID,
    PersonaBaseline,
    Read,
    Rubric,
    SentenceEffect,
    StatsConfig,
    ablation_variant_id,
    stable_seed,
)

__all__ = [
    "persona_sentence_matrix",
    "bootstrap_persona_ci",
    "estimate_effects",
]

_ABLATION_RE = re.compile(r"^ablate_(\d+)$")

#: Bootstrap resampling is vectorized as one fancy-index into ``M``, which
#: materializes a (block, P, S) array. This bounds that intermediate to roughly
#: 4M float64 (32 MB) by splitting the B draws into blocks; the block size is a
#: deterministic function of the matrix shape, so results stay reproducible.
_BOOTSTRAP_BLOCK_ELEMENTS: int = 4_000_000


def _sentence_index_of(variant_id: str) -> int | None:
    """Sentence index encoded in a variant id, or None for the baseline."""
    if variant_id == BASELINE_VARIANT_ID:
        return None
    match = _ABLATION_RE.match(variant_id)
    if match is None or ablation_variant_id(int(match.group(1))) != variant_id:
        raise ValueError(
            f"unrecognized variant id {variant_id!r}: expected {BASELINE_VARIANT_ID!r} or "
            "the canonical ablation form 'ablate_NNN' (see types.ablation_variant_id)"
        )
    return int(match.group(1))


def persona_sentence_matrix(
    reads: Sequence[Read],
    baselines: Mapping[str, PersonaBaseline],
    rubric: Rubric,
) -> tuple[
    npt.NDArray[np.float64],
    npt.NDArray[np.int64],
    tuple[str, ...],
    tuple[int, ...],
]:
    """Build the (personas x sentences) matrix of mean z-deltas.

    ``M[p, s]`` is the mean, over persona p's repeats of variant ``ablate_s``, of

        z = (composite - baselines[p].mean) / baselines[p].sd_used

    Returns ``(M, counts, persona_ids, sentence_indices)``: rows in the order
    personas first appear in ``reads`` (panel order under M4's plan), columns in
    ascending sentence index.

    Every cell must contain at least one read. The grid is complete by
    construction, so an empty cell is an upstream scheduling bug; filling it with
    NaN would quietly bias the panel mean of that sentence toward whichever
    personas happened to answer, so this raises instead.
    """
    persona_order: dict[str, None] = {}
    sentence_set: set[int] = set()
    cells: dict[tuple[str, int], list[float]] = {}

    for read in reads:
        index = _sentence_index_of(read.key.variant_id)
        if index is None:
            continue
        pid = read.key.persona_id
        baseline = baselines.get(pid)
        if baseline is None:
            raise ValueError(
                f"read {read.key.as_string()!r} belongs to persona {pid!r}, which has no "
                "baseline; every persona must read the unablated document before its "
                "ablated reads can be z-scored"
            )
        composite = rubric.composite(read.scores)
        if not math.isfinite(composite):
            raise ValueError(f"read {read.key.as_string()!r} has a non-finite composite")
        persona_order.setdefault(pid, None)
        sentence_set.add(index)
        cells.setdefault((pid, index), []).append(
            (composite - baseline.mean) / baseline.sd_used
        )

    if not cells:
        raise ValueError(
            "no ablated reads found: the z-matrix needs reads of 'ablate_NNN' variants "
            "(only baseline reads were supplied)"
        )

    persona_ids = tuple(persona_order)
    missing_ablations = [pid for pid in baselines if pid not in persona_order]
    if missing_ablations:
        raise ValueError(
            "these personas have baseline reads but no ablated reads, so the grid is "
            f"incomplete: {sorted(missing_ablations)}"
        )

    sentence_indices = tuple(sorted(sentence_set))
    n_personas = len(persona_ids)
    n_sentences = len(sentence_indices)
    matrix = np.zeros((n_personas, n_sentences), dtype=np.float64)
    counts = np.zeros((n_personas, n_sentences), dtype=np.int64)

    empty: list[str] = []
    for row, pid in enumerate(persona_ids):
        for col, index in enumerate(sentence_indices):
            values = cells.get((pid, index))
            if not values:
                if len(empty) < 5:
                    empty.append(f"{pid}/{ablation_variant_id(index)}")
                continue
            matrix[row, col] = float(np.mean(values))
            counts[row, col] = len(values)

    if empty:
        n_missing = int((counts == 0).sum())
        raise ValueError(
            f"{n_missing} (persona, sentence) cells have no reads; the read grid is "
            f"incomplete, which is an upstream scheduling bug rather than something to "
            f"average over. First missing: {', '.join(empty)}"
        )

    return matrix, counts, persona_ids, sentence_indices


def bootstrap_persona_ci(
    matrix: npt.NDArray[np.float64], cfg: StatsConfig
) -> tuple[npt.NDArray[np.float64], npt.NDArray[np.float64]]:
    """Percentile bootstrap CI for each column mean, RESAMPLING PERSONAS.

    THE RESAMPLING UNIT IS THE PERSONA, AND THAT IS THE WHOLE POINT.

    A persona contributes several reads of the same sentence, and those reads
    share that persona's bias, its sensitivity and its noise level -- they are
    repeated measurements of one reader, not independent observations of the
    panel. Resampling individual READS would treat P * R correlated reads as
    P * R independent draws and shrink the interval by roughly sqrt(R) (more
    when the between-persona variance dominates, which it does here: the bias
    and sensitivity spread across personas is far larger than one persona's
    read-to-read noise). The resulting intervals would look impressively tight
    and would be wrong -- exactly the dishonesty this product exists to refuse.
    Resampling whole persona ROWS keeps every persona's reads together, so the
    interval reflects the variability of drawing a NEW PANEL of readers from the
    same axis distribution, which is the inference the report actually makes.
    ``tests/test_m5_stats.py::test_cluster_bootstrap_wider_than_read_bootstrap``
    measures the difference the two units produce.

    Deterministic in ``cfg.stats_seed`` via ``stable_seed("bootstrap", seed)``.
    """
    if matrix.ndim != 2:
        raise ValueError(f"matrix must be 2-D (personas x sentences), got shape {matrix.shape}")
    n_personas, n_sentences = matrix.shape
    if n_personas < 2:
        raise ValueError(
            f"bootstrap needs at least 2 personas to resample, got {n_personas}"
        )

    rng = np.random.default_rng(stable_seed("bootstrap", cfg.stats_seed))
    n_draws = int(cfg.bootstrap_n)
    block = max(1, _BOOTSTRAP_BLOCK_ELEMENTS // max(1, n_personas * n_sentences))
    boot_means = np.empty((n_draws, n_sentences), dtype=np.float64)
    start = 0
    while start < n_draws:
        stop = min(start + block, n_draws)
        idx = rng.integers(0, n_personas, size=(stop - start, n_personas))
        boot_means[start:stop] = matrix[idx].mean(axis=1)
        start = stop

    tail = (1.0 - cfg.ci_level) / 2.0
    lo, hi = np.percentile(boot_means, [100.0 * tail, 100.0 * (1.0 - tail)], axis=0)
    return np.asarray(lo, dtype=np.float64), np.asarray(hi, dtype=np.float64)


def _column_p_values(matrix: npt.NDArray[np.float64]) -> npt.NDArray[np.float64]:
    """One-sample t-test of each column mean against 0, over PERSONA means.

    The persona is the sampling unit here for the same reason it is the
    bootstrap unit, so df = P - 1 and each persona contributes exactly one
    number per sentence.

    Zero-variance columns are handled explicitly rather than left as NaN: if
    every persona reported the identical z-delta, the t-statistic is 0/0 when
    that value is 0 (no evidence of an effect -> p = 1) and infinite otherwise
    (every reader moved the same way -> p = 0). Both are stated here rather than
    being swallowed by a NaN that would later fail the SentenceEffect range
    check with an unhelpful message.
    """
    n_personas = matrix.shape[0]
    if n_personas < 2:
        raise ValueError(
            f"the one-sample t-test needs at least 2 personas (df = P - 1), got {n_personas}"
        )
    with np.errstate(invalid="ignore", divide="ignore"):
        result = scipy_stats.ttest_1samp(matrix, popmean=0.0, axis=0)
    p = np.atleast_1d(np.asarray(result.pvalue, dtype=np.float64)).copy()

    degenerate = matrix.std(axis=0, ddof=1) == 0.0
    if np.any(degenerate):
        means = matrix.mean(axis=0)
        p[degenerate & (means == 0.0)] = 1.0
        p[degenerate & (means != 0.0)] = 0.0

    if not np.all(np.isfinite(p)):
        bad = np.flatnonzero(~np.isfinite(p))
        raise ValueError(
            f"t-test produced a non-finite p-value for column(s) {bad.tolist()}; "
            "this should be unreachable and is not something to correct silently"
        )
    return np.clip(p, 0.0, 1.0)


def estimate_effects(
    matrix: npt.NDArray[np.float64],
    counts: npt.NDArray[np.int64],
    sentence_indices: Sequence[int],
    sentence_texts: Sequence[str],
    cfg: StatsConfig,
) -> tuple[SentenceEffect, ...]:
    """Effects in document order: delta, persona-bootstrap CI, p, BH q, flag.

    * ``mean_z_delta[s]`` = mean over personas of ``M[:, s]``.
    * CI: percentile bootstrap resampling PERSONAS (``bootstrap_persona_ci``).
    * p-value: one-sample t-test of the persona means against 0.
    * q-value: Benjamini-Hochberg across ALL sentences measured in this run.
    * ``significant`` = ``q <= cfg.alpha``. There is no other rule anywhere, and
      no uncorrected significance is exposed for a caller to be tempted by.
    """
    matrix = np.asarray(matrix, dtype=np.float64)
    counts = np.asarray(counts)
    if matrix.ndim != 2:
        raise ValueError(f"matrix must be 2-D (personas x sentences), got shape {matrix.shape}")
    if counts.shape != matrix.shape:
        raise ValueError(
            f"counts shape {counts.shape} does not match matrix shape {matrix.shape}"
        )
    n_personas, n_sentences = matrix.shape
    if len(sentence_indices) != n_sentences or len(sentence_texts) != n_sentences:
        raise ValueError(
            f"matrix has {n_sentences} sentence columns but got "
            f"{len(sentence_indices)} indices and {len(sentence_texts)} texts"
        )
    if not np.all(np.isfinite(matrix)):
        raise ValueError("matrix contains NaN or infinity; refusing to estimate effects from it")
    if np.any(counts < 1):
        raise ValueError("every (persona, sentence) cell must contain at least one read")
    indices = [int(i) for i in sentence_indices]
    if any(i < 0 for i in indices) or any(b <= a for a, b in zip(indices, indices[1:])):
        # Columns carry no labels of their own, so a caller that reordered them
        # relative to the texts would mislabel every effect in the report.
        # Document order is the contract; anything else is refused here.
        raise ValueError(
            f"sentence_indices must be non-negative and strictly ascending (document "
            f"order), got {indices}"
        )

    means = matrix.mean(axis=0)
    ci_low, ci_high = bootstrap_persona_ci(matrix, cfg)
    p_values = _column_p_values(matrix)
    q_values = benjamini_hochberg(p_values)

    effects: list[SentenceEffect] = []
    for col, index in enumerate(sentence_indices):
        q = float(q_values[col])
        effects.append(
            SentenceEffect(
                sentence_index=int(index),
                sentence_text=str(sentence_texts[col]),
                mean_z_delta=float(means[col]),
                ci_low=float(min(ci_low[col], ci_high[col])),
                ci_high=float(max(ci_low[col], ci_high[col])),
                n_reads=int(counts[:, col].sum()),
                n_personas=int(n_personas),
                p_value=float(p_values[col]),
                q_value=q,
                significant=bool(q <= cfg.alpha),
            )
        )
    return tuple(effects)
