r"""Currency extraction and owed-amount selection (deterministic).

Official mail prints money in a mess of shapes. Handled here:

* ``$2,473.00``, ``$412.87``, ``$ 50``, ``$1980.00`` (no thousands comma)
* ``1,234.56 dollars`` and ``USD 1,234.56`` (table and form styles)
* spelled out: ``one thousand two hundred fifty dollars and forty-two cents``

Every amount becomes an AMOUNT fact with a Decimal quantized to cents and a
verbatim ``raw_text``. Which amount (if any) the reader actually OWES is a
separate, cue-driven decision -- see :func:`select_amount_due`. A refund
("your refund of $1,483.00") is never an amount due: scam mail dangles refunds
to get a reply, and this product must not turn bait into a bill.

Deliberate deviation from the SPEC's normative regex: the comma-grouped
alternative uses ``(?:,\d{3})+`` rather than ``*``. With ``*`` the leftmost
alternative matches ``$198`` inside ``$1980.00`` (regex alternation is
leftmost-first, not longest) and the letter would be read as owing $198
instead of $1,980. Behaviour on every comma-grouped or short amount is
identical to the SPEC regex.

Deliberate gap: a bare number in a table with no ``$``/``USD``/``dollars``
marker is NOT read as money. In a page full of case numbers, ZIP codes, and
tax years, "any number could be a dollar amount" produces confident nonsense.
"""

from __future__ import annotations

import re
from decimal import Decimal, InvalidOperation
from typing import Final, Sequence

from mailroom.types import ExtractedFact, FactKind, OcrPage

from ._common import drop_overlapping, make_fact, phrase_pattern

EXTRACTOR_AMOUNTS: Final[str] = "extract.amounts/v1"

CENTS: Final[Decimal] = Decimal("0.01")

# $2,473.00 | $412.87 | $ 50 | $1980.00
DOLLAR_AMOUNT_RE: Final[re.Pattern[str]] = re.compile(
    r"\$\s?\d{1,3}(?:,\d{3})+(?:\.\d{2})?|\$\s?\d+(?:\.\d{2})?"
)
# 1,234.56 dollars
NUMERIC_DOLLARS_RE: Final[re.Pattern[str]] = re.compile(
    r"(?i)(?:(?<![\d.,$])\d{1,3}(?:,\d{3})+(?:\.\d{2})?\s+dollars\b"
    r"|(?<![\d.,$])\d+(?:\.\d{2})?\s+dollars\b)"
)
# USD 1,234.56 | USD1234
USD_AMOUNT_RE: Final[re.Pattern[str]] = re.compile(
    r"(?i)\bUSD\s?\$?\s?(?:\d{1,3}(?:,\d{3})+(?:\.\d{2})?|\d+(?:\.\d{2})?)\b"
)

_UNITS: Final[dict[str, int]] = {
    "zero": 0, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6,
    "seven": 7, "eight": 8, "nine": 9, "ten": 10, "eleven": 11, "twelve": 12,
    "thirteen": 13, "fourteen": 14, "fifteen": 15, "sixteen": 16,
    "seventeen": 17, "eighteen": 18, "nineteen": 19,
}
_TENS: Final[dict[str, int]] = {
    "twenty": 20, "thirty": 30, "forty": 40, "fifty": 50,
    "sixty": 60, "seventy": 70, "eighty": 80, "ninety": 90,
}
_SCALES: Final[dict[str, int]] = {"hundred": 100, "thousand": 1000, "million": 1000000}
_NUMBER_WORDS: Final[tuple[str, ...]] = tuple(
    sorted({*_UNITS, *_TENS, *_SCALES, "and"}, key=lambda w: (-len(w), w))
)
_WORD_RUN: Final[str] = (
    rf"(?!and\b)(?:{'|'.join(_NUMBER_WORDS)})(?:[\s\-]+(?:{'|'.join(_NUMBER_WORDS)}))*"
)
# one thousand two hundred fifty dollars and forty-two cents
SPELLED_AMOUNT_RE: Final[re.Pattern[str]] = re.compile(
    rf"(?i)\b(?P<whole>{_WORD_RUN})\s+dollars\b"
    rf"(?:\s+and\s+(?P<cents>{_WORD_RUN})\s+cents\b)?"
)

