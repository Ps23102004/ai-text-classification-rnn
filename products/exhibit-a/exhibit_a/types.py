"""Core contract types for Exhibit A.

Every module in this product codes against the types in this file. Two rules
govern everything here and downstream:

1. THE MODEL SELECTS. THE CODE COPIES.
   ``Event.body`` is the verbatim text as parsed from the source export. No
   model output is ever written into an ``Event`` or an ``ExhibitEntry`` body.
   The model contributes only ``RelevanceJudgment.score``,
   ``RelevanceJudgment.model_rationale`` (never rendered inside an evidence
   block) and ``Incident.model_proposed_label`` (always rendered with an
   explicit "model-proposed" marker). Exhibit bodies are copied byte-for-byte
   from the event store by deterministic code, and every entry carries a
   content hash that a verification pass re-derives from the store.

2. NEVER CLAIM COMPLETENESS.
   ``NON_COMPLETENESS_STATEMENT`` must appear verbatim in every exhibit
   manifest; ``Exhibit`` refuses to construct without it. ``CoverageReport``
   carries explicit "unknowns" statements.

Design notes:
- All dataclasses are ``frozen=True, slots=True``: events and judgments are
  immutable facts. Collections are stored as tuples.
- All timestamps must be timezone-aware; naive datetimes raise ``ValueError``
  at construction time (illegal states are unrepresentable).
- ``content_hash`` is a sha256 over length-prefixed canonical fields, so no
  field-separator injection is possible. The canonical fields are
  (source_kind, thread_id, sender, timestamp-as-UTC, body). ``source_file``
  and ``source_row_ref`` are deliberately excluded so that re-ingesting the
  same export from a different path deduplicates, and attachments are
  excluded because attachment placeholders already appear verbatim in the
  body text of the formats we parse.
"""
from __future__ import annotations

import dataclasses
import hashlib
import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, fields
from datetime import datetime, timezone
from enum import Enum
from typing import Any, Protocol, runtime_checkable

import numpy as np

TOOL_NAME = "Exhibit A"
TOOL_VERSION = "0.1.0"

#: Must appear verbatim in every exhibit manifest. Exhibit construction
#: enforces this. Do not soften or shorten it.
NON_COMPLETENESS_STATEMENT = (
    "This exhibit contains the messages selected by the process described in "
    "this manifest, at the stated relevance threshold, from the data actually "
    "ingested into the local store. It is NOT a statement that these are all "
    "of the relevant messages that exist, and it is NOT a statement that the "
    "ingested data is complete. Measured recall applies only to the labeled "
    "calibration sample. Consult the coverage report for date ranges in which "
    "the ingested sources contain no data at all."
)

#: Baseline statements included in every CoverageReport.unknowns. Modules may
#: append computed statements (for example, per-gap sentences) but must not
#: remove these.
COVERAGE_BASE_UNKNOWNS: tuple[str, ...] = (
    "This report describes only files that were ingested. Messages that were "
    "never exported, were deleted before export, or live in un-ingested apps "
    "or devices are invisible to this tool.",
    "A date range with data present is not evidence that every message from "
    "that range was exported or retained.",
    "Timestamps are as recorded by the exporting application; clock skew and "
    "time zone errors in the source device cannot be detected here.",
)

#: Marker string that must accompany any model-proposed label wherever it is
#: rendered for a human.
MODEL_PROPOSED_MARKER = "[model-proposed]"


class SourceKind(str, Enum):
    """Kinds of evidence sources.

    SMS_XML and INSTAGRAM_JSON are reserved enum members for planned
    connectors; this build ships parsers for the other five.
    """

    IMESSAGE = "imessage"
    WHATSAPP = "whatsapp"
    EMAIL_MBOX = "email_mbox"
    SMS_XML = "sms_xml"
    INSTAGRAM_JSON = "instagram_json"
    PHOTO_EXIF = "photo_exif"
    GENERIC_CSV = "generic_csv"


class DecidedBy(str, Enum):
    """Who decided a relevance outcome."""

    MODEL = "model"
    HUMAN_LABEL = "human_label"
    THRESHOLD = "threshold"


# ---------------------------------------------------------------------------
# Timestamp and hashing canonicalization
# ---------------------------------------------------------------------------


