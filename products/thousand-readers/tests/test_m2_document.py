"""M2 tests: segmentation and ablation variant construction. See SPEC.md section M2."""
from __future__ import annotations

import pytest

from conftest import FIXTURE_IDS, fixture_effects_path, fixture_text
from thousand_readers.document import (
    VariantConstructionError,
    all_variants,
    build_variant,
    document_from_text,
    load_document,
    removed_text,
    segment,
)
from thousand_readers.types import GroundTruth


def _fixture_document(doc_id: str):
    return document_from_text(fixture_text(doc_id), doc_id)


@pytest.mark.parametrize("doc_id", FIXTURE_IDS)
def test_fixture_segmentation_matches_ground_truth(doc_id: str) -> None:
    gt = GroundTruth.from_json_file(fixture_effects_path(doc_id))
    doc = _fixture_document(doc_id)
    assert doc.n_sentences == gt.n_sentences
    for i, gts in enumerate(gt.sentences):
        assert doc.sentences[i].text == gts.text, (
            f"{doc_id}[{i}]: got {doc.sentences[i].text!r}, expected {gts.text!r}"
        )


@pytest.mark.parametrize("doc_id", FIXTURE_IDS)
def test_span_exactness_and_coverage(doc_id: str) -> None:
    doc = _fixture_document(doc_id)
    text = doc.text
    prev_end = -1
    covered = bytearray(len(text))
    for s in doc.sentences:
        assert text[s.start : s.end] == s.text
        assert s.start > prev_end, "spans must be ascending and non-overlapping"
        prev_end = s.end
        for i in range(s.start, s.end):
            covered[i] = 1
    for i, ch in enumerate(text):
        if not ch.isspace():
            assert covered[i] == 1, f"{doc_id}: char at {i} ({ch!r}) is not covered by any sentence"


@pytest.mark.parametrize(
    "text,expected_sentences",
    [
        ("Dr. Chen was there.", ["Dr. Chen was there."]),
        ("It saved $1.2M in costs.", ["It saved $1.2M in costs."]),
        ("We met at 3 p.m. and left.", ["We met at 3 p.m. and left."]),
        ("See Alvarez et al. for details.", ["See Alvarez et al. for details."]),
        ("P.S. We integrate with Xero.", ["P.S. We integrate with Xero."]),
        (
            'He wrote, "It works." Then he left.',
            ['He wrote, "It works."', "Then he left."],
        ),
    ],
)
def test_tricky_tokens_do_not_split(text: str, expected_sentences: list[str]) -> None:
    sentences = segment(text)
    assert [s.text for s in sentences] == expected_sentences
    for s in sentences:
        assert text[s.start : s.end] == s.text


def test_paragraph_break_ends_unpunctuated_line() -> None:
    sentences = segment("Dear Dr. Chen,\n\nThanks.")
    assert [s.text for s in sentences] == ["Dear Dr. Chen,", "Thanks."]

    sentences2 = segment("Sincerely,\nPriya Nair\n")
    assert [s.text for s in sentences2] == ["Sincerely,\nPriya Nair"]


@pytest.mark.parametrize("doc_id", FIXTURE_IDS)
def test_variant_differs_by_exactly_one_sentence(doc_id: str) -> None:
    doc = _fixture_document(doc_id)
    for i, sentence in enumerate(doc.sentences):
        variant = build_variant(doc, i)
        normalized_sentence = " ".join(sentence.text.split())

        recovered = removed_text(doc, variant)
        assert " ".join(recovered.split()) == normalized_sentence

        assert "  " not in variant.text, f"{doc_id} ablate_{i}: double space in variant"
        assert "\n\n\n" not in variant.text, f"{doc_id} ablate_{i}: triple newline in variant"
        if normalized_sentence:
            assert normalized_sentence not in " ".join(variant.text.split()), (
                f"{doc_id} ablate_{i}: deleted sentence text still present in variant"
            )


def test_variant_seam_has_no_stray_edge_whitespace() -> None:
    doc = document_from_text("First sentence. Second sentence. Third sentence.", "d")
    first = build_variant(doc, 0)
    assert first.text == "Second sentence. Third sentence."
    last = build_variant(doc, 2)
    assert last.text == "First sentence. Second sentence."
    middle = build_variant(doc, 1)
    assert middle.text == "First sentence. Third sentence."


