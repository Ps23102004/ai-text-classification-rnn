"""Calibration statistics (M5): pure numpy/stdlib, no model anywhere.

This module turns roughly forty hand labels into the four numbers the user
takes to their lawyer: the threshold, the precision and recall at it, the
uncertainty on both, and -- the one that actually answers "did we get
everything?" -- the estimated number of relevant messages the threshold MISSED,
with an interval.

Everything here is weighted. ``sample.stratified_sample`` deliberately
over-samples the sparse high-score strata, so the labeled set is not a
miniature of the population and unweighted counts over it are biased upward.
Each labeled event therefore carries ``w_i = N_bin(i) / n_bin(i)`` -- the
population count of its stratum over the number of labels actually collected
in that stratum -- which is the Horvitz-Thompson inverse-inclusion-probability
weight. Weighted true/false positive and false negative "counts" are then
estimates of the population confusion matrix, on the scale of real messages in
the store, which is what makes "you probably missed 3 messages" a sentence
about the archive rather than about the sample.

Scope of every estimate here, stated once and repeated in the rendered report:
they describe the population of JUDGED events. Relevant messages that
retrieval never surfaced, that the judge failed on, or that were never ingested
are outside this estimator entirely. That is why the coverage report exists and
why nothing in this module may be phrased as completeness.
"""
from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass

import numpy as np

from exhibit_a.calibrate.sample import StratifiedSample
from exhibit_a.types import (
    CalibrationResult,
    ConfidenceInterval,
    Label,
    RelevanceJudgment,
)

#: Two-sided 95% normal quantile. Kept as a module constant so every interval
#: in the product uses the same one and the report can name it.
Z_95: float = 1.959964
#: Default sweep grid: 0.00 .. 1.00 inclusive, step 0.02.
DEFAULT_THRESHOLD_STEP: float = 0.02
#: The default recall floor. Evidence work is recall-first (see
#: ``choose_threshold``).
DEFAULT_TARGET_RECALL: float = 0.90


def default_thresholds(step: float = DEFAULT_THRESHOLD_STEP) -> np.ndarray:
    """The candidate operating points: 0.00 to 1.00 inclusive, step ``step``.

    Rounded to 10 decimals so a chosen threshold compares and prints cleanly
    (0.02, not 0.020000000000000004).
    """
    if not (0.0 < step <= 1.0):
        raise ValueError("threshold step must be in (0, 1]")
    count = int(round(1.0 / step)) + 1
    return np.round(np.linspace(0.0, 1.0, count), 10)


# ---------------------------------------------------------------------------
# Wilson intervals and effective sample size
# ---------------------------------------------------------------------------


def wilson_interval(
    successes: float, n: float, z: float = Z_95
) -> ConfidenceInterval:
    """Wilson score interval for a proportion.

    Chosen over the textbook normal (Wald) interval because Wald is useless
    exactly where this tool lives: small samples and proportions near 0 or 1.
    Wald reports [1.0, 1.0] for 10 successes out of 10 -- certainty from ten
    observations -- while Wilson reports [0.722, 1.0]. Overstating certainty
    to a court is the failure mode this whole product exists to avoid.

    Accepts non-integer ``successes`` and ``n`` because weighted (Horvitz-
    Thompson) counts are not integers; ``n`` is then an effective sample size
    (see :func:`effective_sample_size`).

    ``n == 0`` returns ``[0.0, 1.0]``: total ignorance, stated as such rather
    than dressed up as a point estimate.
    """
    if math.isnan(successes) or math.isnan(n):
        raise ValueError("wilson_interval received NaN")
    if n < 0:
        raise ValueError("wilson_interval: n must be >= 0")
    if n == 0:
        return ConfidenceInterval(0.0, 1.0)
    if successes < -1e-9 or successes > n + 1e-9:
        raise ValueError(
            f"wilson_interval: successes ({successes!r}) must lie in [0, n] "
            f"with n = {n!r}"
        )
    s = min(max(successes, 0.0), n)
    p = s / n
    z2 = z * z
    denom = 1.0 + z2 / n
    center = (p + z2 / (2.0 * n)) / denom
    half = (z / denom) * math.sqrt(p * (1.0 - p) / n + z2 / (4.0 * n * n))
    low = center - half
    high = center + half
    # At p = 0 the algebra gives low = 0 exactly and at p = 1 it gives
    # high = (1 + z^2/n) / (1 + z^2/n) = 1 exactly; float arithmetic can land
    # a few ulps off, so pin the exact endpoints and clamp the rest.
    low = 0.0 if s <= 0.0 else max(0.0, low)
    high = 1.0 if s >= n else min(1.0, high)
    return ConfidenceInterval(low, high)


