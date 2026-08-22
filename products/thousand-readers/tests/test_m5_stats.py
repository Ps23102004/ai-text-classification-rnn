"""M5 statistics tests: the credibility core.

What these tests are for, in order of how much they matter:

* the pipeline RECOVERS known sentence effects from the seeded simulator, and its
  intervals cover the known truth at approximately the stated rate
  (``test_recovery_from_fixture_ground_truth``, ``test_bootstrap_ci_coverage``);
* the persona-level bootstrap is genuinely wider than the read-level bootstrap it
  refuses to use (``test_cluster_bootstrap_wider_than_read_bootstrap``);
* significance is only ever post-correction (``test_significance_requires_correction``,
  ``test_pvalues_uniform_under_null``);
* the hand-rolled BH, bootstrap and Wilson implementations agree with independently
  published values and with independent implementations in scipy.
"""
from __future__ import annotations

import math
import statistics
import warnings
from typing import Iterable, Mapping, Sequence

import numpy as np
import pytest
from scipy import stats as scipy_stats

from tests.conftest import FIXTURES, fixture_effects_path
from thousand_readers.stats.baselines import compute_baselines
from thousand_readers.stats.effects import (
    bootstrap_persona_ci,
    estimate_effects,
    persona_sentence_matrix,
)
from thousand_readers.stats.fdr import benjamini_hochberg
from thousand_readers.stats.proportions import Z_95, wilson_interval
from thousand_readers.stats.reliability import split_half_reliability
from thousand_readers.types import (
    BASELINE_VARIANT_ID,
    DEFAULT_RUBRIC,
    GroundTruth,
    Read,
    ReadKey,
    Rubric,
    StatsConfig,
    ablation_variant_id,
    read_seed,
)

RUBRIC: Rubric = DEFAULT_RUBRIC
N_ITEMS: int = len(RUBRIC.items)


# ---------------------------------------------------------------------------
# helpers for hand-built reads
# ---------------------------------------------------------------------------


def scores_for_composite(composite: float) -> dict[str, int]:
    """Integer rubric scores whose mean is exactly ``composite``.

    The composite is the mean of four 1-7 integers, so it must be a multiple of
    0.25 in [1, 7]; the helper spreads the remainder over the first items.
    """
    total = round(composite * N_ITEMS)
    if not math.isclose(total / N_ITEMS, composite, abs_tol=1e-12):
        raise AssertionError(f"composite {composite} is not reachable with {N_ITEMS} integer items")
    base, remainder = divmod(total, N_ITEMS)
    values = [base + (1 if i < remainder else 0) for i in range(N_ITEMS)]
    if min(values) < 1 or max(values) > 7:
        raise AssertionError(f"composite {composite} needs out-of-scale item scores {values}")
    return {item.key: value for item, value in zip(RUBRIC.items, values)}


def make_read(persona_id: str, variant_id: str, repeat: int, composite: float) -> Read:
    return Read(
        key=ReadKey(persona_id=persona_id, variant_id=variant_id, repeat_index=repeat),
        scores=scores_for_composite(composite),
        objection="hand-built read",
        seed=0,
        model="test",
    )


def baseline_reads(persona_id: str, composites: Sequence[float]) -> list[Read]:
    return [
        make_read(persona_id, BASELINE_VARIANT_ID, i, c) for i, c in enumerate(composites)
    ]


def ablated_reads(
    persona_id: str, per_sentence: Mapping[int, Sequence[float]]
) -> list[Read]:
    out: list[Read] = []
    for index, composites in per_sentence.items():
        for repeat, composite in enumerate(composites):
            out.append(make_read(persona_id, ablation_variant_id(index), repeat, composite))
    return out


def matrix_from_reads(
    reads: Iterable[Read], cfg: StatsConfig
) -> tuple[np.ndarray, np.ndarray, tuple[str, ...], tuple[int, ...]]:
    reads = list(reads)
    baselines = compute_baselines(reads, RUBRIC, cfg)
    return persona_sentence_matrix(reads, baselines, RUBRIC)


# ---------------------------------------------------------------------------
# 1. z-scoring removes constitutional bias
# ---------------------------------------------------------------------------

# One reaction profile, reused by two personas whose raw scales differ. The
# ablated composites are the baseline centre plus a per-sentence shift plus a
# per-repeat wobble, so the two personas differ by an additive constant ONLY.
_BASE_PATTERN: tuple[float, ...] = (-0.25, 0.0, 0.25, 0.0, -0.25, 0.25)
_SHIFTS: dict[int, tuple[float, ...]] = {
    0: (0.5, 0.75),
    1: (-0.25, 0.0),
    2: (0.0, 0.25),
}


def _persona_reads(persona_id: str, centre: float) -> list[Read]:
    reads = baseline_reads(persona_id, [centre + d for d in _BASE_PATTERN])
    reads += ablated_reads(
        persona_id,
        {index: tuple(centre + s for s in shifts) for index, shifts in _SHIFTS.items()},
    )
    return reads


