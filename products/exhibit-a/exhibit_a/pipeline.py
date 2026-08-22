"""The end-to-end case pipeline: one call from raw exports to a verified
exhibit.

:func:`run_case` is the programmatic facade over modules M1-M7. It walks the
whole path in order --

    ingest -> store -> issue -> retrieve -> judge -> calibrate -> threshold
           -> incidents -> exhibit -> verify

-- and returns a :class:`CaseResult` holding every intermediate artifact, so
a caller (or a test) can inspect each stage's real output rather than trust
a summary. The CLI subcommands in :mod:`exhibit_a.cli` remain the
interactive, resumable way to run a case one step at a time; ``run_case``
is the same path as one deterministic function call.

The two product rules hold here exactly as everywhere else:

1. THE MODEL SELECTS. THE CODE COPIES. The judge backend passed in scores
   relevance and (optionally) proposes incident labels. Nothing it emits is
   ever written into an event, an exhibit entry, or the store. Exhibit
   bodies are copied from the store by :func:`~exhibit_a.exhibit.build.
   assemble_exhibit` and hash-verified; the final step of ``run_case`` runs
   :func:`~exhibit_a.exhibit.verify.verify_exhibit` over its own output and
   reports the result instead of assuming it.

2. NEVER CLAIM COMPLETENESS. ``run_case`` cannot return without a
   :class:`~exhibit_a.types.CoverageReport` and an exhibit manifest carrying
   ``NON_COMPLETENESS_STATEMENT`` verbatim (the types enforce it). Nothing
   in this module describes its output as complete, and callers must not
   either.

Human labeling is a seam, not a bypass. Calibration needs a person's
labels; a library function cannot conjure them. ``run_case`` therefore
takes a ``label_provider`` callback: it receives each sampled message as a
:class:`~exhibit_a.types.ThreadWindow` (the human sees context, exactly
like the model did) and answers True (relevant), False (not relevant) or
None (skip). An interactive caller wires it to a prompt; a test wires it to
ground truth; the demo wires it to the bundled corpus's answer key and says
so loudly. With ``label_provider=None`` the pipeline runs UNCALIBRATED:
no measured recall, no interval, and the exhibit cover says "not
calibrated" -- honest, but weaker, and the threshold falls back to
``default_threshold``.
"""
from __future__ import annotations

import json
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from exhibit_a.calibrate import (
    DEFAULT_SAMPLE_SIZE,
    DEFAULT_SEED,
    DEFAULT_TARGET_RECALL,
    CalibrationSummary,
    LabelingSession,
    StratifiedSample,
    stratified_sample,
    summarize_calibration,
)
from exhibit_a.connectors import ConnectorError, ParseStats, iter_source
from exhibit_a.exhibit import (
    assemble_exhibit,
    render_json,
    render_pdf,
    render_text,
    sidecar_path,
    verify_exhibit,
)
from exhibit_a.exhibit.verify import VerificationReport
from exhibit_a.incidents import (
    DEFAULT_GAP_HOURS,
    build_coverage,
    propose_incident_labels,
    segment_incidents,
)
from exhibit_a.judge import (
    DeterministicKeywordBackend,
    judge_with_expansion,
    selected_event_ids,
)
from exhibit_a.retrieve import (
    build_index,
    expand_windows,
    get_embedding_backend,
    retrieve_candidates,
)
from exhibit_a.store import EventStore
from exhibit_a.types import (
    TOOL_NAME,
    Candidate,
    CoverageReport,
    Event,
    Exhibit,
    Issue,
    JudgeFailure,
    Label,
    LlmBackend,
    RelevanceJudgment,
    SourceKind,
    ThreadWindow,
    ensure_aware,
    to_jsonable,
)

#: Retrieval depth used by the pipeline. Wider than M3's per-query default
#: (300) because the neighbour-promotion pass in M4 can only reach a short
#: context-dependent message ("again?") when the strong hit next to it was
#: retrieved at all; 400 is the headroom SPEC.md's M4 test explicitly
#: sanctions for exactly that reason.
DEFAULT_PIPELINE_CANDIDATE_LIMIT: int = 400