def ensure_aware(ts: datetime, *, what: str = "timestamp") -> datetime:
    """Return ``ts`` unchanged if timezone-aware, else raise ``ValueError``."""
    if ts.tzinfo is None or ts.tzinfo.utcoffset(ts) is None:
        raise ValueError(f"{what} must be timezone-aware, got naive {ts!r}")
    return ts


def canonical_timestamp(ts: datetime) -> str:
    """Canonical string form of a timestamp for hashing: UTC, microseconds.

    Example: ``2024-04-08T13:12:03.000000+00:00``.
    """
    ensure_aware(ts)
    return ts.astimezone(timezone.utc).isoformat(timespec="microseconds")


def compute_content_hash(
    source_kind: SourceKind,
    thread_id: str,
    sender: str,
    timestamp: datetime,
    body: str,
) -> str:
    """sha256 hex digest over the canonical evidence-bearing fields.

    Fields are length-prefixed (``<len>:<bytes>``) before hashing so that no
    combination of field contents can collide by boundary injection.
    """
    h = hashlib.sha256()
    for part in (
        source_kind.value,
        thread_id,
        sender,
        canonical_timestamp(timestamp),
        body,
    ):
        raw = part.encode("utf-8")
        h.update(str(len(raw)).encode("ascii"))
        h.update(b":")
        h.update(raw)
    return h.hexdigest()


def event_id_from_hash(content_hash: str) -> str:
    """Stable event id derived from the content hash."""
    return "ev_" + content_hash[:16]


# ---------------------------------------------------------------------------
# Events
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Attachment:
    """A file referenced by an event. The file itself may or may not exist
    on disk; ``source_ref`` records where the reference came from."""

    filename: str
    media_type: str = "application/octet-stream"
    source_ref: str = ""
    size_bytes: int | None = None

    def __post_init__(self) -> None:
        if not self.filename:
            raise ValueError("Attachment.filename must be non-empty")
        if self.size_bytes is not None and self.size_bytes < 0:
            raise ValueError("Attachment.size_bytes must be >= 0")


@dataclass(frozen=True, slots=True)
class Event:
    """The normalized unit of evidence. Immutable; ``body`` is VERBATIM.

    Construct with :meth:`Event.create`, which computes ``content_hash`` and
    ``id``. Direct construction is allowed (the store reconstructs rows) but
    structural validation still runs, and :meth:`verify_content_hash` should
    be used to check integrity of reconstructed events.
    """

    id: str
    source_kind: SourceKind
    source_file: str
    source_row_ref: str
    thread_id: str
    sender: str
    sender_is_user: bool
    timestamp: datetime
    body: str
    content_hash: str
    attachments: tuple[Attachment, ...] = ()

    def __post_init__(self) -> None:
        if not self.id:
            raise ValueError("Event.id must be non-empty")
        if not isinstance(self.source_kind, SourceKind):
            raise ValueError("Event.source_kind must be a SourceKind")
        if not self.thread_id:
            raise ValueError("Event.thread_id must be non-empty")
        if not self.content_hash:
            raise ValueError("Event.content_hash must be non-empty")
        ensure_aware(self.timestamp, what="Event.timestamp")
        if not isinstance(self.attachments, tuple):
            object.__setattr__(self, "attachments", tuple(self.attachments))
        if not isinstance(self.body, str):
            raise ValueError("Event.body must be str")

    @classmethod
    def create(
        cls,
        *,
        source_kind: SourceKind,
        source_file: str,
        source_row_ref: str,
        thread_id: str,
        sender: str,
        sender_is_user: bool,
        timestamp: datetime,
        body: str,
        attachments: Sequence[Attachment] = (),
    ) -> "Event":
        """Create an event, computing ``content_hash`` and ``id``."""
        content_hash = compute_content_hash(
            source_kind, thread_id, sender, timestamp, body
        )
        return cls(
            id=event_id_from_hash(content_hash),
            source_kind=source_kind,
            source_file=source_file,
            source_row_ref=source_row_ref,
            thread_id=thread_id,
            sender=sender,
            sender_is_user=sender_is_user,
            timestamp=timestamp,
            body=body,
            content_hash=content_hash,
            attachments=tuple(attachments),
        )

    def recompute_content_hash(self) -> str:
        """Recompute the hash from this event's current field values."""
        return compute_content_hash(
            self.source_kind, self.thread_id, self.sender, self.timestamp, self.body
        )

    def verify_content_hash(self) -> bool:
        """True iff the stored hash matches a recomputation from the fields."""
        return self.recompute_content_hash() == self.content_hash