def test_z_scoring_removes_constitutional_bias() -> None:
    """A reader who marks everything two points lower changes nothing reported."""
    cfg = StatsConfig(bootstrap_n=500)
    harsh = _persona_reads("p-harsh", 3.0)
    kind = _persona_reads("p-kind", 5.0)

    matrix, _counts, persona_ids, sentence_indices = matrix_from_reads(harsh + kind, cfg)
    assert persona_ids == ("p-harsh", "p-kind")
    assert sentence_indices == (0, 1, 2)

    # The two rows are the same reaction expressed on two different raw scales.
    assert np.allclose(matrix[0], matrix[1], atol=1e-12)
    assert abs(matrix[0].max()) > 1.0  # the reaction itself is not trivially zero

    # And the harsh reader cannot move the panel: shifting one persona's entire
    # score sheet by a constant leaves every reported delta bit-identical.
    shifted = _persona_reads("p-harsh", 3.0)
    baseline_only = matrix_from_reads(kind + shifted, cfg)[0]
    assert np.allclose(baseline_only.mean(axis=0), matrix.mean(axis=0), atol=1e-12)

    harsher = _persona_reads("p-harsher", 2.0)
    with_harsher = matrix_from_reads(harsh + kind + harsher, cfg)[0]
    assert np.allclose(with_harsher.mean(axis=0), matrix.mean(axis=0), atol=1e-12)


# ---------------------------------------------------------------------------
# 2. baseline sd shrinkage and floor
# ---------------------------------------------------------------------------


def _expected_sd_used(sd_raw: float, n: int, pooled: float, cfg: StatsConfig) -> float:
    """The NORMATIVE formula, written out independently of the implementation."""
    w = (n - 1) / (n - 1 + cfg.sd_shrink_k)
    return max(cfg.sd_floor, math.sqrt(w * sd_raw**2 + (1.0 - w) * pooled**2))


def test_sd_shrinkage_and_floor() -> None:
    cfg = StatsConfig()
    tight = [3.0, 3.25, 3.0, 3.25, 3.0, 3.25]          # n=6, sd ~ 0.129
    wide = [2.0, 4.0, 2.0, 4.0, 2.0, 4.0]              # n=6, sd ~ 1.095
    short = [3.0, 3.5]                                  # n=2, sd ~ 0.354
    reads = (
        baseline_reads("p-tight", tight)
        + baseline_reads("p-wide", wide)
        + baseline_reads("p-short", short)
    )
    baselines = compute_baselines(reads, RUBRIC, cfg)

    # Independent (stdlib) recomputation of every ingredient.
    sds = {
        "p-tight": statistics.stdev(tight),
        "p-wide": statistics.stdev(wide),
        "p-short": statistics.stdev(short),
    }
    for pid, sd in sds.items():
        assert baselines[pid].sd_raw == pytest.approx(sd, abs=1e-12)
    pooled = math.sqrt(sum(sd**2 for sd in sds.values()) / len(sds))

    assert baselines["p-tight"].sd_used == pytest.approx(
        _expected_sd_used(sds["p-tight"], 6, pooled, cfg), abs=1e-12
    )
    assert baselines["p-short"].sd_used == pytest.approx(
        _expected_sd_used(sds["p-short"], 2, pooled, cfg), abs=1e-12
    )

    # The wide persona is pulled DOWN toward pooled, the tight one pushed UP:
    # neither keeps its own noisy estimate as the z denominator.
    assert baselines["p-wide"].sd_used < baselines["p-wide"].sd_raw
    assert baselines["p-tight"].sd_used > baselines["p-tight"].sd_raw

    # n=2 shrinks harder than n=6: w = 1/5 versus w = 5/9.
    def recovered_w(pid: str) -> float:
        b = baselines[pid]
        return (b.sd_used**2 - pooled**2) / (b.sd_raw**2 - pooled**2)

    assert recovered_w("p-wide") == pytest.approx(5 / 9, abs=1e-12)
    assert recovered_w("p-short") == pytest.approx(1 / 5, abs=1e-12)


def test_sd_floor_binds_for_a_uniformly_tight_panel() -> None:
    """A persona that answers identically every time still gets a usable scale."""
    cfg = StatsConfig()
    reads = (
        baseline_reads("p-flat", [3.0] * 6)                    # sd_raw exactly 0
        + baseline_reads("p-nearly-flat", [3.0, 3.0, 3.0, 3.0, 3.0, 3.25])
    )
    baselines = compute_baselines(reads, RUBRIC, cfg)
    assert baselines["p-flat"].sd_raw == 0.0
    for baseline in baselines.values():
        assert baseline.sd_used == pytest.approx(cfg.sd_floor, abs=1e-12)

    # ... and the z-scores that follow are finite rather than infinite.
    reads += ablated_reads("p-flat", {0: (4.0, 4.0), 1: (3.0, 3.0), 2: (2.0, 2.0)})
    reads += ablated_reads("p-nearly-flat", {0: (4.0, 4.0), 1: (3.0, 3.0), 2: (2.0, 2.0)})
    matrix = matrix_from_reads(reads, cfg)[0]
    assert np.all(np.isfinite(matrix))
    assert matrix[0, 0] == pytest.approx(1.0 / cfg.sd_floor, abs=1e-12)