#: Promotion rounds. Two, not one: round one promotes the neighbours of
#: retrieved hits; round two promotes the neighbours of newly-judged strong
#: hits, which is what catches a short reply sitting one message past the
#: first window's edge.
DEFAULT_PROMOTE_ROUNDS: int = 2


class PipelineError(Exception):
    """A stage of :func:`run_case` could not proceed. The message names the
    stage and what the caller can change. Raised instead of returning a
    partial result: a half-built exhibit is worse than no exhibit."""


#: A caller-supplied labeling function. Receives the sampled message with
#: its thread context; returns True (relevant), False (not relevant), or
#: None to skip it. It is called at most once per sampled event.
LabelProvider = Callable[[ThreadWindow], bool | None]


@dataclass(frozen=True, slots=True)
class SourceSpec:
    """One input file or directory for ingestion.

    ``kind=None`` lets the connector layer infer the source type from the
    path (``detect_source_kind``); pass an explicit kind when the filename
    is ambiguous.
    """

    path: Path
    kind: SourceKind | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.path, Path):
            object.__setattr__(self, "path", Path(self.path))


@dataclass(frozen=True, slots=True)
class IngestOutcome:
    """What one source contributed to the store."""

    path: str
    inserted: int
    deduplicated: int
    records_read: int
    records_skipped: int


@dataclass(frozen=True, slots=True)
class CaseResult:
    """Everything :func:`run_case` produced, stage by stage.

    ``threshold_source`` records who chose the operating point:
    ``"override"`` (the caller pinned one -- the user picking their own
    threshold after seeing the curve), ``"calibrated"`` (the recall-first
    policy over the labeled sample), or ``"default"`` (no calibration ran;
    the fallback constant, which the exhibit cover discloses by saying
    "not calibrated").
    """

    store_path: str
    ingests: tuple[IngestOutcome, ...]
    total_events: int
    issue: Issue
    candidates: tuple[Candidate, ...]
    judgments: tuple[RelevanceJudgment, ...]
    judge_failures: tuple[JudgeFailure, ...]
    sample: StratifiedSample | None
    labels: tuple[Label, ...]
    calibration: CalibrationSummary | None
    threshold: float
    threshold_source: str
    selected_event_ids: tuple[str, ...]
    incidents_count: int
    coverage: CoverageReport
    exhibit: Exhibit
    pdf_path: str
    manifest_path: str
    text_path: str | None
    json_path: str | None
    coverage_path: str
    verification: VerificationReport

    @property
    def ok(self) -> bool:
        """True iff the finished exhibit re-verified against the store and
        no judged message was left in a failed state."""
        return self.verification.ok and not self.judge_failures


def ingest_sources(
    store: EventStore,
    sources: Sequence[SourceSpec | Path | str],
    *,
    default_tz: str = "UTC",
    self_name: str = "Me",
    self_addrs: frozenset[str] = frozenset(),
) -> tuple[IngestOutcome, ...]:
    """Run every connector and load the store. Raises :class:`PipelineError`
    naming the file on the first source that cannot be parsed -- a case run
    must not quietly continue with part of the archive missing."""
    outcomes: list[IngestOutcome] = []
    for raw in sources:
        spec = raw if isinstance(raw, SourceSpec) else SourceSpec(Path(raw))
        stats = ParseStats()
        try:
            events = list(
                iter_source(
                    spec.path,
                    kind=spec.kind,
                    default_tz=default_tz,
                    self_name=self_name,
                    self_addrs=self_addrs,
                    stats=stats,
                )
            )
            insert = store.insert_events(events)
        except ConnectorError as exc:
            raise PipelineError(
                f"ingest failed for {spec.path}: {exc}"
            ) from exc
        outcomes.append(
            IngestOutcome(
                path=str(spec.path),
                inserted=insert.inserted,
                deduplicated=insert.deduplicated,
                records_read=stats.records_read,
                records_skipped=stats.records_skipped,
            )
        )
    return tuple(outcomes)


