"""End-to-end integration tests: ``exhibit_a.pipeline.run_case`` over the
full fixture corpus.

The module suites (test_m1..test_m8) prove each stage in isolation. These
tests prove the assembled product: one call from five raw export files to a
rendered, hash-verified exhibit PDF, with the statistics honest along the
way.

Two complete runs anchor everything, both deterministic:

* ``oracle_run`` -- a PERFECT judge (ground truth -> 0.95, else 0.05).
  Isolates the plumbing: if anything here fails, the pipeline lost or
  invented data on its own, and no amount of model quality could hide it.
* ``noisy_run`` -- a deliberately IMPERFECT judge (``NoisyOracle``: 8%
  false-negative, 2% false-positive, error rates tripled on the corpus's
  tagged hard negatives and doubled on the short context-dependent
  messages, errors placed NEAR the decision boundary). This is the
  realistic scenario, and it is what the calibration statistics are for:
  the tests assert that the measured intervals actually bracket the true
  population numbers the tool cannot see.

Every number asserted below is exact because every input is seeded: the
oracle keys its noise off blake2b(seed, event_id), the calibration sample
off random.Random(7), and ``generated_at`` is pinned. If a refactor changes
one of these numbers, the assertion failing is the point -- look at what
changed and re-derive, do not just bump the constant.
"""
from __future__ import annotations

import hashlib
import json
import re
import shutil
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

import pytest

from exhibit_a.exhibit import render_text, verify_exhibit
from exhibit_a.judge import NoisyOracle, ScriptedBackend
from exhibit_a.pipeline import CaseResult, SourceSpec, run_case
from exhibit_a.store import EventStore
from exhibit_a.types import (
    NON_COMPLETENESS_STATEMENT,
    Issue,
    SourceKind,
    to_jsonable,
)
from tests.corpus_fixture import CorpusFixture, load_corpus

#: Pinned so exhibits are reproducible byte-for-byte across runs.
GENERATED_AT = datetime(2026, 8, 22, 12, 0, tzinfo=timezone.utc)

#: Per-source event counts the connectors must recover (the corpus
#: manifest's own numbers; also asserted in aggregate as 2,026).
EXPECTED_SOURCE_COUNTS = (109, 959, 409, 545, 4)


def _sources(corpus: CorpusFixture) -> list[SourceSpec]:
    return [
        SourceSpec(corpus.wa_landlord_path, SourceKind.WHATSAPP),
        SourceSpec(corpus.wa_family_path, SourceKind.WHATSAPP),
        SourceSpec(corpus.mbox_path, SourceKind.EMAIL_MBOX),
        SourceSpec(corpus.csv_path, SourceKind.GENERIC_CSV),
        SourceSpec(corpus.photos_dir, SourceKind.PHOTO_EXIF),
    ]


def _issue(corpus: CorpusFixture) -> Issue:
    return Issue(
        description=corpus.issue_description,
        name="e2e",
        seed_event_ids=corpus.seed_ids,
    )


def _noisy_backend(corpus: CorpusFixture) -> ScriptedBackend:
    return ScriptedBackend(
        oracle=NoisyOracle(
            relevant_ids=corpus.relevant_ids,
            false_positive_rate=0.02,
            false_negative_rate=0.08,
            hard_negative_ids=corpus.hard_negative_ids,
            hard_positive_ids=corpus.short_relevant_ids,
            seed=7,
        ),
        name="noisy-oracle-e2e",
    )


def _run(
    corpus: CorpusFixture, out_dir: Path, backend: ScriptedBackend
) -> CaseResult:
    return run_case(
        _sources(corpus),
        _issue(corpus),
        out_dir=out_dir,
        judge_backend=backend,
        label_provider=lambda w: w.focus.id in corpus.relevant_ids,
        default_tz=corpus.default_tz,
        self_name=corpus.self_name,
        self_addrs=frozenset({corpus.self_email}),
        generated_at=GENERATED_AT,
    )


@pytest.fixture(scope="module")
def noisy_run(
    corpus: CorpusFixture, tmp_path_factory: pytest.TempPathFactory
) -> CaseResult:
    return _run(
        corpus, tmp_path_factory.mktemp("e2e-noisy"), _noisy_backend(corpus)
    )


@pytest.fixture(scope="module")
def oracle_run(
    corpus: CorpusFixture, tmp_path_factory: pytest.TempPathFactory
) -> CaseResult:
    return _run(
        corpus,
        tmp_path_factory.mktemp("e2e-oracle"),
        ScriptedBackend.oracle(corpus.relevant_ids),
    )


