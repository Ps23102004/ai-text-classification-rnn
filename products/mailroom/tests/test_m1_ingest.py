"""Tests for mailroom.ingest (M1): discovery, born-digital PDF text, OCR
backends, and load_document composition.

Offline, zero network, zero model weights, no tesseract binary, no poppler
required -- per SPEC. The one real-PDF test hand-builds a minimal PDF byte
stream (a valid xref/trailer, one BT/Tj text object per line) so pdfplumber
has something genuine to parse without any PDF-writing dependency.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from mailroom.config import FIXTURES_DIR
from mailroom.ingest import (
    SUPPORTED_EXTENSIONS,
    FixtureOcrBackend,
    TesseractOcrBackend,
    discover_files,
    extract_pdf_text_pages,
    group_words_into_lines,
    load_document,
)
from mailroom.ingest.deskew import deskew_available, deskew_image
from mailroom.testing import list_fixture_names, load_fixture
from mailroom.types import OcrUnavailableError


# ---------------------------------------------------------------------------
# Minimal hand-built PDF helper (see module docstring)
# ---------------------------------------------------------------------------


def _pdf_object(num: int, body: bytes) -> bytes:
    return b"%d 0 obj\n%s\nendobj\n" % (num, body)


def build_minimal_pdf(lines: list[tuple[str, int]]) -> bytes:
    """Build a tiny valid single-page PDF with one Tj per given line.

    ``lines`` is ``[(text, y_from_top), ...]``; y is measured in points from
    the top of a 792pt-tall page (converted to PDF's bottom-up Td here).
    """
    font_obj = _pdf_object(4, b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>")
    catalog_obj = _pdf_object(1, b"<< /Type /Catalog /Pages 2 0 R >>")
    pages_obj = _pdf_object(2, b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>")
    page_obj = _pdf_object(
        3,
        b"<< /Type /Page /Parent 2 0 R /Resources << /Font << /F1 4 0 R >> >> "
        b"/MediaBox [0 0 612 792] /Contents 5 0 R >>",
    )
    parts = []
    for text, y_from_top in lines:
        y = 792 - y_from_top
        parts.append(f"BT /F1 12 Tf 72 {y} Td ({text}) Tj ET".encode("ascii"))
    stream = b"\n".join(parts)
    content_obj = _pdf_object(
        5, b"<< /Length %d >>\nstream\n%s\nendstream" % (len(stream), stream)
    )

    objects = [catalog_obj, pages_obj, page_obj, font_obj, content_obj]
    buf = bytearray(b"%PDF-1.4\n")
    offsets = []
    for obj in objects:
        offsets.append(len(buf))
        buf += obj
    xref_offset = len(buf)
    buf += b"xref\n0 %d\n" % (len(objects) + 1)
    buf += b"0000000000 65535 f \n"
    for off in offsets:
        buf += ("%010d 00000 n \n" % off).encode("ascii")
    buf += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF" % (
        len(objects) + 1,
        xref_offset,
    )
    return bytes(buf)


# ---------------------------------------------------------------------------
# 1. discover_files
# ---------------------------------------------------------------------------


def test_discover_files_finds_supported_and_skips_hidden(tmp_path: Path) -> None:
    (tmp_path / "sub").mkdir()
    (tmp_path / ".hidden_dir").mkdir()
    (tmp_path / "sub" / ".hidden_sub").mkdir()

    keep_1 = tmp_path / "letter_a.pdf"
    keep_2 = tmp_path / "sub" / "letter_b.PNG"  # extension case should not matter
    keep_3 = tmp_path / "sub" / "letter_c.txt"
    keep_1.write_bytes(b"x")
    keep_2.write_bytes(b"x")
    keep_3.write_text("x")

    # unsupported extension
    (tmp_path / "notes.docx").write_bytes(b"x")
    # hidden file directly under root
    (tmp_path / ".hidden_file.pdf").write_bytes(b"x")
    # file under a hidden directory
    (tmp_path / ".hidden_dir" / "letter_d.pdf").write_bytes(b"x")
    (tmp_path / "sub" / ".hidden_sub" / "letter_e.pdf").write_bytes(b"x")

    result = discover_files(tmp_path)

    assert result == sorted([keep_1, keep_2, keep_3])
    assert SUPPORTED_EXTENSIONS == frozenset(
        {".pdf", ".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp", ".txt"}
    )


def test_discover_files_empty_dir(tmp_path: Path) -> None:
    assert discover_files(tmp_path) == []


# ---------------------------------------------------------------------------
# 2. load_document on a fixture .txt
# ---------------------------------------------------------------------------


def test_load_document_txt_fixture_round_trips() -> None:
    fixture = load_fixture("irs_cp2000")
    doc = load_document(fixture.text_path, ocr=FixtureOcrBackend(FIXTURES_DIR))

    file_text = fixture.text_path.read_text(encoding="utf-8")
    if file_text.endswith("\n"):
        file_text = file_text[:-1]

    assert len(doc.pages) == 1
    assert doc.pages[0].text == file_text
    assert doc.born_digital is True


# ---------------------------------------------------------------------------
# 3. FixtureOcrBackend sibling/fixture resolution
# ---------------------------------------------------------------------------


def test_fixture_ocr_backend_resolves_fixture_dir_stem() -> None:
    backend = FixtureOcrBackend(FIXTURES_DIR)
    fake_png = FIXTURES_DIR / "scam_gift_card.png"  # need not exist on disk
    page = backend.recognize(fake_png)

    expected_text = (FIXTURES_DIR / "scam_gift_card.txt").read_text(encoding="utf-8")
    if expected_text.endswith("\n"):
        expected_text = expected_text[:-1]
    assert page.text == expected_text
    assert page.page_index == 0


def test_fixture_ocr_backend_resolves_sibling_txt(tmp_path: Path) -> None:
    sibling_txt = tmp_path / "letter.txt"
    sibling_txt.write_text("Hello there\nSecond line", encoding="utf-8")
    fake_image = tmp_path / "letter.png"  # does not need to exist

    backend = FixtureOcrBackend(FIXTURES_DIR)
    page = backend.recognize(fake_image, page_index=2)

    assert page.text == "Hello there\nSecond line"
    assert page.page_index == 2


def test_fixture_ocr_backend_missing_raises() -> None:
    backend = FixtureOcrBackend(FIXTURES_DIR)
    with pytest.raises(FileNotFoundError):
        backend.recognize(Path("/no/such/dir/nonexistent_letter.png"))


# ---------------------------------------------------------------------------
# 4. Born-digital PDF: hand-built PDF + direct unit test of the grouping fn
# ---------------------------------------------------------------------------


def test_extract_pdf_text_pages_hand_built_single_line(tmp_path: Path) -> None:
    pdf_bytes = build_minimal_pdf([("Hello World from Mailroom test", 80)])
    pdf_path = tmp_path / "mini.pdf"
    pdf_path.write_bytes(pdf_bytes)

    pages = extract_pdf_text_pages(pdf_path)

    assert pages is not None
    assert len(pages) == 1
    assert pages[0].page_index == 0
    assert pages[0].width == pytest.approx(612.0)
    assert pages[0].height == pytest.approx(792.0)
    words = [w.text for line in pages[0].lines for w in line.words]
    assert words == ["Hello", "World", "from", "Mailroom", "test"]
    # real, non-degenerate boxes with confidence 1.0
    for line in pages[0].lines:
        for w in line.words:
            assert w.confidence == 1.0
            assert w.bbox.x1 > w.bbox.x0
            assert w.bbox.y1 > w.bbox.y0


def test_extract_pdf_text_pages_hand_built_multiline_and_paragraph_gap(tmp_path: Path) -> None:
    # Two lines close together (same paragraph), then a big vertical gap,
    # then a third line -- the gap must produce a blank OcrLine between them.
    pdf_bytes = build_minimal_pdf(
        [
            ("Dear Customer", 60),
            ("This is line two", 78),
            ("This is after a big gap", 220),
        ]
    )
    pdf_path = tmp_path / "mini2.pdf"
    pdf_path.write_bytes(pdf_bytes)

    pages = extract_pdf_text_pages(pdf_path)
    assert pages is not None
    lines = pages[0].lines
    texts = [line.text for line in lines]

    assert texts[0] == "Dear Customer"
    assert texts[1] == "This is line two"
    assert "" in texts, f"expected a blank paragraph-break line, got {texts!r}"
    assert texts[-1] == "This is after a big gap"
    # the blank line must sit strictly between paragraph 1 and paragraph 2
    blank_index = texts.index("")
    assert 1 < blank_index < len(texts) - 1


def test_extract_pdf_text_pages_scanned_returns_none(tmp_path: Path) -> None:
    # A PDF with fewer than 5 words total anywhere counts as "scanned".
    pdf_bytes = build_minimal_pdf([("Hi", 80)])
    pdf_path = tmp_path / "scanned.pdf"
    pdf_path.write_bytes(pdf_bytes)

    assert extract_pdf_text_pages(pdf_path) is None


def test_group_words_into_lines_synthetic_dicts() -> None:
    """Direct unit test of the word -> line grouping function, independent
    of any real PDF, per SPEC's fallback option for test 4."""
    words = [
        {"text": "Second", "x0": 100.0, "x1": 140.0, "top": 20.0, "bottom": 32.0},
        {"text": "First", "x0": 10.0, "x1": 50.0, "top": 20.0, "bottom": 32.0},
        {"text": "line", "x0": 60.0, "x1": 90.0, "top": 21.5, "bottom": 33.5},  # within tolerance
        {"text": "Far", "x0": 10.0, "x1": 40.0, "top": 200.0, "bottom": 212.0},  # big gap
    ]
    lines = group_words_into_lines(words)
    texts = [line.text for line in lines]
    assert texts[0] == "First line Second"
    assert "" in texts
    assert texts[-1] == "Far"


def test_group_words_into_lines_empty() -> None:
    assert group_words_into_lines([]) == []


# ---------------------------------------------------------------------------
# 5. TesseractOcrBackend unavailable in this container; scanned-PDF fallback
#    still works via FixtureOcrBackend's stem lookup.
# ---------------------------------------------------------------------------


def test_tesseract_backend_unavailable_in_this_container() -> None:
    with pytest.raises(OcrUnavailableError) as excinfo:
        TesseractOcrBackend()
    assert "tesseract" in str(excinfo.value).lower()


def test_load_document_scanned_pdf_falls_back_to_fixture_ocr(tmp_path: Path) -> None:
    # A "scanned" PDF: fewer than 5 words of real text, so
    # extract_pdf_text_pages returns None and load_document must fall back
    # to the given OCR backend. FixtureOcrBackend resolves via the stem
    # lookup, entirely independent of the (nearly empty) PDF bytes.
    pdf_bytes = build_minimal_pdf([("Hi", 80)])
    pdf_path = tmp_path / "scam_gift_card.pdf"
    pdf_path.write_bytes(pdf_bytes)

    doc = load_document(pdf_path, ocr=FixtureOcrBackend(FIXTURES_DIR))

    expected_text = (FIXTURES_DIR / "scam_gift_card.txt").read_text(encoding="utf-8")
    if expected_text.endswith("\n"):
        expected_text = expected_text[:-1]
    assert doc.pages[0].text == expected_text
    assert doc.born_digital is False


def test_load_document_scanned_pdf_with_tesseract_backend_raises_named_gap(tmp_path: Path) -> None:
    pdf_bytes = build_minimal_pdf([("Hi", 80)])
    pdf_path = tmp_path / "scanned.pdf"
    pdf_path.write_bytes(pdf_bytes)

    class _FakeTesseractLike:
        """Mimics TesseractOcrBackend.recognize's PDF rejection without
        needing a real tesseract binary to construct."""

        def recognize(self, image_path: Path, *, page_index: int = 0):
            if Path(image_path).suffix.lower() == ".pdf":
                raise OcrUnavailableError(
                    f"{image_path}: cannot rasterize PDFs (no poppler in this build)"
                )
            raise AssertionError("should not be called for a .pdf path")

    with pytest.raises(OcrUnavailableError) as excinfo:
        load_document(pdf_path, ocr=_FakeTesseractLike())
    assert "poppler" in str(excinfo.value).lower() or "pdf" in str(excinfo.value).lower()


def test_tesseract_backend_recognize_rejects_pdf_path_directly() -> None:
    # Exercise the exact rejection logic inside TesseractOcrBackend without
    # constructing it (construction itself already raises here).
    from mailroom.ingest.ocr import TesseractOcrBackend as RealBackend

    # Bypass __init__ (which requires a working tesseract binary) to unit
    # test recognize()'s PDF guard in isolation.
    backend = object.__new__(RealBackend)
    with pytest.raises(OcrUnavailableError) as excinfo:
        RealBackend.recognize(backend, Path("some_scan.pdf"))
    assert "poppler" in str(excinfo.value).lower()


# ---------------------------------------------------------------------------
# 6. Canonical text round-trip for every page produced anywhere
# ---------------------------------------------------------------------------


def test_all_fixture_pages_round_trip_via_line_spans() -> None:
    for name in list_fixture_names():
        fixture = load_fixture(name)
        for page in fixture.document.pages:
            spans = page.line_spans()
            assert len(spans) == len(page.lines)
            for (start, end), line in zip(spans, page.lines):
                assert page.text[start:end] == line.text
            # joining all lines reproduces the canonical text
            assert "\n".join(page.text[s:e] for s, e in spans) == page.text


def test_hand_built_pdf_pages_round_trip(tmp_path: Path) -> None:
    pdf_bytes = build_minimal_pdf(
        [("Dear Customer", 60), ("This is line two", 78), ("Far away line", 220)]
    )
    pdf_path = tmp_path / "roundtrip.pdf"
    pdf_path.write_bytes(pdf_bytes)
    pages = extract_pdf_text_pages(pdf_path)
    assert pages is not None
    for page in pages:
        spans = page.line_spans()
        for (start, end), line in zip(spans, page.lines):
            assert page.text[start:end] == line.text


def test_fixture_ocr_backend_pages_round_trip() -> None:
    backend = FixtureOcrBackend(FIXTURES_DIR)
    for name in list_fixture_names():
        page = backend.recognize(FIXTURES_DIR / f"{name}.made_up_ext")
        for start, end in page.line_spans():
            assert page.text[start:end] in page.text  # trivial containment
        assert "\n".join(line.text for line in page.lines) == page.text


# ---------------------------------------------------------------------------
# Extra: deskew helper is an honest no-op here (no opencv installed)
# ---------------------------------------------------------------------------


def test_deskew_is_honest_noop_in_this_container() -> None:
    assert deskew_available() is False

    class _FakeImage:
        pass

    img = _FakeImage()
    assert deskew_image(img) is img  # exact identity: untouched


def test_multipage_txt_document_ordering() -> None:
    text = "Page one line 1\nPage one line 2\fPage two line 1"
    from mailroom.testing import document_from_text

    doc = document_from_text(text, source=Path("multi.txt"), born_digital=True)
    assert len(doc.pages) == 2
    assert doc.pages[0].page_index == 0
    assert doc.pages[1].page_index == 1
    assert doc.pages[0].text == "Page one line 1\nPage one line 2"
    assert doc.pages[1].text == "Page two line 1"
    assert doc.text == text
