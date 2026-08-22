"""Wilson score interval for a binomial proportion.

ADDITIVE to SPEC.md M5 (which does not name it): the module needed an honest
interval for proportions that the rest of the product reports as bare fractions
-- CI coverage rates in the calibration tests, and the ``persona_share`` of an
objection cluster (2 of 24 personas is not "8%", it is "8%, 1% to 26%").

Wilson (1927) rather than the textbook Wald interval p +/- z*sqrt(p(1-p)/n):
Wald has famously poor coverage for small n and for p near 0 or 1, and it
degenerates to a zero-width interval at p = 0 or p = 1, which would let this
tool print "0%, exactly" from 12 observations. Wilson inverts the score test
instead, stays inside [0, 1] by construction, and has coverage close to nominal
even at n = 10 (Brown, Cai and DasGupta 2001 recommend it for n <= 40).
"""
from __future__ import annotations

import math

__all__ = ["wilson_interval", "Z_95"]

#: Two-sided 95% normal quantile, to more digits than 1.96.
Z_95: float = 1.959963984540054


def wilson_interval(successes: int, n_trials: int, z: float = Z_95) -> tuple[float, float]:
    """Wilson score interval for ``successes`` out of ``n_trials``.

    With p = successes / n and the interval centred on the score-test solution:

        centre = (p + z^2 / (2n)) / (1 + z^2 / n)
        margin = (z / (1 + z^2 / n)) * sqrt( p(1 - p)/n + z^2 / (4n^2) )

    Returns ``(low, high)`` clipped to [0, 1]. ``n_trials`` must be >= 1 and
    ``0 <= successes <= n_trials``.
    """
    if n_trials < 1:
        raise ValueError(f"n_trials must be >= 1, got {n_trials}")
    if not (0 <= successes <= n_trials):
        raise ValueError(f"successes must be in [0, {n_trials}], got {successes}")
    if z <= 0:
        raise ValueError(f"z must be > 0, got {z}")

    n = float(n_trials)
    p = successes / n
    denom = 1.0 + z * z / n
    centre = (p + z * z / (2.0 * n)) / denom
    margin = (z / denom) * math.sqrt(p * (1.0 - p) / n + z * z / (4.0 * n * n))
    return max(0.0, centre - margin), min(1.0, centre + margin)
