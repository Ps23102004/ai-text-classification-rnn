r"""Calendar-date extraction and notice-date anchoring (deterministic).

THE MODEL READS. THE CODE DECIDES: nothing in this file consults a model. A
date reaches an action card only if a regex found it verbatim on the page and
``dateparser`` (STRICT_PARSING) agreed it is a real calendar date.

Formats recognized (all normative SPEC formats plus the extra shapes American
official mail actually prints; every candidate is still handed to dateparser,
so a shape that is not a real date is dropped):

* ``September 4, 2026`` / ``SEPTEMBER 4, 2026`` / ``Sept. 4, 2026``
* ``September 4 2026`` (comma lost to OCR)
* ``4 September 2026``
* ``9/4/2026``, ``9-4-2026``
* ``2026-09-04``

Month names are matched case-sensitively (Title Case or ALL CAPS) on purpose:
lowercase ``may`` is the English modal verb, and "service may be disconnected"
must never look like a date.

Deliberate gaps (documented rather than guessed):

* Two-digit years (``9/4/26``) are NOT parsed. "September 4, 1926" and
  "September 4, 2026" are the same string to a 2-digit year and this product
  cannot afford a coin flip on a coverage deadline.
* Bare ``Month YYYY`` (no day) is not a full calendar date and is skipped.
* Date RANGES ("between January 2026 and June 2026") produce no facts.
"""

from __future__ import annotations

import datetime as dt
import re
from typing import Final

import dateparser

from mailroom.types import ExtractedFact, FactKind, OcrPage

from ._common import drop_overlapping, line_index_of, make_fact

EXTRACTOR_DATES: Final[str] = "extract.dates/v1"
EXTRACTOR_NOTICE_DATE: Final[str] = "extract.notice_date/v1"
#: Notice date taken from an UNLABELLED header line (priority 2). Carried as a
#: distinct extractor name so downstream arithmetic can say out loud that the
#: anchor was inferred rather than read off a label -- see
#: ``mailroom.extract.deadlines._computed_deadline``.
EXTRACTOR_NOTICE_DATE_INFERRED: Final[str] = "extract.notice_date_inferred/v1"

_MONTH_FULL: Final[tuple[str, ...]] = (
    "January", "February", "March", "April", "May", "June",
    "July", "August", "September", "October", "November", "December",
)
_MONTH_ABBR: Final[tuple[str, ...]] = (
    "Jan", "Feb", "Mar", "Apr", "Jun", "Jul", "Aug", "Sept", "Sep", "Oct", "Nov", "Dec",
)


def _month_alternation() -> str:
    """Title-case and ALL-CAPS month names, longest first (never lowercase)."""
    names: list[str] = []
    for name in (*_MONTH_FULL, *_MONTH_ABBR):
        names.append(name)
        names.append(name.upper())
    unique = sorted(set(names), key=lambda s: (-len(s), s))
    return "|".join(unique)


MONTH_RE: Final[str] = f"(?:{_month_alternation()})"

# Candidate shapes. Each must be a FULL calendar date (month, day, year).
DATE_PATTERNS: Final[tuple[re.Pattern[str], ...]] = (
    # September 4, 2026 (SPEC normative) -- \s+ so a wrapped date still matches.
    re.compile(rf"\b{MONTH_RE}\.?\s+\d{{1,2}},\s+\d{{4}}\b"),
    # September 4 2026 (comma lost to OCR)
    re.compile(rf"\b{MONTH_RE}\.?\s+\d{{1,2}}\s+\d{{4}}\b"),
    # 4 September 2026 (SPEC normative)
    re.compile(rf"\b\d{{1,2}}\s+{MONTH_RE}\.?,?\s+\d{{4}}\b"),
    # 9/4/2026 (SPEC normative)
    re.compile(r"\b\d{1,2}/\d{1,2}/\d{4}\b"),
    # 9-4-2026
    re.compile(r"\b\d{1,2}-\d{1,2}-\d{4}\b"),
    # 2026-09-04
    re.compile(r"\b\d{4}-\d{2}-\d{2}\b"),
)

# A date is a DEADLINE_DATE when one of these cues appears in the 60 characters
# of page text preceding it (SPEC normative list; \s+ between words).
DEADLINE_CUE_RE: Final[re.Pattern[str]] = re.compile(
    r"(?i)(no\s+later\s+than|not\s+later\s+than|due\s+by|due|deadline"
    r"|receive\s+it\s+by|respond\s+by|reply\s+by|is\s+due\s+by|postmarked\s+by"
    r"|\bby\b|before|on\s+or\s+after|disconnect\w*\s+on)"
)
CUE_WINDOW_CHARS: Final[int] = 60

# A header line that LABELS the date of the notice. The SPEC's normative pair
# is "Notice date:" / "Date:"; the rest are the labels American official mail
# actually prints ("Bill date:", "Statement Date:", "Date of this notice:").
# Every one of them is a label a human would read as "this is when it was
# sent" -- which is exactly what makes the date on it safe to anchor to.
NOTICE_DATE_LINE_RE: Final[re.Pattern[str]] = re.compile(
    r"(?i)^\s*(?:(?:notice|bill|statement|letter|invoice|issue|mailing|mailed)\s+date"
    r"|date\s+(?:of\s+(?:this\s+)?(?:notice|letter|bill|statement)|issued|mailed|printed)"
    r"|date)\s*[:]"
)
NOTICE_DATE_HEADER_LINES: Final[int] = 20
NOTICE_DATE_FALLBACK_LINES: Final[int] = 15

_MIN_YEAR: Final[int] = 1900
_MAX_YEAR: Final[int] = 2100


