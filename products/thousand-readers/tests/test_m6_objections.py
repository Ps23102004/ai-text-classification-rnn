"""Tests for M6 objection mining: clustering (cluster.py) and the mining
pipeline (pipeline.py). See SPEC.md section M6."""
from __future__ import annotations

from collections import Counter
from pathlib import Path

import numpy as np
import pytest

from thousand_readers.backends.embeddings import HashingEmbedder
from thousand_readers.backends.simulated import OBJECTION_TEMPLATES, SimulatedBackend
from thousand_readers.document import load_document
from thousand_readers.objections.cluster import choose_k, kmeans, kmeans_seed_for_k, mean_silhouette
from thousand_readers.objections.pipeline import cluster_objections
from thousand_readers.panel.grid import build_read_plan
from thousand_readers.personas import sample_personas
from thousand_readers.types import (
    DEFAULT_RUBRIC,
    GridConfig,
    GroundTruth,
    Read,
    ReadKey,
    TrueSentenceEffect,
)

FIXTURES = Path(__file__).parent / "fixtures"


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------


def _pairwise_agreement(true_labels: np.ndarray, pred_labels: np.ndarray) -> float:
    """Fraction of point pairs for which "same cluster" agrees between the two
    labelings (an unadjusted Rand-index-style pair-counting check, permutation
    invariant by construction since it never compares label VALUES directly)."""
    n = true_labels.shape[0]
    same_true = true_labels[:, None] == true_labels[None, :]
    same_pred = pred_labels[:, None] == pred_labels[None, :]
    iu = np.triu_indices(n, k=1)
    return float((same_true[iu] == same_pred[iu]).mean())


def _make_blobs(
    centers: list[tuple[float, ...]], n_per_blob: int, sd: float, seed: int
) -> tuple[np.ndarray, np.ndarray]:
    rng = np.random.default_rng(seed)
    dim = len(centers[0])
    xs = []
    labels = []
    for i, c in enumerate(centers):
        xs.append(rng.normal(loc=np.array(c), scale=sd, size=(n_per_blob, dim)))
        labels.extend([i] * n_per_blob)
    return np.concatenate(xs, axis=0), np.array(labels, dtype=np.int64)


def _make_read(
    persona_id: str, variant_id: str, repeat_index: int, objection: str, seed: int = 0
) -> Read:
    scores = {item.key: 4 for item in DEFAULT_RUBRIC.items}
    return Read(
        key=ReadKey(persona_id=persona_id, variant_id=variant_id, repeat_index=repeat_index),
        scores=scores,
        objection=objection,
        seed=seed,
        model="hand-built",
    )


class _CountingBackend:
    """Wraps a real LlmBackend, counting label_objection_clusters calls."""

    def __init__(self, inner: SimulatedBackend) -> None:
        self._inner = inner
        self.label_calls = 0

    @property
    def name(self) -> str:
        return self._inner.name

    def read(self, persona, variant, rubric, key, seed):  # type: ignore[no-untyped-def]
        return self._inner.read(persona, variant, rubric, key, seed)

    def label_objection_clusters(self, exemplar_groups, seed):  # type: ignore[no-untyped-def]
        self.label_calls += 1
        return self._inner.label_objection_clusters(exemplar_groups, seed)


def _dummy_ground_truth() -> GroundTruth:
    """Minimal valid GroundTruth; only used to construct a SimulatedBackend
    whose label_objection_clusters reverse-maps canonical template phrasings
    back to their tags -- that map is built from types.OBJECTION_TAGS
    regardless of which document this ground truth nominally describes."""
    return GroundTruth(
        document_id="dummy",
        text_sha256="0" * 64,
        scale_note="unused by these tests",
        sentences=(TrueSentenceEffect(index=0, text="Filler.", effect=0.0, tag=None, note=""),),
    )


# ---------------------------------------------------------------------------
# 1. kmeans recovers separated blobs
# ---------------------------------------------------------------------------


