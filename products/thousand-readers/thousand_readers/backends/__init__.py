"""M3: LlmBackend implementations (OllamaBackend, SimulatedBackend with built-in ground truth) and EmbeddingBackend implementations. See SPEC.md section M3."""
from __future__ import annotations

from .base import BackendError
from .embeddings import HashingEmbedder, OllamaEmbedder
from .ollama import OllamaBackend, build_rubric_instructions, rubric_json_schema
from .simulated import (
    GENERIC_OBJECTIONS,
    OBJECTION_TEMPLATES,
    SimPersonaParams,
    SimulatedBackend,
    synthetic_ground_truth,
)

__all__ = [
    "BackendError",
    "SimPersonaParams",
    "SimulatedBackend",
    "synthetic_ground_truth",
    "OBJECTION_TEMPLATES",
    "GENERIC_OBJECTIONS",
    "OllamaBackend",
    "build_rubric_instructions",
    "rubric_json_schema",
    "HashingEmbedder",
    "OllamaEmbedder",
]
