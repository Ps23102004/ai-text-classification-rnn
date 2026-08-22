"""Tests for M5 outputs: mailroom.outputs.{ics,archive,translate}.

These tests build ActionCard fixtures directly from mailroom.types + the
shared mailroom.testing helpers (page_from_text / document_from_text) rather
than going through M2-M4/M6, which are developed in parallel and may not be
finished or even importable while this module is being tested. This matches
the SPEC's stated composition: M1-M5 never depend on each other.
"""

from __future__ import annotations

import datetime as dt
import re
import sqlite3
from decimal import Decimal
from pathlib import Path

import icalendar
import pytest

from mailroom import config
from mailroom.outputs import (
    ArgosTranslationBackend,
    Archive,
    IdentityTranslationBackend,
    build_ics,
    redact_ssns,
    translate_card_fields,
)
from mailroom.card import render_text
from mailroom.testing import assert_fact_spans_valid, page_from_text
from mailroom.types import (
    ActionCard,
    AgencyKind,
    Deadline,
    DeadlineBasis,
    ExtractedFact,
    FactKind,
    OcrPage,
    ScamAssessment,
    ScamSignal,
    ScamSignalCode,
    ScamVerdict,
    Sender,
    SenderMatch,
    Severity,
    TranslationUnavailableError,
)

# ---------------------------------------------------------------------------
# Shared fixture builders (deliberately independent of M2-M4/M6)
# ---------------------------------------------------------------------------


def _fact(page: OcrPage, kind: FactKind, raw_text: str, normalized: object) -> ExtractedFact:
    """Build a fact whose span is the first occurrence of raw_text on page."""
    start = page.text.index(raw_text)
    end = start + len(raw_text)
    fact = ExtractedFact(
        kind=kind,
        raw_text=raw_text,
        normalized=normalized,
        page_index=page.page_index,
        char_start=start,
        char_end=end,
        extractor="test.fixture/v1",
    )
    assert_fact_spans_valid(fact, page)
    return fact


def _irs_sender() -> SenderMatch:
    sender = Sender(
        id="us-irs",
        display_name="Internal Revenue Service",
        agency_kind=AgencyKind.FEDERAL,
        aliases=["irs"],
        official_domains=["irs.gov"],
    )
    return SenderMatch(sender=sender, confidence=0.95, evidence=["letterhead matched"])


def _ssa_sender() -> SenderMatch:
    sender = Sender(
        id="us-ssa",
        display_name="Social Security Administration",
        agency_kind=AgencyKind.FEDERAL,
        aliases=["ssa"],
        official_domains=["ssa.gov"],
    )
    return SenderMatch(sender=sender, confidence=0.9, evidence=["letterhead matched"])


def _legit_scam_assessment() -> ScamAssessment:
    return ScamAssessment(verdict=ScamVerdict.LIKELY_LEGITIMATE, score=0, signals=[])


def _make_card(
    *,
    doc_id: str,
    source_path: str = "letter.txt",
    created_at: dt.datetime = dt.datetime(2026, 8, 21, 12, 0),
    language: str = "en",
    sender: SenderMatch | None,
    summary: list[str],
    deadline: Deadline | None,
    secondary_deadlines: list[Deadline] | None = None,
    amount_due: ExtractedFact | None = None,
    next_steps: list[str] | None = None,
    evidence_checklist: list[str] | None = None,
    scam: ScamAssessment | None = None,
    facts: list[ExtractedFact] | None = None,
) -> ActionCard:
    return ActionCard(
        doc_id=doc_id,
        source_path=source_path,
        created_at=created_at,
        language=language,
        sender=sender,
        summary=summary,
        summary_is_fallback=False,
        deadline=deadline,
        secondary_deadlines=secondary_deadlines or [],
        amount_due=amount_due,
        next_steps=next_steps or ["Keep this letter in a safe place."],
        evidence_checklist=evidence_checklist or [],
        scam=scam or _legit_scam_assessment(),
        facts=facts or [],
    )


