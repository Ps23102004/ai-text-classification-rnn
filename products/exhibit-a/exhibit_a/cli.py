"""Command-line entry point (M8).

This module is the only place in the product that talks to a terminal or a
filesystem path chosen by the user. Every decision it makes -- what counts
as relevant, how messages cluster into incidents, what belongs in an
exhibit -- is delegated to the library modules (M1-M7); this file wires
argparse to their public APIs, persists a few small JSON artifacts between
invocations in ``--data-dir``, and prints what happened. No SQL, no
retrieval math, no hashing lives here.

Exit codes, used consistently across every subcommand:
  0  success
  1  operational failure (a missing store, a missing prerequisite artifact,
     a connector failure, remaining judge failures, a failed verification)
  2  usage error (bad arguments -- argparse's own default for a parse
     failure also lands here)

``--data-dir`` (default ``./data``) holds the working state between
commands: ``store.db`` (the event store), ``index.npz`` (the vector
index), ``issue.json`` (the current issue), ``incidents.json`` and
``calibration.json`` (artifacts the ``exhibit`` command assembles from),
and ``meta.json`` (small provenance the manifest wants: which backends
were used, how many candidates were considered). Judgments and labels are
not separate files -- they live in the store itself via
``EventStore.save_judgments``/``save_labels``, exactly as M2-M5 already
persist them.
"""
from __future__ import annotations

import argparse
import json
import sys
import textwrap
import dataclasses
from collections.abc import Sequence
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from dateutil import parser as dateutil_parser

from exhibit_a.calibrate import (
    LabelingSession,
    format_labeling_prompt,
    render_calibration_text,
    stratified_sample,
    summarize_calibration,
)
from exhibit_a.calibrate.stats import CalibrationSummary
from exhibit_a.connectors import ConnectorError, ParseStats, detect_source_kind, iter_source
from exhibit_a.exhibit import (
    assemble_exhibit,
    render_json as render_exhibit_json,
    render_pdf,
    render_text as render_exhibit_text,
    verify_exhibit,
)
from exhibit_a.incidents import (
    DEFAULT_GAP_HOURS,
    build_coverage,
    format_incident_heading,
    propose_incident_labels,
    segment_incidents,
)
from exhibit_a.judge import (
    DeterministicKeywordBackend,
    OllamaBackend,
    PrivacyError,
    ScriptedBackend,
    judge_with_expansion,
    selected_event_ids,
)
from exhibit_a.retrieve import (
    build_index,
    expand_windows,
    get_embedding_backend,
    retrieve_candidates,
)
from exhibit_a.retrieve.pipeline import DEFAULT_CANDIDATE_LIMIT
from exhibit_a.store import EventStore
from exhibit_a.types import (
    NON_COMPLETENESS_STATEMENT,
    TOOL_NAME,
    TOOL_VERSION,
    CalibrationResult,
    ConfidenceInterval,
    Incident,
    Issue,
    LlmBackend,
    SourceKind,
    ensure_aware,
    to_jsonable,
)

PLANNED_COMMANDS = ("ingest", "issue", "search", "judge", "calibrate",
                    "incidents", "exhibit", "verify", "coverage", "demo")

EXIT_OK = 0
EXIT_OPERATIONAL = 1
EXIT_USAGE = 2

_KIND_MAP: dict[str, SourceKind] = {
    "whatsapp": SourceKind.WHATSAPP,
    "mbox": SourceKind.EMAIL_MBOX,
    "csv": SourceKind.GENERIC_CSV,
    "imessage": SourceKind.IMESSAGE,
    "photos": SourceKind.PHOTO_EXIF,
}


# ---------------------------------------------------------------------------
# Small data-dir artifacts (not part of the M1-M7 contract; M8's own state)
# ---------------------------------------------------------------------------


def _store_path(data_dir: Path) -> Path:
    return data_dir / "store.db"


def _index_path(data_dir: Path) -> Path:
    return data_dir / "index.npz"


def _issue_path(data_dir: Path) -> Path:
    return data_dir / "issue.json"


def _incidents_path(data_dir: Path) -> Path:
    return data_dir / "incidents.json"


def _calibration_path(data_dir: Path) -> Path:
    return data_dir / "calibration.json"


def _meta_path(data_dir: Path) -> Path:
    return data_dir / "meta.json"


def _open_store(data_dir: Path, *, must_exist: bool = True) -> EventStore:
    path = _store_path(data_dir)
    if must_exist and not path.exists():
        raise _OperationalError(
            f"no event store at {path}. Run 'exhibit-a ingest PATH...' first."
        )
    data_dir.mkdir(parents=True, exist_ok=True)
    return EventStore(path)


def _read_json(path: Path) -> Any:
    return json.loads(path.read_text())


def _write_json(path: Path, obj: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, indent=2, sort_keys=False))


def _save_issue(data_dir: Path, issue: Issue) -> None:
    _write_json(_issue_path(data_dir), to_jsonable(issue))


def _load_issue(data_dir: Path) -> Issue:
    path = _issue_path(data_dir)
    if not path.exists():
        raise _OperationalError(
            f"no issue set at {path}. Run "
            "'exhibit-a issue set \"description\"' first."
        )
    raw = _read_json(path)
    return Issue(
        description=raw["description"],
        name=raw.get("name", "issue"),
        seed_event_ids=tuple(raw.get("seed_event_ids", ())),
        date_start=_parse_iso_dt(raw.get("date_start")),
        date_end=_parse_iso_dt(raw.get("date_end")),
    )


