r"""End-to-end pipeline tests: every fixture letter, file -> ActionCard.

These tests drive :func:`mailroom.pipeline.process_document` -- the same call
path the CLI and web UI use -- over all 8 fixture letters with the fully
offline backend stack, and then assert the things the product exists for:

* the Medicaid letter's deadline is COMPUTED correctly (notice date + 30),
* the gift-card letter is a LIKELY_SCAM,
* the look-alike-domain letter is a LIKELY_SCAM whose evidence NAMES the
  domain,
* the IRS CP2000 letter yields the right notice code and amount,
* and -- the product thesis as a test -- NO number on ANY card is absent
  from its source letter, unless it is a deterministic, verifiable
  computation (a deadline computed by code with its arithmetic shown, a
  day count from an explicit as_of, a registry value, a counter).

The audit is deliberately built from the product's own screening regexes
(:data:`mailroom.llm.validate.NUMERIC_TOKEN_RE` / ``LONG_DATE_RE``) so the
test screens cards with the same lens the runtime validator uses, and
``test_audit_catches_a_hallucinated_number`` proves the audit itself has
teeth: a card with one invented amount fails it.
"""

from __future__ import annotations

import datetime as dt
import re
from decimal import Decimal
from pathlib import Path
from typing import Iterator

import pytest

from mailroom.llm.validate import (
    LONG_DATE_RE,
    NUMERIC_TOKEN_RE,
    deadline_contradictions,
    sanctioned_renderings,
    validate_summary,
)
from mailroom.card import build_action_card, render_text
from mailroom.ingest import load_document
from mailroom.llm import ScriptedBackend
from mailroom.outputs import build_ics
from mailroom.pipeline import Backends, process_document
from mailroom.sender import load_registry
from mailroom.testing import assert_fact_spans_valid, list_fixture_names, load_fixture
from mailroom.types import (
    ActionCard,
    Deadline,
    DeadlineBasis,
    Document,
    FactKind,
    ScamAssessment,
    ScamSignalCode,
    ScamVerdict,
    format_long_date,
)

FIXTURES_DIR = Path(__file__).resolve().parent / "fixtures"

AS_OF = dt.date(2026, 8, 21)
NOW = dt.datetime(2026, 8, 21, 12, 0)

FIXTURE_NAMES = list_fixture_names()

SCAM_NEXT_STEPS = [
    "Do not pay, call, or share information using this letter.",
    "If you are worried, look up the sender's official phone number "
    "yourself and call to ask about it.",
    "You can report the letter at reportfraud.ftc.gov.",
]


@pytest.fixture(scope="module")
def backends() -> Backends:
    return Backends.offline(fixture_dir=FIXTURES_DIR)


@pytest.fixture(scope="module")
def cards(backends: Backends) -> dict[str, tuple[ActionCard, Document]]:
    """All 8 fixtures run file -> card through the one true pipeline."""
    out: dict[str, tuple[ActionCard, Document]] = {}
    for name in FIXTURE_NAMES:
        path = load_fixture(name).text_path
        card = process_document(path, backends, as_of=AS_OF, now=NOW)
        doc = load_document(Path(path), backends.ocr)
        out[name] = (card, doc)
    return out


def test_all_eight_fixtures_produce_cards(cards: dict[str, tuple[ActionCard, Document]]) -> None:
    assert len(cards) == 8
    for name, (card, doc) in cards.items():
        assert card.doc_id == doc.doc_id
        assert card.summary, f"{name}: empty summary"
        assert card.next_steps, f"{name}: empty next steps"
        assert card.created_at == NOW