# ---------------------------------------------------------------------------
# 1. Ingestion recovers the expected event count from every source
# ---------------------------------------------------------------------------


def test_ingestion_recovers_every_source(
    corpus: CorpusFixture, noisy_run: CaseResult
) -> None:
    inserted = tuple(i.inserted for i in noisy_run.ingests)
    assert inserted == EXPECTED_SOURCE_COUNTS
    assert sum(inserted) == corpus.total_events == 2026
    assert noisy_run.total_events == corpus.total_events
    # The whole run finished cleanly: judged everything it queued, verified
    # its own exhibit.
    assert noisy_run.judge_failures == ()
    assert noisy_run.ok
    # The store on disk agrees with the numbers the pipeline reported.
    with EventStore(noisy_run.store_path) as store:
        assert store.count() == corpus.total_events
        assert store.verify_integrity().ok


# ---------------------------------------------------------------------------
# 2. Retrieval + promotion surface the seeded relevant messages,
#    including the short context-dependent ones
# ---------------------------------------------------------------------------


def test_retrieval_and_promotion_surface_relevant(
    corpus: CorpusFixture, noisy_run: CaseResult
) -> None:
    candidate_ids = {c.event_id for c in noisy_run.candidates}
    assert len(noisy_run.candidates) == 400

    # Retrieval alone must reach into every one of the nine seeded
    # incidents...
    for record in corpus.incidents:
        hits = candidate_ids & set(record["event_ids"])
        assert hits, f"retrieval reached no event of incident {record['key']}"

    # ...and recover at least 75% of the non-short relevant messages (the
    # offline hashing embedder is lexical-only; SPEC M3 sets this floor).
    non_short = corpus.relevant_ids - corpus.short_relevant_ids
    recall = len(candidate_ids & non_short) / len(non_short)
    assert recall >= 0.75, f"non-short candidate recall {recall:.3f} < 0.75"

    # The short messages ("again?", "it's back.", ...) are NOT required to
    # be retrieval candidates -- an 8-word message has nothing for BM25 or a
    # lexical embedder to grip. The design recovers them by neighbour
    # promotion: they sit next to strong hits, so the judge pass must have
    # reached every one of them.
    judged_ids = {j.event_id for j in noisy_run.judgments}
    missing = corpus.short_relevant_ids - judged_ids
    assert not missing, f"short context-dependent messages never judged: {missing}"

    # In fact the whole ground truth got judged in this run.
    assert corpus.relevant_ids <= judged_ids


# ---------------------------------------------------------------------------
# 3. Calibration produces a sane curve against the imperfect judge
# ---------------------------------------------------------------------------


def test_calibration_curve_is_sane_against_imperfect_judge(
    corpus: CorpusFixture, noisy_run: CaseResult
) -> None:
    assert noisy_run.calibration is not None
    result = noisy_run.calibration.result
    assert noisy_run.threshold_source == "calibrated"

    # 40 hand labels (here: from ground truth) over a stratified sample.
    assert result.sample_size == 40
    assert len(noisy_run.labels) == 40
    assert 0 < result.positives_in_sample < 40

    # Curve shape: thresholds strictly increasing; weighted recall
    # monotonically non-increasing (raising the bar can only deselect);
    # precision at the top of the range at least what it is at the bottom.
    thresholds = result.thresholds
    assert all(b > a for a, b in zip(thresholds, thresholds[1:]))
    recall = result.recall
    assert all(b <= a + 1e-12 for a, b in zip(recall, recall[1:]))
    assert result.precision[-1] >= result.precision[0]

    # The chosen operating point comes from the recall-first policy and
    # meets the floor on the labeled sample.
    assert result.chosen_threshold in thresholds
    assert result.chosen_threshold == pytest.approx(0.64)
    assert result.recall_at_chosen >= 0.90
    assert "recall" in result.policy.lower()

    # Intervals contain their own point estimates.
    assert (
        result.recall_ci.low
        <= result.recall_at_chosen
        <= result.recall_ci.high
    )
    assert (
        result.precision_ci.low
        <= result.precision_at_chosen
        <= result.precision_ci.high
    )

    # THE honesty check: the tool never sees the full ground truth, only 40
    # labels -- yet the intervals it reports must bracket the TRUE population
    # performance of the selection. (Deterministic here; with this seed the
    # true recall is 38/43 = 0.884 and true precision 38/48 = 0.792.)
    selected = set(noisy_run.selected_event_ids)
    true_recall = len(selected & corpus.relevant_ids) / len(corpus.relevant_ids)
    true_precision = len(selected & corpus.relevant_ids) / len(selected)
    assert result.recall_ci.low <= true_recall <= result.recall_ci.high
    assert (
        result.precision_ci.low <= true_precision <= result.precision_ci.high
    )