def _parse_iso_dt(value: str | None) -> datetime | None:
    if not value:
        return None
    dt = datetime.fromisoformat(value)
    return ensure_aware(dt, what="stored timestamp")


def _incident_to_jsonable(incident: Incident) -> dict[str, Any]:
    return to_jsonable(incident)


def _incident_from_jsonable(raw: dict[str, Any]) -> Incident:
    return Incident(
        id=raw["id"],
        ordinal=int(raw["ordinal"]),
        start=_parse_iso_dt(raw["start"]),
        end=_parse_iso_dt(raw["end"]),
        event_ids=tuple(raw["event_ids"]),
        participants=tuple(raw["participants"]),
        model_proposed_label=raw.get("model_proposed_label", ""),
    )


def _save_incidents(
    data_dir: Path, incidents: Sequence[Incident], *, threshold: float,
    gap_hours: float,
) -> None:
    _write_json(_incidents_path(data_dir), {
        "threshold": threshold,
        "gap_hours": gap_hours,
        "incidents": [_incident_to_jsonable(inc) for inc in incidents],
    })


def _load_incidents(data_dir: Path) -> tuple[list[Incident], float, float]:
    path = _incidents_path(data_dir)
    if not path.exists():
        raise _OperationalError(
            f"no incidents saved at {path}. Run 'exhibit-a incidents' first."
        )
    raw = _read_json(path)
    incidents = [_incident_from_jsonable(r) for r in raw["incidents"]]
    return incidents, float(raw["threshold"]), float(raw.get("gap_hours", DEFAULT_GAP_HOURS))


def _ci_from_jsonable(raw: dict[str, Any] | None) -> ConfidenceInterval | None:
    if raw is None:
        return None
    return ConfidenceInterval(low=float(raw["low"]), high=float(raw["high"]))


def _save_calibration(data_dir: Path, result: CalibrationResult) -> None:
    _write_json(_calibration_path(data_dir), to_jsonable(result))


def _load_calibration(data_dir: Path) -> CalibrationResult | None:
    path = _calibration_path(data_dir)
    if not path.exists():
        return None
    raw = _read_json(path)
    return CalibrationResult(
        thresholds=tuple(float(v) for v in raw["thresholds"]),
        precision=tuple(float(v) for v in raw["precision"]),
        recall=tuple(float(v) for v in raw["recall"]),
        f1=tuple(float(v) for v in raw["f1"]),
        chosen_threshold=float(raw["chosen_threshold"]),
        sample_size=int(raw["sample_size"]),
        positives_in_sample=int(raw["positives_in_sample"]),
        precision_at_chosen=float(raw["precision_at_chosen"]),
        recall_at_chosen=float(raw["recall_at_chosen"]),
        precision_ci=_ci_from_jsonable(raw["precision_ci"]),
        recall_ci=_ci_from_jsonable(raw["recall_ci"]),
        policy=raw["policy"],
    )


def _save_meta(data_dir: Path, **fields: Any) -> None:
    existing: dict[str, Any] = {}
    path = _meta_path(data_dir)
    if path.exists():
        existing = _read_json(path)
    existing.update(fields)
    _write_json(path, existing)


def _load_meta(data_dir: Path) -> dict[str, Any]:
    path = _meta_path(data_dir)
    if not path.exists():
        return {}
    return _read_json(path)


class _OperationalError(Exception):
    """A condition that should exit 1 with a clear, user-facing message."""


class _UsageError(Exception):
    """A condition that should exit 2 with a clear, user-facing message."""


# ---------------------------------------------------------------------------
# Backend selection (judge and incident-label proposals)
# ---------------------------------------------------------------------------


def _build_backend(spec: str, args: argparse.Namespace) -> LlmBackend:
    if spec == "keyword":
        return DeterministicKeywordBackend()
    if spec == "ollama":
        try:
            return OllamaBackend(
                base_url=args.ollama_base_url,
                model=args.ollama_model,
                timeout_s=args.ollama_timeout,
            )
        except PrivacyError as exc:
            raise _UsageError(str(exc)) from exc
    if spec.startswith("scripted:"):
        file_path = Path(spec[len("scripted:"):])
        if not file_path.exists():
            raise _UsageError(f"scripted backend file not found: {file_path}")
        raw = _read_json(file_path)
        responses: dict[str, dict[str, Any] | Exception] = {}
        for event_id, reply in raw.get("responses", {}).items():
            if isinstance(reply, dict) and reply.get("_error"):
                responses[event_id] = RuntimeError(str(reply["_error"]))
            else:
                responses[event_id] = reply
        default_response = raw.get("default_response")
        return ScriptedBackend(responses, default_response)
    raise _UsageError(
        f"unknown judge backend {spec!r}; expected 'keyword', 'ollama' or "
        "'scripted:FILE'"
    )


# ---------------------------------------------------------------------------
# Output helpers
# ---------------------------------------------------------------------------


def _emit(args: argparse.Namespace, human: str | None, json_obj: Any) -> None:
    if getattr(args, "json", False):
        print(json.dumps(json_obj, indent=2, sort_keys=False))
    elif human is not None:
        print(human)


def _wrap(text: str, width: int = 92) -> str:
    return "\n".join(
        textwrap.fill(line, width=width) if line else ""
        for line in text.split("\n")
    )


# ---------------------------------------------------------------------------
# ingest
# ---------------------------------------------------------------------------


