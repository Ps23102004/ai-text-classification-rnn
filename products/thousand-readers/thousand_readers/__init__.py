"""Thousand Readers: sentence-level ablation measurement over a simulated reader panel.

The normative contract for every module lives in ``thousand_readers.types``.
The build plan and per-module test plans live in ``SPEC.md`` at the product root.
"""
from thousand_readers.types import (  # noqa: F401
    VALIDITY_DISCLAIMER,
    CostEstimate,
    Document,
    DocumentVariant,
    EmbeddingBackend,
    GridConfig,
    GroundTruth,
    LlmBackend,
    ObjectionCluster,
    PanelResult,
    Persona,
    PersonaAxis,
    PersonaBaseline,
    Read,
    ReadKey,
    Reliability,
    Rubric,
    RubricItem,
    RunManifest,
    Sentence,
    SentenceEffect,
    StatsConfig,
)

from thousand_readers.pipeline import run_panel  # noqa: F401  (the one-call entry point)

__version__ = "0.1.0"
