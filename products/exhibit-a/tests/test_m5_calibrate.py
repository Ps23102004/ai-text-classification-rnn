"""Tests for M5 -- calibration (exhibit_a/calibrate).

This module is the product's credibility core: the numbers it computes are the
answer to "how do you know you found everything?", and the answer has to hold
up when opposing counsel reads it. So these tests are not smoke tests.

- The Wilson intervals are checked against published values, not against
  themselves.
- The weighted sweep is checked against a CENSUS: judgments are generated for
  all 2,026 corpus events, the exact population precision and recall are
  computed at every threshold, and the estimates from a 40-label stratified
  sample have to track them. The same test runs an unweighted sweep and
  requires it to be WORSE -- that is the test that fails if the
  Horvitz-Thompson weights are ever dropped.
- The missed-message estimate is checked against the true number of relevant
  messages below the chosen threshold.

Like the M2/M3 tests, the store is built from the normative reference parsers
in ``tests/fixtures/make_corpus.py`` (the parsers the golden ids in
``ground_truth.json`` were computed from), so M5 is testable independently of
where the connectors package is in its own build.
"""
from __future__ import annotations

import hashlib
import random
from collections.abc import Iterable, Sequence
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pytest

from exhibit_a.calibrate import (
    DEFAULT_SAMPLE_SIZE,
    LabelingSession,
    StratifiedSample,
    bin_index_for_score,
    calibrate,
    choose_threshold,
    confusion_at,
    curve_points,
    default_thresholds,
    effective_sample_size,
    estimate_missed_relevant,
    render_calibration_text,
    render_curve_rows,
    render_missed_estimate,
    render_pr_curve,
    render_sweep_table,
    stratified_sample,
    summarize_calibration,
    sweep,
    sweep_unweighted,
    weighted_labels,
    wilson_interval,
)
from exhibit_a.store import EventStore
from exhibit_a.types import (
    CalibrationResult,
    ConfidenceInterval,
    DecidedBy,
    Event,
    Label,
    RelevanceJudgment,
    ThreadWindow,
)

from tests.corpus_fixture import CorpusFixture
from tests.fixtures.make_corpus import (
    ParsedMsg,
    parse_csv,
    parse_mbox,
    parse_photos,
    parse_whatsapp,
)

PRODUCT_ROOT = Path(__file__).resolve().parents[1]


# ---------------------------------------------------------------------------
# Corpus store and the oracle score generator
# ---------------------------------------------------------------------------


def _parsed_to_event(pm: ParsedMsg) -> Event:
    return Event.create(
        source_kind=pm.source_kind,
        source_file=pm.source_file,
        source_row_ref=pm.source_row_ref,
        thread_id=pm.thread_id,
        sender=pm.sender,
        sender_is_user=pm.is_me,
        timestamp=pm.ts,
        body=pm.body,
    )


def _corpus_events(corpus: CorpusFixture) -> list[Event]:
    parsed: list[ParsedMsg] = []
    parsed += parse_whatsapp(
        corpus.wa_landlord_path,
        default_tz=corpus.default_tz,
        self_name=corpus.self_name,
    )
    parsed += parse_whatsapp(
        corpus.wa_family_path,
        default_tz=corpus.default_tz,
        self_name=corpus.self_name,
    )
    parsed += parse_mbox(
        corpus.mbox_path, self_addrs=frozenset({corpus.self_email})
    )
    parsed += parse_csv(corpus.csv_path)
    parsed += parse_photos(corpus.photos_dir, self_name=corpus.self_name)
    return [_parsed_to_event(pm) for pm in parsed]


@pytest.fixture(scope="module")
def events(corpus: CorpusFixture) -> list[Event]:
    evs = _corpus_events(corpus)
    assert len(evs) == corpus.total_events
    return evs


@pytest.fixture(scope="module")
def store(events: list[Event]) -> Iterable[EventStore]:
    st = EventStore(":memory:")
    st.migrate()
    st.insert_events(events)
    yield st
    st.close()


def _unit(event_id: str, salt: str = "") -> float:
    """A stable pseudo-random number in [0, 1) for an event id.

    Keyed by id rather than by position so the generated scores do not depend
    on iteration order anywhere.
    """
    digest = hashlib.blake2b((salt + event_id).encode("utf-8"), digest_size=8)
    return random.Random(int(digest.hexdigest(), 16)).random()


