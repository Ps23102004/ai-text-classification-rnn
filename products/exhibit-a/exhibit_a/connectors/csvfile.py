"""Generic CSV connector -- the escape hatch for any source we do not parse.

Header (exact, first row):

    timestamp,thread_id,sender,is_me,body

* ``timestamp`` -- ISO 8601 **with a UTC offset**. A naive timestamp raises
  :class:`ConnectorError` naming the file and row: an evidence timestamp with
  a guessed zone is worse than a refusal, because a two-hour error can put a
  message on the wrong side of a court-relevant deadline.
* ``thread_id`` -- used verbatim as the event's thread id (this connector
  does not invent a namespace prefix; the exporter chose the id).
* ``is_me`` -- ``1``/``true``/``yes`` (case-insensitive) marks the user's own
  messages; anything else is False.
* ``body`` -- verbatim, including embedded newlines from quoted CSV fields.

``source_row_ref`` is ``row=<n>`` with ``n = 1`` for the first DATA row (the
header is not counted), so the reference points at what a spreadsheet user
would call row 2.
"""
from __future__ import annotations

import csv
from collections.abc import Iterator
from datetime import datetime
from pathlib import Path

from exhibit_a.types import Event, SourceKind

from .base import ConnectorError, ParseStats, require_file

__all__ = ["iter_generic_csv", "REQUIRED_COLUMNS"]

REQUIRED_COLUMNS: tuple[str, ...] = (
    "timestamp",
    "thread_id",
    "sender",
    "is_me",
    "body",
)

_TRUE_VALUES = frozenset({"1", "true", "yes", "y"})


def iter_generic_csv(
    path: Path, *, stats: ParseStats | None = None
) -> Iterator[Event]:
    """Yield one :class:`Event` per data row of a generic CSV export."""
    path = require_file(Path(path), what="CSV export")
    # csv.field_size_limit is left at its default: a body larger than the
    # default limit is a sign of a malformed file, and the error names it.
    with path.open("r", encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle)
        if reader.fieldnames is None:
            raise ConnectorError(f"CSV export {path} is empty (no header row)")
        missing = [c for c in REQUIRED_COLUMNS if c not in reader.fieldnames]
        if missing:
            raise ConnectorError(
                f"CSV export {path} is missing required column(s) "
                f"{', '.join(missing)}; the header must be "
                f"{','.join(REQUIRED_COLUMNS)} (found: "
                f"{','.join(reader.fieldnames)})"
            )
        source_file = str(path)
        for row_number, row in enumerate(reader, start=1):
            raw_ts = row.get("timestamp") or ""
            try:
                ts = datetime.fromisoformat(raw_ts)
            except ValueError as exc:
                raise ConnectorError(
                    f"CSV export {path} row {row_number}: timestamp "
                    f"{raw_ts!r} is not ISO 8601 ({exc})"
                ) from exc
            if ts.tzinfo is None or ts.tzinfo.utcoffset(ts) is None:
                raise ConnectorError(
                    f"CSV export {path} row {row_number}: timestamp "
                    f"{raw_ts!r} has no UTC offset. Evidence timestamps must "
                    "carry their zone; add an offset such as -04:00 (or "
                    "Z for UTC) to every row."
                )
            thread_id = row.get("thread_id") or ""
            if not thread_id:
                raise ConnectorError(
                    f"CSV export {path} row {row_number}: thread_id is empty"
                )
            body = row.get("body")
            if body is None:
                body = ""
            if stats is not None:
                stats.records_read += 1
            yield Event.create(
                source_kind=SourceKind.GENERIC_CSV,
                source_file=source_file,
                source_row_ref=f"row={row_number}",
                thread_id=thread_id,
                sender=row.get("sender") or "",
                sender_is_user=(row.get("is_me") or "").strip().lower()
                in _TRUE_VALUES,
                timestamp=ts,
                body=body,
            )
