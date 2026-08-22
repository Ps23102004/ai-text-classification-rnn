r"""M4 fact preservation: the gate every model sentence must pass.

This is the most load-bearing file in Mailroom. The model is allowed to choose
words; it is never allowed to choose a number. Everything a letter says that
matters -- an amount, a deadline, a case number -- was already extracted by
deterministic code into :class:`~mailroom.types.ExtractedFact` objects with
provenance, or computed by deterministic code into a
:class:`~mailroom.types.Deadline`. This module screens generated sentences
against those facts and rejects anything that is not grounded.

Design, in one line: **reject by default**. A quantity in a sentence is a
violation unless it can be shown to come from the letter.

What is screened::

    SSN shapes        r'\d{3}-\d{2}-\d{4}'              ALWAYS a violation
    dates             every shape the extractor parses  must BE a sanctioned date
    month + day       "September 4", "the 4th of May"   (month, day) must match
    ordinal words     "the fourth of September"         (month, day) must match
    digit tokens      r'\$?\d[\d,]*(?:\.\d+)?'          whole-token grounded
    scaled digits     "2,473 million"                   the PRODUCT must ground
    number words      "ninety", "four thousand two"     the VALUE must ground
    empty output      zero sentences                    a violation

Grounding is by whole token, not substring
------------------------------------------
A digit token passes only when it equals -- after normalizing ``$``, thousands
commas, trailing cents zeros and leading zeros -- a whole number token of the
letter, or a *sanctioned rendering* of an extracted fact or a computed
deadline. The letter is tokenized so that a run of digits joined by ``-``,
``/`` or ``.`` stays ONE token: ``1-800-829-8310`` is a phone number, not a
licence to say "you owe 8310 dollars", and ``$2,473.00`` does not license
"473.00". This is deliberately stricter than substring containment, which let
any 1-4 digit run in a letter license any number built out of it.

Sanctioned renderings are what make a *computed* deadline sayable:
``September 14, 2026`` appears nowhere in the Medicaid letter, but it is the
long-date form of a date deterministic code computed -- so callers pass the
assembled :class:`~mailroom.types.Deadline` objects in ``deadlines`` and a
sentence may then state that date. A caller that does not pass them (the
three-argument form) sanctions only the dates the letter prints.

Dates carry an extra rule
-------------------------
A date is screened AS A DATE in every shape the extractor recognizes
(``September 4, 2026``, ``Sept. 4 2026``, ``4 September 2026``, ``9/4/2026``,
``2026-09-04``), not decomposed into digit fragments that ground trivially.
And a date inside a sentence that states an OBLIGATION ("reply by", "send",
"due") must be one of the deadline dates -- the primary/secondary deadlines
the card shows, or a DEADLINE_DATE fact -- not merely some date printed
elsewhere in the letter. "Your coverage ends October 31, 2026" is fine (no
obligation cue, and October 31 is a DATE fact); "You must reply by October 31,
2026" is a violation when the computed deadline is September 14.

An SSN is a violation even when it is verbatim in the letter: the summary is
read aloud, printed, and archived, and repeating an SSN there is a harm with
no upside. Masked SSN renderings (``***-**-6789``) do not match the SSN shape
and are allowed through, but nothing in Mailroom writes them into a summary.

:func:`unsanctioned_proper_nouns` is an ADDITIONAL screen, kept separate from
:func:`validate_summary` because the SPEC fixes the latter's contract and
other modules (M6) call it directly. :func:`summarize_letter` applies both to
model text: a model that invents "the Department of Justice" or "Wells Fargo"
is caught even though it invented no digits.

Honest gaps, stated plainly:

* Percentages are screened through their digits (``20%`` is checked as ``20``);
  a stray ``%`` sign on a grounded number is not itself caught.
* Nothing here checks that a grounded number was used to say a TRUE thing
  about anything other than a deadline. "You owe $2,473.00" and "You will
  receive $2,473.00" both pass. That is why the action card shows the amount
  and the deadline from the facts themselves, and treats the sentences as
  commentary.
* The number-word screen understands English number words up to the millions
  (the same vocabulary :mod:`mailroom.extract.money` parses). A quantity
  written in words this module cannot convert is REJECTED, not accepted.
* This module deliberately does not import :mod:`mailroom.extract`: M4 must
  not depend on M3 (SPEC composition). The number-word table below is
  therefore a copy of the one in ``extract/money.py``; a test cross-checks the
  two implementations against each other so they cannot drift apart.
"""

