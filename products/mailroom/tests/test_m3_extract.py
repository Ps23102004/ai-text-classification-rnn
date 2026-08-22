r"""M3 extract tests: deterministic extraction over the shared fixtures.

Offline by construction -- no network, no model, no tesseract. Every fact
produced anywhere in this file is run through
``mailroom.testing.assert_fact_spans_valid``: a fact whose raw_text is not
verbatim at its span is a provenance violation, which is the one failure this
product cannot ship.
"""

from __future__ import annotations

import datetime as dt
from decimal import Decimal

import pytest

from mailroom.extract import (
    aba_checksum_ok,
    compute_deadlines,
    extract_addresses,
    extract_all,
    extract_amounts,
    extract_dates,
    extract_emails,
    extract_identifiers,
    extract_page_facts,
    extract_phone_numbers,
    extract_relative_deadlines,
    extract_urls,
    extract_zip_codes,
    fact_log_line,
    find_notice_date,
    is_valid_ssn,
    mask_ssn,
    notice_date_was_inferred,
    primary_deadline,
    redact_ssns,
    select_amount_due,
    uncomputable_windows,
    words_to_int,
)
from mailroom.testing import (
    assert_fact_spans_valid,
    document_from_text,
    list_fixture_names,
    load_fixture,
    page_from_text,
)
from mailroom.types import (
    Deadline,
    DeadlineBasis,
    ExtractedFact,
    FactKind,
    OcrPage,
)

FIXTURE_NAMES = list_fixture_names()
AS_OF = dt.date(2026, 8, 21)


def _checked(facts: list[ExtractedFact], page: OcrPage) -> list[ExtractedFact]:
    """Assert the provenance invariant for every fact, then return them."""
    for fact in facts:
        assert_fact_spans_valid(fact, page)
    return facts


def _fact(kind: FactKind, raw: str, normalized: object, page: OcrPage) -> ExtractedFact:
    """Build a fact positioned at the first occurrence of ``raw`` in the page."""
    start = page.text.index(raw)
    return ExtractedFact(
        kind=kind,
        raw_text=raw,
        normalized=normalized,  # type: ignore[arg-type]
        page_index=page.page_index,
        char_start=start,
        char_end=start + len(raw),
        extractor="test.helper/v1",
    )


# ---------------------------------------------------------------------------
# 1. Notice-date anchoring
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("name", FIXTURE_NAMES)
def test_notice_date_matches_sidecar(name: str) -> None:
    fixture = load_fixture(name)
    page = fixture.document.pages[0]
    notice = find_notice_date(page)
    assert notice is not None, f"{name}: no notice date found"
    assert_fact_spans_valid(notice, page)
    assert notice.kind is FactKind.NOTICE_DATE
    assert notice.as_date().isoformat() == fixture.expected["notice_date"]


def test_notice_date_prefers_labelled_line_over_earlier_body_date() -> None:
    page = page_from_text(
        "Acme Collections\n"
        "You called us on July 1, 2026 about this account.\n"
        "Notice date: August 5, 2026\n"
        "Balance follows.\n"
    )
    notice = find_notice_date(page)
    assert notice is not None
    assert notice.as_date() == dt.date(2026, 8, 5)
    assert notice.raw_text == "August 5, 2026"


def test_notice_date_falls_back_to_first_plain_date_in_header() -> None:
    fixture = load_fixture("collections_midland")
    page = fixture.document.pages[0]
    notice = find_notice_date(page)
    assert notice is not None
    assert notice.raw_text == "August 8, 2026"  # bare top-of-page date, no label


def test_notice_date_ignores_deadline_dates_in_the_fallback_path() -> None:
    page = page_from_text(
        "State Agency\n"
        "Please reply by September 4, 2026 to keep your coverage.\n"
    )
    dates = extract_dates(page)
    assert [f.kind for f in dates] == [FactKind.DEADLINE_DATE]
    assert find_notice_date(page) is None  # nothing to anchor to; no guessing


def test_notice_date_none_when_page_has_no_dates() -> None:
    assert find_notice_date(page_from_text("No dates here at all.\n")) is None


# ---------------------------------------------------------------------------
# 2. Dates
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Notice date: September 4, 2026", dt.date(2026, 9, 4)),
        ("NOTICE DATE: SEPTEMBER 4, 2026", dt.date(2026, 9, 4)),
        ("Notice date: Sept. 4, 2026", dt.date(2026, 9, 4)),
        ("Notice date: Sep 4, 2026", dt.date(2026, 9, 4)),
        ("Notice date: September 4 2026", dt.date(2026, 9, 4)),
        ("Notice date: 4 September 2026", dt.date(2026, 9, 4)),
        ("Notice date: 9/4/2026", dt.date(2026, 9, 4)),
        ("Notice date: 9-4-2026", dt.date(2026, 9, 4)),
        ("Notice date: 2026-09-04", dt.date(2026, 9, 4)),
    ],
)
def test_date_formats_official_mail_uses(text: str, expected: dt.date) -> None:
    page = page_from_text(text + "\n")
    facts = _checked(extract_dates(page), page)
    assert [f.normalized for f in facts] == [expected]


