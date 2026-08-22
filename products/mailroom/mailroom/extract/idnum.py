r"""Identifier extraction, SSN detection, and SSN redaction (deterministic).

Identifiers recognized:

* USCIS receipt numbers  -- ``IOE0912345678`` (3-letter service centre + 10 digits)
* A-Numbers              -- ``A215-887-449`` (normalized ``A215887449``)
* IRS notice codes       -- ``CP2000``, ``LTR 3219``, ``LT11``
* Labelled ids           -- ``Case number: 7204819352``, ``Reference number: ...``
* Routing numbers        -- 9 digits that pass the ABA checksum AND sit near
                            the word "routing"
* SSNs                   -- ``123-45-6789``, validity-filtered, ALWAYS masked
                            (redaction also covers ``546-22-9187A``, spaced and
                            separator-free forms -- see :func:`redact_ssns`)

SSN handling is the whole point of this file. An SSN fact carries the verbatim
digits in ``raw_text`` (the provenance invariant is absolute -- ``raw_text`` is
always what the page says at that span) but its ``normalized`` value is the
mask ``***-**-6789``, and renderers are forbidden from printing ``raw_text``
for SSN facts. Anything this product logs, prints, or persists as free text
must go through :func:`redact_ssns` first; :func:`fact_log_line` is the safe
one-line rendering of any fact.

The validity filter (area not 000/666/900-999, group not 00, serial not 0000)
is what keeps SSA claim numbers like ``987-65-4321A`` from being reported as
Social Security numbers -- an invalid-area candidate is skipped entirely
rather than downgraded to some other kind.
"""

from __future__ import annotations

import re
from typing import Final

from mailroom.types import ExtractedFact, FactKind, OcrPage

from ._common import make_fact, trim_span

EXTRACTOR_IDENTIFIERS: Final[str] = "extract.identifiers/v1"

USCIS_RECEIPT_RE: Final[re.Pattern[str]] = re.compile(r"\b(EAC|WAC|LIN|SRC|NBC|MSC|IOE|YSC)\d{10}\b")
A_NUMBER_RE: Final[re.Pattern[str]] = re.compile(r"\bA\d{3}-?\d{3}-?\d{3}\b")
IRS_NOTICE_CODE_RE: Final[re.Pattern[str]] = re.compile(
    r"\b(?:CP\s?\d{1,4}[A-Z]?|LTR\s?\d{1,4}[A-Z]?|LT\s?\d{1,2})\b"
)
SSN_RE: Final[re.Pattern[str]] = re.compile(r"\b\d{3}-\d{2}-\d{4}\b")

# Separators an SSN can be printed or OCR'd with: ASCII hyphen, the Unicode
# dash family (an en dash is what a scanner often returns for a hyphen), a
# space or a tab.
_SSN_SEP: Final[str] = r"[ \t\-\u2010\u2011\u2012\u2013\u2014\u2015\u2212]"

# Deliberately looser than SSN_RE: for redaction we over-match on purpose.
# The trailing (?!\d) rather than \b is load-bearing -- \b would refuse to
# match ``546-22-9187A``, which is exactly how the Social Security
# Administration prints a claim number (the beneficiary's SSN plus a one-letter
# benefit code) on every notice it mails. The backreference makes both
# separators the same character, so a phone number or a date cannot match.
SSN_SHAPED_RE: Final[re.Pattern[str]] = re.compile(
    rf"(?<!\d)\d{{3}}({_SSN_SEP})\d{{2}}\1\d{{4}}(?!\d)"
)
# Real OCR of a scanned letter routinely loses the separators entirely. Nine
# bare digits are also a routing number, an account number, and half the
# reference numbers in American official mail, so this form is redacted only
# when the digits could actually be an issued SSN.
SSN_UNSEPARATED_RE: Final[re.Pattern[str]] = re.compile(r"(?<!\d)(\d{3})(\d{2})(\d{4})(?!\d)")
LABELLED_ID_RE: Final[re.Pattern[str]] = re.compile(
    r"(?im)^(claim|case|account|reference|renewal\s+id|bnc|refund\s+reference|case\s+id)"
    r"\s*(?:number|no|id)?\s*[:#]\s*(\S+)"
)
NINE_DIGITS_RE: Final[re.Pattern[str]] = re.compile(r"(?<!\d)\d{9}(?!\d)")
ROUTING_WORD_RE: Final[re.Pattern[str]] = re.compile(r"(?i)\brouting\b")
ROUTING_WINDOW_CHARS: Final[int] = 80

