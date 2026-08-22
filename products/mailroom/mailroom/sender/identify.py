"""Deterministic sender identification against the bundled registry.

No model is involved anywhere in this file. A letter is identified by matching
its printed letterhead against registry regexes, then aliases, then a fuzzy
name comparison, in that fixed order of trust.

WHAT A MATCH MEANS: "this letter claims to be from this sender, and the top of
the page looks like that sender's letterhead". It is NOT a statement that the
letter is genuine -- a gift-card scam printed under an IRS letterhead matches
``us-irs`` with confidence 0.95 and is still LIKELY_SCAM. Legitimacy is decided
only by :func:`mailroom.sender.scam.assess_scam`.

Scoring (normative, SPEC M2)::

    letterhead regex match in the header zone   -> 0.95
    else alias whole-token match in the zone    -> 0.80
    else rapidfuzz token_set_ratio >= 90        -> 0.85
    else rapidfuzz token_set_ratio >= 80        -> 0.70
    boosts: +0.03 a registry phone appears in the document
            +0.02 a header ZIP prefix-matches official_return_zips
    confidence is capped at 0.99; below 0.70 there is no match at all.

Ties are broken by sender id ascending, so the result never depends on the
order entries happen to appear in ``data/senders.json``.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Sequence

from rapidfuzz.fuzz import token_set_ratio

from mailroom.sender.registry import (
    digits_only,
    normalize_phone,
    zip_prefix_matches,
)
from mailroom.types import Document, OcrPage, Sender, SenderMatch

__all__ = [
    "identify_sender",
    "header_zone",
    "HEADER_ZONE_LINES",
    "LETTERHEAD_CONFIDENCE",
    "ALIAS_CONFIDENCE",
    "FUZZY_STRONG_CONFIDENCE",
    "FUZZY_WEAK_CONFIDENCE",
    "FUZZY_STRONG_RATIO",
    "FUZZY_WEAK_RATIO",
    "PHONE_BOOST",
    "ZIP_BOOST",
    "CONFIDENCE_CAP",
    "MIN_CONFIDENCE",
]

HEADER_ZONE_LINES: int = 12
LETTERHEAD_CONFIDENCE: float = 0.95
ALIAS_CONFIDENCE: float = 0.80
FUZZY_STRONG_CONFIDENCE: float = 0.85
FUZZY_WEAK_CONFIDENCE: float = 0.70
FUZZY_STRONG_RATIO: float = 90.0
FUZZY_WEAK_RATIO: float = 80.0
PHONE_BOOST: float = 0.03
ZIP_BOOST: float = 0.02
CONFIDENCE_CAP: float = 0.99
MIN_CONFIDENCE: float = 0.70

# Same shape as M3's ZIP extractor: a 5-digit ZIP preceded by a state abbrev.
# Duplicated on purpose -- M2 must not import M3 (SPEC section 2).
_ZIP_RE = re.compile(r"\b[A-Z]{2}\s+(\d{5})(?:-\d{4})?\b")

_EPSILON = 1e-9


@dataclass(frozen=True, slots=True)
class _Candidate:
    """One sender's score for one document, before tie-breaking."""

    sender: Sender
    confidence: float
    evidence: tuple[str, ...] = field(default=())


def header_zone(doc: Document, limit: int = HEADER_ZONE_LINES) -> list[tuple[int, str]]:
    """``(line_index, line_text)`` for the first ``limit`` lines of page 0."""
    if not doc.pages:
        return []
    page: OcrPage = doc.pages[0]
    return [(i, line.text) for i, line in enumerate(page.lines[:limit])]


def _alias_regex(alias: str) -> re.Pattern[str] | None:
    """Whole-token, case-insensitive matcher for one alias.

    ``\\b`` is only applied where the alias actually starts/ends with a word
    character, so aliases like ``PG&E`` still match.
    """
    alias = alias.strip()
    if not alias:
        return None
    prefix = r"\b" if (alias[0].isalnum() or alias[0] == "_") else ""
    suffix = r"\b" if (alias[-1].isalnum() or alias[-1] == "_") else ""
    return re.compile(prefix + re.escape(alias) + suffix, re.IGNORECASE)


def _header_zips(header: Sequence[tuple[int, str]]) -> list[str]:
    zips: list[str] = []
    for _, text in header:
        for match in _ZIP_RE.finditer(text):
            zips.append(match.group(1))
    return zips


