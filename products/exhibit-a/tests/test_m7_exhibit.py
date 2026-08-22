"""Tests for M7 -- exhibit assembly, rendering and verification.

The bar these tests hold is rule 1: the model selects, the code copies. So
they do not check that the exhibit "looks right"; they check that every
quoted character equals the store's bytes, that the numbering is stable,
that a single altered character anywhere in the chain is caught, and that no
model-authored string can reach any output.

The store fixture ingests the whole shipped corpus once, the same way
tests/test_m6_incidents.py does, so the acceptance bar depends on the real
archive rather than on hand-built fixtures.
"""
from __future__ import annotations

import json
import re
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

import pytest

from exhibit_a.connectors import (
    iter_generic_csv,
    iter_mbox,
    iter_photos,
    iter_whatsapp,
)
from exhibit_a.exhibit import (
    ExhibitIntegrityError,
    assemble_exhibit,
    describe_missed_estimate,
    estimate_missed_messages,
    render_json,
    render_pdf,
    render_text,
    sidecar_path,
    verify_exhibit,
)
from exhibit_a.exhibit.layout import renderable, wrap_columns, wrap_words_columns
from exhibit_a.incidents import build_coverage, segment_incidents
from exhibit_a.provenance import VerbatimViolation
from exhibit_a.store import EventStore
from exhibit_a.types import (
    MODEL_PROPOSED_MARKER,
    NON_COMPLETENESS_STATEMENT,
    TOOL_VERSION,
    CalibrationResult,
    ConfidenceInterval,
    CoverageReport,
    DecidedBy,
    Event,
    Exhibit,
    Incident,
    Issue,
    RelevanceJudgment,
)

from tests.corpus_fixture import CorpusFixture

GENERATED_AT = datetime(2026, 1, 1, 12, 0, 0, tzinfo=timezone.utc)
THRESHOLD = 0.55
JUDGE_BACKEND = "deterministic-keyword-v1"
EMBEDDING_BACKEND = "hashing-ngram-v1-d512"
TITLE = "Exhibit A - Black mold at Unit 4B"
RATIONALE_SENTINEL = "RATIONALE_SENTINEL_9Q4"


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
def incidents(store: EventStore, corpus: CorpusFixture) -> list[Incident]:
    """The nine ground-truth incidents, labeled as a model would label them.

    The labels are supplied here rather than fetched from a backend so that
    the label text is a known string these tests can hunt for in the output.
    """
    events = store.get_events(sorted(corpus.relevant_ids))
    assert len(events) == 43
    segmented = segment_incidents(events)
    assert len(segmented) == 9
    return [
        Incident(
            id=inc.id,
            ordinal=inc.ordinal,
            start=inc.start,
            end=inc.end,
            event_ids=inc.event_ids,
            participants=inc.participants,
            model_proposed_label=f"Proposed heading {inc.ordinal}",
        )
        for inc in segmented
    ]


@pytest.fixture(scope="module")
def coverage(store: EventStore) -> CoverageReport:
    return build_coverage(store, generated_at=GENERATED_AT)


@pytest.fixture(scope="module")
def calibration() -> CalibrationResult:
    return CalibrationResult(
        thresholds=(0.0, 0.25, 0.55, 0.8, 1.0),
        precision=(0.05, 0.4, 0.78, 0.95, 1.0),
        recall=(1.0, 0.98, 0.91, 0.4, 0.02),
        f1=(0.1, 0.57, 0.84, 0.56, 0.04),
        chosen_threshold=THRESHOLD,
        sample_size=40,
        positives_in_sample=12,
        precision_at_chosen=0.78,
        recall_at_chosen=0.91,
        precision_ci=ConfidenceInterval(0.60, 0.90),
        recall_ci=ConfidenceInterval(0.74, 0.97),
        policy="Highest threshold whose weighted recall is at least 0.90.",
    )


@pytest.fixture(scope="module")
def issue(corpus: CorpusFixture) -> Issue:
    return Issue(description=corpus.issue_description, name="mold")


@pytest.fixture(scope="module")
def exhibit(
    store: EventStore,
    issue: Issue,
    incidents: list[Incident],
    calibration: CalibrationResult,
    coverage: CoverageReport,
) -> Exhibit:
    return assemble_exhibit(
        store,
        issue,
        incidents,
        threshold=THRESHOLD,
        judge_backend=JUDGE_BACKEND,
        embedding_backend=EMBEDDING_BACKEND,
        calibration=calibration,
        coverage=coverage,
        title=TITLE,
        generated_at=GENERATED_AT,
        candidates_considered=300,
        events_judged=312,
    )