def test_build_variant_baseline_matches_document_text() -> None:
    doc = _fixture_document("cover_letter")
    baseline = build_variant(doc, None)
    assert baseline.is_baseline
    assert baseline.text == doc.text


def test_build_variant_out_of_range_and_single_sentence_doc() -> None:
    doc = _fixture_document("cover_letter")
    with pytest.raises(VariantConstructionError):
        build_variant(doc, -1)
    with pytest.raises(VariantConstructionError):
        build_variant(doc, doc.n_sentences)

    only = document_from_text("Just one sentence here.", "solo")
    assert only.n_sentences == 1
    with pytest.raises(VariantConstructionError):
        build_variant(only, 0)


def test_removed_text_rejects_mismatched_variant() -> None:
    doc = _fixture_document("cover_letter")
    real_variant = build_variant(doc, 4)
    from thousand_readers.types import DocumentVariant

    forged = DocumentVariant(document_id=doc.id, ablated_index=5, text=real_variant.text)
    with pytest.raises(VariantConstructionError):
        removed_text(doc, forged)

    with pytest.raises(VariantConstructionError):
        removed_text(doc, build_variant(doc, None))  # baseline has no removed text


@pytest.mark.parametrize("doc_id", FIXTURE_IDS)
def test_all_variants_order_and_truncation(doc_id: str) -> None:
    doc = _fixture_document(doc_id)
    variants, dropped = all_variants(doc, max_sentences=doc.n_sentences + 5)
    assert dropped == ()
    assert variants[0].is_baseline
    ablated_indices = [v.ablated_index for v in variants[1:]]
    assert ablated_indices == list(range(doc.n_sentences))


def test_all_variants_truncation_on_cover_letter() -> None:
    doc = _fixture_document("cover_letter")
    assert doc.n_sentences == 18
    variants, dropped = all_variants(doc, max_sentences=10)
    assert dropped == tuple(range(10, 18))
    assert len(variants) == 11
    assert variants[0].is_baseline
    assert [v.ablated_index for v in variants[1:]] == list(range(10))


def test_all_variants_bullet_list_removes_whole_item() -> None:
    text = (
        "Reasons to switch:\n"
        "- Faster onboarding for new hires.\n"
        "- Lower cost per seat than the incumbent.\n"
        "- Priority support with a two-hour response time.\n"
    )
    doc = document_from_text(text, "bullets")
    assert [s.text for s in doc.sentences] == [
        "Reasons to switch:",
        "- Faster onboarding for new hires.",
        "- Lower cost per seat than the incumbent.",
        "- Priority support with a two-hour response time.",
    ]

    variants, dropped = all_variants(doc, max_sentences=doc.n_sentences)
    assert dropped == ()

    item_variant = build_variant(doc, 2)
    assert "Lower cost per seat" not in item_variant.text
    assert "- Faster onboarding for new hires." in item_variant.text
    assert "- Priority support with a two-hour response time." in item_variant.text
    assert "  " not in item_variant.text
    assert "\n\n\n" not in item_variant.text

    intro_variant = build_variant(doc, 0)
    # the deletion is of the FIRST sentence: it drops the seam whitespace it
    # touches, but the document's own pre-existing trailing newline (unrelated
    # to this seam) is untouched, same as it would be in the baseline.
    assert intro_variant.text == (
        "- Faster onboarding for new hires.\n"
        "- Lower cost per seat than the incumbent.\n"
        "- Priority support with a two-hour response time.\n"
    )


def test_load_document_reads_file_verbatim(tmp_path) -> None:
    p = tmp_path / "note.txt"
    content = "Hello there. This is a test.\n"
    p.write_text(content, encoding="utf-8")
    doc = load_document(p)
    assert doc.id == "note"
    assert doc.text == content
    assert [s.text for s in doc.sentences] == ["Hello there.", "This is a test."]

    doc2 = load_document(p, document_id="custom", title="A Title")
    assert doc2.id == "custom"
    assert doc2.title == "A Title"
