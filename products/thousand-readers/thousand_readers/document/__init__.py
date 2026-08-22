"""M2: sentence segmentation with exact char spans, and ablation variant construction. See SPEC.md section M2."""
from thousand_readers.document.segmenter import (  # noqa: F401
    ABBREVIATIONS,
    document_from_text,
    load_document,
    segment,
)
from thousand_readers.document.variants import (  # noqa: F401
    VariantConstructionError,
    all_variants,
    build_variant,
    removed_text,
)

__all__ = [
    "ABBREVIATIONS",
    "segment",
    "document_from_text",
    "load_document",
    "VariantConstructionError",
    "build_variant",
    "all_variants",
    "removed_text",
]