def effective_sample_size(weights: Sequence[float]) -> float:
    """Kish effective sample size: ``(sum w)^2 / sum(w^2)``.

    Used as the ``n`` for intervals on weighted estimates. Ten labels carrying
    wildly unequal weights carry less information than ten equally weighted
    ones, and Kish's ESS is the standard way to say how much less: it equals
    the raw count when all weights are equal and shrinks as they spread.

    This is an APPROXIMATION -- it accounts for weight variation but not for
    the stratification's own variance reduction, so relative to a full
    stratified variance estimator it is conservative (wider intervals). For a
    tool whose failure mode is overclaiming, erring wide is the right
    direction. Empty or all-zero weights give 0.0, which ``wilson_interval``
    turns into a declared [0, 1].
    """
    total = 0.0
    total_sq = 0.0
    for w in weights:
        if w < 0:
            raise ValueError("weights must be >= 0")
        total += w
        total_sq += w * w
    if total_sq <= 0.0:
        return 0.0
    return (total * total) / total_sq


# ---------------------------------------------------------------------------
# Weighted labels and confusion counts
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class WeightedLabel:
    """One hand label, joined to its model score and its stratum weight."""

    event_id: str
    score: float
    relevant: bool
    bin_index: int
    weight: float

    def __post_init__(self) -> None:
        if self.weight < 0:
            raise ValueError("WeightedLabel.weight must be >= 0")


@dataclass(frozen=True, slots=True)
class WeightedConfusion:
    """Estimated POPULATION confusion counts at one threshold.

    These are not label counts: they are Horvitz-Thompson estimates on the
    scale of judged messages in the store, which is why they are floats.
    """

    threshold: float
    tp: float
    fp: float
    fn: float
    tn: float

    @property
    def selected(self) -> float:
        return self.tp + self.fp

    @property
    def positives(self) -> float:
        return self.tp + self.fn

    @property
    def precision(self) -> float:
        """Precision, with the stated convention that selecting nothing has
        precision 1.0 (vacuously, no wrong message was included)."""
        if self.selected <= 0.0:
            return 1.0
        return self.tp / self.selected

    @property
    def recall(self) -> float:
        if self.positives <= 0.0:
            raise ValueError(
                "no positive labels; label more or lower the sampling floor"
            )
        return self.tp / self.positives

    @property
    def f1(self) -> float:
        p, r = self.precision, self.recall
        if p + r <= 0.0:
            return 0.0
        return 2.0 * p * r / (p + r)


