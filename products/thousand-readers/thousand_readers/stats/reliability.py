"""Split-half reliability: is this instrument stable enough to read at all?

The report OPENS with this number for a reason. A per-sentence delta is only
worth arguing with if a different half of the same panel would have ranked the
sentences the same way. If it would not, the honest thing the report can say is
"unstable: increase repeats or panel size", and it says exactly that rather than
quietly presenting a ranking built out of noise.

Method (NORMATIVE, SPEC.md M5, and restated in ``Reliability.method``):
randomly split the personas into halves, average each half's z-deltas per
sentence, correlate the two per-sentence vectors, repeat over many splits,
average the correlations in Fisher z space, then apply Spearman-Brown once.
"""
from __future__ import annotations

import math

import numpy as np
import numpy.typing as npt

from thousand_readers.types import Reliability, StatsConfig, stable_seed

__all__ = ["split_half_reliability"]

#: Fisher's z is undefined at |r| = 1, so correlations are clamped just inside.
_R_CLAMP: float = 0.999


def _pearson(a: npt.NDArray[np.float64], b: npt.NDArray[np.float64]) -> float | None:
    """Pearson r, or None when either vector is constant (r is undefined)."""
    a_centered = a - a.mean()
    b_centered = b - b.mean()
    denom = math.sqrt(float(a_centered @ a_centered) * float(b_centered @ b_centered))
    if denom == 0.0:
        return None
    return float(a_centered @ b_centered) / denom


def split_half_reliability(
    matrix: npt.NDArray[np.float64], cfg: StatsConfig
) -> Reliability:
    """Spearman-Brown corrected split-half reliability of the sentence profile.

    The splitting unit is the PERSONA, consistent with the bootstrap and the
    t-test: the question being asked is "would another panel of readers drawn
    the same way rank these sentences the same way?", so the halves must be
    halves of the panel.

    Repeated over ``cfg.reliability_splits`` deterministic random splits
    (``stable_seed("split-half", cfg.stats_seed, t)``) because a single split is
    itself a coin flip -- with 32 personas a lone split's r can move by 0.2
    depending on which half a couple of high-sensitivity readers land in, and
    reporting one such draw as THE reliability would be the same self-deception
    the rest of this module exists to avoid.

    The split correlations are averaged in Fisher z space (arctanh) rather than
    directly: r is bounded and its sampling distribution is skewed near +/-1, so
    a plain mean of correlations is biased toward zero. Spearman-Brown is then
    applied ONCE, to the averaged r: each split estimates the reliability of a
    HALF-SIZED panel, and r_sb = 2r / (1 + r) projects that back up to the panel
    the user actually paid for. Applying it per split and then averaging would
    compound the correction with the skew, which is why it happens last.

    A split whose half-vector is constant across sentences carries no ranking
    information; it contributes r = 0 and is disclosed in ``method``. If EVERY
    split is degenerate the matrix has no sentence-to-sentence variation at all
    and this raises rather than reporting a fabricated 0.
    """
    matrix = np.asarray(matrix, dtype=np.float64)
    if matrix.ndim != 2:
        raise ValueError(f"matrix must be 2-D (personas x sentences), got shape {matrix.shape}")
    n_personas, n_sentences = matrix.shape
    if n_personas < 4:
        raise ValueError(
            "split-half reliability needs at least 4 personas to form two halves of at "
            f"least 2, got {n_personas}. A panel this small cannot produce the stability "
            "number the report opens with; raise GridConfig.n_personas."
        )
    if n_sentences < 3:
        raise ValueError(
            "split-half reliability correlates two per-sentence vectors, so it needs at "
            f"least 3 measured sentences, got {n_sentences}. With fewer, there is no "
            "sentence ranking for a second half of the panel to agree or disagree with."
        )
    if not np.all(np.isfinite(matrix)):
        raise ValueError("matrix contains NaN or infinity; refusing to compute reliability")

    n_splits = int(cfg.reliability_splits)
    half = n_personas // 2
    z_values: list[float] = []
    n_degenerate = 0

    for split in range(n_splits):
        rng = np.random.default_rng(stable_seed("split-half", cfg.stats_seed, split))
        order = rng.permutation(n_personas)
        first = matrix[order[:half]].mean(axis=0)
        second = matrix[order[half:]].mean(axis=0)
        r = _pearson(first, second)
        if r is None:
            n_degenerate += 1
            r = 0.0
        z_values.append(math.atanh(max(-_R_CLAMP, min(_R_CLAMP, r))))

    if n_degenerate == n_splits:
        raise ValueError(
            "every split-half correlation was undefined: at least one half's per-sentence "
            "mean vector was constant in all "
            f"{n_splits} splits, so the matrix carries no sentence-to-sentence variation "
            "to be reliable about"
        )

    r_bar = float(np.tanh(np.mean(z_values)))
    denom = 1.0 + r_bar
    if denom <= 1e-12:
        spearman_brown = -1.0
    else:
        spearman_brown = max(-1.0, min(1.0, 2.0 * r_bar / denom))

    method = (
        f"Split-half reliability over {n_splits} random splits of the {n_personas} "
        f"personas into halves of {half} and {n_personas - half}. Each half's mean "
        f"z-delta per sentence forms a vector over the {n_sentences} measured sentences; "
        "the two vectors are correlated with Pearson r, the split correlations are "
        "averaged as Fisher z, and the average is corrected back to full panel size once "
        "with the Spearman-Brown formula 2r/(1+r). Splits are deterministic given the "
        "stats seed."
    )
    if n_degenerate:
        method += (
            f" {n_degenerate} of {n_splits} splits had a constant half-vector "
            "(correlation undefined) and contributed r = 0."
        )

    return Reliability(
        split_half_r=float(max(-1.0, min(1.0, r_bar))),
        spearman_brown=float(spearman_brown),
        n_splits=n_splits,
        method=method,
    )