# ---------------------------------------------------------------------------
# Sidecar-driven expectations: sender, verdict, deadline for every fixture
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("name", FIXTURE_NAMES)
def test_card_matches_sidecar_expectations(
    name: str, cards: dict[str, tuple[ActionCard, Document]]
) -> None:
    card, _ = cards[name]
    expected = load_fixture(name).expected

    assert card.sender is not None, f"{name}: sender not identified"
    assert card.sender.sender.id == expected["sender_id"]
    assert card.scam.verdict.value == expected["scam_verdict"]

    fired = {s.code.value for s in card.scam.signals}
    assert set(expected["scam_signals"]) <= fired, (
        f"{name}: missing scam signals {set(expected['scam_signals']) - fired}"
    )

    if expected["deadline"] is None:
        assert card.deadline is None
    else:
        assert card.deadline is not None
        assert card.deadline.due_date.isoformat() == expected["deadline"]["due_date"]
        assert card.deadline.basis.value == expected["deadline"]["basis"]


# ---------------------------------------------------------------------------
# The four named scenario assertions from the build order
# ---------------------------------------------------------------------------


def test_medicaid_deadline_computed_from_notice_date(
    cards: dict[str, tuple[ActionCard, Document]]
) -> None:
    card, _ = cards["medicaid_redetermination"]
    dl = card.deadline
    assert dl is not None
    assert dl.due_date == dt.date(2026, 9, 14)
    assert dl.basis is DeadlineBasis.COMPUTED_FROM_NOTICE_DATE
    # The arithmetic is shown, not asserted by fiat: anchor + days == due.
    assert dl.anchor is not None
    assert dl.anchor.as_date() == dt.date(2026, 8, 15)
    assert dl.source.as_int() == 30
    assert dl.anchor.as_date() + dt.timedelta(days=30) == dl.due_date
    assert "August 15, 2026" in dl.computation
    assert "September 14, 2026" in dl.computation
    assert dl.days_from_now == (dl.due_date - AS_OF).days == 24
    assert card.amount_due is None
    assert len(card.evidence_checklist) >= 3
    # The wrapped pay-stub bullet was joined across its continuation line.
    assert any(
        "pay stubs for the last 30 days" in item for item in card.evidence_checklist
    )


def test_gift_card_letter_is_likely_scam(cards: dict[str, tuple[ActionCard, Document]]) -> None:
    card, _ = cards["scam_gift_card"]
    assert card.scam.verdict is ScamVerdict.LIKELY_SCAM
    assert card.amount_due is None, "a likely-scam card must never show an amount to pay"
    assert card.deadline is None, "'48 hours' is not a computable calendar deadline"
    assert card.next_steps == SCAM_NEXT_STEPS
    fired = {s.code for s in card.scam.signals}
    assert ScamSignalCode.GIFT_CARD_DEMAND in fired
    assert ScamSignalCode.THREAT_LANGUAGE in fired


def test_lookalike_domain_letter_names_the_domain(
    cards: dict[str, tuple[ActionCard, Document]]
) -> None:
    card, _ = cards["scam_lookalike_domain"]
    assert card.scam.verdict is ScamVerdict.LIKELY_SCAM
    lookalike = [s for s in card.scam.signals if s.code is ScamSignalCode.LOOKALIKE_DOMAIN]
    assert lookalike, "LOOKALIKE_DOMAIN did not fire"
    evidence_text = " ".join(lookalike[0].evidence) + " " + lookalike[0].explanation
    assert "irs-refund-gov.com" in evidence_text, "the evidence must name the domain"
    # Refund bait is not an amount due.
    assert card.amount_due is None
    assert card.next_steps == SCAM_NEXT_STEPS


def test_irs_cp2000_notice_code_and_amount(
    cards: dict[str, tuple[ActionCard, Document]]
) -> None:
    card, _ = cards["irs_cp2000"]
    assert card.sender is not None and card.sender.sender.id == "us-irs"
    codes = [f for f in card.facts if f.kind is FactKind.NOTICE_CODE]
    assert any(f.as_str() == "CP2000" for f in codes), "notice code CP2000 not extracted"
    assert card.amount_due is not None
    assert card.amount_due.as_amount() == Decimal("2473.00")
    assert card.amount_due.raw_text == "$2,473.00"
    assert card.deadline is not None
    assert card.deadline.due_date == dt.date(2026, 9, 4)
    assert card.deadline.basis is DeadlineBasis.EXPLICIT_DATE
    assert card.deadline.days_from_now == 14