def _irs_card(doc_id: str = "irs0000000000001") -> ActionCard:
    page = page_from_text(
        "Internal Revenue Service\n"
        "Notice CP2000\n"
        "Notice date: August 5, 2026\n"
        "Proposed amount due: $2,473.00\n"
        "Please reply by September 4, 2026.\n"
    )
    notice_date = _fact(page, FactKind.NOTICE_DATE, "August 5, 2026", dt.date(2026, 8, 5))
    deadline_date = _fact(page, FactKind.DEADLINE_DATE, "September 4, 2026", dt.date(2026, 9, 4))
    amount = _fact(page, FactKind.AMOUNT, "$2,473.00", Decimal("2473.00"))
    deadline = Deadline(
        due_date=dt.date(2026, 9, 4),
        basis=DeadlineBasis.EXPLICIT_DATE,
        source=deadline_date,
        computation='Stated in the letter: "Please reply by September 4, 2026."',
    )
    return _make_card(
        doc_id=doc_id,
        source_path="irs_cp2000.txt",
        sender=_irs_sender(),
        summary=["This letter is from Internal Revenue Service.", "Reply by September 4, 2026."],
        deadline=deadline,
        amount_due=amount,
        facts=[notice_date, deadline_date, amount],
    )


def _ssa_card(doc_id: str = "ssa0000000000001") -> ActionCard:
    page = page_from_text(
        "Social Security Administration\n"
        "Notice date: August 3, 2026\n"
        "We paid you $3,180.00 more than you were due.\n"
    )
    notice_date = _fact(page, FactKind.NOTICE_DATE, "August 3, 2026", dt.date(2026, 8, 3))
    deadline = Deadline(
        due_date=dt.date(2026, 9, 2),
        basis=DeadlineBasis.COMPUTED_FROM_NOTICE_DATE,
        source=notice_date,
        anchor=notice_date,
        computation="30 days from the notice date August 3, 2026: September 2, 2026",
    )
    return _make_card(
        doc_id=doc_id,
        source_path="ssa_overpayment.txt",
        sender=_ssa_sender(),
        summary=["This letter is from Social Security Administration."],
        deadline=deadline,
        facts=[notice_date],
    )


def _no_deadline_card(doc_id: str = "nodeadline0000001") -> ActionCard:
    return _make_card(
        doc_id=doc_id,
        sender=None,
        summary=["Mailroom could not verify who sent this letter."],
        deadline=None,
        scam=ScamAssessment(
            verdict=ScamVerdict.LIKELY_SCAM,
            score=4,
            signals=[
                ScamSignal(
                    code=ScamSignalCode.GIFT_CARD_DEMAND,
                    severity=Severity.HIGH,
                    explanation="Real agencies never demand gift cards.",
                    evidence=["gift card"],
                )
            ],
        ),
        next_steps=["Do not pay, call, or share information using this letter."],
    )


# ---------------------------------------------------------------------------
# ics.py
# ---------------------------------------------------------------------------


