"""Issue -> candidates -> thread windows.

This is the funnel that makes the rest of the product affordable: 34,000
messages down to a few hundred candidates that a per-message relevance pass
can actually afford to read. Everything here is deterministic code. No model
is called in this module, and no text produced here is ever evidence -- the
query text is assembled from what the user typed plus verbatim bodies of
events the user themselves tagged, and it is used only to rank.

The thread window is the design decision the whole product leans on. Retrieval
scores a message on its own words, so an eight-word message never scores well:
"again?" shares nothing with "black mold in the bathroom at Unit 4B". But
"again?" sent forty seconds after a photo of the ceiling, and ninety minutes
before "I thought this was resolved", is exactly the message a judge needs to
see. So a candidate is never handed onward alone: it travels with its
neighbours from the same thread, and the relevance pass judges it in context.
"""
from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime, timedelta
from typing import Final

from exhibit_a.retrieve.fuse import DEFAULT_RRF_K, renumber, rrf_fuse
from exhibit_a.retrieve.index import VectorIndex
from exhibit_a.store import EventStore
from exhibit_a.types import Candidate, Event, Issue, ThreadWindow

__all__ = [
    "issue_query_text",
    "retrieve_candidates",
    "expand_windows",
    "DEFAULT_CANDIDATE_LIMIT",
    "DEFAULT_WINDOW_BEFORE",
    "DEFAULT_WINDOW_AFTER",
]

#: Default number of fused candidates handed to the relevance pass.
DEFAULT_CANDIDATE_LIMIT: Final[int] = 300

#: Default thread-window size. Three either side is enough to resolve almost
#: every pronoun and one-word reply in the corpus while keeping the amount of
#: text a per-message judge reads bounded and predictable.
DEFAULT_WINDOW_BEFORE: Final[int] = 3
DEFAULT_WINDOW_AFTER: Final[int] = 3


#: Maximum ids per ``get_events`` call. SQLite binds one host parameter per id
#: and the ceiling is build-dependent (as low as 999 on older builds), while a
#: date-bounded query on a large archive can fuse tens of thousands of
#: candidates. Chunking keeps this module correct on any SQLite.
_ID_BATCH: Final[int] = 500


def _get_events(store: EventStore, event_ids: Sequence[str]) -> dict[str, Event]:
    """Fetch events by id in batches, returned as an id -> event map."""
    found: dict[str, Event] = {}
    for start in range(0, len(event_ids), _ID_BATCH):
        batch = list(event_ids[start:start + _ID_BATCH])
        for event in store.get_events(batch):
            found[event.id] = event
    return found


def issue_query_text(issue: Issue, store: EventStore) -> str:
    """The text both rankers search with: the issue description plus the
    verbatim bodies of any events the user tagged as examples.

    Seed bodies are copied from the store, not paraphrased, and they never
    leave this process: they are query material for local BM25 and a local
    vectorizer. An unknown seed id is an error rather than a silent skip --
    a user who tagged an example and then got results computed without it
    would be misled about what was searched.
    """
    parts: list[str] = [issue.description.strip()]
    if issue.seed_event_ids:
        found = _get_events(store, issue.seed_event_ids)
        missing = [eid for eid in issue.seed_event_ids if eid not in found]
        if missing:
            raise ValueError(
                "seed event ids not present in the store: "
                + ", ".join(repr(m) for m in missing)
            )
        for eid in issue.seed_event_ids:
            body = found[eid].body.strip()
            if body:
                parts.append(body)
    return "\n".join(p for p in parts if p)


def _within_bounds(ts: datetime, issue: Issue) -> bool:
    if issue.date_start is not None and ts < issue.date_start:
        return False
    if issue.date_end is not None and ts > issue.date_end:
        return False
    return True


def retrieve_candidates(
    store: EventStore,
    index: VectorIndex,
    issue: Issue,
    *,
    limit: int = DEFAULT_CANDIDATE_LIMIT,
    k: int = DEFAULT_RRF_K,
    per_ranker_limit: int | None = None,
) -> list[Candidate]:
    """Hybrid retrieval: BM25 and vector search, fused by reciprocal rank.

    The query text comes from :func:`issue_query_text`. It is passed to the
    store's FTS5 search as plain text; the store turns every word into a
    quoted literal, so a description containing quotation marks, ``OR``,
    ``NOT``, ``NEAR`` or an unbalanced quote searches for those words instead
    of raising an FTS5 syntax error. Users type sentences, not query syntax.

    Ranker depth: by default each ranker returns ``limit`` rows, which is what
    the fused list is truncated to. When the issue carries date bounds, the
    question being asked is different -- "the best ``limit`` candidates inside
    this window" -- so both rankers are run to full depth and the date filter
    is applied before truncation. Otherwise a narrow window would return a
    handful of candidates simply because most of the top ``limit`` fell
    outside it. Ranks are renumbered 1..n after filtering so callers always
    see a contiguous ranking.

    Returns at most ``limit`` candidates, best first.
    """
    if limit < 0:
        raise ValueError(f"limit must be >= 0, got {limit}")
    if limit == 0:
        return []

    query_text = issue_query_text(issue, store)
    bounded = issue.date_start is not None or issue.date_end is not None
    if per_ranker_limit is None:
        depth = max(limit, store.count()) if bounded else limit
    else:
        depth = per_ranker_limit
    if depth < 0:
        raise ValueError(f"per_ranker_limit must be >= 0, got {depth}")

    bm25_ranking = store.search_bm25(query_text, limit=depth)
    vector_ranking = index.search(query_text, limit=depth)
    fused = rrf_fuse([bm25_ranking, vector_ranking], k=k, limit=None)

    if bounded:
        # Walk the fused ranking best-first and keep in-window candidates
        # until `limit` is filled. Fetching every fused id up front would
        # hydrate most of the archive to read one timestamp per row; because
        # the ranking is already sorted, stopping early is not an
        # approximation -- nothing further down could outrank what was kept.
        kept: list[Candidate] = []
        for start in range(0, len(fused), _ID_BATCH):
            batch = fused[start:start + _ID_BATCH]
            events = _get_events(store, [c.event_id for c in batch])
            for candidate in batch:
                event = events.get(candidate.event_id)
                if event is not None and _within_bounds(event.timestamp, issue):
                    kept.append(candidate)
            if len(kept) >= limit:
                break
        fused = kept

    return renumber(fused[:limit])


