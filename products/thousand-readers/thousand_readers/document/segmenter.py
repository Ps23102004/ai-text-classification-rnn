"""M2: rule-based sentence segmentation with exact character spans.

Design choice (required justification): a hand-written rule-based segmenter, not
pysbd/nltk/spacy. The input domain is short-form edited prose (cover letters, grant
abstracts, cold pitches) with conventional punctuation; pulling in a heavy or
model-downloading dependency would buy no accuracy on this domain and would fight
the product's hard offline-determinism requirement. The fixture ground-truth files
(``tests/fixtures/*.effects.json``) pin the expected sentence boundaries exactly --
a stronger, more auditable guarantee than trusting a third-party library's internal
model or changelog.

The segmenter never normalizes the input string; every ``Sentence.start``/``.end``
indexes directly into the original ``text`` so ``text[start:end] == sentence.text``
holds by construction (``Document`` enforces this again defensively).
"""
from __future__ import annotations

import re
from pathlib import Path

from thousand_readers.types import Document, Sentence

#: Known abbreviations, matched case-sensitively against the token immediately
#: preceding a candidate sentence-ending period, INCLUDING that token's own
#: internal periods (e.g. "U.S", "e.g", "Ph.D") but excluding the trailing period
#: under test (that period is the one we are deciding whether to break on).
ABBREVIATIONS: frozenset[str] = frozenset(
    {
        "Dr", "Mr", "Mrs", "Ms", "Prof", "Sr", "Jr", "St", "vs", "etc", "al",
        "e.g", "i.e", "cf", "ca", "Inc", "Ltd", "Co", "Corp", "No", "Fig", "Eq",
        "approx", "dept", "U.S", "U.K", "B.S", "M.S", "B.A", "M.A", "Ph.D",
        "a.m", "p.m", "P.S",
    }
)

# Characters that may sit between a sentence-ending punctuation mark and the
# whitespace that follows it -- the break comes AFTER these, never before.
_CLOSERS = "\"'’”)]"
# Characters that, once whitespace has been skipped, license the punctuation as a
# real sentence break: an uppercase letter, a digit, or an opening quote.
_OPEN_QUOTES = "\"'‘“"

_PARA_BREAK_RE = re.compile(r"\n{2,}")
_SENT_PUNCT_RE = re.compile(r"[.!?]")
_NEWLINE_RE = re.compile(r"\n")
# A line starting a bullet ("- ", "* ") or enumerator ("1. ", "2) ") list item.
# Leading spaces/tabs are permitted before the marker; the marker itself (and any
# indentation) is trimmed away by the generic whitespace-trim pass below, so the
# recorded span starts exactly at the marker character, per SPEC.
_LIST_MARKER_RE = re.compile(r"[ \t]*(?:[-*][ \t]+|\d+[.)][ \t]+)")
_ENUM_DOT_MARKER_RE = re.compile(r"^[ \t]*\d+\.")


def _is_decimal_period(text: str, pos: int) -> bool:
    """True when ``text[pos]`` is a '.' sitting between two digits (1.2, 99.9%)."""
    return (
        0 < pos < len(text) - 1
        and text[pos - 1].isdigit()
        and text[pos + 1].isdigit()
    )


def _find_list_marker_lines(text: str) -> tuple[set[int], set[int]]:
    """Returns (line_start_offsets_that_are_markers, positions_of_enumerator_dots).

    The enumerator's own period ("1. ") is never itself a sentence-ending
    candidate -- SPEC rule 5: "The enumerator period is not a sentence break."
    """
    n = len(text)
    line_starts = [0] + [m.end() for m in _NEWLINE_RE.finditer(text)]
    marker_lines: set[int] = set()
    enum_dots: set[int] = set()
    for ls in line_starts:
        if ls >= n:
            continue
        line_end = text.find("\n", ls)
        if line_end == -1:
            line_end = n
        line = text[ls:line_end]
        m = _LIST_MARKER_RE.match(line)
        if not m:
            continue
        marker_lines.add(ls)
        enum_m = _ENUM_DOT_MARKER_RE.match(m.group(0))
        if enum_m:
            dot_pos = ls + m.group(0).index(".")
            enum_dots.add(dot_pos)
    return marker_lines, enum_dots