def cmd_ingest(args: argparse.Namespace) -> int:
    data_dir = Path(args.data_dir)
    kind = _KIND_MAP.get(args.kind) if args.kind and args.kind != "auto" else None
    self_addrs = frozenset(args.self_addr or ())

    store = _open_store(data_dir, must_exist=False)
    any_failure = False
    per_file: list[dict[str, Any]] = []
    total_inserted = 0
    total_deduplicated = 0

    for raw_path in args.paths:
        path = Path(raw_path)
        stats = ParseStats()
        try:
            if not path.exists():
                raise ConnectorError(f"path does not exist: {path}")
            events = list(iter_source(
                path,
                kind=kind,
                default_tz=args.tz,
                self_name=args.self_name,
                self_addrs=self_addrs,
                stats=stats,
            ))
            insert_stats = store.insert_events(events)
        except ConnectorError as exc:
            any_failure = True
            per_file.append({
                "path": str(path), "ok": False, "error": str(exc),
            })
            print(f"FAILED  {path}: {exc}", file=sys.stderr)
            continue
        total_inserted += insert_stats.inserted
        total_deduplicated += insert_stats.deduplicated
        per_file.append({
            "path": str(path),
            "ok": True,
            "inserted": insert_stats.inserted,
            "deduplicated": insert_stats.deduplicated,
            "records_read": stats.records_read,
            "records_skipped": stats.records_skipped,
        })
        print(
            f"OK      {path}: inserted {insert_stats.inserted}, "
            f"deduplicated {insert_stats.deduplicated}"
            + (f", skipped {stats.records_skipped}" if stats.records_skipped else "")
        )

    store.close()
    summary = {
        "inserted": total_inserted,
        "deduplicated": total_deduplicated,
        "files": per_file,
    }
    if args.json:
        print(json.dumps(summary, indent=2))
    else:
        print(f"Total: inserted {total_inserted}, deduplicated {total_deduplicated}")
    return EXIT_OPERATIONAL if any_failure else EXIT_OK


# ---------------------------------------------------------------------------
# issue
# ---------------------------------------------------------------------------


def _parse_date_arg(value: str | None) -> datetime | None:
    if not value:
        return None
    dt = dateutil_parser.parse(value)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt


def cmd_issue_set(args: argparse.Namespace) -> int:
    data_dir = Path(args.data_dir)
    issue = Issue(
        description=args.description,
        name=args.name,
        seed_event_ids=tuple(args.seed or ()),
        date_start=_parse_date_arg(args.date_from),
        date_end=_parse_date_arg(args.date_to),
    )
    _save_issue(data_dir, issue)
    _emit(
        args,
        f"Issue {issue.name!r} set: {issue.description}",
        to_jsonable(issue),
    )
    return EXIT_OK


def cmd_issue_show(args: argparse.Namespace) -> int:
    data_dir = Path(args.data_dir)
    issue = _load_issue(data_dir)
    human = (
        f"Name: {issue.name}\nDescription: {issue.description}\n"
        f"Seed events: {', '.join(issue.seed_event_ids) or '(none)'}\n"
        f"Date range: {issue.date_start or '(open)'} .. {issue.date_end or '(open)'}"
    )
    _emit(args, human, to_jsonable(issue))
    return EXIT_OK


# ---------------------------------------------------------------------------
# search
# ---------------------------------------------------------------------------


def _build_index(store: EventStore, embedding_backend_name: str, data_dir: Path):
    backend = get_embedding_backend(embedding_backend_name)
    index = build_index(backend, store.all_events())
    try:
        index.save(_index_path(data_dir))
    except OSError:
        pass  # the index is a cache; a write failure here is not fatal
    return index, backend


def cmd_search(args: argparse.Namespace) -> int:
    data_dir = Path(args.data_dir)
    store = _open_store(data_dir)
    try:
        issue = _load_issue(data_dir)
        index, _backend = _build_index(store, args.embedding_backend, data_dir)
        candidates = retrieve_candidates(store, index, issue, limit=args.limit)
    finally:
        pass
    events = {e.id: e for e in store.get_events([c.event_id for c in candidates])}
    store.close()

    if args.json:
        print(json.dumps([to_jsonable(c) for c in candidates], indent=2))
        return EXIT_OK

    print(f"{len(candidates)} candidate(s) for issue: {issue.description[:70]!r}")
    print(f"{'rank':>5}  {'bm25':>8}  {'vector':>8}  {'fused':>8}  event_id            body")
    for c in candidates[:args.limit]:
        ev = events.get(c.event_id)
        preview = (ev.body.replace("\n", " ")[:60] if ev else "")
        bm25 = f"{c.bm25_score:.3f}" if c.bm25_score is not None else "-"
        vec = f"{c.vector_score:.3f}" if c.vector_score is not None else "-"
        print(f"{c.rank:>5}  {bm25:>8}  {vec:>8}  {c.fused_score:>8.4f}  {c.event_id}  {preview}")
    return EXIT_OK


# ---------------------------------------------------------------------------
# judge
# ---------------------------------------------------------------------------