# The oracle score generator. It imitates what a real relevance pass over a
# personal archive looks like:
#   - the true relevant messages score high but spread out (0.46 .. 0.98);
#   - the tagged hard negatives (the dishwasher saga, the building plumbing
#     notices) land mid-range and overlap the bottom of the relevant band --
#     that overlap is the whole reason a threshold has to be chosen at all;
#   - eighty "chatter" messages score in a low-to-middle band, standing in for
#     the ordinary messages that share a word with the issue;
#   - everything else sits just above zero, which is where a relevance pass
#     actually puts three years of dinner plans.
RELEVANT_BAND = (0.46, 0.98)
HARD_NEGATIVE_BAND = (0.30, 0.62)
CHATTER_BAND = (0.10, 0.45)
CHATTER_COUNT = 80
NOISE_CEILING = 0.019


def _chatter_ids(events: Sequence[Event], corpus: CorpusFixture) -> frozenset[str]:
    pool = sorted(
        ev.id
        for ev in events
        if ev.id not in corpus.relevant_ids
        and ev.id not in corpus.hard_negative_ids
    )
    ranked = sorted(
        pool,
        key=lambda eid: hashlib.blake2b(
            ("chatter" + eid).encode("utf-8"), digest_size=8
        ).hexdigest(),
    )
    return frozenset(ranked[:CHATTER_COUNT])


def _oracle_scores(
    events: Sequence[Event], corpus: CorpusFixture
) -> dict[str, float]:
    chatter = _chatter_ids(events, corpus)
    scores: dict[str, float] = {}
    for ev in events:
        x = _unit(ev.id)
        if ev.id in corpus.relevant_ids:
            lo, hi = RELEVANT_BAND
        elif ev.id in corpus.hard_negative_ids:
            lo, hi = HARD_NEGATIVE_BAND
        elif ev.id in chatter:
            lo, hi = CHATTER_BAND
        else:
            lo, hi = 0.0, NOISE_CEILING
        scores[ev.id] = lo + (hi - lo) * x
    return scores


@pytest.fixture(scope="module")
def oracle_scores(
    events: list[Event], corpus: CorpusFixture
) -> dict[str, float]:
    return _oracle_scores(events, corpus)


@pytest.fixture(scope="module")
def oracle_judgments(
    events: list[Event], oracle_scores: dict[str, float]
) -> list[RelevanceJudgment]:
    return [
        RelevanceJudgment(
            event_id=ev.id,
            score=oracle_scores[ev.id],
            model_rationale="synthetic oracle score for calibration tests",
            decided_by=DecidedBy.MODEL,
            backend_name="oracle",
        )
        for ev in events
    ]


@pytest.fixture(scope="module")
def oracle_sample(
    oracle_judgments: list[RelevanceJudgment],
) -> StratifiedSample:
    return stratified_sample(oracle_judgments)


@pytest.fixture(scope="module")
def oracle_labels(
    oracle_sample: StratifiedSample, corpus: CorpusFixture
) -> list[Label]:
    """Ground-truth labels for the sampled events: the human, simulated."""
    return [
        Label(event_id=eid, relevant=eid in corpus.relevant_ids)
        for eid in oracle_sample.event_ids
    ]