@pytest.mark.parametrize(
    "text",
    [
        "Tax year: 2024",                      # bare year is not a date
        "Account 55221-0087-3341",             # control number is not a date
        "Social Security number: 123-45-6789",  # SSN is not a date
        "Call 1-800-829-8310 for help",        # phone is not a date
        "Coverage ran from January 2026",      # month + year is not a full date
        "Invalid date February 30, 2026",      # dateparser rejects it
        "Your service may be disconnected",    # lowercase 'may' is a verb
    ],
)
def test_non_dates_produce_no_date_facts(text: str) -> None:
    page = page_from_text(text + "\n")
    assert extract_dates(page) == []


def test_deadline_cue_promotes_date_and_plain_date_stays_plain() -> None:
    page = page_from_text(
        "Interest was computed through September 4, 2026.\n"
        "If we do not hear from you by September 4, 2026, we will act.\n"
    )
    facts = _checked(extract_dates(page), page)
    assert [f.kind for f in facts] == [FactKind.DATE, FactKind.DEADLINE_DATE]


def test_wrapped_cue_window_still_promotes_the_date() -> None:
    page = page_from_text(
        "You must submit all of the requested evidence so that we receive it by\n"
        "November 5, 2026.\n"
    )
    facts = _checked(extract_dates(page), page)
    assert [(f.kind, f.normalized) for f in facts] == [
        (FactKind.DEADLINE_DATE, dt.date(2026, 11, 5))
    ]


# ---------------------------------------------------------------------------
# 3. Deadlines
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("name", FIXTURE_NAMES)
def test_primary_deadline_matches_sidecar(name: str) -> None:
    fixture = load_fixture(name)
    doc = fixture.document
    facts = extract_all(doc)
    deadlines = compute_deadlines(doc, facts, as_of=AS_OF)
    primary = primary_deadline(deadlines)
    expected = fixture.expected["deadline"]

    if expected is None:
        assert primary is None, f"{name}: expected no deadline, got {primary}"
        return

    assert primary is not None, f"{name}: expected a deadline, found none"
    assert primary.due_date.isoformat() == expected["due_date"]
    assert primary.basis.value == expected["basis"]
    assert primary.computation
    assert primary.days_from_now == (primary.due_date - AS_OF).days
    if primary.basis is DeadlineBasis.COMPUTED_FROM_NOTICE_DATE:
        assert primary.anchor is not None
        assert primary.anchor.kind is FactKind.NOTICE_DATE


@pytest.mark.parametrize("name", FIXTURE_NAMES)
def test_other_deadlines_from_sidecar_are_present(name: str) -> None:
    fixture = load_fixture(name)
    doc = fixture.document
    deadlines = compute_deadlines(doc, extract_all(doc), as_of=AS_OF)
    found = {(d.due_date.isoformat(), d.basis.value) for d in deadlines}
    for other in fixture.expected["other_deadlines"]:
        assert (other["due_date"], other["basis"]) in found


def test_ssa_60_day_reconsideration_uses_the_stated_receipt_assumption() -> None:
    fixture = load_fixture("ssa_overpayment")
    doc = fixture.document
    deadlines = compute_deadlines(doc, extract_all(doc), as_of=AS_OF)
    secondary = [d for d in deadlines if d.due_date == dt.date(2026, 10, 7)]
    assert len(secondary) == 1
    computation = secondary[0].computation
    assert "60 days after receipt" in computation
    assert "5-day receipt assumption" in computation
    assert "August 3, 2026" in computation      # the anchor is named
    assert "October 7, 2026" in computation     # the result is named


def test_receipt_anchored_window_without_an_allowance_says_it_is_the_earliest_start() -> None:
    fixture = load_fixture("collections_midland")
    doc = fixture.document
    deadlines = compute_deadlines(doc, extract_all(doc), as_of=AS_OF)
    assert len(deadlines) == 1
    assert deadlines[0].due_date == dt.date(2026, 9, 7)
    assert "earliest possible start" in deadlines[0].computation


def test_medicaid_computation_shows_its_arithmetic() -> None:
    fixture = load_fixture("medicaid_redetermination")
    doc = fixture.document
    primary = primary_deadline(compute_deadlines(doc, extract_all(doc), as_of=AS_OF))
    assert primary is not None
    assert primary.computation == (
        "30 days from the notice date August 15, 2026: September 14, 2026"
    )


def test_explicit_deadline_quotes_the_letter_line() -> None:
    fixture = load_fixture("uscis_rfe")
    doc = fixture.document
    primary = primary_deadline(compute_deadlines(doc, extract_all(doc), as_of=AS_OF))
    assert primary is not None
    assert primary.computation == (
        'Stated in the letter: "Your response is due by November 5, 2026"'
    )


