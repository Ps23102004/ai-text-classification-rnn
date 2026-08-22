"""Assembly of the exhibit document -- the code path that enforces rule 1.

Everything upstream of this module is selection: retrieval narrows, the
model scores, a threshold cuts, a gap rule clusters. None of that touches
the words anybody actually wrote. This module is where the words get put
on the page, and it is therefore the only place in the product where the
distinction between "selected" and "written" can be lost.

So :func:`assemble_exhibit` does not accept text. It accepts *identifiers*
-- incidents holding event ids -- and it goes back to the store for every
character it quotes. There is no argument to this function that can put a
string into an evidence block. A caller who has an ``Event`` object in
hand with a helpfully cleaned-up body cannot use it; the id is read out of
the incident, the row is re-fetched, the row's own content hash is
re-verified against its fields, and the store's bytes are what get copied.

That re-verification is not ceremony. Between ingestion and rendering the
SQLite file sits on a disk that other processes can write to. If a row has
drifted -- a sync tool, a disk error, a person with a hex editor -- the
correct behaviour is to refuse to render, not to render a document that
quotes a message nobody sent. Hence :class:`ExhibitIntegrityError` and no
recovery path around it.

The second thing built here is the honest arithmetic that has to sit on
the cover page next to the threshold. A recall number measured on forty
hand-labeled messages implies an estimate of how many relevant messages
the threshold did *not* select, and that estimate belongs in front of the
reader rather than in a footnote nobody computes. See
:func:`estimate_missed_messages`.
"""
from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime

from exhibit_a.provenance import VerbatimViolation, verbatim_exhibit_entry
from exhibit_a.store import EventStore
from exhibit_a.types import (
    NON_COMPLETENESS_STATEMENT,
    TOOL_NAME,
    TOOL_VERSION,
    CalibrationResult,
    CoverageReport,
    Exhibit,
    ExhibitEntry,
    ExhibitManifest,
    Incident,
    Issue,
    ensure_aware,
)


class ExhibitIntegrityError(VerbatimViolation):
    """A stored row could not be proved to be what the exhibit will quote.

    Subclasses :class:`~exhibit_a.provenance.VerbatimViolation` because it
    is the same failure at a different altitude: something that was about
    to be presented as evidence is not the evidence. Callers that already
    handle ``VerbatimViolation`` catch this too, and callers that want to
    distinguish "the exhibit build refused" from "one entry refused" can.

    There is deliberately no way to continue past one of these. An exhibit
    with a repaired entry, or with the bad entry quietly dropped, is worse
    than no exhibit: it looks complete and is not.
    """


# ---------------------------------------------------------------------------
# What the threshold left behind
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class MissedEstimate:
    """How many relevant messages the threshold plausibly did not select.

    ``point`` is the central estimate, ``low``/``high`` bracket it using the
    recall confidence interval (high recall implies few misses, so the
    interval inverts). All three are ``None`` when the arithmetic is not
    available -- no calibration, or a measured recall of zero, in which case
    the honest answer is "unknown", not a number.

    ``estimated_selected_relevant`` is the number of *selected* entries that
    are estimated to actually be relevant (selected x precision). It is
    reported alongside the miss estimate because the two are two halves of
    the same measurement and quoting either alone flatters the tool.
    """

    selected: int
    estimated_selected_relevant: float | None
    point: float | None
    low: float | None
    high: float | None
    basis: str

    @property
    def available(self) -> bool:
        return self.point is not None


