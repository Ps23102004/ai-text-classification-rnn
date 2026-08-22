"""The event store: SQLite schema, ingestion, search, and integrity checks.

This module is the evidence chain's backbone. Two things make it trustworthy:

1. ``verify_integrity`` re-reads every row from disk and recomputes its
   content hash from the stored fields, the same way ``types.Event.create``
   computed it originally. If a single character in a stored body drifts
   from what was ingested, this method finds it. Nothing here trusts a
   cached ``Event`` object -- every check goes back to the database.
2. Identity is ``content_hash`` (see ``types.compute_content_hash``), not
   ``source_file``/``source_row_ref``. Re-ingesting the same export from a
   different path deduplicates by design; ``insert_events`` counts that
   deduplication precisely so callers know what happened.

Schema notes:
- ``events`` is a normal rowid table keyed by ``id`` (TEXT), with a UNIQUE
  index on ``content_hash``. Timestamps are stored twice: as a UTC ISO
  string (``ts_utc``, fixed-width microseconds so lexicographic order is
  chronological order) for indexing/sorting, and as the original UTC offset
  in seconds (``tz_offset_seconds``) so a reconstructed ``Event`` carries a
  ``timezone(timedelta(seconds=off))`` tzinfo that represents the exact same
  instant as when it was ingested.
- ``event_attachments`` is a child table keyed by ``(event_id, ordinal)``,
  reconstructed into ``Event.attachments`` tuples in ordinal order.
  Attachments are not part of the content hash (see types.py); this table is
  provenance only.
- ``events_fts`` is an external-content FTS5 index over ``body``
  (``content='events', content_rowid='rowid'``), kept in sync by
  INSERT/UPDATE/DELETE triggers so every write path -- not just
  ``insert_events`` -- stays consistent.
- ``judgments`` and ``labels`` are simple keyed tables used by M4/M5/M8;
  they carry no evidentiary weight and are not part of the hash chain.

``stats()`` is additive: SPEC.md's EventStore method table does not list it,
but the M2 task brief asked for a stats summary the coverage report (M6) can
build on. It is a thin, read-only aggregate over the same data ``sources()``
already exposes, so it does not change ingestion or identity semantics.
"""
from __future__ import annotations

import os
import re
import sqlite3
from collections.abc import Iterable, Iterator, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path

from exhibit_a.types import (
    Attachment,
    DecidedBy,
    Event,
    Label,
    RelevanceJudgment,
    SourceCoverage,
    SourceKind,
    ThreadWindow,
    compute_content_hash,
    ensure_aware,
)

SCHEMA_VERSION = 1

_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS events (
    id                TEXT PRIMARY KEY,
    source_kind       TEXT NOT NULL,
    source_file       TEXT NOT NULL,
    source_row_ref    TEXT NOT NULL,
    thread_id         TEXT NOT NULL,
    sender            TEXT NOT NULL,
    sender_is_user    INTEGER NOT NULL,
    ts_utc            TEXT NOT NULL,
    tz_offset_seconds INTEGER NOT NULL,
    body              TEXT NOT NULL,
    content_hash      TEXT NOT NULL
);

CREATE UNIQUE INDEX IF NOT EXISTS idx_events_content_hash
    ON events (content_hash);

CREATE INDEX IF NOT EXISTS idx_events_thread_ts
    ON events (thread_id, ts_utc);

CREATE INDEX IF NOT EXISTS idx_events_ts
    ON events (ts_utc);

CREATE TABLE IF NOT EXISTS event_attachments (
    event_id    TEXT NOT NULL,
    ordinal     INTEGER NOT NULL,
    filename    TEXT NOT NULL,
    media_type  TEXT NOT NULL,
    source_ref  TEXT NOT NULL,
    size_bytes  INTEGER,
    PRIMARY KEY (event_id, ordinal)
);

CREATE VIRTUAL TABLE IF NOT EXISTS events_fts USING fts5(
    body, content='events', content_rowid='rowid'
);