@pytest.mark.parametrize(
    ("phrase", "days"),
    [
        ("You must reply within 30 days of the date of this notice.", 30),
        ("You must reply within 30 days after the date of this notice.", 30),
        ("You must reply within 21 days from the date on this notice.", 21),
        ("You must reply within 30 calendar days of the date of this notice.", 30),
        ("You must reply within 60 days of the date you receive this notice.", 60),
        ("You must reply within 30 days after receiving this notice.", 30),
        ("You must reply within 30 days of receipt of this notice.", 30),
        ("Reply no later than 60 days from the date of this notice.", 60),
        ("Reply not later than 45 days after the date of this letter.", 45),
        ("It must be postmarked within 21 days of the date of this notice.", 21),
        ("You must reply within 3 weeks of the date of this notice.", 21),
    ],
)
def test_relative_deadline_phrases(phrase: str, days: int) -> None:
    page = page_from_text(phrase + "\n")
    facts = _checked(extract_relative_deadlines(page), page)
    relative = [f for f in facts if f.kind is FactKind.RELATIVE_DEADLINE]
    assert [f.normalized for f in relative] == [days]
    assert relative[0].raw_text in page.text


def test_postmarked_phrase_span_covers_the_whole_requirement() -> None:
    page = page_from_text("It must be postmarked within 21 days of the date of this notice.\n")
    facts = extract_relative_deadlines(page)
    assert len(facts) == 1
    assert facts[0].raw_text.startswith("postmarked within 21 days")


@pytest.mark.parametrize(
    "phrase",
    [
        "Send pay stubs for the last 30 days with your form.",  # SPEC: must not match
        "You must comply within 48 hours of this notice.",      # hours are not dates
        "You must respond within 30 business days of this notice.",  # no holiday calendar
        "You must respond within 30 days.",                     # no anchor to count from
        "We reviewed your account for the past 30 days.",
    ],
)
def test_phrases_that_must_not_become_relative_deadlines(phrase: str) -> None:
    page = page_from_text(phrase + "\n")
    facts = extract_relative_deadlines(page)
    assert [f for f in facts if f.kind is FactKind.RELATIVE_DEADLINE] == []


def test_medicaid_pay_stub_line_yields_no_relative_deadline() -> None:
    fixture = load_fixture("medicaid_redetermination")
    page = fixture.document.pages[0]
    assert "the last 30 days" in page.text.replace("\n", " ")
    relative = [
        f for f in _checked(extract_relative_deadlines(page), page)
        if f.kind is FactKind.RELATIVE_DEADLINE
    ]
    assert len(relative) == 1
    assert relative[0].raw_text == "within 30 days of the date of this notice"


def test_mail_allowance_fact() -> None:
    fixture = load_fixture("ssa_overpayment")
    page = fixture.document.pages[0]
    allowances = [
        f for f in _checked(extract_relative_deadlines(page), page)
        if f.kind is FactKind.MAIL_ALLOWANCE
    ]
    assert [f.normalized for f in allowances] == [5]
    assert allowances[0].raw_text.startswith("assume you")


def test_relative_deadline_without_a_notice_date_is_skipped() -> None:
    doc = document_from_text("You must reply within 30 days of the date of this notice.\n")
    facts = [f for f in extract_all(doc) if f.kind is not FactKind.NOTICE_DATE]
    assert any(f.kind is FactKind.RELATIVE_DEADLINE for f in facts)
    assert compute_deadlines(doc, facts) == []  # nothing to anchor to: emit nothing


def test_duplicate_deadlines_collapse_and_days_from_now_is_optional() -> None:
    doc = document_from_text(
        "Notice date: August 5, 2026\n"
        "Please reply by September 4, 2026.\n"
        "If we do not hear from you by September 4, 2026 we will act.\n"
    )
    facts = extract_all(doc)
    deadlines = compute_deadlines(doc, facts)
    assert len(deadlines) == 1
    assert deadlines[0].days_from_now is None
    assert compute_deadlines(doc, facts, as_of=AS_OF)[0].days_from_now == 14


def test_deadline_on_the_notice_date_itself_is_kept() -> None:
    doc = document_from_text(
        "Notice date: August 5, 2026\n"
        "Payment is due by August 5, 2026.\n"
    )
    deadlines = compute_deadlines(doc, extract_all(doc), as_of=AS_OF)
    assert [d.due_date for d in deadlines] == [dt.date(2026, 8, 5)]


def test_primary_deadline_prefers_explicit_on_a_tie() -> None:
    page = page_from_text("Notice date: August 5, 2026\n")
    notice = _fact(FactKind.NOTICE_DATE, "August 5, 2026", dt.date(2026, 8, 5), page)
    computed = Deadline(
        due_date=dt.date(2026, 9, 4),
        basis=DeadlineBasis.COMPUTED_FROM_NOTICE_DATE,
        source=notice,
        computation="30 days from the notice date August 5, 2026: September 4, 2026",
        anchor=notice,
    )
    explicit = Deadline(
        due_date=dt.date(2026, 9, 4),
        basis=DeadlineBasis.EXPLICIT_DATE,
        source=notice,
        computation='Stated in the letter: "reply by September 4, 2026"',
    )
    later = Deadline(
        due_date=dt.date(2026, 10, 1),
        basis=DeadlineBasis.EXPLICIT_DATE,
        source=notice,
        computation='Stated in the letter: "October 1, 2026"',
    )
    assert primary_deadline([computed, explicit, later]) is explicit
    assert primary_deadline([later]) is later
    assert primary_deadline([]) is None


