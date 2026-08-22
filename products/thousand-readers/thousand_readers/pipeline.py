"""The one-call pipeline: a document in, a measured ``PanelResult`` out.

This is the library entry point the CLI, the tests, and any embedding caller
share. One call to :func:`run_panel` performs the whole measurement chain:

    document -> personas -> read grid -> reads (cached, resumable)
             -> per-persona baselines -> z-scores -> per-sentence effects
             -> persona-bootstrap CIs -> Benjamini-Hochberg FDR
             -> split-half reliability -> objection clustering
             -> PanelResult

Everything below the surface is owned by the modules M1-M6 and is called by
``thousand_readers.panel.runner.run_panel`` exactly as SPEC.md fixes it; this
facade adds the two conveniences a caller should not have to hand-roll and
gets exactly nothing else to decide:

* the panel itself: personas are SAMPLED from the explicit axes with
  ``sample_personas(grid.n_personas, grid.panel_seed)``, never hand-written,
  unless the caller supplies a pre-sampled panel of exactly that size;
* the default instruments: ``HashingEmbedder`` for objection clustering when
  no embedder is given.

It deliberately does NOT default the backend. Which model reads the document
is the one decision with a real cost and a real meaning (simulator vs a live
Ollama server), and defaulting it would hide that choice.
"""
from __future__ import annotations

from pathlib import Path
from typing import Callable, Sequence

from thousand_readers.backends.embeddings import HashingEmbedder
from thousand_readers.document.segmenter import document_from_text, load_document
from thousand_readers.panel.runner import run_panel as _run_panel_grid
from thousand_readers.personas.sampling import sample_personas
from thousand_readers.types import (
    Document,
    EmbeddingBackend,
    GridConfig,
    LlmBackend,
    PanelResult,
    Persona,
    StatsConfig,
)

__all__ = ["run_panel", "document_from_text", "load_document"]


def run_panel(
    document: Document,
    backend: LlmBackend,
    *,
    grid: GridConfig | None = None,
    stats: StatsConfig | None = None,
    cache_root: str | Path = "data/runs",
    personas: Sequence[Persona] | None = None,
    embedder: EmbeddingBackend | None = None,
    max_workers: int = 2,
    progress: Callable[[int, int, int], None] | None = None,
    allow_truncate: bool = False,
) -> PanelResult:
    """Measure ``document`` with a persona panel by sentence ablation.

    Args:
        document: a segmented :class:`~thousand_readers.types.Document`. Build
            one from raw text with :func:`document_from_text` or from a file
            with :func:`load_document` (both re-exported here).
        backend: the model seam -- ``SimulatedBackend`` (offline, seeded, with
            ground truth built in) or ``OllamaBackend`` (a real local model).
        grid: read-grid shape; defaults to the shipped honest grid
            (32 personas, 6 baseline + 2 ablated repeats, <= 25 sentences).
        stats: estimation settings (bootstrap draws, CI level, alpha, ...).
        cache_root: directory for the resumable on-disk read cache. Every
            (document text, backend name, grid) triple gets its own run
            directory; re-running an identical call makes zero new read calls.
        personas: a pre-sampled panel. Leave ``None`` (the default, and the
            product's design) to sample stratified personas from the explicit
            axes with ``grid.panel_seed``. If given, it must contain exactly
            ``grid.n_personas`` personas -- the grid names the run's cache, so
            the two may never disagree.
        embedder: embedding backend for objection clustering; defaults to the
            deterministic offline ``HashingEmbedder``.
        max_workers: concurrent backend calls (I/O-bound for Ollama).
        progress: optional callback ``(done, total, cache_hits)``.
        allow_truncate: permit measuring only the first ``grid.max_sentences``
            sentences of an oversized document. Never silent: dropped indices
            are logged loudly and recorded in the result manifest.

    Returns:
        A complete :class:`~thousand_readers.types.PanelResult`: per-sentence
        effects with persona-bootstrap CIs and Benjamini-Hochberg q-values,
        split-half reliability, objection clusters, per-persona baselines and
        the run manifest. The result also lands as ``result.json`` in the run's
        cache directory.

    Everything in the result describes the model's simulated panel. It is not
    a prediction of real human behaviour (``PanelResult.disclaimer``).
    """
    grid = grid if grid is not None else GridConfig()
    stats = stats if stats is not None else StatsConfig()
    if personas is None:
        panel: tuple[Persona, ...] = sample_personas(grid.n_personas, grid.panel_seed)
    else:
        panel = tuple(personas)
    return _run_panel_grid(
        document=document,
        personas=panel,
        backend=backend,
        embedder=embedder if embedder is not None else HashingEmbedder(),
        grid=grid,
        stats=stats,
        cache_root=Path(cache_root),
        max_workers=max_workers,
        progress=progress,
        allow_truncate=allow_truncate,
    )