def test_missed_estimate_brackets_the_truth(
    corpus: CorpusFixture, noisy_run: CaseResult
) -> None:
    """The headline number -- "estimated messages missed at this threshold"
    -- must bracket the real count of relevant messages the noisy judge
    scored below the bar."""
    assert noisy_run.calibration is not None
    missed = noisy_run.calibration.missed

    judged_ids = {j.event_id for j in noisy_run.judgments}
    selected = set(noisy_run.selected_event_ids)
    truly_missed = len(
        (corpus.relevant_ids & judged_ids) - selected
    )  # == 5 with this seed
    assert truly_missed == 5
    assert missed.missed_low <= truly_missed <= missed.missed_high
    assert missed.estimated_missed >= 0.0
    assert missed.recall_ci.low <= missed.recall <= missed.recall_ci.high


# ---------------------------------------------------------------------------
# 4. Incident clustering recovers the seeded incidents
# ---------------------------------------------------------------------------


def test_oracle_run_recovers_the_nine_seeded_incidents_exactly(
    corpus: CorpusFixture, oracle_run: CaseResult
) -> None:
    """With a perfect judge, the pipeline must reproduce the ground truth
    end to end: any deviation is a plumbing bug, not model noise."""
    assert set(oracle_run.selected_event_ids) == corpus.relevant_ids
    assert oracle_run.incidents_count == 9
    got = sorted(sorted(inc.event_ids) for inc in oracle_run.exhibit.incidents)
    want = sorted(sorted(rec["event_ids"]) for rec in corpus.incidents)
    assert got == want
    assert len(oracle_run.exhibit.entries) == 43
    assert oracle_run.verification.ok


def test_noisy_run_incident_clustering(
    corpus: CorpusFixture, noisy_run: CaseResult
) -> None:
    """Against the imperfect judge the selection is 48 events (38 true
    positives, 10 false positives), and 72-hour segmentation yields 19
    incidents, not 9. That is the honest number and it is asserted as
    such: the ~10 extra clusters are the judge's false positives landing at
    other points in time (each one reviewable, hash-verified, and priced
    into the reported precision of 0.86 [CI 0.59-0.96]) -- NOT the
    clustering algorithm underperforming, as the oracle test above proves.
    What clustering owes the user is that every seeded occasion survives as
    at least one incident, which is asserted below."""
    assert len(noisy_run.selected_event_ids) == 48
    assert noisy_run.incidents_count == 19
    assert len(noisy_run.exhibit.entries) == 48

    selected = set(noisy_run.selected_event_ids)
    for record in corpus.incidents:
        assert selected & set(record["event_ids"]), (
            f"seeded incident {record['key']} lost from the selection"
        )
    # All four short context-dependent messages survive to the exhibit.
    assert corpus.short_relevant_ids <= selected


# ---------------------------------------------------------------------------
# 5. The product thesis as a test: every quoted character is the store's
# ---------------------------------------------------------------------------


def test_exhibit_bodies_are_byte_identical_to_store(
    noisy_run: CaseResult,
) -> None:
    entries = noisy_run.exhibit.entries
    assert [e.number for e in entries] == list(range(1, len(entries) + 1))
    with EventStore(noisy_run.store_path) as store:
        for entry in entries:
            event = store.get_event(entry.event_id)
            assert event is not None
            # Byte-for-byte, not merely equal-after-normalization.
            assert entry.body.encode("utf-8") == event.body.encode("utf-8")
            assert entry.content_hash == event.content_hash
            assert event.verify_content_hash()
    # The sidecar carries the same bytes (it is what verification reads).
    sidecar = json.loads(Path(noisy_run.manifest_path).read_text("utf-8"))
    by_id = {e["event_id"]: e for e in sidecar["entries"]}
    for entry in entries:
        assert by_id[entry.event_id]["body"] == entry.body