class TestBuildIcs:
    def test_single_card_with_deadline(self) -> None:
        card = _irs_card()
        out = build_ics([card])
        cal = icalendar.Calendar.from_ical(out)
        events = list(cal.walk("VEVENT"))
        assert len(events) == 1
        event = events[0]

        assert event["dtstart"].dt == dt.date(2026, 9, 4)
        assert str(event["dtstart"].params.get("VALUE")) == "DATE"
        assert str(event["uid"]).endswith("@mailroom.local")
        assert str(event["uid"]).startswith(card.doc_id)

        alarms = [c for c in event.subcomponents if c.name == "VALARM"]
        assert len(alarms) == 3
        triggers = sorted(a["trigger"].dt for a in alarms)
        assert triggers == [
            dt.timedelta(days=-7),
            dt.timedelta(days=-3),
            dt.timedelta(days=-1),
        ]
        for alarm in alarms:
            assert str(alarm["action"]) == "DISPLAY"

        description = str(event["description"])
        assert card.deadline is not None
        assert card.deadline.computation in description
        assert config.DISCLAIMER in description
        assert "Internal Revenue Service" in str(event["summary"])
        assert "September 4, 2026" in str(event["summary"])

    def test_card_without_deadline_produces_no_vevent(self) -> None:
        out = build_ics([_no_deadline_card()])
        cal = icalendar.Calendar.from_ical(out)
        assert list(cal.walk("VEVENT")) == []

    def test_mixed_cards_only_deadline_card_exports(self) -> None:
        out = build_ics([_irs_card(), _no_deadline_card()])
        cal = icalendar.Calendar.from_ical(out)
        assert len(list(cal.walk("VEVENT"))) == 1

    def test_stable_byte_output_across_calls(self) -> None:
        cards = [_irs_card(), _ssa_card()]
        out1 = build_ics(cards)
        out2 = build_ics(cards)
        assert out1 == out2

    def test_calendar_headers(self) -> None:
        out = build_ics([_irs_card()], calendar_name="My Deadlines")
        cal = icalendar.Calendar.from_ical(out)
        assert str(cal["prodid"]) == "-//Mailroom//EN"
        assert str(cal["version"]) == "2.0"
        assert str(cal["x-wr-calname"]) == "My Deadlines"

    def test_no_now_call_determinism(self) -> None:
        # Same input, called at two different real times, still identical --
        # proves build_ics never reaches for wall-clock time.
        import time

        card = _irs_card()
        out1 = build_ics([card])
        time.sleep(0.01)
        out2 = build_ics([card])
        assert out1 == out2


# ---------------------------------------------------------------------------
# archive.py
# ---------------------------------------------------------------------------


