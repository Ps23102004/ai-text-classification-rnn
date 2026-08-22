r"""M6 card tests: assembly and rendering over the shared fixtures.

Offline by construction: :class:`~mailroom.llm.ScriptedBackend` (no queue,
built-in heuristics), :func:`mailroom.sender.load_registry` (the bundled
JSON), and ``as_of``/``now`` passed explicitly everywhere -- no
``date.today()``/``datetime.now()`` path is exercised.

This file also exercises ``mailroom.llm.blocks``/``mailroom.llm.summarize``,
which this module's author wrote to complete M4 (see the module docstring of
``mailroom/llm/__init__.py``): M6 cannot be assembled without them, and they
did not exist when this module was written. Testing them here, in addition to
through the M6 integration tests, is deliberate belt-and-suspenders given that
gap.
"""

from __future__ import annotations

import datetime as dt
from decimal import Decimal

import pytest

from mailroom.card import (
    build_action_card,
    build_next_steps,
    extract_evidence_checklist,
    render_html,
    render_text,
)
from mailroom.card.render import TEMPLATES_DIR
from mailroom.extract import extract_all
from mailroom.llm import ScriptedBackend, classify_blocks, segment_page, validate_summary
from mailroom.sender import load_registry
from mailroom.testing import document_from_text, list_fixture_names, load_fixture
from mailroom.types import (
    BlockLabel,
    Deadline,
    DeadlineBasis,
    ExtractedFact,
    FactKind,
    ScamAssessment,
    ScamVerdict,
    format_long_date,
)

AS_OF = dt.date(2026, 8, 21)
NOW = dt.datetime(2026, 8, 21, 12, 0)


@pytest.fixture(scope="module")
def registry():
    return load_registry()


@pytest.fixture(scope="module")
def backend():
    return ScriptedBackend()


def _build(name: str, registry, backend, *, language: str = "en"):
    fx = load_fixture(name)
    return build_action_card(
        fx.document,
        llm=backend,
        registry=registry,
        language=language,
        as_of=AS_OF,
        now=NOW,
    )


# ---------------------------------------------------------------------------
# Templates exist where the SPEC says they must live
# ---------------------------------------------------------------------------


def test_templates_live_in_the_package_templates_dir():
    assert (TEMPLATES_DIR / "card.txt.j2").is_file()
    assert (TEMPLATES_DIR / "card.html.j2").is_file()


# ---------------------------------------------------------------------------
# 1. irs_cp2000
# ---------------------------------------------------------------------------


def test_irs_cp2000_card(registry, backend):
    card = _build("irs_cp2000", registry, backend)
    assert card.sender is not None
    assert card.sender.sender.id == "us-irs"
    assert card.deadline is not None
    assert card.deadline.due_date == dt.date(2026, 9, 4)
    assert card.deadline.basis is DeadlineBasis.EXPLICIT_DATE
    assert card.deadline.days_from_now == 14
    assert card.amount_due is not None
    assert card.amount_due.normalized == Decimal("2473.00")
    assert card.scam.verdict is ScamVerdict.LIKELY_LEGITIMATE
    assert card.summary  # non-empty
    validation = validate_summary(card.summary, fx_doc("irs_cp2000"), card.facts)
    assert validation.ok, validation.violations


def fx_doc(name: str):
    return load_fixture(name).document


# ---------------------------------------------------------------------------
# 2. medicaid_redetermination
# ---------------------------------------------------------------------------


def test_medicaid_card(registry, backend):
    card = _build("medicaid_redetermination", registry, backend)
    assert card.deadline is not None
    assert card.deadline.due_date == dt.date(2026, 9, 14)
    assert card.deadline.basis is DeadlineBasis.COMPUTED_FROM_NOTICE_DATE
    assert "August 15, 2026" in card.deadline.computation
    assert len(card.evidence_checklist) >= 3
    joined = [item for item in card.evidence_checklist if "pay stubs" in item]
    assert joined, card.evidence_checklist
    assert "last 30 days" in joined[0]
    assert "employer" in joined[0]
    assert card.amount_due is None


