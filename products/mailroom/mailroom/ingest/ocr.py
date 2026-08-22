"""OCR backends and the top-level ``load_document`` entry point.

Two implementations of :class:`mailroom.types.OcrBackend`:

* :class:`FixtureOcrBackend` -- deterministic, TEST-ONLY. It requires an
  explicit ``fixture_dir``; no shipping code path constructs one. Resolves a
  sibling ``.txt`` (same stem, same directory as the image/PDF being
  "recognized") or, failing that, a same-stem ``.txt`` under ``fixture_dir``,
  and turns it into an ``OcrPage`` with
  :func:`mailroom.testing.page_from_text`.
* :class:`UnavailableOcrBackend` -- what the CLI falls back to when no real
  OCR engine can be built. Every ``recognize`` raises ``OcrUnavailableError``
  naming the remedy, so a folder of ``.txt``/born-digital-PDF letters still
  processes and only genuine image files fail, one line each.
* :class:`TesseractOcrBackend` -- real OCR via ``pytesseract``. Imports
  ``pytesseract``/``PIL`` lazily (inside ``__init__``/``recognize``) so
  simply importing this module, or constructing ``FixtureOcrBackend``,
  never requires tesseract to be installed. In THIS container the
  ``pytesseract`` Python package is importable but the ``tesseract`` binary
  itself is not on PATH, so ``TesseractOcrBackend()`` always raises
  ``OcrUnavailableError`` here -- that is the expected, tested path.

Honest gap: ``TesseractOcrBackend`` cannot rasterize a scanned (no text
layer) PDF -- doing that for real needs Poppler (``pdf2image``/``pdftoppm``),
which is not an approved dependency for this build. ``recognize`` raises
``OcrUnavailableError`` immediately for a ``.pdf`` path, naming the gap, so
``load_document`` does not need to know which backend it was handed -- it
just calls ``ocr.recognize(...)`` and lets that backend decide whether it
can handle the path (``FixtureOcrBackend`` can, via the stem lookup, because
tests need a scanned-PDF fallback path that works offline).
"""

from __future__ import annotations

from pathlib import Path

from mailroom.testing import document_from_text, page_from_text
from mailroom.types import BBox, Document, OcrBackend, OcrLine, OcrPage, OcrUnavailableError, OcrWord
from mailroom.ingest.pdf import extract_pdf_text_pages


class FixtureOcrBackend:
    """Deterministic stand-in OCR backend, driven by fixture ``.txt`` files.

    TEST SCAFFOLDING. ``fixture_dir`` is REQUIRED, and no shipping code path
    constructs one: neither the CLI (which needs an explicit ``--fixture-dir``
    alongside ``--ocr fixture``) nor the web app (which never uses this class
    at all) can reach it by default.

    It used to default ``fixture_dir`` to ``config.FIXTURES_DIR`` -- the
    repository's own test corpus -- and it was the CLI default and the web
    app's only backend. Point the product at a folder of phone photos and any
    file whose STEM matched a bundled fixture was answered with that fixture:
    a blank JPEG named ``ssa_overpayment.jpg`` produced a 99%-confidence card
    asserting SSA wanted $3,180.00 by September 2, with a calendar alarm and a
    "how we got this date" provenance line, none of it from the user's file.
    That is the load-bearing rule of this product inverted, arriving through
    the ingest layer.

    For an input path ``X`` (e.g. ``.../scam_gift_card.png``), tries, in order:
    1. ``X.with_suffix('.txt')`` -- a sibling file with the same stem, in
       whatever directory ``X`` lives in. Only when ``allow_sibling_text`` is
       set, which is again test-only: in a folder of arbitrary user files,
       ``notice.pdf`` next to an unrelated ``notice.txt`` builds a card from
       the wrong document.
    2. ``<fixture_dir>/<X.stem>.txt``.

    Neither file needs to actually exist as an image/PDF on disk; only the
    resolved ``.txt`` does. Raises ``FileNotFoundError`` if neither exists.
    """

    def __init__(self, fixture_dir: Path, *, allow_sibling_text: bool = True) -> None:
        self.fixture_dir = Path(fixture_dir)
        self.allow_sibling_text = allow_sibling_text

    def recognize(self, image_path: Path, *, page_index: int = 0) -> OcrPage:
        image_path = Path(image_path)
        sibling = image_path.with_suffix(".txt")
        fixture = self.fixture_dir / f"{image_path.stem}.txt"
        candidates = (sibling, fixture) if self.allow_sibling_text else (fixture,)
        for candidate in candidates:
            if candidate.exists():
                text = candidate.read_text(encoding="utf-8")
                return page_from_text(text, page_index=page_index)
        raise FileNotFoundError(
            f"FixtureOcrBackend could not resolve text for {image_path}: "
            f"looked in {', '.join(str(c) for c in candidates)}"
        )


class UnavailableOcrBackend:
    """An OCR backend that is not there, and says so per file.

    Constructed by the CLI when no real OCR engine could be built, so a batch
    of ``.txt`` and born-digital PDF letters still processes -- those never
    call an OCR backend at all -- and only the files that genuinely need OCR
    fail, one stderr line each. Before this existed, ``--ocr tesseract`` on a
    machine without tesseract aborted the whole run before reading anything,
    including eight text files that needed no OCR whatsoever.
    """

    def __init__(self, reason: str) -> None:
        self.reason = reason

    def recognize(self, image_path: Path, *, page_index: int = 0) -> OcrPage:
        raise OcrUnavailableError(f"{image_path}: {self.reason}")