@pytest.fixture(scope="module")
def rendered(exhibit: Exhibit, tmp_path_factory: pytest.TempPathFactory) -> Path:
    """Render once per module: the PDF is deterministic, so re-rendering it
    for every test would only be slower."""
    out = tmp_path_factory.mktemp("exhibit") / "exhibit.pdf"
    return render_pdf(exhibit, out)


@pytest.fixture()
def scratch_store(store: EventStore, tmp_path: Path) -> EventStore:
    """A private on-disk copy of the corpus store, safe to vandalize.

    Tamper tests must not mutate the module-scoped store other tests share,
    and they need raw SQL access to a file, which ``:memory:`` will not give
    a second connection.
    """
    path = tmp_path / "tamper.db"
    copy = EventStore(path)
    copy.insert_events(store.all_events())
    return copy


def _prose(text: str) -> str:
    """Collapse wrapping so a whole sentence can be searched for.

    Word wrapping replaces one space with a newline plus indentation, so
    normalizing every whitespace run on both sides reconstructs the sentence
    exactly -- without this test having to know the wrap width.
    """
    return re.sub(r"\s+", " ", text)


def _pdf_page_count(pdf_bytes: bytes) -> int:
    """Count page objects without a PDF library.

    ``/Type /Pages`` (the page tree node) also contains the literal
    ``/Type /Page``, so it has to be subtracted out.
    """
    return pdf_bytes.count(b"/Type /Page") - pdf_bytes.count(b"/Type /Pages")


# ---------------------------------------------------------------------------
# 1. assembly copies verbatim and numbers stably
# ---------------------------------------------------------------------------


def test_assemble_verbatim_and_numbering(
    exhibit: Exhibit, store: EventStore, corpus: CorpusFixture
) -> None:
    assert len(exhibit.entries) == 43
    assert [e.number for e in exhibit.entries] == list(range(1, 44))
    assert [inc.ordinal for inc in exhibit.incidents] == list(range(1, 10))

    for entry in exhibit.entries:
        stored = store.get_event(entry.event_id)
        assert stored is not None
        # The whole product in one assertion: byte equality with the store.
        assert entry.body == stored.body
        assert entry.content_hash == stored.content_hash
        assert stored.verify_content_hash()
        assert entry.timestamp == stored.timestamp
        assert entry.sender == stored.sender
        assert entry.thread_id == stored.thread_id

    # Entry order: incident ordinal first, then chronological inside it.
    ordinals = [e.incident_ordinal for e in exhibit.entries]
    assert ordinals == sorted(ordinals)
    for incident in exhibit.incidents:
        members = [
            e for e in exhibit.entries if e.incident_ordinal == incident.ordinal
        ]
        assert [e.timestamp for e in members] == sorted(
            e.timestamp for e in members
        )
        assert {e.event_id for e in members} == set(incident.event_ids)

    # The awkward bodies specifically: an attachment placeholder that starts
    # with an invisible mark, and a multi-line email.
    by_id = {e.event_id: e for e in exhibit.entries}
    attachment = by_id["ev_2b65039f0ad95815"]
    assert attachment.body == "‎<attached: 00000041-PHOTO-2024-04-08-09-13-27.jpg>"
    assert attachment.body.startswith("‎")
    email = by_id["ev_46fc8f6cbdf140c3"]
    assert "\n" in email.body
    assert email.body == store.get_event(email.event_id).body

    # Every relevant ground-truth event is quoted exactly once.
    assert {e.event_id for e in exhibit.entries} == set(corpus.relevant_ids)


def test_assemble_refuses_a_tampered_store(
    scratch_store: EventStore,
    issue: Issue,
    incidents: list[Incident],
    coverage: CoverageReport,
) -> None:
    """Rendering must stop, not repair, when a row has drifted."""
    victim = incidents[0].event_ids[0]
    scratch_store._conn.execute(  # noqa: SLF001 - deliberate raw tamper
        "UPDATE events SET body = body || 'x' WHERE id = ?", (victim,)
    )
    scratch_store._conn.commit()  # noqa: SLF001
    fresh_coverage = build_coverage(scratch_store, generated_at=GENERATED_AT)
    with pytest.raises(ExhibitIntegrityError) as excinfo:
        assemble_exhibit(
            scratch_store,
            issue,
            incidents,
            threshold=THRESHOLD,
            judge_backend=JUDGE_BACKEND,
            embedding_backend=EMBEDDING_BACKEND,
            calibration=None,
            coverage=fresh_coverage,
            title=TITLE,
            generated_at=GENERATED_AT,
        )
    assert victim in str(excinfo.value)
    # ExhibitIntegrityError is a VerbatimViolation: one boundary, two names.
    assert isinstance(excinfo.value, VerbatimViolation)
    assert coverage.total_events == 2026