def cmd_judge(args: argparse.Namespace) -> int:
    data_dir = Path(args.data_dir)
    store = _open_store(data_dir)
    issue = _load_issue(data_dir)
    index, embedding_backend = _build_index(store, args.embedding_backend, data_dir)
    candidates = retrieve_candidates(store, index, issue, limit=args.limit)
    windows = expand_windows(store, candidates)
    backend = _build_backend(args.backend, args)

    judgments, failures = judge_with_expansion(
        backend, store, issue, windows,
        rounds=args.promote_rounds, max_retries=args.max_retries,
    )
    store.save_judgments(judgments)
    _save_meta(
        data_dir,
        judge_backend=backend.name,
        embedding_backend=embedding_backend.name,
        candidates_considered=len(candidates),
        events_judged=len(judgments),
    )
    store.close()

    summary = {
        "judged": len(judgments),
        "failures": len(failures),
        "failure_ids": [f.event_id for f in failures],
        "backend": backend.name,
    }
    if args.json:
        print(json.dumps({
            **summary,
            "judgments": [to_jsonable(j) for j in judgments],
        }, indent=2))
    else:
        print(f"Judged {len(judgments)} message(s) with backend {backend.name!r}.")
        if failures:
            print(
                f"{len(failures)} message(s) FAILED to judge and need human "
                "review (never treated as irrelevant): "
                + ", ".join(f.event_id for f in failures[:10])
                + (" ..." if len(failures) > 10 else "")
            )
        else:
            print("No judging failures.")
    return EXIT_OPERATIONAL if failures else EXIT_OK


# ---------------------------------------------------------------------------
# calibrate
# ---------------------------------------------------------------------------


def _render_window_lines(issue: Issue, window) -> list[str]:
    from exhibit_a.judge.judge import build_prompt
    return build_prompt(issue, window).split("\n")


def cmd_calibrate(args: argparse.Namespace) -> int:
    data_dir = Path(args.data_dir)
    store = _open_store(data_dir)
    issue = _load_issue(data_dir)
    judgments = store.load_judgments()
    if not judgments:
        store.close()
        raise _OperationalError(
            "no judgments in the store. Run 'exhibit-a judge' first."
        )

    sample = stratified_sample(judgments, n=args.n, seed=args.seed)
    session = LabelingSession(store, sample)

    if args.label:
        for pair in args.label:
            if "=" not in pair:
                store.close()
                raise _UsageError(
                    f"--label must be EVENT_ID=yes|no, got {pair!r}"
                )
            event_id, value = pair.split("=", 1)
            value = value.strip().lower()
            if value not in ("yes", "no"):
                store.close()
                raise _UsageError(
                    f"--label value must be 'yes' or 'no', got {value!r} "
                    f"for {event_id}"
                )
            session.record(event_id.strip(), value == "yes")
    else:
        total = session.total
        while session.remaining > 0:
            window = session.next_unlabeled()
            if window is None:
                break
            index = total - session.remaining + 1
            lines = _render_window_lines(issue, window)
            print()
            print(format_labeling_prompt(lines, index=index, total=total))
            while True:
                try:
                    answer = input("Relevant? [y/n/skip]: ").strip().lower()
                except EOFError:
                    answer = "skip"
                if answer in ("y", "yes"):
                    session.record(window.focus.id, True)
                    break
                if answer in ("n", "no"):
                    session.record(window.focus.id, False)
                    break
                if answer in ("s", "skip"):
                    session.skip(window.focus.id)
                    break
                print("Please answer y, n, or skip.")

    labels = session.labels()
    if not labels:
        store.close()
        raise _OperationalError(
            "no labels were recorded; calibration needs at least one."
        )

    summary: CalibrationSummary = summarize_calibration(
        judgments, labels, sample, target_recall=args.target_recall,
    )
    _save_calibration(data_dir, summary.result)
    store.close()

    if args.json:
        print(json.dumps(to_jsonable(summary.result), indent=2))
    else:
        print(render_calibration_text(summary))
    return EXIT_OK


# ---------------------------------------------------------------------------
# incidents
# ---------------------------------------------------------------------------


def cmd_incidents(args: argparse.Namespace) -> int:
    data_dir = Path(args.data_dir)
    store = _open_store(data_dir)
    issue = _load_issue(data_dir)
    judgments = store.load_judgments()
    if not judgments:
        store.close()
        raise _OperationalError(
            "no judgments in the store. Run 'exhibit-a judge' first."
        )

    threshold = args.threshold
    if threshold is None:
        calibration = _load_calibration(data_dir)
        threshold = calibration.chosen_threshold if calibration is not None else 0.5

    selected_ids = selected_event_ids(judgments, threshold)
    if not selected_ids:
        store.close()
        raise _OperationalError(
            f"no messages scored >= {threshold:.2f}; nothing to cluster into "
            "incidents. Lower --threshold or re-run judge."
        )
    events = store.get_events(selected_ids)
    incidents = segment_incidents(events, gap_hours=args.gap_hours)

    if args.propose_labels:
        backend = _build_backend(args.backend, args)
        incidents = propose_incident_labels(backend, issue, incidents, store)

    _save_incidents(data_dir, incidents, threshold=threshold, gap_hours=args.gap_hours)
    store.close()

    if args.json:
        print(json.dumps({
            "threshold": threshold,
            "gap_hours": args.gap_hours,
            "incidents": [to_jsonable(inc) for inc in incidents],
        }, indent=2))
    else:
        print(
            f"{len(incidents)} incident(s) from {len(selected_ids)} selected "
            f"message(s) at threshold {threshold:.2f} (gap {args.gap_hours:.0f}h)."
        )
        for inc in incidents:
            print(
                f"  {format_incident_heading(inc):40s}  "
                f"{inc.start.date()} .. {inc.end.date()}  "
                f"{len(inc.event_ids)} message(s)  "
                f"participants: {', '.join(inc.participants) or '(none)'}"
            )
    return EXIT_OK