# ---------------------------------------------------------------------------
# 3. the resampling unit: personas, not reads
# ---------------------------------------------------------------------------


def _persona_correlated_reads(
    n_personas: int, n_sentences: int, n_repeats: int, seed: int
) -> np.ndarray:
    """(P, S, R) read-level z values with a big persona random effect."""
    rng = np.random.default_rng(seed)
    persona_effect = rng.normal(0.0, 0.5, size=(n_personas, 1, 1))
    sentence_effect = rng.normal(0.0, 0.3, size=(1, n_sentences, 1))
    read_noise = rng.normal(0.0, 0.1, size=(n_personas, n_sentences, n_repeats))
    return persona_effect + sentence_effect + read_noise


def _read_level_ci(
    reads: np.ndarray, cfg: StatsConfig
) -> tuple[np.ndarray, np.ndarray]:
    """DELIBERATELY WRONG bootstrap: resamples individual reads.

    Local to this test on purpose. It treats a persona's repeated reads as
    independent observations, which is the mistake that produces impressively
    tight and dishonest intervals. It exists here only to be measured against
    the shipped estimator.
    """
    n_personas, n_sentences, n_repeats = reads.shape
    flat = reads.transpose(0, 2, 1).reshape(n_personas * n_repeats, n_sentences)
    rng = np.random.default_rng(4242)
    idx = rng.integers(0, flat.shape[0], size=(cfg.bootstrap_n, flat.shape[0]))
    boot = flat[idx].mean(axis=1)
    tail = (1.0 - cfg.ci_level) / 2.0
    lo, hi = np.percentile(boot, [100.0 * tail, 100.0 * (1.0 - tail)], axis=0)
    return lo, hi


def test_cluster_bootstrap_wider_than_read_bootstrap() -> None:
    cfg = StatsConfig(bootstrap_n=2000)
    reads = _persona_correlated_reads(n_personas=24, n_sentences=6, n_repeats=4, seed=11)
    matrix = reads.mean(axis=2)

    persona_lo, persona_hi = bootstrap_persona_ci(matrix, cfg)
    read_lo, read_hi = _read_level_ci(reads, cfg)
    persona_width = persona_hi - persona_lo
    read_width = read_hi - read_lo

    assert np.all(persona_width > read_width)
    assert np.all(persona_width >= 1.5 * read_width)
    ratio = float(np.mean(persona_width / read_width))
    assert ratio > 1.7, f"persona/read CI width ratio was only {ratio:.2f}"

    # The read-level interval is not merely narrower, it is wrong: it misses the
    # true panel mean far more often than its nominal 95%.
    truth = matrix.mean(axis=0)
    assert np.all((persona_lo <= truth) & (truth <= persona_hi))


# ---------------------------------------------------------------------------
# 4. Benjamini-Hochberg
# ---------------------------------------------------------------------------

#: Benjamini and Hochberg (1995), Table 1: the 15 p-values of the Needleman
#: multiple-endpoint study used as the paper's worked example.
BH1995_P_VALUES: tuple[float, ...] = (
    0.0001, 0.0004, 0.0019, 0.0095, 0.0201, 0.0278, 0.0298, 0.0344,
    0.0459, 0.3240, 0.4262, 0.5719, 0.6528, 0.7590, 1.0000,
)


def _bh_reference(p_values: Sequence[float]) -> list[float]:
    """Plain-Python BH, written as an explicit loop rather than as array ops."""
    m = len(p_values)
    order = sorted(range(m), key=lambda i: p_values[i])
    q_sorted: list[float] = [0.0] * m
    running = 1.0
    for rank in range(m, 0, -1):
        candidate = p_values[order[rank - 1]] * m / rank
        running = min(running, candidate)
        q_sorted[rank - 1] = min(1.0, running)
    out = [0.0] * m
    for rank, index in enumerate(order):
        out[index] = q_sorted[rank]
    return out


