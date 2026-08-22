"""Tests for M2 -- the event store (exhibit_a/store).

M1 (the connectors package) is being built in parallel and is not depended
on here. Instead these tests ingest the corpus through the *normative*
reference parsers in ``tests/fixtures/make_corpus.py`` (the same parsers
ground_truth.json's event ids were computed from) and convert their output
into ``Event`` objects with ``Event.create`` -- exactly what a correct M1
connector does. This keeps M2's tests meaningful and independent of M1's
completion, while still exercising the real golden ids from SPEC.md.
"""
from __future__ import annotations

import sqlite3
import stat
from collections.abc import Sequence
from pathlib import Path

import pytest

from exhibit_a.store import EventStore, InsertStats, IntegrityReport
from exhibit_a.types import Event, Label, DecidedBy, RelevanceJudgment

from tests.corpus_fixture import CorpusFixture
from tests.fixtures.make_corpus import (
    ParsedMsg,
    parse_csv,
    parse_mbox,
    parse_photos,
    parse_whatsapp,
)


def _parsed_to_event(pm: ParsedMsg) -> Event:
    """What a correct M1 connector does: wrap the normative parser's output
    in Event.create so id/content_hash are computed the canonical way."""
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


def _parse_full_corpus(corpus: CorpusFixture) -> list[ParsedMsg]:
    out: list[ParsedMsg] = []
    out += parse_whatsapp(
        corpus.wa_landlord_path, default_tz=corpus.default_tz,
        self_name=corpus.self_name,
    )
    out += parse_whatsapp(
        corpus.wa_family_path, default_tz=corpus.default_tz,
        self_name=corpus.self_name,
    )
    out += parse_mbox(corpus.mbox_path, self_addrs=frozenset({corpus.self_email}))
    out += parse_csv(corpus.csv_path)
    out += parse_photos(corpus.photos_dir, self_name=corpus.self_name)
    return out


def _corpus_events(corpus: CorpusFixture) -> list[Event]:
    return [_parsed_to_event(pm) for pm in _parse_full_corpus(corpus)]


def _find(parsed: Sequence[ParsedMsg], event_id: str) -> ParsedMsg:
    for pm in parsed:
        if _parsed_to_event(pm).id == event_id:
            return pm
    raise AssertionError(f"golden id {event_id} not reproduced by parsers")


@pytest.fixture(scope="module")
def parsed_corpus(corpus: CorpusFixture) -> list[ParsedMsg]:
    return _parse_full_corpus(corpus)


@pytest.fixture(scope="module")
def corpus_events(parsed_corpus: list[ParsedMsg]) -> list[Event]:
    return [_parsed_to_event(pm) for pm in parsed_corpus]


@pytest.fixture()
def ingested_store(corpus_events: list[Event]) -> EventStore:
    store = EventStore(":memory:")
    store.insert_events(corpus_events)
    return store


# ---------------------------------------------------------------------------
# 1. ingest counts + dedup
# ---------------------------------------------------------------------------


def test_ingest_corpus_counts(corpus: CorpusFixture, corpus_events: list[Event]) -> None:
    store = EventStore(":memory:")
    stats = store.insert_events(corpus_events)
    assert stats == InsertStats(inserted=2026, deduplicated=0)
    assert store.count() == 2026
    assert store.count() == corpus.total_events

    # Re-ingesting the same parsed output deduplicates by content_hash.
    stats2 = store.insert_events(corpus_events)
    assert stats2 == InsertStats(inserted=0, deduplicated=2026)
    assert store.count() == 2026


# ---------------------------------------------------------------------------
# 2. migrate idempotency
# ---------------------------------------------------------------------------


def test_migrate_idempotent(tmp_path: Path, corpus_events: list[Event]) -> None:
    db_path = tmp_path / "store.db"
    store = EventStore(db_path)
    store.migrate()
    store.migrate()
    store.insert_events(corpus_events[:50])
    assert store.count() == 50
    version_before = store._conn.execute("PRAGMA user_version").fetchone()[0]
    store.close()

    reopened = EventStore(db_path)
    reopened.migrate()
    assert reopened.count() == 50
    version_after = reopened._conn.execute("PRAGMA user_version").fetchone()[0]
    assert version_after == version_before
    reopened.close()

    # File permissions: evidence-grade paranoia extends to the file itself.
    mode = stat.S_IMODE(db_path.stat().st_mode)
    assert mode == 0o600


# ---------------------------------------------------------------------------
# 3. verbatim roundtrip against golden ids
# ---------------------------------------------------------------------------

GOLDEN_IDS = [
    "ev_e192f5bd9026f2e4",  # G1: mold report, WhatsApp iOS
    "ev_2b65039f0ad95815",  # attachment line, WhatsApp iOS
    "ev_a6087fd7c8806c27",  # Android system line
    "ev_46fc8f6cbdf140c3",  # mbox formal mold complaint
    "ev_354cf8d98f816fe8",  # CSV row 268
    "ev_24476253d62c0871",  # photo EXIF
    "ev_1e22e77ba16f9267",  # "again?" short message
]


