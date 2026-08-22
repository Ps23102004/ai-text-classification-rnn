"""Contract tests for mailroom.types (architect-owned)."""

from __future__ import annotations

import datetime as dt
from decimal import Decimal
from pathlib import Path
from typing import Any, Mapping

import pytest

from mailroom import types as T


def make_fact(
    kind: T.FactKind = T.FactKind.AMOUNT,
    raw_text: str = "$2,473.00",
    normalized: T.Normalized = Decimal("2473.00"),
    char_start: int = 10,
) -> T.ExtractedFact:
    return T.ExtractedFact(
        kind=kind,
        raw_text=raw_text,
        normalized=normalized,
        page_index=0,
        char_start=char_start,
        char_end=char_start + len(raw_text),
        extractor="test/v1",
    )


class TestOcrModel:
    def test_line_and_page_canonical_text(self) -> None:
        w = lambda t, x: T.OcrWord(t, T.BBox(x, 0, x + 9.0 * len(t), 18))  # noqa: E731
        line1 = T.OcrLine(words=[w("Notice", 0), w("date:", 60)])
        line2 = T.OcrLine(words=[])
        line3 = T.OcrLine(words=[w("Hello", 0)])
        page = T.OcrPage(page_index=0, width=850, height=1100, lines=[line1, line2, line3])
        assert page.text == "Notice date:\n\nHello"
        spans = page.line_spans()
        assert [page.text[a:b] for a, b in spans] == ["Notice date:", "", "Hello"]
        assert page.line_index_at(spans[2][0]) == 2

    def test_bbox_union_and_validation(self) -> None:
        assert T.BBox.union([]) is None
        u = T.BBox.union([T.BBox(0, 0, 1, 1), T.BBox(2, 2, 3, 3)])
        assert u == T.BBox(0, 0, 3, 3)
        with pytest.raises(ValueError):
            T.BBox(5, 0, 1, 1)

    def test_document_text_and_doc_id_stability(self) -> None:
        line = T.OcrLine(words=[T.OcrWord("Hi", T.BBox(0, 0, 18, 18))])
        p0 = T.OcrPage(0, 850, 1100, [line])
        p1 = T.OcrPage(1, 850, 1100, [line])
        doc = T.Document(source_path=Path("a.txt"), pages=[p0, p1])
        assert doc.text == "Hi\fHi"
        assert doc.doc_id == T.Document(source_path=Path("a.txt"), pages=[p0, p1]).doc_id
        assert doc.doc_id != T.Document(source_path=Path("b.txt"), pages=[p0, p1]).doc_id


class TestEnums:
    def test_block_label_closed_set(self) -> None:
        assert {m.value for m in T.BlockLabel} == {
            "SENDER", "RECIPIENT", "SUBJECT", "DEADLINE", "AMOUNT", "ACTION_REQUIRED",
            "EVIDENCE_REQUEST", "PAYMENT_INSTRUCTIONS", "LEGAL_BOILERPLATE", "CONTACT", "OTHER",
        }

    def test_severity_weights(self) -> None:
        assert T.Severity.LOW.weight == 1
        assert T.Severity.MEDIUM.weight == 2
        assert T.Severity.HIGH.weight == 4

    def test_every_fact_kind_has_a_normalized_type(self) -> None:
        assert set(T.NORMALIZED_TYPE_BY_KIND) == set(T.FactKind)


class TestExtractedFact:
    def test_valid_fact(self) -> None:
        f = make_fact()
        assert f.as_amount() == Decimal("2473.00")

    def test_wrong_normalized_type_rejected(self) -> None:
        with pytest.raises(TypeError):
            make_fact(kind=T.FactKind.AMOUNT, normalized="2473.00")
        with pytest.raises(TypeError):
            make_fact(kind=T.FactKind.NOTICE_DATE, raw_text="August 5, 2026", normalized="2026-08-05")
        with pytest.raises(TypeError):
            # bool must not satisfy an int kind
            make_fact(kind=T.FactKind.RELATIVE_DEADLINE, raw_text="within 30 days", normalized=True)

    def test_span_length_must_match_raw_text(self) -> None:
        with pytest.raises(ValueError):
            T.ExtractedFact(
                kind=T.FactKind.PHONE,
                raw_text="1-800-829-8310",
                normalized="+18008298310",
                page_index=0,
                char_start=0,
                char_end=5,
                extractor="test/v1",
            )

    def test_typed_accessors_raise_on_wrong_kind(self) -> None:
        f = make_fact()
        with pytest.raises(TypeError):
            f.as_date()
        with pytest.raises(TypeError):
            f.as_int()


class TestDeadline:
    def test_computed_requires_anchor(self) -> None:
        rel = make_fact(
            kind=T.FactKind.RELATIVE_DEADLINE, raw_text="within 30 days of the date of this notice",
            normalized=30,
        )
        with pytest.raises(ValueError):
            T.Deadline(
                due_date=dt.date(2026, 9, 14),
                basis=T.DeadlineBasis.COMPUTED_FROM_NOTICE_DATE,
                source=rel,
                computation="30 days from the notice date August 15, 2026: September 14, 2026",
            )

    def test_days_from(self) -> None:
        explicit = make_fact(
            kind=T.FactKind.DEADLINE_DATE, raw_text="September 4, 2026",
            normalized=dt.date(2026, 9, 4),
        )
        d = T.Deadline(
            due_date=dt.date(2026, 9, 4),
            basis=T.DeadlineBasis.EXPLICIT_DATE,
            source=explicit,
            computation='Stated in the letter: "we receive it by September 4, 2026"',
        )
        assert d.days_from(dt.date(2026, 8, 21)) == 14