# ---------------------------------------------------------------------------
# exhibit
# ---------------------------------------------------------------------------


def cmd_exhibit(args: argparse.Namespace) -> int:
    data_dir = Path(args.data_dir)
    store = _open_store(data_dir)
    issue = _load_issue(data_dir)
    incidents, incidents_threshold, _gap_hours = _load_incidents(data_dir)
    calibration = _load_calibration(data_dir)
    meta = _load_meta(data_dir)

    threshold = args.threshold if args.threshold is not None else incidents_threshold
    title = args.title or f"{TOOL_NAME} Exhibit - {issue.name}"
    generated_at = datetime.now(timezone.utc)
    coverage = build_coverage(store, generated_at=generated_at)

    exhibit_obj = assemble_exhibit(
        store, issue, incidents,
        threshold=threshold,
        judge_backend=meta.get("judge_backend", "unknown"),
        embedding_backend=meta.get("embedding_backend", "unknown"),
        calibration=calibration,
        coverage=coverage,
        title=title,
        generated_at=generated_at,
        candidates_considered=meta.get("candidates_considered"),
        events_judged=meta.get("events_judged"),
    )

    out_path = Path(args.out)
    render_pdf(exhibit_obj, out_path)
    if args.text:
        out_path.with_suffix(".txt").write_text(render_exhibit_text(exhibit_obj))
    if args.json_export:
        out_path.with_suffix(".json").write_text(render_exhibit_json(exhibit_obj))
    store.close()

    manifest = exhibit_obj.manifest
    if args.json:
        print(json.dumps(to_jsonable(exhibit_obj), indent=2))
    else:
        print(f"Wrote {out_path} ({len(exhibit_obj.entries)} entries, "
              f"{len(exhibit_obj.incidents)} incidents)")
        print(f"Threshold: {manifest.threshold:.3f}   "
              f"Judge backend: {manifest.judge_backend}   "
              f"Embedding backend: {manifest.embedding_backend}")
        if manifest.calibration_sample_size is not None:
            print(
                f"Measured on {manifest.calibration_sample_size} labeled "
                f"message(s): recall {manifest.recall_at_threshold:.3f} "
                f"(CI {manifest.recall_ci.low:.3f}-{manifest.recall_ci.high:.3f}), "
                f"precision {manifest.precision_at_threshold:.3f} "
                f"(CI {manifest.precision_ci.low:.3f}-{manifest.precision_ci.high:.3f})"
            )
        else:
            print("NOT CALIBRATED: no hand-labeled sample behind this exhibit.")
        print(f"Coverage gaps in ingested archive: {manifest.coverage_gap_count}")
        print()
        print(NON_COMPLETENESS_STATEMENT)  # printed verbatim: rule 2 forbids paraphrase
    return EXIT_OK


# ---------------------------------------------------------------------------
# verify
# ---------------------------------------------------------------------------


def cmd_verify(args: argparse.Namespace) -> int:
    data_dir = Path(args.data_dir)
    store = _open_store(data_dir)
    report = verify_exhibit(Path(args.manifest), store)
    store.close()

    if args.json:
        print(json.dumps(dataclasses.asdict(report), indent=2))
    else:
        print(f"Entries checked: {report.entries_checked}")
        print(f"PDF present: {report.pdf_present}   "
              f"PDF hash matches: {report.pdf_sha256_matches}")
        print(f"Non-completeness statement verbatim: {report.manifest_statement_ok}")
        if report.failures:
            print(f"{len(report.failures)} FAILURE(S):")
            for failure in report.failures:
                print(f"  entry {failure.entry_number} ({failure.event_id}): "
                      f"{failure.reason}")
        print("VERIFY: " + ("PASS" if report.ok else "FAIL"))
    return EXIT_OK if report.ok else EXIT_OPERATIONAL


# ---------------------------------------------------------------------------
# coverage
# ---------------------------------------------------------------------------


def cmd_coverage(args: argparse.Namespace) -> int:
    data_dir = Path(args.data_dir)
    store = _open_store(data_dir)
    generated_at = datetime.now(timezone.utc)
    coverage = build_coverage(store, min_gap_days=args.min_gap_days, generated_at=generated_at)
    store.close()

    if args.json:
        print(json.dumps(to_jsonable(coverage), indent=2))
    else:
        print(f"Total events in store: {coverage.total_events}")
        print(f"Sources ({len(coverage.sources)}):")
        for src in coverage.sources:
            print(
                f"  {src.source_file}  ({src.source_kind.value})  "
                f"{src.first_event.date()} .. {src.last_event.date()}  "
                f"{src.event_count} event(s)"
            )
        print(f"Gaps > {coverage.min_gap_days:.0f} day(s): {len(coverage.gaps)}")
        for gap in coverage.gaps:
            print(f"  {gap.start.date()} .. {gap.end.date()}  ({gap.days:.0f} days)")
        print()
        for line in coverage.unknowns:
            print(_wrap("- " + line))
    return EXIT_OK


# ---------------------------------------------------------------------------
# demo
# ---------------------------------------------------------------------------


def _find_corpus_root() -> Path:
    here = Path(__file__).resolve()
    for parent in here.parents:
        candidate = parent / "tests" / "fixtures" / "corpus"
        if candidate.exists():
            return candidate
    raise _OperationalError(
        "cannot find the bundled demo corpus (tests/fixtures/corpus); "
        "the demo command only works from a checkout of the exhibit-a "
        "repository"
    )


