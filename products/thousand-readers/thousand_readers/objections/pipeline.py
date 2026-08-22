"""Objection mining: embed, cluster, rank and label the panel's free-text objections.

WHY SHARE OF DISTINCT PERSONAS, NOT RAW READ COUNT
====================================================
Every read carries one free-text objection, and one persona contributes many
reads (``baseline_repeats`` plus ``ablated_repeats`` per ablation). Ranking
clusters by raw read count lets a single chatty or repeatedly-triggered
persona dominate the ranking -- exactly the failure mode M5's per-persona
z-scoring exists to prevent one level down. ``persona_share`` is the fraction
of DISTINCT personas (out of every persona that raised any objection at all)
who have at least one read in a cluster, so a complaint that one persona
happens to repeat 40 times cannot outrank a complaint that 6 different
personas each raised once.

WHY THE SINGLE LABELING CALL, MARKED model-proposed
=====================================================
``label_objection_clusters`` is the ONLY place in this product where a model's
free-text output becomes user-facing interpretation rather than a measured
number (SPEC.md section 13). Every cluster's ``label`` is proposed, not
measured -- the honest, measured quantity is ``persona_share`` and the
exemplar quotes underneath it. ``ObjectionCluster.label_source`` enforces this
at the type level (``types.py`` raises unless "model" appears in it); this
module always sets a string that also names the exact reason when the cluster
count degenerated to one.
"""
from __future__ import annotations

from collections import defaultdict
from typing import Sequence

import numpy as np
import numpy.typing as npt

from thousand_readers.objections.cluster import choose_k, kmeans, kmeans_seed_for_k
from thousand_readers.types import EmbeddingBackend, LlmBackend, ObjectionCluster, Read, ReadKey

__all__ = ["cluster_objections"]

#: Below this many distinct objection texts there is not enough material to
#: separate into groups with any honesty; SPEC.md M6 sets the threshold at 6.
_MIN_UNIQUE_TEXTS_TO_CLUSTER: int = 6

#: Below this mean silhouette the best candidate k still found no real
#: separation; SPEC.md M6 sets the threshold at 0.05.
_MIN_SILHOUETTE_TO_SPLIT: float = 0.05

#: The one label_source string used for BOTH degenerate paths (too few unique
#: texts, and no separation found) -- SPEC.md M6 specifies this exact wording.
_FALLBACK_LABEL_SOURCE: str = (
    "model-proposed (single cluster: clustering criterion found no separation)"
)
_NORMAL_LABEL_SOURCE: str = "model-proposed"

#: Exemplars per cluster shown in the report.
_MAX_EXEMPLARS: int = 3


def _pick_exemplars(
    texts: Sequence[str],
    vectors: npt.NDArray[np.float64],
    labels: npt.NDArray[np.int64],
    cluster_id: int,
    max_exemplars: int = _MAX_EXEMPLARS,
) -> tuple[str, ...]:
    """Up to ``max_exemplars`` unique texts of this cluster nearest its centroid.

    Ties in distance break by the text's original (first-occurrence) position,
    which is what makes this deterministic given deterministic embeddings.
    """
    idxs = [i for i in range(len(texts)) if int(labels[i]) == cluster_id]
    if not idxs:
        return ()
    sub = vectors[idxs]
    centroid = sub.mean(axis=0)
    dists = np.linalg.norm(sub - centroid, axis=1)
    order = np.argsort(dists, kind="stable")
    chosen = [idxs[o] for o in order[:max_exemplars]]
    return tuple(texts[i] for i in chosen)