def _document_digits(doc: Document) -> str:
    """All digits of the document, in order, for cheap phone containment tests."""
    return digits_only(doc.text)


def _phone_in_document(sender: Sender, doc_digits: str) -> str | None:
    """The first registry phone whose digits appear in the document, if any."""
    for phone in sender.phone_numbers:
        digits = digits_only(normalize_phone(phone))
        if not digits:
            continue
        national = digits[1:] if len(digits) == 11 and digits.startswith("1") else digits
        if len(national) < 10:
            continue
        if national in doc_digits:
            return phone
    return None


def _base_score(sender: Sender, header: Sequence[tuple[int, str]]) -> tuple[float, list[str]]:
    """Letterhead -> alias -> fuzzy cascade. Returns (confidence, evidence)."""
    # 1. letterhead regex
    for pattern in sender.letterhead_patterns:
        try:
            compiled = re.compile(pattern, re.IGNORECASE)
        except re.error:  # pragma: no cover - load_registry rejects these first
            continue
        for index, text in header:
            if not text:
                continue
            if compiled.search(text):
                return (
                    LETTERHEAD_CONFIDENCE,
                    [
                        f'letterhead pattern "{pattern}" matched line {index}',
                        f'header line {index}: "{text}"',
                    ],
                )

    # 2. alias whole-token match
    for alias in sender.aliases:
        compiled = _alias_regex(alias)
        if compiled is None:
            continue
        for index, text in header:
            if not text:
                continue
            if compiled.search(text):
                return (
                    ALIAS_CONFIDENCE,
                    [
                        f'alias "{alias}" matched line {index}',
                        f'header line {index}: "{text}"',
                    ],
                )

    # 3. fuzzy display-name comparison
    name = sender.display_name.lower()
    best_ratio = 0.0
    best_index = -1
    best_text = ""
    for index, text in header:
        if not text.strip():
            continue
        ratio = float(token_set_ratio(name, text.lower()))
        if ratio > best_ratio:
            best_ratio, best_index, best_text = ratio, index, text
    if best_ratio >= FUZZY_STRONG_RATIO:
        return (
            FUZZY_STRONG_CONFIDENCE,
            [
                f'name similarity {best_ratio:.0f}% to "{sender.display_name}" '
                f"on line {best_index}",
                f'header line {best_index}: "{best_text}"',
            ],
        )
    if best_ratio >= FUZZY_WEAK_RATIO:
        return (
            FUZZY_WEAK_CONFIDENCE,
            [
                f'name similarity {best_ratio:.0f}% to "{sender.display_name}" '
                f"on line {best_index}",
                f'header line {best_index}: "{best_text}"',
            ],
        )
    return (0.0, [])


def identify_sender(doc: Document, registry: Sequence[Sender]) -> SenderMatch | None:
    """Identify who a letter claims to be from. ``None`` when nothing matches.

    Returning ``None`` is a first-class outcome: the scam engine turns it into
    an UNKNOWN_SENDER signal and an UNVERIFIED verdict rather than a guess.
    """
    header = header_zone(doc)
    if not header:
        return None

    doc_digits = _document_digits(doc)
    header_zips = _header_zips(header)

    candidates: list[_Candidate] = []
    for sender in registry:
        confidence, evidence = _base_score(sender, header)
        if confidence <= 0.0:
            continue

        matched_phone = _phone_in_document(sender, doc_digits)
        if matched_phone is not None:
            confidence += PHONE_BOOST
            evidence.append(
                f"registry phone number {matched_phone} appears in the letter"
            )
        for zip_code in header_zips:
            if zip_prefix_matches(zip_code, sender):
                confidence += ZIP_BOOST
                evidence.append(
                    f"return ZIP {zip_code} is a known {sender.display_name} mailing ZIP"
                )
                break

        confidence = round(min(confidence, CONFIDENCE_CAP), 4)
        candidates.append(
            _Candidate(sender=sender, confidence=confidence, evidence=tuple(evidence))
        )

    if not candidates:
        return None
    # Highest confidence wins; ties break by sender id ascending so the result
    # never depends on file order.
    candidates.sort(key=lambda c: (-c.confidence, c.sender.id))
    best = candidates[0]
    if best.confidence + _EPSILON < MIN_CONFIDENCE:
        return None
    return SenderMatch(
        sender=best.sender,
        confidence=best.confidence,
        evidence=list(best.evidence),
    )