CREATE TRIGGER IF NOT EXISTS events_ai AFTER INSERT ON events BEGIN
    INSERT INTO events_fts(rowid, body) VALUES (new.rowid, new.body);
END;

CREATE TRIGGER IF NOT EXISTS events_ad AFTER DELETE ON events BEGIN
    INSERT INTO events_fts(events_fts, rowid, body)
        VALUES ('delete', old.rowid, old.body);
END;

CREATE TRIGGER IF NOT EXISTS events_au AFTER UPDATE ON events BEGIN
    INSERT INTO events_fts(events_fts, rowid, body)
        VALUES ('delete', old.rowid, old.body);
    INSERT INTO events_fts(rowid, body) VALUES (new.rowid, new.body);
END;

CREATE TABLE IF NOT EXISTS judgments (
    event_id        TEXT PRIMARY KEY,
    score           REAL NOT NULL,
    model_rationale TEXT NOT NULL,
    decided_by      TEXT NOT NULL,
    backend_name    TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS labels (
    event_id   TEXT PRIMARY KEY,
    relevant   INTEGER NOT NULL,
    note       TEXT NOT NULL,
    labeled_at TEXT
);
"""


@dataclass(frozen=True, slots=True)
class InsertStats:
    """Outcome of one ``insert_events`` call."""

    inserted: int
    deduplicated: int


@dataclass(frozen=True, slots=True)
class IntegrityReport:
    """Result of re-deriving every stored event's hash from its fields."""

    events_checked: int
    mismatched_event_ids: tuple[str, ...]

    @property
    def ok(self) -> bool:
        return len(self.mismatched_event_ids) == 0


def _canonical_utc(ts: datetime) -> tuple[str, int]:
    """Return (utc iso string w/ microseconds, original offset seconds)."""
    ensure_aware(ts, what="timestamp")
    offset = ts.utcoffset()
    assert offset is not None
    offset_seconds = int(offset.total_seconds())
    ts_utc = ts.astimezone(timezone.utc).isoformat(timespec="microseconds")
    return ts_utc, offset_seconds


def _reconstruct_timestamp(ts_utc: str, offset_seconds: int) -> datetime:
    """Inverse of ``_canonical_utc``: same instant, original offset tzinfo."""
    utc_dt = datetime.fromisoformat(ts_utc)
    if utc_dt.tzinfo is None:
        utc_dt = utc_dt.replace(tzinfo=timezone.utc)
    return utc_dt.astimezone(timezone(timedelta(seconds=offset_seconds)))


_TOKEN_RE = re.compile(r"\w+", re.UNICODE)


def _fts_query_from_text(raw: str) -> str | None:
    """Build a safe FTS5 MATCH expression from arbitrary user text.

    Every token becomes a quoted phrase (internal ``"`` doubled per SQLite
    string-literal escaping), joined with ``OR``. User text can therefore
    never reach FTS5 as an operator (``NOT``, column filters, ``*`` prefix
    syntax, unbalanced quotes, ...): everything the user typed is treated as
    literal words to search for, never as query syntax. Returns None when
    the text contains no word tokens at all (nothing to search for).
    """
    tokens = _TOKEN_RE.findall(raw)
    if not tokens:
        return None
    parts = ['"' + t.replace('"', '""') + '"' for t in tokens]
    return " OR ".join(parts)


class EventStore:
    """The normalized event archive. Backed by a single SQLite file
    (or ``:memory:`` for tests)."""

    def __init__(self, path: Path | str) -> None:
        self._path = path
        is_memory = str(path) == ":memory:"
        self._conn = sqlite3.connect(str(path))
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA foreign_keys = ON")
        if not is_memory:
            self._chmod_600()
        self.migrate()
        if not is_memory:
            self._chmod_600()

    def _chmod_600(self) -> None:
        p = Path(str(self._path))
        if p.exists():
            os.chmod(p, 0o600)

    def close(self) -> None:
        self._conn.close()

    def __enter__(self) -> "EventStore":
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    # -- schema ------------------------------------------------------

    def migrate(self) -> None:
        """Create/upgrade the schema. Idempotent: a no-op once the store is
        already at ``SCHEMA_VERSION``."""
        current = self._conn.execute("PRAGMA user_version").fetchone()[0]
        if current >= SCHEMA_VERSION:
            return
        with self._conn:
            self._conn.executescript(_SCHEMA_SQL)
            self._conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")

    # -- ingestion -----------------------------------------------------

    def insert_events(self, events: Iterable[Event]) -> InsertStats:
        events_list = list(events)
        before = self.count()
        with self._conn:
            for ev in events_list:
                ts_utc, offset_seconds = _canonical_utc(ev.timestamp)
                self._conn.execute(
                    "INSERT OR IGNORE INTO events "
                    "(id, source_kind, source_file, source_row_ref, "
                    " thread_id, sender, sender_is_user, ts_utc, "
                    " tz_offset_seconds, body, content_hash) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        ev.id,
                        ev.source_kind.value,
                        ev.source_file,
                        ev.source_row_ref,
                        ev.thread_id,
                        ev.sender,
                        1 if ev.sender_is_user else 0,
                        ts_utc,
                        offset_seconds,
                        ev.body,
                        ev.content_hash,
                    ),
                )
                for ordinal, att in enumerate(ev.attachments):
                    self._conn.execute(
                        "INSERT OR IGNORE INTO event_attachments "
                        "(event_id, ordinal, filename, media_type, "
                        " source_ref, size_bytes) VALUES (?, ?, ?, ?, ?, ?)",
                        (
                            ev.id,
                            ordinal,
                            att.filename,
                            att.media_type,
                            att.source_ref,
                            att.size_bytes,
                        ),
                    )
        after = self.count()
        inserted = after - before
        deduplicated = len(events_list) - inserted
        return InsertStats(inserted=inserted, deduplicated=deduplicated)

    # -- reads -----------------------------------------------------------

    def count(self) -> int:
        row = self._conn.execute("SELECT COUNT(*) FROM events").fetchone()
        return int(row[0])

    def _attachments_for(self, event_ids: Sequence[str]) -> dict[str, list[Attachment]]:
        if not event_ids:
            return {}
        placeholders = ",".join("?" for _ in event_ids)
        rows = self._conn.execute(
            f"SELECT event_id, ordinal, filename, media_type, source_ref, "
            f"size_bytes FROM event_attachments WHERE event_id IN "
            f"({placeholders}) ORDER BY event_id, ordinal",
            tuple(event_ids),
        ).fetchall()
        out: dict[str, list[Attachment]] = {}
        for r in rows:
            out.setdefault(r["event_id"], []).append(
                Attachment(
                    filename=r["filename"],
                    media_type=r["media_type"],
                    source_ref=r["source_ref"],
                    size_bytes=r["size_bytes"],
                )
            )
        return out

    def _row_to_event(self, row: sqlite3.Row, attachments: Sequence[Attachment] = ()) -> Event:
        ts = _reconstruct_timestamp(row["ts_utc"], row["tz_offset_seconds"])
        return Event(
            id=row["id"],
            source_kind=SourceKind(row["source_kind"]),
            source_file=row["source_file"],
            source_row_ref=row["source_row_ref"],
            thread_id=row["thread_id"],
            sender=row["sender"],
            sender_is_user=bool(row["sender_is_user"]),
            timestamp=ts,
            body=row["body"],
            content_hash=row["content_hash"],
            attachments=tuple(attachments),
        )

    def _hydrate(self, rows: Sequence[sqlite3.Row]) -> list[Event]:
        ids = [r["id"] for r in rows]
        atts = self._attachments_for(ids)
        return [self._row_to_event(r, atts.get(r["id"], [])) for r in rows]

    def get_event(self, event_id: str) -> Event | None:
        row = self._conn.execute(
            "SELECT * FROM events WHERE id = ?", (event_id,)
        ).fetchone()
        if row is None:
            return None
        return self._hydrate([row])[0]

    def get_events(self, event_ids: Sequence[str]) -> list[Event]:
        ids = list(event_ids)
        if not ids:
            return []
        placeholders = ",".join("?" for _ in ids)
        rows = self._conn.execute(
            f"SELECT * FROM events WHERE id IN ({placeholders})", tuple(ids)
        ).fetchall()
        by_id = {r["id"]: r for r in rows}
        found_rows = [by_id[i] for i in ids if i in by_id]
        return self._hydrate(found_rows)

    def all_events(self) -> Iterator[Event]:
        rows = self._conn.execute(
            "SELECT * FROM events ORDER BY ts_utc ASC, id ASC"
        ).fetchall()
        yield from self._hydrate(rows)

    def thread_events(self, thread_id: str) -> list[Event]:
        rows = self._conn.execute(
            "SELECT * FROM events WHERE thread_id = ? "
            "ORDER BY ts_utc ASC, source_row_ref ASC",
            (thread_id,),
        ).fetchall()
        return self._hydrate(rows)

    def thread_window(
        self, event_id: str, *, before: int = 3, after: int = 3
    ) -> ThreadWindow:
        focus_row = self._conn.execute(
            "SELECT * FROM events WHERE id = ?", (event_id,)
        ).fetchone()
        if focus_row is None:
            raise ValueError(f"no such event: {event_id!r}")
        thread_id = focus_row["thread_id"]
        ordered = self.thread_events(thread_id)
        idx = next(i for i, ev in enumerate(ordered) if ev.id == event_id)
        before_events = tuple(ordered[max(0, idx - before):idx])
        after_events = tuple(ordered[idx + 1: idx + 1 + after])
        return ThreadWindow(
            focus=ordered[idx], before=before_events, after=after_events
        )

    def sources(self) -> list[SourceCoverage]:
        rows = self._conn.execute(
            "SELECT source_file, MIN(source_kind) AS source_kind, "
            "MIN(ts_utc) AS first_ts, MAX(ts_utc) AS last_ts, "
            "COUNT(*) AS cnt FROM events "
            "GROUP BY source_file ORDER BY source_file"
        ).fetchall()
        out = []
        for r in rows:
            first = datetime.fromisoformat(r["first_ts"])
            last = datetime.fromisoformat(r["last_ts"])
            out.append(
                SourceCoverage(
                    source_kind=SourceKind(r["source_kind"]),
                    source_file=r["source_file"],
                    first_event=first,
                    last_event=last,
                    event_count=r["cnt"],
                )
            )
        return out

    def search_bm25(
        self, query: str, *, limit: int = 200
    ) -> list[tuple[str, float]]:
        match_expr = _fts_query_from_text(query)
        if match_expr is None:
            return []
        rows = self._conn.execute(
            "SELECT e.id AS id, -bm25(events_fts) AS score "
            "FROM events_fts JOIN events e ON events_fts.rowid = e.rowid "
            "WHERE events_fts MATCH ? "
            "ORDER BY bm25(events_fts) ASC, e.id ASC LIMIT ?",
            (match_expr, limit),
        ).fetchall()
        return [(r["id"], float(r["score"])) for r in rows]

    # -- integrity ---------------------------------------------------

    def verify_integrity(self) -> IntegrityReport:
        """Re-read every row from disk (never a cached Event) and recompute
        its content hash from the stored fields, exactly as
        ``compute_content_hash`` did at ingest time. Any drift -- a tampered
        body, a hand-edited row -- surfaces here."""
        rows = self._conn.execute(
            "SELECT id, source_kind, thread_id, sender, ts_utc, "
            "tz_offset_seconds, body, content_hash FROM events ORDER BY id"
        ).fetchall()
        mismatched: list[str] = []
        for r in rows:
            ts = _reconstruct_timestamp(r["ts_utc"], r["tz_offset_seconds"])
            recomputed = compute_content_hash(
                SourceKind(r["source_kind"]), r["thread_id"], r["sender"],
                ts, r["body"],
            )
            if recomputed != r["content_hash"]:
                mismatched.append(r["id"])
        return IntegrityReport(
            events_checked=len(rows), mismatched_event_ids=tuple(mismatched)
        )

    # -- judgments / labels persistence (used by M4/M5/M8) --------------

    def save_judgments(self, judgments: Iterable[RelevanceJudgment]) -> None:
        with self._conn:
            for j in judgments:
                self._conn.execute(
                    "INSERT OR REPLACE INTO judgments "
                    "(event_id, score, model_rationale, decided_by, "
                    " backend_name) VALUES (?, ?, ?, ?, ?)",
                    (j.event_id, j.score, j.model_rationale,
                     j.decided_by.value, j.backend_name),
                )

    def load_judgments(self) -> list[RelevanceJudgment]:
        rows = self._conn.execute(
            "SELECT event_id, score, model_rationale, decided_by, "
            "backend_name FROM judgments ORDER BY event_id"
        ).fetchall()
        return [
            RelevanceJudgment(
                event_id=r["event_id"],
                score=r["score"],
                model_rationale=r["model_rationale"],
                decided_by=DecidedBy(r["decided_by"]),
                backend_name=r["backend_name"],
            )
            for r in rows
        ]

    def save_labels(self, labels: Iterable[Label]) -> None:
        with self._conn:
            for lbl in labels:
                labeled_at = (
                    lbl.labeled_at.isoformat() if lbl.labeled_at else None
                )
                self._conn.execute(
                    "INSERT OR REPLACE INTO labels "
                    "(event_id, relevant, note, labeled_at) "
                    "VALUES (?, ?, ?, ?)",
                    (lbl.event_id, 1 if lbl.relevant else 0, lbl.note,
                     labeled_at),
                )

    def load_labels(self) -> list[Label]:
        rows = self._conn.execute(
            "SELECT event_id, relevant, note, labeled_at FROM labels "
            "ORDER BY event_id"
        ).fetchall()
        out = []
        for r in rows:
            labeled_at = (
                datetime.fromisoformat(r["labeled_at"])
                if r["labeled_at"] is not None else None
            )
            out.append(
                Label(
                    event_id=r["event_id"],
                    relevant=bool(r["relevant"]),
                    note=r["note"],
                    labeled_at=labeled_at,
                )
            )
        return out

    # -- stats (additive; not in SPEC.md's method table) -----------------

    def stats(self) -> "StoreStats":
        """Aggregate counts the coverage report (M6) can build on: total
        events, distinct threads, per-source-kind counts, and the overall
        timestamp span. This is a read-only convenience wrapper around the
        same data ``sources()`` exposes -- it adds nothing to the hash chain
        and is not part of SPEC.md's normative EventStore surface."""
        total = self.count()
        threads = self._conn.execute(
            "SELECT COUNT(DISTINCT thread_id) FROM events"
        ).fetchone()[0]
        by_kind_rows = self._conn.execute(
            "SELECT source_kind, COUNT(*) AS cnt FROM events "
            "GROUP BY source_kind"
        ).fetchall()
        by_kind = {r["source_kind"]: int(r["cnt"]) for r in by_kind_rows}
        span_row = self._conn.execute(
            "SELECT MIN(ts_utc) AS lo, MAX(ts_utc) AS hi FROM events"
        ).fetchone()
        earliest = (
            datetime.fromisoformat(span_row["lo"])
            if span_row["lo"] is not None else None
        )
        latest = (
            datetime.fromisoformat(span_row["hi"])
            if span_row["hi"] is not None else None
        )
        return StoreStats(
            total_events=total,
            total_threads=int(threads),
            events_by_source_kind=by_kind,
            earliest_event=earliest,
            latest_event=latest,
        )


@dataclass(frozen=True, slots=True)
class StoreStats:
    """Additive summary (see ``EventStore.stats``). Not part of SPEC.md's
    normative surface; a convenience for M6's coverage report."""

    total_events: int
    total_threads: int
    events_by_source_kind: dict[str, int]
    earliest_event: datetime | None
    latest_event: datetime | None
