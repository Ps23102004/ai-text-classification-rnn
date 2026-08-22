"""Integrity tests for the committed corpus fixture.

These tests re-parse the committed export files with the normative reference
parsers in tests/fixtures/make_corpus.py and check that the ground truth is
exactly reproducible. M1 connectors must produce the same event ids.
"""
from __future__ import annotations

import hashlib
import json
from datetime import timedelta
from pathlib import Path

import pytest

from exhibit_a.types import compute_content_hash, event_id_from_hash
from tests.corpus_fixture import CorpusFixture
from tests.fixtures import make_corpus as mc


@pytest.fixture(scope="module")
def parsed(corpus: CorpusFixture) -> list[mc.ParsedMsg]:
    out: list[mc.ParsedMsg] = []
    out += mc.parse_whatsapp(corpus.wa_landlord_path,
                             default_tz=corpus.default_tz,
                             self_name=corpus.self_name)
    out += mc.parse_whatsapp(corpus.wa_family_path,
                             default_tz=corpus.default_tz,
                             self_name=corpus.self_name)
    out += mc.parse_mbox(corpus.mbox_path,
                         self_addrs=frozenset({corpus.self_email}))
    out += mc.parse_csv(corpus.csv_path)
    out += mc.parse_photos(corpus.photos_dir, self_name=corpus.self_name)
    return out


@pytest.fixture(scope="module")
def event_ids(parsed: list[mc.ParsedMsg]) -> dict[str, mc.ParsedMsg]:
    out: dict[str, mc.ParsedMsg] = {}
    for pm in parsed:
        h = compute_content_hash(pm.source_kind, pm.thread_id, pm.sender,
                                 pm.ts, pm.body)
        out[event_id_from_hash(h)] = pm
    return out


def test_committed_files_match_manifest_hashes(corpus: CorpusFixture) -> None:
    """Guards against accidental edits to committed fixture files."""
    for rel, expected in corpus.manifest["file_sha256"].items():
        actual = hashlib.sha256((corpus.root / rel).read_bytes()).hexdigest()
        assert actual == expected, f"fixture file {rel} was modified"


def test_total_events_and_uniqueness(
        corpus: CorpusFixture, parsed: list[mc.ParsedMsg],
        event_ids: dict[str, mc.ParsedMsg]) -> None:
    assert len(parsed) == corpus.total_events
    assert 1200 <= len(parsed) <= 2500
    assert len(event_ids) == len(parsed)  # no id collisions


def test_ground_truth_ids_all_resolvable(
        corpus: CorpusFixture, event_ids: dict[str, mc.ParsedMsg]) -> None:
    missing = corpus.relevant_ids - event_ids.keys()
    assert not missing, f"relevant ids not reproducible: {missing}"
    assert not (corpus.hard_negative_ids - event_ids.keys())
    assert set(corpus.seed_ids) <= corpus.relevant_ids
    for eid in corpus.relevant_ids:
        assert event_ids[eid].body.strip(), "relevant event with empty body"


def test_incident_structure(corpus: CorpusFixture,
                            event_ids: dict[str, mc.ParsedMsg]) -> None:
    assert len(corpus.incidents) == 9
    assert sum(len(r["event_ids"]) for r in corpus.incidents) == \
        len(corpus.relevant_ids)
    prev_end = None
    for rec in corpus.incidents:
        stamps = sorted(event_ids[eid].ts for eid in rec["event_ids"])
        for a, b in zip(stamps, stamps[1:]):
            assert b - a < timedelta(hours=66)
        if prev_end is not None:
            assert stamps[0] - prev_end >= timedelta(days=10)
        prev_end = stamps[-1]


def test_short_context_dependent_messages_exist(
        corpus: CorpusFixture, event_ids: dict[str, mc.ParsedMsg]) -> None:
    bodies = {event_ids[eid].body for eid in corpus.short_relevant_ids}
    assert {"again?", "it's back.", "any update?", "still nothing"} <= bodies


def test_coverage_gap_is_empty_and_long(
        corpus: CorpusFixture, parsed: list[mc.ParsedMsg]) -> None:
    from zoneinfo import ZoneInfo

    tz = ZoneInfo(corpus.default_tz)
    gap_start, gap_end = corpus.gap
    assert (gap_end - gap_start).days >= 120
    for pm in parsed:
        assert not (gap_start <= pm.ts.astimezone(tz).date() <= gap_end)


def test_relevant_events_span_three_sources(
        corpus: CorpusFixture, event_ids: dict[str, mc.ParsedMsg]) -> None:
    kinds = {event_ids[eid].source_kind.value for eid in corpus.relevant_ids}
    assert {"whatsapp", "email_mbox", "generic_csv"} <= kinds


def test_regeneration_is_deterministic(corpus: CorpusFixture,
                                       tmp_path: Path) -> None:
    out = tmp_path / "corpus_regen"
    mc.build_corpus(out)
    for rel, expected in corpus.manifest["file_sha256"].items():
        actual = hashlib.sha256((out / rel).read_bytes()).hexdigest()
        assert actual == expected, f"regeneration of {rel} not deterministic"
    regen_gt = json.loads((out / "ground_truth.json").read_text())
    assert regen_gt == corpus.ground_truth


def test_photo_exif_timestamps(corpus: CorpusFixture) -> None:
    got = {p.name: mc.read_jpeg_exif_datetime(p.read_bytes())
           for p in sorted(corpus.photos_dir.glob("*.jpg"))}
    assert len(got) == 4
    img = got["IMG_2101.jpg"]
    assert (img.year, img.month, img.day, img.hour, img.minute, img.second) \
        == (2024, 4, 8, 9, 13, 27)
    assert img.utcoffset() == timedelta(hours=-4)