def test_assemble_rejects_inconsistent_inputs(
    store: EventStore,
    issue: Issue,
    incidents: list[Incident],
    coverage: CoverageReport,
) -> None:
    def build(**overrides: object) -> Exhibit:
        kwargs: dict[str, object] = dict(
            threshold=THRESHOLD,
            judge_backend=JUDGE_BACKEND,
            embedding_backend=EMBEDDING_BACKEND,
            calibration=None,
            coverage=coverage,
            title=TITLE,
            generated_at=GENERATED_AT,
        )
        kwargs.update(overrides)
        # type: ignore[arg-type] -- kwargs is a heterogeneous override bag.
        return assemble_exhibit(  # type: ignore[arg-type]
            store, issue, incidents, **kwargs
        )

    with pytest.raises(ValueError, match="threshold"):
        build(threshold=1.5)

    # An event cannot be quoted under two headings.
    duplicated = list(incidents)
    duplicated.append(
        Incident(
            id="inc_10",
            ordinal=10,
            start=incidents[0].start,
            end=incidents[0].end,
            event_ids=incidents[0].event_ids,
            participants=incidents[0].participants,
        )
    )
    with pytest.raises(ValueError, match="appears in incident ordinal"):
        assemble_exhibit(
            store,
            issue,
            duplicated,
            threshold=THRESHOLD,
            judge_backend=JUDGE_BACKEND,
            embedding_backend=EMBEDDING_BACKEND,
            calibration=None,
            coverage=coverage,
            title=TITLE,
            generated_at=GENERATED_AT,
        )

    # A coverage report for a different archive must not be cited.
    other = CoverageReport(
        generated_at=GENERATED_AT,
        sources=coverage.sources,
        gaps=coverage.gaps,
        min_gap_days=coverage.min_gap_days,
        total_events=17,
        unknowns=coverage.unknowns,
    )
    with pytest.raises(ValueError, match="coverage report describes"):
        build(coverage=other)


def test_manifest_carries_the_numbers_and_the_statement(
    exhibit: Exhibit, corpus: CorpusFixture
) -> None:
    manifest = exhibit.manifest
    assert manifest.non_completeness_statement == NON_COMPLETENESS_STATEMENT
    assert manifest.threshold == THRESHOLD
    assert manifest.tool_version == TOOL_VERSION
    assert manifest.generated_at == GENERATED_AT
    assert manifest.issue_description == corpus.issue_description
    assert manifest.total_events_in_store == corpus.total_events == 2026
    assert manifest.candidates_considered == 300
    assert manifest.events_judged == 312
    assert manifest.events_selected == 43
    assert manifest.calibration_sample_size == 40
    assert manifest.recall_at_threshold == pytest.approx(0.91)
    assert manifest.recall_ci == ConfidenceInterval(0.74, 0.97)
    assert manifest.coverage_gap_count == 1
    assert manifest.judge_backend == JUDGE_BACKEND
    assert manifest.embedding_backend == EMBEDDING_BACKEND


def test_missed_estimate_arithmetic(exhibit: Exhibit) -> None:
    """The estimate on the cover must be the arithmetic it claims to be."""
    estimate = estimate_missed_messages(exhibit.manifest)
    assert estimate.available
    true_positives = 43 * 0.78
    assert estimate.estimated_selected_relevant == pytest.approx(true_positives)
    assert estimate.point == pytest.approx(true_positives * 0.09 / 0.91)
    # Higher recall implies fewer missed messages: the interval inverts.
    assert estimate.low == pytest.approx(true_positives * 0.03 / 0.97)
    assert estimate.high == pytest.approx(true_positives * 0.26 / 0.74)
    assert estimate.low < estimate.point < estimate.high
    assert "sample" in estimate.basis
    described = describe_missed_estimate(estimate)
    assert described.startswith("about ")
    assert "plausible range" in described


