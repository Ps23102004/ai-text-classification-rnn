"""Contract tests for exhibit_a.types."""
from __future__ import annotations

import dataclasses
from datetime import datetime, timezone

import pytest

from exhibit_a import types as t

TS = datetime(2024, 4, 8, 13, 12, 3, tzinfo=timezone.utc)


def make_event(body: str = "hello", sender: str = "A") -> t.Event:
    return t.Event.create(
        source_kind=t.SourceKind.WHATSAPP,
        source_file="chat/_chat.txt",
        source_row_ref="line=1",
        thread_id="whatsapp:test",
        sender=sender,
        sender_is_user=False,
        timestamp=TS,
        body=body,
    )


class TestEvent:
    def test_hash_roundtrip_and_id_derivation(self) -> None:
        ev = make_event()
        assert ev.verify_content_hash()
        assert ev.id == "ev_" + ev.content_hash[:16]
        assert len(ev.content_hash) == 64

    def test_tampered_body_fails_verification(self) -> None:
        ev = make_event()
        fields = {f.name: getattr(ev, f.name) for f in dataclasses.fields(ev)}
        fields["body"] = ev.body + "!"
        tampered = t.Event(**fields)
        assert not tampered.verify_content_hash()

    def test_body_is_immutable(self) -> None:
        ev = make_event()
        with pytest.raises(dataclasses.FrozenInstanceError):
            ev.body = "rewritten"  # type: ignore[misc]

    def test_naive_timestamp_rejected(self) -> None:
        with pytest.raises(ValueError, match="timezone-aware"):
            t.Event.create(
                source_kind=t.SourceKind.WHATSAPP, source_file="f",
                source_row_ref="r", thread_id="th", sender="A",
                sender_is_user=False, timestamp=datetime(2024, 4, 8),
                body="x")

    def test_hash_ignores_provenance_but_not_content(self) -> None:
        a = make_event()
        b = t.Event.create(
            source_kind=t.SourceKind.WHATSAPP,
            source_file="elsewhere/_chat.txt", source_row_ref="line=99",
            thread_id="whatsapp:test", sender="A", sender_is_user=False,
            timestamp=TS, body="hello")
        assert a.content_hash == b.content_hash  # re-ingest dedups
        assert make_event(body="hello ").content_hash != a.content_hash
        assert make_event(sender="B").content_hash != a.content_hash

    def test_hash_is_injection_proof(self) -> None:
        a = t.compute_content_hash(
            t.SourceKind.WHATSAPP, "th", "AB", TS, "cd")
        b = t.compute_content_hash(
            t.SourceKind.WHATSAPP, "th", "A", TS, "Bcd")
        assert a != b


class TestThreadWindow:
    def test_rejects_cross_thread_neighbours(self) -> None:
        focus = make_event()
        other = t.Event.create(
            source_kind=t.SourceKind.GENERIC_CSV, source_file="f",
            source_row_ref="r", thread_id="sms:other", sender="B",
            sender_is_user=False, timestamp=TS, body="hi")
        with pytest.raises(ValueError, match="thread_id"):
            t.ThreadWindow(focus=focus, before=(other,))

    def test_events_in_order(self) -> None:
        focus = make_event("b")
        w = t.ThreadWindow(focus=focus, before=(make_event("a"),),
                           after=(make_event("c"),))
        assert [e.body for e in w.events_in_order()] == ["a", "b", "c"]


class TestJudgmentAndLabels:
    def test_score_bounds(self) -> None:
        t.RelevanceJudgment(event_id="e", score=0.5, model_rationale="r",
                            decided_by=t.DecidedBy.MODEL)
        for bad in (-0.01, 1.01, float("nan")):
            with pytest.raises(ValueError):
                t.RelevanceJudgment(event_id="e", score=bad,
                                    model_rationale="r",
                                    decided_by=t.DecidedBy.MODEL)

    def test_calibration_result_validates_parallel_arrays(self) -> None:
        ci = t.ConfidenceInterval(0.8, 0.99)
        with pytest.raises(ValueError, match="parallel"):
            t.CalibrationResult(
                thresholds=(0.1, 0.5), precision=(1.0,), recall=(1.0, 0.9),
                f1=(1.0, 0.9), chosen_threshold=0.5, sample_size=40,
                positives_in_sample=12, precision_at_chosen=0.9,
                recall_at_chosen=0.95, precision_ci=ci, recall_ci=ci,
                policy="high recall default")

    def test_confidence_interval_bounds(self) -> None:
        with pytest.raises(ValueError):
            t.ConfidenceInterval(0.9, 0.2)
        with pytest.raises(ValueError):
            t.ConfidenceInterval(-0.1, 0.5)