# ---------------------------------------------------------------------------
# 4. Money
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("name", FIXTURE_NAMES)
def test_amount_due_matches_sidecar(name: str) -> None:
    fixture = load_fixture(name)
    page = fixture.document.pages[0]
    amounts = _checked(extract_amounts(page), page)
    chosen = select_amount_due(amounts, page)
    expected = fixture.expected["amount_due"]

    if expected is None:
        assert chosen is None, f"{name}: expected no amount due, got {chosen}"
        return
    assert chosen is not None, f"{name}: expected {expected}, found none"
    assert chosen.kind is FactKind.AMOUNT
    assert chosen.as_amount() == Decimal(expected)


def test_refund_bait_is_never_an_amount_due() -> None:
    fixture = load_fixture("scam_lookalike_domain")
    page = fixture.document.pages[0]
    amounts = extract_amounts(page)
    assert len(amounts) == 3  # $1,483.00 appears three times
    assert all(f.as_amount() == Decimal("1483.00") for f in amounts)
    assert select_amount_due(amounts, page) is None


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Amount due: $2,473.00", Decimal("2473.00")),
        ("Amount due: $412.87", Decimal("412.87")),
        ("Amount due: $ 50", Decimal("50.00")),
        ("Amount due: $1980.00", Decimal("1980.00")),
        ("Amount due: 1,234.56 dollars", Decimal("1234.56")),
        ("Amount due: USD 900", Decimal("900.00")),
        (
            "Amount due: one thousand two hundred fifty dollars and forty-two cents",
            Decimal("1250.42"),
        ),
    ],
)
def test_currency_shapes(text: str, expected: Decimal) -> None:
    page = page_from_text(text + "\n")
    amounts = _checked(extract_amounts(page), page)
    assert [f.normalized for f in amounts] == [expected]
    chosen = select_amount_due(amounts, page)
    assert chosen is not None and chosen.as_amount() == expected


def test_ungrouped_thousands_are_not_truncated() -> None:
    page = page_from_text("You owe $1980.00 in total.\n")
    amounts = extract_amounts(page)
    assert [f.raw_text for f in amounts] == ["$1980.00"]
    assert amounts[0].as_amount() == Decimal("1980.00")


def test_bare_numbers_are_not_money() -> None:
    page = page_from_text("Case number: 7204819352\nTax year: 2024\nCoverage 1247.63\n")
    assert extract_amounts(page) == []


def test_amount_cue_priority_and_window() -> None:
    page = page_from_text(
        "Past due balance: $100.00\n"
        "Proposed amount due: $2,473.00\n"
    )
    amounts = extract_amounts(page)
    chosen = select_amount_due(amounts, page)
    assert chosen is not None and chosen.as_amount() == Decimal("2473.00")

    far = page_from_text(
        "You owe the following, after we apply the credits described in the\n"
        "enclosed table, and after the review of your account is complete and\n"
        "the adjustments have been posted to your account: $2,473.00\n"
    )
    assert select_amount_due(extract_amounts(far), far) is None  # beyond 80 chars


@pytest.mark.parametrize(
    ("phrase", "expected"),
    [("one thousand two hundred fifty", 1250), ("forty-two", 42), ("nineteen", 19)],
)
def test_words_to_int(phrase: str, expected: int) -> None:
    assert words_to_int(phrase) == expected


@pytest.mark.parametrize("phrase", ["banana", "", "one banana"])
def test_words_to_int_refuses_what_it_cannot_parse(phrase: str) -> None:
    assert words_to_int(phrase) is None


# ---------------------------------------------------------------------------
# 5. Identifiers, SSN safety, routing checksum
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("name", FIXTURE_NAMES)
def test_sidecar_identifiers_are_found_verbatim(name: str) -> None:
    fixture = load_fixture(name)
    page = fixture.document.pages[0]
    facts = _checked(extract_identifiers(page), page)
    found = {(f.kind.value, f.raw_text) for f in facts}
    for expected in fixture.expected["identifiers"]:
        assert (expected["kind"], expected["raw_text"]) in found, f"{name}: {expected}"


def test_ssn_is_detected_and_masked() -> None:
    fixture = load_fixture("irs_cp2000")
    page = fixture.document.pages[0]
    ssns = [f for f in extract_identifiers(page) if f.kind is FactKind.SSN]
    assert len(ssns) == 1
    assert ssns[0].raw_text == "123-45-6789"       # provenance is verbatim
    assert ssns[0].normalized == "***-**-6789"     # what anyone may display
    assert_fact_spans_valid(ssns[0], page)