def cmd_demo(args: argparse.Namespace) -> int:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from tests.corpus_fixture import load_corpus

    corpus_root = _find_corpus_root()
    corpus = load_corpus(corpus_root)

    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    data_dir = out_dir / "data"

    print(f"{TOOL_NAME} {TOOL_VERSION} -- demo run on the bundled corpus")
    print("=" * 78)

    store = _open_store(data_dir, must_exist=False)
    total_inserted = 0
    for path, kind in (
        (corpus.wa_landlord_path, SourceKind.WHATSAPP),
        (corpus.wa_family_path, SourceKind.WHATSAPP),
        (corpus.mbox_path, SourceKind.EMAIL_MBOX),
        (corpus.csv_path, SourceKind.GENERIC_CSV),
        (corpus.photos_dir, SourceKind.PHOTO_EXIF),
    ):
        events = list(iter_source(
            path, kind=kind, default_tz=corpus.default_tz,
            self_name=corpus.self_name,
            self_addrs=frozenset({corpus.self_email}),
        ))
        stats = store.insert_events(events)
        total_inserted += stats.inserted
        print(f"ingest  {path.name:32s}  inserted {stats.inserted:5d}  "
              f"deduplicated {stats.deduplicated}")
    print(f"Store now holds {store.count()} event(s).")
    print()

    issue = Issue(
        description=corpus.issue_description, name="demo",
        seed_event_ids=corpus.seed_ids,
    )
    _save_issue(data_dir, issue)
    print(f"Issue: {issue.description}")
    print()

    embedding_backend = get_embedding_backend("offline")
    index = build_index(embedding_backend, store.all_events())
    limit = max(DEFAULT_CANDIDATE_LIMIT, 400)
    candidates = retrieve_candidates(store, index, issue, limit=limit)
    windows = expand_windows(store, candidates)
    print(f"Retrieval: {len(candidates)} candidate(s) out of "
          f"{store.count()} total events (embedding backend: "
          f"{embedding_backend.name}, a deterministic offline hashing "
          "n-gram vectorizer -- a weaker stand-in for a real embedding "
          "model; see README).")

    backend = DeterministicKeywordBackend()
    print()
    print(
        "JUDGING BACKEND: this demo scores relevance with "
        f"{backend.name!r}, a deterministic KEYWORD HEURISTIC -- NOT a "
        "language model. It counts word overlap between your issue "
        "description and each message; it has no understanding of meaning. "
        "Point --backend at a local Ollama model ('exhibit-a judge "
        "--backend ollama') for real judging."
    )
    judgments, failures = judge_with_expansion(
        backend, store, issue, windows, rounds=2,
    )
    store.save_judgments(judgments)
    print(f"Judged {len(judgments)} message(s); {len(failures)} failure(s).")

    sample = stratified_sample(judgments, n=40, seed=7)
    session = LabelingSession(store, sample)
    print()
    print(
        f"CALIBRATION: in real use, a human hand-labels these "
        f"{len(sample.event_ids)} sampled messages here, in the terminal, "
        "one at a time, with full thread context and no visibility into "
        "the model's score. This demo instead labels them from the "
        "bundled corpus's ground truth (tests/fixtures/corpus/"
        "ground_truth.json) so the whole pipeline runs unattended -- that "
        "is a demo shortcut, not something the real tool ever does on "
        "your archive."
    )
    for event_id in sample.event_ids:
        session.record(event_id, event_id in corpus.relevant_ids,
                        note="ground-truth label (demo)")
    labels = session.labels()

    summary = summarize_calibration(judgments, labels, sample, target_recall=0.90)
    _save_calibration(data_dir, summary.result)
    print()
    print(render_calibration_text(summary))

    threshold = summary.result.chosen_threshold
    selected_ids = selected_event_ids(judgments, threshold)
    events = store.get_events(selected_ids)
    incidents = segment_incidents(events, gap_hours=DEFAULT_GAP_HOURS)
    _save_incidents(data_dir, incidents, threshold=threshold, gap_hours=DEFAULT_GAP_HOURS)
    _save_meta(
        data_dir, judge_backend=backend.name,
        embedding_backend=embedding_backend.name,
        candidates_considered=len(candidates), events_judged=len(judgments),
    )

    generated_at = datetime.now(timezone.utc)
    coverage = build_coverage(store, generated_at=generated_at)
    _write_json(out_dir / "coverage.json", to_jsonable(coverage))

    exhibit_obj = assemble_exhibit(
        store, issue, incidents,
        threshold=threshold, judge_backend=backend.name,
        embedding_backend=embedding_backend.name, calibration=summary.result,
        coverage=coverage, title=f"{TOOL_NAME} Exhibit - Demo",
        generated_at=generated_at, candidates_considered=len(candidates),
        events_judged=len(judgments),
    )
    out_pdf = out_dir / "exhibit.pdf"
    render_pdf(exhibit_obj, out_pdf)
    out_pdf.with_suffix(".txt").write_text(render_exhibit_text(exhibit_obj))
    out_pdf.with_suffix(".json").write_text(render_exhibit_json(exhibit_obj))

    manifest_path = _find_sidecar(out_pdf)
    report = verify_exhibit(manifest_path, store)

    print()
    print("=" * 78)
    print("RESULT")
    print("=" * 78)
    print(f"Ingested:            {store.count()} event(s), 2022-09-05 .. 2025-08-10 span")
    print(f"Candidates retrieved: {len(candidates)}")
    print(f"Messages judged:      {len(judgments)}")
    print(f"Incidents found:      {len(incidents)}")
    print(f"Threshold chosen:     {threshold:.2f}  ({summary.result.policy})")
    print(
        f"Measured recall:      {summary.result.recall_at_chosen:.3f} "
        f"(95% CI {summary.result.recall_ci.low:.3f}-"
        f"{summary.result.recall_ci.high:.3f}) on "
        f"{summary.result.sample_size} hand-labeled messages"
    )
    print(
        f"Measured precision:   {summary.result.precision_at_chosen:.3f} "
        f"(95% CI {summary.result.precision_ci.low:.3f}-"
        f"{summary.result.precision_ci.high:.3f})"
    )
    print(f"Exhibit entries:      {len(exhibit_obj.entries)}")
    print(f"Coverage gaps found:  {len(coverage.gaps)}")
    for gap in coverage.gaps:
        print(f"  gap: {gap.start.date()} .. {gap.end.date()} ({gap.days:.0f} days) "
              "-- the tool cannot know whether messages existed then")
    print(f"Wrote: {out_pdf}, {manifest_path.name}, "
          f"{out_pdf.with_suffix('.txt').name}, {out_pdf.with_suffix('.json').name}, "
          "coverage.json")
    print(f"Verification: {'PASS' if report.ok else 'FAIL'} "
          f"({report.entries_checked} entries checked, "
          f"{len(report.failures)} failure(s))")
    print()
    print(NON_COMPLETENESS_STATEMENT)  # printed verbatim: rule 2 forbids paraphrase
    store.close()

    if args.json:
        print(json.dumps({
            "total_events": exhibit_obj.manifest.total_events_in_store,
            "candidates_considered": len(candidates),
            "events_judged": len(judgments),
            "incidents": len(incidents),
            "entries": len(exhibit_obj.entries),
            "threshold": threshold,
            "recall": summary.result.recall_at_chosen,
            "precision": summary.result.precision_at_chosen,
            "coverage_gaps": len(coverage.gaps),
            "verify_ok": report.ok,
            "non_completeness_statement": NON_COMPLETENESS_STATEMENT,
        }, indent=2))

    return EXIT_OK if report.ok else EXIT_OPERATIONAL