# Owed-amount cues in priority order (SPEC normative list).
AMOUNT_DUE_CUES: Final[tuple[str, ...]] = (
    "proposed amount due",
    "amount due",
    "past due balance",
    "past due amount",
    "current balance",
    "balance owed",
    "overpayment of",
    "tax debt of",
    "debt of",
    "you owe",
    "amount owed",
)
AMOUNT_DUE_WINDOW_CHARS: Final[int] = 80

# A cue is only a LABEL when the next word is not "to"/"for"/"from": in "your
# new monthly benefit amount due to the cost-of-living adjustment is
# $1,847.00", "amount due to" is a preposition, and reading the $1,847.00 that
# follows as a debt overstates what an elderly reader owes the government by
# six times. Same trap in "balance due to a billing correction".
_CUE_NOT_A_LABEL: Final[str] = r"(?!\s+(?:to|for|from|by)\b)"

_CUE_PATTERNS: Final[tuple[tuple[str, re.Pattern[str]], ...]] = tuple(
    (cue, re.compile("(?i)" + phrase_pattern(cue) + _CUE_NOT_A_LABEL))
    for cue in AMOUNT_DUE_CUES
)

# The 80-character window is meant to hold "the rest of this label's own
# sentence". A blank line or a sentence end means the amount that follows
# belongs to a different statement -- most dangerously to the NEXT sentence,
# e.g. "...shown on the enclosed statement.\nWe have already credited the
# payment of $4,500.00 you sent in July."
#
# A single newline is NOT a stop: official mail wraps sentences mid-phrase all
# the time ("this overpayment of\n$312.50"), which is why every phrase pattern
# in M3 joins words with \s+. The cost of the sentence-end rule is that an
# abbreviation ("Midland Credit Management, Inc. $1,247.63") truncates the
# window early -- that direction only ever shows the reader NO amount, which
# is recoverable; the direction this guard prevents is not.
_WINDOW_STOP_RE: Final[re.Pattern[str]] = re.compile(r"\n[ \t]*\n|(?<=[.;])\s")

# Money the letter says the reader does NOT owe: a payment already made, a
# credit already applied. An amount introduced by one of these is never the
# amount due. Deliberately narrow: "refund this overpayment of $3,180.00"
# means the reader owes it back, so bare "refund" is NOT a credit word, and
# neither is bare "payment of" ("make a payment of $50 by ...").
CREDIT_CONTEXT_RE: Final[re.Pattern[str]] = re.compile(
    r"(?i)\b(?:credited|credit\s+of|already\s+(?:paid|received|credited|applied)|"
    r"payments?\s+received|received\s+your\s+payment|"
    r"you\s+(?:have\s+)?(?:already\s+)?paid|do\s+not\s+owe|no\s+longer\s+owe)\b"
)
CREDIT_CONTEXT_CHARS: Final[int] = 40


def words_to_int(phrase: str) -> int | None:
    """'one thousand two hundred fifty' -> 1250; None if anything is unknown.

    Strict on purpose: an unrecognized token means the phrase is not a number
    this code understands, and a wrong number is worse than no number.
    """
    tokens = [t for t in re.split(r"[\s\-]+", phrase.strip().lower()) if t]
    if not tokens:
        return None
    total = 0
    current = 0
    seen_value = False
    for token in tokens:
        if token == "and":
            continue
        if token in _UNITS:
            current += _UNITS[token]
            seen_value = True
        elif token in _TENS:
            current += _TENS[token]
            seen_value = True
        elif token == "hundred":
            current = (current or 1) * 100
            seen_value = True
        elif token in ("thousand", "million"):
            total += (current or 1) * _SCALES[token]
            current = 0
            seen_value = True
        else:
            return None
    if not seen_value:
        return None
    return total + current


def parse_amount_text(raw: str) -> Decimal | None:
    """Normalize a matched money substring to a Decimal, or None."""
    cleaned = raw.strip()
    cleaned = re.sub(r"(?i)\b(?:usd|dollars)\b", "", cleaned)
    for token in ("$", ","):
        cleaned = cleaned.replace(token, "")
    cleaned = " ".join(cleaned.split())
    if not cleaned:
        return None
    try:
        return Decimal(cleaned).quantize(CENTS)
    except (InvalidOperation, ValueError):
        return None


