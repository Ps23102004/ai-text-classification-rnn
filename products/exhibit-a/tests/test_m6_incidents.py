"""Tests for M6 -- incident clustering and the coverage report
(exhibit_a/incidents/segment.py, exhibit_a/incidents/coverage.py).

The store fixture ingests the whole shipped corpus once (module-scoped),
exactly the way test_m4_judge.py does it, so this module's acceptance bar
depends on the real corpus and not on hand-built fixtures.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from exhibit_a.connectors import (
    iter_generic_csv,
    iter_mbox,
    iter_photos,
    iter_whatsapp,
)
from exhibit_a.incidents import (
    DEFAULT_GAP_HOURS,
    build_coverage,
    format_incident_heading,
    propose_incident_labels,
    segment_incidents,
)
from exhibit_a.judge import MAX_LABEL_CHARS, ScriptedBackend
from exhibit_a.store import EventStore
from exhibit_a.types import (
    COVERAGE_BASE_UNKNOWNS,
    Event,
    Issue,
    MODEL_PROPOSED_MARKER,
    SourceKind,
)

from tests.corpus_fixture import CorpusFixture

GENERATED_AT = datetime(2026, 1, 1, tzinfo=timezone.utc)


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture(scope="module")
def store(corpus: CorpusFixture) -> EventStore:
    """The whole shipped archive, ingested through M1 into an M2 store."""
    events: list[Event] = []
    events += iter_whatsapp(
        corpus.wa_landlord_path,
        default_tz=corpus.default_tz,
        self_name=corpus.self_name,
    )
    events += iter_whatsapp(
        corpus.wa_family_path,
        default_tz=corpus.default_tz,
        self_name=corpus.self_name,
    )
    events += iter_mbox(
        corpus.mbox_path, self_addrs=frozenset({corpus.self_email})
    )
    events += iter_generic_csv(corpus.csv_path)
    events += iter_photos(
        corpus.photos_dir,
        default_tz=corpus.default_tz,
        self_name=corpus.self_name,
    )
    db = EventStore(":memory:")
    stats = db.insert_events(events)
    assert stats.inserted == corpus.total_events
    return db


@pytest.fixture(scope="module")
def relevant_events(store: EventStore, corpus: CorpusFixture) -> list[Event]:
    events = store.get_events(list(corpus.relevant_ids))
    assert len(events) == len(corpus.relevant_ids) == 43
    return events


@pytest.fixture()
def issue(corpus: CorpusFixture) -> Issue:
    return Issue(description=corpus.issue_description, name="test-issue")


# ---------------------------------------------------------------------------
# 1. segmentation recovers the nine ground-truth incidents
# ---------------------------------------------------------------------------


def test_segmentation_recovers_nine_incidents(
    relevant_events: list[Event], corpus: CorpusFixture
) -> None:
    incidents = segment_incidents(relevant_events, gap_hours=DEFAULT_GAP_HOURS)

    assert len(incidents) == 9
    # Ordinals are 1..9, strictly chronological (each incident's start is
    # after the previous incident's end -- that is what "clustered by time
    # gap" means).
    assert [inc.ordinal for inc in incidents] == list(range(1, 10))
    for prev, cur in zip(incidents, incidents[1:]):
        assert prev.end < cur.start

    got_sets = {frozenset(inc.event_ids) for inc in incidents}
    want_sets = {
        frozenset(rec["event_ids"]) for rec in corpus.incidents
    }
    assert got_sets == want_sets, (
        "clustering quality at the default 72h gap: recovered "
        f"{len(got_sets & want_sets)}/9 ground-truth incidents exactly; "
        f"missing={want_sets - got_sets}, extra={got_sets - want_sets}"
    )

    # Every member event actually belongs to that incident's own bounds.
    for inc in incidents:
        for eid in inc.event_ids:
            ev = next(e for e in relevant_events if e.id == eid)
            assert inc.start <= ev.timestamp <= inc.end


# ---------------------------------------------------------------------------
# 2. gap_hours sensitivity
# ---------------------------------------------------------------------------


def test_gap_parameter_sensitivity(
    relevant_events: list[Event], corpus: CorpusFixture
) -> None:
    i4_ids = frozenset(
        next(r for r in corpus.incidents if r["key"] == "I4")["event_ids"]
    )
    i1_ids = frozenset(
        next(r for r in corpus.incidents if r["key"] == "I1")["event_ids"]
    )
    i2_ids = frozenset(
        next(r for r in corpus.incidents if r["key"] == "I2")["event_ids"]
    )

    # A tighter gap (48h) splits I4's internal 58.7h silence: I4's six
    # events no longer land in a single cluster, and the total incident
    # count goes up by exactly that one split.
    tight = segment_incidents(relevant_events, gap_hours=48.0)
    assert len(tight) == 10
    i4_groups = [
        frozenset(inc.event_ids) & i4_ids
        for inc in tight
        if frozenset(inc.event_ids) & i4_ids
    ]
    assert len(i4_groups) == 2
    assert sum(len(g) for g in i4_groups) == len(i4_ids)
    for g in i4_groups:
        assert 0 < len(g) < len(i4_ids)

    # A much looser gap (14 days) merges I1 and I2, which the ground truth
    # places 13 days apart -- fewer clusters overall, and I1's and I2's
    # events end up sharing one cluster.
    loose = segment_incidents(relevant_events, gap_hours=24 * 14.0)
    assert len(loose) < 9
    merged = next(
        inc for inc in loose if set(inc.event_ids) & i1_ids
    )
    assert i1_ids <= frozenset(merged.event_ids)
    assert i2_ids <= frozenset(merged.event_ids)


def test_segmentation_rejects_empty_and_bad_gap(
    relevant_events: list[Event],
) -> None:
    with pytest.raises(ValueError):
        segment_incidents([])
    with pytest.raises(ValueError):
        segment_incidents(relevant_events, gap_hours=0.0)
    with pytest.raises(ValueError):
        segment_incidents(relevant_events, gap_hours=-5.0)


# ---------------------------------------------------------------------------
# 3. participants and bounds
# ---------------------------------------------------------------------------


def test_participants_and_bounds(
    relevant_events: list[Event], corpus: CorpusFixture
) -> None:
    incidents = segment_incidents(relevant_events, gap_hours=DEFAULT_GAP_HOURS)
    i4_rec = next(r for r in corpus.incidents if r["key"] == "I4")
    i4 = next(
        inc for inc in incidents
        if frozenset(inc.event_ids) == frozenset(i4_rec["event_ids"])
    )

    assert set(i4.participants) == {
        "Priya Sharma",
        "Dale Kowalski",
        "FixIt Maintenance",
    }
    # participants are sorted
    assert list(i4.participants) == sorted(i4.participants)

    member_events = [
        e for e in relevant_events if e.id in set(i4.event_ids)
    ]
    assert i4.start == min(e.timestamp for e in member_events)
    assert i4.end == max(e.timestamp for e in member_events)

    # ordinals strictly chronological across all nine
    for prev, cur in zip(incidents, incidents[1:]):
        assert prev.ordinal + 1 == cur.ordinal
        assert prev.start < cur.start


def test_system_senders_excluded_from_participants() -> None:
    """A system-line event (sender == "") contributes to the incident's
    span but never appears as a participant."""
    base = datetime(2024, 1, 1, 9, 0, tzinfo=timezone.utc)
    real = Event.create(
        source_kind=SourceKind.WHATSAPP,
        source_file="f",
        source_row_ref="r1",
        thread_id="whatsapp:t",
        sender="Alice",
        sender_is_user=False,
        timestamp=base,
        body="hello",
    )
    system = Event.create(
        source_kind=SourceKind.WHATSAPP,
        source_file="f",
        source_row_ref="r2",
        thread_id="whatsapp:t",
        sender="",
        sender_is_user=False,
        timestamp=base + timedelta(minutes=5),
        body="Alice added Bob",
    )
    incidents = segment_incidents([real, system], gap_hours=72.0)
    assert len(incidents) == 1
    inc = incidents[0]
    assert inc.participants == ("Alice",)
    assert set(inc.event_ids) == {real.id, system.id}
    assert inc.end == system.timestamp


# ---------------------------------------------------------------------------
# 4. proposed labels are marked, never presented as fact
# ---------------------------------------------------------------------------


def test_proposed_labels_are_marked(
    store: EventStore, relevant_events: list[Event], issue: Issue
) -> None:
    incidents = segment_incidents(relevant_events, gap_hours=DEFAULT_GAP_HOURS)

    responses = {
        incidents[0].id: {"label": "Mold report to landlord"},
        incidents[1].id: {"label": "x" * (MAX_LABEL_CHARS + 1)},  # too long
        incidents[2].id: {"nope": "no label key at all"},  # bad shape
        incidents[3].id: RuntimeError("backend is down"),  # raises
    }
    backend = ScriptedBackend(responses=responses, default_response={"label": ""})

    labeled = propose_incident_labels(backend, issue, incidents, store)
    assert len(labeled) == len(incidents)

    by_ordinal = {inc.ordinal: inc for inc in labeled}

    good = by_ordinal[incidents[0].ordinal]
    assert good.model_proposed_label == "Mold report to landlord"
    heading = format_incident_heading(good)
    assert MODEL_PROPOSED_MARKER in heading
    assert good.model_proposed_label in heading
    assert f"Incident {good.ordinal}" in heading

    too_long = by_ordinal[incidents[1].ordinal]
    assert too_long.model_proposed_label == ""
    assert MODEL_PROPOSED_MARKER not in format_incident_heading(too_long)

    bad_shape = by_ordinal[incidents[2].ordinal]
    assert bad_shape.model_proposed_label == ""

    raised = by_ordinal[incidents[3].ordinal]
    assert raised.model_proposed_label == ""

    # Untouched incidents (no scripted response, empty default) also stay
    # unlabeled rather than getting a made-up fallback string.
    for inc in labeled[4:]:
        assert inc.model_proposed_label == ""
        assert format_incident_heading(inc) == f"Incident {inc.ordinal}"

    # propose_incident_labels must not mutate its inputs.
    assert all(inc.model_proposed_label == "" for inc in incidents)


def test_format_incident_heading_no_label() -> None:
    incidents = segment_incidents(
        [
            Event.create(
                source_kind=SourceKind.WHATSAPP,
                source_file="f",
                source_row_ref="r",
                thread_id="whatsapp:t",
                sender="Alice",
                sender_is_user=False,
                timestamp=datetime(2024, 1, 1, tzinfo=timezone.utc),
                body="hi",
            )
        ],
        gap_hours=72.0,
    )
    heading = format_incident_heading(incidents[0])
    assert heading == "Incident 1"
    assert MODEL_PROPOSED_MARKER not in heading


# ---------------------------------------------------------------------------
# 5. coverage finds the seeded gap
# ---------------------------------------------------------------------------


def test_coverage_finds_the_seeded_gap(
    store: EventStore, corpus: CorpusFixture
) -> None:
    report = build_coverage(store, min_gap_days=14.0, generated_at=GENERATED_AT)

    assert report.total_events == corpus.total_events == 2026
    assert report.generated_at == GENERATED_AT

    big_gaps = [g for g in report.gaps if g.days > 60]
    assert len(big_gaps) == 1
    gap = big_gaps[0]
    # The ground truth gap dates (2023-11-12 .. 2024-03-18) mark the
    # deliberately-empty span; the detected gap runs from the last real
    # event before it to the first real event after it, which sit just
    # outside that span. "within a day either side" of SPEC.md is checked
    # against a 2-day tolerance to account for that boundary event, not the
    # gap edge itself.
    want_start, want_end = corpus.gap
    assert abs((gap.start.date() - want_start).days) <= 2
    assert abs((gap.end.date() - want_end).days) <= 2

    # per-source first/last matches the ingested store's own extremes.
    all_events = list(store.all_events())
    overall_first = min(e.timestamp for e in all_events)
    overall_last = max(e.timestamp for e in all_events)
    src_first = min(sc.first_event for sc in report.sources)
    src_last = max(sc.last_event for sc in report.sources)
    assert src_first == overall_first
    assert src_last == overall_last
    assert sum(sc.event_count for sc in report.sources) == report.total_events

    for base in COVERAGE_BASE_UNKNOWNS:
        assert base in report.unknowns
    # exactly one gap-naming sentence, mentioning the day count
    gap_sentences = [
        u for u in report.unknowns
        if u.startswith("No source contains any message between")
    ]
    assert len(gap_sentences) == 1
    assert "cannot know whether messages existed" in gap_sentences[0]


# ---------------------------------------------------------------------------
# 6. coverage honesty even when nothing crosses the threshold
# ---------------------------------------------------------------------------


def test_coverage_honesty_with_min_gap(store: EventStore) -> None:
    report = build_coverage(store, min_gap_days=200.0, generated_at=GENERATED_AT)

    assert report.gaps == ()
    for base in COVERAGE_BASE_UNKNOWNS:
        assert base in report.unknowns
    # no gap-naming sentence, but the base honesty statements are all still
    # there -- zero detected gaps must never read as "nothing is missing".
    assert not any(
        u.startswith("No source contains any message between")
        for u in report.unknowns
    )


def test_coverage_rejects_nonpositive_min_gap(store: EventStore) -> None:
    with pytest.raises(ValueError):
        build_coverage(store, min_gap_days=0.0, generated_at=GENERATED_AT)