def weighted_labels(
    judgments: Sequence[RelevanceJudgment],
    labels: Sequence[Label],
    sample: StratifiedSample,
) -> tuple[WeightedLabel, ...]:
    """Join labels to scores and stratum weights.

    Labels for events outside the sample are dropped: an event that was never
    in the sampling frame has no defined inclusion probability, so weighting it
    is impossible and counting it unweighted would silently reintroduce the
    bias this module exists to remove. Labels for sampled events that have no
    judgment are dropped for the same reason (no score, no threshold decision).
    Duplicate labels for one event keep the LAST one: labeling is human and
    corrections must win. Order is deterministic (sample order).
    """
    scores: dict[str, float] = {}
    for j in judgments:
        if j.event_id not in scores:
            scores[j.event_id] = float(j.score)

    latest: dict[str, Label] = {}
    for lbl in labels:
        if lbl.event_id in sample.bin_of_event and lbl.event_id in scores:
            latest[lbl.event_id] = lbl

    labeled_counts = sample.labeled_bin_counts(list(latest.values()))
    out: list[WeightedLabel] = []
    for eid in sample.event_ids:
        lbl = latest.get(eid)
        if lbl is None:
            continue
        b = sample.bin_of_event[eid]
        n_bin = labeled_counts[b]
        # n_bin >= 1 here by construction: this event is itself a label in b.
        weight = sample.population_bin_counts[b] / n_bin
        out.append(
            WeightedLabel(
                event_id=eid,
                score=scores[eid],
                relevant=bool(lbl.relevant),
                bin_index=b,
                weight=weight,
            )
        )
    return tuple(out)


def confusion_at(
    weighted: Sequence[WeightedLabel], threshold: float
) -> WeightedConfusion:
    """Estimated population confusion counts at ``threshold`` (score >= t)."""
    tp = fp = fn = tn = 0.0
    for wl in weighted:
        selected = wl.score >= threshold
        if selected and wl.relevant:
            tp += wl.weight
        elif selected:
            fp += wl.weight
        elif wl.relevant:
            fn += wl.weight
        else:
            tn += wl.weight
    return WeightedConfusion(threshold=float(threshold), tp=tp, fp=fp, fn=fn, tn=tn)


# ---------------------------------------------------------------------------
# The sweep
# ---------------------------------------------------------------------------


def sweep(
    judgments: Sequence[RelevanceJudgment],
    labels: Sequence[Label],
    sample: StratifiedSample,
    *,
    thresholds: Sequence[float] | None = None,
) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """Weighted precision / recall / F1 at every candidate threshold.

    Returns ``(thresholds, precision, recall, f1)`` as parallel float arrays.

    Conventions, stated because they are choices and not facts:
    - a threshold that selects nothing has precision 1.0 (vacuous: nothing
      wrong was included). It has recall 0.0, so it never wins the default
      recall-first policy;
    - zero weighted positives raises ``ValueError`` rather than returning
      zeros, because a recall curve with no relevant messages in the sample is
      not a measurement and must not be printed as one.
    """
    grid = (
        default_thresholds() if thresholds is None
        else np.asarray(thresholds, dtype=float)
    )
    if grid.ndim != 1 or grid.size == 0:
        raise ValueError("thresholds must be a non-empty 1-D sequence")

    weighted = weighted_labels(judgments, labels, sample)
    if not weighted:
        raise ValueError(
            "no usable labels; label events from the stratified sample first"
        )
    if not any(wl.relevant for wl in weighted):
        raise ValueError(
            "no positive labels; label more or lower the sampling floor"
        )

    precision = np.empty(grid.size, dtype=float)
    recall = np.empty(grid.size, dtype=float)
    f1 = np.empty(grid.size, dtype=float)
    for i, t in enumerate(grid):
        conf = confusion_at(weighted, float(t))
        precision[i] = conf.precision
        recall[i] = conf.recall
        f1[i] = conf.f1
    return grid, precision, recall, f1


def sweep_unweighted(
    judgments: Sequence[RelevanceJudgment],
    labels: Sequence[Label],
    sample: StratifiedSample,
    *,
    thresholds: Sequence[float] | None = None,
) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """The same sweep with every weight forced to 1.0 -- DIAGNOSTIC ONLY.

    This is what the numbers would look like if the stratified sample were
    mistaken for a random one. It is exposed so the bias is demonstrable (the
    M5 tests compare it against a census, and it loses), never so it can be
    reported to a user. Additive to SPEC.md.
    """
    grid = (
        default_thresholds() if thresholds is None
        else np.asarray(thresholds, dtype=float)
    )
    weighted = weighted_labels(judgments, labels, sample)
    flat = tuple(
        WeightedLabel(
            event_id=wl.event_id,
            score=wl.score,
            relevant=wl.relevant,
            bin_index=wl.bin_index,
            weight=1.0,
        )
        for wl in weighted
    )
    if not flat:
        raise ValueError("no usable labels")
    if not any(wl.relevant for wl in flat):
        raise ValueError(
            "no positive labels; label more or lower the sampling floor"
        )
    precision = np.empty(grid.size, dtype=float)
    recall = np.empty(grid.size, dtype=float)
    f1 = np.empty(grid.size, dtype=float)
    for i, t in enumerate(grid):
        conf = confusion_at(flat, float(t))
        precision[i] = conf.precision
        recall[i] = conf.recall
        f1[i] = conf.f1
    return grid, precision, recall, f1