class TesseractOcrBackend:
    """Real OCR via ``pytesseract.image_to_data``.

    ``pytesseract``/``PIL`` are imported lazily, and the tesseract binary's
    presence is probed at construction time via
    ``pytesseract.get_tesseract_version()``, so importing this module (or
    even this class) is always safe; only *instantiating* it requires a
    working tesseract install.
    """

    def __init__(self, lang: str = "eng") -> None:
        try:
            import pytesseract
        except ImportError as exc:
            raise OcrUnavailableError(
                "pytesseract is not installed; TesseractOcrBackend requires the "
                "pytesseract Python package"
            ) from exc
        try:
            pytesseract.get_tesseract_version()
        except Exception as exc:
            raise OcrUnavailableError(
                "the tesseract binary is not installed or not on PATH; real OCR "
                "is unavailable in this container (pytesseract is importable, "
                "but `tesseract` itself is not)"
            ) from exc
        self._pytesseract = pytesseract
        self.lang = lang

    def recognize(self, image_path: Path, *, page_index: int = 0) -> OcrPage:
        image_path = Path(image_path)
        if image_path.suffix.lower() == ".pdf":
            raise OcrUnavailableError(
                f"{image_path}: TesseractOcrBackend cannot rasterize PDFs -- "
                "that requires Poppler (pdf2image/pdftoppm), which is not "
                "available in this build. Pre-render the PDF to images, or "
                "use a text-layer PDF (extract_pdf_text_pages)."
            )
        from PIL import Image

        with Image.open(image_path) as image:
            image.load()
            width, height = image.width, image.height
            data = self._pytesseract.image_to_data(
                image, lang=self.lang, output_type=self._pytesseract.Output.DICT
            )

        lines = _tesseract_data_to_lines(data)
        return OcrPage(page_index=page_index, width=float(width), height=float(height), lines=lines)


def _tesseract_data_to_lines(data: dict[str, list]) -> list[OcrLine]:
    """Compose OcrLines from pytesseract's flat ``image_to_data`` DICT.

    Words are grouped by ``(block_num, par_num, line_num)`` in first-seen
    order (tesseract already emits rows in reading order), skipping entries
    with blank/whitespace-only text (tesseract emits those for block/line
    boundary bookkeeping with confidence -1).
    """
    n = len(data.get("text", []))
    order: list[tuple[int, int, int]] = []
    groups: dict[tuple[int, int, int], list[int]] = {}
    for i in range(n):
        text = data["text"][i]
        if text is None or str(text).strip() == "":
            continue
        key = (data["block_num"][i], data["par_num"][i], data["line_num"][i])
        if key not in groups:
            groups[key] = []
            order.append(key)
        groups[key].append(i)

    lines: list[OcrLine] = []
    for key in order:
        words: list[OcrWord] = []
        for i in groups[key]:
            conf_raw = float(data["conf"][i])
            confidence = 0.0 if conf_raw < 0 else min(1.0, conf_raw / 100.0)
            x = float(data["left"][i])
            y = float(data["top"][i])
            w = float(data["width"][i])
            h = float(data["height"][i])
            words.append(
                OcrWord(text=str(data["text"][i]), bbox=BBox(x, y, x + w, y + h), confidence=confidence)
            )
        lines.append(OcrLine(words=words))
    return lines


#: Encodings tried, in order, for a ``.txt`` letter. A scanner or a Windows
#: text editor writes cp1252 far more often than it writes UTF-8, and the
#: README promises a plain ``.txt`` always works -- it used to raise
#: ``UnicodeDecodeError`` straight out of ``load_document``.
TEXT_ENCODINGS: tuple[str, ...] = ("utf-8", "cp1252", "latin-1")


def read_letter_text(path: Path) -> str:
    """Decode a text letter, trying the encodings real machines produce.

    ``latin-1`` cannot fail, so this always returns a string; the ordering is
    what keeps a genuine UTF-8 file from being mis-decoded.
    """
    data = path.read_bytes()
    for encoding in TEXT_ENCODINGS:
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", errors="replace")  # pragma: no cover -- latin-1 covers it


def load_document(path: Path, ocr: OcrBackend) -> Document:
    """Load one letter file into a :class:`~mailroom.types.Document`.

    * ``.txt`` -> ``mailroom.testing.document_from_text``, ``born_digital=True``,
      decoded with :func:`read_letter_text` (UTF-8, then cp1252, then latin-1).
    * ``.pdf`` -> :func:`~mailroom.ingest.pdf.extract_pdf_text_pages`; if that
      finds a real text layer, ``born_digital=True``. If it returns ``None``
      (scanned PDF, no text layer), fall back to ``ocr.recognize(path)`` --
      whether that succeeds depends entirely on the backend (see class docs
      above); ``born_digital=False`` for that path.
    * Any other supported extension (an image) -> ``ocr.recognize(path)``,
      ``born_digital=False``.
    """
    path = Path(path)
    suffix = path.suffix.lower()

    if suffix == ".txt":
        return document_from_text(read_letter_text(path), source=path, born_digital=True)

    if suffix == ".pdf":
        pages = extract_pdf_text_pages(path)
        if pages is not None:
            return Document(source_path=path, pages=pages, born_digital=True)
        page = ocr.recognize(path, page_index=0)
        return Document(source_path=path, pages=[page], born_digital=False)

    page = ocr.recognize(path, page_index=0)
    return Document(source_path=path, pages=[page], born_digital=False)


__all__ = [
    "TEXT_ENCODINGS",
    "read_letter_text",
    "FixtureOcrBackend",
    "TesseractOcrBackend",
    "UnavailableOcrBackend",
    "load_document",
]
