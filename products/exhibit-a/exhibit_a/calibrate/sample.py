"""Stratified sampling of the calibration labeling set (M5).

The user is going to hand-label roughly forty messages. Which forty is not a
detail -- it decides whether the precision/recall numbers this tool prints to a
lawyer mean anything.

WHY STRATIFIED AND NOT UNIFORM RANDOM (this is the load-bearing argument):

(a) Judged scores are not spread evenly. A relevance pass over a personal
    archive piles almost everything near 0 (the thousands of messages about
    dinner plans) and a small clump near 1. A uniform-random sample of forty
    from that population spends about thirty-nine labels confirming that
    "picking up milk on the way home" is not about the mold, and lands maybe
    one label anywhere near the decision boundary. The threshold the user is
    about to choose sits exactly at that boundary, so uniform sampling spends
    the human's attention where it changes nothing and starves the region
    where it changes everything.

(b) Stratifying over the score range guarantees that every score region
    contributes at least one label, so the threshold sweep is *defined* across
    the whole range instead of being an extrapolation from a handful of points
    in one corner. A sweep with no labeled events between 0.4 and 0.8 cannot
    honestly report precision at 0.6.

THE PRICE, WHICH ``stats.py`` PAYS BACK: stratification deliberately distorts
the sampling distribution -- high-score bins are over-represented by orders of
magnitude. Counting the labels unweighted would therefore report a wildly
optimistic precision. Every estimate in ``stats.py`` re-weights each labeled
event by ``N_bin / n_bin`` (a Horvitz-Thompson estimator of the population
confusion counts) to undo exactly this distortion.

THE SAMPLE IS A PURE FUNCTION of (judgments, n, n_bins, seed), so a later
process (the CLI running ``calibrate`` a second time, or a resumed labeling
session) reconstructs exactly the same labeling set by calling this again with
the same arguments. Nothing about the sample needs to be persisted; only the
labels do.

PRESENTATION ORDER IS DELIBERATELY SCORE-BLIND: the sampled ids are shuffled
with the same seeded RNG before being handed to the labeling session. Showing a
human the model's high-scoring messages first would anchor their labels to the
model's opinion, and those labels are the only independent measurement this
tool has.
"""
from __future__ import annotations

import random
from collections.abc import Sequence
from dataclasses import dataclass

from exhibit_a.types import Label, RelevanceJudgment

#: Roughly the number of messages a person will actually label in one sitting.
DEFAULT_SAMPLE_SIZE: int = 40
#: Eight bins over [0, 1] gives 0.125-wide strata: fine enough to isolate the
#: decision boundary, coarse enough that a 40-label budget puts about five
#: labels in each stratum.
DEFAULT_N_BINS: int = 8
#: Explicit seed: the same store, judgments and parameters must always produce
#: the same labeling set (SPEC determinism rule).
DEFAULT_SEED: int = 7


def bin_index_for_score(score: float, n_bins: int) -> int:
    """Index of the stratum a score falls in.

    Bins tile ``[0, 1]`` in equal widths. Bin ``i`` covers
    ``[i/n_bins, (i+1)/n_bins)``; the top bin is closed so a score of exactly
    1.0 lands in it. Scores outside [0, 1] are clamped -- ``RelevanceJudgment``
    already refuses them, this is belt and braces.
    """
    if n_bins < 1:
        raise ValueError("n_bins must be >= 1")
    if score <= 0.0:
        return 0
    if score >= 1.0:
        return n_bins - 1
    return min(int(score * n_bins), n_bins - 1)