def _find_sidecar(pdf_path: Path) -> Path:
    try:
        from exhibit_a.exhibit.render_pdf import sidecar_path
        return sidecar_path(pdf_path)
    except ImportError:
        return pdf_path.with_name(pdf_path.name + ".manifest.json")


# ---------------------------------------------------------------------------
# argparse wiring
# ---------------------------------------------------------------------------


def _common_parser() -> argparse.ArgumentParser:
    """``--data-dir``/``--json``, shared by the top-level parser and every
    subparser so both work before OR after the subcommand name (``exhibit-a
    --json search`` and ``exhibit-a search --json`` are equivalent).

    The default is ``argparse.SUPPRESS`` here rather than a real value: when
    a subcommand runs, argparse parses its remaining args into a *new*
    namespace and copies every attribute from it onto the shared one --
    including ones the user never typed, at their default value. A real
    default at this level would silently overwrite a value already set by
    the top-level parser (or vice versa) depending on where the flag was
    passed. Suppressing means "not typed here" leaves nothing to copy, and
    :func:`main` resolves the actual default once, after parsing.
    """
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument(
        "--data-dir", default=argparse.SUPPRESS, metavar="PATH",
        help="working directory holding the event store and run state "
             "(default: ./data)",
    )
    common.add_argument(
        "--json", action="store_true", default=argparse.SUPPRESS,
        help="machine-readable JSON on stdout instead of human text",
    )
    return common


