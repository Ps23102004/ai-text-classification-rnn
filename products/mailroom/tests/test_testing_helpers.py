"""Tests for mailroom.testing, the fixture-to-OcrPage helpers (architect-owned)."""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path

import pytest

from mailroom import testing as H
from mailroom.types import ExtractedFact, FactKind


SAMPLE = "Notice date: August 5, 2026\n\nProposed amount due: $2,473.00\nCall 1-800-829-8310 today."


class TestPageFromText:
    def test_round_trip_exact(self) -> None:
        page = H.page_from_text(SAMPLE)
        assert page.text == SAMPLE

    def test_trailing_newline_dropped(self) -> None:
        assert H.page_from_text(SAMPLE + "\n").text == SAMPLE

    def test_blank_lines_have_no_words(self) -> None:
        page = H.page_from_text(SAMPLE)
        assert page.lines[1].words == []
        assert page.lines[1].text == ""

    def test_word_boxes_deterministic_and_ordered(self) -> None:
        p1 = H.page_from_text(SAMPLE)
        p2 = H.page_from_text(SAMPLE)
        words1 = [w for line in p1.lines for w in line.words]
        words2 = [w for line in p2.lines for w in line.words]
        assert words1 == words2
        # within a line, x positions strictly increase
        for line in p1.lines:
            xs = [w.bbox.x0 for w in line.words]
            assert xs == sorted(xs)

    def test_double_space_rejected(self) -> None:
        with pytest.raises(ValueError):
            H.page_from_text("bad  spacing")

    def test_line_spans_slice_back_to_lines(self) -> None:
        page = H.page_from_text(SAMPLE)
        for (start, end), line in zip(page.line_spans(), page.lines):
            assert page.text[start:end] == line.text


class TestDocumentFromText:
    def test_form_feed_splits_pages(self) -> None:
        doc = H.document_from_text("page one\ftwo here", source="x.txt")
        assert len(doc.pages) == 2
        assert doc.pages[0].text == "page one"
        assert doc.pages[1].page_index == 1
        assert doc.text == "page one\ftwo here"


class TestFixtureLoading:
    def test_all_eight_fixtures_present(self) -> None:
        names = H.list_fixture_names()
        assert names == sorted(names)
        assert set(names) >= {
            "irs_cp2000",
            "ssa_overpayment",
            "medicaid_redetermination",
            "uscis_rfe",
            "collections_midland",
            "utility_shutoff",
            "scam_gift_card",
            "scam_lookalike_domain",
        }

    def test_load_fixture_round_trips_file_text(self) -> None:
        for name in H.list_fixture_names():
            fx = H.load_fixture(name)
            file_text = fx.text_path.read_text(encoding="utf-8")
            assert fx.document.text == file_text.rstrip("\n"), name
            assert fx.document.pages[0].page_index == 0
            assert fx.expected, f"{name} sidecar has no 'expected' object"

    def test_missing_fixture_raises(self) -> None:
        with pytest.raises(FileNotFoundError):
            H.load_fixture("no_such_letter")


class TestProvenanceHelper:
    def test_valid_span_passes(self) -> None:
        page = H.page_from_text(SAMPLE)
        start = page.text.index("$2,473.00")
        fact = ExtractedFact(
            kind=FactKind.AMOUNT,
            raw_text="$2,473.00",
            normalized=Decimal("2473.00"),
            page_index=0,
            char_start=start,
            char_end=start + len("$2,473.00"),
            extractor="test/v1",
        )
        H.assert_fact_spans_valid(fact, page)  # no raise

    def test_wrong_span_fails_loudly(self) -> None:
        page = H.page_from_text(SAMPLE)
        fact = ExtractedFact(
            kind=FactKind.AMOUNT,
            raw_text="$2,473.00",
            normalized=Decimal("2473.00"),
            page_index=0,
            char_start=0,
            char_end=9,
            extractor="test/v1",
        )
        with pytest.raises(AssertionError, match="provenance violation"):
            H.assert_fact_spans_valid(fact, page)

    def test_wrong_page_index_fails(self) -> None:
        page = H.page_from_text(SAMPLE, page_index=1)
        start = page.text.index("$2,473.00")
        fact = ExtractedFact(
            kind=FactKind.AMOUNT,
            raw_text="$2,473.00",
            normalized=Decimal("2473.00"),
            page_index=0,
            char_start=start,
            char_end=start + 9,
            extractor="test/v1",
        )
        with pytest.raises(AssertionError, match="page_index"):
            H.assert_fact_spans_valid(fact, page)

    def test_span_past_end_fails(self) -> None:
        page = H.page_from_text("short")
        with pytest.raises(AssertionError, match="exceeds"):
            H.assert_fact_spans_valid(
                ExtractedFact(
                    kind=FactKind.CASE_NUMBER,
                    raw_text="XYZ",
                    normalized="XYZ",
                    page_index=0,
                    char_start=100,
                    char_end=103,
                    extractor="test/v1",
                ),
                page,
            )


class TestFixturesRoot:
    def test_root_exists_and_is_configured_dir(self) -> None:
        root = H.fixtures_root()
        assert root.is_dir()
        assert (root / "irs_cp2000.txt").exists()
        assert root == Path(__file__).resolve().parent / "fixtures"
