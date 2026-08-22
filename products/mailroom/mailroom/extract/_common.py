"""Internal helpers shared by the M3 extractors.

Not part of the public M3 API (SPEC lists ``dates.py``, ``deadlines.py``,
``money.py``, ``idnum.py``, ``phones.py``, ``urls.py``, ``addresses.py``); this
underscore module exists so that EVERY extractor builds facts through one
function and the provenance invariant
``fact.raw_text == page.text[fact.char_start:fact.char_end]`` cannot drift.

Nothing here imports any mailroom module other than ``mailroom.types``.
"""

from __future__ import annotations

import re
from typing import Iterable, Sequence

from mailroom.types import BBox, ExtractedFact, FactKind, Normalized, OcrPage

# Characters trimmed off the end of a candidate span before it is recorded.
TRAILING_PUNCTUATION: str = ",.);:!?"


def span_bbox(page: OcrPage, char_start: int, char_end: int) -> BBox | None:
    """Union of the bboxes of every word overlapping ``[char_start, char_end)``.

    Word offsets are recomputed from the canonical text layout (``line.text``
    is ``" ".join(word.text)``, lines joined by ``"\\n"``), so this never
    depends on a backend's own coordinate bookkeeping.
    """
    boxes: list[BBox] = []
    offset = 0
    for line in page.lines:
        col = 0
        for word in line.words:
            w_start = offset + col
            w_end = w_start + len(word.text)
            if w_start < char_end and w_end > char_start:
                boxes.append(word.bbox)
            col += len(word.text) + 1
        offset += len(line.text) + 1
    return BBox.union(boxes)


def make_fact(
    page: OcrPage,
    kind: FactKind,
    char_start: int,
    char_end: int,
    normalized: Normalized,
    extractor: str,
) -> ExtractedFact:
    """Build an ExtractedFact whose raw_text is read back from the page.

    Reading ``raw_text`` out of ``page.text`` (instead of trusting a caller's
    copy of the matched string) is what makes the provenance invariant
    structural rather than aspirational.
    """
    raw = page.text[char_start:char_end]
    return ExtractedFact(
        kind=kind,
        raw_text=raw,
        normalized=normalized,
        page_index=page.page_index,
        char_start=char_start,
        char_end=char_end,
        extractor=extractor,
        bbox=span_bbox(page, char_start, char_end),
    )


def trim_span(text: str, start: int, end: int, chars: str = TRAILING_PUNCTUATION) -> tuple[int, int]:
    """Shrink ``[start, end)`` past trailing ``chars`` (and whitespace)."""
    while end > start and (text[end - 1] in chars or text[end - 1].isspace()):
        end -= 1
    return start, end


def line_text_containing(page: OcrPage, char_pos: int) -> str:
    """Canonical text of the line containing ``char_pos`` ('' when out of range)."""
    try:
        return page.lines[page.line_index_at(char_pos)].text
    except (IndexError, ValueError):
        return ""


def line_index_of(page: OcrPage, char_pos: int) -> int:
    """Line index containing ``char_pos``; -1 when out of range."""
    try:
        return page.line_index_at(char_pos)
    except (IndexError, ValueError):
        return -1


def drop_overlapping(spans: Sequence[tuple[int, int]]) -> list[tuple[int, int]]:
    """Keep earliest-then-longest spans, dropping any that overlap a kept one."""
    ordered = sorted(spans, key=lambda s: (s[0], -(s[1] - s[0])))
    kept: list[tuple[int, int]] = []
    for start, end in ordered:
        if any(start < k_end and end > k_start for k_start, k_end in kept):
            continue
        kept.append((start, end))
    return sorted(kept)


def dedupe_by_normalized(facts: Iterable[ExtractedFact]) -> list[ExtractedFact]:
    """First occurrence of each normalized value wins (order preserved)."""
    seen: set[object] = set()
    out: list[ExtractedFact] = []
    for fact in facts:
        if fact.normalized in seen:
            continue
        seen.add(fact.normalized)
        out.append(fact)
    return out


def sort_facts(facts: Iterable[ExtractedFact]) -> list[ExtractedFact]:
    """Stable ordering: page index, then character position."""
    return sorted(facts, key=lambda f: (f.page_index, f.char_start))


def phrase_pattern(phrase: str) -> str:
    """Turn 'past due balance' into r'past\\s+due\\s+balance'.

    SPEC ground rule 6: phrase-level regexes separate words with ``\\s+``
    because letters wrap lines, and they run against the canonical page text.
    """
    return r"\s+".join(re.escape(word) for word in phrase.split())