def _census(
    scores: dict[str, float],
    relevant: frozenset[str],
    thresholds: np.ndarray,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Exact population precision/recall/selected-count at every threshold.

    This is the truth the weighted estimates are graded against. It is only
    computable here because the test knows every label; the product never has
    this, which is the entire reason calibration exists.
    """
    items = sorted(scores.items())
    precision = np.empty(thresholds.size, dtype=float)
    recall = np.empty(thresholds.size, dtype=float)
    selected = np.empty(thresholds.size, dtype=float)
    n_relevant = len(relevant)
    for i, t in enumerate(thresholds):
        sel = [eid for eid, s in items if s >= t]
        tp = sum(1 for eid in sel if eid in relevant)
        selected[i] = len(sel)
        precision[i] = tp / len(sel) if sel else 1.0
        recall[i] = tp / n_relevant
    return precision, recall, selected


# ---------------------------------------------------------------------------
# SPEC test 1 -- stratified sampling
# ---------------------------------------------------------------------------


def _spread_judgments(n: int = 600, seed: int = 5) -> list[RelevanceJudgment]:
    rng = random.Random(seed)
    return [
        RelevanceJudgment(
            event_id=f"ev_{i:016x}",
            score=rng.random(),
            model_rationale="",
            decided_by=DecidedBy.MODEL,
        )
        for i in range(n)
    ]


def test_stratified_sample_covers_bins(
    oracle_judgments: list[RelevanceJudgment],
) -> None:
    judgments = _spread_judgments()
    sample = stratified_sample(judgments, n=40, n_bins=8, seed=7)

    assert len(sample.event_ids) == 40
    assert len(set(sample.event_ids)) == 40
    assert sample.bin_edges == (
        0.0, 0.125, 0.25, 0.375, 0.5, 0.625, 0.75, 0.875, 1.0
    )
    assert sum(sample.population_bin_counts) == len(judgments)

    known = {j.event_id for j in judgments}
    assert set(sample.event_ids) <= known

    # Every non-empty bin contributes at least one sampled id, and each
    # sampled id is filed under the bin its score actually falls in.
    sampled_counts = sample.sampled_bin_counts()
    for b, population in enumerate(sample.population_bin_counts):
        assert population > 0
        assert sampled_counts[b] >= 1
    scores = {j.event_id: j.score for j in judgments}
    for eid, b in sample.bin_of_event.items():
        assert b == bin_index_for_score(scores[eid], 8)

    # Deterministic for a fixed seed, different for a different seed.
    again = stratified_sample(judgments, n=40, n_bins=8, seed=7)
    assert again.event_ids == sample.event_ids
    other = stratified_sample(judgments, n=40, n_bins=8, seed=8)
    assert other.event_ids != sample.event_ids
    assert set(other.event_ids) != set(sample.event_ids)

    # n is respected when the population allows, and capped by it when not.
    small = _spread_judgments(n=12, seed=3)
    tiny = stratified_sample(small, n=40, n_bins=8, seed=7)
    assert len(tiny.event_ids) == min(40, len(small))
    assert set(tiny.event_ids) == {j.event_id for j in small}

    # The real thing: on the corpus oracle every non-empty bin is represented
    # and the whole judged population is accounted for.
    real = stratified_sample(oracle_judgments)
    assert len(real.event_ids) == DEFAULT_SAMPLE_SIZE
    assert sum(real.population_bin_counts) == len(oracle_judgments)
    for population, sampled in zip(
        real.population_bin_counts, real.sampled_bin_counts()
    ):
        assert (sampled >= 1) == (population >= 1)

    with pytest.raises(ValueError):
        stratified_sample([], n=10)
    with pytest.raises(ValueError):
        stratified_sample(judgments, n=0)


def test_sample_order_is_score_blind(
    oracle_judgments: list[RelevanceJudgment],
) -> None:
    """The labeler must not be able to read the model's ranking off the order
    the questions arrive in; anchored labels are not an independent
    measurement."""
    sample = stratified_sample(oracle_judgments)
    scores = {j.event_id: j.score for j in oracle_judgments}
    ordered = [scores[eid] for eid in sample.event_ids]
    assert ordered != sorted(ordered)
    assert ordered != sorted(ordered, reverse=True)
    # Bins are interleaved, not presented block by block.
    bins = [sample.bin_of_event[eid] for eid in sample.event_ids]
    assert bins != sorted(bins)


# ---------------------------------------------------------------------------
# SPEC test 2 -- Wilson intervals against published values
# ---------------------------------------------------------------------------


def test_wilson_known_values() -> None:
    # Standard worked example: 8 successes in 10 trials, 95% Wilson score
    # interval = (0.4901, 0.9433).
    ci = wilson_interval(8, 10)
    assert isinstance(ci, ConfidenceInterval)
    assert round(ci.low, 3) == 0.490
    assert round(ci.high, 3) == 0.943
    assert ci.low == pytest.approx(0.4901624, abs=5e-7)
    assert ci.high == pytest.approx(0.9433178, abs=5e-7)

    zero = wilson_interval(0, 10)
    assert zero.low == 0.0
    assert round(zero.high, 4) == 0.2775

    perfect = wilson_interval(10, 10)
    assert perfect.high == 1.0
    assert round(perfect.low, 4) == 0.7225
    # The reason Wilson is used at all: ten out of ten is not certainty.
    assert perfect.low < 0.9

    ignorance = wilson_interval(0, 0)
    assert (ignorance.low, ignorance.high) == (0.0, 1.0)

    # Non-integer (weighted) counts are legal; the interval still brackets the
    # point estimate and stays inside [0, 1].
    weighted = wilson_interval(6.4, 9.7)
    assert 0.0 <= weighted.low <= 6.4 / 9.7 <= weighted.high <= 1.0

    # A 50% interval is strictly tighter than the 95% one on the same data.
    tight = wilson_interval(8, 10, z=0.6744898)
    assert tight.low > ci.low and tight.high < ci.high

    with pytest.raises(ValueError):
        wilson_interval(11, 10)
    with pytest.raises(ValueError):
        wilson_interval(1, -1)


def test_effective_sample_size_is_kish() -> None:
    assert effective_sample_size([1.0] * 10) == pytest.approx(10.0)
    assert effective_sample_size([2.0] * 10) == pytest.approx(10.0)
    assert effective_sample_size([]) == 0.0
    assert effective_sample_size([0.0, 0.0]) == 0.0
    # Unequal weights carry less information than equal ones.
    assert effective_sample_size([10.0, 1.0, 1.0, 1.0]) < 4.0
    assert effective_sample_size([10.0, 1.0, 1.0, 1.0]) == pytest.approx(
        (13.0 ** 2) / (100.0 + 3.0)
    )
    with pytest.raises(ValueError):
        effective_sample_size([-1.0])


# ---------------------------------------------------------------------------
# SPEC test 3 -- the weighted sweep against a census (catches missing weights)
# ---------------------------------------------------------------------------


def test_weighted_sweep_matches_census_on_oracle(
    oracle_judgments: list[RelevanceJudgment],
    oracle_scores: dict[str, float],
    oracle_sample: StratifiedSample,
    oracle_labels: list[Label],
    corpus: CorpusFixture,
) -> None:
    """40 labels must reproduce the population curve; unweighted must not.

    Tolerances are on the shipped default seed, which is what the product will
    actually run: the whole pipeline is deterministic, so this is a fixed
    experiment, not a lucky draw. A different seed draws a different 40 and
    moves the numbers -- that variability is real and is exactly what the
    confidence intervals report.
    """
    thresholds = default_thresholds()
    census_p, census_r, census_selected = _census(
        oracle_scores, corpus.relevant_ids, thresholds
    )

    grid, precision, recall, f1 = sweep(
        oracle_judgments, oracle_labels, oracle_sample
    )
    assert np.array_equal(grid, thresholds)
    assert precision.shape == recall.shape == f1.shape == thresholds.shape
    assert np.all((precision >= 0.0) & (precision <= 1.0))
    assert np.all((recall >= 0.0) & (recall <= 1.0))
    # Recall can only fall as the threshold rises.
    assert np.all(np.diff(recall) <= 1e-12)

    # Where the census actually selects something worth measuring, the
    # weighted estimates track the population curve.
    measurable = census_selected >= 20
    assert measurable.sum() >= 20
    assert np.max(np.abs(precision - census_p)[measurable]) < 0.15
    assert np.max(np.abs(recall - census_r)[measurable]) < 0.15

    # ...and the estimated population confusion counts are on the right
    # SCALE, which is what makes "you missed about N messages" meaningful.
    weighted = weighted_labels(oracle_judgments, oracle_labels, oracle_sample)
    conf = confusion_at(weighted, 0.02)
    assert conf.positives == pytest.approx(len(corpus.relevant_ids), abs=8)
    assert conf.tp + conf.fp + conf.fn + conf.tn == pytest.approx(
        sum(oracle_sample.population_bin_counts), abs=1e-6
    )

    # THE TEST THAT CATCHES MISSING WEIGHTS: pretend the stratified sample was
    # a random one and the estimates get worse.
    result = calibrate(oracle_judgments, oracle_labels, oracle_sample)
    idx = int(np.argmin(np.abs(thresholds - result.chosen_threshold)))
    _, u_precision, u_recall, _ = sweep_unweighted(
        oracle_judgments, oracle_labels, oracle_sample
    )
    weighted_error = abs(precision[idx] - census_p[idx]) + abs(
        recall[idx] - census_r[idx]
    )
    unweighted_error = abs(u_precision[idx] - census_p[idx]) + abs(
        u_recall[idx] - census_r[idx]
    )
    assert weighted_error < unweighted_error
    assert weighted_error < 0.10
    assert unweighted_error > weighted_error + 0.05


def test_weights_are_horvitz_thompson(
    oracle_judgments: list[RelevanceJudgment],
    oracle_sample: StratifiedSample,
    oracle_labels: list[Label],
) -> None:
    """Each label carries N_bin / n_bin, and dropping labels re-weights."""
    weighted = weighted_labels(oracle_judgments, oracle_labels, oracle_sample)
    labeled_counts = oracle_sample.labeled_bin_counts(oracle_labels)
    for wl in weighted:
        expected = (
            oracle_sample.population_bin_counts[wl.bin_index]
            / labeled_counts[wl.bin_index]
        )
        assert wl.weight == pytest.approx(expected)
    # Weights sum to the represented population, not to the label count.
    assert sum(wl.weight for wl in weighted) == pytest.approx(
        sum(oracle_sample.population_bin_counts)
    )

    # A skipped (unlabeled) message must not be counted in its bin's
    # denominator -- the remaining labels in that bin carry its share.
    skipped_id = oracle_labels[0].event_id
    dropped = [lbl for lbl in oracle_labels if lbl.event_id != skipped_id]
    reweighted = weighted_labels(oracle_judgments, dropped, oracle_sample)
    assert len(reweighted) == len(weighted) - 1
    assert sum(wl.weight for wl in reweighted) == pytest.approx(
        sum(oracle_sample.population_bin_counts)
    )

    # Labels outside the sample have no inclusion probability and are dropped.
    outside = [*oracle_labels, Label(event_id="ev_not_in_sample", relevant=True)]
    assert len(weighted_labels(oracle_judgments, outside, oracle_sample)) == len(
        weighted
    )


# ---------------------------------------------------------------------------
# SPEC test 4 -- threshold choice defaults to recall
# ---------------------------------------------------------------------------


def test_choose_threshold_prefers_recall(
    oracle_judgments: list[RelevanceJudgment],
    oracle_sample: StratifiedSample,
    oracle_labels: list[Label],
) -> None:
    grid, precision, recall, _ = sweep(
        oracle_judgments, oracle_labels, oracle_sample
    )
    chosen, policy = choose_threshold(grid, precision, recall)
    idx = int(np.argmin(np.abs(grid - chosen)))

    assert recall[idx] >= 0.90
    assert "recall" in policy.lower()
    assert "0.90" in policy
    # It is the HIGHEST such threshold: nothing above it clears the floor.
    assert np.all(recall[grid > chosen] < 0.90)
    # And so it is the most precise point that does.
    assert precision[idx] >= np.max(precision[recall >= 0.90]) - 1e-12
    # The rationale the user reads names the asymmetry.
    assert "missing a relevant message" in policy
    assert "not reachable" not in policy.lower()

    # An unreachable floor must be reported as unreachable, not silently met.
    hard, hard_policy = choose_threshold(
        grid, precision, recall, target_recall=1.0
    )
    if float(np.max(recall)) < 1.0:
        assert "NOT reachable" in hard_policy
    idx_hard = int(np.argmin(np.abs(grid - hard)))
    assert recall[idx_hard] == pytest.approx(float(np.max(recall)))

    # Synthetic curve with a genuinely unreachable floor.
    t = np.array([0.0, 0.5, 1.0])
    p = np.array([0.10, 0.50, 1.00])
    r = np.array([0.80, 0.40, 0.05])
    picked, unreachable = choose_threshold(t, p, r, target_recall=0.95)
    assert picked == 0.0
    assert "NOT reachable" in unreachable
    assert "0.95" in unreachable
    assert "recall" in unreachable.lower()

    # Ties on recall break toward precision.
    t2 = np.array([0.0, 0.4, 0.8])
    p2 = np.array([0.20, 0.60, 0.30])
    r2 = np.array([0.50, 0.50, 0.50])
    picked2, _ = choose_threshold(t2, p2, r2, target_recall=0.99)
    assert picked2 == 0.4


# ---------------------------------------------------------------------------
# SPEC test 5 -- the labeling session
# ---------------------------------------------------------------------------


@pytest.fixture()
def landlord_events(corpus: CorpusFixture) -> list[Event]:
    return [
        _parsed_to_event(pm)
        for pm in parse_whatsapp(
            corpus.wa_landlord_path,
            default_tz=corpus.default_tz,
            self_name=corpus.self_name,
        )
    ]


def _session_store(events: Sequence[Event]) -> EventStore:
    st = EventStore(":memory:")
    st.migrate()
    st.insert_events(events)
    return st


def test_labeling_session_flow(
    landlord_events: list[Event], corpus: CorpusFixture
) -> None:
    st = _session_store(landlord_events)
    try:
        judgments = [
            RelevanceJudgment(
                event_id=ev.id,
                score=_unit(ev.id, salt="session"),
                model_rationale="",
                decided_by=DecidedBy.MODEL,
                backend_name="oracle",
            )
            for ev in landlord_events
        ]
        sample = stratified_sample(judgments)
        assert len(sample.event_ids) == min(
            DEFAULT_SAMPLE_SIZE, len(judgments)
        )

        clock = [datetime(2025, 9, 1, 12, 0, tzinfo=timezone.utc)]
        session = LabelingSession(st, sample, now=lambda: clock[0])
        assert session.remaining == len(sample.event_ids)
        assert session.completed == 0

        # The human sees the message IN CONTEXT, like the model did.
        window = session.next_unlabeled()
        assert isinstance(window, ThreadWindow)
        assert window.focus.id == sample.event_ids[0]
        assert window.focus.thread_id == "whatsapp:landlord-dale"
        assert len(window.before) + len(window.after) > 0
        for ev in window.events_in_order():
            assert ev.thread_id == window.focus.thread_id

        # Label three, then lose the session (terminal closed, laptop shut).
        for i in range(3):
            eid = sample.event_ids[i]
            session.record(
                eid, relevant=eid in corpus.relevant_ids, note=f"note {i}"
            )
        assert session.completed == 3
        assert session.remaining == len(sample.event_ids) - 3
        del session

        # A fresh session over the same store resumes where it left off.
        resumed = LabelingSession(st, sample, now=lambda: clock[0])
        assert resumed.completed == 3
        assert resumed.remaining == len(sample.event_ids) - 3
        resumed_labels = resumed.labels()
        assert [lbl.event_id for lbl in resumed_labels] == list(
            sample.event_ids[:3]
        )
        assert resumed_labels[0].note == "note 0"
        assert resumed_labels[0].labeled_at == clock[0]
        assert resumed.next_unlabeled().focus.id == sample.event_ids[3]

        # Skipping moves on without inventing a label.
        resumed.skip(sample.event_ids[3])
        assert resumed.next_unlabeled().focus.id == sample.event_ids[4]
        assert resumed.completed == 3
        assert sample.event_ids[3] in resumed.skipped
        assert all(
            lbl.event_id != sample.event_ids[3] for lbl in resumed.labels()
        )

        # A correction overwrites and persists.
        first = sample.event_ids[0]
        before = resumed.labels()[0].relevant
        resumed.record(first, relevant=not before, note="corrected")
        assert resumed.labels()[0].relevant is (not before)
        assert resumed.completed == 3
        stored = {lbl.event_id: lbl for lbl in st.load_labels()}
        assert stored[first].relevant is (not before)
        assert stored[first].note == "corrected"

        # Out-of-sample ids are refused: labeling them would silently break
        # the sampling weights.
        with pytest.raises(ValueError, match="not in the calibration sample"):
            resumed.record("ev_0000000000000000", relevant=True)
        with pytest.raises(ValueError, match="not in the calibration sample"):
            resumed.skip("ev_0000000000000000")

        # Run to exhaustion.
        guard = 0
        while (nxt := resumed.next_unlabeled()) is not None:
            guard += 1
            assert guard <= len(sample.event_ids) + 1
            resumed.record(
                nxt.focus.id, relevant=nxt.focus.id in corpus.relevant_ids
            )
        assert resumed.remaining == 0
        assert resumed.next_unlabeled() is None
        assert resumed.completed == len(sample.event_ids) - 1  # one skipped
        assert len(st.load_labels()) == len(sample.event_ids) - 1
    finally:
        st.close()


def test_labeling_session_small_population(
    landlord_events: list[Event],
) -> None:
    """A sample can never exceed the judged population."""
    subset = landlord_events[:12]
    st = _session_store(subset)
    try:
        judgments = [
            RelevanceJudgment(
                event_id=ev.id,
                score=_unit(ev.id, salt="small"),
                model_rationale="",
                decided_by=DecidedBy.MODEL,
            )
            for ev in subset
        ]
        sample = stratified_sample(judgments, n=DEFAULT_SAMPLE_SIZE)
        assert len(sample.event_ids) == min(DEFAULT_SAMPLE_SIZE, len(subset))
        session = LabelingSession(st, sample)
        assert session.total == len(subset)
        assert session.remaining == len(subset)
    finally:
        st.close()


# ---------------------------------------------------------------------------
# SPEC test 6 -- the assembled CalibrationResult
# ---------------------------------------------------------------------------


def test_calibration_result_shape(
    oracle_judgments: list[RelevanceJudgment],
    oracle_sample: StratifiedSample,
    oracle_labels: list[Label],
) -> None:
    result = calibrate(oracle_judgments, oracle_labels, oracle_sample)
    assert isinstance(result, CalibrationResult)

    n = len(result.thresholds)
    assert n == 51
    assert len(result.precision) == len(result.recall) == len(result.f1) == n
    assert result.chosen_threshold in result.thresholds
    idx = result.thresholds.index(result.chosen_threshold)
    assert result.precision_at_chosen == pytest.approx(result.precision[idx])
    assert result.recall_at_chosen == pytest.approx(result.recall[idx])

    assert result.sample_size == len(oracle_labels)
    assert result.positives_in_sample == sum(
        1 for lbl in oracle_labels if lbl.relevant
    )
    assert 0 < result.positives_in_sample < result.sample_size

    for ci, point in (
        (result.precision_ci, result.precision_at_chosen),
        (result.recall_ci, result.recall_at_chosen),
    ):
        assert 0.0 <= ci.low <= ci.high <= 1.0
        assert ci.low <= point + 1e-9
        assert point <= ci.high + 1e-9

    # Intervals from 40 labels are not allowed to look like certainty.
    assert result.recall_ci.high - result.recall_ci.low > 0.02

    # F1 is the harmonic mean of the two reported curves.
    for p, r, f in zip(result.precision, result.recall, result.f1):
        expected = 0.0 if p + r == 0 else 2 * p * r / (p + r)
        assert f == pytest.approx(expected)

    assert result.policy.strip()
    # Determinism: same inputs, same numbers.
    again = calibrate(oracle_judgments, oracle_labels, oracle_sample)
    assert again == result


def test_sweep_conventions(
    oracle_judgments: list[RelevanceJudgment],
    oracle_sample: StratifiedSample,
    oracle_labels: list[Label],
) -> None:
    grid, precision, recall, f1 = sweep(
        oracle_judgments, oracle_labels, oracle_sample, thresholds=[0.0, 1.01]
    )
    # Selecting nothing is precision 1.0 by convention, recall 0.0 in fact.
    assert precision[1] == 1.0
    assert recall[1] == 0.0
    assert f1[1] == 0.0
    # Selecting everything is recall 1.0.
    assert recall[0] == 1.0

    # No positive labels is not a measurement and must not be printed as one.
    all_negative = [
        Label(event_id=eid, relevant=False) for eid in oracle_sample.event_ids
    ]
    with pytest.raises(ValueError, match="no positive labels"):
        sweep(oracle_judgments, all_negative, oracle_sample)
    with pytest.raises(ValueError, match="no usable labels"):
        sweep(oracle_judgments, [], oracle_sample)


# ---------------------------------------------------------------------------
# The headline number: estimated relevant messages missed
# ---------------------------------------------------------------------------


def test_missed_estimate_brackets_the_truth(
    oracle_judgments: list[RelevanceJudgment],
    oracle_scores: dict[str, float],
    oracle_sample: StratifiedSample,
    oracle_labels: list[Label],
    corpus: CorpusFixture,
) -> None:
    """The single most important number the product prints."""
    summary = summarize_calibration(
        oracle_judgments, oracle_labels, oracle_sample
    )
    missed = summary.missed
    chosen = summary.result.chosen_threshold

    truth = sum(
        1
        for eid in corpus.relevant_ids
        if oracle_scores[eid] < chosen
    )
    assert truth > 0  # the threshold really does leave some behind

    # Point estimate close to the truth, and the interval contains it.
    assert abs(missed.estimated_missed - truth) <= 6.0
    assert missed.low <= truth <= missed.high
    # The interval is an interval, not a decoration.
    assert missed.high > missed.low

    # Identity: missed == estimated relevant total * (1 - recall).
    assert missed.estimated_missed == pytest.approx(
        missed.estimated_relevant_total * (1.0 - missed.recall)
    )
    assert (
        missed.estimated_selected_relevant + missed.estimated_missed
        == pytest.approx(missed.estimated_relevant_total)
    )
    # The estimated population of relevant messages is near the true 43.
    assert missed.estimated_relevant_total == pytest.approx(
        len(corpus.relevant_ids), abs=8
    )
    assert missed.recall_ci.low <= missed.recall <= missed.recall_ci.high

    # Accounting is closed: every judged event is either represented by some
    # labeled stratum or explicitly reported as unrepresented.
    assert (
        missed.represented_population + missed.unrepresented_population
        == missed.judged_population
    )
    assert missed.judged_population == len(oracle_judgments)

    # A higher threshold can only miss more.
    higher = estimate_missed_relevant(
        oracle_judgments, oracle_labels, oracle_sample, 0.9
    )
    assert higher.estimated_missed >= missed.estimated_missed

    # It says what it does not cover. This is rule 2 in one field.
    for phrase in (
        "estimate, not a count",
        "never surfaced",
        "coverage report",
    ):
        assert phrase in missed.basis


def test_missed_estimate_never_implies_completeness(
    oracle_judgments: list[RelevanceJudgment],
    oracle_sample: StratifiedSample,
    oracle_labels: list[Label],
) -> None:
    """Zero is the most dangerous number here; it must be explained."""
    missed = estimate_missed_relevant(
        oracle_judgments, oracle_labels, oracle_sample, 0.0
    )
    assert missed.point == 0
    text = render_missed_estimate(missed)
    assert "does NOT mean nothing was missed" in text
    lowered = text.lower()
    for forbidden in (
        "all of the relevant",
        "every relevant message",
        "complete set",
        "we found everything",
        "you have everything",
    ):
        assert forbidden not in lowered
    # The only sentence containing "nothing was missed" is the one denying it.
    assert lowered.count("nothing was missed") == 1
    assert "does not mean nothing was missed" in lowered
    assert text.isascii()


# ---------------------------------------------------------------------------
# Rendering: the curve the user actually looks at
# ---------------------------------------------------------------------------


def test_curve_renders_as_text_and_data(
    oracle_judgments: list[RelevanceJudgment],
    oracle_sample: StratifiedSample,
    oracle_labels: list[Label],
) -> None:
    summary = summarize_calibration(
        oracle_judgments, oracle_labels, oracle_sample
    )
    result = summary.result

    points = curve_points(result)
    assert len(points) == len(result.thresholds)
    assert sum(1 for pt in points if pt.chosen) == 1
    chosen_point = next(pt for pt in points if pt.chosen)
    assert chosen_point.threshold == result.chosen_threshold
    assert chosen_point.recall == result.recall_at_chosen

    rows = render_curve_rows(result)
    assert len(rows) == len(points)
    assert set(rows[0]) == {"threshold", "precision", "recall", "f1", "chosen"}
    assert sum(1 for row in rows if row["chosen"]) == 1

    plot = render_pr_curve(result)
    assert plot.isascii()
    assert "O" in plot  # the chosen operating point is marked
    assert "*" in plot
    assert "precision" in plot and "recall" in plot
    assert "1.00 |" in plot and "0.00 |" in plot
    lines = plot.splitlines()
    assert len(lines) >= 15
    assert max(len(line) for line in lines) <= 100

    table = render_sweep_table(result)
    assert table.isascii()
    assert "threshold" in table and "precision" in table and "recall" in table
    assert table.count("<- chosen") == 1
    assert f"{result.chosen_threshold:9.2f}" in table

    report = render_calibration_text(summary)
    assert report.isascii()
    assert "CALIBRATION ON HAND LABELS" in report
    assert "ESTIMATED RELEVANT MESSAGES MISSED AT THIS THRESHOLD" in report
    assert "95% CI" in report
    assert f"Threshold: {result.chosen_threshold:.2f}" in report
    assert result.policy.split(".")[0] in report.replace("\n", " ")
    assert "recall" in report.lower()
    # No emoji, no control characters, nothing that needs a font.
    assert all(ch == "\n" or ch.isprintable() for ch in report)


def test_render_survives_degenerate_curves(
    oracle_judgments: list[RelevanceJudgment],
    oracle_sample: StratifiedSample,
) -> None:
    """One positive label, everything else negative: the report must still
    render, and must still be honest about the uncertainty."""
    positives = [
        eid
        for eid in oracle_sample.event_ids
        if oracle_sample.bin_of_event[eid] == max(
            oracle_sample.bin_of_event.values()
        )
    ][:1]
    labels = [
        Label(event_id=eid, relevant=eid in positives)
        for eid in oracle_sample.event_ids
    ]
    summary = summarize_calibration(oracle_judgments, labels, oracle_sample)
    assert summary.result.positives_in_sample == 1
    text = render_calibration_text(summary)
    assert text.isascii()
    # One positive label cannot produce a tight recall interval.
    assert (
        summary.result.recall_ci.high - summary.result.recall_ci.low > 0.5
    )
