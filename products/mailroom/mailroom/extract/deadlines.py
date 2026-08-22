r"""Relative-deadline phrases and the deadline arithmetic (deterministic).

This is the file that decides when somebody loses their coverage, so it does
arithmetic and shows its work. Every :class:`~mailroom.types.Deadline` carries
a ``computation`` sentence naming the anchor date, the number of days, and the
resulting date, so a reader can check the math against the letter.

Phrases recognized (the SPEC's normative pattern plus the other shapes
American official mail uses), all with ``\s+`` between words because sentences
wrap mid-phrase:

* ``within 30 days of|after|from <anchor>``            (SPEC normative)
* ``you have 30 days from|after|of <anchor>``          (the commonest shape in
  American benefits mail, and previously unmatched: the letter got a card with
  no deadline section at all)
* ``no later than 60 days from <anchor>`` / ``not later than ...``
* ``postmarked within 21 days of <anchor>``            (span includes the word
  ``postmarked`` so the card quotes the whole requirement)
* ``within 3 weeks of <anchor>``                       (weeks -> 7n days)
* ``within 30 calendar days of <anchor>``

Anchors are the notice itself (``the date of this notice``, ``this notice``,
``the notice date``, ``the date shown above``, ...) or its receipt (``the date
you receive this notice``, ``receiving this notice``, ``receipt of this
notice``, ...). Receipt-anchored windows use any MAIL_ALLOWANCE the letter
itself states ("we assume you received this notice 5 days after the date on
it"); with no stated allowance the window is counted from the notice date and
the computation string SAYS it is the earliest possible start rather than
silently guessing a mail delay.

Deliberate gaps, documented rather than guessed:

* ``within 30 business days`` produces no Deadline: business-day arithmetic
  needs a holiday calendar, and counting it as calendar days would produce a
  deadline that is wrong in the dangerous direction. It is no longer silent,
  though -- :func:`uncomputable_windows` returns a sentence naming the window
  and telling the reader to count it on a calendar, which M6 puts on the card.
* ``within 48 hours`` produces no Deadline: this product's deadlines are dates,
  and an hour-scale threat is a scam signal (M2), not a calendar entry.
* An anchorless ``you must respond within 30 days`` produces nothing. There is
  no defensible anchor to count from, and a made-up one is a made-up deadline.
* ``reply by the date shown above`` is not turned into a deadline here; the
  date it points at is captured on its own labelled line by
  ``extract_dates`` (the cue list includes ``due``/``due by``/``reply by``).
"""

from __future__ import annotations

import datetime as dt
import re
from typing import Final, Sequence

from mailroom.types import (
    Deadline,
    DeadlineBasis,
    Document,
    ExtractedFact,
    FactKind,
    OcrPage,
    format_long_date,
)

from ._common import drop_overlapping, line_text_containing, make_fact
from .dates import notice_date_was_inferred

EXTRACTOR_RELATIVE: Final[str] = "extract.relative_deadlines/v1"
EXTRACTOR_MAIL_ALLOWANCE: Final[str] = "extract.mail_allowance/v1"

_NOTICE_ANCHORS: Final[tuple[str, ...]] = (
    r"the\s+date\s+of\s+this\s+notice",
    r"the\s+date\s+on\s+this\s+notice",
    r"the\s+date\s+of\s+this\s+letter",
    r"the\s+date\s+on\s+this\s+letter",
    r"the\s+date\s+of\s+this\s+bill",
    r"the\s+date\s+shown\s+above",
    r"the\s+date\s+above",
    r"the\s+notice\s+date",
    r"this\s+notice",
    r"this\s+letter",
)
_RECEIPT_ANCHORS: Final[tuple[str, ...]] = (
    r"the\s+date\s+you\s+receive\s+this\s+notice",
    r"the\s+date\s+you\s+receive\s+this\s+letter",
    r"the\s+day\s+you\s+receive\s+this\s+notice",
    r"you\s+receive\s+this\s+notice",
    r"you\s+receive\s+this\s+letter",
    r"receiving\s+this\s+notice",
    r"receiving\s+this\s+letter",
    r"receipt\s+of\s+this\s+notice",
    r"receipt\s+of\s+this\s+letter",
)
# Longest first: alternation is leftmost-first, not longest-match.
_ANCHOR: Final[str] = "(?:%s)" % "|".join(
    sorted((*_NOTICE_ANCHORS, *_RECEIPT_ANCHORS), key=lambda p: (-len(p), p))
)
_DAYS_UNIT: Final[str] = r"(?:calendar\s+)?days?"
_WEEKS_UNIT: Final[str] = r"weeks?"

