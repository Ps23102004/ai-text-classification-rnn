r"""URL and email extraction (deterministic).

A host is only reported when it ends in a TLD this product recognizes, so
``Inc.`` , ``a.m.`` and ``U.S.`` are not mistaken for web addresses. The
normalized value is the bare lowercased host with a leading ``www.`` removed
and any path dropped -- that is the form M2 compares against a sender's
official domains, which is how ``irs-refund-gov.com`` gets caught pretending
to be the IRS.

Trailing sentence punctuation is trimmed from the span BEFORE the fact is
built, so ``www.midlandcredit.com,`` yields raw_text ``www.midlandcredit.com``
at a span that still reads back verbatim from the page.
"""

from __future__ import annotations

import re
from typing import Final

from mailroom.types import ExtractedFact, FactKind, OcrPage

from ._common import dedupe_by_normalized, make_fact, trim_span

EXTRACTOR_URLS: Final[str] = "extract.urls/v1"
EXTRACTOR_EMAILS: Final[str] = "extract.emails/v1"

KNOWN_TLDS: Final[tuple[str, ...]] = ("com", "org", "net", "gov", "us", "edu", "info", "io")
_TLD_ALT: Final[str] = "|".join(KNOWN_TLDS)

URL_RE: Final[re.Pattern[str]] = re.compile(
    rf"(?i)\b(?:https?://)?(?:[a-z0-9](?:[a-z0-9-]*[a-z0-9])?\.)+(?:{_TLD_ALT})\b(?:/[^\s]*)?"
)
EMAIL_RE: Final[re.Pattern[str]] = re.compile(
    rf"(?i)\b[a-z0-9._%+-]+@(?:[a-z0-9](?:[a-z0-9-]*[a-z0-9])?\.)+(?:{_TLD_ALT})\b"
)


def normalize_host(raw: str) -> str | None:
    """'https://WWW.IRS.gov/payments' -> 'irs.gov'; None when there is no host."""
    text = raw.strip().lower()
    text = re.sub(r"^https?://", "", text)
    text = re.split(r"[/?#]", text, maxsplit=1)[0]
    text = text.strip(".,;:")
    if text.startswith("www."):
        text = text[4:]
    return text or None


def extract_urls(page: OcrPage) -> list[ExtractedFact]:
    """URL facts (normalized = bare host), deduped by host, first occurrence wins."""
    text = page.text
    facts: list[ExtractedFact] = []
    for match in URL_RE.finditer(text):
        start, end = trim_span(text, match.start(), match.end())
        if end <= start:
            continue
        normalized = normalize_host(text[start:end])
        if normalized is None:
            continue
        facts.append(make_fact(page, FactKind.URL, start, end, normalized, EXTRACTOR_URLS))
    return dedupe_by_normalized(facts)


def extract_emails(page: OcrPage) -> list[ExtractedFact]:
    """EMAIL facts (normalized = lowercased address), deduped."""
    text = page.text
    facts: list[ExtractedFact] = []
    for match in EMAIL_RE.finditer(text):
        start, end = trim_span(text, match.start(), match.end())
        if end <= start:
            continue
        facts.append(
            make_fact(page, FactKind.EMAIL, start, end, text[start:end].lower(), EXTRACTOR_EMAILS)
        )
    return dedupe_by_normalized(facts)


__all__ = [
    "EXTRACTOR_URLS",
    "EXTRACTOR_EMAILS",
    "KNOWN_TLDS",
    "URL_RE",
    "EMAIL_RE",
    "normalize_host",
    "extract_urls",
    "extract_emails",
]