from __future__ import annotations

import datetime as dt
import re
from collections.abc import Sequence
from dataclasses import dataclass
from decimal import Decimal

from mailroom.types import (
    Deadline,
    Document,
    ExtractedFact,
    FactKind,
    format_amount,
    format_long_date,
)

__all__ = [
    "SummaryValidation",
    "NUMERIC_TOKEN_RE",
    "LONG_DATE_RE",
    "DATE_SHAPE_RES",
    "MONTH_DAY_RES",
    "SSN_SHAPE_RE",
    "OBLIGATION_CUE_RE",
    "words_to_int",
    "sanctioned_renderings",
    "sanctioned_dates",
    "obligation_dates",
    "deadline_contradictions",
    "validate_summary",
    "unsanctioned_proper_nouns",
]

# Every number-ish run: 12, 1,247, 2,473.00, $412.87, 2026 ...
NUMERIC_TOKEN_RE = re.compile(r"\$?\d[\d,]*(?:\.\d+)?")

_MONTH_FULL = (
    "January", "February", "March", "April", "May", "June",
    "July", "August", "September", "October", "November", "December",
)
_MONTH_ABBR = ("Jan", "Feb", "Mar", "Apr", "Jun", "Jul", "Aug", "Sept", "Sep", "Oct", "Nov", "Dec")

_MONTHS = "|".join(_MONTH_FULL)
#: The canonical long form, kept as a named export because M7's end-to-end
#: audit and the SPEC both refer to it. :data:`DATE_SHAPE_RES` is what the
#: validator actually screens with.
LONG_DATE_RE = re.compile(rf"(?:{_MONTHS})\s+\d{{1,2}},\s+\d{{4}}")

_MONTH_ALT = "|".join(
    sorted({*_MONTH_FULL, *_MONTH_ABBR}, key=lambda s: (-len(s), s))
)
_MONTH_NUMBER: dict[str, int] = {}
for _i, _name in enumerate(_MONTH_FULL, start=1):
    _MONTH_NUMBER[_name.lower()] = _i
    _MONTH_NUMBER[_name[:3].lower()] = _i
_MONTH_NUMBER["sept"] = 9

_ORDINAL_SUFFIX = r"(?:st|nd|rd|th)?"

#: Every date shape the extractor (``mailroom.extract.dates``) can parse, plus
#: the comma-less and abbreviated variants a model writes. Screened
#: case-insensitively: over-matching here only makes the validator stricter.
DATE_SHAPE_RES: tuple[re.Pattern[str], ...] = (
    # September 4, 2026 | Sept. 4 2026 | SEPTEMBER 4TH, 2026
    re.compile(rf"(?i)\b(?:{_MONTH_ALT})\.?\s+\d{{1,2}}{_ORDINAL_SUFFIX},?\s+\d{{4}}\b"),
    # 4 September 2026 | 4th of September, 2026
    re.compile(rf"(?i)\b\d{{1,2}}{_ORDINAL_SUFFIX}\s+(?:of\s+)?(?:{_MONTH_ALT})\.?,?\s+\d{{4}}\b"),
    # 9/4/2026 | 9-4-2026
    re.compile(r"\b\d{1,2}[/-]\d{1,2}[/-]\d{4}\b"),
    # 2026-09-04 | 2026/09/04
    re.compile(r"\b\d{4}[/-]\d{1,2}[/-]\d{1,2}\b"),
)

#: A month and a day with no year -- "September 4", "the 4th of May". Checked
#: as a (month, day) pair against the sanctioned dates.
MONTH_DAY_RES: tuple[re.Pattern[str], ...] = (
    re.compile(rf"(?i)\b(?P<month>{_MONTH_ALT})\.?\s+(?P<day>\d{{1,2}}){_ORDINAL_SUFFIX}\b"),
    re.compile(rf"(?i)\b(?P<day>\d{{1,2}}){_ORDINAL_SUFFIX}\s+(?:of\s+)?(?P<month>{_MONTH_ALT})\b"),
)

SSN_SHAPE_RE = re.compile(r"\d{3}-\d{2}-\d{4}")

