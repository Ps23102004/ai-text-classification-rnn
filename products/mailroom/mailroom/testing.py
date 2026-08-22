"""Deterministic test helpers: turn fixture text into OCR structures.

Tests in every module use these helpers so that NO test needs tesseract, a
model, a network, or even a PDF library. A fixture ``.txt`` becomes an
``OcrPage`` with synthetic-but-consistent word bounding boxes, and the page's
canonical text round-trips exactly to the file content (fixtures are authored
with single spaces, no tabs, no trailing whitespace, so nothing collapses).

This module is part of the shipped package on purpose: the ``FixtureOcrBackend``
in M1 builds on it, and the CLI accepts ``.txt`` letters directly, which is how
the whole product runs end to end in a container with no OCR engine installed.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from mailroom.config import FIXTURES_DIR
from mailroom.types import BBox, Document, ExtractedFact, OcrLine, OcrPage, OcrWord

# Synthetic layout constants: a fake 100 dpi letter-size page.
CHAR_WIDTH: float = 9.0
LINE_HEIGHT: float = 18.0
MARGIN: float = 36.0
PAGE_WIDTH: float = 850.0
PAGE_HEIGHT: float = 1100.0
DEFAULT_CONFIDENCE: float = 0.96


def page_from_text(
    text: str,
    *,
    page_index: int = 0,
    confidence: float = DEFAULT_CONFIDENCE,
) -> OcrPage:
    """Build an OcrPage whose canonical text equals ``text`` exactly.

    Requirements on ``text`` (all fixtures satisfy them): words separated by
    single spaces, no tabs, no trailing whitespace on any line. A trailing
    final newline in the input is dropped (files end with one; the canonical
    page text does not).

    Word bboxes are synthesized on a fixed character grid so geometry-aware
    code paths have something real to chew on, deterministically.
    """
    if text.endswith("\n"):
        text = text[:-1]
    lines: list[OcrLine] = []
    for row, line_text in enumerate(text.split("\n")):
        words: list[OcrWord] = []
        col = 0
        for token in line_text.split(" "):
            if token == "":
                if line_text == "":
                    break
                # Double spaces / leading spaces are not allowed in fixtures;
                # loudly refuse rather than silently reflowing the text.
                raise ValueError(
                    f"fixture line {row + 1} contains leading/double spaces; "
                    "canonical text would not round-trip"
                )
            x0 = MARGIN + col * CHAR_WIDTH
            y0 = MARGIN + row * LINE_HEIGHT
            words.append(
                OcrWord(
                    text=token,
                    bbox=BBox(x0, y0, x0 + len(token) * CHAR_WIDTH, y0 + LINE_HEIGHT),
                    confidence=confidence,
                )
            )
            col += len(token) + 1
        lines.append(OcrLine(words=words))
    page = OcrPage(
        page_index=page_index,
        width=PAGE_WIDTH,
        height=max(PAGE_HEIGHT, MARGIN * 2 + len(lines) * LINE_HEIGHT),
        lines=lines,
    )
    assert page.text == text, "canonical text failed to round-trip"
    return page


def document_from_text(
    text: str,
    *,
    source: Path | str = Path("memory.txt"),
    born_digital: bool = True,
) -> Document:
    """Build a Document from text; form feeds (``\\f``) split pages."""
    page_texts = text.split("\f")
    pages = [page_from_text(t, page_index=i) for i, t in enumerate(page_texts)]
    return Document(source_path=Path(source), pages=pages, born_digital=born_digital)


@dataclass(slots=True)
class FixtureLetter:
    """A loaded fixture: the Document plus its expected-extraction sidecar."""

    name: str
    text_path: Path
    sidecar_path: Path
    document: Document
    expected: dict[str, Any] = field(default_factory=dict)


def fixtures_root() -> Path:
    """products/mailroom/tests/fixtures (editable install keeps this valid)."""
    return FIXTURES_DIR


def list_fixture_names(root: Path | None = None) -> list[str]:
    """Sorted stems of every fixture .txt that has an .expected.json sidecar."""
    root = root or fixtures_root()
    names = []
    for txt in sorted(root.glob("*.txt")):
        if (root / f"{txt.stem}.expected.json").exists():
            names.append(txt.stem)
    return names


def load_fixture(name: str, root: Path | None = None) -> FixtureLetter:
    """Load fixture ``name`` (stem, no extension) into a FixtureLetter."""
    root = root or fixtures_root()
    text_path = root / f"{name}.txt"
    sidecar_path = root / f"{name}.expected.json"
    if not text_path.exists():
        raise FileNotFoundError(f"no fixture text: {text_path}")
    if not sidecar_path.exists():
        raise FileNotFoundError(f"no fixture sidecar: {sidecar_path}")
    text = text_path.read_text(encoding="utf-8")
    sidecar = json.loads(sidecar_path.read_text(encoding="utf-8"))
    doc = document_from_text(text, source=text_path, born_digital=False)
    return FixtureLetter(
        name=name,
        text_path=text_path,
        sidecar_path=sidecar_path,
        document=doc,
        expected=sidecar.get("expected", {}),
    )


def assert_fact_spans_valid(fact: ExtractedFact, page: OcrPage) -> None:
    """Assert the provenance invariant: raw_text is verbatim at its span.

    Raises AssertionError with a diagnostic message. Every extractor test in
    M3 (and integration tests in M6/M7) should run every produced fact through
    this helper.
    """
    if fact.page_index != page.page_index:
        raise AssertionError(
            f"fact page_index {fact.page_index} != page.page_index {page.page_index}"
        )
    text = page.text
    if fact.char_end > len(text):
        raise AssertionError(
            f"span ({fact.char_start}, {fact.char_end}) exceeds page text length {len(text)}"
        )
    actual = text[fact.char_start : fact.char_end]
    if actual != fact.raw_text:
        raise AssertionError(
            f"provenance violation: span text {actual!r} != raw_text {fact.raw_text!r}"
        )


__all__ = [
    "CHAR_WIDTH",
    "LINE_HEIGHT",
    "MARGIN",
    "PAGE_WIDTH",
    "PAGE_HEIGHT",
    "DEFAULT_CONFIDENCE",
    "page_from_text",
    "document_from_text",
    "FixtureLetter",
    "fixtures_root",
    "list_fixture_names",
    "load_fixture",
    "assert_fact_spans_valid",
]
