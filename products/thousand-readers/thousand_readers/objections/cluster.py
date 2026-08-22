"""K-means clustering and silhouette-based k selection for objection mining.

WHY SILHOUETTE, NOT A HARDCODED K OR AN ELBOW
==============================================
The panel's free-text objections form an unknown number of complaint families
and there are no labels to cross-validate against. Inertia (within-cluster sum
of squares) falls monotonically as k grows -- it is minimized at k = n_points
-- so "pick the k that minimizes inertia" is not a criterion at all without an
arbitrary elbow judgment call, and an elbow heuristic is exactly the kind of
unprincipled knob this product refuses to add anywhere else in the pipeline
(see SPEC.md's insistence on FDR correction and cluster-bootstrap CIs instead
of easier, wronger shortcuts). Mean silhouette width trades cohesion (how
close a point is to its own cluster) against separation (how far it is from
the nearest other cluster) in one bounded score in [-1, 1], and it is NOT
monotonic in k: it can be, and is, maximized over a small candidate range.

KNOWN LIMITATION (stated, not hidden): silhouette with Euclidean distance
favors convex, roughly similar-sized clusters. Objection texts are short,
single-complaint sentences whose n-gram TF-IDF vectors cluster reasonably
close to isotropic groups per complaint family, so this is an acceptable fit
for this domain -- but it is a real assumption. The honest fallback in
``pipeline.cluster_objections`` (one cluster, plainly labeled, whenever the
best silhouette found is under 0.05 or there are too few distinct objections
to cluster at all) is what keeps that assumption from silently manufacturing
structure that is not there: a flat corpus reports itself as flat.
"""
from __future__ import annotations

from typing import Sequence

import numpy as np
import numpy.typing as npt

from thousand_readers.types import stable_seed

__all__ = ["kmeans", "mean_silhouette", "choose_k", "kmeans_seed_for_k"]


def kmeans_seed_for_k(seed: int, k: int) -> int:
    """Deterministic per-candidate-k seed used while scanning k in ``choose_k``.

    Additive helper -- not itself part of SPEC.md's NORMATIVE list, which only
    fixes ``kmeans``'s OWN internal per-restart seed
    (``stable_seed("kmeans", seed, restart)``, unaffected by k). ``choose_k``
    must run ``kmeans`` once per candidate k; feeding every candidate the same
    raw ``seed`` would still be spec-conformant (kmeans's formula does not take
    k into account), but ``pipeline.cluster_objections`` needs to reproduce
    EXACTLY the labeling ``choose_k`` scored for the winning k without
    re-deriving the mapping in a second place. This function is that single
    source of truth, documented once and imported wherever a candidate k needs
    a seed.
    """
    return stable_seed("choose-k", seed, k)


def _kmeans_plus_plus_init(
    X: npt.NDArray[np.float64], k: int, rng: np.random.Generator
) -> npt.NDArray[np.float64]:
    """k-means++ seeding: spread initial centers by squared-distance weighting."""
    n = X.shape[0]
    first = int(rng.integers(n))
    centers = [X[first]]
    closest_sq = np.sum((X - centers[0]) ** 2, axis=1)
    for _ in range(1, k):
        total = float(closest_sq.sum())
        probs = closest_sq / total if total > 0.0 else np.full(n, 1.0 / n)
        pick = int(rng.choice(n, p=probs))
        centers.append(X[pick])
        new_sq = np.sum((X - X[pick]) ** 2, axis=1)
        closest_sq = np.minimum(closest_sq, new_sq)
    return np.stack(centers)


def _lloyd(
    X: npt.NDArray[np.float64],
    centers: npt.NDArray[np.float64],
    max_iter: int,
    tol: float,
) -> tuple[npt.NDArray[np.int64], npt.NDArray[np.float64], float]:
    """Standard Lloyd iteration to convergence (or ``max_iter``), from ``centers``."""
    k = centers.shape[0]
    labels = np.zeros(X.shape[0], dtype=np.int64)
    for _ in range(max_iter):
        dists = np.sum((X[:, None, :] - centers[None, :, :]) ** 2, axis=2)
        labels = dists.argmin(axis=1)
        new_centers = centers.copy()
        for j in range(k):
            members = labels == j
            if np.any(members):
                new_centers[j] = X[members].mean(axis=0)
            # An empty cluster keeps its previous center rather than being
            # silently reinitialized -- reinit would make inertia comparisons
            # across restarts (and across candidate k in choose_k) inconsistent.
        shift = float(np.linalg.norm(new_centers - centers))
        centers = new_centers
        if shift < tol:
            break
    dists = np.sum((X[:, None, :] - centers[None, :, :]) ** 2, axis=2)
    labels = dists.argmin(axis=1)
    inertia = float(dists[np.arange(X.shape[0]), labels].sum())
    return labels, centers, inertia