#: A sentence that tells the reader to DO something by a date. A date in such
#: a sentence must be a deadline date, not merely a date printed somewhere.
OBLIGATION_CUE_RE = re.compile(
    r"(?i)\b(?:by|before|due|deadline|reply|respond|answer|send|return|submit|"
    r"pay|postmark(?:ed)?|act|apply|renew|appeal|call|contact|no\s+later\s+than)\b"
)

# --- number words (a documented copy of extract/money.py's table) ----------

_UNITS: dict[str, int] = {
    "zero": 0, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6,
    "seven": 7, "eight": 8, "nine": 9, "ten": 10, "eleven": 11, "twelve": 12,
    "thirteen": 13, "fourteen": 14, "fifteen": 15, "sixteen": 16,
    "seventeen": 17, "eighteen": 18, "nineteen": 19,
}
_TENS: dict[str, int] = {
    "twenty": 20, "thirty": 30, "forty": 40, "fifty": 50,
    "sixty": 60, "seventy": 70, "eighty": 80, "ninety": 90,
}
_SCALES: dict[str, int] = {
    "hundred": 100, "thousand": 1000, "million": 1000000, "billion": 1000000000,
}
_NUMBER_WORDS = tuple(sorted({*_UNITS, *_TENS, *_SCALES, "and"}, key=lambda w: (-len(w), w)))
_WORD_ALT = "|".join(_NUMBER_WORDS)
NUMBER_WORD_RUN_RE = re.compile(
    rf"(?i)\b(?!and\b)(?:{_WORD_ALT})(?:[\s\-]+(?:{_WORD_ALT}))*\b"
)
#: A scale word directly after a digit token ("2,473 million") multiplies it.
_TRAILING_SCALE_RE = re.compile(r"(?i)^\s+(hundred|thousand|million|billion)\b")

#: Ordinal words for a day of the month ("the fourth of September").
_ORDINAL_WORDS: dict[str, int] = {
    "first": 1, "second": 2, "third": 3, "fourth": 4, "fifth": 5, "sixth": 6,
    "seventh": 7, "eighth": 8, "ninth": 9, "tenth": 10, "eleventh": 11,
    "twelfth": 12, "thirteenth": 13, "fourteenth": 14, "fifteenth": 15,
    "sixteenth": 16, "seventeenth": 17, "eighteenth": 18, "nineteenth": 19,
    "twentieth": 20, "thirtieth": 30, "twenty-first": 21, "twenty-second": 22,
    "twenty-third": 23, "twenty-fourth": 24, "twenty-fifth": 25,
    "twenty-sixth": 26, "twenty-seventh": 27, "twenty-eighth": 28,
    "twenty-ninth": 29, "thirty-first": 31,
}
_ORDINAL_WORD_RE = re.compile(
    r"(?i)\b(?:%s)\b" % "|".join(
        sorted((w.replace("-", r"[\s\-]") for w in _ORDINAL_WORDS), key=len, reverse=True)
    )
)
_ORDINAL_NEAR_MONTH_CHARS = 30

#: Nouns that turn a bare number word into a QUANTITY claim. A lone "one" or
#: "two" in ordinary prose ("one of the forms") is not screened; "ninety days"
#: and "four thousand dollars" are.
_QUANTITY_NOUN_RE = re.compile(
    r"(?i)^[\s\-]*(?:business\s+)?(?:days?|weeks?|months?|years?|hours?|"
    r"dollars?|cents?|percent|pages?|copies|copy|forms?|documents?)\b"
)

#: Every whole number token of a letter: a digit run that may contain internal
#: commas, dots, slashes or hyphens. Keeping ``1-800-829-8310`` and
#: ``2026-09-04`` whole is the point -- their fragments must not ground.
_SOURCE_NUMBER_RE = re.compile(r"\d[\d,./\-]*\d|\d")

# A capitalized word of three or more letters, mid-sentence, is treated as a
# name the model must have read rather than remembered.
_PROPER_NOUN_RE = re.compile(r"\b[A-Z][A-Za-z]{2,}\b")

_SENTENCE_ENDERS = frozenset(".!?:;\"'()[]")

# Words that are capitalized for grammar or calendar reasons, not identity.
_PROPER_NOUN_ALLOWLIST = frozenset(
    w.lower()
    for w in (
        "January", "February", "March", "April", "May", "June", "July",
        "August", "September", "October", "November", "December",
        "Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday",
        "Sunday", "Mailroom",
    )
)


