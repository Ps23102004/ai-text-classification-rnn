"""M2 tests: sender registry, identification, and the scam rules engine.

Offline, deterministic, no model, no network. The PHONE/URL/ZIP facts the scam
rules consume are built here from each fixture's sidecar and the letter text
(SPEC M2 test 5 explicitly allows this) so these tests do not depend on M3,
which is being written in parallel. Every fact built here is checked with
``mailroom.testing.assert_fact_spans_valid``.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Sequence

import pytest

from mailroom import testing as H
from mailroom.extract import extract_all
from mailroom.sender import (
    ALIAS_TOKEN_STOPWORDS,
    LEGITIMATE_MIN_CONFIDENCE,
    LIKELY_SCAM_SCORE,
    REGISTRY_COVERAGE_SIGNALS,
    analyze_host,
    assess_scam,
    brand_label,
    detect_payment_demands,
    homoglyph_skeleton,
    identify_sender,
    is_official_domain,
    load_registry,
    normalize_host,
    normalize_phone,
    zip_prefix_matches,
)
from mailroom.types import (
    Document,
    ExtractedFact,
    FactKind,
    OcrPage,
    PaymentMethod,
    RegistryError,
    ScamSignalCode,
    ScamVerdict,
    Sender,
)

SEEDED_IDS = {
    "us-irs",
    "us-ssa",
    "us-uscis",
    "us-oh-medicaid",
    "us-midland-credit",
    "us-comed",
}

LEGIT_FIXTURES = [
    "collections_midland",
    "irs_cp2000",
    "medicaid_redetermination",
    "ssa_overpayment",
    "uscis_rfe",
    "utility_shutoff",
]
SCAM_FIXTURES = ["scam_gift_card", "scam_lookalike_domain"]
ALL_FIXTURES = sorted(LEGIT_FIXTURES + SCAM_FIXTURES)

# Same shape as M3's ZIP rule; used only to build test facts.
_ZIP_RE = re.compile(r"\b[A-Z]{2}\s+(\d{5})(?:-\d{4})?\b")
_ZIP_HEADER_LINES = 20
_EXTRACTOR = "test.contact_facts/v1"


@pytest.fixture(scope="module")
def registry() -> list[Sender]:
    return load_registry()


# ---------------------------------------------------------------------------
# test helpers: build the PHONE / URL / ZIP facts the scam rules consume
# ---------------------------------------------------------------------------


def _fact(page: OcrPage, kind: FactKind, raw: str, normalized: str, start: int) -> ExtractedFact:
    fact = ExtractedFact(
        kind=kind,
        raw_text=raw,
        normalized=normalized,
        page_index=page.page_index,
        char_start=start,
        char_end=start + len(raw),
        extractor=_EXTRACTOR,
    )
    H.assert_fact_spans_valid(fact, page)
    return fact


def build_contact_facts(fx: H.FixtureLetter) -> list[ExtractedFact]:
    """PHONE/URL/ZIP facts for one fixture, located in the real letter text."""
    page = fx.document.pages[0]
    text = page.text
    facts: list[ExtractedFact] = []

    for phone in fx.expected["phones"]:
        digits = phone[2:]
        # Mirror M3's phone regex closely enough that raw_text looks real:
        # keep the printed "1-" country prefix when the letter has one.
        body = r"[-. ()]*".join(digits)
        match = re.search(r"(?<!\d)(?:1[-. ])?" + body + r"(?!\d)", text)
        assert match is not None, f"{fx.name}: phone {phone} not printed in the letter"
        facts.append(_fact(page, FactKind.PHONE, match.group(0), phone, match.start()))

    for host in fx.expected["urls"]:
        printed = host if host in text else f"www.{host}"
        start = text.find(printed)
        assert start >= 0, f"{fx.name}: url {host} not printed in the letter"
        facts.append(_fact(page, FactKind.URL, printed, host, start))

    line_spans = page.line_spans()
    cutoff = line_spans[min(_ZIP_HEADER_LINES, len(line_spans)) - 1][1]
    for match in _ZIP_RE.finditer(text[: cutoff + 1]):
        facts.append(
            _fact(page, FactKind.ZIP_CODE, match.group(1), match.group(1), match.start(1))
        )
    return facts


def _doc(*lines: str) -> Document:
    """Build a one-page synthetic letter from literal lines."""
    return H.document_from_text("\n".join(lines), source=Path("synthetic.txt"))


def _codes(assessment) -> set[str]:
    return {signal.code.value for signal in assessment.signals}


def _assess(doc: Document, registry: Sequence[Sender], facts: Sequence[ExtractedFact] = ()):
    return assess_scam(doc, list(facts), identify_sender(doc, registry), registry)


# ---------------------------------------------------------------------------
# 1. registry
# ---------------------------------------------------------------------------


def test_load_registry_parses_bundled_file(registry: list[Sender]) -> None:
    assert len(registry) >= 30, "registry must ship at least 30 real senders"
    assert len(registry) <= 60
    ids = [s.id for s in registry]
    assert len(ids) == len(set(ids)), "duplicate sender ids"
    assert SEEDED_IDS <= set(ids), "seeded entries must survive the extension"


def test_seeded_entries_are_unmodified(registry_path: Path) -> None:
    """M2 may add entries and values; it may not remove or rename them."""
    data = json.loads(registry_path.read_text(encoding="utf-8"))
    by_id = {entry["id"]: entry for entry in data["senders"]}
    irs = by_id["us-irs"]
    assert irs["display_name"] == "Internal Revenue Service"
    assert "irs.gov" in irs["official_domains"]
    assert "+18008291040" in irs["phone_numbers"]
    assert "CP2000" in irs["known_notice_codes"]
    assert "45280" in irs["official_return_zips"]
    comed = by_id["us-comed"]
    assert comed["display_name"] == "Commonwealth Edison Company"
    assert "60197" in comed["official_return_zips"]


def test_registry_covers_the_required_categories(registry: list[Sender]) -> None:
    kinds: dict[str, int] = {}
    for sender in registry:
        kinds[sender.agency_kind.value] = kinds.get(sender.agency_kind.value, 0) + 1
    assert kinds.get("COLLECTIONS", 0) >= 6
    assert kinds.get("UTILITY", 0) >= 6
    assert kinds.get("FEDERAL", 0) >= 6
    ids = {s.id for s in registry}
    assert "us-usps" in ids
    assert "us-cms" in ids
    assert "us-ed-fsa" in ids
    # 8-10 state Medicaid / health agencies, one per required state
    for state in ("oh", "ca", "tx", "ny", "fl", "il", "pa", "ga", "nc", "mi"):
        assert any(s.id.startswith(f"us-{state}-") for s in registry), state


def test_no_legitimate_sender_accepts_a_scam_payment_channel(registry: list[Sender]) -> None:
    """The whole payment-mismatch rule rests on this invariant."""
    forbidden = {
        PaymentMethod.GIFT_CARD,
        PaymentMethod.WIRE_TRANSFER,
        PaymentMethod.CRYPTOCURRENCY,
        PaymentMethod.PREPAID_CARD,
    }
    for sender in registry:
        assert not forbidden & set(sender.accepted_payment_methods), sender.id


def test_registry_field_hygiene(registry: list[Sender]) -> None:
    """Every stored value is well formed; unknown facts are empty, not invented."""
    for sender in registry:
        assert re.fullmatch(r"[a-z0-9][a-z0-9-]*", sender.id), sender.id
        assert sender.display_name.strip()
        assert sender.letterhead_patterns, f"{sender.id}: needs a letterhead pattern"
        for pattern in sender.letterhead_patterns:
            re.compile(pattern)
        for domain in sender.official_domains:
            assert domain == domain.lower()
            assert "." in domain and "/" not in domain, domain
        for phone in sender.phone_numbers:
            assert re.fullmatch(r"\+1\d{10}", phone), f"{sender.id}: {phone}"
        for zip_code in sender.official_return_zips:
            assert re.fullmatch(r"\d{3,5}", zip_code), f"{sender.id}: {zip_code}"


def test_load_registry_rejects_bad_files(tmp_path: Path) -> None:
    missing = tmp_path / "nope.json"
    with pytest.raises(RegistryError, match="cannot read"):
        load_registry(missing)

    not_json = tmp_path / "bad.json"
    not_json.write_text("{not json", encoding="utf-8")
    with pytest.raises(RegistryError, match="not valid JSON"):
        load_registry(not_json)

    no_list = tmp_path / "nolist.json"
    no_list.write_text(json.dumps({"schema_version": 1}), encoding="utf-8")
    with pytest.raises(RegistryError, match="no 'senders' list"):
        load_registry(no_list)

    entry = {"id": "x", "display_name": "X", "agency_kind": "FEDERAL"}
    dupes = tmp_path / "dupes.json"
    dupes.write_text(json.dumps({"senders": [entry, dict(entry)]}), encoding="utf-8")
    with pytest.raises(RegistryError, match="duplicate sender id"):
        load_registry(dupes)

    bad_kind = tmp_path / "kind.json"
    bad_kind.write_text(
        json.dumps({"senders": [{"id": "x", "display_name": "X", "agency_kind": "NOPE"}]}),
        encoding="utf-8",
    )
    with pytest.raises(RegistryError, match="bad registry entry"):
        load_registry(bad_kind)

    bad_regex = tmp_path / "regex.json"
    bad_regex.write_text(
        json.dumps(
            {"senders": [dict(entry, letterhead_patterns=["(unclosed"])]}
        ),
        encoding="utf-8",
    )
    with pytest.raises(RegistryError, match="invalid letterhead pattern"):
        load_registry(bad_regex)

    empty = tmp_path / "empty.json"
    empty.write_text(json.dumps({"senders": []}), encoding="utf-8")
    with pytest.raises(RegistryError, match="is empty"):
        load_registry(empty)


# ---------------------------------------------------------------------------
# 2. identification
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("name", LEGIT_FIXTURES)
def test_identify_sender_on_legit_fixtures(name: str, registry: list[Sender]) -> None:
    fx = H.load_fixture(name)
    match = identify_sender(fx.document, registry)
    assert match is not None, f"{name}: no sender matched"
    assert match.sender.id == fx.expected["sender_id"]
    assert match.confidence >= 0.8
    assert match.evidence and all(e.strip() for e in match.evidence)


def test_identification_reports_the_claim_not_legitimacy(registry: list[Sender]) -> None:
    """The gift-card scam prints an IRS letterhead, so it identifies as us-irs."""
    fx = H.load_fixture("scam_gift_card")
    match = identify_sender(fx.document, registry)
    assert match is not None
    assert match.sender.id == "us-irs"
    assert match.confidence == pytest.approx(0.95)
    assert any("letterhead pattern" in e for e in match.evidence)


def test_alias_match_scores_below_letterhead(registry: list[Sender]) -> None:
    fx = H.load_fixture("scam_lookalike_domain")
    match = identify_sender(fx.document, registry)
    assert match is not None
    assert match.sender.id == "us-irs"
    assert match.confidence == pytest.approx(0.80)
    assert any('alias "IRS"' in e for e in match.evidence)


def test_boosts_are_additive_and_capped(registry: list[Sender]) -> None:
    letterhead_only = _doc("Commonwealth Edison Company", "PO Box 1", "Nowhere, ZZ 99999")
    plus_phone = _doc(
        "Commonwealth Edison Company", "PO Box 1", "Nowhere, ZZ 99999", "Call 1-800-334-7661."
    )
    plus_zip = _doc(
        "Commonwealth Edison Company",
        "PO Box 6111",
        "Carol Stream, IL 60197-6111",
        "Call 1-800-334-7661.",
    )
    assert identify_sender(letterhead_only, registry).confidence == pytest.approx(0.95)
    assert identify_sender(plus_phone, registry).confidence == pytest.approx(0.98)
    # 0.95 + 0.03 + 0.02 would be 1.00; the cap holds it at 0.99.
    assert identify_sender(plus_zip, registry).confidence == pytest.approx(0.99)


def test_fuzzy_tiers_and_no_match_floor() -> None:
    tiny = [
        Sender.from_dict(
            {
                "id": "zz-swrd",
                "display_name": "Springfield Water Reclamation District",
                "agency_kind": "UTILITY",
            }
        )
    ]
    exact = _doc("Springfield Water Reclamation District", "Billing Office")
    near = _doc("Springfield Water Reclamation Bureau", "Billing Office")
    unrelated = _doc("Pinecrest Neighborhood Association", "Billing Office")

    assert identify_sender(exact, tiny).confidence == pytest.approx(0.85)
    assert identify_sender(near, tiny).confidence == pytest.approx(0.70)
    assert identify_sender(unrelated, tiny) is None


def test_ties_break_by_sender_id_ascending() -> None:
    shared = {
        "agency_kind": "STATE",
        "letterhead_patterns": [r"(?i)\bacme benefits office\b"],
    }
    tiny = [
        Sender.from_dict(dict(shared, id="zz-second", display_name="Second Claimant")),
        Sender.from_dict(dict(shared, id="aa-first", display_name="First Claimant")),
    ]
    doc = _doc("ACME BENEFITS OFFICE", "PO Box 4")
    match = identify_sender(doc, tiny)
    assert match is not None and match.sender.id == "aa-first"


def test_unknown_sender_returns_none_and_defaults_to_unverified(
    registry: list[Sender],
) -> None:
    doc = _doc(
        "Pinecrest Neighborhood Association",
        "1420 Cypress Lane",
        "Dayton, OH 45402",
        "",
        "Your annual dues of $85.00 are payable by check.",
    )
    assert identify_sender(doc, registry) is None
    assessment = _assess(doc, registry)
    assert assessment.verdict is ScamVerdict.UNVERIFIED
    assert ScamSignalCode.UNKNOWN_SENDER.value in _codes(assessment)
    assert assessment.score == 1


def test_identify_sender_handles_an_empty_document(registry: list[Sender]) -> None:
    empty = Document(source_path=Path("empty.txt"), pages=[])
    assert identify_sender(empty, registry) is None


# ---------------------------------------------------------------------------
# 3-6. the scam engine against the fixtures
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("name", LEGIT_FIXTURES)
def test_legit_fixtures_score_zero(name: str, registry: list[Sender]) -> None:
    fx = H.load_fixture(name)
    facts = build_contact_facts(fx)
    match = identify_sender(fx.document, registry)
    assessment = assess_scam(fx.document, facts, match, registry)
    assert assessment.signals == [], f"{name}: unexpected signals {_codes(assessment)}"
    assert assessment.score == 0
    assert assessment.verdict is ScamVerdict.LIKELY_LEGITIMATE


def test_gift_card_scam(registry: list[Sender]) -> None:
    fx = H.load_fixture("scam_gift_card")
    facts = build_contact_facts(fx)
    match = identify_sender(fx.document, registry)
    assert match is not None and match.sender.id == "us-irs"

    assessment = assess_scam(fx.document, facts, match, registry)
    assert assessment.verdict is ScamVerdict.LIKELY_SCAM
    assert set(fx.expected["scam_signals"]) <= _codes(assessment)
    assert assessment.score >= LIKELY_SCAM_SCORE
    # a matching letterhead must NOT suppress anything
    assert match.confidence >= LEGITIMATE_MIN_CONFIDENCE
    gift = next(s for s in assessment.signals if s.code is ScamSignalCode.GIFT_CARD_DEMAND)
    assert "gift card" in gift.evidence[0].lower()
    assert "gift card" in gift.explanation.lower()
    payment = next(
        s for s in assessment.signals if s.code is ScamSignalCode.PAYMENT_METHOD_MISMATCH
    )
    assert "Internal Revenue Service" in payment.explanation
    phone = next(s for s in assessment.signals if s.code is ScamSignalCode.PHONE_MISMATCH)
    assert "1-888-555-0142" in phone.explanation
    assert "+18008291040" in phone.evidence[0]


def test_lookalike_domain_scam(registry: list[Sender]) -> None:
    fx = H.load_fixture("scam_lookalike_domain")
    facts = build_contact_facts(fx)
    assessment = assess_scam(fx.document, facts, identify_sender(fx.document, registry), registry)

    assert assessment.verdict is ScamVerdict.LIKELY_SCAM
    codes = _codes(assessment)
    assert set(fx.expected["scam_signals"]) <= codes
    assert ScamSignalCode.LOOKALIKE_DOMAIN.value in codes
    assert ScamSignalCode.SENSITIVE_INFO_REQUEST.value in codes

    lookalike = next(s for s in assessment.signals if s.code is ScamSignalCode.LOOKALIKE_DOMAIN)
    assert any("irs-refund-gov.com" in e for e in lookalike.evidence)
    assert "irs-refund-gov.com" in lookalike.explanation
    # NON_OFFICIAL_DOMAIN must not double-count the same host
    assert ScamSignalCode.NON_OFFICIAL_DOMAIN.value not in codes

    sensitive = next(
        s for s in assessment.signals if s.code is ScamSignalCode.SENSITIVE_INFO_REQUEST
    )
    assert "Social Security number" in sensitive.evidence[0]


def test_disconnection_notice_is_not_a_threat(registry: list[Sender]) -> None:
    fx = H.load_fixture("utility_shutoff")
    assessment = assess_scam(
        fx.document,
        build_contact_facts(fx),
        identify_sender(fx.document, registry),
        registry,
    )
    assert ScamSignalCode.THREAT_LANGUAGE.value not in _codes(assessment)
    assert "disconnection" in fx.document.text.lower()


def test_thirty_day_window_is_not_pressure(registry: list[Sender]) -> None:
    fx = H.load_fixture("medicaid_redetermination")
    assessment = assess_scam(
        fx.document,
        build_contact_facts(fx),
        identify_sender(fx.document, registry),
        registry,
    )
    assert ScamSignalCode.PRESSURE_DEADLINE.value not in _codes(assessment)
    assert "within 30 days" in fx.document.text


@pytest.mark.parametrize("name", ALL_FIXTURES)
def test_assessment_is_deterministic(name: str, registry: list[Sender]) -> None:
    fx = H.load_fixture(name)
    facts = build_contact_facts(fx)
    match = identify_sender(fx.document, registry)
    first = assess_scam(fx.document, facts, match, registry)
    second = assess_scam(fx.document, facts, match, registry)
    assert first == second


@pytest.mark.parametrize("name", ALL_FIXTURES)
def test_every_signal_is_explained_and_evidenced(name: str, registry: list[Sender]) -> None:
    fx = H.load_fixture(name)
    assessment = assess_scam(
        fx.document,
        build_contact_facts(fx),
        identify_sender(fx.document, registry),
        registry,
    )
    for signal in assessment.signals:
        assert signal.explanation.endswith((".", "!")), signal.code
        assert len(signal.explanation) > 40
        assert signal.evidence, signal.code
        assert signal.explanation.isascii(), signal.code


# ---------------------------------------------------------------------------
# individual rules, on synthetic letters
# ---------------------------------------------------------------------------


def test_wire_and_crypto_demands_fire(registry: list[Sender]) -> None:
    doc = _doc(
        "Commonwealth Edison Company",
        "PO Box 6111",
        "Carol Stream, IL 60197-6111",
        "",
        "Send the balance today by wire transfer through Western Union, or",
        "pay in Bitcoin to the wallet below.",
    )
    assessment = _assess(doc, registry)
    codes = _codes(assessment)
    assert ScamSignalCode.WIRE_OR_CRYPTO_DEMAND.value in codes
    assert ScamSignalCode.PAYMENT_METHOD_MISMATCH.value in codes
    assert assessment.verdict is ScamVerdict.LIKELY_SCAM


def test_prepaid_card_demand_is_a_payment_mismatch(registry: list[Sender]) -> None:
    doc = _doc(
        "Commonwealth Edison Company",
        "PO Box 6111",
        "Carol Stream, IL 60197-6111",
        "",
        "Load a prepaid debit card and read us the number.",
    )
    assessment = _assess(doc, registry)
    assert ScamSignalCode.PAYMENT_METHOD_MISMATCH.value in _codes(assessment)
    # prepaid cards have no HIGH rule of their own, so this alone is UNVERIFIED
    assert assessment.verdict is ScamVerdict.UNVERIFIED


def test_check_payment_is_never_a_payment_mismatch(registry: list[Sender]) -> None:
    doc = _doc(
        "Commonwealth Edison Company",
        "PO Box 6111",
        "Carol Stream, IL 60197-6111",
        "",
        "Make your check or money order payable to ComEd.",
    )
    assessment = _assess(doc, registry)
    assert assessment.signals == []
    assert assessment.verdict is ScamVerdict.LIKELY_LEGITIMATE


def test_detect_payment_demands_maps_each_channel() -> None:
    demands = detect_payment_demands(
        "Pay by gift card, wire transfer, Bitcoin, or a prepaid debit card."
    )
    assert set(demands) == {
        PaymentMethod.GIFT_CARD,
        PaymentMethod.WIRE_TRANSFER,
        PaymentMethod.CRYPTOCURRENCY,
        PaymentMethod.PREPAID_CARD,
    }
    assert detect_payment_demands("Make your check payable to the Treasury.") == {}


def test_two_medium_signals_reach_the_scam_threshold(registry: list[Sender]) -> None:
    doc = _doc(
        "Commonwealth Edison Company",
        "PO Box 6111",
        "Carol Stream, IL 60197-6111",
        "",
        "You must respond within 5 days or a warrant will be issued.",
    )
    assessment = _assess(doc, registry)
    assert _codes(assessment) == {
        ScamSignalCode.PRESSURE_DEADLINE.value,
        ScamSignalCode.THREAT_LANGUAGE.value,
    }
    assert assessment.score == 4
    assert assessment.verdict is ScamVerdict.LIKELY_SCAM


def test_one_medium_signal_lands_in_unverified(registry: list[Sender]) -> None:
    doc = _doc(
        "Commonwealth Edison Company",
        "PO Box 6111",
        "Carol Stream, IL 60197-6111",
        "",
        "You must respond within 5 days to keep your service.",
    )
    assessment = _assess(doc, registry)
    assert _codes(assessment) == {ScamSignalCode.PRESSURE_DEADLINE.value}
    assert assessment.score == 2
    assert assessment.verdict is ScamVerdict.UNVERIFIED


def test_pressure_rule_ignores_long_windows(registry: list[Sender]) -> None:
    doc = _doc(
        "Commonwealth Edison Company",
        "Carol Stream, IL 60197-6111",
        "",
        "Return the form within 30 days. Keep pay stubs for the last 30 days.",
        "You may request a hearing within 90 days of this notice.",
    )
    assert _codes(_assess(doc, registry)) == set()


def test_threat_rule_ignores_lookalike_words(registry: list[Sender]) -> None:
    doc = _doc(
        "Commonwealth Edison Company",
        "Carol Stream, IL 60197-6111",
        "",
        "Your appliance warranty covers this repair. Service may be",
        "disconnected on September 2, 2026 if the balance is unpaid.",
    )
    assert ScamSignalCode.THREAT_LANGUAGE.value not in _codes(_assess(doc, registry))


def test_sensitive_info_rule_needs_both_halves(registry: list[Sender]) -> None:
    """'Contact Center' contains the letters 'enter'; that must not count."""
    only_ssn = _doc(
        "U.S. Citizenship and Immigration Services",
        "PO Box 648004",
        "Lee's Summit, MO 64064",
        "",
        "Call the USCIS Contact Center and have your Social Security number",
        "ready when you call.",
    )
    assert ScamSignalCode.SENSITIVE_INFO_REQUEST.value not in _codes(_assess(only_ssn, registry))

    both = _doc(
        "U.S. Citizenship and Immigration Services",
        "PO Box 648004",
        "Lee's Summit, MO 64064",
        "",
        "Please confirm your full Social Security number and send your bank",
        "account number and bank routing number.",
    )
    assert ScamSignalCode.SENSITIVE_INFO_REQUEST.value in _codes(_assess(both, registry))


def test_phone_and_zip_mismatch_rules(registry: list[Sender]) -> None:
    fx = H.load_fixture("irs_cp2000")
    page = fx.document.pages[0]
    text = page.text

    wrong_phone_start = text.index("1-800-829-8310")
    wrong_phone = _fact(
        page, FactKind.PHONE, "1-800-829-8310", "+15005550123", wrong_phone_start
    )
    wrong_zip_start = text.index("45280")
    wrong_zip = _fact(page, FactKind.ZIP_CODE, "45280", "10001", wrong_zip_start)

    match = identify_sender(fx.document, registry)
    assessment = assess_scam(fx.document, [wrong_phone, wrong_zip], match, registry)
    codes = _codes(assessment)
    assert ScamSignalCode.PHONE_MISMATCH.value in codes
    assert ScamSignalCode.RETURN_ZIP_MISMATCH.value in codes
    # Both signals fire, and the score reaches the LIKELY_SCAM number -- but
    # BOTH are registry-coverage rules, and a gap in our list of eight IRS
    # ZIPs and four IRS phone numbers is not evidence that a letter is
    # fraudulent. The ceiling for registry mismatches alone is UNVERIFIED.
    assert assessment.score >= LIKELY_SCAM_SCORE
    assert assessment.verdict is ScamVerdict.UNVERIFIED


def test_registry_gaps_alone_never_produce_a_scam_verdict(registry: list[Sender]) -> None:
    """A genuine Ohio Medicaid redetermination mailed by the county office:
    real letterhead, the county's own phone number, the county's PO box. Both
    the phone and the ZIP are absent from the bundled registry. Calling this
    letter a scam replaces every instruction to return the renewal form with
    "do not pay, call, or share information using this letter" -- and the
    reader loses coverage. That is the worst output this product can produce.
    """
    doc = _doc(
        "Ohio Department of Medicaid",
        "Cuyahoga County Division of Job and Family Services",
        "PO Box 93318",
        "Cleveland, OH 44101",
        "",
        "Notice date: August 15, 2026",
        "",
        "Please complete and return the enclosed renewal form within 30 days",
        "of the date of this notice. If you have questions, call 216-987-7000.",
    )
    facts = extract_all(doc)
    match = identify_sender(doc, registry)
    assessment = assess_scam(doc, facts, match, registry)
    assert assessment.verdict is not ScamVerdict.LIKELY_SCAM
    assert set(_codes(assessment)) <= {
        c.value for c in REGISTRY_COVERAGE_SIGNALS
    } | {ScamSignalCode.UNKNOWN_SENDER.value}


def test_within_ten_days_is_ordinary_official_language(registry: list[Sender]) -> None:
    """The real IRS CP504 says "You must pay within 10 days of the date of
    this notice". That is a collection notice, not manufactured urgency."""
    doc = _doc(
        "Internal Revenue Service",
        "PO Box 219236",
        "Kansas City, MO 64999",
        "",
        "Notice date: August 5, 2026",
        "",
        "You must pay within 10 days of the date of this notice.",
        "Call 1-800-829-8374 with questions.",
    )
    facts = extract_all(doc)
    assessment = assess_scam(doc, facts, identify_sender(doc, registry), registry)
    assert ScamSignalCode.PRESSURE_DEADLINE.value not in _codes(assessment)
    assert assessment.verdict is not ScamVerdict.LIKELY_SCAM