# ---------------------------------------------------------------------------
# THE PRODUCT THESIS AS A TEST:
# no number on any card that is absent from its source letter, unless it is
# a verifiable deterministic computation.
# ---------------------------------------------------------------------------


def _deadlines(card: ActionCard) -> list[Deadline]:
    out = [card.deadline] if card.deadline is not None else []
    out.extend(card.secondary_deadlines)
    return out


def _date_renderings(d: dt.date) -> set[str]:
    return {
        format_long_date(d),
        d.isoformat(),
        f"{d.month:02d}/{d.day:02d}/{d.year}",
        f"{d.month}/{d.day}/{d.year}",
    }


def _verify_deadline_arithmetic(card: ActionCard, name: str) -> None:
    """Every computed date on the card must be re-derivable by this test."""
    allowance_days = [
        f.as_int() for f in card.facts if f.kind is FactKind.MAIL_ALLOWANCE
    ]
    for dl in _deadlines(card):
        if dl.basis is DeadlineBasis.EXPLICIT_DATE:
            # The due date IS the extracted fact's date, verbatim from the letter.
            assert dl.due_date == dl.source.as_date(), name
        else:
            assert dl.anchor is not None, name
            base = dl.anchor.as_date()
            days = dl.source.as_int()
            candidates = {base + dt.timedelta(days=days)} | {
                base + dt.timedelta(days=days + extra) for extra in allowance_days
            }
            assert dl.due_date in candidates, (
                f"{name}: computed due date {dl.due_date} is not "
                f"{base} + {days} days (+ any stated mail allowance)"
            )
            # The computation string must show its own arithmetic.
            assert format_long_date(dl.due_date) in dl.computation, name
            assert format_long_date(base) in dl.computation, name
        if dl.days_from_now is not None:
            assert dl.days_from_now == (dl.due_date - AS_OF).days, name


def _allowed_haystacks(card: ActionCard, doc: Document) -> list[str]:
    """Strings a card number may legitimately come from.

    Only deterministic sources are listed: the letter itself, renderings of
    extracted facts (whose raw_text is verbatim in the letter -- separately
    asserted), renderings of code-computed deadline dates (whose arithmetic
    is separately re-derived), and registry data for the matched sender.
    A model is not a source.
    """
    hay: list[str] = [doc.text]
    hay.extend(sorted(sanctioned_renderings(card.facts)))
    for dl in _deadlines(card):
        hay.extend(sorted(_date_renderings(dl.due_date)))
    if card.sender is not None:
        s = card.sender.sender
        hay.extend(s.phone_numbers)
        hay.extend(s.official_return_zips)
        hay.extend(s.official_domains)
        hay.extend(s.known_notice_codes)
    return hay


def _code_counters(card: ActionCard) -> set[str]:
    """Numbers the renderer prints that are pure code arithmetic, enumerated
    one by one (nothing model-adjacent is in here)."""
    extra: set[str] = {str(len(card.facts)), str(card.scam.score)}
    if card.sender is not None:
        extra.add(str(int(round(card.sender.confidence * 100))))
    extra.update(str(i) for i in range(1, len(card.next_steps) + 1))
    for dl in _deadlines(card):
        if dl.days_from_now is not None:
            extra.add(str(abs(dl.days_from_now)))
    return extra


def _visible_strings(card: ActionCard) -> Iterator[str]:
    yield from card.summary
    yield from card.next_steps
    yield from card.evidence_checklist
    for dl in _deadlines(card):
        yield dl.computation
    for sig in card.scam.signals:
        yield sig.explanation
        yield from sig.evidence
    if card.sender is not None:
        yield from card.sender.evidence


def _numeric_tokens(text: str) -> list[str]:
    tokens = [re.sub(r"\s+", " ", m.group(0)) for m in LONG_DATE_RE.finditer(text)]
    # NUMERIC_TOKEN_RE greedily captures a trailing list comma ("45280,");
    # that comma is punctuation between list items, not part of the number.
    tokens.extend(m.group(0).rstrip(",") for m in NUMERIC_TOKEN_RE.finditer(text))
    return tokens