# ---------------------------------------------------------------------------
# Threshold choice
# ---------------------------------------------------------------------------

#: The asymmetry that drives the default policy. Shown to the user verbatim.
RECALL_FIRST_RATIONALE = (
    "For evidence work, missing a relevant message (low recall) is worse than "
    "reviewing extra ones (low precision): an extra message costs you and your "
    "lawyer a few seconds of reading, while a missing one can lose the point "
    "it would have proved."
)


def choose_threshold(
    thresholds: np.ndarray,
    precision: np.ndarray,
    recall: np.ndarray,
    *,
    target_recall: float = DEFAULT_TARGET_RECALL,
) -> tuple[float, str]:
    """Pick an operating point. DEFAULTS TO HIGH RECALL, and says so.

    Rule: the HIGHEST threshold whose measured (weighted) recall is at least
    ``target_recall``. Recall is non-increasing in the threshold, so the
    highest such threshold is the most precise point that still clears the
    recall floor -- precision is maximized subject to the recall constraint,
    not traded against it.

    If no threshold reaches the floor, falls back to the maximum-recall
    threshold (ties broken toward higher precision) and the returned policy
    string says plainly that the floor was not reachable, because a user who
    asked for 90% recall and got 71% must be told.

    Returns ``(threshold, policy)``; the policy string is written for the user
    to read on screen and in the report.
    """
    t = np.asarray(thresholds, dtype=float)
    p = np.asarray(precision, dtype=float)
    r = np.asarray(recall, dtype=float)
    if not (t.shape == p.shape == r.shape) or t.size == 0:
        raise ValueError("choose_threshold requires parallel non-empty arrays")
    if not (0.0 <= target_recall <= 1.0):
        raise ValueError("target_recall must be in [0, 1]")

    eligible = np.nonzero(r >= target_recall)[0]
    if eligible.size > 0:
        idx = int(eligible[np.argmax(t[eligible])])
        policy = (
            f"Recall-first policy: chose the highest threshold "
            f"({t[idx]:.2f}) whose measured recall on the labeled sample "
            f"({r[idx]:.2f}) still meets the target recall of "
            f"{target_recall:.2f}. Among the thresholds that meet that "
            f"floor this is the one with the best precision "
            f"({p[idx]:.2f}). {RECALL_FIRST_RATIONALE} Recall is measured on "
            f"the labeled calibration sample only."
        )
        return float(t[idx]), policy

    best_recall = float(np.max(r))
    tied = np.nonzero(r >= best_recall - 1e-12)[0]
    idx = int(tied[np.argmax(p[tied])])
    policy = (
        f"Recall-first policy: the target recall of {target_recall:.2f} was "
        f"NOT reachable at any threshold on this labeled sample. Chose the "
        f"threshold with the maximum measured recall ({t[idx]:.2f}, recall "
        f"{r[idx]:.2f}, precision {p[idx]:.2f}); ties were broken toward "
        f"higher precision. {RECALL_FIRST_RATIONALE} Treat the selection as "
        f"incomplete relative to your target and consider labeling more "
        f"messages, broadening the issue description, or ingesting more "
        f"sources. Recall is measured on the labeled calibration sample only."
    )
    return float(t[idx]), policy


