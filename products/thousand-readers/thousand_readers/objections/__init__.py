"""M6: embed and cluster free-text objections; model-proposed labels marked as such. See SPEC.md section M6."""
from __future__ import annotations

from thousand_readers.objections.cluster import choose_k, kmeans, kmeans_seed_for_k, mean_silhouette
from thousand_readers.objections.pipeline import cluster_objections

__all__ = [
    "kmeans",
    "mean_silhouette",
    "choose_k",
    "kmeans_seed_for_k",
    "cluster_objections",
]