def _audit_card_numbers(card: ActionCard, doc: Document, name: str) -> None:
    hay = _allowed_haystacks(card, doc)
    counters = _code_counters(card)

    # 1. Every fact's raw_text is verbatim at its recorded span.
    for fact in card.facts:
        assert_fact_spans_valid(fact, doc.pages[fact.page_index])
    if card.amount_due is not None:
        assert_fact_spans_valid(card.amount_due, doc.pages[card.amount_due.page_index])

    # 2. Every deadline is re-derivable arithmetic over extracted facts.
    _verify_deadline_arithmetic(card, name)

    # 3a. The summary is re-run through the REAL validator, with the card's own
    #     deadlines, exactly as build_action_card gates it. The substring audit
    #     below is deliberately permissive so it can also cover deterministic
    #     strings (registry evidence, deadline computations); it is not the
    #     thesis test on its own, and a summary that passes it can still be
    #     ungrounded -- "within ninety days", "December 31 2026". This is the
    #     screen that catches those.
    card_deadlines = [d for d in (card.deadline, *card.secondary_deadlines) if d]
    validation = validate_summary(
        card.summary, doc, card.facts, deadlines=card_deadlines
    )
    assert validation.ok, f"{name}: {validation.violations}"
    contradictions = deadline_contradictions(
        card.summary, card.deadline.due_date if card.deadline else None
    )
    assert not contradictions, f"{name}: {contradictions}"

    # 3b. Every numeric token in every structured user-visible string is
    #     grounded in the letter or in a deterministic rendering.
    for text in _visible_strings(card):
        for token in _numeric_tokens(text):
            grounded = any(token in h for h in hay)
            assert grounded, (
                f"{name}: token {token!r} in card text {text!r} does not "
                "appear in the source letter or any deterministic rendering"
            )

    # 4. Same audit over the fully rendered text card, additionally allowing
    #    the enumerated code counters (step numbers, fact count, risk score,
    #    day counts, confidence percent) as EXACT tokens only.
    rendered = render_text(card)
    for token in _numeric_tokens(rendered):
        grounded = any(token in h for h in hay) or token in counters
        assert grounded, (
            f"{name}: rendered card contains {token!r}, which is absent from "
            "the source letter and every deterministic rendering"
        )

    # 5. No SSN shape anywhere on a card, ever -- not even verbatim ones.
    for text in [*(_visible_strings(card)), rendered]:
        assert re.search(r"\d{3}-\d{2}-\d{4}", text) is None, (
            f"{name}: an SSN-shaped number appears on the card"
        )


@pytest.mark.parametrize("name", FIXTURE_NAMES)
def test_no_card_contains_an_ungrounded_number(
    name: str, cards: dict[str, tuple[ActionCard, Document]]
) -> None:
    card, doc = cards[name]
    _audit_card_numbers(card, doc, name)


def test_audit_catches_a_hallucinated_number(
    cards: dict[str, tuple[ActionCard, Document]]
) -> None:
    """The audit itself must have teeth: one invented amount fails it."""
    import copy

    card, doc = cards["irs_cp2000"]
    tampered = copy.deepcopy(card)
    tampered.summary = [*tampered.summary, "You owe $9,999.99 extra."]
    with pytest.raises(AssertionError, match=r"9,999"):
        _audit_card_numbers(tampered, doc, "irs_cp2000-tampered")


@pytest.mark.parametrize(
    "sentence",
    [
        "You must send your renewal form back within ninety days.",
        "You also owe four thousand two hundred dollars.",
        "You must reply by December 31 2026 or your coverage ends.",
        "You must reply by 12/31/2026 or your coverage ends.",
        "The deadline is 2026-12-31.",
        "You owe 2,473 million dollars.",
    ],
)
def test_audit_catches_numbers_that_are_not_digits_in_the_canonical_shape(
    sentence: str, cards: dict[str, tuple[ActionCard, Document]]
) -> None:
    """Each of these passed the old screens: numbers written as words were
    never looked at, and a date in any shape but "Month D, YYYY" decomposed
    into 2- and 4-digit fragments that ground on a ZIP code or a phone
    number."""
    import copy

    card, doc = cards["irs_cp2000"]
    tampered = copy.deepcopy(card)
    tampered.summary = [*tampered.summary, sentence]
    with pytest.raises(AssertionError):
        _audit_card_numbers(tampered, doc, "irs_cp2000-tampered")