def _manifest(**overrides: object) -> t.ExhibitManifest:
    base: dict = dict(
        tool_name=t.TOOL_NAME, tool_version=t.TOOL_VERSION,
        generated_at=TS, issue_description="mold", threshold=0.35,
        judge_backend="scripted", embedding_backend="hashing-ngram",
        total_events_in_store=2026, candidates_considered=300,
        events_judged=300, events_selected=43,
        calibration_sample_size=40, recall_at_threshold=0.95,
        recall_ci=t.ConfidenceInterval(0.77, 0.99),
        precision_at_threshold=0.9,
        precision_ci=t.ConfidenceInterval(0.75, 0.97),
        coverage_gap_count=1,
        non_completeness_statement=t.NON_COMPLETENESS_STATEMENT)
    base.update(overrides)
    return t.ExhibitManifest(**base)


class TestExhibit:
    def entry(self, number: int, incident: int = 1) -> t.ExhibitEntry:
        ev = make_event(body=f"body {number}")
        return t.ExhibitEntry(
            number=number, incident_ordinal=incident, event_id=ev.id,
            content_hash=ev.content_hash, source_kind=ev.source_kind,
            source_file=ev.source_file, source_row_ref=ev.source_row_ref,
            thread_id=ev.thread_id, sender=ev.sender,
            sender_is_user=ev.sender_is_user, timestamp=ev.timestamp,
            body=ev.body)

    def incident(self, ordinal: int = 1) -> t.Incident:
        return t.Incident(id=f"inc_{ordinal}", ordinal=ordinal, start=TS,
                          end=TS, event_ids=("ev_x",), participants=("A",),
                          model_proposed_label="proposed")

    def test_manifest_requires_exact_non_completeness_statement(self) -> None:
        with pytest.raises(ValueError, match="verbatim"):
            _manifest(non_completeness_statement="These are all the messages.")
        with pytest.raises(ValueError, match="verbatim"):
            _manifest(
                non_completeness_statement=t.NON_COMPLETENESS_STATEMENT[:-1])

    def test_entry_numbering_must_be_contiguous(self) -> None:
        with pytest.raises(ValueError, match="numbered 1..n"):
            t.Exhibit(title="T", manifest=_manifest(),
                      incidents=(self.incident(),),
                      entries=(self.entry(1), self.entry(3)))

    def test_entry_must_reference_present_incident(self) -> None:
        with pytest.raises(ValueError, match="missing incident"):
            t.Exhibit(title="T", manifest=_manifest(),
                      incidents=(self.incident(1),),
                      entries=(self.entry(1, incident=2),))

    def test_exhibit_entry_has_no_rationale_field(self) -> None:
        names = {f.name for f in dataclasses.fields(t.ExhibitEntry)}
        assert "model_rationale" not in names
        assert "rationale" not in names

    def test_valid_exhibit_constructs(self) -> None:
        ex = t.Exhibit(title="Exhibit A", manifest=_manifest(),
                       incidents=(self.incident(1), self.incident(2)),
                       entries=(self.entry(1, 1), self.entry(2, 2)))
        assert ex.entries[1].number == 2


class TestCoverage:
    def test_report_requires_base_unknowns(self) -> None:
        with pytest.raises(ValueError, match="COVERAGE_BASE_UNKNOWNS"):
            t.CoverageReport(generated_at=TS, sources=(), gaps=(),
                             min_gap_days=14.0, total_events=0,
                             unknowns=("only a custom statement",))

    def test_gap_days(self) -> None:
        gap = t.CoverageGap(
            start=datetime(2023, 11, 12, tzinfo=timezone.utc),
            end=datetime(2024, 3, 18, tzinfo=timezone.utc))
        assert gap.days == pytest.approx(127.0)


class TestJsonHelpers:
    def test_to_jsonable_preserves_bodies_verbatim(self) -> None:
        body = 'line1\nline2 "quoted" ‎<attached: x.jpg>'
        ev = make_event(body=body)
        data = t.to_jsonable(ev)
        assert data["body"] == body
        assert data["source_kind"] == "whatsapp"
        assert data["timestamp"] == "2024-04-08T13:12:03+00:00"
        assert isinstance(data["attachments"], list)