def test_a_real_content_signal_still_produces_a_scam_verdict(registry: list[Sender]) -> None:
    """The guard must not blunt the engine: one HIGH content rule is still
    decisive, and a threat plus a 48-hour window still crosses the line."""
    doc = _doc(
        "Internal Revenue Service",
        "PO Box 219236",
        "Kansas City, MO 64999",
        "",
        "A warrant for your arrest has been issued. Your tax debt must be",
        "settled within 48 hours of this notice.",
    )
    facts = extract_all(doc)
    assessment = assess_scam(doc, facts, identify_sender(doc, registry), registry)
    assert assessment.verdict is ScamVerdict.LIKELY_SCAM


def test_the_recipients_own_zip_is_not_a_return_address(registry: list[Sender]) -> None:
    """RETURN_ZIP_MISMATCH must read the letterhead block only. The recipient
    block below it carries the READER's ZIP, which belongs to nobody's
    registry entry and used to be reported as "the return address at the top
    of this letter"."""
    doc = _doc(
        "Internal Revenue Service",
        "AUR CORR 5-E08-113",
        "Philadelphia, PA 19255",
        "",
        "MARIA SANTOS",
        "812 W 18TH ST",
        "LOWELL, MA 01852",
        "",
        "This is a notice about your 2024 tax return.",
    )
    facts = extract_all(doc)
    assessment = assess_scam(doc, facts, identify_sender(doc, registry), registry)
    zip_signals = [
        s for s in assessment.signals
        if s.code is ScamSignalCode.RETURN_ZIP_MISMATCH
    ]
    for signal in zip_signals:
        assert "01852" not in " ".join(signal.evidence)