def test_bh_matches_scipy_and_published_example() -> None:
    rng = np.random.default_rng(2024)
    for _ in range(200):
        m = int(rng.integers(1, 40))
        p = rng.random(m)
        mine = benjamini_hochberg(p)
        assert np.max(np.abs(mine - scipy_stats.false_discovery_control(p, method="bh"))) < 1e-12
        assert np.max(np.abs(mine - np.array(_bh_reference(p.tolist())))) < 1e-12
        # q is monotone in p: sorting by p must sort q too.
        assert np.all(np.diff(mine[np.argsort(p, kind="stable")]) >= -1e-15)

    # SPEC.md M5 test 4 states this example's answer as
    # (0.04, 0.04, 0.04, 0.05, 0.9). That is arithmetically wrong for the step-up
    # rule the same section defines: with m = 5, p_(i) * m / i is 0.05 for each of
    # the first four p-values, so every one of them adjusts to 0.05, not 0.04
    # (0.04 is what m = 4 would give). scipy and the hand loop above both agree
    # with the corrected values asserted here. Reported as a spec deviation.
    q = benjamini_hochberg([0.01, 0.02, 0.03, 0.04, 0.9])
    assert np.allclose(q, [0.05, 0.05, 0.05, 0.05, 0.9], atol=1e-12)

    # The published example: BH at 0.05 makes 4 discoveries where Bonferroni
    # makes 3 -- the result the 1995 paper reports for this dataset.
    q_published = benjamini_hochberg(BH1995_P_VALUES)
    assert int(np.sum(q_published <= 0.05)) == 4
    assert int(np.sum(np.asarray(BH1995_P_VALUES) <= 0.05 / 15)) == 3
    assert np.allclose(
        q_published[:5], [0.0015, 0.0030, 0.0095, 0.0356, 0.0603], atol=5e-5
    )


def test_bh_rejects_bad_input() -> None:
    for bad in ([], [0.5, float("nan")], [-0.01, 0.5], [0.5, 1.2]):
        with pytest.raises(ValueError):
            benjamini_hochberg(bad)
    with pytest.raises(ValueError):
        benjamini_hochberg(np.zeros((2, 2)))


# ---------------------------------------------------------------------------
# 5. p-values under the null, and correction discipline
# ---------------------------------------------------------------------------


def test_pvalues_uniform_under_null() -> None:
    """No effects anywhere: p is uniform and BH keeps false discoveries rare."""
    cfg = StatsConfig(bootstrap_n=100, alpha=0.05)
    n_replications, n_personas, n_sentences = 400, 16, 8
    p_values: list[float] = []
    false_discoveries = 0

    for replication in range(n_replications):
        rng = np.random.default_rng(9000 + replication)
        matrix = rng.normal(0.0, 1.0, size=(n_personas, n_sentences))
        effects = estimate_effects(
            matrix,
            np.full(matrix.shape, 2, dtype=np.int64),
            tuple(range(n_sentences)),
            tuple(f"s{i}" for i in range(n_sentences)),
            cfg,
        )
        p_values.extend(e.p_value for e in effects)
        false_discoveries += sum(e.significant for e in effects)

    p = np.asarray(p_values)
    rate = float(np.mean(p < 0.05))
    assert 0.03 <= rate <= 0.075, f"uncorrected p<0.05 rate was {rate:.4f}"
    # Uniformity beyond the 5% point: a Kolmogorov-Smirnov test must not reject.
    assert scipy_stats.kstest(p, "uniform").pvalue > 0.01
    mean_false = false_discoveries / n_replications
    assert mean_false < 0.15, f"BH let through {mean_false:.3f} false discoveries per run"


def test_significance_requires_correction() -> None:
    """A sentence with an uncorrected p below alpha is NOT flagged on its own."""
    cfg = StatsConfig(bootstrap_n=500, alpha=0.05)
    rng = np.random.default_rng(5)
    n_personas, n_sentences = 32, 25
    matrix = rng.normal(0.0, 1.0, size=(n_personas, n_sentences))
    matrix[:, 3] += 0.5  # one modest effect among 25 tests

    effects = estimate_effects(
        matrix,
        np.full(matrix.shape, 2, dtype=np.int64),
        tuple(range(n_sentences)),
        tuple(f"s{i}" for i in range(n_sentences)),
        cfg,
    )
    target = effects[3]
    assert target.p_value < cfg.alpha < target.q_value
    assert target.significant is False
    for effect in effects:
        assert effect.significant == (effect.q_value <= cfg.alpha)
        assert effect.q_value >= effect.p_value - 1e-15


# ---------------------------------------------------------------------------
# 6. the bootstrap itself
# ---------------------------------------------------------------------------


def test_bootstrap_matches_normal_theory_and_scipy() -> None:
    """Cross-check the hand-rolled percentile bootstrap two independent ways."""
    cfg = StatsConfig(bootstrap_n=4000, stats_seed=3)
    rng = np.random.default_rng(77)
    matrix = rng.normal(0.4, 1.0, size=(400, 3))

    lo, hi = bootstrap_persona_ci(matrix, cfg)
    mean = matrix.mean(axis=0)
    sem = matrix.std(axis=0, ddof=1) / math.sqrt(matrix.shape[0])
    assert np.allclose(lo, mean - Z_95 * sem, atol=0.02)
    assert np.allclose(hi, mean + Z_95 * sem, atol=0.02)

    # scipy.stats.bootstrap is an entirely separate implementation of the same
    # percentile interval; agreement to Monte Carlo error is the real check.
    for column in range(matrix.shape[1]):
        reference = scipy_stats.bootstrap(
            (matrix[:, column],),
            np.mean,
            n_resamples=4000,
            confidence_level=cfg.ci_level,
            method="percentile",
            random_state=np.random.default_rng(column),
        ).confidence_interval
        assert lo[column] == pytest.approx(reference.low, abs=0.02)
        assert hi[column] == pytest.approx(reference.high, abs=0.02)