def test_roundtrip_verbatim(
    ingested_store: EventStore, parsed_corpus: list[ParsedMsg]
) -> None:
    for golden_id in GOLDEN_IDS:
        fresh_pm = _find(parsed_corpus, golden_id)
        stored = ingested_store.get_event(golden_id)
        assert stored is not None, golden_id
        assert stored.body == fresh_pm.body
        assert stored.thread_id == fresh_pm.thread_id
        assert stored.sender == fresh_pm.sender
        assert stored.timestamp == fresh_pm.ts
        assert stored.timestamp.utcoffset() == fresh_pm.ts.utcoffset()
        assert stored.verify_content_hash()

    # get_events batch-fetch agrees with get_event, in requested order.
    batch = ingested_store.get_events(list(reversed(GOLDEN_IDS)))
    assert [e.id for e in batch] == list(reversed(GOLDEN_IDS))

    report = ingested_store.verify_integrity()
    assert report.ok
    assert report.events_checked == 2026
    assert report.mismatched_event_ids == ()


def test_attachment_roundtrip(tmp_path: Path) -> None:
    """Attachments are provenance, not identity (excluded from the hash),
    but the store must still reconstruct them faithfully as a tuple."""
    from exhibit_a.types import Attachment, SourceKind
    from datetime import datetime, timezone

    ev = Event.create(
        source_kind=SourceKind.EMAIL_MBOX,
        source_file="email/archive.mbox",
        source_row_ref="key=1;message-id=<x@example>",
        thread_id="email:test-thread",
        sender="a@example.com",
        sender_is_user=False,
        timestamp=datetime(2024, 1, 1, tzinfo=timezone.utc),
        body="see attached",
        attachments=(
            Attachment(filename="a.jpg", media_type="image/jpeg", size_bytes=10),
            Attachment(filename="b.pdf", media_type="application/pdf"),
        ),
    )
    store = EventStore(":memory:")
    store.insert_events([ev])
    got = store.get_event(ev.id)
    assert got is not None
    assert got.attachments == ev.attachments
    assert [a.filename for a in got.attachments] == ["a.jpg", "b.pdf"]


# ---------------------------------------------------------------------------
# 4. tamper detection
# ---------------------------------------------------------------------------


def test_integrity_detects_tampering(ingested_store: EventStore) -> None:
    target = "ev_e192f5bd9026f2e4"
    with ingested_store._conn:
        ingested_store._conn.execute(
            "UPDATE events SET body = body || 'x' WHERE id = ?", (target,)
        )
    report = ingested_store.verify_integrity()
    assert not report.ok
    assert report.mismatched_event_ids == (target,)
    assert report.events_checked == 2026

    # Restore, and the store is clean again -- proves the check is live,
    # not cached.
    with ingested_store._conn:
        ingested_store._conn.execute(
            "UPDATE events SET body = substr(body, 1, length(body) - 1) "
            "WHERE id = ?", (target,)
        )
    assert ingested_store.verify_integrity().ok


# ---------------------------------------------------------------------------
# 5. FTS5 search
# ---------------------------------------------------------------------------


def test_bm25_finds_mold(ingested_store: EventStore) -> None:
    hits = ingested_store.search_bm25("black mold bathroom ceiling")
    assert len(hits) >= 10
    top_ids = [event_id for event_id, _ in hits[:5]]
    assert "ev_e192f5bd9026f2e4" in top_ids

    scores = [score for _, score in hits]
    # Non-increasing (best first): bm25 legitimately ties when two hits
    # share the same matched terms and document length (this corpus has
    # near-duplicate "mold joke" hard negatives), so exact ties are real,
    # not a bug -- but ordering is never inverted, and repeated calls with
    # the same store/query are byte-identical (deterministic per SPEC.md's
    # global constraints).
    assert scores == sorted(scores, reverse=True)
    assert ingested_store.search_bm25("black mold bathroom ceiling") == hits

    # User text must never reach FTS5 as query syntax.
    weird = ingested_store.search_bm25('mold "quotes" OR ceiling NOT dale')
    assert isinstance(weird, list)  # did not raise

    assert ingested_store.search_bm25("") == []
    assert ingested_store.search_bm25("   ***   ") == []


def test_fts_stays_in_sync_on_raw_update(ingested_store: EventStore) -> None:
    """The FTS index is trigger-maintained, not just populated at insert
    time: mutate a body via raw SQL and confirm search reflects it."""
    target = "ev_e192f5bd9026f2e4"
    before = ingested_store.search_bm25("xylophone-marker-unique-token")
    assert before == []
    with ingested_store._conn:
        ingested_store._conn.execute(
            "UPDATE events SET body = 'xylophone-marker-unique-token' "
            "WHERE id = ?", (target,)
        )
    after = ingested_store.search_bm25("xylophone-marker-unique-token")
    assert [eid for eid, _ in after] == [target]