def test_verification_passed_and_checked_every_entry(
    noisy_run: CaseResult,
) -> None:
    report = noisy_run.verification
    assert report.ok
    assert report.entries_checked == len(noisy_run.exhibit.entries) == 48
    assert report.pdf_present and report.pdf_sha256_matches
    assert report.manifest_statement_ok
    assert report.failures == ()


# ---------------------------------------------------------------------------
# 6. verify_exhibit catches a single-character tamper
# ---------------------------------------------------------------------------


def test_verify_catches_single_character_store_tamper(
    noisy_run: CaseResult, tmp_path: Path
) -> None:
    """Change exactly ONE character of one quoted message in a copy of the
    store; verification against that copy must fail and must name the
    entry."""
    tampered_db = tmp_path / "tampered.db"
    shutil.copy(noisy_run.store_path, tampered_db)

    target = next(e for e in noisy_run.exhibit.entries if len(e.body) > 3)
    original = target.body
    flipped = ("!" if original[-1] != "!" else "?")
    tampered_body = original[:-1] + flipped
    assert tampered_body != original and len(tampered_body) == len(original)

    conn = sqlite3.connect(tampered_db)
    with conn:
        changed = conn.execute(
            "UPDATE events SET body = ? WHERE id = ?",
            (tampered_body, target.event_id),
        ).rowcount
    conn.close()
    assert changed == 1

    with EventStore(tampered_db) as store:
        report = verify_exhibit(Path(noisy_run.manifest_path), store)
    assert not report.ok
    failed_ids = {f.event_id for f in report.failures}
    assert target.event_id in failed_ids


def test_verify_catches_manifest_tamper_and_pdf_swap(
    noisy_run: CaseResult, tmp_path: Path
) -> None:
    pdf_copy = tmp_path / "exhibit.pdf"
    manifest_copy = tmp_path / "exhibit.pdf.manifest.json"
    shutil.copy(noisy_run.pdf_path, pdf_copy)
    shutil.copy(noisy_run.manifest_path, manifest_copy)

    # One character of one quoted body edited in the sidecar by hand.
    data = json.loads(manifest_copy.read_text("utf-8"))
    entry = next(e for e in data["entries"] if len(e["body"]) > 3)
    entry["body"] = entry["body"][:-1] + (
        "!" if entry["body"][-1] != "!" else "?"
    )
    manifest_copy.write_text(json.dumps(data), encoding="utf-8")

    with EventStore(noisy_run.store_path) as store:
        report = verify_exhibit(manifest_copy, store)
        assert not report.ok
        assert any(f.event_id == entry["event_id"] for f in report.failures)

        # And a swapped PDF: same manifest, different document bytes.
        shutil.copy(noisy_run.manifest_path, manifest_copy)
        pdf_copy.write_bytes(b"%PDF-1.4 not the rendered exhibit")
        report2 = verify_exhibit(manifest_copy, store)
    assert not report2.ok
    assert report2.pdf_present and not report2.pdf_sha256_matches


# ---------------------------------------------------------------------------
# 7. The coverage report finds the seeded four-month gap
# ---------------------------------------------------------------------------


def test_coverage_report_finds_the_seeded_gap(
    corpus: CorpusFixture, noisy_run: CaseResult
) -> None:
    coverage = noisy_run.coverage
    assert coverage.total_events == corpus.total_events

    long_gaps = [g for g in coverage.gaps if g.days > 60]
    assert len(long_gaps) == 1
    gap = long_gaps[0]
    truth_start, truth_end = corpus.gap  # 2023-11-12 .. 2024-03-18
    # The reported gap runs from the last event before the hole to the
    # first event after it, so it brackets the seeded empty range.
    assert abs((gap.start.date() - truth_start).days) <= 2
    assert abs((gap.end.date() - truth_end).days) <= 2
    assert gap.days > 120

    # The report says, in words, that the tool cannot know what happened
    # in the hole -- and the computed gap sentence is present.
    joined = " ".join(coverage.unknowns)
    assert "cannot know" in joined
    assert str(gap.start.date().year) in joined

    # The pipeline wrote it to disk for the lawyer.
    on_disk = json.loads(Path(noisy_run.coverage_path).read_text("utf-8"))
    assert on_disk["total_events"] == corpus.total_events
    assert len(on_disk["gaps"]) == len(coverage.gaps)


# ---------------------------------------------------------------------------
# 8. Nothing anywhere claims completeness
# ---------------------------------------------------------------------------