def test_kmeans_recovers_separated_blobs() -> None:
    centers = [
        (0.0,) * 8,
        (10.0,) * 8,
        (-10.0, 10.0, -10.0, 10.0, -10.0, 10.0, -10.0, 10.0),
    ]
    X, true_labels = _make_blobs(centers, n_per_blob=20, sd=0.3, seed=17)

    best_k, scores = choose_k(X, seed=42, k_min=2, k_max=8)
    assert best_k == 3
    assert set(scores.keys()) == set(range(2, 9))

    labels, _centers, _inertia = kmeans(X, best_k, seed=kmeans_seed_for_k(42, best_k))
    agreement = _pairwise_agreement(true_labels, labels)
    assert agreement >= 0.95

    # deterministic in seed
    best_k2, scores2 = choose_k(X, seed=42, k_min=2, k_max=8)
    assert best_k2 == best_k
    assert scores2 == scores
    labels2, _c2, _i2 = kmeans(X, best_k, seed=kmeans_seed_for_k(42, best_k))
    assert np.array_equal(labels, labels2)

    # a different seed may restart differently but must still recover the blobs
    best_k3, _s3 = choose_k(X, seed=999, k_min=2, k_max=8)
    assert best_k3 == 3


# ---------------------------------------------------------------------------
# 2. silhouette sanity
# ---------------------------------------------------------------------------


def test_silhouette_sanity() -> None:
    X_sep, labels_sep = _make_blobs([(0.0,) * 5, (25.0,) * 5], n_per_blob=30, sd=1.0, seed=3)
    assert mean_silhouette(X_sep, labels_sep) > 0.7

    rng = np.random.default_rng(5)
    X_one = rng.normal(loc=0.0, scale=1.0, size=(60, 5))
    labels_one = np.array([0] * 30 + [1] * 30, dtype=np.int64)  # arbitrary split, no real structure
    assert mean_silhouette(X_one, labels_one) < 0.2

    with pytest.raises(ValueError):
        mean_silhouette(X_sep, np.zeros(X_sep.shape[0], dtype=np.int64))


# ---------------------------------------------------------------------------
# 3. end-to-end: clusters align with planted tags
# ---------------------------------------------------------------------------


def test_end_to_end_clusters_align_with_tags() -> None:
    document = load_document(FIXTURES / "cover_letter.txt", document_id="cover_letter")
    ground_truth = GroundTruth.from_json_file(FIXTURES / "cover_letter.effects.json")
    assert ground_truth.text_sha256 == document.text_sha256

    personas = sample_personas(8, panel_seed=101)
    grid = GridConfig(n_personas=8, ablated_repeats=1, baseline_repeats=2, max_sentences=18, panel_seed=101)
    entries, dropped = build_read_plan(document, personas, grid)
    assert not dropped

    backend = SimulatedBackend(ground_truth)
    reads = [backend.read(e.persona, e.variant, DEFAULT_RUBRIC, e.key, e.seed) for e in entries]

    embedder = HashingEmbedder()
    clusters = cluster_objections(reads, embedder, backend, seed=101, k_max=8)
    assert len(clusters) >= 2  # real separation must have been found, not the fallback

    tag_by_key = {r.key: backend.tag_of_objection(r.objection) for r in reads}

    majority_tags: dict[int, str | None] = {}
    for cluster in clusters:
        tags = [tag_by_key[k] for k in cluster.member_keys]
        counts = Counter(tags)
        majority_tag, majority_count = counts.most_common(1)[0]
        purity = majority_count / len(tags)
        majority_tags[cluster.cluster_id] = majority_tag
        assert purity >= 0.6, f"cluster {cluster.cluster_id} purity {purity:.2f} < 0.6 (tags={counts})"

    for planted_tag in ("salary_demand", "desperation", "arrogance"):
        assert planted_tag in majority_tags.values(), (
            f"no cluster's majority tag is {planted_tag!r}; got {majority_tags}"
        )