def test_scam_evidence_never_carries_a_social_security_number(registry: list[Sender]) -> None:
    """Evidence strings are rendered verbatim on the printable card."""
    doc = _doc(
        "Internal Revenue Service",
        "PO Box 219236",
        "Kansas City, MO 64999",
        "",
        "Taxpayer Identification 546-22-9187 is subject to seizure of assets.",
        "Amount due: $2,473.00. Respond within 48 hours.",
    )
    facts = extract_all(doc)
    assessment = assess_scam(doc, facts, identify_sender(doc, registry), registry)
    quoted = " ".join(e for s in assessment.signals for e in s.evidence)
    assert "546-22-9187" not in quoted
    assert re.search(r"\d{3}-\d{2}-\d{4}", quoted) is None
    assert "***-**-9187" in quoted  # redacted, not deleted: the quote still reads


def test_zip_rule_ignores_zips_below_the_header(registry: list[Sender]) -> None:
    """A ZIP printed deep in the body is not a return address."""
    lines = ["Internal Revenue Service", "PO Box 802503"]
    lines += [f"Paragraph {i} of the notice text." for i in range(25)]
    lines += ["Mail the form to our office in Ogden, ZZ 99999."]
    doc = _doc(*lines)
    page = doc.pages[0]
    start = page.text.index("99999")
    zip_fact = _fact(page, FactKind.ZIP_CODE, "99999", "99999", start)
    assessment = assess_scam(doc, [zip_fact], identify_sender(doc, registry), registry)
    assert ScamSignalCode.RETURN_ZIP_MISMATCH.value not in _codes(assessment)