@dataclass(frozen=True, slots=True)
class Thread:
    """A conversation container. ``id`` follows the per-source conventions
    documented in SPEC.md (for example ``whatsapp:landlord-dale``)."""

    id: str
    source_kind: SourceKind
    display_name: str
    participants: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if not self.id:
            raise ValueError("Thread.id must be non-empty")
        if not isinstance(self.participants, tuple):
            object.__setattr__(self, "participants", tuple(self.participants))


# ---------------------------------------------------------------------------
# Issues and retrieval
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Issue:
    """The user's plain-words description of what the dispute is about."""

    description: str
    name: str = "issue"
    seed_event_ids: tuple[str, ...] = ()
    date_start: datetime | None = None
    date_end: datetime | None = None

    def __post_init__(self) -> None:
        if not self.description.strip():
            raise ValueError("Issue.description must be non-empty")
        if not isinstance(self.seed_event_ids, tuple):
            object.__setattr__(self, "seed_event_ids", tuple(self.seed_event_ids))
        if self.date_start is not None:
            ensure_aware(self.date_start, what="Issue.date_start")
        if self.date_end is not None:
            ensure_aware(self.date_end, what="Issue.date_end")
        if (
            self.date_start is not None
            and self.date_end is not None
            and self.date_start > self.date_end
        ):
            raise ValueError("Issue.date_start must be <= Issue.date_end")


@dataclass(frozen=True, slots=True)
class Candidate:
    """One retrieval hit. Scores from rankers that did not surface this event
    are ``None`` (distinct from a real 0.0)."""

    event_id: str
    bm25_score: float | None
    vector_score: float | None
    fused_score: float
    rank: int

    def __post_init__(self) -> None:
        if not self.event_id:
            raise ValueError("Candidate.event_id must be non-empty")
        if self.rank < 1:
            raise ValueError("Candidate.rank is 1-based and must be >= 1")


@dataclass(frozen=True, slots=True)
class ThreadWindow:
    """A candidate event together with its neighbouring messages in the same
    thread. Short messages like "again?" are only judgeable in this context.
    ``before`` and ``after`` are chronologically ordered and must share the
    focus event's thread."""

    focus: Event
    before: tuple[Event, ...] = ()
    after: tuple[Event, ...] = ()

    def __post_init__(self) -> None:
        if not isinstance(self.before, tuple):
            object.__setattr__(self, "before", tuple(self.before))
        if not isinstance(self.after, tuple):
            object.__setattr__(self, "after", tuple(self.after))
        for ev in (*self.before, *self.after):
            if ev.thread_id != self.focus.thread_id:
                raise ValueError(
                    "ThreadWindow neighbours must share the focus thread_id"
                )

    def events_in_order(self) -> tuple[Event, ...]:
        """All window events, chronological, focus included."""
        return (*self.before, self.focus, *self.after)


# ---------------------------------------------------------------------------
# Judging and calibration
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class RelevanceJudgment:
    """A relevance decision for one event.

    ``model_rationale`` exists for audit and for the labeling UI only. It is
    structurally excluded from exhibits: ``ExhibitEntry`` has no field that
    could carry it, and exhibit bodies are hash-verified against the store.
    """

    event_id: str
    score: float
    model_rationale: str
    decided_by: DecidedBy
    backend_name: str = ""

    def __post_init__(self) -> None:
        if not self.event_id:
            raise ValueError("RelevanceJudgment.event_id must be non-empty")
        if not (0.0 <= self.score <= 1.0) or math.isnan(self.score):
            raise ValueError(
                f"RelevanceJudgment.score must be in [0, 1], got {self.score!r}"
            )
        if not isinstance(self.decided_by, DecidedBy):
            raise ValueError("RelevanceJudgment.decided_by must be a DecidedBy")