class TestArchive:
    def test_round_trip_add_then_get(self, tmp_path: Path) -> None:
        card = _irs_card()
        with Archive(tmp_path / "a.db") as archive:
            archive.add_card(card, doc_text="Internal Revenue Service Notice CP2000 letter body")
            got = archive.get_card(card.doc_id)
        assert got is not None
        assert got.doc_id == card.doc_id
        assert got.source_path == card.source_path
        assert got.created_at == card.created_at
        assert got.language == card.language
        assert got.summary == card.summary
        assert got.deadline is not None and card.deadline is not None
        assert got.deadline.due_date == card.deadline.due_date
        assert got.deadline.basis == card.deadline.basis
        assert got.amount_due is not None and card.amount_due is not None
        assert got.amount_due.normalized == card.amount_due.normalized
        assert got.sender is not None and card.sender is not None
        assert got.sender.sender.id == card.sender.sender.id
        # Full dataclass equality (no SSN fact on this card) EXCEPT the one
        # value that is relative to the wall clock: days_from_now is recomputed
        # on read, because a stored countdown goes stale the moment it is
        # stored. Pin it back to compare the rest byte for byte.
        assert got.deadline.days_from_now == got.deadline.days_from(dt.date.today())
        got.deadline.days_from_now = card.deadline.days_from_now
        assert got == card

    def test_archived_countdown_is_recomputed_when_the_card_is_read(
        self, tmp_path: Path
    ) -> None:
        """A card archived 13 days before its deadline must not still say "13
        day(s) from today" after the deadline has passed."""
        card = _irs_card()
        assert card.deadline is not None
        due = card.deadline.due_date
        with Archive(tmp_path / "a.db") as archive:
            archive.add_card(card, doc_text="body")
            later = archive.get_card(card.doc_id, as_of=due + dt.timedelta(days=21))
            listed = archive.all_cards(as_of=due + dt.timedelta(days=21))
        assert later is not None and later.deadline is not None
        assert later.deadline.days_from_now == -21
        assert listed[0].deadline is not None
        assert listed[0].deadline.days_from_now == -21
        rendered = render_text(later)
        assert "That date has already passed (21 day(s) ago)." in rendered
        assert "day(s) from today" not in rendered

    def test_archive_files_are_not_world_readable(self, tmp_path: Path) -> None:
        db_path = tmp_path / "private" / "a.db"
        with Archive(db_path) as archive:
            archive.add_card(_irs_card(), doc_text="body")
        assert db_path.stat().st_mode & 0o077 == 0
        assert db_path.parent.stat().st_mode & 0o077 == 0

    def test_an_ssa_claim_number_never_reaches_the_database(self, tmp_path: Path) -> None:
        """``546-22-9187A`` is an SSN plus a benefit code -- how SSA prints a
        claim number on every notice it mails. The archive's old \b-anchored
        redactor did not match it."""
        db_path = tmp_path / "a.db"
        body = (
            "Social Security Administration\n"
            "Claim Number: 546-22-9187A\n"
            "We may seize your federal tax refund.\n"
        )
        with Archive(db_path) as archive:
            archive.add_card(_irs_card(), doc_text=body)
        con = sqlite3.connect(str(db_path))
        stored = " ".join(
            str(value)
            for row in con.execute("SELECT doc_text, card_json FROM documents")
            for value in row
        )
        fts = " ".join(
            str(value)
            for row in con.execute("SELECT title, body FROM docs_fts")
            for value in row
        )
        con.close()
        # An issuable-SSN shape in any separator form: hyphens, spaces, none.
        ssn_shape = re.compile(
            r"(?<!\d)(?!000|666|9\d\d)\d{3}[- ]?(?!00)\d{2}[- ]?(?!0000)\d{4}(?!\d)"
        )
        for haystack in (stored, fts):
            assert "546-22-9187" not in haystack
            assert ssn_shape.search(haystack) is None, ssn_shape.search(haystack)
        assert "***-**-9187A" in stored

    def test_upsert_same_doc_id_keeps_one_row(self, tmp_path: Path) -> None:
        db_path = tmp_path / "a.db"
        card = _irs_card()
        with Archive(db_path) as archive:
            archive.add_card(card, doc_text="first version of the text")
            archive.add_card(card, doc_text="second version of the text")
            rows = archive._con.execute("SELECT COUNT(*) FROM documents").fetchone()[0]
            assert rows == 1
            got = archive.get_card(card.doc_id)
            assert got is not None

    def test_all_cards_newest_first(self, tmp_path: Path) -> None:
        older = _make_card(
            doc_id="older00000000001",
            sender=None,
            summary=["old"],
            deadline=None,
            created_at=dt.datetime(2026, 1, 1),
        )
        newer = _make_card(
            doc_id="newer00000000001",
            sender=None,
            summary=["new"],
            deadline=None,
            created_at=dt.datetime(2026, 6, 1),
        )
        with Archive(tmp_path / "a.db") as archive:
            archive.add_card(older, doc_text="old letter")
            archive.add_card(newer, doc_text="new letter")
            cards = archive.all_cards()
        assert [c.doc_id for c in cards] == ["newer00000000001", "older00000000001"]

    def test_get_card_missing_returns_none(self, tmp_path: Path) -> None:
        with Archive(tmp_path / "a.db") as archive:
            assert archive.get_card("does-not-exist") is None

    def test_search_cp2000_returns_irs_card_with_bracket_snippet(self, tmp_path: Path) -> None:
        irs = _irs_card()
        ssa = _ssa_card()
        with Archive(tmp_path / "a.db") as archive:
            archive.add_card(
                irs, doc_text="Internal Revenue Service Notice CP2000 underreporter notice."
            )
            archive.add_card(
                ssa, doc_text="Social Security Administration overpayment notice letter."
            )
            hits = archive.search("CP2000")
        assert any(h.doc_id == irs.doc_id for h in hits)
        top = next(h for h in hits if h.doc_id == irs.doc_id)
        assert "[CP2000]" in top.snippet

    def test_search_free_text_does_not_raise(self, tmp_path: Path) -> None:
        with Archive(tmp_path / "a.db") as archive:
            archive.add_card(_ssa_card(), doc_text="Social Security Administration sent this.")
            hits = archive.search("what did SSA send me in March")
        assert isinstance(hits, list)

    def test_search_sender_filter_excludes_other_cards(self, tmp_path: Path) -> None:
        irs = _irs_card()
        ssa = _ssa_card()
        with Archive(tmp_path / "a.db") as archive:
            archive.add_card(irs, doc_text="Internal Revenue Service notice letter text")
            archive.add_card(ssa, doc_text="Social Security Administration notice letter text")
            hits = archive.search("notice", sender_id="us-irs")
        assert all(h.doc_id == irs.doc_id for h in hits)
        assert any(h.doc_id == irs.doc_id for h in hits)

    def test_search_empty_query_returns_empty(self, tmp_path: Path) -> None:
        with Archive(tmp_path / "a.db") as archive:
            archive.add_card(_irs_card(), doc_text="some text")
            assert archive.search("   ") == []

    def test_migrations_idempotent_reopen(self, tmp_path: Path) -> None:
        db_path = tmp_path / "a.db"
        with Archive(db_path) as archive:
            archive.add_card(_irs_card(), doc_text="irs text")
        # Reopening (re-running "migrations") must not fail or lose data.
        with Archive(db_path) as archive2:
            archive2._init_schema()
            archive2._init_schema()
            assert archive2.get_card(_irs_card().doc_id) is not None

    def test_ssn_never_at_rest_in_database_file(self, tmp_path: Path) -> None:
        page = page_from_text(
            "Internal Revenue Service\nTaxpayer SSN: 123-45-6789\nPlease respond.\n"
        )
        ssn_fact = _fact(page, FactKind.SSN, "123-45-6789", "***-**-6789")
        card = _make_card(
            doc_id="withssn0000000001",
            sender=_irs_sender(),
            summary=["This letter is from Internal Revenue Service."],
            deadline=None,
            facts=[ssn_fact],
        )
        db_path = tmp_path / "a.db"
        with Archive(db_path) as archive:
            archive.add_card(card, doc_text=page.text)

        # Read the raw file bytes directly -- the SSN must not appear anywhere,
        # in doc_text, card_json, or the FTS body/index.
        raw = db_path.read_bytes()
        assert b"123-45-6789" not in raw
        assert b"6789" in raw  # the masked tail is allowed to remain

        with Archive(db_path) as archive:
            got = archive.get_card(card.doc_id)
        assert got is not None
        got_ssn_fact = next(f for f in got.facts if f.kind == FactKind.SSN)
        assert got_ssn_fact.raw_text == "***-**-6789"
        # get_card is therefore not a byte-identical round trip for SSN facts
        # (documented deviation) -- but it is never the literal SSN either.
        assert got_ssn_fact.raw_text != ssn_fact.raw_text

    def test_redact_ssns_masks_and_preserves_length(self) -> None:
        text = "Taxpayer SSN: 123-45-6789 on file."
        redacted = redact_ssns(text)
        assert "123-45-6789" not in redacted
        assert "***-**-6789" in redacted
        assert len(redacted) == len(text)

    def test_fts5_unavailable_falls_back_to_like(self, tmp_path: Path, monkeypatch, capsys) -> None:
        import mailroom.outputs.archive as archive_module

        real_connect = sqlite3.connect

        class _NoFts5Connection:
            def __init__(self, con: sqlite3.Connection) -> None:
                object.__setattr__(self, "_con", con)

            def execute(self, sql: str, *args: object) -> sqlite3.Cursor:
                if "fts5" in sql.lower():
                    raise sqlite3.OperationalError("no such module: fts5 (faked for test)")
                return self._con.execute(sql, *args)

            def __getattr__(self, name: str) -> object:
                return getattr(self._con, name)

            def __setattr__(self, name: str, value: object) -> None:
                setattr(self._con, name, value)

            def __enter__(self) -> "_NoFts5Connection":
                self._con.__enter__()
                return self

            def __exit__(self, *exc_info: object) -> None:
                self._con.__exit__(*exc_info)

        def fake_connect(path: str, *a: object, **kw: object) -> _NoFts5Connection:
            return _NoFts5Connection(real_connect(path, *a, **kw))

        monkeypatch.setattr(archive_module.sqlite3, "connect", fake_connect)

        archive = Archive(tmp_path / "nofts.db")
        try:
            assert archive.fts_enabled is False
            err = capsys.readouterr().err
            assert "FTS5" in err or "fts5" in err.lower()

            archive.add_card(_irs_card(), doc_text="Internal Revenue Service CP2000 notice")
            hits = archive.search("CP2000")
            assert any("irs" in h.doc_id for h in hits)
        finally:
            archive.close()