def kmeans(
    X: npt.NDArray[np.float64],
    k: int,
    seed: int,
    n_init: int = 10,
    max_iter: int = 100,
    tol: float = 1e-6,
) -> tuple[npt.NDArray[np.int64], npt.NDArray[np.float64], float]:
    """k-means++ init, best of ``n_init`` restarts by inertia. Pure numpy.

    Each restart ``r`` draws its own rng from
    ``default_rng(stable_seed("kmeans", seed, r))`` (SPEC.md M6, NORMATIVE),
    independent of k -- k only changes how many centers that rng draws.
    """
    n = X.shape[0]
    if k < 1:
        raise ValueError(f"k must be >= 1, got {k}")
    if k > n:
        raise ValueError(f"k={k} exceeds n_samples={n}")
    if n_init < 1:
        raise ValueError(f"n_init must be >= 1, got {n_init}")

    best_labels: npt.NDArray[np.int64] | None = None
    best_centers: npt.NDArray[np.float64] | None = None
    best_inertia = float("inf")
    for restart in range(n_init):
        rng = np.random.default_rng(stable_seed("kmeans", seed, restart))
        init_centers = _kmeans_plus_plus_init(X, k, rng)
        labels, centers, inertia = _lloyd(X, init_centers, max_iter, tol)
        if inertia < best_inertia:
            best_labels, best_centers, best_inertia = labels, centers, inertia

    assert best_labels is not None and best_centers is not None  # n_init >= 1 guarantees a winner
    return best_labels, best_centers, best_inertia


def mean_silhouette(X: npt.NDArray[np.float64], labels: npt.NDArray[np.int64]) -> float:
    """Mean silhouette width, Euclidean. Singleton clusters contribute 0 (standard
    convention: a(i) is undefined for a cluster of size 1, so that point neither
    rewards nor punishes the score)."""
    n = X.shape[0]
    unique_labels = np.unique(labels)
    if unique_labels.size < 2:
        raise ValueError("mean_silhouette needs >= 2 distinct labels")

    diffs = X[:, None, :] - X[None, :, :]
    dist = np.sqrt(np.sum(diffs * diffs, axis=2))

    sil = np.zeros(n, dtype=np.float64)
    cluster_masks = {int(lab): (labels == lab) for lab in unique_labels}
    for i in range(n):
        own = int(labels[i])
        own_mask = cluster_masks[own]
        own_count = int(own_mask.sum())
        if own_count <= 1:
            sil[i] = 0.0
            continue
        a = float(dist[i, own_mask].sum() / (own_count - 1))
        b = float("inf")
        for lab, mask in cluster_masks.items():
            if lab == own:
                continue
            other_mean = float(dist[i, mask].mean())
            if other_mean < b:
                b = other_mean
        denom = max(a, b)
        sil[i] = 0.0 if denom == 0.0 else (b - a) / denom
    return float(sil.mean())


def choose_k(
    X: npt.NDArray[np.float64], seed: int, k_min: int = 2, k_max: int = 8
) -> tuple[int, dict[int, float]]:
    """Pick k in ``[k_min, min(k_max, n_distinct_rows - 1)]`` by max mean silhouette.

    See the module docstring for why silhouette (an internal criterion that
    trades cohesion against separation and is not monotone in k, so it can be
    maximized rather than elbow-guessed) is the criterion, and for the known
    limitation it inherits (favors convex, similar-sized clusters).
    """
    if k_min < 2:
        raise ValueError(f"k_min must be >= 2, got {k_min}")
    if k_max < k_min:
        raise ValueError(f"k_max ({k_max}) must be >= k_min ({k_min})")
    n = X.shape[0]
    if n < k_min + 1:
        raise ValueError(f"choose_k needs at least {k_min + 1} points, got {n}")

    n_distinct = int(np.unique(X, axis=0).shape[0])
    hi = min(k_max, n_distinct - 1)

    scores: dict[int, float] = {}
    for k in range(k_min, hi + 1):
        if k >= n:
            continue
        labels, _centers, _inertia = kmeans(X, k, seed=kmeans_seed_for_k(seed, k))
        if np.unique(labels).size < 2:
            continue
        scores[k] = mean_silhouette(X, labels)

    if not scores:
        raise ValueError(
            f"choose_k: no candidate k in [{k_min}, {hi}] produced >= 2 non-empty clusters "
            f"for {n} points ({n_distinct} distinct rows)"
        )
    best_k = max(scores, key=lambda k: (scores[k], -k))
    return best_k, scores