# ---------------------------------------------------------------------------
# 3. scam_gift_card
# ---------------------------------------------------------------------------


def test_scam_gift_card_card(registry, backend):
    card = _build("scam_gift_card", registry, backend)
    assert card.scam.verdict is ScamVerdict.LIKELY_SCAM
    assert card.amount_due is None  # suppressed even though $1,980.00 is on the page
    assert any(f.kind is FactKind.AMOUNT for f in card.facts)  # but kept in card.facts
    assert card.next_steps == [
        "Do not pay, call, or share information using this letter.",
        "If you are worried, look up the sender's official phone number "
        "yourself and call to ask about it.",
        "You can report the letter at reportfraud.ftc.gov.",
    ]
    text = render_text(card)
    assert "LIKELY SCAM" in text
    assert "pay in a way the sender officially accepts" not in text


# ---------------------------------------------------------------------------
# 4. ssa_overpayment
# ---------------------------------------------------------------------------


def test_ssa_card(registry, backend):
    card = _build("ssa_overpayment", registry, backend)
    assert card.deadline is not None
    assert card.deadline.due_date == dt.date(2026, 9, 2)
    secondary_dates = {d.due_date: d for d in card.secondary_deadlines}
    assert dt.date(2026, 10, 7) in secondary_dates
    assert "5-day receipt assumption" in secondary_dates[dt.date(2026, 10, 7)].computation


# ---------------------------------------------------------------------------
# 5. render_text(irs card)
# ---------------------------------------------------------------------------


def test_render_text_irs_card(registry, backend):
    card = _build("irs_cp2000", registry, backend)
    text = render_text(card)
    from mailroom import config

    assert config.DISCLAIMER.split(".")[0] in text
    assert "September 4, 2026" in text
    assert "How we got this date:" in text
    for line in text.split("\n"):
        assert len(line) <= 100, repr(line)


# ---------------------------------------------------------------------------
# 6. render_html
# ---------------------------------------------------------------------------


def test_render_html_irs_card(registry, backend):
    card = _build("irs_cp2000", registry, backend)
    html = render_html(card)
    assert "<script" not in html.lower()
    assert 'lang="en"' in html
    from mailroom import config

    assert config.DISCLAIMER.split(".")[0] in html
    assert "$2,473.00" in html


def test_render_html_escapes_letter_markup(registry, backend):
    text = (
        "Notice date: August 5, 2026\n"
        "\n"
        "Evidence we need from you\n"
        "\n"
        "- Provide a copy of <b>evil</b> markup form\n"
        "- Provide proof of identity\n"
    )
    doc = document_from_text(text)
    card = build_action_card(doc, llm=backend, registry=registry, as_of=AS_OF, now=NOW)
    assert any("<b>evil</b>" in item for item in card.evidence_checklist)
    html = render_html(card)
    assert "<b>evil</b>" not in html
    assert "&lt;b&gt;evil&lt;/b&gt;" in html
    # the text renderer is plain text, not HTML: it is not escaped there
    text_render = render_text(card)
    assert "<b>evil</b>" in text_render