def estimate_missed_messages(manifest: ExhibitManifest) -> MissedEstimate:
    """Estimate the relevant messages that fell below the threshold.

    The arithmetic, stated so a reader can check it:

    * ``TP ~= selected x precision`` -- of the entries in this exhibit,
      roughly this many are actually relevant.
    * ``relevant_total ~= TP / recall`` -- recall is the fraction of all
      relevant messages that got selected, so dividing recovers the whole.
    * ``missed ~= relevant_total - TP = TP x (1 - recall) / recall``.

    The interval comes from the recall confidence interval only. Precision
    uncertainty is *not* propagated, which makes the range narrower than the
    truth; the ``basis`` string says so, because a range that looks tighter
    than it is would be exactly the sort of quiet overclaim rule 2 exists to
    prevent. The whole estimate rests on the labeled sample being
    representative of the judged population -- a sample of forty cannot
    support more than one significant figure, and the wording downstream
    ("about N") reflects that.

    Everything is derived from the manifest alone so that the PDF, the text
    export and any verifier compute the same number from the same record.
    """
    selected = manifest.events_selected
    recall = manifest.recall_at_threshold
    precision = manifest.precision_at_threshold
    if recall is None or precision is None:
        return MissedEstimate(
            selected=selected,
            estimated_selected_relevant=None,
            point=None,
            low=None,
            high=None,
            basis=(
                "No calibration sample was labeled, so the number of relevant "
                "messages below the threshold has not been estimated and is "
                "not known."
            ),
        )

    true_positives = selected * precision

    def _missed(r: float) -> float | None:
        if r <= 0.0:
            return None
        return true_positives * (1.0 - r) / r

    point = _missed(recall)
    ci = manifest.recall_ci
    # A higher recall bound implies fewer misses, so the interval inverts.
    low = _missed(ci.high) if ci is not None else None
    high = _missed(ci.low) if ci is not None else None

    if point is None:
        basis = (
            "Measured recall on the labeled sample is zero, so the number of "
            "relevant messages below the threshold cannot be estimated from "
            "this sample. Label more messages before relying on this exhibit."
        )
    else:
        basis = (
            f"Estimated from the labeled calibration sample only "
            f"(n={manifest.calibration_sample_size}), as "
            f"selected x precision x (1 - recall) / recall. The range uses "
            f"the recall confidence interval; uncertainty in precision is "
            f"not included in it, so the true range is wider."
        )

    return MissedEstimate(
        selected=selected,
        estimated_selected_relevant=true_positives,
        point=point,
        low=low,
        high=high,
        basis=basis,
    )


def describe_missed_estimate(estimate: MissedEstimate) -> str:
    """One plain sentence for the cover page and the text export."""
    if estimate.point is None:
        return "not estimated"
    point = int(math.floor(estimate.point + 0.5))
    if estimate.low is None or estimate.high is None:
        return f"about {point}"
    low = int(math.floor(estimate.low))
    high = int(math.ceil(estimate.high))
    return f"about {point} (plausible range {low} to {high})"


# ---------------------------------------------------------------------------
# Assembly
# ---------------------------------------------------------------------------


def _ordered_incidents(incidents: Sequence[Incident]) -> tuple[Incident, ...]:
    """Incidents by ordinal, with contiguity checked here rather than deep
    inside ``Exhibit.__post_init__`` where the message would be less useful."""
    ordered = tuple(sorted(incidents, key=lambda inc: (inc.ordinal, inc.id)))
    for position, incident in enumerate(ordered, start=1):
        if incident.ordinal != position:
            raise ValueError(
                "incident ordinals must be 1..m contiguous before assembly; "
                f"got ordinal {incident.ordinal} at position {position} "
                f"(incident {incident.id!r}). Segment the events with "
                "incidents.segment_incidents rather than building Incident "
                "objects by hand."
            )
    return ordered