@dataclass(frozen=True, slots=True)
class StratifiedSample:
    """The labeling set, plus everything the weighted estimators need.

    ``population_bin_counts`` counts ALL judged events per bin, not just the
    sampled ones: it is the ``N_bin`` in the ``N_bin / n_bin`` weight, and
    without it the sample cannot be un-distorted.
    """

    event_ids: tuple[str, ...]
    bin_edges: tuple[float, ...]
    bin_of_event: dict[str, int]
    population_bin_counts: tuple[int, ...]

    def __post_init__(self) -> None:
        if len(self.bin_edges) != len(self.population_bin_counts) + 1:
            raise ValueError(
                "StratifiedSample.bin_edges must have n_bins + 1 entries"
            )
        if len(self.bin_edges) < 2:
            raise ValueError("StratifiedSample needs at least one bin")
        if self.bin_edges[0] != 0.0 or self.bin_edges[-1] != 1.0:
            raise ValueError("StratifiedSample.bin_edges must span [0, 1]")
        if len(set(self.event_ids)) != len(self.event_ids):
            raise ValueError("StratifiedSample.event_ids must be unique")
        if set(self.bin_of_event) != set(self.event_ids):
            raise ValueError(
                "StratifiedSample.bin_of_event must have exactly one entry "
                "per sampled event id"
            )
        n_bins = len(self.population_bin_counts)
        for eid, b in self.bin_of_event.items():
            if not (0 <= b < n_bins):
                raise ValueError(f"bin index {b} out of range for {eid}")
        for count in self.population_bin_counts:
            if count < 0:
                raise ValueError("population_bin_counts must be >= 0")

    @property
    def n_bins(self) -> int:
        return len(self.population_bin_counts)

    @property
    def size(self) -> int:
        return len(self.event_ids)

    def sampled_bin_counts(self) -> tuple[int, ...]:
        """How many sampled ids landed in each bin (the ``n_bin`` denominator
        before any of them have actually been labeled)."""
        counts = [0] * self.n_bins
        for b in self.bin_of_event.values():
            counts[b] += 1
        return tuple(counts)

    def labeled_bin_counts(self, labels: Sequence[Label]) -> tuple[int, ...]:
        """How many sampled ids in each bin have actually been labeled.

        This, not ``sampled_bin_counts``, is the ``n_bin`` used for weighting:
        a message the user skipped contributed no information, so it must not
        appear in the denominator. Treating skips this way assumes they are
        missing at random within their bin, which is stated in the report.
        """
        counts = [0] * self.n_bins
        seen: set[str] = set()
        for lbl in labels:
            b = self.bin_of_event.get(lbl.event_id)
            if b is None or lbl.event_id in seen:
                continue
            seen.add(lbl.event_id)
            counts[b] += 1
        return tuple(counts)


def _allocate(counts: Sequence[int], n: int) -> list[int]:
    """Spread ``n`` labels over the non-empty bins as evenly as possible.

    Equal allocation first (capped by what each bin actually holds), then the
    remainder round-robins from the fullest bins down, so the leftovers land
    where there is the most population to represent. Deterministic: the order
    is ``(-population, bin index)``.
    """
    n_bins = len(counts)
    alloc = [0] * n_bins
    non_empty = [i for i in range(n_bins) if counts[i] > 0]
    if not non_empty or n <= 0:
        return alloc
    base = n // len(non_empty)
    for i in non_empty:
        alloc[i] = min(base, counts[i])
    leftover = n - sum(alloc)
    order = sorted(non_empty, key=lambda i: (-counts[i], i))
    while leftover > 0:
        progressed = False
        for i in order:
            if leftover == 0:
                break
            if alloc[i] < counts[i]:
                alloc[i] += 1
                leftover -= 1
                progressed = True
        if not progressed:
            break  # every bin exhausted: the population is smaller than n
    return alloc


def stratified_sample(
    judgments: Sequence[RelevanceJudgment],
    *,
    n: int = DEFAULT_SAMPLE_SIZE,
    n_bins: int = DEFAULT_N_BINS,
    seed: int = DEFAULT_SEED,
) -> StratifiedSample:
    """Choose ``n`` events to hand-label, stratified over the score range.

    Returns at most ``n`` ids -- fewer only when the judged population is
    smaller than ``n`` or a bin runs out. Sampling within a bin is without
    replacement from the bin's ids in sorted order, driven by a single
    ``random.Random(seed)``, so the whole selection is reproducible.
    """
    if n < 1:
        raise ValueError("n must be >= 1")
    if n_bins < 1:
        raise ValueError("n_bins must be >= 1")

    # Duplicate judgments for one event would corrupt the population counts
    # (an event would be its own stratum-mate). First judgment wins, matching
    # M4's "first round wins on duplicates" rule.
    scores: dict[str, float] = {}
    for j in judgments:
        if j.event_id not in scores:
            scores[j.event_id] = float(j.score)
    if not scores:
        raise ValueError(
            "no judgments to sample from; run the relevance pass first"
        )

    bins: list[list[str]] = [[] for _ in range(n_bins)]
    for eid, score in scores.items():
        bins[bin_index_for_score(score, n_bins)].append(eid)
    for bucket in bins:
        bucket.sort()  # stable input to the RNG regardless of dict order

    population_counts = tuple(len(b) for b in bins)
    alloc = _allocate(population_counts, n)

    rng = random.Random(seed)
    selected: list[str] = []
    bin_of_event: dict[str, int] = {}
    for b in range(n_bins):
        take = alloc[b]
        if take <= 0:
            continue
        chosen = rng.sample(bins[b], take)
        for eid in chosen:
            bin_of_event[eid] = b
        selected.extend(chosen)

    # Score-blind presentation order (see module docstring): the labeler must
    # not be able to read the model's ranking off the order of the questions.
    rng.shuffle(selected)

    edges = tuple(i / n_bins for i in range(n_bins)) + (1.0,)
    return StratifiedSample(
        event_ids=tuple(selected),
        bin_edges=edges,
        bin_of_event=bin_of_event,
        population_bin_counts=population_counts,
    )