def _spelled_amount(match: re.Match[str]) -> Decimal | None:
    whole = words_to_int(match.group("whole"))
    if whole is None:
        return None
    value = Decimal(whole)
    cents_phrase = match.group("cents")
    if cents_phrase is not None:
        cents = words_to_int(cents_phrase)
        if cents is None or not 0 <= cents <= 99:
            return None
        value += Decimal(cents) / Decimal(100)
    return value.quantize(CENTS)


def extract_amounts(page: OcrPage) -> list[ExtractedFact]:
    """Every currency amount on the page, as AMOUNT facts (Decimal, 2dp)."""
    text = page.text
    candidates: dict[tuple[int, int], Decimal] = {}

    for pattern in (DOLLAR_AMOUNT_RE, NUMERIC_DOLLARS_RE, USD_AMOUNT_RE):
        for match in pattern.finditer(text):
            value = parse_amount_text(match.group(0))
            if value is not None:
                candidates[(match.start(), match.end())] = value

    for match in SPELLED_AMOUNT_RE.finditer(text):
        value = _spelled_amount(match)
        if value is not None:
            candidates[(match.start(), match.end())] = value

    return [
        make_fact(page, FactKind.AMOUNT, start, end, candidates[(start, end)], EXTRACTOR_AMOUNTS)
        for start, end in drop_overlapping(list(candidates))
    ]


def _window_end(text: str, start: int) -> int:
    """End of the cue's own sentence: 80 characters, or the first blank line,
    sentence end, or line break inside them -- whichever comes first."""
    limit = min(len(text), start + AMOUNT_DUE_WINDOW_CHARS)
    stop = _WINDOW_STOP_RE.search(text, start, limit)
    return stop.start() if stop is not None else limit


def _is_credit(text: str, fact: ExtractedFact) -> bool:
    """True when the amount is introduced as money already paid or refunded."""
    lo = max(0, fact.char_start - CREDIT_CONTEXT_CHARS)
    return CREDIT_CONTEXT_RE.search(text, lo, fact.char_start) is not None


def select_amount_due(
    facts: Sequence[ExtractedFact], page: OcrPage
) -> ExtractedFact | None:
    """The amount the reader OWES, or None.

    Walks the cue list in priority order; the first cue occurrence with an
    AMOUNT fact inside its own sentence wins. No cue means no amount due -- a
    stated refund, a penalty breakdown, or a random figure in the body is
    never promoted to "you owe this".

    Three guards, each one a reproduced wrong answer this function used to
    give on ordinary American official-mail prose:

    1. The cue must be a LABEL, not a preposition: "amount due to the
       cost-of-living adjustment" is not an amount due (``_CUE_NOT_A_LABEL``).
    2. The window stops at a sentence end or a line break, so a cue can never
       reach across into the next sentence and pick up its figure.
    3. An amount introduced as a credit ("we have already credited the payment
       of $4,500.00") is skipped: it is money the reader does NOT owe.

    Not adopted: "when two cues of different priority pick different figures,
    show nothing". The cue list is ORDERED BY SPECIFICITY precisely to resolve
    that case -- "proposed amount due" outranking "past due balance" is the
    CP2000 semantics, and a letter that states both a past-due balance and a
    proposed new amount is normal, not ambiguous. Both reproduced wrong
    answers came from guards 1 and 2, not from priority resolution.
    """
    text = page.text
    amounts = [
        f for f in facts
        if f.kind is FactKind.AMOUNT and f.page_index == page.page_index
    ]
    if not amounts:
        return None
    amounts.sort(key=lambda f: f.char_start)

    for _cue, pattern in _CUE_PATTERNS:
        for match in pattern.finditer(text):
            window_end = _window_end(text, match.end())
            for fact in amounts:
                if not match.end() <= fact.char_start <= window_end:
                    continue
                if _is_credit(text, fact):
                    continue
                return fact
    return None


__all__ = [
    "EXTRACTOR_AMOUNTS",
    "DOLLAR_AMOUNT_RE",
    "NUMERIC_DOLLARS_RE",
    "USD_AMOUNT_RE",
    "SPELLED_AMOUNT_RE",
    "AMOUNT_DUE_CUES",
    "AMOUNT_DUE_WINDOW_CHARS",
    "CREDIT_CONTEXT_RE",
    "words_to_int",
    "parse_amount_text",
    "extract_amounts",
    "select_amount_due",
]