@dataclass(slots=True)
class SummaryValidation:
    """Result of screening a summary. ``ok`` is False if anything is ungrounded."""

    ok: bool
    violations: list[str]


def words_to_int(phrase: str) -> int | None:
    """``'one thousand two hundred fifty'`` -> ``1250``; None if unknown.

    Strict on purpose: an unrecognized token means the phrase is not a number
    this code understands, and the caller must then reject the sentence rather
    than wave it through. Mirrors ``mailroom.extract.money.words_to_int``.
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
        elif token in _SCALES:
            total += (current or 1) * _SCALES[token]
            current = 0
            seen_value = True
        else:
            return None
    if not seen_value:
        return None
    return total + current


def _date_renderings(value: dt.date) -> set[str]:
    return {
        format_long_date(value),
        value.isoformat(),
        f"{value.month:02d}/{value.day:02d}/{value.year}",
        f"{value.month}/{value.day}/{value.year}",
    }


def sanctioned_renderings(
    facts: Sequence[ExtractedFact], deadlines: Sequence[Deadline] = ()
) -> set[str]:
    """Every string form a fact or computed deadline may be written as.

    Includes the verbatim ``raw_text`` and ``str(normalized)`` for every fact,
    plus, per kind: dates as long form / ISO / ``m/d/Y`` zero-padded and not;
    amounts as ``$1,247.63``, ``1,247.63`` and, when the value has no cents,
    the no-cents forms ``$1,980``, ``1,980``, ``1980``; ints as bare digits.
    Each deadline in ``deadlines`` contributes the same date renderings, which
    is what lets a summary state a date the letter never printed.
    """
    out: set[str] = set()
    for fact in facts:
        out.add(fact.raw_text)
        value = fact.normalized
        out.add(str(value))
        if isinstance(value, dt.date):
            out |= _date_renderings(value)
        elif isinstance(value, Decimal):
            out.add(format_amount(value))
            out.add(f"{value:,.2f}")
            if value == value.to_integral_value():
                out.add(f"${value:,.0f}")
                out.add(f"{value:,.0f}")
                out.add(f"{value:.0f}")
        elif isinstance(value, int) and not isinstance(value, bool):
            out.add(str(value))
    for deadline in deadlines:
        out |= _date_renderings(deadline.due_date)
    out.discard("")
    return out


def obligation_dates(
    facts: Sequence[ExtractedFact], deadlines: Sequence[Deadline] = ()
) -> set[dt.date]:
    """Dates a sentence may attach an obligation to: the computed deadlines
    plus every DEADLINE_DATE the letter printed."""
    out = {d.due_date for d in deadlines}
    out |= {f.as_date() for f in facts if f.kind is FactKind.DEADLINE_DATE}
    return out


def sanctioned_dates(
    facts: Sequence[ExtractedFact], deadlines: Sequence[Deadline] = ()
) -> set[dt.date]:
    """Every calendar date a summary may name at all."""
    out = obligation_dates(facts, deadlines)
    out |= {
        f.as_date()
        for f in facts
        if f.kind in (FactKind.DATE, FactKind.NOTICE_DATE)
    }
    return out


def _canonical_number(token: str) -> str:
    """One comparable form for a number token across its renderings.

    ``$2,473.00``, ``2,473.00``, ``$2,473`` and ``2473`` all canonicalize to
    ``2473``; ``1-800-829-8310`` keeps its separators and so never equals any
    of its fragments.
    """
    text = token.strip().replace("$", "").replace(",", "").replace(" ", "")
    if not text:
        return ""
    if re.fullmatch(r"\d+\.\d+", text):
        whole, _, frac = text.partition(".")
        frac = frac.rstrip("0")
        whole = whole.lstrip("0") or "0"
        return whole if not frac else f"{whole}.{frac}"
    if text.isdigit():
        return text.lstrip("0") or "0"
    return text


def _grounded_numbers(doc: Document, sanctioned: Sequence[str]) -> set[str]:
    """Canonical forms of every whole number token in the letter and in the
    sanctioned fact/deadline renderings."""
    out: set[str] = set()
    for match in _SOURCE_NUMBER_RE.finditer(doc.text):
        out.add(_canonical_number(match.group(0)))
    for rendering in sanctioned:
        for match in _SOURCE_NUMBER_RE.finditer(rendering):
            out.add(_canonical_number(match.group(0)))
    out.discard("")
    return out


def _parse_date_token(token: str) -> dt.date | None:
    """Parse one matched date shape. None when it is not a real calendar date."""
    text = " ".join(token.split()).replace(",", " ")
    text = re.sub(r"\s+", " ", text).strip()

    iso = re.fullmatch(r"(\d{4})[/-](\d{1,2})[/-](\d{1,2})", text)
    numeric = re.fullmatch(r"(\d{1,2})[/-](\d{1,2})[/-](\d{4})", text)
    if iso is not None:
        year, month, day = (int(g) for g in iso.groups())
    elif numeric is not None:
        month, day, year = (int(g) for g in numeric.groups())
    else:
        month_first = re.fullmatch(
            rf"(?i)({_MONTH_ALT})\.? (\d{{1,2}}){_ORDINAL_SUFFIX} (\d{{4}})", text
        )
        day_first = re.fullmatch(
            rf"(?i)(\d{{1,2}}){_ORDINAL_SUFFIX} (?:of )?({_MONTH_ALT})\.? (\d{{4}})", text
        )
        if month_first is not None:
            name, day_s, year_s = month_first.groups()
        elif day_first is not None:
            day_s, name, year_s = day_first.groups()
        else:
            return None
        month = _MONTH_NUMBER.get(name.lower().rstrip("."), 0)
        day, year = int(day_s), int(year_s)
    try:
        return dt.date(year, month, day)
    except ValueError:
        return None


def _covered(position: int, spans: Sequence[tuple[int, int]]) -> bool:
    return any(start <= position < end for start, end in spans)


def _check_dates(
    sentence: str,
    index: int,
    allowed_dates: set[dt.date],
    deadline_dates: set[dt.date],
    violations: list[str],
) -> list[tuple[int, int]]:
    """Screen every full date; return the spans consumed, so the numeric
    screen does not re-flag a date's own digits."""
    obliged = OBLIGATION_CUE_RE.search(sentence) is not None
    consumed: list[tuple[int, int]] = []
    for pattern in DATE_SHAPE_RES:
        for match in pattern.finditer(sentence):
            if _covered(match.start(), consumed):
                continue
            consumed.append((match.start(), match.end()))
            token = match.group(0)
            value = _parse_date_token(token)
            if value is None:
                violations.append(
                    f"sentence {index}: {token!r} is not a real calendar date"
                )
            elif obliged and deadline_dates and value not in deadline_dates:
                violations.append(
                    f"sentence {index}: {token!r} is not the deadline this letter "
                    "gives; a date attached to an instruction must be the "
                    "computed deadline"
                )
            elif value not in allowed_dates:
                violations.append(
                    f"sentence {index}: {token!r} not grounded in the letter"
                )
    return consumed