def test_missed_estimate_declines_to_guess_without_calibration(
    exhibit: Exhibit,
) -> None:
    import dataclasses

    uncalibrated = dataclasses.replace(
        exhibit.manifest,
        calibration_sample_size=None,
        recall_at_threshold=None,
        recall_ci=None,
        precision_at_threshold=None,
        precision_ci=None,
    )
    estimate = estimate_missed_messages(uncalibrated)
    assert not estimate.available
    assert estimate.point is None
    assert describe_missed_estimate(estimate) == "not estimated"
    assert "not known" in estimate.basis

    # Zero measured recall is unknown, not zero missed messages.
    zero_recall = dataclasses.replace(
        exhibit.manifest,
        recall_at_threshold=0.0,
        recall_ci=ConfidenceInterval(0.0, 0.0),
    )
    assert estimate_missed_messages(zero_recall).point is None
    assert "cannot be estimated" in estimate_missed_messages(zero_recall).basis


# ---------------------------------------------------------------------------
# 2. the PDF renders and carries its sidecar
# ---------------------------------------------------------------------------


def test_pdf_renders_and_carries_manifest(
    rendered: Path, exhibit: Exhibit
) -> None:
    assert rendered.is_file()
    pdf_bytes = rendered.read_bytes()
    assert pdf_bytes.startswith(b"%PDF-")

    sidecar = sidecar_path(rendered)
    assert sidecar.is_file()
    data = json.loads(sidecar.read_text(encoding="utf-8"))

    pages = _pdf_page_count(pdf_bytes)
    assert pages >= 10
    assert data["page_count"] == pages

    # Page numbering is complete: every page says "Page N of <total>".
    for page in range(1, pages + 1):
        assert f"(Page {page} of {pages})".encode() in pdf_bytes
    assert f"Generated by Exhibit A {TOOL_VERSION}".encode() in pdf_bytes

    assert data["pdf_sha256"] == __import__("hashlib").sha256(
        pdf_bytes
    ).hexdigest()
    assert data["pdf_filename"] == "exhibit.pdf"
    assert len(data["entries"]) == 43

    # The sidecar carries stored bytes, not laid-out text.
    by_id = {e["event_id"]: e for e in data["entries"]}
    assert by_id["ev_1e22e77ba16f9267"]["body"] == "again?"
    assert (
        by_id["ev_2b65039f0ad95815"]["body"]
        == "‎<attached: 00000041-PHOTO-2024-04-08-09-13-27.jpg>"
    )
    assert "\n" in by_id["ev_46fc8f6cbdf140c3"]["body"]
    assert data["body_sha256"].keys() == by_id.keys()

    # Only the two invisible marks needed a font substitution.
    assert data["font_substitutions"] == {
        "ev_2b65039f0ad95815": 1,
        "ev_212532c78b1ca9e9": 1,
    }

    # The non-completeness statement is in the sidecar verbatim and drawn on
    # the page. Streams are written uncompressed precisely so this check can
    # be made against the bytes rather than against a reconstruction.
    assert (
        data["manifest"]["non_completeness_statement"]
        == NON_COMPLETENESS_STATEMENT
    )
    text = pdf_bytes.decode("latin-1")
    for fragment in (
        "It is NOT a statement that these are all",
        "of the relevant messages that exist",
        "the ingested data is complete",
    ):
        assert fragment in text, fragment

    # A model-proposed heading is never shown without its marker.
    assert MODEL_PROPOSED_MARKER in text
    # Nine labeled incidents, plus the reading note that explains the marker.
    assert text.count("Proposed heading") == 9
    assert text.count(MODEL_PROPOSED_MARKER) == 10
    for ordinal in range(1, 10):
        assert (
            f"Proposed heading {ordinal} {MODEL_PROPOSED_MARKER}" in text
        ), ordinal


def test_pdf_is_deterministic(exhibit: Exhibit, tmp_path: Path) -> None:
    """Same exhibit, same bytes -- otherwise the recorded pdf_sha256 is not a
    check on anything."""
    first = render_pdf(exhibit, tmp_path / "a" / "exhibit.pdf")
    second = render_pdf(exhibit, tmp_path / "b" / "exhibit.pdf")
    assert first.read_bytes() == second.read_bytes()
    left = json.loads(sidecar_path(first).read_text(encoding="utf-8"))
    right = json.loads(sidecar_path(second).read_text(encoding="utf-8"))
    assert left == right


def test_rendered_files_are_not_world_readable(rendered: Path) -> None:
    assert rendered.stat().st_mode & 0o077 == 0
    assert sidecar_path(rendered).stat().st_mode & 0o077 == 0