# ---------------------------------------------------------------------------
# Every fixture builds a card with no crash and a validated summary
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("name", list_fixture_names())
def test_every_fixture_builds_a_valid_card(name, registry, backend):
    fx = load_fixture(name)
    card = build_action_card(
        fx.document, llm=backend, registry=registry, as_of=AS_OF, now=NOW
    )
    expected = fx.expected
    if expected.get("sender_id"):
        assert card.sender is not None
        assert card.sender.sender.id == expected["sender_id"]
    assert card.scam.verdict.value == expected["scam_verdict"]

    # The card's own deadlines are part of the validator's input: a computed
    # deadline ("notice date + 30 days") is a date the letter never prints,
    # and stating it is exactly what the sanctioned-rendering mechanism is
    # for. A caller that withholds them would reject the true deadline.
    card_deadlines = [d for d in (card.deadline, *card.secondary_deadlines) if d]
    validation = validate_summary(
        card.summary, fx.document, card.facts, deadlines=card_deadlines
    )
    assert validation.ok, (name, validation.violations)
    assert 1 <= len(card.summary) <= 4

    if expected.get("deadline") is None:
        pass  # some fixtures still surface a secondary deadline; primary may be None
    else:
        assert card.deadline is not None
        assert card.deadline.due_date == dt.date.fromisoformat(expected["deadline"]["due_date"])
        assert card.deadline.basis.value == expected["deadline"]["basis"]

    expected_amount = expected.get("amount_due")
    if card.scam.verdict is ScamVerdict.LIKELY_SCAM:
        # SPEC M6: amount_due is always forced to None on a likely-scam card,
        # even when the letter states one (scam_gift_card: $1,980.00) --
        # never instruct payment on a letter this tool believes is fraudulent.
        assert card.amount_due is None
    elif expected_amount is None:
        assert card.amount_due is None
    else:
        assert card.amount_due is not None
        assert card.amount_due.normalized == Decimal(expected_amount)

    assert len(card.evidence_checklist) >= expected.get("evidence_items_min", 0)

    # render both formats without raising, and keep the no-emoji / SSN-safety
    # invariants over every fixture, not just the one named in the SPEC test.
    text = render_text(card)
    html = render_html(card)
    for line in text.split("\n"):
        assert len(line) <= 100, (name, repr(line))
    assert "<script" not in html.lower()
    for fact in card.facts:
        if fact.kind is FactKind.SSN:
            assert fact.raw_text not in text
            assert fact.raw_text not in html


# ---------------------------------------------------------------------------
# extract_evidence_checklist
# ---------------------------------------------------------------------------


def test_extract_evidence_checklist_uscis(registry, backend):
    fx = load_fixture("uscis_rfe")
    page = fx.document.pages[0]
    raw_blocks = segment_page(page)
    labelled = classify_blocks(backend, page, raw_blocks)
    items = extract_evidence_checklist(page, labelled)
    assert len(items) == 4
    assert items[0] == "A copy of your birth certificate with a certified English translation"
    assert any("Form I-693" in item and "civil surgeon" in item for item in items)
    assert items[-1] == "A copy of the biographic page of your current passport"


def test_extract_evidence_checklist_fallback_with_no_labelled_block():
    text = (
        "Notice date: August 5, 2026\n"
        "\n"
        "Documents we need from you\n"
        "- Item one here\n"
        "- Item two continues\n"
        "on this wrapped line\n"
    )
    doc = document_from_text(text)
    page = doc.pages[0]
    # no blocks at all -> guaranteed nothing is labelled EVIDENCE_REQUEST
    items = extract_evidence_checklist(page, [])
    assert items == ["Item one here", "Item two continues on this wrapped line"]


def test_extract_evidence_checklist_empty_when_nothing_matches():
    doc = document_from_text("Notice date: August 5, 2026\nJust a plain letter with no lists.\n")
    page = doc.pages[0]
    assert extract_evidence_checklist(page, []) == []


# ---------------------------------------------------------------------------
# build_next_steps: exhaustive over the branch table
# ---------------------------------------------------------------------------


def _fact(kind: FactKind, raw: str, normalized) -> ExtractedFact:
    return ExtractedFact(
        kind=kind,
        raw_text=raw,
        normalized=normalized,
        page_index=0,
        char_start=0,
        char_end=len(raw),
        extractor="test/v1",
    )


def _scam(verdict: ScamVerdict, score: int = 0) -> ScamAssessment:
    return ScamAssessment(verdict=verdict, score=score, signals=[])