FORBIDDEN_COMPLETENESS_PHRASES = (
    "all relevant messages",
    "every relevant message",
    "all the relevant messages",
    "all of the relevant messages",
    "complete record",
    "comprehensive",
    "exhaustive",
    "nothing was missed",
    "no messages were missed",
    "guarantees",
    "guaranteed",
)


def _collapse(text: str) -> str:
    """Whitespace-collapse: renderers wrap long lines for presentation, so
    phrase checks run over a single-spaced view. The byte-exact form of the
    statement is separately asserted against the manifest, where it is the
    record."""
    return re.sub(r"\s+", " ", text)


def test_nothing_claims_completeness(noisy_run: CaseResult) -> None:
    sidecar_text = Path(noisy_run.manifest_path).read_text("utf-8")
    text_render = render_text(noisy_run.exhibit)
    coverage_text = Path(noisy_run.coverage_path).read_text("utf-8")
    assert noisy_run.calibration is not None
    policy = noisy_run.calibration.result.policy

    # The required statement is present where it must be: byte-exact in the
    # manifest (the record) and its sidecar, word-exact in the wrapped
    # text render.
    assert (
        noisy_run.exhibit.manifest.non_completeness_statement
        == NON_COMPLETENESS_STATEMENT
    )
    assert json.dumps(NON_COMPLETENESS_STATEMENT)[1:-1] in sidecar_text
    assert NON_COMPLETENESS_STATEMENT in _collapse(text_render)

    # And no output contains completeness language OUTSIDE that statement
    # (the statement itself contains "all of the relevant messages" inside
    # its explicit negation, so it is removed before scanning).
    for haystack in (sidecar_text, text_render, coverage_text, policy):
        scrubbed = (
            _collapse(haystack)
            .replace(json.dumps(NON_COMPLETENESS_STATEMENT)[1:-1], "")
            .replace(NON_COMPLETENESS_STATEMENT, "")
            .lower()
        )
        for phrase in FORBIDDEN_COMPLETENESS_PHRASES:
            assert phrase not in scrubbed, (
                f"completeness-flavored phrase {phrase!r} found in output"
            )


# ---------------------------------------------------------------------------
# 9. Determinism: the same case run twice is the same exhibit, byte for byte
# ---------------------------------------------------------------------------


def test_pipeline_is_deterministic(
    corpus: CorpusFixture, noisy_run: CaseResult, tmp_path: Path
) -> None:
    again = _run(corpus, tmp_path, _noisy_backend(corpus))
    assert to_jsonable(again.exhibit) == to_jsonable(noisy_run.exhibit)
    first_pdf = hashlib.sha256(Path(noisy_run.pdf_path).read_bytes())
    second_pdf = hashlib.sha256(Path(again.pdf_path).read_bytes())
    assert first_pdf.hexdigest() == second_pdf.hexdigest()


# ---------------------------------------------------------------------------
# 10. The uncalibrated path: user-pinned threshold, disclosed as such
# ---------------------------------------------------------------------------


def test_uncalibrated_run_with_user_threshold(
    corpus: CorpusFixture, tmp_path: Path
) -> None:
    """No label_provider: the pipeline runs without calibration, uses the
    caller's own threshold, and the exhibit discloses that no measured
    recall stands behind it."""
    result = run_case(
        _sources(corpus),
        _issue(corpus),
        out_dir=tmp_path,
        judge_backend=ScriptedBackend.oracle(corpus.relevant_ids),
        label_provider=None,
        threshold_override=0.5,
        default_tz=corpus.default_tz,
        self_name=corpus.self_name,
        self_addrs=frozenset({corpus.self_email}),
        generated_at=GENERATED_AT,
    )
    assert result.threshold_source == "override"
    assert result.threshold == 0.5
    assert result.calibration is None and result.sample is None
    manifest = result.exhibit.manifest
    assert manifest.calibration_sample_size is None
    assert manifest.recall_at_threshold is None
    assert "not calibrated" in render_text(result.exhibit).lower()
    # Rule 2 does not relax when calibration is skipped.
    assert manifest.non_completeness_statement == NON_COMPLETENESS_STATEMENT
    assert result.verification.ok


if __name__ == "__main__":  # pragma: no cover
    # Allow running this file directly for a quick smoke check.
    corpus = load_corpus()
    out = Path("/tmp") / "exhibit-a-e2e-smoke"
    shutil.rmtree(out, ignore_errors=True)
    run = _run(corpus, out, _noisy_backend(corpus))
    print(f"entries={len(run.exhibit.entries)} verify_ok={run.verification.ok}")
