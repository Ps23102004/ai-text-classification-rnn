"""Benjamini-Hochberg false discovery rate control.

A 25-sentence document means 25 simultaneous hypothesis tests. At alpha = 0.05
and no correction, a document with nothing wrong with it produces a flagged
sentence in roughly 1 - 0.95^25 = 72% of runs, and the tool then confidently
points at a sentence chosen by noise. That failure is the thing that makes this
whole product category untrustworthy, so correction is mandatory and visible:
``SentenceEffect.significant`` is set from the corrected q-value alone.

BH rather than Bonferroni or Holm because the target here is the false
DISCOVERY rate (of the sentences we flag, what share are noise?), which is the
quantity a writer actually cares about, and because familywise methods are so
conservative on 25 correlated tests that real effects would be missed.
"""
from __future__ import annotations

from typing import Sequence

import numpy as np
import numpy.typing as npt

__all__ = ["benjamini_hochberg"]


def benjamini_hochberg(p_values: Sequence[float]) -> npt.NDArray[np.float64]:
    """BH-adjusted q-values, returned in the input order.

    Classic step-up (Benjamini and Hochberg 1995): sort the m p-values
    ascending, scale each by m / rank, then enforce monotonicity by taking a
    running minimum from the largest rank down, and clamp to [0, 1]:

        q_(i) = min over j >= i of ( p_(j) * m / j )

    Rejecting every hypothesis with q <= alpha controls the expected proportion
    of false discoveries among the rejected at alpha under independence and
    under positive regression dependence (Benjamini and Yekutieli 2001) -- the
    ablation tests share a panel and are positively dependent, which is the case
    BH is valid for.

    Hand-rolled rather than delegated so the exact rule is auditable here; the
    test suite cross-checks it against ``scipy.stats.false_discovery_control``
    and against the published worked example in the 1995 paper.
    """
    p = np.asarray(p_values, dtype=np.float64)
    if p.ndim != 1:
        raise ValueError(f"p_values must be one-dimensional, got shape {p.shape}")
    if p.size == 0:
        raise ValueError("p_values is empty; there is nothing to correct")
    if not np.all(np.isfinite(p)):
        raise ValueError("p_values contains NaN or infinity; refusing to correct silently")
    if np.any(p < 0.0) or np.any(p > 1.0):
        raise ValueError(f"p_values must all lie in [0, 1]; got min {p.min()}, max {p.max()}")

    m = p.size
    order = np.argsort(p, kind="stable")
    scaled = p[order] * m / np.arange(1, m + 1, dtype=np.float64)
    # Running minimum from the top rank downward makes q monotone in p.
    q_sorted = np.minimum.accumulate(scaled[::-1])[::-1]
    np.clip(q_sorted, 0.0, 1.0, out=q_sorted)
    q = np.empty(m, dtype=np.float64)
    q[order] = q_sorted
    return q