def test_non_official_domain_is_medium_not_high(registry: list[Sender]) -> None:
    doc = _doc(
        "Commonwealth Edison Company",
        "PO Box 6111",
        "Carol Stream, IL 60197-6111",
        "",
        "Pay your bill online at billpaycentral.com.",
    )
    page = doc.pages[0]
    start = page.text.index("billpaycentral.com")
    url = _fact(page, FactKind.URL, "billpaycentral.com", "billpaycentral.com", start)
    assessment = assess_scam(doc, [url], identify_sender(doc, registry), registry)
    codes = _codes(assessment)
    assert codes == {ScamSignalCode.NON_OFFICIAL_DOMAIN.value}
    assert assessment.verdict is ScamVerdict.UNVERIFIED


# ---------------------------------------------------------------------------
# look-alike domain analysis
# ---------------------------------------------------------------------------


BENIGN_HOSTS = [
    "irs.gov",
    "uscis.gov",
    "ssp.benefits.ohio.gov",
    "comed.com",
    "midlandcredit.com",
    "revenue.wi.gov",
    "hhs.iowa.gov",
    "mass.gov",
    "dhs.wisconsin.gov",
    "doxo.com",
    "paymentus.com",
    "billmatrix.com",
    "molinahealthcare.com",
    "aetnabetterhealth.com",
    "wellsfargo.com",
    "synchronybank.com",
    "lawhelp.org",
    "unitedway.org",
    "medical.com",
    "healthcare.com",
    "justice.org",
    "education.com",
    "duke.edu",
    "pacific.edu",
]

