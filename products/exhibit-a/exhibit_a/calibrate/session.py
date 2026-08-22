"""The hand-labeling session (M5).

Calibration is the only place a human's own judgment enters the pipeline, and
those forty labels are the entire basis for every precision, recall and
missed-message number the tool prints. Two design commitments follow:

1. THE HUMAN SEES WHAT THE MODEL SAW. ``next_unlabeled`` hands back a
   ``ThreadWindow``, not a bare message. "again?" is not labelable on its own;
   it is labelable three lines under a photo of the ceiling. Labeling a
   message with less context than the judge had would measure the wrong thing.

2. LABELS ARE DURABLE THE INSTANT THEY ARE MADE. Every ``record`` writes
   through to the store before returning, so a session interrupted at label 27
   resumes at label 27. Nobody re-labels forty messages because a terminal
   closed.

The session deliberately does NOT show the model's score for the message. A
labeler who can see that the model said 0.94 is no longer an independent
measurement of the model.
"""
from __future__ import annotations

from collections.abc import Callable
from datetime import datetime, timezone

from exhibit_a.calibrate.sample import StratifiedSample
from exhibit_a.store import EventStore
from exhibit_a.types import Label, ThreadWindow

#: How much thread context the labeler gets around the focus message. Matches
#: M4's judging window so the human and the model see the same evidence.
DEFAULT_CONTEXT_BEFORE: int = 3
DEFAULT_CONTEXT_AFTER: int = 3


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


class LabelingSession:
    """Drives hand-labeling of a stratified sample and persists as it goes.

    ``now`` is injectable purely so tests and the demo are deterministic; it
    defaults to the real clock. ``before``/``after`` size the context window.
    Both are additive keyword-only parameters on top of SPEC.md's signature.
    """

    def __init__(
        self,
        store: EventStore,
        sample: StratifiedSample,
        *,
        now: Callable[[], datetime] = _utc_now,
        before: int = DEFAULT_CONTEXT_BEFORE,
        after: int = DEFAULT_CONTEXT_AFTER,
    ) -> None:
        if before < 0 or after < 0:
            raise ValueError("context sizes must be >= 0")
        self._store = store
        self._sample = sample
        self._now = now
        self._before = before
        self._after = after
        self._order: tuple[str, ...] = sample.event_ids
        self._in_sample: frozenset[str] = frozenset(sample.event_ids)
        self._skipped: set[str] = set()
        # Resume: any labels already in the store for ids in this sample count
        # as done. This is what makes an interrupted session resumable.
        self._labels: dict[str, Label] = {
            lbl.event_id: lbl
            for lbl in store.load_labels()
            if lbl.event_id in self._in_sample
        }

    # -- state ----------------------------------------------------------

    @property
    def sample(self) -> StratifiedSample:
        return self._sample

    @property
    def total(self) -> int:
        """Size of the labeling set."""
        return len(self._order)

    @property
    def remaining(self) -> int:
        """How many sampled messages still need a decision.

        Skipped messages are not remaining -- the user has already answered
        "I cannot tell" -- but they are also not labels, and ``stats.py``
        drops them from the weight denominators.
        """
        return sum(
            1
            for eid in self._order
            if eid not in self._labels and eid not in self._skipped
        )

    @property
    def completed(self) -> int:
        """How many sampled messages carry a label."""
        return sum(1 for eid in self._order if eid in self._labels)

    @property
    def skipped(self) -> tuple[str, ...]:
        """Ids the user could not decide, in sample order. Additive."""
        return tuple(eid for eid in self._order if eid in self._skipped)

    # -- driving --------------------------------------------------------

    def next_unlabeled(self) -> ThreadWindow | None:
        """The next message to label, with its thread context, or None.

        Presentation order is the sample's own order, which
        ``stratified_sample`` deliberately shuffled so it carries no
        information about the model's scores.
        """
        for eid in self._order:
            if eid in self._labels or eid in self._skipped:
                continue
            window = self._window(eid)
            return window
        return None

    def window_for(self, event_id: str) -> ThreadWindow:
        """The context window for one sampled id. Additive: the CLI re-renders
        a specific message when the user goes back to correct a label."""
        self._require_in_sample(event_id)
        return self._window(event_id)

    def record(self, event_id: str, relevant: bool, note: str = "") -> None:
        """Record one human label and persist it immediately.

        Re-recording an id overwrites the earlier label (a correction wins)
        and clears any skip on it.
        """
        self._require_in_sample(event_id)
        label = Label(
            event_id=event_id,
            relevant=bool(relevant),
            note=note,
            labeled_at=self._now(),
        )
        self._store.save_labels([label])
        self._labels[event_id] = label
        self._skipped.discard(event_id)

    def skip(self, event_id: str) -> None:
        """Set a message aside without labeling it. Additive (SPEC.md's CLI
        offers y/n/skip, and a skip must not be silently recorded as "not
        relevant" -- that would bias recall downward and is exactly the kind
        of quiet lie this product refuses)."""
        self._require_in_sample(event_id)
        if event_id in self._labels:
            raise ValueError(
                f"{event_id} is already labeled; re-record it instead of "
                "skipping"
            )
        self._skipped.add(event_id)

    def labels(self) -> list[Label]:
        """Labels collected so far, in sample order."""
        return [
            self._labels[eid] for eid in self._order if eid in self._labels
        ]

    def positives(self) -> int:
        """How many labels so far say "relevant". Additive convenience."""
        return sum(1 for lbl in self.labels() if lbl.relevant)

    # -- internals ------------------------------------------------------

    def _require_in_sample(self, event_id: str) -> None:
        if event_id not in self._in_sample:
            raise ValueError(
                f"{event_id!r} is not in the calibration sample; labeling "
                "events outside the sample would break the sampling weights "
                "and bias every reported precision and recall figure"
            )

    def _window(self, event_id: str) -> ThreadWindow:
        try:
            return self._store.thread_window(
                event_id, before=self._before, after=self._after
            )
        except ValueError as exc:
            raise ValueError(
                f"sampled event {event_id!r} is not in the store: the "
                f"judgments and the store have diverged ({exc})"
            ) from exc
