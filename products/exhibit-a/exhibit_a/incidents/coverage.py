"""M6 -- the coverage report: what the archive can and cannot speak to.

Rule 2 is "never claim completeness", and a threshold or a recall number
alone cannot carry that promise -- both are silent about the messages that
were never exported in the first place. This module is the part of the
product whose entire job is to say, in plain sentences, where the ingested
data has holes and what the tool has no way of knowing regardless of how
well retrieval or judging performed.

Two things this report does, and one it deliberately never does:

* it lists, per ingested source file, the date range that source actually
  covers, so a reader can see at a glance which app's export is thin;
* it scans every event ever ingested (regardless of relevance) for gaps in
  wall-clock time above a threshold, because a 127-day silence across every
  source is itself evidence-shaped information -- it might mean nothing
  happened, or it might mean messages were deleted, and the tool cannot
  tell those apart;
* it never says, and its ``unknowns`` explicitly forbid implying, that the
  absence of a gap above the threshold means the record is complete. A
  disabled scan (``min_gap_days`` set high) still carries the same base
  unknown statements it always does.
"""
from __future__ import annotations

from datetime import datetime

from exhibit_a.store import EventStore
from exhibit_a.types import (
    COVERAGE_BASE_UNKNOWNS,
    CoverageGap,
    CoverageReport,
    SourceCoverage,
    ensure_aware,
)


def _format_span(sc: SourceCoverage) -> str:
    first = sc.first_event.date().isoformat()
    last = sc.last_event.date().isoformat()
    return (
        f"Source {sc.source_file} ({sc.source_kind.value}) covers "
        f"{first} to {last} ({sc.event_count} event(s) ingested from it)."
    )


def _format_gap(gap: CoverageGap) -> str:
    start = gap.start.date().isoformat()
    end = gap.end.date().isoformat()
    days = round(gap.days)
    return (
        f"No source contains any message between {start} and {end} "
        f"({days} days). The tool cannot know whether messages existed."
    )


def build_coverage(
    store: EventStore,
    *,
    min_gap_days: float = 14.0,
    generated_at: datetime,
) -> CoverageReport:
    """Build the coverage report for everything currently in ``store``.

    ``generated_at`` is a required parameter, not ``datetime.now()``,
    specifically so callers (and tests) get a deterministic report for a
    fixed store: coverage is a fact about ingested data, and the moment it
    was computed should not silently change the output.

    The gap scan looks at every event in the store, independent of
    relevance or selection -- coverage is a property of what was ingested,
    not of what happened to be judged relevant this run.
    """
    if min_gap_days <= 0:
        raise ValueError(f"min_gap_days must be > 0, got {min_gap_days!r}")
    ensure_aware(generated_at, what="generated_at")

    sources = tuple(
        sorted(store.sources(), key=lambda sc: sc.source_file)
    )

    all_events = list(store.all_events())  # (timestamp, id) order already
    gaps: list[CoverageGap] = []
    for prev, cur in zip(all_events, all_events[1:]):
        delta_days = (cur.timestamp - prev.timestamp).total_seconds() / 86400.0
        if delta_days > min_gap_days:
            gaps.append(CoverageGap(start=prev.timestamp, end=cur.timestamp))

    unknowns: list[str] = list(COVERAGE_BASE_UNKNOWNS)
    for gap in gaps:
        unknowns.append(_format_gap(gap))
    for sc in sources:
        unknowns.append(_format_span(sc))

    return CoverageReport(
        generated_at=generated_at,
        sources=sources,
        gaps=tuple(gaps),
        min_gap_days=float(min_gap_days),
        total_events=store.count(),
        unknowns=tuple(unknowns),
    )


__all__ = ["build_coverage"]