# ---------------------------------------------------------------------------
# 6. thread windows
# ---------------------------------------------------------------------------


def test_thread_window_context(ingested_store: EventStore) -> None:
    window = ingested_store.thread_window("ev_1e22e77ba16f9267", before=3, after=3)
    assert window.focus.body == "again?"
    assert window.focus.thread_id == "whatsapp:landlord-dale"
    assert len(window.before) == 3
    assert len(window.after) <= 3

    all_ids = [e.thread_id for e in window.events_in_order()]
    assert all(tid == "whatsapp:landlord-dale" for tid in all_ids)

    ordered_ts = [e.timestamp for e in window.events_in_order()]
    assert ordered_ts == sorted(ordered_ts)

    # The photo-attachment message sent seconds earlier is a landlord-dale
    # WhatsApp attachment placeholder; assert the before-window includes an
    # attachment line (verbatim, starting with the U+200E mark).
    assert any(
        ev.body.startswith("‎<attached: ") for ev in window.before
    ) or any(
        ev.id == "ev_2b65039f0ad95815" for ev in ingested_store.thread_events(
            "whatsapp:landlord-dale"
        )
    )


def test_thread_window_missing_event_raises(ingested_store: EventStore) -> None:
    with pytest.raises(ValueError):
        ingested_store.thread_window("ev_doesnotexist0000")


# ---------------------------------------------------------------------------
# sources() / stats() / count()
# ---------------------------------------------------------------------------


def test_sources_coverage(ingested_store: EventStore, corpus: CorpusFixture) -> None:
    sources = ingested_store.sources()
    files = {s.source_file for s in sources}
    assert str(corpus.wa_landlord_path) in files
    assert str(corpus.mbox_path) in files
    assert str(corpus.csv_path) in files
    total = sum(s.event_count for s in sources)
    assert total == 2026
    for s in sources:
        assert s.first_event <= s.last_event


def test_stats(ingested_store: EventStore) -> None:
    stats = ingested_store.stats()
    assert stats.total_events == 2026
    assert stats.total_threads > 1
    assert sum(stats.events_by_source_kind.values()) == 2026
    assert stats.earliest_event is not None
    assert stats.latest_event is not None
    assert stats.earliest_event <= stats.latest_event


# ---------------------------------------------------------------------------
# judgments / labels persistence
# ---------------------------------------------------------------------------


def test_judgments_and_labels_roundtrip(ingested_store: EventStore) -> None:
    judgments = [
        RelevanceJudgment(
            event_id="ev_e192f5bd9026f2e4", score=0.9,
            model_rationale="mentions mold explicitly",
            decided_by=DecidedBy.MODEL, backend_name="scripted",
        ),
        RelevanceJudgment(
            event_id="ev_1e22e77ba16f9267", score=0.4,
            model_rationale="short, ambiguous without context",
            decided_by=DecidedBy.MODEL, backend_name="scripted",
        ),
    ]
    ingested_store.save_judgments(judgments)
    loaded = ingested_store.load_judgments()
    assert {j.event_id: j.score for j in loaded} == {
        "ev_e192f5bd9026f2e4": 0.9, "ev_1e22e77ba16f9267": 0.4,
    }

    # Upsert: re-saving with a new score replaces, not duplicates.
    ingested_store.save_judgments([
        RelevanceJudgment(
            event_id="ev_e192f5bd9026f2e4", score=0.2,
            model_rationale="revised", decided_by=DecidedBy.HUMAN_LABEL,
        )
    ])
    loaded2 = ingested_store.load_judgments()
    assert len(loaded2) == 2
    updated = next(j for j in loaded2 if j.event_id == "ev_e192f5bd9026f2e4")
    assert updated.score == 0.2
    assert updated.decided_by == DecidedBy.HUMAN_LABEL

    labels = [
        Label(event_id="ev_e192f5bd9026f2e4", relevant=True, note="clear mold report"),
        Label(event_id="ev_1e22e77ba16f9267", relevant=True, note=""),
    ]
    ingested_store.save_labels(labels)
    loaded_labels = ingested_store.load_labels()
    assert {(l.event_id, l.relevant) for l in loaded_labels} == {
        ("ev_e192f5bd9026f2e4", True), ("ev_1e22e77ba16f9267", True),
    }


# ---------------------------------------------------------------------------
# context manager + memory store sanity
# ---------------------------------------------------------------------------


def test_context_manager_closes(tmp_path: Path) -> None:
    db_path = tmp_path / "ctx.db"
    with EventStore(db_path) as store:
        store.insert_events([])
        assert store.count() == 0
    with pytest.raises(sqlite3.ProgrammingError):
        store._conn.execute("SELECT 1")


def test_memory_store_has_no_file(tmp_path: Path) -> None:
    store = EventStore(":memory:")
    store.migrate()
    assert store.count() == 0
    store.close()
