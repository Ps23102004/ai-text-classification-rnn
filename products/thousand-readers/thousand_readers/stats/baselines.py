"""Per-persona baseline measurements: the reference every z-score divides by.

Each persona reads the UNABLATED document ``baseline_repeats`` times. Those
reads give that persona's own centre (``mean``) and scale (``sd_used``). Every
ablated read by that persona is then scored as

    z = (composite - mean_p) / sd_used_p

which is what makes a constitutionally harsh reader unable to skew the panel:
a persona who scores everything two points low has a low ``mean_p`` too, so its
z-scores carry only its RELATIVE reaction to the deletion, which is the only
thing the panel is entitled to average.

Pure numpy: no I/O, no backends, no model anywhere in this module.
"""
from __future__ import annotations

import math
from typing import Sequence

import numpy as np

from thousand_readers.types import (
    BASELINE_VARIANT_ID,
    PersonaBaseline,
    Read,
    Rubric,
    StatsConfig,
)

__all__ = ["compute_baselines"]


def compute_baselines(
    reads: Sequence[Read], rubric: Rubric, cfg: StatsConfig
) -> dict[str, PersonaBaseline]:
    """Baseline mean and z-denominator for every persona present in ``reads``.

    Only reads of the baseline variant are used. The returned mapping is keyed
    by persona id, in the order the personas first appear in ``reads`` (which is
    panel order when the caller is M4's runner).

    ``sd_used`` (NORMATIVE, SPEC.md M5) shrinks each persona's raw sd toward the
    panel's pooled sd and then floors it:

        w       = (n_p - 1) / (n_p - 1 + cfg.sd_shrink_k)
        pooled  = sqrt(mean over personas of sd_raw^2)
        sd_used = max(cfg.sd_floor, sqrt(w * sd_raw^2 + (1 - w) * pooled^2))

    WHY SHRINK AND FLOOR. The shipped grid gives each persona six baseline
    reads. The sampling distribution of a sd estimated from n = 6 draws has a
    relative standard error of roughly 1 / sqrt(2 * (n - 1)) = 32%: one persona
    in a panel of 32 will land near half the true sd purely by luck. Dividing
    that persona's z-scores by its own too-small sd would roughly double every
    delta it contributes, and because the panel mean is an unweighted average
    over personas, a single lucky-tight reader would then dominate every
    sentence effect in the report. Shrinking toward the pooled panel sd
    (James-Stein flavour: weight the noisy individual estimate by how much data
    stands behind it) bounds that failure mode, and the 0.25-raw-point floor
    bounds the pathological case where a persona returns the same composite
    every time (sd_raw = 0, z = +/- infinity). The shrinkage is deliberately
    partial rather than a full pool: the time-pressure axis is supposed to
    produce genuinely different reader noise levels (rushed readers are noisier
    than unhurried ones), and pooling those away would misstate the scale of
    every rushed persona's reaction. With n_p = 6 and k = 4, w = 5/9, so a
    persona keeps most of its own estimate and borrows the rest.
    """
    if cfg.sd_shrink_k < 0:
        raise ValueError(f"cfg.sd_shrink_k must be >= 0, got {cfg.sd_shrink_k}")

    # Group baseline composites per persona, preserving first-appearance order.
    composites: dict[str, list[float]] = {}
    for read in reads:
        if read.key.variant_id != BASELINE_VARIANT_ID:
            continue
        value = rubric.composite(read.scores)
        if not math.isfinite(value):
            raise ValueError(
                f"read {read.key.as_string()!r} has a non-finite composite ({value}); "
                "baselines cannot be computed from it"
            )
        composites.setdefault(read.key.persona_id, []).append(value)

    if not composites:
        raise ValueError(
            "no baseline reads found: compute_baselines needs reads with variant_id "
            f"{BASELINE_VARIANT_ID!r}, and the grid schedules baseline_repeats of them per persona"
        )

    thin = {pid: len(vals) for pid, vals in composites.items() if len(vals) < 2}
    if thin:
        detail = ", ".join(f"{pid}={n}" for pid, n in sorted(thin.items()))
        raise ValueError(
            "every persona needs at least 2 baseline reads to estimate a sd "
            f"(GridConfig.baseline_repeats >= 2 guarantees this); too few for: {detail}"
        )

    persona_ids = tuple(composites)
    values = [np.asarray(composites[pid], dtype=np.float64) for pid in persona_ids]
    counts = np.array([v.size for v in values], dtype=np.int64)
    means = np.array([float(v.mean()) for v in values], dtype=np.float64)
    sd_raw = np.array([float(v.std(ddof=1)) for v in values], dtype=np.float64)

    # Panel pooled sd: the root mean square of the per-persona sds. This is the
    # target the individual estimates are shrunk toward.
    pooled = float(np.sqrt(np.mean(sd_raw**2)))

    weights = (counts - 1) / (counts - 1 + cfg.sd_shrink_k)
    shrunk = np.sqrt(weights * sd_raw**2 + (1.0 - weights) * pooled**2)
    sd_used = np.maximum(cfg.sd_floor, shrunk)

    return {
        pid: PersonaBaseline(
            persona_id=pid,
            mean=float(means[i]),
            sd_raw=float(sd_raw[i]),
            sd_used=float(sd_used[i]),
            n_reads=int(counts[i]),
        )
        for i, pid in enumerate(persona_ids)
    }
