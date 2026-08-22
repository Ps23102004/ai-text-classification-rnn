"""M6 -- incident clustering: turning a flat list of selected events into
the handful of occasions a lawyer actually asked for.

A relevance pass gives back a flat, chronologically scattered list of
messages. Forty-three lines is not what a lawyer asked for when they said
"send me every text about the late pickups" -- they want the nine times it
happened, each with its own little transcript. This module does exactly
that step and nothing else: it groups events by time, it does not touch
their text, and the one thing it lets a model contribute (a short proposed
heading per group) is always rendered next to
:data:`~exhibit_a.types.MODEL_PROPOSED_MARKER` so nobody mistakes a guess
for a fact.
"""
from __future__ import annotations

import dataclasses
from collections.abc import Sequence
from typing import Any

from exhibit_a.judge.judge import (
    LABEL_SCHEMA,
    LABEL_SYSTEM_PROMPT,
    MAX_LABEL_CHARS,
    build_label_prompt,
)
from exhibit_a.store import EventStore
from exhibit_a.types import (
    Event,
    Incident,
    Issue,
    LlmBackend,
    MODEL_PROPOSED_MARKER,
)

#: Why 72 hours. Disputes tend to move in day-scale bursts: a report, a
#: reply, a follow-up two mornings later. Those exchanges belong to one
#: occasion even though the messages span a weekend. Distinct occasions --
#: a second late pickup, a second maintenance no-show -- are, in the
#: corpus this ships with and in the general shape of these disputes,
#: typically a week or more apart. 72h is chosen to sit between those two
#: scales: long enough to keep a burst-with-a-weekend-pause together, short
#: enough to still split occasions that are four or more days apart. It is
#: a default, not a discovered truth about anyone's dispute -- the CLI
#: exposes ``--gap-hours`` so a user can widen or narrow it after looking
#: at what the default produced.
DEFAULT_GAP_HOURS: float = 72.0


def _sort_key(event: Event) -> tuple[Any, str]:
    return (event.timestamp, event.id)


def segment_incidents(
    events: Sequence[Event], *, gap_hours: float = DEFAULT_GAP_HOURS
) -> list[Incident]:
    """Cluster ``events`` into incidents by a time-gap rule.

    Events are sorted chronologically across every source first -- an
    incident interleaves WhatsApp, email and SMS, so source is irrelevant
    to the grouping, only the clock is. A new incident starts whenever the
    gap to the previous event (by wall-clock instant, not by source) is
    strictly greater than ``gap_hours``. Within an incident, members keep
    chronological order; ``start``/``end`` are the min/max member
    timestamps; ``participants`` are the sorted unique non-empty senders
    (system lines with ``sender == ""`` never appear as a participant, but
    their events remain members and count toward ``start``/``end``).

    Raises ``ValueError`` if ``events`` is empty -- there is nothing to
    cluster, and returning an empty list silently would hide that from a
    caller who forgot to filter first.
    """
    if not events:
        raise ValueError(
            "segment_incidents requires at least one event; nothing was "
            "selected to cluster"
        )
    if gap_hours <= 0:
        raise ValueError(f"gap_hours must be > 0, got {gap_hours!r}")

    ordered = sorted(events, key=_sort_key)

    groups: list[list[Event]] = [[ordered[0]]]
    for prev, cur in zip(ordered, ordered[1:]):
        delta_hours = (cur.timestamp - prev.timestamp).total_seconds() / 3600.0
        if delta_hours > gap_hours:
            groups.append([cur])
        else:
            groups[-1].append(cur)

    incidents: list[Incident] = []
    for ordinal, members in enumerate(groups, start=1):
        participants = sorted({m.sender for m in members if m.sender})
        incidents.append(
            Incident(
                id=f"inc_{ordinal}",
                ordinal=ordinal,
                start=min(m.timestamp for m in members),
                end=max(m.timestamp for m in members),
                event_ids=tuple(m.id for m in members),
                participants=tuple(participants),
                model_proposed_label="",
            )
        )
    return incidents


def format_incident_heading(incident: Incident) -> str:
    """Render the one-line heading for an incident.

    With no proposed label this is just ``"Incident N"``. With one, the
    label is shown but always tagged with
    :data:`~exhibit_a.types.MODEL_PROPOSED_MARKER`: a heading is the most
    prominent thing a reader sees above a block of quoted messages, and it
    is the single easiest place for a model's guess to get mistaken for a
    fact about the evidence underneath it.
    """
    if incident.model_proposed_label:
        return (
            f"Incident {incident.ordinal} - {incident.model_proposed_label} "
            f"{MODEL_PROPOSED_MARKER}"
        )
    return f"Incident {incident.ordinal}"


def _extract_label(reply: object) -> str | None:
    """Pull a usable label out of a backend reply, or None to skip it.

    Strict, and silent about it: an oversized or malformed reply does not
    raise (a naming step failing the whole run would be a strange way to
    fail), it just means this incident keeps ``model_proposed_label=""``,
    same as if the backend had never been asked. There is no fallback
    string that "sounds like" a label -- that would itself be exactly the
    kind of made-up text this product exists to prevent.
    """
    if not isinstance(reply, dict):
        return None
    label = reply.get("label")
    if not isinstance(label, str):
        return None
    label = label.strip()
    if not label or len(label) > MAX_LABEL_CHARS:
        return None
    return label


def propose_incident_labels(
    backend: LlmBackend,
    issue: Issue,
    incidents: Sequence[Incident],
    store: EventStore,
) -> list[Incident]:
    """Ask ``backend`` for a short proposed heading per incident.

    One call per incident, built from that incident's own member events
    (re-fetched from ``store`` -- this function reads evidence to write a
    prompt, same as the judge does, but nothing it reads ever comes back
    out as evidence). On any backend failure -- an exception, a reply with
    no usable ``label`` key, a label over
    :data:`~exhibit_a.judge.judge.MAX_LABEL_CHARS` characters -- the
    incident is returned with ``model_proposed_label=""`` unchanged. That
    is a skip, not a made-up fallback: an empty label renders as no label
    at all (see :func:`format_incident_heading`), never as invented text
    standing in for a summary.

    Returns NEW :class:`~exhibit_a.types.Incident` objects; the inputs are
    frozen and are not mutated.
    """
    out: list[Incident] = []
    for incident in incidents:
        members = store.get_events(list(incident.event_ids))
        label = ""
        if members:
            prompt = build_label_prompt(issue, incident, members)
            try:
                reply = backend.generate_json(
                    system=LABEL_SYSTEM_PROMPT,
                    prompt=prompt,
                    schema=LABEL_SCHEMA,
                )
            except Exception:  # noqa: BLE001 - any backend failure is a skip
                reply = None
            extracted = _extract_label(reply) if reply is not None else None
            if extracted is not None:
                label = extracted
        out.append(dataclasses.replace(incident, model_proposed_label=label))
    return out


__all__ = [
    "DEFAULT_GAP_HOURS",
    "format_incident_heading",
    "propose_incident_labels",
    "segment_incidents",
]
