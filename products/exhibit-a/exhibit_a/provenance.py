"""Rule 1, made structural: the model selects, the code copies.

Everything the model produces -- a relevance score, a rationale, a proposed
incident label -- is metadata about evidence. None of it is evidence. The
one place that distinction can be violated is the construction of an
:class:`~exhibit_a.types.ExhibitEntry`, because that is the object whose
``body`` a reader will treat as a quotation of what somebody actually
wrote.

``ExhibitEntry`` itself cannot defend that boundary: it is a plain
dataclass with no access to the store, so it cannot tell a verbatim body
from a paraphrase. This module supplies the missing half.
:func:`verbatim_exhibit_entry` is the sanctioned constructor. It fetches the
event from the store, re-verifies its content hash, and builds the entry
from the STORE's bytes. A caller may pass a ``body`` -- and if that body is
not byte-identical to the stored one, construction fails. There is no
argument that can put text into an exhibit; there is only an argument that
can be checked against the store and rejected.

That rejection is deliberately absolute. A single corrected typo, a
normalized quotation mark, a trimmed trailing space is a spoliation
problem: opposing counsel asks whether the AI touched the evidence, and
"only whitespace" is not an answer anybody wants to give under oath.

The other direction is covered too. :func:`scan_for_model_text` searches a
rendered artifact -- PDF bytes, a JSON sidecar, plain text -- for any
rationale a model actually wrote during this run, so a renderer can prove
that none of them leaked rather than assuming it.
"""
from __future__ import annotations

import hashlib
from collections.abc import Iterable, Sequence
from typing import Protocol

from exhibit_a.types import Event, ExhibitEntry, RelevanceJudgment


class VerbatimViolation(Exception):
    """Text that was about to be presented as evidence is not the evidence.

    Raised when a proposed exhibit body differs from the stored event body,
    when a stored event fails its own content hash, or when a rendered
    artifact contains model-authored text.
    """


class EventSource(Protocol):
    """The slice of :class:`~exhibit_a.store.EventStore` this module needs.

    Narrow on purpose: this module must not grow the ability to write.
    """

    def get_event(self, event_id: str) -> Event | None: ...


def body_sha256(body: str) -> str:
    """sha256 of a body's UTF-8 bytes.

    Distinct from ``Event.content_hash``, which also covers the thread,
    sender and timestamp. This one answers the narrower question a
    verification pass asks about a rendered quotation: are these the same
    characters?
    """
    return hashlib.sha256(body.encode("utf-8")).hexdigest()


def _describe_difference(stored: str, offered: str) -> str:
    """A precise, bounded description of the first divergence."""
    limit = min(len(stored), len(offered))
    index = limit
    for i in range(limit):
        if stored[i] != offered[i]:
            index = i
            break
    if index == limit and len(stored) != len(offered):
        longer = "offered" if len(offered) > len(stored) else "stored"
        return (
            f"identical for {limit} character(s), then the {longer} text "
            f"continues ({len(stored)} stored vs {len(offered)} offered)"
        )
    stored_char = stored[index] if index < len(stored) else "(end of text)"
    offered_char = offered[index] if index < len(offered) else "(end of text)"
    return (
        f"first difference at character {index}: stored {stored_char!r} "
        f"versus offered {offered_char!r}"
    )


def fetch_verified_event(store: EventSource, event_id: str) -> Event:
    """Load an event and prove it is still what it was when ingested."""
    event = store.get_event(event_id)
    if event is None:
        raise VerbatimViolation(
            f"event {event_id!r} is not in the store; an exhibit entry cannot "
            "quote a message the store cannot produce"
        )
    if not event.verify_content_hash():
        raise VerbatimViolation(
            f"event {event_id!r} fails its own content hash: the stored row "
            f"no longer matches {event.content_hash}. Treat this as "
            "tampering, not as a bug to work around"
        )
    return event


def assert_verbatim(store: EventSource, event_id: str, text: str) -> Event:
    """Return the event iff ``text`` is byte-identical to its stored body."""
    event = fetch_verified_event(store, event_id)
    if text != event.body:
        raise VerbatimViolation(
            f"text offered for event {event_id!r} is not the stored message "
            f"body: {_describe_difference(event.body, text)}. Exhibit bodies "
            "are copied from the store; nothing may rewrite them"
        )
    return event