def test_build_next_steps_scam_overrides_everything():
    deadline_fact = _fact(FactKind.DEADLINE_DATE, "x", dt.date(2026, 9, 1))
    deadline = Deadline(
        due_date=dt.date(2026, 9, 1),
        basis=DeadlineBasis.EXPLICIT_DATE,
        source=deadline_fact,
        computation="Stated in the letter: x",
    )
    amount = _fact(FactKind.AMOUNT, "$1.00", Decimal("1.00"))
    steps = build_next_steps(_scam(ScamVerdict.LIKELY_SCAM, 4), deadline, amount, ["a"], None)
    assert steps == [
        "Do not pay, call, or share information using this letter.",
        "If you are worried, look up the sender's official phone number "
        "yourself and call to ask about it.",
        "You can report the letter at reportfraud.ftc.gov.",
    ]


def test_build_next_steps_legitimate_with_deadline_amount_and_evidence():
    deadline_fact = _fact(FactKind.DEADLINE_DATE, "x", dt.date(2026, 9, 1))
    deadline = Deadline(
        due_date=dt.date(2026, 9, 1),
        basis=DeadlineBasis.EXPLICIT_DATE,
        source=deadline_fact,
        computation="Stated in the letter: x",
    )
    amount = _fact(FactKind.AMOUNT, "$1.00", Decimal("1.00"))
    steps = build_next_steps(
        _scam(ScamVerdict.LIKELY_LEGITIMATE, 0), deadline, amount, ["doc a"], None
    )
    assert steps == [
        f"Reply or act before {format_long_date(dt.date(2026, 9, 1))}.",
        "Add the deadline to your calendar.",
        "Gather the documents in the checklist below.",
        "If you agree you owe this amount, pay in a way the sender officially accepts.",
        "If you do not agree, contact the sender before the deadline.",
        "Keep this letter in a safe place.",
    ]


_NO_DEADLINE_STEP = (
    "We did not find a deadline in this letter. Read it yourself and check "
    "for one; a missing deadline here does not mean there is none."
)


def test_build_next_steps_unverified_no_deadline_no_amount():
    steps = build_next_steps(_scam(ScamVerdict.UNVERIFIED, 1), None, None, [], None)
    assert steps == [
        _NO_DEADLINE_STEP,
        "Confirm this letter is real: look up the sender's official phone "
        "number yourself and ask about it.",
        "Keep this letter in a safe place.",
    ]


def test_build_next_steps_legitimate_no_deadline_no_amount_no_evidence():
    steps = build_next_steps(_scam(ScamVerdict.LIKELY_LEGITIMATE, 0), None, None, [], None)
    assert steps == [_NO_DEADLINE_STEP, "Keep this letter in a safe place."]


def test_build_next_steps_expired_deadline_pivots_to_calling_the_sender():
    """Finding mail late is a core scenario: a card for a deadline that has
    already passed must not tell the reader to reply before it."""
    deadline_fact = _fact(FactKind.DEADLINE_DATE, "x", dt.date(2026, 9, 1))
    deadline = Deadline(
        due_date=dt.date(2026, 9, 1),
        basis=DeadlineBasis.EXPLICIT_DATE,
        source=deadline_fact,
        computation="Stated in the letter: x",
    )
    steps = build_next_steps(
        _scam(ScamVerdict.LIKELY_LEGITIMATE, 0),
        deadline,
        None,
        [],
        None,
        as_of=dt.date(2027, 1, 1),
    )
    assert steps[0] == (
        "The deadline on this letter (September 1, 2026) has already passed."
    )
    assert "Call the sender today" in steps[1]
    assert not any("Reply or act before" in s for s in steps)
    assert not any("Add the deadline to your calendar" in s for s in steps)


def test_build_next_steps_amount_without_legitimate_verdict_is_not_offered():
    # UNVERIFIED with an amount present must not tell the reader to pay it.
    amount = _fact(FactKind.AMOUNT, "$1.00", Decimal("1.00"))
    steps = build_next_steps(_scam(ScamVerdict.UNVERIFIED, 2), None, amount, [], None)
    assert "pay in a way the sender officially accepts" not in " ".join(steps)