class TestSenderRegistrySchema:
    def test_sender_round_trip(self) -> None:
        d: Mapping[str, Any] = {
            "id": "us-irs",
            "display_name": "Internal Revenue Service",
            "agency_kind": "FEDERAL",
            "aliases": ["IRS"],
            "letterhead_patterns": ["(?i)internal revenue service"],
            "official_domains": ["IRS.GOV"],
            "official_return_zips": ["45280"],
            "accepted_payment_methods": ["CHECK", "ONLINE_PORTAL"],
            "known_notice_codes": ["CP2000"],
            "phone_numbers": ["+18008298310"],
        }
        s = T.Sender.from_dict(d)
        assert s.official_domains == ["irs.gov"]  # lowercased
        assert T.Sender.from_dict(s.to_dict()) == s

    def test_bad_entry_raises_registry_error(self) -> None:
        with pytest.raises(T.RegistryError):
            T.Sender.from_dict({"id": "x", "display_name": "X", "agency_kind": "NOT_A_KIND"})
        with pytest.raises(T.RegistryError):
            T.Sender.from_dict({"display_name": "missing id", "agency_kind": "FEDERAL"})

    def test_sender_match_confidence_range(self) -> None:
        s = T.Sender(id="x", display_name="X", agency_kind=T.AgencyKind.OTHER)
        with pytest.raises(ValueError):
            T.SenderMatch(sender=s, confidence=1.5)


class TestProtocols:
    def test_runtime_checkable_protocols(self) -> None:
        class FakeOcr:
            def recognize(self, image_path: Path, *, page_index: int = 0) -> T.OcrPage:
                return T.OcrPage(page_index, 850, 1100, [])

        class FakeLlm:
            def complete_json(self, *, system: str, prompt: str, schema=None, temperature: float = 0.0) -> dict:
                return {}

        class FakeTr:
            def translate(self, text: str, *, source: str = "en", target: str) -> str:
                return text

            def languages(self) -> list[str]:
                return ["en"]

        assert isinstance(FakeOcr(), T.OcrBackend)
        assert isinstance(FakeLlm(), T.LlmBackend)
        assert isinstance(FakeTr(), T.TranslationBackend)
        assert not isinstance(object(), T.OcrBackend)


class TestFormatting:
    def test_format_long_date(self) -> None:
        assert T.format_long_date(dt.date(2026, 9, 4)) == "September 4, 2026"
        assert T.format_long_date(dt.date(2026, 1, 31)) == "January 31, 2026"

    def test_format_amount(self) -> None:
        assert T.format_amount(Decimal("2473")) == "$2,473.00"
        assert T.format_amount(Decimal("1247.63")) == "$1,247.63"


def build_full_card() -> T.ActionCard:
    notice = make_fact(
        kind=T.FactKind.NOTICE_DATE, raw_text="August 15, 2026",
        normalized=dt.date(2026, 8, 15), char_start=40,
    )
    rel = make_fact(
        kind=T.FactKind.RELATIVE_DEADLINE,
        raw_text="within 30 days of the date of this notice",
        normalized=30, char_start=100,
    )
    amount = make_fact()
    deadline = T.Deadline(
        due_date=dt.date(2026, 9, 14),
        basis=T.DeadlineBasis.COMPUTED_FROM_NOTICE_DATE,
        source=rel,
        anchor=notice,
        computation="30 days from the notice date August 15, 2026: September 14, 2026",
        days_from_now=24,
    )
    sender = T.SenderMatch(
        sender=T.Sender(
            id="us-oh-medicaid",
            display_name="Ohio Department of Medicaid",
            agency_kind=T.AgencyKind.STATE,
            accepted_payment_methods=[T.PaymentMethod.CHECK],
        ),
        confidence=0.95,
        evidence=["letterhead pattern matched line 1"],
    )
    scam = T.ScamAssessment(
        verdict=T.ScamVerdict.LIKELY_LEGITIMATE,
        score=0,
        signals=[],
    )
    return T.ActionCard(
        doc_id="abc123def4567890",
        source_path="tests/fixtures/medicaid_redetermination.txt",
        created_at=dt.datetime(2026, 8, 21, 12, 0, 0),
        language="en",
        sender=sender,
        summary=["This letter is from the Ohio Department of Medicaid."],
        summary_is_fallback=False,
        deadline=deadline,
        secondary_deadlines=[],
        amount_due=amount,
        next_steps=["Send the renewal form before September 14, 2026."],
        evidence_checklist=["Proof of income for everyone in your household"],
        scam=scam,
        facts=[notice, rel, amount],
    )


class TestCardSerialization:
    def test_round_trip(self) -> None:
        card = build_full_card()
        d = T.card_to_dict(card)
        import json

        # must be strictly JSON-safe
        restored = T.card_from_dict(json.loads(json.dumps(d)))
        assert restored == card

    def test_unknown_schema_version_rejected(self) -> None:
        d = T.card_to_dict(build_full_card())
        d["schema_version"] = 99
        with pytest.raises(ValueError):
            T.card_from_dict(d)

    def test_scam_card_round_trip(self) -> None:
        card = build_full_card()
        card.sender = None
        card.deadline = None
        card.amount_due = None
        card.scam = T.ScamAssessment(
            verdict=T.ScamVerdict.LIKELY_SCAM,
            score=10,
            signals=[
                T.ScamSignal(
                    code=T.ScamSignalCode.GIFT_CARD_DEMAND,
                    severity=T.Severity.HIGH,
                    explanation="The letter demands payment by gift card.",
                    evidence=["payments are only accepted by Apple gift card"],
                )
            ],
        )
        restored = T.card_from_dict(T.card_to_dict(card))
        assert restored == card
        assert restored.scam.signals[0].severity is T.Severity.HIGH