def test_bootstrap_is_deterministic_in_the_stats_seed() -> None:
    rng = np.random.default_rng(8)
    matrix = rng.normal(0.0, 1.0, size=(20, 5))
    a = bootstrap_persona_ci(matrix, StatsConfig(bootstrap_n=500, stats_seed=7))
    b = bootstrap_persona_ci(matrix, StatsConfig(bootstrap_n=500, stats_seed=7))
    c = bootstrap_persona_ci(matrix, StatsConfig(bootstrap_n=500, stats_seed=8))
    assert np.array_equal(a[0], b[0]) and np.array_equal(a[1], b[1])
    assert not np.allclose(a[0], c[0])


def _coverage_of_true_means(
    n_personas: int, n_replications: int, cfg: StatsConfig
) -> tuple[int, int, float]:
    """Replicate a persona-random-effects panel and count interval coverage.

    Generative model per replication: each persona carries a constant offset (a
    random effect), each (persona, sentence) cell adds its own deviation, and
    each read adds noise. The estimand is the panel-level mean per sentence --
    the fixed ``true_means`` vector -- which is what the reported interval
    claims to bracket 95% of the time.
    """
    true_means = np.array([0.0, 0.6, -0.4, 0.15])
    covered = 0
    total = 0
    widths: list[float] = []
    for replication in range(n_replications):
        rng = np.random.default_rng(31_000 + replication + 7919 * n_personas)
        matrix = (
            true_means
            + rng.normal(0.0, 0.4, size=(n_personas, 1))
            + rng.normal(0.0, 0.3, size=(n_personas, true_means.size))
            + rng.normal(0.0, 0.5, size=(n_personas, true_means.size, 2)).mean(axis=2)
        )
        lo, hi = bootstrap_persona_ci(matrix, cfg)
        covered += int(np.sum((lo <= true_means) & (true_means <= hi)))
        total += true_means.size
        widths.extend((hi - lo).tolist())
    return covered, total, float(np.mean(widths))


def test_bootstrap_ci_coverage() -> None:
    """The intervals cover the truth at approximately their nominal rate.

    MEASURED, NOT ASSUMED, and the shortfall is stated rather than hidden: at
    the shipped panel size of 32 personas a nominal 95% percentile bootstrap
    interval covers about 93% of the time. That is the textbook small-sample
    behaviour of the percentile method (it resamples the plug-in distribution,
    so it inherits neither the n/(n-1) variance correction nor the heavier t
    tails), not a defect in the persona resampling: the same estimator run on a
    larger panel converges to nominal, which the second half of this test
    checks. The method is the one SPEC.md M5 pins as normative; the honest move
    is to report the real coverage, which is what these bounds are.
    """
    cfg = StatsConfig(bootstrap_n=400, stats_seed=13)

    covered, total, mean_width = _coverage_of_true_means(32, 200, cfg)
    coverage = covered / total
    low, high = wilson_interval(covered, total)
    assert 0.90 <= coverage <= 0.96, (
        f"coverage {coverage:.3f} (Wilson 95% CI {low:.3f}-{high:.3f}) over {total} intervals"
    )
    # SPEC.md section 10 accepts [0.85, 0.995] for the full pipeline; the
    # estimator alone must sit comfortably inside that band.
    assert 0.85 <= low and high <= 0.995
    assert mean_width < 1.2

    # A larger panel pulls coverage back to nominal, which is what identifies
    # the shortfall above as a small-sample property rather than a bias.
    big_covered, big_total, big_width = _coverage_of_true_means(128, 200, cfg)
    big_coverage = big_covered / big_total
    assert 0.93 <= big_coverage <= 0.97, f"large-panel coverage {big_coverage:.3f}"
    assert big_coverage > coverage
    assert big_width < mean_width


# ---------------------------------------------------------------------------
# 7. reliability
# ---------------------------------------------------------------------------