def assemble_exhibit(
    store: EventStore,
    issue: Issue,
    incidents: Sequence[Incident],
    *,
    threshold: float,
    judge_backend: str,
    embedding_backend: str,
    calibration: CalibrationResult | None,
    coverage: CoverageReport,
    title: str,
    generated_at: datetime,
    candidates_considered: int | None = None,
    events_judged: int | None = None,
) -> Exhibit:
    """Build the exhibit by copying every quoted character out of ``store``.

    ``incidents`` supplies grouping and ordering; it does not supply text.
    Each member event id is re-fetched, its content hash re-verified against
    its own stored fields, and the entry built from the store's bytes by
    :func:`~exhibit_a.provenance.verbatim_exhibit_entry`. Entries are
    numbered 1..n across the whole document in incident-ordinal order, and
    chronologically within each incident.

    ``candidates_considered`` and ``events_judged`` are the pipeline counts
    the caller measured. They are optional because this function cannot
    observe them, and when they are omitted both fall back to the number of
    selected entries -- a floor, since every selected event was necessarily
    retrieved and judged. Understating the funnel is the safe direction:
    it never makes the selection look more thorough than it was.

    Raises:
        ExhibitIntegrityError: an event id in an incident is missing from
            the store, or a stored row fails its own content hash.
        ValueError: the incidents are not ordinal-contiguous, an event
            appears in more than one incident, or ``coverage`` describes a
            different store than the one being quoted.
    """
    ensure_aware(generated_at, what="generated_at")
    if not (0.0 <= threshold <= 1.0) or math.isnan(threshold):
        raise ValueError(f"threshold must be in [0, 1], got {threshold!r}")
    if candidates_considered is not None and candidates_considered < 0:
        raise ValueError("candidates_considered must be >= 0")
    if events_judged is not None and events_judged < 0:
        raise ValueError("events_judged must be >= 0")

    total_in_store = store.count()
    if coverage.total_events != total_in_store:
        raise ValueError(
            f"coverage report describes {coverage.total_events} event(s) but "
            f"the store holds {total_in_store}. Rebuild the coverage report "
            "against this store: an exhibit must not cite a coverage report "
            "for a different archive."
        )

    ordered = _ordered_incidents(incidents)

    seen: dict[str, int] = {}
    entries: list[ExhibitEntry] = []
    number = 0
    for incident in ordered:
        events = store.get_events(list(incident.event_ids))
        found = {event.id for event in events}
        missing = [eid for eid in incident.event_ids if eid not in found]
        if missing:
            raise ExhibitIntegrityError(
                f"incident {incident.id!r} (ordinal {incident.ordinal}) names "
                f"{len(missing)} event(s) the store cannot produce, starting "
                f"with {missing[0]!r}. An exhibit cannot quote a message that "
                "is not in the store."
            )
        for event in sorted(events, key=lambda ev: (ev.timestamp, ev.id)):
            if event.id in seen:
                raise ValueError(
                    f"event {event.id!r} appears in incident ordinal "
                    f"{seen[event.id]} and again in {incident.ordinal}; an "
                    "event belongs to exactly one incident or the exhibit "
                    "would quote it twice under two different headings"
                )
            seen[event.id] = incident.ordinal
            number += 1
            try:
                entries.append(
                    verbatim_exhibit_entry(
                        store,
                        number=number,
                        incident_ordinal=incident.ordinal,
                        event_id=event.id,
                    )
                )
            except VerbatimViolation as exc:
                raise ExhibitIntegrityError(
                    f"entry {number} (event {event.id!r}, incident ordinal "
                    f"{incident.ordinal}) cannot be rendered verbatim: {exc}"
                ) from exc

    events_selected = len(entries)
    manifest = ExhibitManifest(
        tool_name=TOOL_NAME,
        tool_version=TOOL_VERSION,
        generated_at=generated_at,
        issue_description=issue.description,
        threshold=float(threshold),
        judge_backend=judge_backend,
        embedding_backend=embedding_backend,
        total_events_in_store=total_in_store,
        candidates_considered=(
            events_selected if candidates_considered is None
            else candidates_considered
        ),
        events_judged=(
            events_selected if events_judged is None else events_judged
        ),
        events_selected=events_selected,
        calibration_sample_size=(
            None if calibration is None else calibration.sample_size
        ),
        recall_at_threshold=(
            None if calibration is None else calibration.recall_at_chosen
        ),
        recall_ci=(None if calibration is None else calibration.recall_ci),
        precision_at_threshold=(
            None if calibration is None else calibration.precision_at_chosen
        ),
        precision_ci=(
            None if calibration is None else calibration.precision_ci
        ),
        coverage_gap_count=len(coverage.gaps),
        non_completeness_statement=NON_COMPLETENESS_STATEMENT,
    )

    return Exhibit(
        title=title,
        manifest=manifest,
        incidents=ordered,
        entries=tuple(entries),
    )


__all__ = [
    "ExhibitIntegrityError",
    "MissedEstimate",
    "assemble_exhibit",
    "describe_missed_estimate",
    "estimate_missed_messages",
]
