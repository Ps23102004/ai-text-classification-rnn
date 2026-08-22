"""The scam rules engine: deterministic code, no model, plain-English reasons.

Every signal below is produced by a regex over the letter's own text or by a
comparison against the bundled registry. Nothing here is generated, guessed, or
scored by a model, and every signal carries evidence quoted from the letter so
a reader can check the machine.

Rule table (SPEC M2; severity weights come from ``Severity.weight``: LOW 1,
MEDIUM 2, HIGH 4)::

    GIFT_CARD_DEMAND         HIGH    "gift card" anywhere
    WIRE_OR_CRYPTO_DEMAND    HIGH    wire transfer / Western Union / MoneyGram /
                                     bitcoin / cryptocurrency / crypto wallet
    LOOKALIKE_DOMAIN         HIGH    a printed host that is official for nobody
                                     and imitates a registry sender
    SENSITIVE_INFO_REQUEST   HIGH    asks for a full SSN together with bank or
                                     routing numbers
    NON_OFFICIAL_DOMAIN      MEDIUM  matched sender, but no printed host is one
                                     of its official domains
    PHONE_MISMATCH           MEDIUM  matched sender, but no printed phone is one
                                     of its published numbers
    RETURN_ZIP_MISMATCH      MEDIUM  matched sender, but no header ZIP is one of
                                     its known mailing ZIPs
    THREAT_LANGUAGE          MEDIUM  arrest / warrant / seizure / criminal
                                     charges / deportation
    PRESSURE_DEADLINE        MEDIUM  "within 24/48/72 hours" or "within 1-7 days"
    PAYMENT_METHOD_MISMATCH  MEDIUM  demands a channel the matched sender does
                                     not accept (gift card, wire, crypto, prepaid)
    UNKNOWN_SENDER           LOW     no registry match at all

Verdict thresholds (and why)
----------------------------
``score = sum(signal.severity.weight)``.

* ``score >= 4`` -> **LIKELY_SCAM**, even when the letterhead matched perfectly.
  4 is exactly one HIGH signal or two MEDIUM signals. Each HIGH rule describes
  something no legitimate US sender does: nobody official takes gift cards,
  nobody official takes wire or crypto from a household, nobody official prints
  a look-alike domain, and nobody official asks you to mail back a full Social
  Security number with your bank details. One is decisive on its own. Two
  independent MEDIUM mismatches (say a phone AND a ZIP that both fail against
  the registry) would require two simultaneous registry errors to be a false
  alarm, which is why two of them also cross the line.
* Otherwise ``match is not None and match.confidence >= 0.8 and score <= 1``
  -> **LIKELY_LEGITIMATE**. The sender must be positively identified from its
  letterhead or alias (0.8 is above the fuzzy-name tiers), and at most one LOW
  signal may have fired. In practice this means score 0, because the only LOW
  rule (UNKNOWN_SENDER) cannot fire when a sender matched.
* Everything else -> **UNVERIFIED**. This is the default, and it is where an
  unknown sender lands. UNVERIFIED never means "safe"; it means "we could not
  check this", and the card tells the reader to confirm the sender themselves.

Deliberate deviations from the SPEC regexes, all in the false-positive-safe
direction (a false LIKELY_SCAM on a real Medicaid notice is the worst outcome
this product can produce):

1. ``SENSITIVE_INFO_REQUEST`` anchors ``(enter|provide|confirm|verify)`` with a
   leading ``\\b`` so the word "Center" (as in "USCIS Contact Center") cannot
   satisfy the "enter" alternative.
2. ``THREAT_LANGUAGE`` and ``PRESSURE_DEADLINE`` are word-bounded, so "warranty"
   does not read as "warrant" and "within 30 days" does not read as "within 3".
   "Disconnection" deliberately does not fire: a utility shutoff notice is a
   real notice, not a threat.
3. ``LOOKALIKE_DOMAIN`` never fires for a host under ``.gov``, ``.mil``, or
   ``.edu``. Registration under those is restricted and verified, so a scammer
   cannot buy one -- and the exemption protects every real state agency and
   school that is not in our fifty-sender registry.
4. Alias tokens shorter than three characters, and generic words such as
   "health", "education", or "service", are not treated as brand tokens (see
   ``registry.ALIAS_TOKEN_STOPWORDS``). Without that filter a genuine
   "healthcare.com" or "education.com" would read as an imitation.

Beyond the SPEC minimum, the look-alike check also flags a one-character edit
away from a registry brand (Levenshtein), a homoglyph twin ("1rs" for "irs"),
a hyphenated-gov pattern, and a small set of TLDs used almost exclusively for
abuse.

Known detection gaps, stated plainly:

* A host that copies a registry sender's exact domain label under a different
  ending ("nelnetloanservicing.net") is only caught when that label is also one
  of the sender's alias names. Adding a blanket same-label rule would have
  flagged genuine sites such as "healthcare.com", so it was left out.
* Nothing here reads an envelope, a barcode, or paper stock; the engine sees
  only OCR text and the registry.
* A perfect imitation of a sender outside the registry is not detectable as a
  look-alike. It still lands in UNVERIFIED via UNKNOWN_SENDER.

One cross-module import, deliberately: ``mailroom.extract.idnum.redact_ssns``.
Every evidence string this file builds is a verbatim slice of the letter with
45 characters of context on either side, and both card templates render it. A
second copy of the SSN pattern living here is exactly how the archive ended up
with a redactor that missed ``546-22-9187A``; there is one definition of that
pattern in this product and this module uses it.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Sequence

from rapidfuzz.distance import Levenshtein

from mailroom.extract.idnum import redact_ssns
from mailroom.sender.registry import (
    ALIAS_TOKEN_STOPWORDS,
    RESTRICTED_TLDS,
    alias_squashed,
    alias_tokens,
    brand_label,
    homoglyph_skeleton,
    host_tld,
    host_tokens,
    is_official_domain,
    normalize_host,
    normalize_phone,
    official_owners,
    zip_prefix_matches,
)
from mailroom.types import (
    Document,
    ExtractedFact,
    FactKind,
    PaymentMethod,
    ScamAssessment,
    ScamSignal,
    ScamSignalCode,
    ScamVerdict,
    Sender,
    SenderMatch,
    Severity,
)

__all__ = [
    "assess_scam",
    "LookalikeFinding",
    "analyze_host",
    "detect_payment_demands",
    "LIKELY_SCAM_SCORE",
    "LEGITIMATE_MAX_SCORE",
    "CONTENT_SIGNALS",
    "REGISTRY_COVERAGE_SIGNALS",
    "LEGITIMATE_MIN_CONFIDENCE",
    "SUSPICIOUS_TLDS",
    "ZIP_HEADER_LINES",
]

# --- verdict thresholds (justified in the module docstring) ----------------
LIKELY_SCAM_SCORE: int = 4
LEGITIMATE_MAX_SCORE: int = 1
LEGITIMATE_MIN_CONFIDENCE: float = 0.8

#: Rules that read something the LETTER ITSELF does -- a demand, an imitation,
#: a threat. A scammer had to write it; no gap in our registry can produce one.
CONTENT_SIGNALS: frozenset[ScamSignalCode] = frozenset(
    {
        ScamSignalCode.GIFT_CARD_DEMAND,
        ScamSignalCode.WIRE_OR_CRYPTO_DEMAND,
        ScamSignalCode.LOOKALIKE_DOMAIN,
        ScamSignalCode.SENSITIVE_INFO_REQUEST,
        ScamSignalCode.THREAT_LANGUAGE,
        ScamSignalCode.PAYMENT_METHOD_MISMATCH,
    }
)

#: Rules that fire when the bundled registry does not KNOW a phone number, ZIP
#: or domain. A county office's own number, an IRS campus ZIP that is not in
#: our list of eight -- these are registry gaps, not evidence of fraud, and on
#: their own they can never produce a LIKELY_SCAM verdict.
REGISTRY_COVERAGE_SIGNALS: frozenset[ScamSignalCode] = frozenset(
    {
        ScamSignalCode.PHONE_MISMATCH,
        ScamSignalCode.RETURN_ZIP_MISMATCH,
        ScamSignalCode.NON_OFFICIAL_DOMAIN,
    }
)

# A return ZIP lives in the LETTERHEAD -- the first block of the first page,
# above the first blank line. Sweeping the first 20 lines also caught the
# recipient's own ZIP and reported it as "the return address at the top of
# this letter", which is both wrong and, on a real letter from a campus whose
# ZIP we do not list, half of a false scam verdict.
ZIP_HEADER_LINES: int = 20

# Typosquat tuning. Distance 1 on a brand label of at least 4 characters is the
# classic single-character typosquat ("midlandcredlt"). Shorter labels are
# excluded because a one-character edit between two unrelated 3-letter brands is
# common and would produce false alarms.
LOOKALIKE_EDIT_DISTANCE: int = 1
MIN_TYPOSQUAT_LABEL: int = 4
MIN_HOMOGLYPH_LABEL: int = 3

# Domain endings used overwhelmingly for abuse; no official US sender uses one.
SUSPICIOUS_TLDS: frozenset[str] = frozenset(
    {
        "bar", "buzz", "cfd", "click", "cyou", "gq", "icu", "link", "live",
        "loan", "monster", "quest", "rest", "sbs", "support", "surf", "tk",
        "top", "work", "xyz", "zip",
    }
)

# --- letter-text rules (all case-insensitive, all \s+ between words) -------
GIFT_CARD_RE = re.compile(r"(?i)\bgift\s+cards?\b")
WIRE_RE = re.compile(r"(?i)\b(?:wire\s+transfers?|western\s+union|moneygram|money\s+gram)\b")
CRYPTO_RE = re.compile(r"(?i)\b(?:bitcoin|cryptocurrency|crypto\s+currency|crypto\s+wallet)\b")
PREPAID_RE = re.compile(
    r"(?i)\b(?:prepaid\s+(?:debit\s+)?cards?|green\s?dot|money\s?pak|reloadable\s+cards?)\b"
)
SSN_PHRASE_RE = re.compile(r"(?i)\bsocial\s+security\s+number\b")
SSN_REQUEST_CUE_RE = re.compile(r"(?i)\b(?:enter|provide|confirm|verify)")
BANK_PHRASE_RE = re.compile(r"(?i)\b(?:bank\s+account|routing)\s+numbers?\b")
THREAT_RE = re.compile(
    r"(?i)\b(?:arrest(?:ed|ing)?|warrants?|seiz(?:e|ed|es|ure|ing)|"
    r"criminal\s+(?:charges|investigation)|deport(?:ed|ation)?)\b"
)
# Hour-scale pressure, or a week or less. "Within 10 days" was in this pattern
# and is ordinary language on genuine collection, utility and benefits mail --
# the real IRS CP504 says "You must pay within 10 days of the date of this
# notice" -- so it no longer counts as manufactured urgency.
PRESSURE_RE = re.compile(
    r"(?i)\bwithin\s+(?:(?:24|48|72)\s+hours?|[1-7](?!\d)\s+days?)\b"
)
HYPHEN_GOV_RE = re.compile(r"(?:^|[.\-])gov[.\-]|[.\-]gov(?:$|[.\-])")

# Characters before/after a quoted match in evidence strings.
_SNIPPET_PAD: int = 45
_MAX_QUOTES: int = 3

_SSN_CUE_WINDOW: int = 120

_PAYMENT_LABELS: dict[PaymentMethod, str] = {
    PaymentMethod.GIFT_CARD: "gift card",
    PaymentMethod.WIRE_TRANSFER: "wire transfer",
    PaymentMethod.CRYPTOCURRENCY: "cryptocurrency",
    PaymentMethod.PREPAID_CARD: "prepaid card",
}


# ---------------------------------------------------------------------------
# small helpers
# ---------------------------------------------------------------------------


def _quote(text: str, start: int, end: int, pad: int = _SNIPPET_PAD) -> str:
    """A one-line quotation of ``text[start:end]`` with a little context.

    Redaction happens HERE, at the point a fragment of the letter first
    becomes a stored string, rather than at the archive boundary: a scam
    signal's evidence is rendered verbatim by both card templates, so a
    ``.card.txt`` written by ``scan --out-dir`` -- the artifact this product
    tells the reader to print and keep -- used to carry a full Social Security
    number whenever one sat within 45 characters of a threat word. One call
    here covers render_text, render_html, --out-dir, the archive and the web
    at once.
    """
    lo = max(0, start - pad)
    hi = min(len(text), end + pad)
    fragment = " ".join(text[lo:hi].split())
    prefix = "..." if lo > 0 else ""
    suffix = "..." if hi < len(text) else ""
    return redact_ssns(f'"{prefix}{fragment}{suffix}"')


def _quotes(text: str, pattern: re.Pattern[str], limit: int = _MAX_QUOTES) -> list[str]:
    """Up to ``limit`` quoted matches, one per neighbourhood.

    Two matches whose context windows would overlap produce near-identical
    quotations, which read as padding on a card; only the first is kept.
    """
    out: list[str] = []
    last_end = -(_SNIPPET_PAD * 2)
    for match in pattern.finditer(text):
        if match.start() < last_end + _SNIPPET_PAD:
            continue
        out.append(_quote(text, match.start(), match.end()))
        last_end = match.end()
        if len(out) >= limit:
            break
    return out


def _facts_of_kind(facts: Sequence[ExtractedFact], kind: FactKind) -> list[ExtractedFact]:
    return [f for f in facts if f.kind is kind]


def _fact_host(fact: ExtractedFact) -> str:
    host = normalize_host(str(fact.normalized))
    return host or normalize_host(fact.raw_text)


def _unique(values: Sequence[str]) -> list[str]:
    out: list[str] = []
    for value in values:
        if value and value not in out:
            out.append(value)
    return out


def _join(values: Sequence[str]) -> str:
    if not values:
        return ""
    if len(values) == 1:
        return values[0]
    return ", ".join(values[:-1]) + " and " + values[-1]


def _header_zip_facts(
    doc: Document, facts: Sequence[ExtractedFact], limit: int = ZIP_HEADER_LINES
) -> list[ExtractedFact]:
    """ZIP facts sitting in the LETTERHEAD of page 0.

    The letterhead is the first run of non-blank lines on the page -- the
    sender's own name and return address -- capped at ``limit`` lines. Every
    block below it belongs to somebody else: the recipient, a service address,
    a payment lockbox. Comparing those against the sender's mailing ZIPs
    produced a mismatch signal about the READER's own ZIP code.
    """
    if not doc.pages:
        return []
    page = doc.pages[0]
    spans = page.line_spans()
    if not spans:
        return []
    last = 0
    for index, line in enumerate(page.lines[:limit]):
        if line.text.strip() == "":
            break
        last = index
    cutoff = spans[last][1]
    return [
        f
        for f in facts
        if f.kind is FactKind.ZIP_CODE and f.page_index == 0 and f.char_start <= cutoff
    ]


# ---------------------------------------------------------------------------
# look-alike domain analysis
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class LookalikeFinding:
    """One printed host that imitates a registry sender, and why we say so."""

    host: str
    reasons: tuple[str, ...]

    @property
    def sentence(self) -> str:
        return f"{self.host} ({_join(list(self.reasons))})"


def analyze_host(host: str, registry: Sequence[Sender]) -> LookalikeFinding | None:
    """Return a look-alike finding for ``host``, or ``None`` when it is fine.

    ``None`` is returned for any host that is an official domain of some
    registry sender and for any host under a restricted TLD (``.gov``/``.mil``),
    which only US government bodies can register.
    """
    normalized = normalize_host(host)
    if not normalized or "." not in normalized:
        return None
    if official_owners(normalized, registry):
        return None
    tld = host_tld(normalized)
    if tld in RESTRICTED_TLDS:
        return None

    tokens = host_tokens(normalized)
    body_tokens = tokens[:-1] if len(tokens) > 1 else tokens
    label = brand_label(normalized)
    squashed = "".join(body_tokens)
    reasons: list[str] = []

    # (a) it borrows a distinctive brand token or the whole name of a sender
    for sender in registry:
        brands = alias_tokens(sender)
        hit = next((t for t in body_tokens if t in brands), None)
        reason: str | None = None
        if hit is not None:
            reason = (
                f'it borrows the name "{hit}" from {sender.display_name}, '
                f"but it is not one of that sender's web addresses"
            )
        else:
            # ...or a homoglyph twin of one ("1rs-refund.com" for "irs").
            skeletons = {
                homoglyph_skeleton(b): b for b in brands if len(b) >= MIN_HOMOGLYPH_LABEL
            }
            twin = next(
                (
                    t
                    for t in body_tokens
                    if len(t) >= MIN_HOMOGLYPH_LABEL and homoglyph_skeleton(t) in skeletons
                ),
                None,
            )
            if twin is not None:
                real = skeletons[homoglyph_skeleton(twin)]
                reason = (
                    f'it writes "{twin}" with look-alike characters to copy the name '
                    f'"{real}" from {sender.display_name}'
                )
            elif (
                len(squashed) >= MIN_HOMOGLYPH_LABEL
                and squashed not in ALIAS_TOKEN_STOPWORDS
            ):
                for alias in sender.aliases:
                    if squashed == alias_squashed(alias):
                        reason = (
                            f'it spells out the name "{alias}" from '
                            f"{sender.display_name}, but it is not one of that "
                            "sender's web addresses"
                        )
                        break
        if reason is not None:
            reasons.append(reason)
            break

    # (b) it contains "gov" but is not a .gov address (SPEC rule)
    if "gov" in body_tokens:
        reasons.append('it contains "gov" but the address does not end in .gov')
    # (c) hyphenated-gov pattern, e.g. "irs-refund-gov.com" or "gov-payments.net"
    elif HYPHEN_GOV_RE.search(normalized):
        reasons.append('it hides "gov" inside a hyphenated name')

    # (d) a domain ending used almost only for abuse
    if tld in SUSPICIOUS_TLDS:
        reasons.append(f'it ends in ".{tld}", a domain ending scam sites often use')

    # (e)/(f) one character away from a real brand, or a homoglyph twin of one
    if label:
        for sender in registry:
            for domain in sender.official_domains:
                official = brand_label(domain)
                if not official or official == label:
                    continue
                if (
                    len(label) >= MIN_TYPOSQUAT_LABEL
                    and len(official) >= MIN_TYPOSQUAT_LABEL
                    and Levenshtein.distance(label, official) <= LOOKALIKE_EDIT_DISTANCE
                ):
                    reasons.append(
                        f'it is one character away from "{normalize_host(domain)}", '
                        f"the real address for {sender.display_name}"
                    )
                    break
                if (
                    len(label) >= MIN_HOMOGLYPH_LABEL
                    and homoglyph_skeleton(label) == homoglyph_skeleton(official)
                ):
                    reasons.append(
                        f'it uses look-alike characters to copy "{normalize_host(domain)}", '
                        f"the real address for {sender.display_name}"
                    )
                    break
            else:
                continue
            break

    if not reasons:
        return None
    return LookalikeFinding(host=normalized, reasons=tuple(reasons))


# ---------------------------------------------------------------------------
# payment channel detection
# ---------------------------------------------------------------------------


def detect_payment_demands(text: str) -> dict[PaymentMethod, list[str]]:
    """Payment channels the letter demands, mapped to quoted evidence.

    Only the four channels no legitimate US sender accepts are detected here;
    they are exactly the ones the payment-mismatch rule cares about.
    """
    found: dict[PaymentMethod, list[str]] = {}
    for method, pattern in (
        (PaymentMethod.GIFT_CARD, GIFT_CARD_RE),
        (PaymentMethod.WIRE_TRANSFER, WIRE_RE),
        (PaymentMethod.CRYPTOCURRENCY, CRYPTO_RE),
        (PaymentMethod.PREPAID_CARD, PREPAID_RE),
    ):
        quotes = _quotes(text, pattern)
        if quotes:
            found[method] = quotes
    return found


# ---------------------------------------------------------------------------
# the engine
# ---------------------------------------------------------------------------


def assess_scam(
    doc: Document,
    facts: Sequence[ExtractedFact],
    match: SenderMatch | None,
    registry: Sequence[Sender],
) -> ScamAssessment:
    """Score a letter against every rule. Pure code; deterministic; no model.

    ``match`` is what the letter CLAIMS to be (see
    :func:`mailroom.sender.identify.identify_sender`). A perfect letterhead
    match never suppresses a signal -- a scam printed on an IRS letterhead is
    still a scam.
    """
    text = doc.text
    signals: list[ScamSignal] = []
    demands = detect_payment_demands(text)

    # 1. GIFT_CARD_DEMAND (HIGH)
    gift_quotes = demands.get(PaymentMethod.GIFT_CARD, [])
    if gift_quotes:
        signals.append(
            ScamSignal(
                code=ScamSignalCode.GIFT_CARD_DEMAND,
                severity=Severity.HIGH,
                explanation=(
                    "This letter asks you to pay with a gift card. No government "
                    "office, utility, or debt collector takes gift cards. This is "
                    "one of the clearest signs of a scam."
                ),
                evidence=list(gift_quotes),
            )
        )

    # 2. WIRE_OR_CRYPTO_DEMAND (HIGH)
    wire_quotes = demands.get(PaymentMethod.WIRE_TRANSFER, []) + demands.get(
        PaymentMethod.CRYPTOCURRENCY, []
    )
    if wire_quotes:
        signals.append(
            ScamSignal(
                code=ScamSignalCode.WIRE_OR_CRYPTO_DEMAND,
                severity=Severity.HIGH,
                explanation=(
                    "This letter asks you to send money by wire transfer, a money "
                    "transfer service, or digital money like Bitcoin. Money sent "
                    "that way is almost impossible to get back, which is why "
                    "scammers ask for it."
                ),
                evidence=list(wire_quotes),
            )
        )

    # 3. LOOKALIKE_DOMAIN (HIGH)
    url_facts = _facts_of_kind(facts, FactKind.URL)
    hosts = _unique([_fact_host(f) for f in url_facts])
    findings = [f for f in (analyze_host(h, registry) for h in hosts) if f is not None]
    lookalike_hosts = {f.host for f in findings}
    if findings:
        named = _join([f.host for f in findings])
        signals.append(
            ScamSignal(
                code=ScamSignalCode.LOOKALIKE_DOMAIN,
                severity=Severity.HIGH,
                explanation=(
                    f"The web address {named} in this letter is made to look "
                    "official, but it is not a real address for this sender. Do "
                    "not open it, and do not type any of your information into it."
                ),
                evidence=[f.sentence for f in findings],
            )
        )

    # 4. SENSITIVE_INFO_REQUEST (HIGH)
    ssn_quotes: list[str] = []
    if BANK_PHRASE_RE.search(text):
        for m in SSN_PHRASE_RE.finditer(text):
            window_start = max(0, m.start() - _SSN_CUE_WINDOW)
            cue = SSN_REQUEST_CUE_RE.search(text[window_start : m.start()])
            if cue is not None:
                ssn_quotes.append(_quote(text, window_start + cue.start(), m.end(), pad=12))
                if len(ssn_quotes) >= _MAX_QUOTES:
                    break
    if ssn_quotes:
        signals.append(
            ScamSignal(
                code=ScamSignalCode.SENSITIVE_INFO_REQUEST,
                severity=Severity.HIGH,
                explanation=(
                    "This letter asks you to send your full Social Security number "
                    "together with bank account details. Anyone who has both can "
                    "take your money and open accounts in your name."
                ),
                evidence=ssn_quotes,
            )
        )

    # 5. NON_OFFICIAL_DOMAIN (MEDIUM) -- only when nothing printed is official
    if match is not None and hosts:
        unofficial = [h for h in hosts if not is_official_domain(h, match.sender)]
        if len(unofficial) == len(hosts):
            remaining = [h for h in unofficial if h not in lookalike_hosts]
            if remaining:
                signals.append(
                    ScamSignal(
                        code=ScamSignalCode.NON_OFFICIAL_DOMAIN,
                        severity=Severity.MEDIUM,
                        explanation=(
                            f"The web address {_join(remaining)} is not one of the "
                            f"official addresses we have for "
                            f"{match.sender.display_name}. It may still be real, "
                            "but check it before you use it."
                        ),
                        evidence=[
                            f"printed address: {h}. Official addresses we know: "
                            f"{', '.join(match.sender.official_domains) or 'none on file'}"
                            for h in remaining
                        ],
                    )
                )

    # 6. PHONE_MISMATCH (MEDIUM)
    phone_facts = _facts_of_kind(facts, FactKind.PHONE)
    if match is not None and match.sender.phone_numbers and phone_facts:
        official_numbers = {normalize_phone(p) for p in match.sender.phone_numbers}
        printed = [(f.raw_text, normalize_phone(str(f.normalized))) for f in phone_facts]
        if not any(number in official_numbers for _, number in printed):
            shown = _unique([raw for raw, _ in printed])
            signals.append(
                ScamSignal(
                    code=ScamSignalCode.PHONE_MISMATCH,
                    severity=Severity.MEDIUM,
                    explanation=(
                        f"The phone number in this letter ({_join(shown)}) is not a "
                        f"published number for {match.sender.display_name}. Do not "
                        "call the number printed here. Look the number up yourself."
                    ),
                    evidence=[
                        f"printed number: {_join(shown)}. Published numbers: "
                        f"{', '.join(sorted(official_numbers))}"
                    ],
                )
            )

    # 7. RETURN_ZIP_MISMATCH (MEDIUM)
    zip_facts = _header_zip_facts(doc, facts)
    if match is not None and match.sender.official_return_zips and zip_facts:
        if not any(zip_prefix_matches(str(f.normalized), match.sender) for f in zip_facts):
            shown = _unique([str(f.normalized) for f in zip_facts])
            signals.append(
                ScamSignal(
                    code=ScamSignalCode.RETURN_ZIP_MISMATCH,
                    severity=Severity.MEDIUM,
                    explanation=(
                        f"The return address at the top of this letter uses ZIP code "
                        f"{_join(shown)}. {match.sender.display_name} does not mail "
                        "from there."
                    ),
                    evidence=[
                        f"return ZIP on the letter: {_join(shown)}. Known mailing "
                        f"ZIPs: {', '.join(match.sender.official_return_zips)}"
                    ],
                )
            )

    # 8. THREAT_LANGUAGE (MEDIUM)
    threat_quotes = _quotes(text, THREAT_RE)
    if threat_quotes:
        signals.append(
            ScamSignal(
                code=ScamSignalCode.THREAT_LANGUAGE,
                severity=Severity.MEDIUM,
                explanation=(
                    "This letter threatens you with arrest, a warrant, or taking "
                    "your property. Letters that threaten to arrest you if you do "
                    "not pay right away are almost always fake."
                ),
                evidence=threat_quotes,
            )
        )

    # 9. PRESSURE_DEADLINE (MEDIUM)
    pressure_quotes = _quotes(text, PRESSURE_RE)
    if pressure_quotes:
        signals.append(
            ScamSignal(
                code=ScamSignalCode.PRESSURE_DEADLINE,
                severity=Severity.MEDIUM,
                explanation=(
                    "This letter gives you only a few hours or days to act. A very "
                    "short deadline is meant to stop you from checking whether the "
                    "letter is real."
                ),
                evidence=pressure_quotes,
            )
        )

    # 10. PAYMENT_METHOD_MISMATCH (MEDIUM)
    if match is not None and demands:
        accepted = set(match.sender.accepted_payment_methods)
        mismatched = [m for m in _PAYMENT_LABELS if m in demands and m not in accepted]
        if mismatched:
            labels = [_PAYMENT_LABELS[m] for m in mismatched]
            accepted_labels = (
                ", ".join(m.value.lower().replace("_", " ") for m in sorted(accepted))
                or "no payment at all"
            )
            signals.append(
                ScamSignal(
                    code=ScamSignalCode.PAYMENT_METHOD_MISMATCH,
                    severity=Severity.MEDIUM,
                    explanation=(
                        f"This letter demands payment by {_join(labels)}. "
                        f"{match.sender.display_name} does not accept that kind of "
                        "payment."
                    ),
                    evidence=[
                        f"demanded: {_join(labels)}. Accepted by "
                        f"{match.sender.display_name}: {accepted_labels}"
                    ]
                    + [q for m in mismatched for q in demands[m][:1]],
                )
            )

    # 11. UNKNOWN_SENDER (LOW)
    if match is None:
        signals.append(
            ScamSignal(
                code=ScamSignalCode.UNKNOWN_SENDER,
                severity=Severity.LOW,
                explanation=(
                    "We could not match this letterhead to any sender in our list. "
                    "That does not mean the letter is fake. It means we cannot "
                    "confirm who sent it, so treat it carefully."
                ),
                evidence=["no registry entry matched the top of the first page"],
            )
        )

    score = sum(signal.severity.weight for signal in signals)
    fired = {signal.code for signal in signals}
    has_content_signal = bool(fired & CONTENT_SIGNALS)

    if score >= LIKELY_SCAM_SCORE and has_content_signal:
        verdict = ScamVerdict.LIKELY_SCAM
    elif (
        match is not None
        and match.confidence >= LEGITIMATE_MIN_CONFIDENCE
        and score <= LEGITIMATE_MAX_SCORE
    ):
        verdict = ScamVerdict.LIKELY_LEGITIMATE
    else:
        # Default -- and the ceiling for a letter whose only marks against it
        # are registry-coverage mismatches. Unknown sender, or a partial
        # mismatch we cannot resolve.
        verdict = ScamVerdict.UNVERIFIED
    return ScamAssessment(verdict=verdict, score=score, signals=signals)