def cluster_objections(
    reads: Sequence[Read],
    embedder: EmbeddingBackend,
    backend: LlmBackend,
    seed: int,
    k_max: int = 8,
) -> tuple[ObjectionCluster, ...]:
    """Cluster the panel's free-text objections and rank clusters by persona share.

    1. Keep reads with non-empty objection text; deduplicate nothing for the
       share math (every read is needed to count distinct personas correctly),
       but embed the set of UNIQUE objection texts once.
    2. Degenerate/fallback path (honest, not clever): fewer than
       ``_MIN_UNIQUE_TEXTS_TO_CLUSTER`` unique texts, or the best silhouette
       found by ``choose_k`` is under ``_MIN_SILHOUETTE_TO_SPLIT`` -> ONE
       cluster containing everything.
    3. Otherwise k = ``choose_k(...)``, labels = ``kmeans(...)`` at that k.
    4. Rank clusters by ``persona_share`` descending (ties broken by member
       count, then a stable cluster key) -- share of DISTINCT personas with a
       read in the cluster, out of distinct personas with any objection at all.
    5. Exemplars: up to 3 unique texts nearest their cluster centroid.
    6. Labels: ONE ``backend.label_objection_clusters(...)`` call for every
       cluster in the run (the run's only auxiliary model call); every label
       is marked ``model-proposed`` in ``label_source``.
    7. ``cluster_id`` is the 0-indexed rank position; ``member_keys`` are the
       ``ReadKey``s of every (non-deduplicated) read in the cluster.
    """
    objection_reads = [r for r in reads if r.objection is not None and r.objection.strip()]
    if not objection_reads:
        raise ValueError("cluster_objections: no reads with non-empty objection text")

    unique_texts: list[str] = []
    text_to_uidx: dict[str, int] = {}
    for r in objection_reads:
        if r.objection not in text_to_uidx:
            text_to_uidx[r.objection] = len(unique_texts)
            unique_texts.append(r.objection)

    vectors = embedder.embed(unique_texts)
    if vectors.shape[0] != len(unique_texts):
        raise ValueError(
            f"embedder {embedder.name!r} returned {vectors.shape[0]} vectors for "
            f"{len(unique_texts)} unique objection texts"
        )

    use_fallback = len(unique_texts) < _MIN_UNIQUE_TEXTS_TO_CLUSTER
    if not use_fallback:
        best_k, k_scores = choose_k(vectors, seed, k_min=2, k_max=k_max)
        if k_scores[best_k] < _MIN_SILHOUETTE_TO_SPLIT:
            use_fallback = True

    if use_fallback:
        u_labels: npt.NDArray[np.int64] = np.zeros(len(unique_texts), dtype=np.int64)
        label_source = _FALLBACK_LABEL_SOURCE
    else:
        u_labels, _centers, _inertia = kmeans(vectors, best_k, seed=kmeans_seed_for_k(seed, best_k))
        label_source = _NORMAL_LABEL_SOURCE

    read_cluster: dict[ReadKey, int] = {
        r.key: int(u_labels[text_to_uidx[r.objection]]) for r in objection_reads
    }

    members_by_cluster: dict[int, list[Read]] = defaultdict(list)
    for r in objection_reads:
        members_by_cluster[read_cluster[r.key]].append(r)

    total_personas = {r.key.persona_id for r in objection_reads}
    n_total_personas = len(total_personas)

    raw: list[tuple[float, int, int, list[Read], set[str], tuple[str, ...]]] = []
    for cid, members in members_by_cluster.items():
        persona_ids = {r.key.persona_id for r in members}
        share = len(persona_ids) / n_total_personas
        exemplars = _pick_exemplars(unique_texts, vectors, u_labels, cid)
        raw.append((share, len(members), cid, members, persona_ids, exemplars))

    # Rank by persona_share desc; ties by member count desc, then cluster id
    # asc, so the ranking (and therefore the single labeling call's ordering)
    # is fully deterministic.
    raw.sort(key=lambda t: (-t[0], -t[1], t[2]))

    exemplar_groups = [t[5] for t in raw]
    labels_out = backend.label_objection_clusters(exemplar_groups, seed)
    if len(labels_out) != len(raw):
        raise ValueError(
            f"backend {backend.name!r} returned {len(labels_out)} labels for {len(raw)} clusters"
        )

    result: list[ObjectionCluster] = []
    for rank, (share, _count, _cid, members, persona_ids, exemplars) in enumerate(raw):
        result.append(
            ObjectionCluster(
                cluster_id=rank,
                label=labels_out[rank],
                label_source=label_source,
                member_keys=tuple(r.key for r in members),
                n_personas=len(persona_ids),
                persona_share=share,
                exemplars=exemplars,
            )
        )
    return tuple(result)