def test_ssa_claim_number_is_not_reported_as_an_ssn() -> None:
    fixture = load_fixture("ssa_overpayment")
    page = fixture.document.pages[0]
    facts = extract_identifiers(page)
    assert [f for f in facts if f.kind is FactKind.SSN] == []
    assert ("CASE_NUMBER", "987-65-4321A") in {(f.kind.value, f.raw_text) for f in facts}


@pytest.mark.parametrize(
    ("candidate", "valid"),
    [
        ("123-45-6789", True),
        ("000-45-6789", False),   # area 000
        ("666-45-6789", False),   # area 666
        ("987-65-4321", False),   # area 900-999
        ("123-00-6789", False),   # group 00
        ("123-45-0000", False),   # serial 0000
    ],
)
def test_ssn_validity_filter(candidate: str, valid: bool) -> None:
    assert is_valid_ssn(candidate) is valid
    page = page_from_text(f"Number: {candidate}\n")
    ssns = [f for f in extract_identifiers(page) if f.kind is FactKind.SSN]
    assert bool(ssns) is valid


def test_ssn_redaction_helpers_never_leak_digits() -> None:
    text = "SSN 123-45-6789 and claim 987-65-4321 on file"
    redacted = redact_ssns(text)
    assert "123-45-6789" not in redacted
    assert "987-65-4321" not in redacted  # redaction over-matches on purpose
    assert "***-**-6789" in redacted and "***-**-4321" in redacted
    assert mask_ssn("123-45-6789") == "***-**-6789"

    page = page_from_text("Social Security number: 123-45-6789\n")
    ssn = [f for f in extract_identifiers(page) if f.kind is FactKind.SSN][0]
    line = fact_log_line(ssn)
    assert "123-45-6789" not in line and "***-**-6789" in line

    other = _fact(FactKind.ADDRESS, "Social Security number: 123-45-6789", "x", page)
    assert "123-45-6789" not in fact_log_line(other)


@pytest.mark.parametrize(
    ("digits", "ok"),
    [
        ("021000021", True),    # JPMorgan Chase, New York
        ("011000015", True),    # Federal Reserve Bank of Boston
        ("121000358", True),    # Bank of America, San Francisco
        ("123456789", False),   # the classic fake
        ("021000022", False),   # one digit off a real one
        ("02100002", False),    # too short
        ("02100002x", False),   # not digits
    ],
)
def test_aba_checksum(digits: str, ok: bool) -> None:
    assert aba_checksum_ok(digits) is ok


def test_routing_number_needs_checksum_and_context() -> None:
    good = page_from_text("Enter your bank routing number 021000021 to continue.\n")
    facts = _checked(extract_identifiers(good), good)
    routing = [f for f in facts if f.kind is FactKind.ROUTING_NUMBER]
    assert [f.raw_text for f in routing] == ["021000021"]

    bad_checksum = page_from_text("Enter your bank routing number 123456789 to continue.\n")
    assert [f for f in extract_identifiers(bad_checksum) if f.kind is FactKind.ROUTING_NUMBER] == []

    no_context = page_from_text(
        "Reference 021000021 appears here with no banking words anywhere nearby,\n"
        "and this second line keeps the distance well past the eighty character\n"
        "window before the word appears: routing.\n"
    )
    assert [f for f in extract_identifiers(no_context) if f.kind is FactKind.ROUTING_NUMBER] == []


@pytest.mark.parametrize(
    ("text", "kind", "raw"),
    [
        ("Receipt number: IOE0912345678", FactKind.RECEIPT_NUMBER, "IOE0912345678"),
        ("Receipt number: WAC2190001234", FactKind.RECEIPT_NUMBER, "WAC2190001234"),
        ("A-Number: A215-887-449", FactKind.CASE_NUMBER, "A215-887-449"),
        ("Notice CP2000", FactKind.NOTICE_CODE, "CP2000"),
        ("Notice LT11", FactKind.NOTICE_CODE, "LT11"),
        ("Notice LTR 3219", FactKind.NOTICE_CODE, "LTR 3219"),
        ("Claim number: 987-65-4321A", FactKind.CASE_NUMBER, "987-65-4321A"),
        ("Account number: 0771034522", FactKind.ACCOUNT_NUMBER, "0771034522"),
        ("Reference number: 8552013377", FactKind.ACCOUNT_NUMBER, "8552013377"),
        ("Refund reference: REF-2026-88410", FactKind.ACCOUNT_NUMBER, "REF-2026-88410"),
        ("Renewal ID: OH-2026-448132", FactKind.CASE_NUMBER, "OH-2026-448132"),
        ("Case ID: IRS-CF-99031", FactKind.CASE_NUMBER, "IRS-CF-99031"),
        ("BNC number: 26T8134400921", FactKind.CASE_NUMBER, "26T8134400921"),
    ],
)
def test_identifier_shapes(text: str, kind: FactKind, raw: str) -> None:
    page = page_from_text(text + "\n")
    facts = _checked(extract_identifiers(page), page)
    assert (kind, raw) in {(f.kind, f.raw_text) for f in facts}


