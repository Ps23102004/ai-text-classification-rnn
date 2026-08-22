"""Reciprocal rank fusion of the BM25 and vector rankings.

Two rankers that fail differently are combined by rank, not by score. BM25
scores and cosine similarities are not on a common scale and never will be --
BM25 is unbounded and collection-dependent, cosine is bounded in [-1, 1] --
so any weighted-sum scheme needs a normalization step whose constants are
tuned on data nobody has. Reciprocal rank fusion sidesteps that entirely: it
reads only the position of an event in each list.
"""
from __future__ import annotations

from collections.abc import Sequence
from typing import Final

from exhibit_a.types import Candidate

__all__ = ["rrf_fuse", "DEFAULT_RRF_K"]

#: The reciprocal-rank-fusion damping constant.
#:
#: score(d) = sum over rankings i that contain d of 1 / (k + rank_i(d))
#:
#: Why 60, specifically:
#:
#: * It is the constant from Cormack, Clarke and Buettcher (SIGIR 2009), the
#:   paper that introduced RRF, where it was found to work across TREC
#:   collections without per-collection tuning. Using the published default
#:   rather than a number fitted to this product's own test corpus is
#:   deliberate: a retrieval constant tuned until the bundled fixture looked
#:   good would be a constant that says nothing about a real user's archive.
#:
#: * Mechanically, k sets how much a top-of-list position is worth relative
#:   to agreement between the two rankers. With k = 60, rank 1 (1/61) beats
#:   rank 2 (1/62) by 1.6 percent, while being ranked by BOTH rankers roughly
#:   doubles the score. So corroboration dominates single-ranker confidence.
#:   That is the behaviour this product wants: the offline embedding backend
#:   is a weak lexical stand-in and BM25 is exact-token-only, and each has
#:   confident failure modes the other does not share.
#:
#: * The extremes are both wrong here. k = 0 makes the score 1/rank, where
#:   rank 1 (1.0) is worth more than rank 2 in both lists (0.5 + 0.5 = 1.0
#:   only ties it) -- one ranker's top hit would dominate the fusion, which
#:   is exactly the single-ranker overconfidence we are trying to average
#:   away. Very large k (say 10,000) flattens 1/(k + rank) toward 1/k for
#:   every rank, degrading the fusion into "how many lists contain this at
#:   all", discarding the ranking information we paid for.
#:
#: Callers may override k; the default is what the pipeline uses, and the
#: value is recorded in the exhibit manifest through the pipeline parameters.
DEFAULT_RRF_K: Final[int] = 60


def rrf_fuse(
    rankings: Sequence[Sequence[tuple[str, float]]],
    *,
    k: int = DEFAULT_RRF_K,
    limit: int | None = None,
) -> list[Candidate]:
    """Fuse ranked ``(event_id, score)`` lists into ranked candidates.

    ``rankings[0]`` is the BM25 ranking and ``rankings[1]`` the vector
    ranking; their raw scores are carried onto each :class:`Candidate` for
    display and audit, and are ``None`` for a ranker that did not surface the
    event at all (which is a different fact from a score of 0.0). Any further
    rankings contribute to the fused score but have no dedicated score field.

    Each input list must already be in its own best-first order; position in
    the list is the rank, and only position is used for fusion. Duplicate ids
    within a single ranking are ignored after their first occurrence, so a
    caller that concatenates two overlapping result pages cannot accidentally
    give one event double credit.

    Ties in fused score are broken by ascending event id, so the output is a
    total order that is identical on every machine and every run.
    """
    if k < 0:
        raise ValueError(f"rrf k must be >= 0, got {k}")
    if limit is not None and limit < 0:
        raise ValueError(f"limit must be >= 0 or None, got {limit}")

    fused: dict[str, float] = {}
    per_ranker_scores: list[dict[str, float]] = []
    for ranking in rankings:
        seen: dict[str, float] = {}
        for position, (event_id, raw_score) in enumerate(ranking, start=1):
            if not event_id:
                raise ValueError("rrf_fuse received an empty event id")
            if event_id in seen:
                continue
            seen[event_id] = float(raw_score)
            fused[event_id] = fused.get(event_id, 0.0) + 1.0 / (k + position)
        per_ranker_scores.append(seen)

    bm25_scores = per_ranker_scores[0] if len(per_ranker_scores) > 0 else {}
    vector_scores = per_ranker_scores[1] if len(per_ranker_scores) > 1 else {}

    ordered = sorted(fused.items(), key=lambda kv: (-kv[1], kv[0]))
    if limit is not None:
        ordered = ordered[:limit]
    return [
        Candidate(
            event_id=event_id,
            bm25_score=bm25_scores.get(event_id),
            vector_score=vector_scores.get(event_id),
            fused_score=score,
            rank=position,
        )
        for position, (event_id, score) in enumerate(ordered, start=1)
    ]


def renumber(candidates: Sequence[Candidate]) -> list[Candidate]:
    """Return ``candidates`` with ``rank`` renumbered 1..n in current order.

    Used after a filtering step so that ranks stay contiguous; the relative
    order and all scores are preserved exactly.
    """
    return [
        Candidate(
            event_id=c.event_id,
            bm25_score=c.bm25_score,
            vector_score=c.vector_score,
            fused_score=c.fused_score,
            rank=position,
        )
        for position, c in enumerate(candidates, start=1)
    ]