# ---------------------------------------------------------------------------
# The headline number: how many relevant messages did we miss?
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class MissedEstimate:
    """Estimated number of relevant messages left out at a threshold.

    This is the honest answer to "did we get everything?", and it is the single
    most important number this product prints. It is a POPULATION estimate over
    the judged events (Horvitz-Thompson false negatives), with an interval
    propagated from the recall interval.

    Additive to SPEC.md: ``types.CalibrationResult`` has no field for it, and
    types.py is a shared contract this module does not edit.
    """

    threshold: float
    estimated_relevant_total: float
    estimated_selected_relevant: float
    estimated_missed: float
    missed_low: float
    missed_high: float
    recall: float
    recall_ci: ConfidenceInterval
    judged_population: int  # events judged at sampling time (sum of strata)
    represented_population: int  # of those, the ones in strata that got labels
    unrepresented_population: int  # strata with no labels: outside the estimate
    basis: str

    def __post_init__(self) -> None:
        if self.missed_low > self.missed_high:
            raise ValueError("MissedEstimate interval is inverted")
        for value in (
            self.estimated_relevant_total,
            self.estimated_selected_relevant,
            self.estimated_missed,
            self.missed_low,
        ):
            if value < -1e-9:
                raise ValueError("MissedEstimate counts must be >= 0")

    @property
    def point(self) -> int:
        """Point estimate rounded to whole messages.

        Rounds half UP rather than to even: understating how many messages
        were missed is the error this product must not make.
        """
        return int(math.floor(self.estimated_missed + 0.5))

    @property
    def low(self) -> int:
        """Conservative (rounded down) low end of the interval."""
        return int(math.floor(self.missed_low + 1e-9))

    @property
    def high(self) -> int:
        """Conservative (rounded up) high end of the interval."""
        return int(math.ceil(self.missed_high - 1e-9))


#: Stated with every missed-message estimate. Says exactly what the number
#: does and does not cover. Never soften this.
MISSED_ESTIMATE_BASIS = (
    "This is an estimate, not a count, and it covers only messages that were "
    "judged: it projects the labeled calibration sample onto the judged "
    "population using the sampling weights. It cannot count relevant messages "
    "that retrieval never surfaced, that the relevance pass failed on, or that "
    "were never ingested from any source. The interval carries the sampling "
    "uncertainty in recall and nothing else. Read it together with the "
    "coverage report."
)


def estimate_missed_relevant(
    judgments: Sequence[RelevanceJudgment],
    labels: Sequence[Label],
    sample: StratifiedSample,
    threshold: float,
    *,
    z: float = Z_95,
) -> MissedEstimate:
    """Estimate how many relevant messages fall BELOW ``threshold``.

    Point estimate: the weighted false-negative count, which is exactly
    ``estimated_relevant_total * (1 - recall)``.

    Interval: the Wilson interval on recall, mapped through that identity
    (a monotone transform, so the endpoints stay valid endpoints) while
    holding the estimated relevant total fixed. It therefore expresses the
    uncertainty in recall, which dominates, and not the (smaller) uncertainty
    in the estimated total. That limitation is stated in ``basis``.
    """
    weighted = weighted_labels(judgments, labels, sample)
    if not weighted:
        raise ValueError(
            "no usable labels; label events from the stratified sample first"
        )
    conf = confusion_at(weighted, float(threshold))
    if conf.positives <= 0.0:
        raise ValueError(
            "no positive labels; label more or lower the sampling floor"
        )
    recall = conf.recall
    pos_weights = [wl.weight for wl in weighted if wl.relevant]
    ess_pos = effective_sample_size(pos_weights)
    ci = wilson_interval(ess_pos * recall, ess_pos, z)

    total = conf.positives
    missed_low = total * (1.0 - ci.high)
    missed_high = total * (1.0 - ci.low)

    # Bins with no label represent population nobody measured. Their events
    # are judged and could be relevant, but this sample says nothing about
    # them, so they are reported separately instead of being quietly assumed
    # irrelevant.
    labeled_bins = {wl.bin_index for wl in weighted}
    judged_population = sum(sample.population_bin_counts)
    represented = sum(
        pop
        for b, pop in enumerate(sample.population_bin_counts)
        if b in labeled_bins
    )
    unrepresented = judged_population - represented

    return MissedEstimate(
        threshold=float(threshold),
        estimated_relevant_total=total,
        estimated_selected_relevant=conf.tp,
        estimated_missed=conf.fn,
        missed_low=max(0.0, missed_low),
        missed_high=max(0.0, missed_high),
        recall=recall,
        recall_ci=ci,
        judged_population=judged_population,
        represented_population=represented,
        unrepresented_population=unrepresented,
        basis=MISSED_ESTIMATE_BASIS,
    )