_LABEL_KIND: Final[dict[str, FactKind]] = {
    "claim": FactKind.CASE_NUMBER,
    "case": FactKind.CASE_NUMBER,
    "case id": FactKind.CASE_NUMBER,
    "renewal id": FactKind.CASE_NUMBER,
    "bnc": FactKind.CASE_NUMBER,
    "account": FactKind.ACCOUNT_NUMBER,
    "reference": FactKind.ACCOUNT_NUMBER,
    "refund reference": FactKind.ACCOUNT_NUMBER,
}

MASK_PREFIX: Final[str] = "***-**-"


def ssn_parts_valid(area: str, group: str, serial: str) -> bool:
    """True when these three digit groups form a structurally issuable SSN."""
    if area in ("000", "666") or area[0] == "9":
        return False
    if group == "00":
        return False
    if serial == "0000":
        return False
    return True


def is_valid_ssn(candidate: str) -> bool:
    """True when a ``NNN-NN-NNNN`` string is a structurally issuable SSN."""
    match = re.fullmatch(r"(\d{3})-(\d{2})-(\d{4})", candidate)
    if match is None:
        return False
    return ssn_parts_valid(match.group(1), match.group(2), match.group(3))


def mask_ssn(candidate: str) -> str:
    """``123-45-6789`` -> ``***-**-6789``. Never returns the full number."""
    digits = re.sub(r"\D", "", candidate)
    return MASK_PREFIX + digits[-4:]


def _mask_in_place(run: str) -> str:
    """Star out every digit but the last four, keeping the run's own shape.

    Length-preserving, and separator-preserving, so redacting text never
    disturbs any other offset recorded against it:
    ``546-22-9187A`` -> ``***-**-9187A``; ``546 22 9187`` -> ``*** ** 9187``;
    ``546229187`` -> ``*****9187``.
    """
    digits_seen = sum(c.isdigit() for c in run)
    keep_from = digits_seen - 4
    out: list[str] = []
    index = 0
    for char in run:
        if char.isdigit():
            out.append("*" if index < keep_from else char)
            index += 1
        else:
            out.append(char)
    return "".join(out)


def redact_ssns(text: str) -> str:
    """Mask every SSN-shaped run in arbitrary text before it is logged or stored.

    THE one definition in this product. Everything that logs, prints, renders,
    or persists free text from a letter routes through it -- including
    ``mailroom.sender.scam``'s quoted evidence and ``mailroom.outputs.archive``
    (which used to keep a second, subtly different copy with ``\b`` anchors
    that missed the SSA claim-number form and let a full SSN into SQLite, the
    FTS index and the served HTML).

    Over-matches on purpose for any run that carries separators (no validity
    filter): when the choice is between redacting a claim number and leaking a
    Social Security number, redact. A run with NO separators is nine bare
    digits -- also a routing number, an account number, a reference number --
    so that shape is masked only when the digit groups could be an issued SSN.
    """
    text = SSN_SHAPED_RE.sub(lambda m: _mask_in_place(m.group(0)), text)
    return SSN_UNSEPARATED_RE.sub(
        lambda m: _mask_in_place(m.group(0))
        if ssn_parts_valid(m.group(1), m.group(2), m.group(3))
        else m.group(0),
        text,
    )