def _check_month_day(
    sentence: str,
    index: int,
    allowed_dates: set[dt.date],
    consumed: Sequence[tuple[int, int]],
    violations: list[str],
) -> list[tuple[int, int]]:
    """Screen a month plus a day with no year ("September 4")."""
    extra: list[tuple[int, int]] = []
    allowed_pairs = {(d.month, d.day) for d in allowed_dates}
    for pattern in MONTH_DAY_RES:
        for match in pattern.finditer(sentence):
            if _covered(match.start(), consumed) or _covered(match.start(), extra):
                continue
            month = _MONTH_NUMBER.get(match.group("month").lower().rstrip("."), 0)
            day = int(match.group("day"))
            extra.append((match.start(), match.end()))
            if (month, day) not in allowed_pairs:
                violations.append(
                    f"sentence {index}: the date {match.group(0)!r} is not one of "
                    "the dates in this letter"
                )
    return extra


def _check_ordinal_days(
    sentence: str, index: int, allowed_dates: set[dt.date], violations: list[str]
) -> None:
    """Screen "the fourth of September" -- an ordinal WORD next to a month."""
    months = [
        (m.start(), _MONTH_NUMBER.get(m.group(0).lower().rstrip("."), 0))
        for m in re.finditer(rf"(?i)\b(?:{_MONTH_ALT})\b", sentence)
    ]
    if not months:
        return
    allowed_pairs = {(d.month, d.day) for d in allowed_dates}
    for match in _ORDINAL_WORD_RE.finditer(sentence):
        word = re.sub(r"[\s\-]+", "-", match.group(0).lower())
        day = _ORDINAL_WORDS.get(word)
        if day is None:
            continue
        near = [
            month
            for position, month in months
            if abs(position - match.start()) <= _ORDINAL_NEAR_MONTH_CHARS
        ]
        if not near:
            continue
        if not any((month, day) in allowed_pairs for month in near):
            violations.append(
                f"sentence {index}: the day {match.group(0)!r} is not one of the "
                "dates in this letter"
            )