@dataclass(frozen=True, slots=True)
class JudgeFailure:
    """A candidate the judge could not score (backend error, bad JSON after
    retries). Failures are surfaced for human review; they are never silently
    treated as irrelevant."""

    event_id: str
    error: str


@dataclass(frozen=True, slots=True)
class Label:
    """A human ground-truth relevance label used for calibration."""

    event_id: str
    relevant: bool
    note: str = ""
    labeled_at: datetime | None = None

    def __post_init__(self) -> None:
        if not self.event_id:
            raise ValueError("Label.event_id must be non-empty")
        if self.labeled_at is not None:
            ensure_aware(self.labeled_at, what="Label.labeled_at")


@dataclass(frozen=True, slots=True)
class ConfidenceInterval:
    """A closed interval on a proportion, both ends in [0, 1]."""

    low: float
    high: float

    def __post_init__(self) -> None:
        if not (0.0 <= self.low <= self.high <= 1.0):
            raise ValueError(
                f"ConfidenceInterval requires 0 <= low <= high <= 1, "
                f"got ({self.low!r}, {self.high!r})"
            )


@dataclass(frozen=True, slots=True)
class CalibrationResult:
    """A threshold sweep over human labels, plus the chosen operating point.

    All four arrays are parallel and non-empty. ``policy`` is a human-readable
    sentence describing how ``chosen_threshold`` was selected; the default
    policy favours high recall and must say so.
    """

    thresholds: tuple[float, ...]
    precision: tuple[float, ...]
    recall: tuple[float, ...]
    f1: tuple[float, ...]
    chosen_threshold: float
    sample_size: int
    positives_in_sample: int
    precision_at_chosen: float
    recall_at_chosen: float
    precision_ci: ConfidenceInterval
    recall_ci: ConfidenceInterval
    policy: str

    def __post_init__(self) -> None:
        n = len(self.thresholds)
        if n == 0:
            raise ValueError("CalibrationResult.thresholds must be non-empty")
        if not (len(self.precision) == len(self.recall) == len(self.f1) == n):
            raise ValueError("CalibrationResult arrays must be parallel")
        for name in ("thresholds", "precision", "recall", "f1"):
            values = getattr(self, name)
            if not isinstance(values, tuple):
                object.__setattr__(self, name, tuple(values))
        if self.sample_size < 0 or self.positives_in_sample < 0:
            raise ValueError("CalibrationResult counts must be >= 0")
        if self.positives_in_sample > self.sample_size:
            raise ValueError(
                "CalibrationResult.positives_in_sample cannot exceed sample_size"
            )
        if not self.policy.strip():
            raise ValueError("CalibrationResult.policy must be non-empty")


# ---------------------------------------------------------------------------
# Incidents and coverage
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Incident:
    """A time-gap cluster of selected events.

    ``model_proposed_label`` is exactly that: a proposal. Renderers must
    present it alongside :data:`MODEL_PROPOSED_MARKER`. An empty string means
    no label has been proposed yet.
    """

    id: str
    ordinal: int
    start: datetime
    end: datetime
    event_ids: tuple[str, ...]
    participants: tuple[str, ...]
    model_proposed_label: str = ""

    def __post_init__(self) -> None:
        if not self.id:
            raise ValueError("Incident.id must be non-empty")
        if self.ordinal < 1:
            raise ValueError("Incident.ordinal is 1-based and must be >= 1")
        ensure_aware(self.start, what="Incident.start")
        ensure_aware(self.end, what="Incident.end")
        if self.start > self.end:
            raise ValueError("Incident.start must be <= Incident.end")
        if not isinstance(self.event_ids, tuple):
            object.__setattr__(self, "event_ids", tuple(self.event_ids))
        if not isinstance(self.participants, tuple):
            object.__setattr__(self, "participants", tuple(self.participants))
        if len(self.event_ids) == 0:
            raise ValueError("Incident.event_ids must be non-empty")


