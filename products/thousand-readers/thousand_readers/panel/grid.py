"""M4: the read-grid scheduler -- turns a document, a panel and a ``GridConfig``
into an ordered, deterministic plan of individual reads.

Two properties matter more than anything else here, because everything
downstream depends on them silently holding:

* **Entry order is prefix-cache-friendly.** All of one persona's reads are
  contiguous, so a real backend that reuses the KV cache for an identical
  system-prompt prefix (see ``Persona.system_prompt``) only pays for that
  prefix once per persona, not once per read. Within a persona, baseline
  repeats come first (so a resumed run reproduces its z-score reference
  early) and ablations follow in ascending sentence order, repeats innermost.
  This order is NORMATIVE (SPEC.md M4) -- reordering it silently changes
  nothing about correctness, but it would quietly undo the caching benefit
  the cost estimator promises the user, which makes it a real regression even
  though no test failure would announce it on its own; ``test_plan_size_order_and_seeds``
  pins it.
* **No truncation is silent.** A document longer than ``grid.max_sentences``
  either raises (the default) or, if the caller explicitly opts in, drops the
  excess sentences with a loud ``WARNING`` log naming exactly which indices
  were dropped. Every downstream statistic (bootstrap CIs, BH-FDR, split-half
  reliability) is computed only over the sentences actually measured; a user
  who does not know some sentences were dropped would read those statistics
  as claims about the whole document, which they would not be.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Sequence

from thousand_readers.document.variants import all_variants
from thousand_readers.types import (
    BASELINE_VARIANT_ID,
    Document,
    DocumentVariant,
    GridConfig,
    Persona,
    ReadKey,
    read_seed,
)

logger = logging.getLogger("thousand_readers.panel")

__all__ = ["GridTooLargeError", "PlanEntry", "build_read_plan"]


class GridTooLargeError(ValueError):
    """The document has more sentences than ``grid.max_sentences`` and the
    caller did not opt into truncation. Raised instead of silently dropping
    sentences -- see the module docstring."""


@dataclass(frozen=True)
class PlanEntry:
    """One scheduled read: which persona reads which variant, which repeat,
    and the exact seed it must be executed with."""

    key: ReadKey
    persona: Persona
    variant: DocumentVariant
    seed: int


def build_read_plan(
    document: Document,
    personas: Sequence[Persona],
    grid: GridConfig,
    allow_truncate: bool = False,
) -> tuple[tuple[PlanEntry, ...], tuple[int, ...]]:
    """The full read plan for this document/panel/grid.

    Returns ``(entries, dropped_sentence_indices)``. Raises
    ``GridTooLargeError`` when ``document.n_sentences > grid.max_sentences``
    and ``allow_truncate`` is False; the message names both counts and the
    flag that would let the caller proceed. When truncation IS allowed, the
    dropped indices are logged at WARNING before this function returns them,
    never merely returned and left for the caller to notice.
    """
    if document.n_sentences > grid.max_sentences and not allow_truncate:
        raise GridTooLargeError(
            f"document {document.id!r} has {document.n_sentences} sentences but "
            f"grid.max_sentences={grid.max_sentences}; sentences "
            f"{grid.max_sentences}..{document.n_sentences - 1} would be dropped from "
            "measurement. Pass allow_truncate=True (CLI: --allow-truncate) to proceed "
            "anyway -- the drop will be logged and recorded in the run manifest."
        )

    variants, dropped = all_variants(document, grid.max_sentences)
    if dropped:
        logger.warning(
            "document %r has %d sentences; grid.max_sentences=%d truncates measurement, "
            "dropping sentence indices %s (these sentences are never ablated or scored "
            "in this run)",
            document.id,
            document.n_sentences,
            grid.max_sentences,
            list(dropped),
        )

    baseline_variant = variants[0]
    ablation_variants = variants[1:]  # ascending sentence order, guaranteed by all_variants

    entries: list[PlanEntry] = []
    for persona in personas:
        for repeat in range(grid.baseline_repeats):
            key = ReadKey(persona.id, BASELINE_VARIANT_ID, repeat)
            seed = read_seed(persona.seed, BASELINE_VARIANT_ID, repeat)
            entries.append(PlanEntry(key=key, persona=persona, variant=baseline_variant, seed=seed))
        for variant in ablation_variants:
            for repeat in range(grid.ablated_repeats):
                key = ReadKey(persona.id, variant.variant_id, repeat)
                seed = read_seed(persona.seed, variant.variant_id, repeat)
                entries.append(PlanEntry(key=key, persona=persona, variant=variant, seed=seed))

    return tuple(entries), dropped
