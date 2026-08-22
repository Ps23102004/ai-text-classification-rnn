"""M2: ablation variant construction -- deleting exactly one sentence, cleanly.

Variant text is always reconstructed by code, never by a model (SPEC, DESIGN
OVERVIEW). ``build_variant`` computes the join purely from the two surrounding
whitespace runs it already has on hand (the tail of ``left`` and the head of
``right``), rather than concatenating first and then re-scanning the merged
string for damage. That keeps every edit anchored exactly at the deletion seam:
untouched regions of the document are never revisited, and there is no pointer
arithmetic to get wrong across multiple in-place passes over a merged string.
"""
from __future__ import annotations

import re

from thousand_readers.types import Document, DocumentVariant

_TRAILING_WS_RE = re.compile(r"[ \t\n]*\Z")
_LEADING_WS_RE = re.compile(r"\A[ \t\n]*")


class VariantConstructionError(ValueError):
    """Raised when a variant cannot be built, or does not correspond to a clean
    single-sentence deletion of its document."""


def _clean_seam(left: str, right: str) -> str:
    """Join ``left`` and ``right`` (the document text before/after the deleted
    sentence's span) with the SPEC seam-cleanup rules applied only at the join:

    * runs of spaces/tabs collapse to one space;
    * runs of 2+ newlines collapse to exactly two (this also covers "deleting the
      sentence empties its paragraph" -- an emptied paragraph is exactly the case
      where both sides contribute newlines and the combined run exceeds two);
    * a stray space adjacent to a newline is dropped, never preserved as " \\n";
    * whitespace touching the very start or end of the document is dropped
      entirely, not merely collapsed (a document must not open or close on a
      blank line just because its first/last sentence was removed).
    """
    left_ws = _TRAILING_WS_RE.search(left).group(0)
    left_core = left[: len(left) - len(left_ws)]
    right_ws = _LEADING_WS_RE.match(right).group(0)
    right_core = right[len(right_ws) :]

    if left_core == "" or right_core == "":
        # The deletion touches the true start or end of the document: no
        # separator survives there, whatever whitespace used to sit at the seam.
        return left_core + right_core

    combined_ws = left_ws + right_ws
    n_newlines = combined_ws.count("\n")
    if n_newlines >= 2:
        joiner = "\n\n"
    elif n_newlines == 1:
        # Exactly one bare newline separated the surviving neighbors (no blank
        # line): preserve that single-newline structure rather than flattening
        # it to a space, mirroring the segmenter's own "single newlines are not
        # paragraph boundaries" treatment.
        joiner = "\n"
    else:
        joiner = " " if combined_ws else ""
    return left_core + joiner + right_core


def build_variant(document: Document, ablated_index: int | None) -> DocumentVariant:
    """The baseline (``ablated_index=None``) or the document with sentence
    ``ablated_index`` deleted and the seam cleaned up."""
    if ablated_index is None:
        return DocumentVariant(document_id=document.id, ablated_index=None, text=document.text)
    if not (0 <= ablated_index < document.n_sentences):
        raise VariantConstructionError(
            f"ablated_index {ablated_index} out of range for document {document.id!r} "
            f"with {document.n_sentences} sentences"
        )
    s = document.sentences[ablated_index]
    left = document.text[: s.start]
    right = document.text[s.end :]
    new_text = _clean_seam(left, right)
    if not new_text.strip():
        raise VariantConstructionError(
            f"deleting sentence {ablated_index} of document {document.id!r} would leave "
            "an empty document"
        )
    return DocumentVariant(document_id=document.id, ablated_index=ablated_index, text=new_text)


def all_variants(
    document: Document, max_sentences: int
) -> tuple[tuple[DocumentVariant, ...], tuple[int, ...]]:
    """The baseline plus one ablation per measured sentence.

    Measures sentences ``[0, min(n, max_sentences))``, in ascending order, after
    the baseline. Sentences at or past ``max_sentences`` are reported as dropped
    but never cause this function to raise -- the caller (M4) decides whether
    truncating a document that size is allowed.
    """
    n = document.n_sentences
    measured_n = min(n, max_sentences)
    variants = [build_variant(document, None)]
    for i in range(measured_n):
        variants.append(build_variant(document, i))
    dropped = tuple(range(measured_n, n))
    return tuple(variants), dropped


def removed_text(document: Document, variant: DocumentVariant) -> str:
    """Recover exactly what ``build_variant`` removed to produce ``variant``.

    Aligns ``variant.text`` against ``document.text`` by their common prefix and
    (independently) their common suffix, each ANCHORED to the recorded sentence
    span (``document.sentences[idx].start/.end``): a raw, unanchored diff is
    ambiguous whenever the deleted sentence happens to start or end with the
    same characters as the text now sitting next to it at the seam (e.g. two
    consecutive sentences that both start with "I "), which would otherwise let
    the diff silently swallow or donate a few characters at the boundary. This
    is the guard M4 runs on every scheduled variant: it does not trust
    ``variant.ablated_index`` blindly, it re-derives the removal from the two
    texts and only then checks the recorded sentence matches it (after
    whitespace normalization, since the seam join can add or drop a joining
    space/newline that is not part of the sentence itself).
    """
    if variant.ablated_index is None:
        raise VariantConstructionError("the baseline variant has no removed text")
    idx = variant.ablated_index
    if not (0 <= idx < document.n_sentences):
        raise VariantConstructionError(
            f"ablated_index {idx} out of range for document {document.id!r} "
            f"with {document.n_sentences} sentences"
        )
    if variant.document_id != document.id:
        raise VariantConstructionError(
            f"variant document_id {variant.document_id!r} does not match document {document.id!r}"
        )

    base = document.text
    var = variant.text
    s = document.sentences[idx]

    bound = min(len(base), len(var))
    p = 0
    while p < bound and base[p] == var[p]:
        p += 1
    prefix_len = min(p, s.start)

    q = 0
    while q < bound and base[len(base) - 1 - q] == var[len(var) - 1 - q]:
        q += 1
    suffix_len = min(q, len(base) - s.end)

    removed = base[prefix_len : len(base) - suffix_len]

    normalized_removed = " ".join(removed.split())
    expected = document.sentences[idx].text
    normalized_expected = " ".join(expected.split())
    if normalized_removed != normalized_expected:
        raise VariantConstructionError(
            f"variant for sentence {idx} of document {document.id!r} does not correspond "
            f"to a clean single-sentence deletion: recovered {normalized_removed!r}, "
            f"expected {normalized_expected!r}"
        )
    return removed