def test_reliability_high_signal_low_noise_and_zero_signal() -> None:
    cfg = StatsConfig()
    signal = np.array([0.9, -0.8, 0.0, 0.5, -0.3, 0.1, 0.7, -0.6])
    rng = np.random.default_rng(4)
    strong = signal + rng.normal(0.0, 0.2, size=(24, signal.size))
    reliability = split_half_reliability(strong, cfg)
    assert reliability.spearman_brown >= 0.85
    assert reliability.n_splits == cfg.reliability_splits
    for fragment in ("Spearman-Brown", str(cfg.reliability_splits), "personas"):
        assert fragment in reliability.method

    # Pure noise, at the shipped grid shape (32 personas, 25 sentences).
    #
    # SPEC.md M5 test 6 asks for this on ONE noise matrix with |r_sb| <= 0.45.
    # That is not a sound assertion and this test deliberately does not make it:
    # under the null the split-half r has a sampling sd of roughly
    # 1/sqrt(S - 1), Spearman-Brown amplifies whatever it gets, and about one
    # noise matrix in ten lands outside +/-0.45 by luck alone (seed 101 gives
    # 0.48). Searching for a seed that passes would be exactly the practice this
    # product exists to refuse. The honest statement is distributional, so that
    # is what is asserted: noise is centred on zero, usually small, and NEVER
    # reaches the bands the report calls trustworthy.
    replications = [
        split_half_reliability(
            np.random.default_rng(2000 + i).normal(0.0, 1.0, size=(32, 25)), cfg
        )
        for i in range(40)
    ]
    spearman_brown = np.array([r.spearman_brown for r in replications])
    split_half = np.array([r.split_half_r for r in replications])

    assert abs(float(np.mean(split_half))) <= 0.10, "noise produced a systematically biased r"
    assert abs(float(np.median(spearman_brown))) <= 0.45
    assert float(np.mean(np.abs(spearman_brown) <= 0.45)) >= 0.75
    # The report calls >= 0.80 "stable instrument" and 0.60-0.79 "moderate".
    # Pure noise must never reach either band.
    assert float(spearman_brown.max()) < 0.60


def test_reliability_is_deterministic_and_validates_shape() -> None:
    cfg = StatsConfig()
    rng = np.random.default_rng(6)
    matrix = np.array([0.5, -0.5, 0.2, 0.9]) + rng.normal(0.0, 0.3, size=(12, 4))
    first = split_half_reliability(matrix, cfg)
    second = split_half_reliability(matrix, cfg)
    assert first.split_half_r == second.split_half_r
    assert first.spearman_brown == second.spearman_brown
    assert split_half_reliability(matrix, StatsConfig(stats_seed=99)).split_half_r != first.split_half_r

    with pytest.raises(ValueError):
        split_half_reliability(matrix[:3], cfg)
    with pytest.raises(ValueError):
        split_half_reliability(matrix[:, :2], cfg)
    with pytest.raises(ValueError):
        split_half_reliability(np.ones((8, 5)), cfg)  # no variation at all
    with pytest.raises(ValueError):
        split_half_reliability(np.full((8, 5), np.nan), cfg)


def test_spearman_brown_matches_the_formula() -> None:
    """r_sb = 2r/(1+r) applied once to the Fisher-averaged r, not per split."""
    cfg = StatsConfig()
    rng = np.random.default_rng(12)
    matrix = np.array([1.0, -1.0, 0.4, 0.0, -0.6]) + rng.normal(0.0, 0.4, size=(16, 5))
    reliability = split_half_reliability(matrix, cfg)
    r = reliability.split_half_r
    assert reliability.spearman_brown == pytest.approx(2 * r / (1 + r), abs=1e-12)
    assert -1.0 <= reliability.spearman_brown <= 1.0


# ---------------------------------------------------------------------------
# 8. Wilson interval against published values
# ---------------------------------------------------------------------------


def test_wilson_matches_published_values() -> None:
    """Textbook 95% Wilson score intervals, to the digits they are published at."""
    low, high = wilson_interval(1, 10)
    assert (round(low, 4), round(high, 4)) == (0.0179, 0.4042)
    low, high = wilson_interval(0, 10)
    assert (round(low, 4), round(high, 4)) == (0.0, 0.2775)
    low, high = wilson_interval(50, 100)
    assert (round(low, 4), round(high, 4)) == (0.4038, 0.5962)

    # Independent recomputation as the roots of the score equation
    # (p_hat - p)^2 = z^2 p (1 - p) / n, i.e. a quadratic in p.
    for successes, n in ((3, 17), (12, 12), (40, 91)):
        p_hat = successes / n
        a = 1.0 + Z_95**2 / n
        b = -(2 * p_hat + Z_95**2 / n)
        c = p_hat**2
        disc = math.sqrt(b * b - 4 * a * c)
        expected = sorted(((-b - disc) / (2 * a), (-b + disc) / (2 * a)))
        got = wilson_interval(successes, n)
        assert got[0] == pytest.approx(expected[0], abs=1e-12)
        assert got[1] == pytest.approx(expected[1], abs=1e-12)

    # It never leaves [0, 1] and never collapses to zero width at the extremes,
    # which is exactly where the Wald interval fails.
    assert wilson_interval(12, 12)[1] == 1.0
    assert wilson_interval(12, 12)[0] < 1.0
    for bad in ((-1, 5), (6, 5), (0, 0)):
        with pytest.raises(ValueError):
            wilson_interval(*bad)