# ---------------------------------------------------------------------------
# Assembly
# ---------------------------------------------------------------------------


def calibrate(
    judgments: Sequence[RelevanceJudgment],
    labels: Sequence[Label],
    sample: StratifiedSample,
    *,
    target_recall: float = DEFAULT_TARGET_RECALL,
    thresholds: Sequence[float] | None = None,
    z: float = Z_95,
) -> CalibrationResult:
    """Run the sweep, choose a threshold, and assemble a CalibrationResult.

    Intervals at the chosen threshold use Kish effective sample sizes of the
    weights that actually went into each estimate: the selected labeled events
    for precision, the positive labeled events for recall.
    """
    grid, precision, recall, f1 = sweep(
        judgments, labels, sample, thresholds=thresholds
    )
    chosen, policy = choose_threshold(
        grid, precision, recall, target_recall=target_recall
    )
    idx = int(np.argmin(np.abs(grid - chosen)))

    weighted = weighted_labels(judgments, labels, sample)
    selected_weights = [wl.weight for wl in weighted if wl.score >= chosen]
    positive_weights = [wl.weight for wl in weighted if wl.relevant]
    ess_selected = effective_sample_size(selected_weights)
    ess_positive = effective_sample_size(positive_weights)

    p_at = float(precision[idx])
    r_at = float(recall[idx])
    precision_ci = wilson_interval(ess_selected * p_at, ess_selected, z)
    recall_ci = wilson_interval(ess_positive * r_at, ess_positive, z)

    return CalibrationResult(
        thresholds=tuple(float(v) for v in grid),
        precision=tuple(float(v) for v in precision),
        recall=tuple(float(v) for v in recall),
        f1=tuple(float(v) for v in f1),
        chosen_threshold=float(grid[idx]),
        sample_size=len(weighted),
        positives_in_sample=sum(1 for wl in weighted if wl.relevant),
        precision_at_chosen=p_at,
        recall_at_chosen=r_at,
        precision_ci=precision_ci,
        recall_ci=recall_ci,
        policy=policy,
    )


@dataclass(frozen=True, slots=True)
class CalibrationSummary:
    """A CalibrationResult plus the missed-message estimate at its threshold.

    Additive to SPEC.md: the one bundle the CLI and the report both want, so
    neither has to re-derive the headline number. ``types.CalibrationResult``
    is unchanged and still the contract type passed to M7.
    """

    result: CalibrationResult
    missed: MissedEstimate


def summarize_calibration(
    judgments: Sequence[RelevanceJudgment],
    labels: Sequence[Label],
    sample: StratifiedSample,
    *,
    target_recall: float = DEFAULT_TARGET_RECALL,
    thresholds: Sequence[float] | None = None,
    z: float = Z_95,
) -> CalibrationSummary:
    """``calibrate`` plus ``estimate_missed_relevant`` at the chosen point."""
    result = calibrate(
        judgments,
        labels,
        sample,
        target_recall=target_recall,
        thresholds=thresholds,
        z=z,
    )
    missed = estimate_missed_relevant(
        judgments, labels, sample, result.chosen_threshold, z=z
    )
    return CalibrationSummary(result=result, missed=missed)