def _check_number_words(
    sentence: str,
    index: int,
    grounded: set[str],
    consumed: Sequence[tuple[int, int]],
    violations: list[str],
) -> None:
    """Screen quantities written as words. An unconvertible run is rejected."""
    for match in NUMBER_WORD_RUN_RE.finditer(sentence):
        if _covered(match.start(), consumed):
            continue
        raw = match.group(0)
        tokens = [t for t in re.split(r"[\s\-]+", raw) if t]
        while tokens and tokens[-1].lower() == "and":
            tokens.pop()
        if not tokens:
            continue
        tail = sentence[match.start() + len(raw) :]
        is_quantity = (
            len(tokens) > 1
            or tokens[0].lower() not in _UNITS
            or _QUANTITY_NOUN_RE.match(tail) is not None
        )
        if not is_quantity:
            continue  # a lone "one"/"two" in ordinary prose is not a claim
        value = words_to_int(" ".join(tokens))
        if value is None:
            violations.append(
                f"sentence {index}: {raw!r} is a number written in words that "
                "Mailroom cannot check against the letter"
            )
        elif _canonical_number(str(value)) not in grounded:
            violations.append(
                f"sentence {index}: {raw!r} ({value}) is not grounded in the letter"
            )


def _check_numeric_tokens(
    sentence: str,
    index: int,
    grounded: set[str],
    consumed: Sequence[tuple[int, int]],
    violations: list[str],
) -> None:
    for match in NUMERIC_TOKEN_RE.finditer(sentence):
        if _covered(match.start(), consumed):
            continue
        token = match.group(0)
        canonical = _canonical_number(token)
        scale = _TRAILING_SCALE_RE.match(sentence[match.end() :])
        if scale is not None:
            try:
                scaled = Decimal(canonical) * _SCALES[scale.group(1).lower()]
            except (ArithmeticError, ValueError):
                scaled = None
            if scaled is not None:
                shown = f"{token} {scale.group(1)}"
                if _canonical_number(f"{scaled:f}") not in grounded:
                    violations.append(
                        f"sentence {index}: {shown!r} is not grounded in the letter"
                    )
                continue
        if canonical not in grounded:
            violations.append(f"sentence {index}: {token!r} not grounded in the letter")


def deadline_contradictions(
    sentences: Sequence[str], primary: dt.date | None
) -> list[str]:
    """Sentences that tell the reader to act by a date that is NOT ``primary``.

    :func:`validate_summary` allows an obligation to name any deadline date
    the letter carries, because a letter can genuinely carry more than one.
    The action CARD, though, shows exactly one date in its deadline box, and a
    summary paragraph that names a different one makes the card contradict
    itself -- which is the failure mode this product can least afford. So
    :func:`summarize_letter` applies this second, stricter screen against the
    primary deadline the card will display, and falls back to the template
    summary (which states that same date) when a model trips it.
    """
    if primary is None:
        return []
    violations: list[str] = []
    for index, sentence in enumerate(sentences, start=1):
        if not isinstance(sentence, str) or not OBLIGATION_CUE_RE.search(sentence):
            continue
        consumed: list[tuple[int, int]] = []
        for pattern in DATE_SHAPE_RES:
            for match in pattern.finditer(sentence):
                if _covered(match.start(), consumed):
                    continue
                consumed.append((match.start(), match.end()))
                value = _parse_date_token(match.group(0))
                if value is not None and value != primary:
                    violations.append(
                        f"sentence {index}: {match.group(0)!r} is not the deadline "
                        f"on this card ({format_long_date(primary)})"
                    )
        for pattern in MONTH_DAY_RES:
            for match in pattern.finditer(sentence):
                if _covered(match.start(), consumed):
                    continue
                consumed.append((match.start(), match.end()))
                month = _MONTH_NUMBER.get(match.group("month").lower().rstrip("."), 0)
                day = int(match.group("day"))
                if (month, day) != (primary.month, primary.day):
                    violations.append(
                        f"sentence {index}: {match.group(0)!r} is not the deadline "
                        f"on this card ({format_long_date(primary)})"
                    )
    return violations


