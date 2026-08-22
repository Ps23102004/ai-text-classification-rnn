r"""Phone-number extraction (deterministic).

North American numbers in the shapes official mail prints them:
``1-800-829-8310``, ``(800) 829-8310``, ``800.829.8310``, ``+1 800 829 8310``.
Normalized to ``+1`` plus ten digits so M2 can compare a printed number against
the registry's official numbers -- the check that catches a scam letter telling
the reader to call an "IRS hotline" that the IRS does not own.

Gap: extensions ("x2214") are not captured, and non-NANP international numbers
are not parsed. Both are out of scope for US official mail and neither can be
normalized correctly without a phone-number library this build cannot add.
"""

from __future__ import annotations

import re
from typing import Final

from mailroom.types import ExtractedFact, FactKind, OcrPage

from ._common import dedupe_by_normalized, make_fact

EXTRACTOR_PHONES: Final[str] = "extract.phones/v1"

PHONE_RE: Final[re.Pattern[str]] = re.compile(
    r"(?<!\d)(?:\+?1[-. ]?)?(?:\(\d{3}\)\s?|\d{3}[-. ])\d{3}[-. ]\d{4}(?!\d)"
)


def normalize_phone(raw: str) -> str | None:
    """'1-800-829-8310' -> '+18008298310'; None when it is not 10/11 digits."""
    digits = re.sub(r"\D", "", raw)
    if len(digits) == 11 and digits.startswith("1"):
        digits = digits[1:]
    if len(digits) != 10:
        return None
    return "+1" + digits


def extract_phone_numbers(page: OcrPage) -> list[ExtractedFact]:
    """PHONE facts, deduped by normalized value (first occurrence wins)."""
    text = page.text
    facts: list[ExtractedFact] = []
    for match in PHONE_RE.finditer(text):
        normalized = normalize_phone(match.group(0))
        if normalized is None:
            continue
        facts.append(
            make_fact(page, FactKind.PHONE, match.start(), match.end(), normalized, EXTRACTOR_PHONES)
        )
    return dedupe_by_normalized(facts)


__all__ = ["EXTRACTOR_PHONES", "PHONE_RE", "normalize_phone", "extract_phone_numbers"]