# (pattern, days-per-unit). Group 1 is always the count.
RELATIVE_DEADLINE_PATTERNS: Final[tuple[tuple[re.Pattern[str], int], ...]] = (
    # SPEC normative shape.
    (re.compile(rf"(?i)within\s+(\d{{1,3}})\s+{_DAYS_UNIT}\s+(?:of|after|from)\s+{_ANCHOR}"), 1),
    # "You have 30 days from the date of this notice to ..." -- the single most
    # common way American benefits mail states a deadline.
    (
        re.compile(
            rf"(?i)(?:you\s+)?have\s+(\d{{1,3}})\s+{_DAYS_UNIT}"
            rf"\s+(?:from|after|of|following)\s+{_ANCHOR}"
        ),
        1,
    ),
    (
        re.compile(
            rf"(?i)(?:you\s+)?have\s+(\d{{1,3}})\s+{_WEEKS_UNIT}"
            rf"\s+(?:from|after|of|following)\s+{_ANCHOR}"
        ),
        7,
    ),
    (re.compile(rf"(?i)within\s+(\d{{1,3}})\s+{_WEEKS_UNIT}\s+(?:of|after|from)\s+{_ANCHOR}"), 7),
    (
        re.compile(
            rf"(?i)postmarked\s+within\s+(\d{{1,3}})\s+{_DAYS_UNIT}\s+(?:of|after|from)\s+{_ANCHOR}"
        ),
        1,
    ),
    (
        re.compile(
            rf"(?i)(?:no|not)\s+later\s+than\s+(\d{{1,3}})\s+{_DAYS_UNIT}"
            rf"\s+(?:from|after|of)\s+{_ANCHOR}"
        ),
        1,
    ),
    (
        re.compile(
            rf"(?i)(?:no|not)\s+later\s+than\s+(\d{{1,3}})\s+{_WEEKS_UNIT}"
            rf"\s+(?:from|after|of)\s+{_ANCHOR}"
        ),
        7,
    ),
)

# "within 30 business days of the date of this notice" / "you have 30 business
# days ...". RECOGNIZED but never turned into a date: counting business days
# needs a holiday calendar, and counting them as calendar days would land the
# deadline earlier than the letter allows. Reported to the reader instead --
# see :func:`uncomputable_windows`.
BUSINESS_DAYS_PATTERNS: Final[tuple[re.Pattern[str], ...]] = (
    re.compile(
        rf"(?i)(?:within|no\s+later\s+than|not\s+later\s+than|(?:you\s+)?have)"
        rf"\s+(\d{{1,3}})\s+business\s+days?"
        rf"(?:\s+(?:of|after|from|following)\s+{_ANCHOR})?"
    ),
)

# "We assume you received this notice 5 days after the date on it."
MAIL_ALLOWANCE_RE: Final[re.Pattern[str]] = re.compile(
    r"(?i)(?:assume|assumed|consider|considered|presume|presumed)\s+(?:that\s+)?"
    r"(?:you\s+)?(?:to\s+have\s+)?received\s+this\s+(?:notice|letter)"
    r"\s+(\d{1,2})\s+days\s+after"
)

# Words that mean the window starts when the letter ARRIVES, not when it was
# dated (SPEC: 'receive'/'receiving'/'receipt' in the matched phrase).
RECEIPT_WORDS_RE: Final[re.Pattern[str]] = re.compile(r"(?i)receiv(?:e|ed|ing)|receipt")