def test_text_and_json_exports_quote_verbatim(
    exhibit: Exhibit, store: EventStore
) -> None:
    text = render_text(exhibit)
    payload = json.loads(render_json(exhibit))

    assert exhibit.title in text
    assert _prose(NON_COMPLETENESS_STATEMENT) in _prose(text)
    assert MODEL_PROPOSED_MARKER in text
    assert "not calibrated" not in text.lower()

    bodies = {e["event_id"]: e["body"] for e in payload["entries"]}
    assert len(bodies) == 43
    for event_id, body in bodies.items():
        stored = store.get_event(event_id)
        assert stored is not None
        assert body == stored.body

    # Single-line bodies survive the text export intact and unwrapped.
    assert "| again?" in text

    # Wrapping in the text export loses nothing: rejoining the wrapped
    # segments of a body reproduces it exactly.
    for entry in exhibit.entries:
        segments = wrap_columns(entry.body)
        rebuilt: list[str] = []
        for line in segments:
            if line.continuation:
                rebuilt[-1] += line.text
            else:
                rebuilt.append(line.text)
        assert "\n".join(rebuilt) == entry.body.replace("\r\n", "\n")


def test_word_wrapping_never_loses_characters() -> None:
    """Prose wrapping may move a word; it may not drop or invent one."""
    samples = [
        "a short line",
        "word " * 60,
        "x" * 250,
        "trailing spaces   kept inside a line",
        "line one\nline two\n\nline four",
        "supercalifragilistic" * 12 + " tail",
    ]
    for sample in samples:
        wrapped = wrap_words_columns(sample, 40)
        assert all(len(line.text) <= 40 for line in wrapped)
        rebuilt: list[str] = []
        for line in wrapped:
            if line.continuation:
                rebuilt[-1] += (" " if rebuilt[-1] else "") + line.text
            else:
                rebuilt.append(line.text)
        # Only the single space consumed at each word break may differ, so
        # compare on non-space content plus the line structure.
        assert [r.replace(" ", "") for r in rebuilt] == [
            line.replace(" ", "") for line in sample.split("\n")
        ]


def test_renderable_escapes_only_what_it_must() -> None:
    assert renderable("plain ascii") == ("plain ascii", 0)
    assert renderable("a\nb") == ("a\nb", 0)
    # A line terminator is a line terminator, not a substitution.
    assert renderable("a\r\nb") == ("a\nb", 0)
    assert renderable("a\rb") == ("a\nb", 0)
    # An invisible mark the font cannot draw becomes visible and is counted.
    assert renderable("‎x") == ("<U+200E>x", 1)
    assert renderable("a\tb") == ("a<U+0009>b", 1)


# ---------------------------------------------------------------------------
# 3 & 4. verification passes clean and catches every tamper
# ---------------------------------------------------------------------------


def test_verify_clean_pass(rendered: Path, store: EventStore) -> None:
    report = verify_exhibit(sidecar_path(rendered), store)
    assert report.ok
    assert report.entries_checked == 43
    assert report.pdf_present
    assert report.pdf_sha256_matches
    assert report.manifest_statement_ok
    assert report.failures == ()
    assert report.summary().startswith("PASS")


def test_verify_catches_store_tamper(
    exhibit: Exhibit, scratch_store: EventStore, tmp_path: Path
) -> None:
    pdf = render_pdf(exhibit, tmp_path / "tamper" / "exhibit.pdf")
    manifest = sidecar_path(pdf)
    assert verify_exhibit(manifest, scratch_store).ok

    victim = exhibit.entries[7]
    original = victim.body

    # (a) one character added to one body in the store.
    scratch_store._conn.execute(  # noqa: SLF001
        "UPDATE events SET body = body || 'x' WHERE id = ?", (victim.event_id,)
    )
    scratch_store._conn.commit()  # noqa: SLF001
    report = verify_exhibit(manifest, scratch_store)
    assert not report.ok
    assert [f.event_id for f in report.failures] == [victim.event_id]
    assert [f.entry_number for f in report.failures] == [victim.number]
    assert "content hash mismatch" in report.failures[0].reason
    assert "internally inconsistent" in report.failures[0].reason
    assert "modified since it was ingested" in report.failures[0].reason
    assert report.entries_checked == 43

    # (b) restore -> clean again.
    scratch_store._conn.execute(  # noqa: SLF001
        "UPDATE events SET body = ? WHERE id = ?", (original, victim.event_id)
    )
    scratch_store._conn.commit()  # noqa: SLF001
    assert verify_exhibit(manifest, scratch_store).ok

    # (c) a tamperer who also updates the stored hash column is still caught:
    #     the row is self-consistent but is no longer the row that was quoted.
    from exhibit_a.types import compute_content_hash

    forged_body = original + " "
    forged_hash = compute_content_hash(
        victim.source_kind,
        victim.thread_id,
        victim.sender,
        victim.timestamp,
        forged_body,
    )
    scratch_store._conn.execute(  # noqa: SLF001
        "UPDATE events SET body = ?, content_hash = ? WHERE id = ?",
        (forged_body, forged_hash, victim.event_id),
    )
    scratch_store._conn.commit()  # noqa: SLF001
    report = verify_exhibit(manifest, scratch_store)
    assert not report.ok
    assert [f.event_id for f in report.failures] == [victim.event_id]
    assert "content hash mismatch" in report.failures[0].reason
    assert "this exhibit recorded" in report.failures[0].reason
    scratch_store._conn.execute(  # noqa: SLF001
        "UPDATE events SET body = ?, content_hash = ? WHERE id = ?",
        (original, victim.content_hash, victim.event_id),
    )
    scratch_store._conn.commit()  # noqa: SLF001
    assert verify_exhibit(manifest, scratch_store).ok