@dataclass(frozen=True, slots=True)
class SourceCoverage:
    """Observed date range for one ingested source file."""

    source_kind: SourceKind
    source_file: str
    first_event: datetime
    last_event: datetime
    event_count: int

    def __post_init__(self) -> None:
        ensure_aware(self.first_event, what="SourceCoverage.first_event")
        ensure_aware(self.last_event, what="SourceCoverage.last_event")
        if self.first_event > self.last_event:
            raise ValueError("SourceCoverage.first_event must be <= last_event")
        if self.event_count < 1:
            raise ValueError("SourceCoverage.event_count must be >= 1")


@dataclass(frozen=True, slots=True)
class CoverageGap:
    """A span in which no ingested source contains any event."""

    start: datetime
    end: datetime

    def __post_init__(self) -> None:
        ensure_aware(self.start, what="CoverageGap.start")
        ensure_aware(self.end, what="CoverageGap.end")
        if self.start >= self.end:
            raise ValueError("CoverageGap.start must be < CoverageGap.end")

    @property
    def days(self) -> float:
        return (self.end - self.start).total_seconds() / 86400.0


@dataclass(frozen=True, slots=True)
class CoverageReport:
    """What data the store holds, where the holes are, and what remains
    unknowable. ``unknowns`` must include :data:`COVERAGE_BASE_UNKNOWNS`."""

    generated_at: datetime
    sources: tuple[SourceCoverage, ...]
    gaps: tuple[CoverageGap, ...]
    min_gap_days: float
    total_events: int
    unknowns: tuple[str, ...]

    def __post_init__(self) -> None:
        ensure_aware(self.generated_at, what="CoverageReport.generated_at")
        for coerce in ("sources", "gaps", "unknowns"):
            value = getattr(self, coerce)
            if not isinstance(value, tuple):
                object.__setattr__(self, coerce, tuple(value))
        for base in COVERAGE_BASE_UNKNOWNS:
            if base not in self.unknowns:
                raise ValueError(
                    "CoverageReport.unknowns must include every statement in "
                    "COVERAGE_BASE_UNKNOWNS"
                )
        if self.total_events < 0:
            raise ValueError("CoverageReport.total_events must be >= 0")


# ---------------------------------------------------------------------------
# Exhibits
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class ExhibitEntry:
    """One numbered evidence entry.

    ``body`` is copied from the event store by code (never by the model) and
    must hash-verify against ``content_hash`` via the same canonicalization
    as :func:`compute_content_hash`. There is deliberately no field on this
    class that could carry model text.
    """

    number: int
    incident_ordinal: int
    event_id: str
    content_hash: str
    source_kind: SourceKind
    source_file: str
    source_row_ref: str
    thread_id: str
    sender: str
    sender_is_user: bool
    timestamp: datetime
    body: str
    attachment_names: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if self.number < 1:
            raise ValueError("ExhibitEntry.number is 1-based and must be >= 1")
        if self.incident_ordinal < 1:
            raise ValueError("ExhibitEntry.incident_ordinal must be >= 1")
        if not self.event_id or not self.content_hash:
            raise ValueError("ExhibitEntry requires event_id and content_hash")
        ensure_aware(self.timestamp, what="ExhibitEntry.timestamp")
        if not isinstance(self.attachment_names, tuple):
            object.__setattr__(
                self, "attachment_names", tuple(self.attachment_names)
            )


@dataclass(frozen=True, slots=True)
class ExhibitManifest:
    """Generation record embedded in every exhibit and its JSON sidecar.

    ``non_completeness_statement`` must equal
    :data:`NON_COMPLETENESS_STATEMENT` verbatim; anything else fails
    construction. This is the structural enforcement of rule 2.
    """

    tool_name: str
    tool_version: str
    generated_at: datetime
    issue_description: str
    threshold: float
    judge_backend: str
    embedding_backend: str
    total_events_in_store: int
    candidates_considered: int
    events_judged: int
    events_selected: int
    calibration_sample_size: int | None
    recall_at_threshold: float | None
    recall_ci: ConfidenceInterval | None
    precision_at_threshold: float | None
    precision_ci: ConfidenceInterval | None
    coverage_gap_count: int
    non_completeness_statement: str

    def __post_init__(self) -> None:
        if self.non_completeness_statement != NON_COMPLETENESS_STATEMENT:
            raise ValueError(
                "ExhibitManifest.non_completeness_statement must equal "
                "types.NON_COMPLETENESS_STATEMENT verbatim"
            )
        ensure_aware(self.generated_at, what="ExhibitManifest.generated_at")
        for count in (
            self.total_events_in_store,
            self.candidates_considered,
            self.events_judged,
            self.events_selected,
        ):
            if count < 0:
                raise ValueError("ExhibitManifest counts must be >= 0")