MAX_RELATIVE_DAYS: Final[int] = 999


def extract_relative_deadlines(page: OcrPage) -> list[ExtractedFact]:
    """RELATIVE_DEADLINE facts (normalized = whole days) and MAIL_ALLOWANCE facts.

    ``for the last 30 days`` is not a deadline and must not match: every
    pattern requires an explicit ``within``/``no later than`` opener AND an
    anchor phrase naming the notice or its receipt.
    """
    text = page.text
    candidates: dict[tuple[int, int], int] = {}
    for pattern, days_per_unit in RELATIVE_DEADLINE_PATTERNS:
        for match in pattern.finditer(text):
            count = int(match.group(1))
            days = count * days_per_unit
            if not 0 < days <= MAX_RELATIVE_DAYS:
                continue
            candidates[(match.start(), match.end())] = days

    facts = [
        make_fact(
            page, FactKind.RELATIVE_DEADLINE, start, end, candidates[(start, end)],
            EXTRACTOR_RELATIVE,
        )
        for start, end in drop_overlapping(list(candidates))
    ]

    for match in MAIL_ALLOWANCE_RE.finditer(text):
        facts.append(
            make_fact(
                page, FactKind.MAIL_ALLOWANCE, match.start(), match.end(),
                int(match.group(1)), EXTRACTOR_MAIL_ALLOWANCE,
            )
        )
    facts.sort(key=lambda f: f.char_start)
    return facts


def _is_receipt_anchored(fact: ExtractedFact) -> bool:
    return RECEIPT_WORDS_RE.search(fact.raw_text) is not None


def _page_for(doc: Document, page_index: int) -> OcrPage | None:
    for page in doc.pages:
        if page.page_index == page_index:
            return page
    return None


def _pick(facts: Sequence[ExtractedFact], kind: FactKind, page_index: int) -> ExtractedFact | None:
    """First fact of ``kind`` on this page, else the first one anywhere."""
    same_page = [f for f in facts if f.kind is kind and f.page_index == page_index]
    if same_page:
        return same_page[0]
    anywhere = [f for f in facts if f.kind is kind]
    return anywhere[0] if anywhere else None


def compute_deadlines(
    doc: Document,
    facts: Sequence[ExtractedFact],
    *,
    as_of: dt.date | None = None,
) -> list[Deadline]:
    """Turn deadline facts into real dates, each with its arithmetic shown.

    * DEADLINE_DATE fact -> EXPLICIT_DATE, quoting the letter's own line.
    * RELATIVE_DEADLINE fact -> notice date + N days (COMPUTED_FROM_NOTICE_DATE).
      Without a NOTICE_DATE fact there is nothing to count from, so the phrase
      is skipped rather than anchored to a guess.

    Duplicate (due_date, basis) pairs collapse to the first occurrence; nothing
    else is dropped, including a deadline that lands on the notice date itself.
    """
    deadlines: list[Deadline] = []
    seen: set[tuple[dt.date, DeadlineBasis]] = set()

    for fact in facts:
        deadline: Deadline | None = None
        if fact.kind is FactKind.DEADLINE_DATE:
            deadline = _explicit_deadline(doc, fact)
        elif fact.kind is FactKind.RELATIVE_DEADLINE:
            deadline = _computed_deadline(facts, fact)
        if deadline is None:
            continue
        key = (deadline.due_date, deadline.basis)
        if key in seen:
            continue
        seen.add(key)
        if as_of is not None:
            deadline.days_from_now = deadline.days_from(as_of)
        deadlines.append(deadline)
    return deadlines


def _explicit_deadline(doc: Document, fact: ExtractedFact) -> Deadline:
    page = _page_for(doc, fact.page_index)
    quoted = line_text_containing(page, fact.char_start) if page is not None else ""
    if not quoted:
        quoted = fact.raw_text
    return Deadline(
        due_date=fact.as_date(),
        basis=DeadlineBasis.EXPLICIT_DATE,
        source=fact,
        computation=f'Stated in the letter: "{quoted}"',
    )


