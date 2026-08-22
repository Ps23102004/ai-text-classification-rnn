"""M5: per-persona baselines and z-scoring, sentence effect estimation, cluster bootstrap CIs, BH-FDR, split-half reliability. Pure numpy/scipy. See SPEC.md section M5."""
from __future__ import annotations

from thousand_readers.stats.baselines import compute_baselines
from thousand_readers.stats.effects import (
    bootstrap_persona_ci,
    estimate_effects,
    persona_sentence_matrix,
)
from thousand_readers.stats.fdr import benjamini_hochberg
from thousand_readers.stats.proportions import wilson_interval
from thousand_readers.stats.reliability import split_half_reliability

__all__ = [
    "compute_baselines",
    "persona_sentence_matrix",
    "bootstrap_persona_ci",
    "estimate_effects",
    "benjamini_hochberg",
    "split_half_reliability",
    "wilson_interval",
]