def collect_labels(
    store: EventStore,
    sample: StratifiedSample,
    label_provider: LabelProvider,
) -> tuple[Label, ...]:
    """Drive a :class:`LabelingSession` with the caller's answers.

    The provider sees the same window the judge saw. Labels persist to the
    store as they are recorded (an interrupted interactive session resumes),
    and skips are honored: a skipped message contributes no label.
    """
    session = LabelingSession(store, sample)
    while True:
        window = session.next_unlabeled()
        if window is None:
            break
        answer = label_provider(window)
        if answer is None:
            session.skip(window.focus.id)
        else:
            session.record(window.focus.id, bool(answer))
    return tuple(session.labels())


def run_case(
    sources: Sequence[SourceSpec | Path | str],
    issue: Issue | str,
    *,
    out_dir: Path | str,
    store_path: Path | str | None = None,
    judge_backend: LlmBackend | None = None,
    embedding_backend_name: str = "offline",
    label_provider: LabelProvider | None = None,
    default_tz: str = "UTC",
    self_name: str = "Me",
    self_addrs: frozenset[str] = frozenset(),
    candidate_limit: int = DEFAULT_PIPELINE_CANDIDATE_LIMIT,
    promote_rounds: int = DEFAULT_PROMOTE_ROUNDS,
    calibration_n: int = DEFAULT_SAMPLE_SIZE,
    calibration_seed: int = DEFAULT_SEED,
    target_recall: float = DEFAULT_TARGET_RECALL,
    threshold_override: float | None = None,
    default_threshold: float = 0.5,
    gap_hours: float = DEFAULT_GAP_HOURS,
    min_gap_days: float = 14.0,
    propose_labels: bool = False,
    title: str | None = None,
    generated_at: datetime | None = None,
    write_text: bool = True,
    write_json: bool = True,
) -> CaseResult:
    """Run the whole case pipeline and return every artifact.

    Arguments mirror the CLI's flags; three matter most:

    - ``judge_backend``: any :class:`~exhibit_a.types.LlmBackend`. Defaults
      to :class:`~exhibit_a.judge.DeterministicKeywordBackend`, the honest
      no-model stand-in (its rationales say what it is). Pass an
      ``OllamaBackend`` for a real local model.
    - ``label_provider``: the human seam (see module docstring). ``None``
      runs uncalibrated with ``default_threshold``.
    - ``threshold_override``: the user's own choice of operating point
      after seeing the calibration curve. Overrides the recall-first
      policy's pick; the manifest records the number actually used.

    Determinism: with a deterministic backend, a fixed ``calibration_seed``
    and a fixed ``generated_at``, two runs over the same sources produce
    byte-identical exhibits.

    Raises :class:`PipelineError` when a stage cannot proceed (unreadable
    source, no events, no judgments, empty selection), and propagates
    ``ValueError`` from calibration when the labeled sample contains no
    positive labels (that error's message says what to do).
    """
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    if generated_at is None:
        generated_at = datetime.now(timezone.utc)
    ensure_aware(generated_at, what="generated_at")

    issue_obj = issue if isinstance(issue, Issue) else Issue(description=issue)
    backend: LlmBackend = (
        judge_backend if judge_backend is not None
        else DeterministicKeywordBackend()
    )

    resolved_store_path = (
        Path(store_path) if store_path is not None else out / "store.db"
    )
    store = EventStore(resolved_store_path)
    try:
        # -- ingest -> store --------------------------------------------
        ingests = ingest_sources(
            store,
            sources,
            default_tz=default_tz,
            self_name=self_name,
            self_addrs=self_addrs,
        )
        total_events = store.count()
        if total_events == 0:
            raise PipelineError(
                "the store is empty after ingesting "
                f"{len(ingests)} source(s); nothing to select from"
            )

        # -- issue -> retrieve ------------------------------------------
        embedding_backend = get_embedding_backend(embedding_backend_name)
        index = build_index(embedding_backend, store.all_events())
        candidates = retrieve_candidates(
            store, index, issue_obj, limit=candidate_limit
        )
        if not candidates:
            raise PipelineError(
                "retrieval returned no candidates for the issue "
                f"{issue_obj.description[:60]!r}; check the description and "
                "the ingested data"
            )
        windows = expand_windows(store, candidates)

        # -- judge (the model's ONLY authority: a score per message) ----
        judgments, failures = judge_with_expansion(
            backend, store, issue_obj, windows, rounds=promote_rounds
        )
        if not judgments:
            raise PipelineError(
                f"the judge backend {backend.name!r} produced no usable "
                f"judgments ({len(failures)} failure(s)); nothing to "
                "threshold"
            )
        store.save_judgments(judgments)

        # -- calibrate -> threshold -------------------------------------
        sample: StratifiedSample | None = None
        labels: tuple[Label, ...] = ()
        calibration: CalibrationSummary | None = None
        if label_provider is not None:
            sample = stratified_sample(
                judgments, n=calibration_n, seed=calibration_seed
            )
            labels = collect_labels(store, sample, label_provider)
            if not labels:
                raise PipelineError(
                    "every sampled message was skipped; calibration needs "
                    "at least one label (and at least one 'relevant' one)"
                )
            calibration = summarize_calibration(
                judgments, labels, sample, target_recall=target_recall
            )

        if threshold_override is not None:
            threshold, threshold_source = float(threshold_override), "override"
        elif calibration is not None:
            threshold = calibration.result.chosen_threshold
            threshold_source = "calibrated"
        else:
            threshold, threshold_source = float(default_threshold), "default"

        # -- incidents ---------------------------------------------------
        selected = selected_event_ids(judgments, threshold)
        if not selected:
            raise PipelineError(
                f"no messages scored >= {threshold:.2f}; lower the "
                "threshold (threshold_override) or use a stronger judge "
                "backend"
            )
        selected_events: list[Event] = store.get_events(selected)
        incidents = segment_incidents(selected_events, gap_hours=gap_hours)
        if propose_labels:
            incidents = propose_incident_labels(
                backend, issue_obj, incidents, store
            )

        # -- coverage (rule 2 has a document of its own) -----------------
        coverage = build_coverage(
            store, min_gap_days=min_gap_days, generated_at=generated_at
        )
        coverage_path = out / "coverage.json"
        coverage_path.write_text(json.dumps(to_jsonable(coverage), indent=2))

        # -- exhibit (rule 1: bodies copied from the store, re-verified) -
        exhibit = assemble_exhibit(
            store,
            issue_obj,
            incidents,
            threshold=threshold,
            judge_backend=backend.name,
            embedding_backend=embedding_backend.name,
            calibration=calibration.result if calibration else None,
            coverage=coverage,
            title=title or f"{TOOL_NAME} Exhibit - {issue_obj.name}",
            generated_at=generated_at,
            candidates_considered=len(candidates),
            events_judged=len(judgments),
        )
        pdf_path = out / "exhibit.pdf"
        render_pdf(exhibit, pdf_path)
        text_path = json_path = None
        if write_text:
            text_path = pdf_path.with_suffix(".txt")
            text_path.write_text(render_text(exhibit))
        if write_json:
            json_path = pdf_path.with_suffix(".json")
            json_path.write_text(render_json(exhibit))

        # -- verify our own output before handing it to anyone ----------
        manifest_path = sidecar_path(pdf_path)
        verification = verify_exhibit(manifest_path, store)

        return CaseResult(
            store_path=str(resolved_store_path),
            ingests=ingests,
            total_events=total_events,
            issue=issue_obj,
            candidates=tuple(candidates),
            judgments=tuple(judgments),
            judge_failures=tuple(failures),
            sample=sample,
            labels=labels,
            calibration=calibration,
            threshold=threshold,
            threshold_source=threshold_source,
            selected_event_ids=tuple(selected),
            incidents_count=len(incidents),
            coverage=coverage,
            exhibit=exhibit,
            pdf_path=str(pdf_path),
            manifest_path=str(manifest_path),
            text_path=str(text_path) if text_path else None,
            json_path=str(json_path) if json_path else None,
            coverage_path=str(coverage_path),
            verification=verification,
        )
    finally:
        store.close()


__all__ = [
    "DEFAULT_PIPELINE_CANDIDATE_LIMIT",
    "DEFAULT_PROMOTE_ROUNDS",
    "CaseResult",
    "IngestOutcome",
    "LabelProvider",
    "PipelineError",
    "SourceSpec",
    "collect_labels",
    "ingest_sources",
    "run_case",
]