@dataclass(frozen=True, slots=True)
class Exhibit:
    """A complete assembled exhibit, ready for rendering.

    Invariants enforced here:
    - entries are numbered 1..n contiguously and ascending;
    - every entry's ``incident_ordinal`` refers to a present incident;
    - incidents are ordered by ordinal 1..m contiguously;
    - the manifest carries the exact non-completeness statement (checked by
      :class:`ExhibitManifest` itself).
    """

    title: str
    manifest: ExhibitManifest
    incidents: tuple[Incident, ...]
    entries: tuple[ExhibitEntry, ...]

    def __post_init__(self) -> None:
        if not self.title.strip():
            raise ValueError("Exhibit.title must be non-empty")
        if not isinstance(self.incidents, tuple):
            object.__setattr__(self, "incidents", tuple(self.incidents))
        if not isinstance(self.entries, tuple):
            object.__setattr__(self, "entries", tuple(self.entries))
        for i, inc in enumerate(self.incidents, start=1):
            if inc.ordinal != i:
                raise ValueError(
                    "Exhibit.incidents must be ordered with ordinals 1..m "
                    f"contiguous; position {i} has ordinal {inc.ordinal}"
                )
        known_ordinals = {inc.ordinal for inc in self.incidents}
        for i, entry in enumerate(self.entries, start=1):
            if entry.number != i:
                raise ValueError(
                    "Exhibit.entries must be numbered 1..n contiguously; "
                    f"position {i} has number {entry.number}"
                )
            if entry.incident_ordinal not in known_ordinals:
                raise ValueError(
                    f"Exhibit entry {entry.number} references missing incident "
                    f"ordinal {entry.incident_ordinal}"
                )


# ---------------------------------------------------------------------------
# Backend protocols
# ---------------------------------------------------------------------------


@runtime_checkable
class EmbeddingBackend(Protocol):
    """A text embedding backend.

    Implementations must be deterministic for a fixed configuration when
    ``deterministic`` is True. ``embed`` returns a float32 array of shape
    ``(len(texts), dim)`` whose rows are L2-normalized (zero vectors are
    permitted for empty texts).
    """

    @property
    def name(self) -> str: ...

    @property
    def dim(self) -> int: ...

    @property
    def deterministic(self) -> bool: ...

    def embed(self, texts: Sequence[str]) -> np.ndarray: ...


@runtime_checkable
class LlmBackend(Protocol):
    """A judgment backend. The ONLY things Exhibit A ever asks of it are a
    relevance score with a rationale, and a short proposed incident label.
    Its output never lands in an evidence block.

    ``generate_json`` returns a parsed JSON object conforming to ``schema``
    (a JSON-Schema-shaped mapping used both for prompting and validation) or
    raises an exception; it must not return free text.
    """

    @property
    def name(self) -> str: ...

    def generate_json(
        self,
        *,
        system: str,
        prompt: str,
        schema: Mapping[str, Any],
    ) -> dict[str, Any]: ...


# ---------------------------------------------------------------------------
# JSON helpers (shared by the CLI and exports)
# ---------------------------------------------------------------------------


def to_jsonable(value: Any) -> Any:
    """Recursively convert contract types to JSON-serializable structures.

    datetimes become ISO-8601 strings (offset preserved), Enums become their
    values, dataclasses become dicts, tuples become lists. Bodies pass
    through untouched: this function never alters string content.
    """
    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        return {
            f.name: to_jsonable(getattr(value, f.name)) for f in fields(value)
        }
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, (list, tuple)):
        return [to_jsonable(v) for v in value]
    if isinstance(value, Mapping):
        return {str(k): to_jsonable(v) for k, v in value.items()}
    if isinstance(value, np.ndarray):
        return [to_jsonable(v) for v in value.tolist()]
    if isinstance(value, (np.floating, np.integer)):
        return value.item()
    return value