# ---------------------------------------------------------------------------
# translate.py
# ---------------------------------------------------------------------------


class TestIdentityTranslationBackend:
    def test_round_trip_unchanged(self) -> None:
        backend = IdentityTranslationBackend()
        assert backend.translate("Reply by September 4, 2026.", source="en", target="es") == (
            "Reply by September 4, 2026."
        )
        assert backend.languages() == ["en"]


class TestArgosTranslationBackend:
    def test_unavailable_in_this_container(self) -> None:
        with pytest.raises(TranslationUnavailableError):
            ArgosTranslationBackend()


class _FakeBackend:
    """Deterministic stand-in for a real translator: uppercases text and,
    when asked to translate a sentence containing '$2,473.00', mangles it
    into a different amount -- the numeric-token safety net must catch this
    and keep that one sentence in English."""

    def translate(self, text: str, *, source: str = "en", target: str) -> str:
        if "$2,473.00" in text:
            return text.replace("$2,473.00", "$9,999.00").upper()
        return f"[{target}] " + text

    def languages(self) -> list[str]:
        return ["en", "es"]


class TestTranslateCardFields:
    def test_mangled_number_sentence_stays_english(self) -> None:
        card = _irs_card()
        card.summary = [
            "This letter is from Internal Revenue Service.",
            "It says you owe $2,473.00.",
            "Reply by September 4, 2026.",
        ]
        translated = translate_card_fields(card, _FakeBackend(), target="es")
        assert translated.language == "es"
        # The mangled sentence (introduces $9,999.00, not present in the
        # original) must be rejected and kept in English.
        assert translated.summary[1] == "It says you owe $2,473.00."
        # The other sentences, whose translations introduce no new numbers,
        # are translated.
        assert translated.summary[0] == "[es] This letter is from Internal Revenue Service."
        assert translated.summary[2] == "[es] Reply by September 4, 2026."

    def test_facts_deadline_amount_sender_untouched(self) -> None:
        card = _irs_card()
        translated = translate_card_fields(card, _FakeBackend(), target="es")
        assert translated.deadline is card.deadline
        assert translated.amount_due is card.amount_due
        assert translated.facts is card.facts
        assert translated.sender is card.sender
        assert translated.doc_id == card.doc_id
        assert translated.scam is card.scam

    def test_next_steps_and_evidence_checklist_translated(self) -> None:
        card = _make_card(
            doc_id="checklist0000001",
            sender=_irs_sender(),
            summary=["This letter is from Internal Revenue Service."],
            deadline=None,
            next_steps=["Keep this letter in a safe place."],
            evidence_checklist=["Pay stubs for the last 30 days."],
        )
        translated = translate_card_fields(card, _FakeBackend(), target="es")
        assert translated.next_steps == ["[es] Keep this letter in a safe place."]
        assert translated.evidence_checklist == ["[es] Pay stubs for the last 30 days."]

    def test_target_equals_source_language_is_noop(self) -> None:
        card = _irs_card()
        translated = translate_card_fields(card, _FakeBackend(), target="en")
        assert translated is card

    def test_identity_backend_round_trip_through_translate_card_fields(self) -> None:
        card = _irs_card()
        translated = translate_card_fields(card, IdentityTranslationBackend(), target="es")
        assert translated.summary == card.summary
        assert translated.language == "es"