def parse_date_text(candidate: str) -> dt.date | None:
    """Normalize ONE candidate substring to a date, or None.

    dateparser is called on the candidate substring only -- never on a page or
    a paragraph (SPEC: MUST NOT call dateparser on whole pages). STRICT_PARSING
    rejects anything that is not a complete date, so no "today" default and no
    relative-phrase surprises can leak in.
    """
    text = " ".join(candidate.split())  # a wrapped date arrives with a newline
    try:
        parsed = dateparser.parse(text, languages=["en"], settings={"STRICT_PARSING": True})
    except Exception:  # dateparser raises assorted things on hostile input
        return None
    if parsed is None:
        return None
    if not _MIN_YEAR <= parsed.year <= _MAX_YEAR:
        return None
    return parsed.date()


def _is_deadline_context(text: str, start: int, end: int) -> bool:
    """True when a deadline cue sits in the 60 chars before the match (or on it)."""
    window = text[max(0, start - CUE_WINDOW_CHARS) : end]
    return DEADLINE_CUE_RE.search(window) is not None


def extract_dates(page: OcrPage) -> list[ExtractedFact]:
    """Every full calendar date on the page, as DATE or DEADLINE_DATE facts.

    Kind is DEADLINE_DATE when a deadline cue matches within the 60 characters
    preceding the date (or on the date itself); otherwise DATE.
    """
    text = page.text
    # Parse FIRST, then drop overlaps, so a candidate dateparser rejects
    # ("February 30, 2026") can never suppress a valid overlapping one.
    parsed: dict[tuple[int, int], dt.date] = {}
    for pattern in DATE_PATTERNS:
        for match in pattern.finditer(text):
            span = (match.start(), match.end())
            if span in parsed:
                continue
            value = parse_date_text(match.group(0))
            if value is None:
                continue  # dateparser rejected it: prefer nothing over a guess
            parsed[span] = value

    facts: list[ExtractedFact] = []
    for start, end in drop_overlapping(list(parsed)):
        kind = FactKind.DEADLINE_DATE if _is_deadline_context(text, start, end) else FactKind.DATE
        facts.append(make_fact(page, kind, start, end, parsed[(start, end)], EXTRACTOR_DATES))
    return facts


def find_notice_date(page: OcrPage) -> ExtractedFact | None:
    """THE date of the notice -- not every date on the page.

    Priority 1: a line in the first 20 lines whose LABEL says this is the date
    of the notice (``Notice date:``, ``Bill date:``, ``Date of this letter:``,
    plain ``Date:``, ...); the date printed on that line is the notice date,
    and the returned fact carries ``EXTRACTOR_NOTICE_DATE``.

    Priority 2: no label anywhere, and exactly ONE plain DATE (never a
    DEADLINE_DATE) sits on a line before line 15 -- the top-of-page date block
    of a letter that did not label it. That date is used, but the returned
    fact carries ``EXTRACTOR_NOTICE_DATE_INFERRED`` so every downstream
    computation can say the anchor was inferred.

    When the header holds MORE THAN ONE unlabelled date -- a billing-plan
    period line above the bill date, a service period, a "for the month of"
    line -- this returns None. Picking the first one and then printing "21
    days from the notice date September 1, 2026" as though it had been read
    off a label is how a reader loses power fourteen days early; there is no
    defensible anchor here, so nothing is anchored (M6 then tells the reader
    plainly that no deadline was found).

    Returns a NEW fact of kind NOTICE_DATE over the same span, so the original
    DATE fact keeps its own provenance.
    """
    date_facts = [
        f for f in extract_dates(page)
        if f.kind in (FactKind.DATE, FactKind.DEADLINE_DATE)
    ]
    if not date_facts:
        return None

    spans = page.line_spans()
    for line_no, line in enumerate(page.lines[:NOTICE_DATE_HEADER_LINES]):
        if not NOTICE_DATE_LINE_RE.match(line.text):
            continue
        line_start, line_end = spans[line_no]
        on_line = [f for f in date_facts if line_start <= f.char_start <= line_end]
        if not on_line:
            continue
        # A labelled notice-date line wins even if a cue word made the date
        # look like a deadline; prefer a plain DATE when the line holds both.
        chosen = next((f for f in on_line if f.kind is FactKind.DATE), on_line[0])
        return _as_notice_date(page, chosen, EXTRACTOR_NOTICE_DATE)

    header_dates = [
        f
        for f in date_facts
        if f.kind is FactKind.DATE
        and 0 <= line_index_of(page, f.char_start) < NOTICE_DATE_FALLBACK_LINES
    ]
    if len(header_dates) == 1:
        return _as_notice_date(page, header_dates[0], EXTRACTOR_NOTICE_DATE_INFERRED)
    return None


def notice_date_was_inferred(fact: ExtractedFact | None) -> bool:
    """True when this NOTICE_DATE came from an unlabelled header line."""
    return fact is not None and fact.extractor == EXTRACTOR_NOTICE_DATE_INFERRED


def _as_notice_date(page: OcrPage, fact: ExtractedFact, extractor: str) -> ExtractedFact:
    return make_fact(
        page,
        FactKind.NOTICE_DATE,
        fact.char_start,
        fact.char_end,
        fact.as_date(),
        extractor,
    )


__all__ = [
    "EXTRACTOR_DATES",
    "EXTRACTOR_NOTICE_DATE",
    "EXTRACTOR_NOTICE_DATE_INFERRED",
    "MONTH_RE",
    "DATE_PATTERNS",
    "DEADLINE_CUE_RE",
    "CUE_WINDOW_CHARS",
    "NOTICE_DATE_LINE_RE",
    "parse_date_text",
    "extract_dates",
    "find_notice_date",
    "notice_date_was_inferred",
]