def test_notice_code_normalizes_without_the_internal_space() -> None:
    page = page_from_text("Notice LTR 3219\n")
    codes = [f for f in extract_identifiers(page) if f.kind is FactKind.NOTICE_CODE]
    assert codes[0].raw_text == "LTR 3219"
    assert codes[0].normalized == "LTR3219"


def test_a_number_normalizes_without_hyphens() -> None:
    page = page_from_text("A-Number: A215-887-449\n")
    a_numbers = [
        f for f in extract_identifiers(page)
        if f.kind is FactKind.CASE_NUMBER and f.raw_text.startswith("A2")
    ]
    assert a_numbers[0].normalized == "A215887449"


def test_labelled_id_only_matches_at_line_start() -> None:
    page = page_from_text("Original account: ending in 4407\n")
    assert extract_identifiers(page) == []


# ---------------------------------------------------------------------------
# 6. Phones, URLs, ZIPs, addresses
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("name", FIXTURE_NAMES)
def test_sidecar_phones_and_urls_are_a_subset(name: str) -> None:
    fixture = load_fixture(name)
    page = fixture.document.pages[0]
    phones = _checked(extract_phone_numbers(page), page)
    urls = _checked(extract_urls(page), page)
    assert set(fixture.expected["phones"]) <= {str(f.normalized) for f in phones}
    assert set(fixture.expected["urls"]) <= {str(f.normalized) for f in urls}


@pytest.mark.parametrize(
    ("text", "normalized"),
    [
        ("Call 1-800-829-8310 now", "+18008298310"),
        ("Call (800) 829-8310 now", "+18008298310"),
        ("Call 800.829.8310 now", "+18008298310"),
        ("Call +1 800 829 8310 now", "+18008298310"),
        ("Call 800-829-8310 now", "+18008298310"),
    ],
)
def test_phone_shapes(text: str, normalized: str) -> None:
    page = page_from_text(text + "\n")
    facts = _checked(extract_phone_numbers(page), page)
    assert [f.normalized for f in facts] == [normalized]


def test_phone_dedupes_by_normalized_value() -> None:
    fixture = load_fixture("scam_gift_card")
    page = fixture.document.pages[0]
    facts = extract_phone_numbers(page)
    assert [f.normalized for f in facts] == ["+18885550142"]  # printed twice


def test_url_trailing_punctuation_is_trimmed_from_the_span() -> None:
    fixture = load_fixture("collections_midland")
    page = fixture.document.pages[0]
    assert "www.midlandcredit.com," in page.text
    urls = _checked(extract_urls(page), page)
    assert [(f.raw_text, f.normalized) for f in urls] == [
        ("www.midlandcredit.com", "midlandcredit.com")
    ]


@pytest.mark.parametrize(
    ("text", "normalized"),
    [
        ("Pay at www.irs.gov/payments.", "irs.gov"),
        ("Visit https://irs-refund-gov.com and verify", "irs-refund-gov.com"),
        ("Renew online at ssp.benefits.ohio.gov, or by mail", "ssp.benefits.ohio.gov"),
        ("See http://WWW.COMED.COM/pay", "comed.com"),
    ],
)
def test_url_shapes(text: str, normalized: str) -> None:
    page = page_from_text(text + "\n")
    facts = _checked(extract_urls(page), page)
    assert [f.normalized for f in facts] == [normalized]


@pytest.mark.parametrize(
    "text",
    [
        "U.S. Department of Homeland Security",
        "Midland Credit Management, Inc. purchased your account",
        "Monday through Friday, 7 a.m. to 8 p.m. local time",
        "Section 6511(b) of the Internal Revenue Code",
    ],
)
def test_prose_is_not_mistaken_for_a_url(text: str) -> None:
    page = page_from_text(text + "\n")
    assert extract_urls(page) == []


def test_emails_are_extracted_and_lowercased() -> None:
    page = page_from_text("Write to Refunds@IRS-Refund-Gov.com for help.\n")
    facts = _checked(extract_emails(page), page)
    assert [(f.raw_text, f.normalized) for f in facts] == [
        ("Refunds@IRS-Refund-Gov.com", "refunds@irs-refund-gov.com")
    ]


def test_zip_requires_state_context_and_spans_five_digits() -> None:
    page = page_from_text("PO Box 802503\nCincinnati, OH 45280-2503\n")
    facts = _checked(extract_zip_codes(page), page)
    assert [(f.raw_text, f.normalized) for f in facts] == [("45280", "45280")]


def test_addresses_cover_the_letterhead_and_recipient_blocks() -> None:
    fixture = load_fixture("irs_cp2000")
    page = fixture.document.pages[0]
    facts = _checked(extract_addresses(page), page)
    assert [str(f.normalized) for f in facts] == [
        "PO Box 802503 Cincinnati, OH 45280-2503",
        "MARIA G TORRES 482 LINDEN AVE APT 3B COLUMBUS, OH 43215",
    ]


def test_address_prose_line_is_not_an_address() -> None:
    page = page_from_text("We reviewed your case, OH what a mess 12345 is not an address.\n")
    assert extract_addresses(page) == []


