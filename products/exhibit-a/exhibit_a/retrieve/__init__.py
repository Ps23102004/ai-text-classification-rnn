"""Retrieval (M3): hybrid BM25 + vector search, fusion, and thread windows.

The funnel from a whole archive to a few hundred candidates a relevance pass
can afford to read. Deterministic code only -- no model is called here.
"""
from exhibit_a.retrieve.embed import (
    OFFLINE_BACKEND_CAVEAT,
    HashingNgramEmbedder,
    SentenceTransformerEmbedder,
    get_embedding_backend,
)
from exhibit_a.retrieve.fuse import DEFAULT_RRF_K, renumber, rrf_fuse
from exhibit_a.retrieve.index import INDEX_FORMAT_VERSION, VectorIndex, build_index
from exhibit_a.retrieve.pipeline import (
    DEFAULT_CANDIDATE_LIMIT,
    DEFAULT_WINDOW_AFTER,
    DEFAULT_WINDOW_BEFORE,
    expand_windows,
    issue_query_text,
    retrieve_candidates,
)

__all__ = [
    "DEFAULT_CANDIDATE_LIMIT",
    "DEFAULT_RRF_K",
    "DEFAULT_WINDOW_AFTER",
    "DEFAULT_WINDOW_BEFORE",
    "INDEX_FORMAT_VERSION",
    "HashingNgramEmbedder",
    "OFFLINE_BACKEND_CAVEAT",
    "SentenceTransformerEmbedder",
    "VectorIndex",
    "build_index",
    "expand_windows",
    "get_embedding_backend",
    "issue_query_text",
    "renumber",
    "retrieve_candidates",
    "rrf_fuse",
]