def _abbreviation_token(text: str, period_pos: int) -> str:
    """The run of letters/periods ending at (and including) ``text[period_pos]``."""
    j = period_pos - 1
    while j >= 0 and (text[j].isalnum() or text[j] == "."):
        j -= 1
    return text[j + 1 : period_pos + 1]


def segment(text: str) -> tuple[Sentence, ...]:
    """Segment ``text`` into sentences with exact character spans.

    Never modifies or normalizes ``text``; every returned ``Sentence`` satisfies
    ``text[s.start:s.end] == s.text``, spans are ascending and non-overlapping, and
    every non-whitespace character of ``text`` belongs to exactly one sentence.
    """
    n = len(text)
    if n == 0:
        return ()

    cut_points: set[int] = {0, n}

    # Rule 2: a paragraph boundary (2+ consecutive newlines) always ends the
    # current sentence, whatever punctuation (if any) precedes it.
    for m in _PARA_BREAK_RE.finditer(text):
        cut_points.add(m.start())

    # Rule 5: bullet/enumerator list-item lines always start a new sentence.
    marker_lines, enum_dots = _find_list_marker_lines(text)
    cut_points.update(marker_lines)

    # Rule 3/4: punctuation-based breaks.
    for m in _SENT_PUNCT_RE.finditer(text):
        p = m.start()
        ch = text[p]

        if ch == "." and p in enum_dots:
            continue  # the enumerator's own period never ends a sentence

        if ch == "." and _is_decimal_period(text, p):
            continue  # "1.2M", "99.9%", "0.81" -- a decimal, not a sentence end

        i = p + 1
        while i < n and text[i] in _CLOSERS:
            i += 1
        after = i
        if after >= n or not text[after].isspace():
            continue  # not directly followed by whitespace (post any closers)

        k = after
        while k < n and text[k].isspace():
            k += 1
        if k >= n:
            continue  # only trailing whitespace after this punctuation; the
            # global end-of-text cut point already closes the sentence there

        nxt = text[k]
        if not (nxt.isupper() or nxt.isdigit() or nxt in _OPEN_QUOTES):
            continue

        if ch == ".":
            token = _abbreviation_token(text, p)
            if token[:-1] in ABBREVIATIONS:
                continue  # "Dr.", "U.S.", "e.g.", "P.S." etc. never end a sentence

        cut_points.add(after)

    ordered = sorted(cut_points)
    sentences: list[Sentence] = []
    idx = 0
    for a, b in zip(ordered, ordered[1:]):
        start = a
        while start < b and text[start].isspace():
            start += 1
        end = b
        while end > start and text[end - 1].isspace():
            end -= 1
        if start >= end:
            continue  # a pair of adjacent cut points with only whitespace between
        sentences.append(Sentence(index=idx, text=text[start:end], start=start, end=end))
        idx += 1
    return tuple(sentences)


def document_from_text(text: str, document_id: str, title: str = "") -> Document:
    """Segment ``text`` and wrap it, verbatim, in a ``Document``."""
    return Document(id=document_id, title=title, text=text, sentences=segment(text))


def load_document(path: str | Path, document_id: str | None = None, title: str = "") -> Document:
    """Load a plain-text file and segment it.

    ``text`` is the file content VERBATIM -- no stripping -- so spans line up with
    the file on disk exactly. ``document_id`` defaults to the file stem.
    """
    p = Path(path)
    text = p.read_text(encoding="utf-8")
    doc_id = document_id if document_id is not None else p.stem
    return document_from_text(text, doc_id, title)