# ---------------------------------------------------------------------------
# 7. extract_all: provenance for every fact of every fixture
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("name", FIXTURE_NAMES)
def test_every_fact_of_every_fixture_has_valid_provenance(name: str) -> None:
    fixture = load_fixture(name)
    doc = fixture.document
    facts = extract_all(doc)
    assert facts, f"{name}: extracted nothing at all"
    for fact in facts:
        assert_fact_spans_valid(fact, doc.pages[fact.page_index])
        assert fact.extractor.startswith("extract.")
        assert fact.extractor.endswith("/v1")


@pytest.mark.parametrize("name", FIXTURE_NAMES)
def test_extract_all_orders_notice_date_first_then_position(name: str) -> None:
    doc = load_fixture(name).document
    facts = extract_all(doc)
    assert facts[0].kind is FactKind.NOTICE_DATE
    rest = facts[1:]
    keys = [(f.page_index, f.char_start) for f in rest]
    assert keys == sorted(keys)


def test_extract_all_covers_multiple_pages() -> None:
    doc = document_from_text(
        "Notice date: August 5, 2026\nAmount due: $10.00\n"
        "\f"
        "Page two\nAccount number: 0771034522\n"
    )
    facts = extract_all(doc)
    for fact in facts:
        assert_fact_spans_valid(fact, doc.pages[fact.page_index])
    assert {f.page_index for f in facts} == {0, 1}
    assert any(f.kind is FactKind.ACCOUNT_NUMBER and f.page_index == 1 for f in facts)


def test_extract_page_facts_is_sorted_by_position() -> None:
    page = load_fixture("utility_shutoff").document.pages[0]
    facts = _checked(extract_page_facts(page), page)
    assert [f.char_start for f in facts] == sorted(f.char_start for f in facts)


def test_no_ssn_fact_ever_carries_an_unmasked_normalized_value() -> None:
    for name in FIXTURE_NAMES:
        doc = load_fixture(name).document
        for fact in extract_all(doc):
            if fact.kind is FactKind.SSN:
                assert str(fact.normalized).startswith("***-**-")
                assert len(str(fact.normalized)) == 11


# ---------------------------------------------------------------------------
# 8. Geometry provenance (a fact points at the words it came from)
# ---------------------------------------------------------------------------


def test_fact_bbox_covers_the_words_it_was_read_from() -> None:
    page = page_from_text("Notice date: August 5, 2026\nAmount due: $2,473.00\n")
    notice = find_notice_date(page)
    assert notice is not None and notice.bbox is not None

    words = [w for line in page.lines for w in line.words]
    august = next(w for w in words if w.text == "August")
    year = next(w for w in words if w.text == "2026")
    assert notice.bbox.x0 == august.bbox.x0
    assert notice.bbox.x1 == year.bbox.x1
    assert notice.bbox.y0 == august.bbox.y0

    amount = extract_amounts(page)[0]
    assert amount.bbox is not None
    dollars = next(w for w in words if w.text == "$2,473.00")
    assert (amount.bbox.x0, amount.bbox.x1) == (dollars.bbox.x0, dollars.bbox.x1)
    assert amount.bbox.y0 > notice.bbox.y0  # second line sits lower on the page


def test_bbox_spans_a_wrapped_phrase_across_two_lines() -> None:
    page = page_from_text(
        "Notice date: August 3, 2026\n"
        "You must ask for reconsideration within 60 days of the\n"
        "date you receive this notice.\n"
    )
    relative = [
        f for f in extract_relative_deadlines(page) if f.kind is FactKind.RELATIVE_DEADLINE
    ][0]
    assert "\n" in relative.raw_text
    assert relative.bbox is not None
    assert relative.bbox.y1 - relative.bbox.y0 > 18.0  # taller than one line


def test_a_rejected_date_candidate_cannot_suppress_a_valid_one() -> None:
    page = page_from_text("Reply by 2/30/2026 or 9/4/2026 at the latest.\n")
    facts = _checked(extract_dates(page), page)
    assert [(f.raw_text, f.normalized) for f in facts] == [
        ("9/4/2026", dt.date(2026, 9, 4))
    ]


# ---------------------------------------------------------------------------
# Regressions: the notice-date anchor, deadline phrasings, and amount-due
# selection each shipped a confidently wrong number on ordinary official mail.
# ---------------------------------------------------------------------------

_COMED_HEADER = (
    "ComEd\n"
    "An Exelon Company\n"
    "PO Box 6111\n"
    "Carol Stream, IL 60197-6111\n"
    "\n"
    "{header}\n"
    "Account number: 4519882311\n"
    "\n"
    "MARIA SANTOS\n"
    "812 W 18TH ST\n"
    "CHICAGO, IL 60608\n"
    "\n"
    "You must pay within 21 days of the date of this bill or service may be\n"
    "interrupted. Amount due: $412.87.\n"
)


def _deadline_for(text: str):
    doc = document_from_text(text)
    facts = extract_all(doc)
    return primary_deadline(compute_deadlines(doc, facts)), facts