def build_parser() -> argparse.ArgumentParser:
    common = _common_parser()
    parser = argparse.ArgumentParser(
        prog="exhibit-a",
        description=(f"{TOOL_NAME}: issue-scoped evidence selection over "
                     "your own message archive. Offline. The model selects; "
                     "the code copies."),
        formatter_class=argparse.RawDescriptionHelpFormatter,
        parents=[common],
    )
    parser.add_argument("--version", action="version",
                        version=f"{TOOL_NAME} {TOOL_VERSION}")
    sub = parser.add_subparsers(dest="command", metavar="COMMAND")

    # ingest
    p = sub.add_parser("ingest", help="import one or more source files/folders",
                        parents=[common])
    p.add_argument("paths", nargs="+", metavar="PATH")
    p.add_argument("--kind", choices=("auto", *_KIND_MAP), default="auto")
    p.add_argument("--tz", default="UTC", metavar="ZONE",
                    help="IANA zone used for exports with no embedded offset "
                         "(WhatsApp, photos with no OffsetTimeOriginal)")
    p.add_argument("--self-name", default="Me", metavar="NAME")
    p.add_argument("--self-addr", action="append", metavar="ADDR",
                    help="an email address that is you (repeatable); used "
                         "by the mbox connector to mark sender_is_user")
    p.set_defaults(func=cmd_ingest)

    # issue
    p_issue = sub.add_parser("issue", help="set or show the issue description",
                              parents=[common])
    issue_sub = p_issue.add_subparsers(dest="issue_command", metavar="ACTION")
    p_set = issue_sub.add_parser("set", help="describe the issue in plain words",
                                  parents=[common])
    p_set.add_argument("description")
    p_set.add_argument("--name", default="issue")
    p_set.add_argument("--seed", action="append", metavar="EVENT_ID",
                        help="an event id known to be relevant (repeatable)")
    p_set.add_argument("--from", dest="date_from", default=None, metavar="DATE")
    p_set.add_argument("--to", dest="date_to", default=None, metavar="DATE")
    p_set.set_defaults(func=cmd_issue_set)
    p_show = issue_sub.add_parser("show", help="print the current issue",
                                   parents=[common])
    p_show.set_defaults(func=cmd_issue_show)
    p_issue.set_defaults(func=None, _issue_parser=p_issue)

    # search
    p = sub.add_parser("search", help="preview retrieval candidates (no judging)",
                        parents=[common])
    p.add_argument("--limit", type=int, default=DEFAULT_CANDIDATE_LIMIT)
    p.add_argument("--embedding-backend", default="offline",
                    choices=("offline", "sentence-transformers"))
    p.set_defaults(func=cmd_search)

    # judge
    p = sub.add_parser("judge", help="run the relevance pass and persist judgments",
                        parents=[common])
    p.add_argument("--backend", default="keyword",
                    help="'keyword' (deterministic, no model), 'ollama' "
                         "(local model over loopback), or 'scripted:FILE' "
                         "(a JSON file of canned responses, for tests)")
    p.add_argument("--limit", type=int, default=DEFAULT_CANDIDATE_LIMIT)
    p.add_argument("--promote-rounds", type=int, default=1)
    p.add_argument("--max-retries", type=int, default=1)
    p.add_argument("--embedding-backend", default="offline",
                    choices=("offline", "sentence-transformers"))
    p.add_argument("--ollama-base-url", default="http://127.0.0.1:11434")
    p.add_argument("--ollama-model", default="llama3.1:8b")
    p.add_argument("--ollama-timeout", type=float, default=120.0)
    p.set_defaults(func=cmd_judge)

    # calibrate
    p = sub.add_parser("calibrate", help="hand-label a stratified sample and choose a threshold",
                        parents=[common])
    p.add_argument("--n", type=int, default=40)
    p.add_argument("--seed", type=int, default=7)
    p.add_argument("--target-recall", type=float, default=0.90)
    p.add_argument("--label", action="append", metavar="EVENT_ID=yes|no",
                    help="non-interactive: supply a label directly "
                         "(repeatable). With no --label args, calibrate "
                         "runs an interactive y/n/skip loop over stdin.")
    p.set_defaults(func=cmd_calibrate)

    # incidents
    p = sub.add_parser("incidents", help="cluster selected messages into incidents",
                        parents=[common])
    p.add_argument("--threshold", type=float, default=None,
                    help="default: the calibrated threshold if 'calibrate' "
                         "has run, else 0.5")
    p.add_argument("--gap-hours", type=float, default=DEFAULT_GAP_HOURS)
    p.add_argument("--propose-labels", action="store_true")
    p.add_argument("--backend", default="keyword",
                    help="backend for --propose-labels (see 'judge --backend')")
    p.add_argument("--ollama-base-url", default="http://127.0.0.1:11434")
    p.add_argument("--ollama-model", default="llama3.1:8b")
    p.add_argument("--ollama-timeout", type=float, default=120.0)
    p.set_defaults(func=cmd_incidents)

    # exhibit
    p = sub.add_parser("exhibit", help="render the exhibit PDF (and sidecar)",
                        parents=[common])
    p.add_argument("--out", required=True, metavar="PATH.pdf")
    p.add_argument("--threshold", type=float, default=None)
    p.add_argument("--title", default=None)
    p.add_argument("--text", action="store_true",
                    help="also write a plain-text export next to the PDF")
    p.add_argument("--json-export", action="store_true",
                    help="also write a JSON export next to the PDF")
    p.set_defaults(func=cmd_exhibit)

    # verify
    p = sub.add_parser("verify", help="re-derive an exhibit from the store",
                        parents=[common])
    p.add_argument("--manifest", required=True, metavar="PATH")
    p.set_defaults(func=cmd_verify)

    # coverage
    p = sub.add_parser("coverage", help="report ingested date ranges and gaps",
                        parents=[common])
    p.add_argument("--min-gap-days", type=float, default=14.0)
    p.set_defaults(func=cmd_coverage)

    # demo
    p = sub.add_parser("demo", help="run the whole pipeline on the bundled corpus",
                        parents=[common])
    p.add_argument("--out", default="./demo-out", metavar="DIR")
    p.set_defaults(func=cmd_demo)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    # --data-dir/--json are SUPPRESS-defaulted on every parser (see
    # _common_parser) so they can appear before or after the subcommand
    # without one position's default clobbering the other's value; resolve
    # the real defaults here, once, now that parsing is done.
    args.data_dir = getattr(args, "data_dir", "./data")
    args.json = getattr(args, "json", False)

    if not args.command:
        parser.print_help()
        return EXIT_USAGE

    if args.command == "issue" and not getattr(args, "issue_command", None):
        args._issue_parser.print_help()
        return EXIT_USAGE

    try:
        return args.func(args)
    except _OperationalError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return EXIT_OPERATIONAL
    except _UsageError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return EXIT_USAGE
    except (ConnectorError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return EXIT_OPERATIONAL


if __name__ == "__main__":
    sys.exit(main())