# ---------------------------------------------------------------------------
# Fact-provenance discipline: nothing on a card lacks provenance
# ---------------------------------------------------------------------------


def test_amount_due_and_deadline_source_are_real_facts_with_valid_spans(registry, backend):
    from mailroom.testing import assert_fact_spans_valid

    fx = load_fixture("collections_midland")
    card = build_action_card(fx.document, llm=backend, registry=registry, as_of=AS_OF, now=NOW)
    page = fx.document.pages[0]
    assert_fact_spans_valid(card.amount_due, page)
    assert_fact_spans_valid(card.deadline.source, page)
    if card.deadline.anchor is not None:
        assert_fact_spans_valid(card.deadline.anchor, page)
    for fact in card.facts:
        assert_fact_spans_valid(fact, page)


# ---------------------------------------------------------------------------
# mailroom.llm.blocks / mailroom.llm.summarize (M4 gap filled by this module;
# see mailroom/llm/__init__.py docstring)
# ---------------------------------------------------------------------------


def test_segment_page_splits_on_blank_lines_exactly():
    fx = load_fixture("medicaid_redetermination")
    page = fx.document.pages[0]
    blocks = segment_page(page)
    assert blocks[0].text.startswith("Ohio Department of Medicaid")
    # every non-blank line belongs to exactly one block
    covered = sorted(i for b in blocks for i in range(b.line_start, b.line_end))
    expected = [i for i, line in enumerate(page.lines) if line.text.strip() != ""]
    assert covered == expected
    for block in blocks:
        assert all(line.text.strip() != "" for line in block.lines)


def test_classify_blocks_labels_evidence_request(backend):
    fx = load_fixture("medicaid_redetermination")
    page = fx.document.pages[0]
    blocks = segment_page(page)
    labelled = classify_blocks(backend, page, blocks)
    assert any(b.label is BlockLabel.EVIDENCE_REQUEST for b in labelled)
    assert labelled[0].label is BlockLabel.SENDER


def test_classify_blocks_wrong_length_reply_coerces_to_other():
    fx = load_fixture("medicaid_redetermination")
    page = fx.document.pages[0]
    blocks = segment_page(page)
    queued = ScriptedBackend(responses=[{"labels": ["SENDER"]}])  # too short
    labelled = classify_blocks(queued, page, blocks)
    assert all(b.label is BlockLabel.OTHER for b in labelled)


def test_classify_blocks_unknown_label_coerces_to_other():
    fx = load_fixture("medicaid_redetermination")
    page = fx.document.pages[0]
    blocks = segment_page(page)
    queued = ScriptedBackend(
        responses=[{"labels": ["NOT_A_REAL_LABEL"] * len(blocks)}]
    )
    labelled = classify_blocks(queued, page, blocks)
    assert all(b.label is BlockLabel.OTHER for b in labelled)


def test_summarize_letter_retry_then_success(backend):
    fx = load_fixture("irs_cp2000")
    doc = fx.document
    facts = extract_all(doc)
    bad = {"sentences": ["You owe $9,999.00 immediately."]}
    good = {
        "sentences": [
            "This letter is from the IRS.",
            "It says you owe $2,473.00.",
            "Reply by September 4, 2026.",
            "Read the card below for exact steps.",
        ]
    }
    queued = ScriptedBackend(responses=[bad, good])
    sentences, used_fallback = build_summary_with(queued, doc, facts)
    assert used_fallback is False
    assert sentences == good["sentences"]


def test_summarize_letter_two_bad_replies_falls_back(backend):
    fx = load_fixture("irs_cp2000")
    doc = fx.document
    facts = extract_all(doc)
    bad = {"sentences": ["You owe $9,999.00 immediately."]}
    queued = ScriptedBackend(responses=[bad, bad])
    sentences, used_fallback = build_summary_with(queued, doc, facts)
    assert used_fallback is True
    assert sentences  # template_summary is never empty here


