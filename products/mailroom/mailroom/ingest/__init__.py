"""Mailroom M1: ingest and OCR.

Public API (see module docstrings for details):

* :data:`SUPPORTED_EXTENSIONS`, :func:`discover_files` -- find letter files
  under a folder (``discover.py``).
* :func:`extract_pdf_text_pages`, :func:`group_words_into_lines` -- born
  digital PDF text extraction via ``pdfplumber`` (``pdf.py``).
* :class:`FixtureOcrBackend` (TEST-ONLY; requires an explicit
  ``fixture_dir``), :class:`TesseractOcrBackend`,
  :class:`UnavailableOcrBackend`, :func:`read_letter_text`,
  :func:`load_document` -- OCR backends and the top-level loader
  (``ocr.py``).
* :func:`deskew_image`, :func:`deskew_available` -- best-effort image
  deskew, an honest no-op without ``opencv`` (``deskew.py``).

Honest gaps (see the referenced module docstrings for the full story):

* Scanned (no text layer) PDFs cannot be rasterized to images in this build
  -- there is no Poppler/``pdf2image`` dependency. ``TesseractOcrBackend``
  raises ``OcrUnavailableError`` for a ``.pdf`` path naming that gap;
  ``FixtureOcrBackend`` *can* still handle a "scanned" PDF path in tests
  because it never looks at the PDF bytes -- it resolves a same-stem
  fixture ``.txt`` instead.
* ``deskew_image`` is a real algorithm but a documented no-op in this
  container: no ``opencv-python`` is installed, so it always returns the
  input image unchanged.
* Without a tesseract binary there is NO OCR here. An image file then fails
  with ``OcrUnavailableError`` naming tesseract (via
  ``UnavailableOcrBackend``), one file at a time, so a folder of ``.txt`` and
  text-layer PDF letters still processes. It is never answered from some
  other document: ``FixtureOcrBackend`` used to be the default and resolved
  a photo against the repository's own test corpus by filename stem.
"""

from __future__ import annotations

from mailroom.ingest.deskew import deskew_available, deskew_image
from mailroom.ingest.discover import SUPPORTED_EXTENSIONS, discover_files
from mailroom.ingest.ocr import (
    FixtureOcrBackend,
    TesseractOcrBackend,
    UnavailableOcrBackend,
    load_document,
    read_letter_text,
)
from mailroom.ingest.pdf import extract_pdf_text_pages, group_words_into_lines

__all__ = [
    "SUPPORTED_EXTENSIONS",
    "discover_files",
    "extract_pdf_text_pages",
    "group_words_into_lines",
    "FixtureOcrBackend",
    "UnavailableOcrBackend",
    "read_letter_text",
    "TesseractOcrBackend",
    "load_document",
    "deskew_image",
    "deskew_available",
]