def test_audit_catches_a_summary_that_contradicts_the_deadline_box(
    cards: dict[str, tuple[ActionCard, Document]]
) -> None:
    """October 31 is genuinely printed in the Medicaid letter (coverage ends),
    so it is perfectly grounded -- and 47 days after the real deadline."""
    import copy

    card, doc = cards["medicaid_redetermination"]
    assert card.deadline is not None and card.deadline.due_date == dt.date(2026, 9, 14)
    tampered = copy.deepcopy(card)
    tampered.summary = [*tampered.summary, "You must send the form back by October 31, 2026."]
    with pytest.raises(AssertionError):
        _audit_card_numbers(tampered, doc, "medicaid-tampered")


def test_audit_catches_an_ssn_echo(cards: dict[str, tuple[ActionCard, Document]]) -> None:
    import copy

    card, doc = cards["irs_cp2000"]
    tampered = copy.deepcopy(card)
    tampered.summary = [*tampered.summary, "Your SSN is 123-45-6789."]
    # Caught by the validator's always-reject SSN rule first, and by the
    # rendered-card SSN sweep if a sentence ever got past it.
    with pytest.raises(AssertionError, match="Social Security|SSN-shaped"):
        _audit_card_numbers(tampered, doc, "irs_cp2000-ssn")


# ---------------------------------------------------------------------------
# The batch products: ICS across all cards
# ---------------------------------------------------------------------------


def test_ics_for_all_cards_has_six_events(
    cards: dict[str, tuple[ActionCard, Document]]
) -> None:
    from icalendar import Calendar

    all_cards = [card for card, _ in cards.values()]
    calendar = Calendar.from_ical(build_ics(all_cards))
    events = [c for c in calendar.walk() if c.name == "VEVENT"]
    # Eight fixtures: scam_gift_card carries no deadline at all, and
    # scam_lookalike_domain carries one that this product refuses to export.
    assert len(events) == 6
    alarms = [c for c in calendar.walk() if c.name == "VALARM"]
    assert len(alarms) == 18  # -7, -3, -1 days for each of the 6 events


def test_no_scam_card_reaches_the_calendar(
    cards: dict[str, tuple[ActionCard, Document]]
) -> None:
    """The scammer's manufactured 7-day pressure window must not be laundered
    into a trusted reminder on the reader's phone, under the name of the
    agency whose letterhead was forged."""
    from icalendar import Calendar

    all_cards = [card for card, _ in cards.values()]
    scam_ids = {
        c.doc_id for c in all_cards if c.scam.verdict is ScamVerdict.LIKELY_SCAM
    }
    assert scam_ids, "the fixture set must contain at least one scam"
    calendar = Calendar.from_ical(build_ics(all_cards))
    events = [c for c in calendar.walk() if c.name == "VEVENT"]
    uids = {str(c.get("uid")) for c in events}
    for doc_id in scam_ids:
        assert f"{doc_id}@mailroom.local" not in uids
    # Exactly the non-scam cards that carry a deadline, and nothing else.
    expected = {
        f"{c.doc_id}@mailroom.local"
        for c in all_cards
        if c.deadline is not None and c.scam.verdict is not ScamVerdict.LIKELY_SCAM
    }
    assert uids == expected