def build_summary_with(backend, doc, facts):
    from mailroom.llm import summarize_letter

    return summarize_letter(backend, doc, facts, sender=None)


def test_summarize_letter_rejects_invented_proper_noun():
    from mailroom.llm import summarize_letter

    fx = load_fixture("irs_cp2000")
    doc = fx.document
    facts = extract_all(doc)
    bad = {"sentences": ["This letter is from the Department of Justice."]}
    queued = ScriptedBackend(responses=[bad, bad])
    sentences, used_fallback = summarize_letter(queued, doc, facts, sender=None)
    assert used_fallback is True
    assert "Department of Justice" not in " ".join(sentences)


def test_template_summary_passes_validate_summary_for_every_fixture():
    from mailroom.llm import template_summary

    for name in list_fixture_names():
        fx = load_fixture(name)
        facts = extract_all(fx.document)
        sentences = template_summary(fx.document, facts, sender=None)
        validation = validate_summary(sentences, fx.document, facts)
        assert validation.ok, (name, validation.violations)


def test_no_ssn_reaches_a_rendered_card_through_scam_evidence(registry, backend):
    """A scam signal's evidence is a verbatim slice of the letter with 45
    characters of context, rendered by both templates. A Social Security
    number sitting next to a threat word used to be printed onto the
    .card.txt and .card.html the product tells the reader to keep."""
    import re as _re

    text = (
        "Internal Revenue Service\n"
        "PO Box 219236\n"
        "Kansas City, MO 64999\n"
        "\n"
        "Taxpayer Identification 546-22-9187 is subject to seizure of assets.\n"
        "Amount due: $2,473.00. Respond within 48 hours or a warrant will\n"
        "be issued for your arrest.\n"
    )
    doc = document_from_text(text)
    card = build_action_card(doc, llm=backend, registry=registry, as_of=AS_OF, now=NOW)
    assert card.scam.signals, "this letter must trip at least one rule"
    ssn_shape = _re.compile(r"(?<!\d)\d{3}[- ]?\d{2}[- ]?\d{4}(?!\d)")
    for rendered in (render_text(card), render_html(card)):
        assert "546-22-9187" not in rendered
        assert ssn_shape.search(rendered) is None, ssn_shape.search(rendered)


def test_a_card_with_no_deadline_says_so_in_both_renderers(registry, backend):
    """A card that silently omits the deadline section reads as 'this letter
    has no deadline', which is not what 'we could not parse one' means."""
    text = (
        "Ohio Department of Medicaid\n"
        "PO Box 183017\n"
        "Columbus, OH 43218-3017\n"
        "\n"
        "Notice date: August 15, 2026\n"
        "\n"
        "Your renewal form must be returned to us within 30 days.\n"
    )
    doc = document_from_text(text)
    card = build_action_card(doc, llm=backend, registry=registry, as_of=AS_OF, now=NOW)
    assert card.deadline is None
    assert "We did not find a deadline in this letter." in card.next_steps[0]
    assert "WE DID NOT FIND A DEADLINE IN THIS LETTER." in render_text(card)
    assert "We did not find a deadline in this letter." in render_html(card)


def test_a_scam_card_never_tells_the_reader_to_meet_the_scammers_deadline(
    registry, backend
):
    """The card's next steps say "do not pay, call, or share information using
    this letter". Its summary and deadline box must not, in the same breath,
    tell the reader to answer by the date the scammer picked."""
    fx = load_fixture("scam_lookalike_domain")
    card = build_action_card(
        fx.document, llm=backend, registry=registry, as_of=AS_OF, now=NOW
    )
    assert card.scam.verdict is ScamVerdict.LIKELY_SCAM
    assert card.deadline is not None  # the date is still shown, as a demand
    joined = " ".join(card.summary)
    assert "Answer by" not in joined
    assert "Act by" not in joined
    assert format_long_date(card.deadline.due_date) not in joined
    for rendered in (render_text(card), render_html(card)):
        assert "Reply or act by" not in rendered
        assert "demands an answer by" in rendered