LOOKALIKE_HOSTS = [
    "irs-refund-gov.com",
    "irs.com",
    "socialsecurity-gov.net",
    "uscis-status.xyz",
    "midlandcredlt.com",
    "medicare-gov.info",
    "1rs-refund.com",
    "internal-revenue-service.com",
    "midlandcredit.net",
    "pge.net",
    "comed-billing.click",
    "ssa-benefits.top",
]


@pytest.mark.parametrize("host", BENIGN_HOSTS)
def test_benign_hosts_are_not_lookalikes(host: str, registry: list[Sender]) -> None:
    assert analyze_host(host, registry) is None


@pytest.mark.parametrize("host", LOOKALIKE_HOSTS)
def test_lookalike_hosts_are_flagged(host: str, registry: list[Sender]) -> None:
    finding = analyze_host(host, registry)
    assert finding is not None, host
    assert finding.host == host
    assert finding.reasons and all(r.strip() for r in finding.reasons)


def test_restricted_tlds_are_exempt_from_lookalike(registry: list[Sender]) -> None:
    """Registration under .gov/.mil/.edu is verified, so a host there is never a
    scammer's imitation -- this is what protects real agencies and schools that
    are not in our registry."""
    assert analyze_host("hhs.nebraska.gov", registry) is None
    assert analyze_host("irs-refund.gov", registry) is None
    assert analyze_host("dukehealth.duke.edu", registry) is None
    assert analyze_host("tricare.mil", registry) is None