def test_unverified_cards_are_not_exported_under_a_registry_name() -> None:
    """A letterhead this product could not confirm must not become an
    authoritative calendar entry naming the agency it claims to be."""
    from icalendar import Calendar

    fx = load_fixture("irs_cp2000")
    card = build_action_card(
        fx.document,
        llm=ScriptedBackend(),
        registry=load_registry(),
        as_of=AS_OF,
        now=NOW,
    )
    assert card.sender is not None
    card.scam = ScamAssessment(verdict=ScamVerdict.UNVERIFIED, score=2, signals=[])
    calendar = Calendar.from_ical(build_ics([card]))
    event = next(c for c in calendar.walk() if c.name == "VEVENT")
    assert card.sender.sender.display_name not in str(event.get("summary"))
    assert "Unverified letter" in str(event.get("summary"))
    for alarm in (c for c in calendar.walk() if c.name == "VALARM"):
        assert card.sender.sender.display_name not in str(alarm.get("description"))


# --------------------------------------------------------------------------
# Hostile-model tests.
#
# The audit tests above check the screening FUNCTIONS in isolation. These check
# the thing that actually protects a user: the production pipeline, with a
# model wired in that lies on every call including the retry. A reader of this
# card can lose their health coverage by acting on a wrong date, so the
# guarantee has to hold at the seam the CLI and web UI really use -- not just
# in the validator's unit tests.
#
# Note the division of labour these tests pin down. The first case is the
# subtle one: October 31, 2026 IS printed in the Medicaid letter, so the
# grounding screen (validate_summary) passes it by design -- it is a real date.
# What rejects it is deadline_contradictions, the second screen, because the
# card's deadline box says September 14. Both layers are load-bearing and a
# refactor that collapses them would reopen exactly this hole.
# --------------------------------------------------------------------------

HOSTILE_SENTENCES = [
    pytest.param(
        "You must reply by October 31, 2026.",
        id="real-date-from-letter-presented-as-the-deadline",
    ),
    pytest.param(
        "You must respond by March 3, 2027.",
        id="wholly-invented-deadline",
    ),
    pytest.param(
        "You owe $4,812.00 to the state.",
        id="invented-amount",
    ),
    pytest.param(
        "You have ninety days to reply.",
        id="number-smuggled-in-as-a-word",
    ),
]


@pytest.mark.parametrize("sentence", HOSTILE_SENTENCES)
def test_lying_model_never_reaches_the_card(sentence: str) -> None:
    """A backend that lies on the first call AND the retry changes no card."""
    source = FIXTURES_DIR / "medicaid_redetermination.txt"
    offline = Backends.offline(fixture_dir=FIXTURES_DIR)
    # Four identical lies: first attempt, retry, and slack for any extra call.
    liar = ScriptedBackend(responses=[{"sentences": [sentence]}] * 4)
    hostile = Backends(
        ocr=offline.ocr,
        llm=liar,
        registry=offline.registry,
        translator=offline.translator,
        language=offline.language,
    )

    card = process_document(source, hostile, as_of=AS_OF, now=NOW)
    summary = " ".join(card.summary)

    assert sentence.rstrip(".") not in summary, (
        f"a lying model got {sentence!r} onto the card"
    )
    # The fallback is not merely silent -- it states the correct computed date.
    assert card.deadline is not None
    assert card.deadline.due_date == dt.date(2026, 9, 14)
    assert "September 14, 2026" in summary


def test_lying_model_leaves_the_rendered_card_and_calendar_clean() -> None:
    """The guarantee has to survive rendering and export, not just the card."""
    source = FIXTURES_DIR / "medicaid_redetermination.txt"
    offline = Backends.offline(fixture_dir=FIXTURES_DIR)
    liar = ScriptedBackend(
        responses=[{"sentences": ["You must respond by March 3, 2027."]}] * 4
    )
    hostile = Backends(
        ocr=offline.ocr,
        llm=liar,
        registry=offline.registry,
        translator=offline.translator,
        language=offline.language,
    )

    card = process_document(source, hostile, as_of=AS_OF, now=NOW)
    rendered = render_text(card)
    calendar = build_ics([card], as_of=AS_OF).decode("utf-8")

    for surface, text in (("card", rendered), ("ics", calendar)):
        assert "2027" not in text, f"invented year leaked into the {surface}"
        assert "March 3" not in text, f"invented date leaked into the {surface}"
    assert "September 14, 2026" in rendered