def _trim_to_gap(
    neighbours: Sequence[Event], focus: Event, max_gap: timedelta, *, reverse: bool
) -> tuple[Event, ...]:
    """Keep neighbours within ``max_gap`` of the focus, walking outward.

    Walking outward and stopping at the first message too far away keeps the
    window contiguous: it is a slice of the conversation around the focus, not
    a filtered selection with holes in it. A hole would be worse than a short
    window, because a reader cannot see that something was removed.
    """
    walk = reversed(neighbours) if reverse else iter(neighbours)
    kept: list[Event] = []
    for ev in walk:
        if abs(ev.timestamp - focus.timestamp) > max_gap:
            break
        kept.append(ev)
    if reverse:
        kept.reverse()
    return tuple(kept)


def expand_windows(
    store: EventStore,
    candidates: Sequence[Candidate],
    *,
    before: int = DEFAULT_WINDOW_BEFORE,
    after: int = DEFAULT_WINDOW_AFTER,
    max_gap_hours: float | None = None,
) -> list[ThreadWindow]:
    """One :class:`ThreadWindow` per candidate, in the candidates' order.

    Neighbours come from the candidate's own thread only, in chronological
    order, and are read verbatim from the store.

    ``before`` and ``after`` set the window size. ``max_gap_hours`` is an
    optional additional bound: neighbours further than that from the focus are
    dropped, outermost first, so the window never spans a silence the reader
    would misread as continuous conversation. It defaults to ``None`` -- no
    time bound -- because in a sparse thread the previous message may be weeks
    old and still be the context that makes the focus intelligible (the
    corpus message "still nothing" answers a complaint sent the day before,
    while its other neighbours are two weeks out). Set it when threads are
    chatty enough that a distant neighbour is noise rather than context.
    """
    if before < 0 or after < 0:
        raise ValueError(
            f"window sizes must be >= 0, got before={before}, after={after}"
        )
    if max_gap_hours is not None and max_gap_hours < 0:
        raise ValueError(f"max_gap_hours must be >= 0, got {max_gap_hours}")
    max_gap = None if max_gap_hours is None else timedelta(hours=max_gap_hours)

    if not candidates:
        return []

    # Resolve every focus event first, so a stale index is reported once, in
    # full, instead of failing on whichever candidate happens to come first.
    event_ids = [c.event_id for c in candidates]
    focus_events = _get_events(store, event_ids)
    missing = [eid for eid in event_ids if eid not in focus_events]
    if missing:
        raise ValueError(
            "candidates are not in the store, so the vector index is out of "
            "sync with it and should be rebuilt: "
            + ", ".join(sorted(set(missing))[:5])
            + (" ..." if len(set(missing)) > 5 else "")
        )

    # One load per thread, not one per candidate. Candidates cluster heavily
    # into a few threads -- that is what makes them candidates -- and
    # EventStore.thread_window reloads the whole thread on every call, so a
    # busy thread would otherwise be re-read hundreds of times.
    # ``thread_events`` is the same primitive thread_window itself uses, so
    # the ordering is M2's; test_expand_windows_matches_store_thread_window
    # asserts the two produce identical windows.
    threads: dict[str, list[Event]] = {}
    positions: dict[str, dict[str, int]] = {}
    for thread_id in sorted({ev.thread_id for ev in focus_events.values()}):
        ordered = store.thread_events(thread_id)
        threads[thread_id] = ordered
        positions[thread_id] = {ev.id: i for i, ev in enumerate(ordered)}

    by_event: dict[str, ThreadWindow] = {}
    for event_id, focus in focus_events.items():
        ordered = threads[focus.thread_id]
        i = positions[focus.thread_id][event_id]
        before_events = tuple(ordered[max(0, i - before):i])
        after_events = tuple(ordered[i + 1:i + 1 + after])
        if max_gap is not None:
            before_events = _trim_to_gap(
                before_events, focus, max_gap, reverse=True
            )
            after_events = _trim_to_gap(
                after_events, focus, max_gap, reverse=False
            )
        by_event[event_id] = ThreadWindow(
            focus=ordered[i], before=before_events, after=after_events
        )
    return [by_event[c.event_id] for c in candidates]