def verbatim_exhibit_entry(
    store: EventSource,
    *,
    number: int,
    incident_ordinal: int,
    event_id: str,
    body: str | None = None,
) -> ExhibitEntry:
    """The only sanctioned way to build an :class:`ExhibitEntry`.

    The body always comes from the store. ``body`` is an optional assertion,
    not an input: pass what you believe the text is and construction fails
    unless it matches byte for byte. Callers that have no reason to assert
    anything pass nothing and get the stored bytes.
    """
    if body is None:
        event = fetch_verified_event(store, event_id)
    else:
        event = assert_verbatim(store, event_id, body)
    return ExhibitEntry(
        number=number,
        incident_ordinal=incident_ordinal,
        event_id=event.id,
        content_hash=event.content_hash,
        source_kind=event.source_kind,
        source_file=event.source_file,
        source_row_ref=event.source_row_ref,
        thread_id=event.thread_id,
        sender=event.sender,
        sender_is_user=event.sender_is_user,
        timestamp=event.timestamp,
        # The store's bytes, not the caller's object.
        body=event.body,
        attachment_names=tuple(a.filename for a in event.attachments),
    )


def _haystack_text(haystack: str | bytes) -> str:
    if isinstance(haystack, bytes):
        # latin-1 never fails and preserves byte identity, which is what a
        # scan over compressed PDF bytes needs.
        return haystack.decode("latin-1", errors="replace")
    return haystack


def model_texts(
    judgments: Iterable[RelevanceJudgment],
    *,
    extra: Sequence[str] = (),
) -> tuple[str, ...]:
    """Every non-empty string a model authored during this run."""
    seen: dict[str, None] = {}
    for judgment in judgments:
        if judgment.model_rationale:
            seen.setdefault(judgment.model_rationale, None)
    for text in extra:
        if text:
            seen.setdefault(text, None)
    return tuple(seen)


def scan_for_model_text(
    haystack: str | bytes,
    judgments: Iterable[RelevanceJudgment],
    *,
    extra: Sequence[str] = (),
) -> tuple[str, ...]:
    """Model-authored strings found inside a rendered artifact.

    An empty result is the only acceptable outcome for anything a reader
    will see as evidence. ``extra`` accepts other model output that is not
    carried on a judgment, such as proposed incident labels, when a caller
    wants to assert those did not leak into an entry body either.
    """
    text = _haystack_text(haystack)
    return tuple(
        candidate
        for candidate in model_texts(judgments, extra=extra)
        if candidate in text
    )


def assert_no_model_text(
    haystack: str | bytes,
    judgments: Iterable[RelevanceJudgment],
    *,
    extra: Sequence[str] = (),
    where: str = "output",
) -> None:
    """Raise :class:`VerbatimViolation` if model text reached ``haystack``."""
    found = scan_for_model_text(haystack, judgments, extra=extra)
    if found:
        raise VerbatimViolation(
            f"{len(found)} model-authored string(s) reached {where}; the "
            f"first is {found[0][:120]!r}"
        )


def entry_is_verbatim(store: EventSource, entry: ExhibitEntry) -> bool:
    """True iff an already-built entry still matches the store exactly."""
    event = store.get_event(entry.event_id)
    if event is None or not event.verify_content_hash():
        return False
    return (
        entry.body == event.body
        and entry.content_hash == event.content_hash
        and entry.timestamp == event.timestamp
        and entry.sender == event.sender
        and entry.thread_id == event.thread_id
        and entry.source_kind == event.source_kind
    )


def to_body_hashes(entries: Iterable[ExhibitEntry]) -> dict[str, str]:
    """``{event_id: sha256(body)}`` for a manifest sidecar."""
    return {entry.event_id: body_sha256(entry.body) for entry in entries}


__all__: list[str] = [
    "EventSource",
    "VerbatimViolation",
    "assert_no_model_text",
    "assert_verbatim",
    "body_sha256",
    "entry_is_verbatim",
    "fetch_verified_event",
    "model_texts",
    "scan_for_model_text",
    "to_body_hashes",
    "verbatim_exhibit_entry",
]
