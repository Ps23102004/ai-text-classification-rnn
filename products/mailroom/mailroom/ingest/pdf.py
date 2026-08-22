"""Born-digital PDF text extraction via pdfplumber.

``pdfplumber`` gives us real word bounding boxes for PDFs that carry a text
layer (as opposed to a scanned image with no selectable text). We turn those
words into :class:`~mailroom.types.OcrLine` objects ourselves -- pdfplumber
has no notion of "line" or "paragraph break", and the SPEC's block
segmentation (M4) needs blank lines to see paragraph breaks, so we insert
them deterministically based on vertical gaps between text rows.

``pdfplumber`` (and the ``pdfminer.six`` it wraps) is a hard dependency of
this product per ``pyproject.toml``, so it is imported at module level here
-- only the *optional* backends (``pytesseract``/``PIL`` in ``ocr.py``) use
lazy imports.
"""

from __future__ import annotations

from pathlib import Path
from statistics import median
from typing import Any

import pdfplumber

from mailroom.types import BBox, OcrLine, OcrPage, OcrWord

# Words whose 'top' differs by no more than this many points are treated as
# being on the same physical line (normative per SPEC).
LINE_TOP_TOLERANCE: float = 3.0

# A vertical gap between consecutive line groups larger than this multiple of
# the page's median line height gets a blank OcrLine inserted between them,
# so paragraph breaks survive into the canonical page text (normative).
BLANK_LINE_GAP_FACTOR: float = 1.8

MIN_WORDS_FOR_BORN_DIGITAL: int = 5


def group_words_into_lines(words: list[dict[str, Any]]) -> list[OcrLine]:
    """Group pdfplumber-shaped word dicts into reading-order OcrLines.

    Each ``words`` entry is a mapping with at least ``text``, ``x0``,
    ``x1``, ``top``, ``bottom`` keys -- exactly what
    ``Page.extract_words()`` returns, and also what a test can hand-build
    directly without a real PDF (see ``tests/test_m1_ingest.py``, which does
    both: a hand-built minimal PDF AND a direct unit test of this function
    with synthetic word dicts).

    Algorithm (normative per SPEC M1):
    1. Sort words by ``top`` then ``x0``.
    2. Group consecutive words into a line while ``top`` stays within
       :data:`LINE_TOP_TOLERANCE` of the first word anchoring that line.
    3. Sort words within each line by ``x0``; sort lines by their top.
    4. Compute each line's height (max bottom - min top) and the median
       height across the page; when the vertical gap between one line's
       bottom and the next line's top exceeds
       ``BLANK_LINE_GAP_FACTOR * median_height``, insert a blank OcrLine
       between them (an empty ``OcrLine`` renders as ``""`` and is a
       meaningful block-segmentation boundary, per ``OcrLine`` docs).
    """
    if not words:
        return []

    ordered = sorted(words, key=lambda w: (float(w["top"]), float(w["x0"])))

    raw_lines: list[list[dict[str, Any]]] = []
    for w in ordered:
        if raw_lines and abs(float(w["top"]) - float(raw_lines[-1][0]["top"])) <= LINE_TOP_TOLERANCE:
            raw_lines[-1].append(w)
        else:
            raw_lines.append([w])

    for line_words in raw_lines:
        line_words.sort(key=lambda w: float(w["x0"]))
    raw_lines.sort(key=lambda line_words: min(float(w["top"]) for w in line_words))

    line_tops = [min(float(w["top"]) for w in lw) for lw in raw_lines]
    line_bottoms = [max(float(w["bottom"]) for w in lw) for lw in raw_lines]
    heights = [b - t for t, b in zip(line_tops, line_bottoms)]
    median_height = median(heights) if heights else 0.0

    def to_ocr_line(line_words: list[dict[str, Any]]) -> OcrLine:
        return OcrLine(
            words=[
                OcrWord(
                    text=str(w["text"]),
                    bbox=BBox(
                        float(w["x0"]), float(w["top"]), float(w["x1"]), float(w["bottom"])
                    ),
                    confidence=1.0,
                )
                for w in line_words
            ]
        )

    lines: list[OcrLine] = []
    for i, line_words in enumerate(raw_lines):
        if i > 0 and median_height > 0:
            gap = line_tops[i] - line_bottoms[i - 1]
            if gap > BLANK_LINE_GAP_FACTOR * median_height:
                lines.append(OcrLine(words=[]))
        lines.append(to_ocr_line(line_words))
    return lines


def extract_pdf_text_pages(path: Path) -> list[OcrPage] | None:
    """Born-digital extraction: real word boxes via ``pdfplumber``.

    Returns ``None`` when the PDF has no usable text layer (all pages
    together yield fewer than :data:`MIN_WORDS_FOR_BORN_DIGITAL` words) --
    the caller (``load_document``) treats that as a scanned PDF and falls
    back to OCR.
    """
    path = Path(path)
    pages: list[OcrPage] = []
    total_words = 0
    with pdfplumber.open(path) as pdf:
        for index, page in enumerate(pdf.pages):
            words = page.extract_words()
            total_words += len(words)
            lines = group_words_into_lines(words)
            pages.append(
                OcrPage(
                    page_index=index,
                    width=float(page.width),
                    height=float(page.height),
                    lines=lines,
                )
            )
    if total_words < MIN_WORDS_FOR_BORN_DIGITAL:
        return None
    return pages


__all__ = [
    "LINE_TOP_TOLERANCE",
    "BLANK_LINE_GAP_FACTOR",
    "MIN_WORDS_FOR_BORN_DIGITAL",
    "group_words_into_lines",
    "extract_pdf_text_pages",
]