def validate_summary(
    sentences: Sequence[str],
    doc: Document,
    facts: Sequence[ExtractedFact],
    *,
    deadlines: Sequence[Deadline] = (),
) -> SummaryValidation:
    """Screen generated sentences for ungrounded quantities, dates, and SSNs.

    Returns a :class:`SummaryValidation`; ``ok`` is True only when the
    violations list is empty. The caller truncates to its sentence budget
    before calling -- the validator itself only flags an empty summary.

    ``deadlines`` are the code-computed deadlines the card will show. Passing
    them is what allows a sentence to state a deadline the letter never
    printed as such (notice date + 30 days).

    This is the grounding screen only: it asks whether a quantity or date is
    attested anywhere in the letter, not whether it is the *right* one to hang
    an obligation on. A letter can carry several real dates, so "reply by
    <some other date printed in the letter>" passes here by design.
    Catching that is :func:`deadline_contradictions`, the second and stricter
    screen, which :func:`~mailroom.llm.summarize.summarize_letter` applies
    against the single deadline the card will display. Call sites that surface
    model prose to a user must run both; ``validate_summary`` alone is not
    sufficient to keep a card self-consistent.
    """
    violations: list[str] = []
    if len(sentences) == 0:
        violations.append("the model produced no sentences")
        return SummaryValidation(ok=False, violations=violations)

    sanctioned = sanctioned_renderings(facts, deadlines)
    grounded = _grounded_numbers(doc, sorted(sanctioned))
    allowed_dates = sanctioned_dates(facts, deadlines)
    deadline_dates = obligation_dates(facts, deadlines)

    for index, sentence in enumerate(sentences, start=1):
        if not isinstance(sentence, str) or not sentence.strip():
            violations.append(f"sentence {index}: empty sentence")
            continue
        for match in SSN_SHAPE_RE.finditer(sentence):
            violations.append(
                f"sentence {index}: {match.group(0)!r} looks like a Social Security "
                "number and must never be repeated"
            )
        consumed = _check_dates(sentence, index, allowed_dates, deadline_dates, violations)
        consumed = consumed + _check_month_day(
            sentence, index, allowed_dates, consumed, violations
        )
        _check_ordinal_days(sentence, index, allowed_dates, violations)
        _check_number_words(sentence, index, grounded, consumed, violations)
        _check_numeric_tokens(sentence, index, grounded, consumed, violations)
    return SummaryValidation(ok=not violations, violations=violations)


def _at_sentence_start(sentence: str, position: int) -> bool:
    """True when the word at ``position`` opens the sentence or a clause."""
    for char in reversed(sentence[:position]):
        if char.isspace():
            continue
        return char in _SENTENCE_ENDERS
    return True


def unsanctioned_proper_nouns(
    sentences: Sequence[str],
    doc: Document,
    facts: Sequence[ExtractedFact],
    *,
    allowed: Sequence[str] = (),
) -> list[str]:
    """Names in the sentences that appear nowhere in the letter.

    An additional screen over :func:`validate_summary`, applied by
    :func:`~mailroom.llm.summarize.summarize_letter` to model-written text.
    Mid-sentence capitalized words of three or more letters must appear
    (case-insensitively, as a substring) in the letter text, in a sanctioned
    fact rendering, or in ``allowed`` -- which carries the identified sender's
    display name, since the registry, not the model, produced it.

    Sentence-initial words, month and weekday names are exempt.
    """
    haystack = " ".join(
        [doc.text, *sanctioned_renderings(facts), *allowed]
    ).lower()
    violations: list[str] = []
    for index, sentence in enumerate(sentences, start=1):
        if not isinstance(sentence, str):
            continue
        for match in _PROPER_NOUN_RE.finditer(sentence):
            word = match.group(0)
            if _at_sentence_start(sentence, match.start()):
                continue
            if word.lower() in _PROPER_NOUN_ALLOWLIST:
                continue
            if word.lower() in haystack:
                continue
            violations.append(
                f"sentence {index}: the name {word!r} does not appear in the letter"
            )
    return violations