def test_bill_date_label_is_recognized_as_the_notice_date() -> None:
    """'Bill date:' / 'Statement date:' label the notice date just as plainly
    as 'Notice date:'; missing them sent the anchor to whatever date appeared
    first in the header."""
    deadline, facts = _deadline_for(
        _COMED_HEADER.format(
            header=(
                "Budget billing plan period: September 1, 2026 to August 31, 2027\n"
                "Bill date: August 18, 2026"
            )
        )
    )
    notice = next(f for f in facts if f.kind is FactKind.NOTICE_DATE)
    assert notice.as_date() == dt.date(2026, 8, 18)
    assert not notice_date_was_inferred(notice)
    assert deadline is not None
    assert deadline.due_date == dt.date(2026, 9, 8)  # 18 Aug + 21


def test_two_unlabelled_header_dates_anchor_nothing() -> None:
    """With no label and two candidate dates there is no defensible anchor,
    so no deadline is computed at all -- rather than one that is 14 days late
    with a provenance line that makes the guess look verified."""
    deadline, facts = _deadline_for(
        _COMED_HEADER.format(
            header=(
                "Budget billing plan period: September 1, 2026 to August 31, 2027\n"
                "August 18, 2026"
            )
        )
    )
    assert not [f for f in facts if f.kind is FactKind.NOTICE_DATE]
    assert deadline is None


def test_single_unlabelled_header_date_anchors_but_says_it_was_inferred() -> None:
    deadline, facts = _deadline_for(
        "Midland Credit Management, Inc.\n"
        "PO Box 301030\n"
        "Los Angeles, CA 90030-1030\n"
        "\n"
        "August 8, 2026\n"
        "\n"
        "Reference number: 8552013377\n"
        "\n"
        "You must respond within 30 days of the date of this notice.\n"
    )
    notice = next(f for f in facts if f.kind is FactKind.NOTICE_DATE)
    assert notice_date_was_inferred(notice)
    assert deadline is not None and deadline.due_date == dt.date(2026, 9, 7)
    assert "no notice date was labelled" in deadline.computation


_MEDICAID_HEADER = (
    "Ohio Department of Medicaid\n"
    "PO Box 183017\n"
    "Columbus, OH 43218-3017\n"
    "\n"
    "Notice date: August 15, 2026\n"
    "Case number: 7204819352\n"
    "\n"
    "It is time to renew your Medicaid coverage\n"
    "\n"
    "{body}\n"
)


def test_you_have_n_days_from_the_date_of_this_notice_is_a_deadline() -> None:
    """The commonest phrasing in American benefits mail, previously unmatched:
    the card came out with no deadline section at all."""
    deadline, _ = _deadline_for(
        _MEDICAID_HEADER.format(
            body=(
                "You have 30 days from the date of this notice to return the\n"
                "enclosed renewal form."
            )
        )
    )
    assert deadline is not None
    assert deadline.due_date == dt.date(2026, 9, 14)


def test_business_days_are_reported_rather_than_silently_dropped() -> None:
    text = _MEDICAID_HEADER.format(
        body="You must respond within 30 business days of the date of this notice."
    )
    doc = document_from_text(text)
    facts = extract_all(doc)
    assert primary_deadline(compute_deadlines(doc, facts)) is None
    notes = uncomputable_windows(doc, facts)
    assert len(notes) == 1
    assert "30 business days" in notes[0]
    assert "August 15, 2026" in notes[0]
    assert "count the working days" in notes[0]


def test_anchorless_within_n_days_still_yields_nothing() -> None:
    """Documented gap, re-pinned: there is no defensible date to count from."""
    deadline, _ = _deadline_for(
        _MEDICAID_HEADER.format(
            body="Your renewal form must be returned to us within 30 days."
        )
    )
    assert deadline is None


def test_amount_due_to_is_a_preposition_not_a_label() -> None:
    page = page_from_text(
        "Your new monthly benefit amount due to the cost-of-living adjustment\n"
        "is $1,847.00 starting in January. You must repay this overpayment of\n"
        "$312.50 within 30 days of the date of this notice.\n"
    )
    chosen = select_amount_due(extract_amounts(page), page)
    assert chosen is not None
    assert chosen.as_amount() == Decimal("312.50")


def test_amount_due_window_does_not_cross_a_line_break() -> None:
    page = page_from_text(
        "Your current balance is shown on the enclosed statement.\n"
        "We have already credited the payment of $4,500.00 you sent in July.\n"
        "\n"
        "The remaining debt of $237.15 must be paid by September 7, 2026.\n"
    )
    chosen = select_amount_due(extract_amounts(page), page)
    assert chosen is not None
    assert chosen.as_amount() == Decimal("237.15")


def test_a_credited_payment_in_the_same_sentence_is_not_the_amount_due() -> None:
    page = page_from_text(
        "Amount due: we have already credited the payment of $4,500.00, so the\n"
        "balance owed is $237.15.\n"
    )
    chosen = select_amount_due(extract_amounts(page), page)
    assert chosen is not None
    assert chosen.as_amount() == Decimal("237.15")