class _LossyBackend:
    """A real translator, but a dumb one -- the failure mode the numeric
    re-check exists for. It reorders a date, renumbers a window, and drops a
    number entirely, all while producing perfectly fluent-looking text."""

    def translate(self, text: str, *, source: str = "en", target: str) -> str:
        out = text
        out = out.replace("Reply or act before", "Responda antes del")
        out = out.replace("September 4, 2026", "4 de septiembre de 2027")
        out = out.replace("the last 30 days", "los ultimos 3 dias")
        out = out.replace("$2,473.00", "")
        return out

    def languages(self) -> list[str]:
        return ["en", "es"]


class TestTranslationNumericGuard:
    """Regressions: the guard covered only card.summary, and compared token
    SETS rather than ordered sequences."""

    def _card(self) -> ActionCard:
        card = _irs_card()
        card.summary = ["Reply by September 4, 2026."]
        card.next_steps = [
            "Reply or act before September 4, 2026.",
            "Keep this letter in a safe place.",
        ]
        card.evidence_checklist = ["Pay stubs for the last 30 days."]
        return card

    def test_next_steps_are_screened_not_passed_through_raw(self) -> None:
        translated = translate_card_fields(self._card(), _LossyBackend(), target="es")
        assert translated.next_steps[0] == "Reply or act before September 4, 2026."
        assert "2027" not in " ".join(translated.next_steps)

    def test_evidence_checklist_is_screened(self) -> None:
        translated = translate_card_fields(self._card(), _LossyBackend(), target="es")
        assert translated.evidence_checklist == ["Pay stubs for the last 30 days."]

    def test_a_dropped_number_fails_closed(self) -> None:
        card = self._card()
        card.summary = ["It says you owe $2,473.00."]
        translated = translate_card_fields(card, _LossyBackend(), target="es")
        assert translated.summary == ["It says you owe $2,473.00."]

    def test_a_reordered_date_fails_closed(self) -> None:
        class Reordering:
            def translate(self, text: str, *, source: str = "en", target: str) -> str:
                return text.replace("9/4/2026", "4/9/2026")

            def languages(self) -> list[str]:
                return ["en", "es"]

        card = self._card()
        card.summary = ["Reply by 9/4/2026."]
        translated = translate_card_fields(card, Reordering(), target="es")
        assert translated.summary == ["Reply by 9/4/2026."]


class TestIcsScamFiltering:
    def test_a_likely_scam_card_produces_no_event(self) -> None:
        card = _irs_card()
        card.scam = ScamAssessment(
            verdict=ScamVerdict.LIKELY_SCAM, score=8, signals=[]
        )
        text = build_ics([card]).decode("utf-8")
        assert "BEGIN:VEVENT" not in text
        assert "VALARM" not in text
        assert card.doc_id not in text

    def test_an_unverified_card_is_not_named_after_the_registry(self) -> None:
        card = _irs_card()
        card.scam = ScamAssessment(verdict=ScamVerdict.UNVERIFIED, score=2, signals=[])
        text = build_ics([card]).decode("utf-8")
        assert "BEGIN:VEVENT" in text
        assert "Internal Revenue Service" not in text
        assert "Unverified letter" in text

    def test_a_past_deadline_carries_no_alarms(self) -> None:
        card = _irs_card()
        assert card.deadline is not None
        text = build_ics(
            [card], as_of=card.deadline.due_date + dt.timedelta(days=1)
        ).decode("utf-8")
        assert "BEGIN:VEVENT" in text
        assert "VALARM" not in text