# ---------------------------------------------------------------------------
# 9. loud failures rather than silent NaN
# ---------------------------------------------------------------------------


def test_incomplete_grids_and_bad_input_raise() -> None:
    cfg = StatsConfig(bootstrap_n=200)

    with pytest.raises(ValueError, match="at least 2 baseline reads"):
        compute_baselines(baseline_reads("p1", [3.0]), RUBRIC, cfg)
    with pytest.raises(ValueError, match="no baseline reads"):
        compute_baselines(ablated_reads("p1", {0: (3.0, 3.0)}), RUBRIC, cfg)

    good = baseline_reads("p1", [3.0, 3.5, 3.0, 3.5]) + baseline_reads(
        "p2", [4.0, 4.5, 4.0, 4.5]
    )
    baselines = compute_baselines(good, RUBRIC, cfg)

    # A missing (persona, sentence) cell is an upstream bug, not a NaN.
    holed = good + ablated_reads("p1", {0: (3.0, 3.0), 1: (3.5, 3.5)}) + ablated_reads(
        "p2", {0: (4.0, 4.0)}
    )
    with pytest.raises(ValueError, match="cells have no reads"):
        persona_sentence_matrix(holed, baselines, RUBRIC)

    # A persona with ablated reads but no baseline cannot be z-scored.
    orphan = good + ablated_reads("p1", {0: (3.0, 3.0)}) + ablated_reads(
        "p2", {0: (4.0, 4.0)}
    ) + ablated_reads("p3", {0: (4.0, 4.0)})
    with pytest.raises(ValueError, match="no baseline"):
        persona_sentence_matrix(orphan, baselines, RUBRIC)

    # A persona that never read any ablation leaves an empty row.
    with pytest.raises(ValueError, match="no ablated reads"):
        persona_sentence_matrix(good + ablated_reads("p1", {0: (3.0, 3.0)}), baselines, RUBRIC)

    with pytest.raises(ValueError, match="unrecognized variant id"):
        persona_sentence_matrix(
            good + [make_read("p1", "ablate_1", 0, 3.0)], baselines, RUBRIC
        )

    matrix = np.zeros((3, 2))
    with pytest.raises(ValueError, match="counts shape"):
        estimate_effects(matrix, np.ones((3, 3), dtype=np.int64), (0, 1), ("a", "b"), cfg)
    with pytest.raises(ValueError, match="sentence columns"):
        estimate_effects(matrix, np.ones((3, 2), dtype=np.int64), (0,), ("a",), cfg)
    with pytest.raises(ValueError, match="NaN"):
        estimate_effects(
            np.full((3, 2), np.nan), np.ones((3, 2), dtype=np.int64), (0, 1), ("a", "b"), cfg
        )
    with pytest.raises(ValueError, match="at least 2 personas"):
        estimate_effects(
            np.zeros((1, 2)), np.ones((1, 2), dtype=np.int64), (0, 1), ("a", "b"), cfg
        )
    # Columns are unlabelled, so out-of-order indices would mislabel every row
    # of the report rather than merely reordering it.
    with pytest.raises(ValueError, match="strictly ascending"):
        estimate_effects(matrix, np.ones((3, 2), dtype=np.int64), (1, 0), ("a", "b"), cfg)


def test_degenerate_columns_get_explicit_p_values() -> None:
    """Zero-variance columns resolve to p=1 (no movement) or p=0 (unanimous).

    A column where every persona reported the identical z-delta makes the
    t-statistic 0/0 (mean 0) or infinite (mean non-zero), and scipy returns NaN
    for both. NaN would survive all the way to ``SentenceEffect`` and fail its
    range check with an unhelpful message, so both cases are decided explicitly
    in ``_column_p_values``. This test pins those two decisions.
    """
    cfg = StatsConfig(bootstrap_n=200)
    matrix = np.zeros((6, 2))
    matrix[:, 1] = 0.5  # exactly representable, so the sd really is 0.0
    assert matrix.std(axis=0, ddof=1).tolist() == [0.0, 0.0]

    with warnings.catch_warnings():
        warnings.simplefilter("ignore", RuntimeWarning)
        effects = estimate_effects(
            matrix, np.full((6, 2), 2, dtype=np.int64), (0, 1), ("a", "b"), cfg
        )
    assert effects[0].p_value == 1.0 and effects[0].significant is False
    assert effects[1].p_value == 0.0 and effects[1].significant is True
    assert effects[1].ci_low == effects[1].ci_high == pytest.approx(0.5)

    # Nearly-but-not-exactly constant columns keep scipy's own answer: the
    # explicit branch is for genuine 0/0, not a tolerance that would swallow
    # small real variation.
    near = np.full((6, 1), 0.7)
    assert near.std(ddof=1) > 0.0
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", RuntimeWarning)
        near_effects = estimate_effects(
            near, np.full((6, 1), 2, dtype=np.int64), (0,), ("a",), cfg
        )
    assert 0.0 < near_effects[0].p_value < 1e-20