def _computed_deadline(
    facts: Sequence[ExtractedFact], fact: ExtractedFact
) -> Deadline | None:
    notice = _pick(facts, FactKind.NOTICE_DATE, fact.page_index)
    if notice is None:
        return None  # nothing to count from: emit nothing, never a guess
    notice_date = notice.as_date()
    days = fact.as_int()
    long_notice = format_long_date(notice_date)
    if notice_date_was_inferred(notice):
        # The anchor was NOT read off a label; say so in the one sentence the
        # reader is invited to check the machine with.
        anchor_phrase = (
            f"{long_notice}, the first date printed on the letter "
            "(no notice date was labelled)"
        )
    else:
        anchor_phrase = f"the notice date {long_notice}"

    if _is_receipt_anchored(fact):
        allowance = _pick(facts, FactKind.MAIL_ALLOWANCE, fact.page_index)
        if allowance is not None:
            extra = allowance.as_int()
            due = notice_date + dt.timedelta(days=days + extra)
            computation = (
                f"{days} days after receipt, plus the {extra}-day receipt assumption "
                f"stated in the letter, counted from {anchor_phrase}: "
                f"{format_long_date(due)}"
            )
        else:
            due = notice_date + dt.timedelta(days=days)
            computation = (
                f"{days} days after receipt; counted from {anchor_phrase} "
                f"(earliest possible start): {format_long_date(due)}"
            )
    else:
        due = notice_date + dt.timedelta(days=days)
        computation = (
            f"{days} days from {anchor_phrase}: {format_long_date(due)}"
        )

    return Deadline(
        due_date=due,
        basis=DeadlineBasis.COMPUTED_FROM_NOTICE_DATE,
        source=fact,
        computation=computation,
        anchor=notice,
    )


def uncomputable_windows(doc: Document, facts: Sequence[ExtractedFact]) -> list[str]:
    """Plain-English notes for deadline windows this code refuses to date.

    A ``within 30 business days`` window is a real deadline the reader has to
    meet; it is just not one this product can turn into a calendar date
    without a holiday calendar, and counting it as 30 calendar days would land
    the date EARLIER than the letter allows. Before, such a phrase simply
    vanished and the card said nothing at all. Now M6 puts these sentences in
    "Do next", so the reader is told the window exists and told to count it
    themselves.
    """
    notes: list[str] = []
    seen: set[int] = set()
    notice = _pick(facts, FactKind.NOTICE_DATE, 0)
    for pattern in BUSINESS_DAYS_PATTERNS:
        for match in pattern.finditer(doc.text):
            days = int(match.group(1))
            if days in seen:
                continue
            seen.add(days)
            if notice is not None:
                anchor = f" from {format_long_date(notice.as_date())}"
            else:
                anchor = ""
            notes.append(
                f"This letter gives you {days} business days{anchor}. Mailroom "
                "counts calendar days only, so it does not turn business days "
                "into a date: count the working days on a calendar yourself, "
                "and do not count weekends or public holidays."
            )
    return notes


def primary_deadline(deadlines: Sequence[Deadline]) -> Deadline | None:
    """The one to put on the card: earliest date; an explicit date breaks ties."""
    if not deadlines:
        return None
    return min(
        enumerate(deadlines),
        key=lambda pair: (
            pair[1].due_date,
            0 if pair[1].basis is DeadlineBasis.EXPLICIT_DATE else 1,
            pair[0],
        ),
    )[1]


__all__ = [
    "EXTRACTOR_RELATIVE",
    "EXTRACTOR_MAIL_ALLOWANCE",
    "RELATIVE_DEADLINE_PATTERNS",
    "MAIL_ALLOWANCE_RE",
    "BUSINESS_DAYS_PATTERNS",
    "extract_relative_deadlines",
    "compute_deadlines",
    "uncomputable_windows",
    "primary_deadline",
]
