r"""ZIP codes and postal address blocks (deterministic).

ZIP extraction requires state-abbreviation context (``OH 43215``) so that a
PO box, an account number, or a tax year can never be reported as a ZIP. M2
compares header-zone ZIPs against a sender's real return ZIPs, so a false ZIP
here would become a false scam signal there.

Address blocks are the letterhead and recipient blocks: a run of two to four
consecutive non-blank lines ending in a ``City, ST 12345`` line, where the
lines above it look like a street line, a PO box, a unit line, or an ALL-CAPS
name. A single line is only accepted when it carries a street number itself
(``Service address: 4418 W ADDISON ST, CHICAGO, IL 60641``), and the label
prefix is excluded from the span. Anything looser starts inventing addresses
out of prose, so this stops here.
"""

from __future__ import annotations

import re
from typing import Final

from mailroom.types import ExtractedFact, FactKind, OcrPage

from ._common import make_fact

EXTRACTOR_ZIPS: Final[str] = "extract.zip_codes/v1"
EXTRACTOR_ADDRESSES: Final[str] = "extract.addresses/v1"

ZIP_RE: Final[re.Pattern[str]] = re.compile(r"\b[A-Z]{2}\s+(\d{5})(?:-\d{4})?\b")
CITY_STATE_ZIP_RE: Final[re.Pattern[str]] = re.compile(r"^(.+),\s+[A-Z]{2}\s+\d{5}(?:-\d{4})?$")
_STREET_RE: Final[re.Pattern[str]] = re.compile(
    r"(?i)^(?:p\.?\s?o\.?\s+box|post\s+office\s+box|rr\s+\d|hc\s+\d|\d+\s+\S)"
)
_UNIT_RE: Final[re.Pattern[str]] = re.compile(
    r"(?i)^(?:apt|apartment|suite|ste|unit|floor|fl|attn|attention|c/o)\b"
)
_LABEL_RE: Final[re.Pattern[str]] = re.compile(r"^[A-Za-z][A-Za-z ]{0,30}:\s*")
_STREET_IN_LINE_RE: Final[re.Pattern[str]] = re.compile(r"\b\d+\s+[A-Za-z]")

MAX_ADDRESS_LINES: Final[int] = 4


def extract_zip_codes(page: OcrPage) -> list[ExtractedFact]:
    """ZIP_CODE facts; the span covers the five digits only."""
    text = page.text
    facts: list[ExtractedFact] = []
    for match in ZIP_RE.finditer(text):
        start, end = match.start(1), match.end(1)
        facts.append(
            make_fact(page, FactKind.ZIP_CODE, start, end, match.group(1), EXTRACTOR_ZIPS)
        )
    return facts


def _looks_like_address_line(line_text: str) -> bool:
    stripped = line_text.strip()
    if not stripped:
        return False
    if _STREET_RE.match(stripped) or _UNIT_RE.match(stripped):
        return True
    letters = [c for c in stripped if c.isalpha()]
    if len(letters) >= 2 and sum(c.isupper() for c in letters) / len(letters) >= 0.6:
        return True
    return False


def extract_addresses(page: OcrPage) -> list[ExtractedFact]:
    """ADDRESS facts (normalized = the block on one line).

    Additive to the SPEC's named M3 extractors: ``FactKind.ADDRESS`` exists in
    the shared types and the return/recipient blocks are the provenance a
    reader needs to see who a letter claims to be from.
    """
    spans = page.line_spans()
    facts: list[ExtractedFact] = []
    used_lines: set[int] = set()
    text = page.text

    for index, line in enumerate(page.lines):
        if index in used_lines or not CITY_STATE_ZIP_RE.match(line.text):
            continue
        first = index
        while (
            first - 1 >= 0
            and first - 1 not in used_lines
            and index - (first - 1) < MAX_ADDRESS_LINES
            and _looks_like_address_line(page.lines[first - 1].text)
        ):
            first -= 1

        if first == index:
            offset = 0
            label = _LABEL_RE.match(line.text)
            if label is not None:
                offset = label.end()
            remainder = line.text[offset:]
            if not _STREET_IN_LINE_RE.search(remainder.split(",")[0]):
                continue
            start = spans[index][0] + offset
            end = spans[index][1]
        else:
            start = spans[first][0]
            end = spans[index][1]

        used_lines.update(range(first, index + 1))
        raw = text[start:end]
        facts.append(
            make_fact(
                page, FactKind.ADDRESS, start, end, " ".join(raw.split()), EXTRACTOR_ADDRESSES
            )
        )
    return facts


__all__ = [
    "EXTRACTOR_ZIPS",
    "EXTRACTOR_ADDRESSES",
    "ZIP_RE",
    "CITY_STATE_ZIP_RE",
    "extract_zip_codes",
    "extract_addresses",
]