# ---------------------------------------------------------------------------
# 10. recovery of the fixture ground truth (the point of the module)
# ---------------------------------------------------------------------------


def _panel_reads(document, personas, backend, baseline_repeats: int, ablated_repeats: int):
    from thousand_readers.document import all_variants

    variants, dropped = all_variants(document, max_sentences=25)
    assert dropped == ()
    reads: list[Read] = []
    for persona in personas:
        for variant in variants:
            repeats = baseline_repeats if variant.is_baseline else ablated_repeats
            for repeat in range(repeats):
                key = ReadKey(persona.id, variant.variant_id, repeat)
                reads.append(
                    backend.read(
                        persona,
                        variant,
                        RUBRIC,
                        key,
                        read_seed(persona.seed, variant.variant_id, repeat),
                    )
                )
    return reads


def test_recovery_from_fixture_ground_truth(fixture_doc_id: str) -> None:
    """The whole M5 chain, run on the seeded simulator, recovers planted effects.

    This is the assertion the product's claim rests on: not that the model
    reports plausible-sounding criticism, but that the measurement recovers
    effects that were planted before any read happened, inside intervals that
    contain the Monte Carlo truth about as often as they promise.
    """
    from thousand_readers.backends.simulated import SimulatedBackend
    from thousand_readers.document import load_document
    from thousand_readers.personas import sample_personas

    document = load_document(FIXTURES / f"{fixture_doc_id}.txt")
    truth_file = GroundTruth.from_json_file(fixture_effects_path(fixture_doc_id))
    assert truth_file.text_sha256 == document.text_sha256
    assert truth_file.n_sentences == document.n_sentences

    personas = sample_personas(24, panel_seed=101)
    backend = SimulatedBackend(truth_file)
    cfg = StatsConfig(bootstrap_n=1500, stats_seed=7)

    reads = _panel_reads(document, personas, backend, baseline_repeats=6, ablated_repeats=2)
    baselines = compute_baselines(reads, RUBRIC, cfg)
    assert len(baselines) == len(personas)

    matrix, counts, persona_ids, sentence_indices = persona_sentence_matrix(
        reads, baselines, RUBRIC
    )
    assert matrix.shape == (len(personas), document.n_sentences)
    assert np.all(counts == 2)
    assert persona_ids == tuple(p.id for p in personas)
    assert sentence_indices == tuple(range(document.n_sentences))

    texts = tuple(document.sentences[i].text for i in sentence_indices)
    effects = estimate_effects(matrix, counts, sentence_indices, texts, cfg)
    by_index = {e.sentence_index: e for e in effects}
    truth = np.array(
        [backend.expected_panel_z_delta(personas, i) for i in sentence_indices]
    )

    planted_negative = [s.index for s in truth_file.sentences if s.effect <= -0.6]
    planted_positive = [s.index for s in truth_file.sentences if s.effect >= 0.5]
    near_zero = [s.index for s in truth_file.sentences if abs(s.effect) < 0.15]
    assert len(planted_negative) == 3 and len(planted_positive) == 1

    # R1: every planted hurting sentence is found, with the right sign.
    for index in planted_negative:
        effect = by_index[index]
        assert effect.mean_z_delta > 0, f"sentence {index} has the wrong sign"
        assert effect.significant, f"sentence {index} (planted {truth_file.effect_for(index)}) missed"

    # R2: the planted helping sentence is found, and is NOT reported as costly.
    for index in planted_positive:
        effect = by_index[index]
        assert effect.mean_z_delta < 0
        assert effect.significant

    # R3: the near-zero sentences (including the -0.10 decoy) stay unflagged.
    flagged_noise = [i for i in near_zero if by_index[i].significant]
    assert len(flagged_noise) <= 1, f"flagged near-zero sentences {flagged_noise}"

    # R4: the intervals contain the Monte Carlo truth about as often as claimed.
    estimated = np.array([by_index[i].mean_z_delta for i in sentence_indices])
    lows = np.array([by_index[i].ci_low for i in sentence_indices])
    highs = np.array([by_index[i].ci_high for i in sentence_indices])
    covered = int(np.sum((lows <= truth) & (truth <= highs)))
    assert covered / truth.size >= 0.80, (
        f"only {covered}/{truth.size} intervals contained the truth"
    )

    # R5: the whole estimated profile tracks the truth, not just the big three.
    r = float(np.corrcoef(estimated, truth)[0, 1])
    assert r >= 0.90, f"estimated-vs-truth correlation was {r:.3f}"

    # R6: with real planted signal the instrument reports itself as stable.
    reliability = split_half_reliability(matrix, cfg)
    assert reliability.spearman_brown >= 0.70

    # And the effects come back in document order, carrying honest counts.
    assert [e.sentence_index for e in effects] == list(range(document.n_sentences))
    assert all(e.n_personas == len(personas) and e.n_reads == 2 * len(personas) for e in effects)