def test_verify_catches_manifest_tamper(
    exhibit: Exhibit, store: EventStore, tmp_path: Path
) -> None:
    pdf = render_pdf(exhibit, tmp_path / "manifest" / "exhibit.pdf")
    manifest = sidecar_path(pdf)
    pristine = manifest.read_text(encoding="utf-8")
    assert verify_exhibit(manifest, store).ok

    def rewrite(mutate) -> None:
        data = json.loads(pristine)
        mutate(data)
        manifest.write_text(
            json.dumps(data, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )

    # (a) one space added to one quoted body.
    victim = exhibit.entries[3]

    def add_space(data: dict) -> None:
        data["entries"][3]["body"] = data["entries"][3]["body"] + " "

    rewrite(add_space)
    report = verify_exhibit(manifest, store)
    assert not report.ok
    assert [f.event_id for f in report.failures] == [victim.event_id]
    assert "has been edited" in report.failures[0].reason

    # (b) a sender rewritten, body untouched.
    def rename_sender(data: dict) -> None:
        data["entries"][3]["sender"] = "Somebody Else"

    rewrite(rename_sender)
    report = verify_exhibit(manifest, store)
    assert not report.ok
    assert [f.event_id for f in report.failures] == [victim.event_id]
    assert "sender" in report.failures[0].reason

    # (c) an entry deleted, which breaks the numbering.
    def drop_entry(data: dict) -> None:
        del data["entries"][3]

    rewrite(drop_entry)
    report = verify_exhibit(manifest, store)
    assert not report.ok
    assert report.entries_checked == 42
    assert any("numbering is not contiguous" in f.reason for f in report.failures)

    # (d) the non-completeness statement softened.
    def soften(data: dict) -> None:
        data["manifest"]["non_completeness_statement"] = (
            "These are all the relevant messages."
        )

    rewrite(soften)
    report = verify_exhibit(manifest, store)
    assert not report.ok
    assert not report.manifest_statement_ok
    assert any("non-completeness statement" in f.reason for f in report.failures)

    # (e) the file mangled into invalid JSON.
    manifest.write_text(pristine[: len(pristine) // 2], encoding="utf-8")
    report = verify_exhibit(manifest, store)
    assert not report.ok
    assert report.entries_checked == 0
    assert "not valid JSON" in report.failures[0].reason

    # (f) restored -> clean.
    manifest.write_text(pristine, encoding="utf-8")
    assert verify_exhibit(manifest, store).ok


def test_verify_catches_swapped_and_missing_pdf(
    exhibit: Exhibit, store: EventStore, tmp_path: Path
) -> None:
    pdf = render_pdf(exhibit, tmp_path / "swap" / "exhibit.pdf")
    manifest = sidecar_path(pdf)
    assert verify_exhibit(manifest, store).pdf_sha256_matches

    pdf.write_bytes(b"%PDF-1.4 not the document that was rendered")
    report = verify_exhibit(manifest, store)
    assert not report.ok
    assert report.pdf_present
    assert not report.pdf_sha256_matches
    assert any("is not the one that was rendered" in f.reason for f in report.failures)
    # The entries themselves are still fine: the failure is the file.
    assert all(f.entry_number == 0 for f in report.failures)

    pdf.unlink()
    report = verify_exhibit(manifest, store)
    assert not report.ok
    assert not report.pdf_present
    assert any("rendered document is missing" in f.reason for f in report.failures)


def test_verify_accepts_a_json_export_with_no_pdf(
    exhibit: Exhibit, store: EventStore, tmp_path: Path
) -> None:
    """A JSON export that never claimed a PDF must not be failed for one.

    render_json produces the same entry records without a pdf_sha256, so
    verification of it checks the text and reports the PDF as not part of
    the record rather than as missing.
    """
    manifest = tmp_path / "export.manifest.json"
    manifest.write_text(render_json(exhibit), encoding="utf-8")
    report = verify_exhibit(manifest, store)
    assert report.ok
    assert report.entries_checked == 43
    assert not report.pdf_expected
    assert not report.pdf_present
    assert "not part of this record" in report.summary()

    # It still catches an edited quotation.
    data = json.loads(render_json(exhibit))
    data["entries"][0]["body"] = data["entries"][0]["body"].replace(
        "black mold", "black  mold"
    )
    manifest.write_text(
        json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    report = verify_exhibit(manifest, store)
    assert not report.ok
    assert [f.event_id for f in report.failures] == [exhibit.entries[0].event_id]


def test_verify_needs_a_sidecar(store: EventStore, tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError, match="verification needs the"):
        verify_exhibit(tmp_path / "nope.pdf.manifest.json", store)


def test_verify_catches_a_missing_store_row(
    exhibit: Exhibit, scratch_store: EventStore, tmp_path: Path
) -> None:
    pdf = render_pdf(exhibit, tmp_path / "deleted" / "exhibit.pdf")
    victim = exhibit.entries[11]
    scratch_store._conn.execute(  # noqa: SLF001
        "DELETE FROM events WHERE id = ?", (victim.event_id,)
    )
    scratch_store._conn.commit()  # noqa: SLF001
    report = verify_exhibit(sidecar_path(pdf), scratch_store)
    assert not report.ok
    assert [f.event_id for f in report.failures] == [victim.event_id]
    assert "no event with this id" in report.failures[0].reason


# ---------------------------------------------------------------------------
# 5. no model-authored text can reach any output
# ---------------------------------------------------------------------------


def test_no_rationale_can_reach_output(
    store: EventStore,
    issue: Issue,
    incidents: list[Incident],
    coverage: CoverageReport,
    calibration: CalibrationResult,
    tmp_path: Path,
) -> None:
    """Every judgment carries a sentinel rationale; none of it may appear."""
    judgments = [
        RelevanceJudgment(
            event_id=event_id,
            score=0.97,
            model_rationale=(
                f"{RATIONALE_SENTINEL} this message discusses the mold at "
                "Unit 4B and should therefore be selected"
            ),
            decided_by=DecidedBy.MODEL,
            backend_name=JUDGE_BACKEND,
        )
        for incident in incidents
        for event_id in incident.event_ids
    ]
    assert len(judgments) == 43
    store.save_judgments(judgments)

    exhibit = assemble_exhibit(
        store,
        issue,
        incidents,
        threshold=THRESHOLD,
        judge_backend=JUDGE_BACKEND,
        embedding_backend=EMBEDDING_BACKEND,
        calibration=calibration,
        coverage=coverage,
        title=TITLE,
        generated_at=GENERATED_AT,
    )
    pdf = render_pdf(exhibit, tmp_path / "sentinel" / "exhibit.pdf")
    sidecar_text = sidecar_path(pdf).read_text(encoding="utf-8")

    haystacks = {
        "pdf": pdf.read_bytes().decode("latin-1"),
        "sidecar": sidecar_text,
        "render_text": render_text(exhibit),
        "render_json": render_json(exhibit),
    }
    for name, haystack in haystacks.items():
        assert RATIONALE_SENTINEL not in haystack, name
        assert "should therefore be selected" not in haystack, name

    # ExhibitEntry has no field that could carry a rationale in the first
    # place; assert that structurally rather than only by string search.
    entry_fields = set(vars(exhibit.entries[0].__class__)["__slots__"])
    assert not entry_fields & {"model_rationale", "rationale", "score", "note"}

    # The judgments really were in the store, so this is a live check and
    # not a check that nothing was there to leak.
    assert len(store.load_judgments()) == 43
    assert RATIONALE_SENTINEL in store.load_judgments()[0].model_rationale


def test_proposed_labels_always_carry_their_marker(
    exhibit: Exhibit, rendered: Path
) -> None:
    text = render_text(exhibit)
    for incident in exhibit.incidents:
        assert incident.model_proposed_label
        pattern = re.escape(incident.model_proposed_label) + r"\s+" + re.escape(
            MODEL_PROPOSED_MARKER
        )
        assert re.search(pattern, text), incident.id
    pdf_text = rendered.read_bytes().decode("latin-1")
    assert pdf_text.count(MODEL_PROPOSED_MARKER) >= 9


# ---------------------------------------------------------------------------
# 6. an uncalibrated exhibit says so, and still refuses to claim completeness
# ---------------------------------------------------------------------------


def test_exhibit_without_calibration_says_so(
    store: EventStore,
    issue: Issue,
    incidents: list[Incident],
    coverage: CoverageReport,
    tmp_path: Path,
) -> None:
    exhibit = assemble_exhibit(
        store,
        issue,
        incidents,
        threshold=THRESHOLD,
        judge_backend=JUDGE_BACKEND,
        embedding_backend=EMBEDDING_BACKEND,
        calibration=None,
        coverage=coverage,
        title=TITLE,
        generated_at=GENERATED_AT,
    )
    manifest = exhibit.manifest
    assert manifest.calibration_sample_size is None
    assert manifest.recall_at_threshold is None
    assert manifest.recall_ci is None
    assert manifest.precision_at_threshold is None
    assert manifest.precision_ci is None
    # Never conditional on calibration.
    assert manifest.non_completeness_statement == NON_COMPLETENESS_STATEMENT

    text = render_text(exhibit)
    assert "NOT CALIBRATED" in text
    prose = _prose(text)
    assert "no recall and no precision have been measured" in prose
    assert _prose(NON_COMPLETENESS_STATEMENT) in prose

    payload = json.loads(render_json(exhibit))
    for field in (
        "calibration_sample_size",
        "recall_at_threshold",
        "recall_ci",
        "precision_at_threshold",
        "precision_ci",
    ):
        assert payload["manifest"][field] is None, field

    pdf = render_pdf(exhibit, tmp_path / "uncal" / "exhibit.pdf")
    pdf_text = pdf.read_bytes().decode("latin-1")
    assert "NOT CALIBRATED" in pdf_text
    assert "It is NOT a statement that these are all" in pdf_text

    report = verify_exhibit(sidecar_path(pdf), store)
    assert report.ok
    assert report.entries_checked == 43


def test_empty_selection_is_reported_without_implying_absence(
    store: EventStore, issue: Issue, coverage: CoverageReport, tmp_path: Path
) -> None:
    """Selecting nothing is a result about a threshold, not about the world."""
    exhibit = assemble_exhibit(
        store,
        issue,
        [],
        threshold=0.99,
        judge_backend=JUDGE_BACKEND,
        embedding_backend=EMBEDDING_BACKEND,
        calibration=None,
        coverage=coverage,
        title=TITLE,
        generated_at=GENERATED_AT,
    )
    assert exhibit.entries == ()
    assert exhibit.manifest.events_selected == 0
    text = render_text(exhibit)
    assert "NO ENTRIES" in text
    assert "not a finding that no relevant message" in _prose(text)
    pdf = render_pdf(exhibit, tmp_path / "empty" / "exhibit.pdf")
    assert pdf.read_bytes().startswith(b"%PDF-")
    report = verify_exhibit(sidecar_path(pdf), store)
    assert report.ok
    assert report.entries_checked == 0


def test_source_paths_are_not_published(exhibit: Exhibit, rendered: Path) -> None:
    """A filed exhibit should not disclose where the user keeps their archive.

    The full path stays in the sidecar, where a verifier needs it; the drawn
    pages and the text export name the file, not the machine.
    """
    absolute = exhibit.entries[0].source_file
    assert absolute.startswith("/")
    assert "landlord-dale/_chat.txt" in render_text(exhibit)
    assert absolute not in render_text(exhibit)
    assert absolute.encode("latin-1") not in rendered.read_bytes()
    data = json.loads(sidecar_path(rendered).read_text(encoding="utf-8"))
    assert data["entries"][0]["source_file"] == absolute


def test_sidecar_does_not_leak_the_output_directory(rendered: Path) -> None:
    data = json.loads(sidecar_path(rendered).read_text(encoding="utf-8"))
    assert data["pdf_filename"] == "exhibit.pdf"
    assert str(rendered.parent) not in sidecar_path(rendered).read_text(
        encoding="utf-8"
    )


def test_sqlite_is_the_only_thing_the_tamper_fixture_touched(
    scratch_store: EventStore,
) -> None:
    """Guard the guard: the tamper fixture really is a separate database."""
    assert isinstance(scratch_store._conn, sqlite3.Connection)  # noqa: SLF001
    assert scratch_store.count() == 2026