# ---------------------------------------------------------------------------
# 4. persona share and ranking
# ---------------------------------------------------------------------------


def test_persona_share_and_ranking() -> None:
    salary_texts = OBJECTION_TEMPLATES["salary_demand"]
    jargon_texts = OBJECTION_TEMPLATES["jargon"]

    reads = [
        _make_read("p0", "ablate_004", 0, salary_texts[0]),
        _make_read("p1", "ablate_004", 0, salary_texts[1]),
        _make_read("p2", "ablate_004", 0, salary_texts[2]),
        _make_read("p3", "ablate_010", 0, jargon_texts[0]),
        _make_read("p3", "ablate_011", 0, jargon_texts[1]),
        _make_read("p3", "ablate_012", 0, jargon_texts[2]),
    ]

    embedder = HashingEmbedder()
    backend = SimulatedBackend(_dummy_ground_truth())
    clusters = cluster_objections(reads, embedder, backend, seed=7, k_max=8)

    assert len(clusters) == 2
    assert clusters[0].cluster_id == 0
    assert clusters[0].persona_share == pytest.approx(0.75)
    assert clusters[0].n_personas == 3
    assert {r for k in clusters[0].member_keys for r in [k.persona_id]} == {"p0", "p1", "p2"}
    assert clusters[0].label == "salary_demand"

    assert clusters[1].persona_share == pytest.approx(0.25)
    assert clusters[1].n_personas == 1
    assert clusters[1].label == "jargon"

    # ranking is strictly by persona_share descending
    shares = [c.persona_share for c in clusters]
    assert shares == sorted(shares, reverse=True)


# ---------------------------------------------------------------------------
# 5. single labeling call, and marking
# ---------------------------------------------------------------------------


def test_single_label_call_and_marking() -> None:
    salary_texts = OBJECTION_TEMPLATES["salary_demand"]
    jargon_texts = OBJECTION_TEMPLATES["jargon"]
    arrogance_texts = OBJECTION_TEMPLATES["arrogance"]

    reads = [
        _make_read("p0", "ablate_000", 0, salary_texts[0]),
        _make_read("p1", "ablate_001", 0, salary_texts[1]),
        _make_read("p2", "ablate_002", 0, jargon_texts[0]),
        _make_read("p3", "ablate_003", 0, jargon_texts[1]),
        _make_read("p4", "ablate_004", 0, arrogance_texts[0]),
        _make_read("p5", "ablate_005", 0, arrogance_texts[1]),
    ]
    inner = SimulatedBackend(_dummy_ground_truth())
    counting = _CountingBackend(inner)
    clusters = cluster_objections(reads, HashingEmbedder(), counting, seed=3, k_max=8)

    assert counting.label_calls == 1
    assert len(clusters) >= 2
    for cluster in clusters:
        assert "model" in cluster.label_source.lower()

    # fallback path: every read has the identical objection text -> one cluster
    identical_reads = [
        _make_read(f"p{i}", "ablate_000", 0, "Nothing in particular stood out as something to object to.")
        for i in range(4)
    ]
    counting2 = _CountingBackend(SimulatedBackend(_dummy_ground_truth()))
    fallback_clusters = cluster_objections(identical_reads, HashingEmbedder(), counting2, seed=9, k_max=8)

    assert counting2.label_calls == 1
    assert len(fallback_clusters) == 1
    assert fallback_clusters[0].persona_share == pytest.approx(1.0)
    assert "single cluster" in fallback_clusters[0].label_source
    assert "model" in fallback_clusters[0].label_source.lower()


def test_cluster_objections_requires_some_objection_text() -> None:
    reads = [_make_read("p0", "baseline", 0, "   ")]
    with pytest.raises(ValueError):
        cluster_objections(reads, HashingEmbedder(), SimulatedBackend(_dummy_ground_truth()), seed=1)