def fact_log_line(fact: ExtractedFact) -> str:
    """One safe line describing a fact -- SSN raw text never appears."""
    if fact.kind is FactKind.SSN:
        shown = str(fact.normalized)
    else:
        shown = redact_ssns(" ".join(fact.raw_text.split()))
    return (
        f"{fact.kind.value} {shown!r} page={fact.page_index} "
        f"span=({fact.char_start},{fact.char_end}) by={fact.extractor}"
    )


def aba_checksum_ok(digits: str) -> bool:
    """ABA routing checksum: 3(d1+d4+d7) + 7(d2+d5+d8) + (d3+d6+d9) divisible by 10."""
    if len(digits) != 9 or not digits.isdigit():
        return False
    d = [int(c) for c in digits]
    total = 3 * (d[0] + d[3] + d[6]) + 7 * (d[1] + d[4] + d[7]) + (d[2] + d[5] + d[8])
    return total % 10 == 0


def _near_routing_word(text: str, start: int, end: int) -> bool:
    window_start = max(0, start - ROUTING_WINDOW_CHARS)
    window_end = min(len(text), end + ROUTING_WINDOW_CHARS)
    return ROUTING_WORD_RE.search(text, window_start, window_end) is not None


def extract_identifiers(page: OcrPage) -> list[ExtractedFact]:
    """Every identifier on the page. SSNs are reported masked, never in full."""
    text = page.text
    facts: list[ExtractedFact] = []

    for match in USCIS_RECEIPT_RE.finditer(text):
        facts.append(
            make_fact(
                page, FactKind.RECEIPT_NUMBER, match.start(), match.end(),
                match.group(0).upper(), EXTRACTOR_IDENTIFIERS,
            )
        )

    for match in A_NUMBER_RE.finditer(text):
        facts.append(
            make_fact(
                page, FactKind.CASE_NUMBER, match.start(), match.end(),
                match.group(0).replace("-", "").upper(), EXTRACTOR_IDENTIFIERS,
            )
        )

    for match in IRS_NOTICE_CODE_RE.finditer(text):
        facts.append(
            make_fact(
                page, FactKind.NOTICE_CODE, match.start(), match.end(),
                re.sub(r"\s+", "", match.group(0)).upper(), EXTRACTOR_IDENTIFIERS,
            )
        )

    for match in SSN_RE.finditer(text):
        candidate = match.group(0)
        if not is_valid_ssn(candidate):
            continue  # not an issuable SSN: report nothing at all
        facts.append(
            make_fact(
                page, FactKind.SSN, match.start(), match.end(),
                mask_ssn(candidate), EXTRACTOR_IDENTIFIERS,
            )
        )

    taken = {(f.char_start, f.char_end) for f in facts}
    for match in LABELLED_ID_RE.finditer(text):
        label = re.sub(r"\s+", " ", match.group(1)).strip().lower()
        kind = _LABEL_KIND.get(label)
        if kind is None:
            continue
        start, end = trim_span(text, match.start(2), match.end(2))
        if end <= start or (start, end) in taken:
            continue
        facts.append(make_fact(page, kind, start, end, text[start:end], EXTRACTOR_IDENTIFIERS))

    for match in NINE_DIGITS_RE.finditer(text):
        digits = match.group(0)
        if not aba_checksum_ok(digits):
            continue
        if not _near_routing_word(text, match.start(), match.end()):
            continue
        facts.append(
            make_fact(
                page, FactKind.ROUTING_NUMBER, match.start(), match.end(),
                digits, EXTRACTOR_IDENTIFIERS,
            )
        )

    facts.sort(key=lambda f: (f.char_start, f.kind.value))
    return facts


__all__ = [
    "EXTRACTOR_IDENTIFIERS",
    "USCIS_RECEIPT_RE",
    "A_NUMBER_RE",
    "IRS_NOTICE_CODE_RE",
    "SSN_RE",
    "SSN_SHAPED_RE",
    "SSN_UNSEPARATED_RE",
    "LABELLED_ID_RE",
    "is_valid_ssn",
    "ssn_parts_valid",
    "mask_ssn",
    "redact_ssns",
    "fact_log_line",
    "aba_checksum_ok",
    "extract_identifiers",
]