def test_homoglyph_skeleton_folds_confusable_characters() -> None:
    assert homoglyph_skeleton("1rs") == homoglyph_skeleton("irs")
    assert homoglyph_skeleton("rnedicare") == homoglyph_skeleton("medicare")
    assert homoglyph_skeleton("comed") != homoglyph_skeleton("coned")


def test_registry_brands_do_not_collide_by_skeleton(registry: list[Sender]) -> None:
    """Two real senders sharing a homoglyph skeleton would make the rule lie."""
    seen: dict[str, str] = {}
    for sender in registry:
        for domain in sender.official_domains:
            label = brand_label(domain)
            if len(label) < 3:
                continue
            skeleton = homoglyph_skeleton(label)
            if skeleton in seen and seen[skeleton] != label:
                pytest.fail(f"{label} collides with {seen[skeleton]}")
            seen[skeleton] = label


def test_alias_token_stopwords_keep_generic_words_out(registry: list[Sender]) -> None:
    assert "health" in ALIAS_TOKEN_STOPWORDS
    assert "service" in ALIAS_TOKEN_STOPWORDS
    assert "irs" not in ALIAS_TOKEN_STOPWORDS


# ---------------------------------------------------------------------------
# string helpers
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "raw,expected",
    [
        ("https://irs-refund-gov.com/help", "irs-refund-gov.com"),
        ("www.midlandcredit.com,", "midlandcredit.com"),
        ("HTTP://WWW.ComEd.com:8080/pay", "comed.com"),
        ("ssp.benefits.ohio.gov.", "ssp.benefits.ohio.gov"),
    ],
)
def test_normalize_host(raw: str, expected: str) -> None:
    assert normalize_host(raw) == expected


@pytest.mark.parametrize(
    "raw,expected",
    [
        ("1-800-829-8310", "+18008298310"),
        ("(800) 829-8310", "+18008298310"),
        ("800.829.8310", "+18008298310"),
        ("+18008298310", "+18008298310"),
    ],
)
def test_normalize_phone(raw: str, expected: str) -> None:
    assert normalize_phone(raw) == expected


def test_domain_and_zip_membership(registry: list[Sender]) -> None:
    irs = next(s for s in registry if s.id == "us-irs")
    assert is_official_domain("irs.gov", irs)
    assert is_official_domain("www.irs.gov/payments", irs)
    assert is_official_domain("apps.irs.gov", irs)
    assert not is_official_domain("irs.gov.example.com", irs)
    assert not is_official_domain("notirs.gov", irs)
    assert zip_prefix_matches("45280-2503", irs)
    assert not zip_prefix_matches("20001", irs)
    ohio = next(s for s in registry if s.id == "us-oh-medicaid")
    assert not zip_prefix_matches("", ohio)
