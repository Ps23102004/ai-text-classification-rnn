"""iMessage ``chat.db`` reader, written against the real macOS/iOS schema.

Where the file lives
--------------------
On macOS: ``~/Library/Messages/chat.db`` (plus ``chat.db-wal`` and
``chat.db-shm``, which must be copied alongside it or recent messages will be
missing). Full Disk Access is required to read it. From an iPhone backup it
is the file whose domain is ``HomeDomain`` and relative path
``Library/SMS/sms.db``, stored in the backup under a hashed name. The
database is opened READ-ONLY here; this tool never writes to a user's
evidence.

Schema used (only these columns are read)::

    handle (ROWID, id, service)
    chat (ROWID, guid, chat_identifier, display_name)
    message (ROWID, guid, text, handle_id, date, is_from_me, attributedBody)
    chat_message_join (chat_id, message_id)

``chat_handle_join`` is part of the real schema but is not needed for
per-message attribution: ``message.handle_id`` points directly at the
counterparty.

Timestamps
----------
``message.date`` is on the **Apple/Core Data epoch**, 2001-01-01T00:00:00Z,
which is 978307200 seconds after the Unix epoch. macOS 10.13 and later store
NANOSECONDS; earlier versions store SECONDS. Both appear in real archives
(and in one database, if it has been migrated). The unit is decided per row:
a magnitude above 1e12 is nanoseconds, below is seconds. Events come out as
timezone-aware UTC; the user's local zone is a presentation concern, and
unlike a WhatsApp text export this source records a true instant.

``is_from_me``
--------------
1 means the user sent it: the sender becomes ``self_name`` (default ``"Me"``,
matching the SPEC thread conventions) and ``sender_is_user`` is True. 0 means
it was received and the sender is ``handle.id`` -- a phone number in E.164
form or an Apple ID email. A NULL handle on a received message (it happens in
group chats after a participant is removed) yields the empty sender.

``attributedBody``
------------------
Since roughly macOS Ventura, ``message.text`` is frequently NULL and the real
text lives in ``message.attributedBody``: an ``NSAttributedString`` serialized
with the NeXT *typedstream* format. :func:`extract_attributed_body_text` does
a best-effort extraction -- see its docstring for exactly what it can and
cannot do. Every recovery and every failure is counted in
:class:`ParseStats`, so a user is never left thinking a chat was empty when
it was merely unreadable.
"""
from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from datetime import datetime, timezone
from pathlib import Path

from exhibit_a.types import Event, SourceKind

from .base import ConnectorError, ParseStats

__all__ = [
    "iter_imessage",
    "extract_attributed_body_text",
    "apple_epoch_to_datetime",
    "APPLE_EPOCH_OFFSET_S",
    "REQUIRED_TABLES",
    "CHAT_DB_LOCATION_HINT",
]

#: Seconds between the Unix epoch and the Apple/Core Data epoch (2001-01-01Z).
APPLE_EPOCH_OFFSET_S = 978_307_200

#: Above this magnitude, ``message.date`` is nanoseconds rather than seconds.
#: 1e12 seconds after 2001 is the year 33658; 1e12 nanoseconds is 2001-01-01
#: plus 16 minutes. No real message can be ambiguous.
_NANOSECOND_THRESHOLD = 1e12

REQUIRED_TABLES: tuple[str, ...] = (
    "message",
    "handle",
    "chat",
    "chat_message_join",
)

CHAT_DB_LOCATION_HINT = (
    "On macOS the iMessage database is ~/Library/Messages/chat.db (copy "
    "chat.db-wal and chat.db-shm next to it, and grant Full Disk Access to "
    "the terminal, or the newest messages will be missing). From an iPhone "
    "backup it is Library/SMS/sms.db in the HomeDomain."
)

_QUERY = """
SELECT m.ROWID          AS message_rowid,
       m.guid           AS message_guid,
       m.text           AS text,
       m.attributedBody AS attributed_body,
       m.date           AS date,
       m.is_from_me     AS is_from_me,
       h.id             AS handle_id,
       c.ROWID          AS chat_rowid,
       c.chat_identifier AS chat_identifier
FROM message m
JOIN chat_message_join cmj ON cmj.message_id = m.ROWID
JOIN chat c ON c.ROWID = cmj.chat_id
LEFT JOIN handle h ON h.ROWID = m.handle_id
ORDER BY m.date, m.ROWID, c.ROWID
"""


def apple_epoch_to_datetime(value: int | float) -> datetime:
    """Convert an Apple-epoch ``message.date`` to timezone-aware UTC.

    Accepts both the nanosecond form (macOS 10.13+) and the legacy second
    form, deciding per value by magnitude.
    """
    seconds = (
        value / 1_000_000_000 if abs(value) > _NANOSECOND_THRESHOLD else float(value)
    )
    return datetime.fromtimestamp(seconds + APPLE_EPOCH_OFFSET_S, tz=timezone.utc)


def extract_attributed_body_text(blob: object) -> str | None:
    """Best-effort message text from an ``attributedBody`` typedstream blob.

    HOW IT WORKS. The blob is an ``NSAttributedString`` archived in the NeXT
    *typedstream* format (it begins ``\\x04\\x0bstreamtyped``). The backing
    string is written as an inline string right after the ``NSString`` class
    name: a ``+`` (0x2B) marker, then a length, then UTF-8 bytes. Lengths
    below 128 are a single byte; longer ones use the typedstream integer
    markers 0x81 (2-byte little-endian) and 0x82 (4-byte little-endian).
    This function finds that first string and decodes it with STRICT UTF-8.

    WHAT IT CANNOT DO -- read this before relying on it:

    * It is a **heuristic over a reverse-engineered format**, not a
      typedstream decoder. It does not build the object graph, so it cannot
      tell the message string from some other string an unusual archive
      happens to place first.
    * It recovers only the plain characters. Attribute runs (link ranges,
      mention spans, message-effect metadata) are discarded -- they are not
      message text.
    * It returns ``None`` rather than guessing whenever the layout does not
      match or the bytes are not valid UTF-8. A partially decoded body would
      be an altered evidence body, which rule 1 forbids; a ``None`` becomes a
      counted, reported gap instead.
    * Attachment-only messages contain U+FFFC OBJECT REPLACEMENT CHARACTER
      and little else. That is the true content and is returned verbatim.

    When this returns ``None`` the caller stores an empty body and counts the
    row, so the message still appears in the archive with its correct
    timestamp and sender -- visibly empty rather than invisibly absent.
    """
    if blob is None:
        return None
    if isinstance(blob, memoryview):
        blob = blob.tobytes()
    if isinstance(blob, str):
        blob = blob.encode("utf-8", errors="strict")
    if not isinstance(blob, (bytes, bytearray)):
        return None
    data = bytes(blob)
    marker = data.find(b"NSString")
    if marker == -1:
        return None
    i = marker + len(b"NSString")
    limit = min(len(data), i + 64)
    while i < limit and data[i] != 0x2B:
        i += 1
    if i >= limit:
        return None
    i += 1  # step over '+'
    if i >= len(data):
        return None
    length_byte = data[i]
    i += 1
    if length_byte == 0x81:
        if i + 2 > len(data):
            return None
        length = int.from_bytes(data[i : i + 2], "little")
        i += 2
    elif length_byte == 0x82:
        if i + 4 > len(data):
            return None
        length = int.from_bytes(data[i : i + 4], "little")
        i += 4
    elif length_byte >= 0x80:
        return None  # an encoding this heuristic does not claim to understand
    else:
        length = length_byte
    if length == 0 or i + length > len(data):
        return None
    try:
        return data[i : i + length].decode("utf-8", errors="strict")
    except UnicodeDecodeError:
        return None


def _missing_tables(conn: sqlite3.Connection) -> list[str]:
    rows = conn.execute(
        "SELECT name FROM sqlite_master WHERE type IN ('table', 'view')"
    ).fetchall()
    present = {row[0] for row in rows}
    return [name for name in REQUIRED_TABLES if name not in present]


def iter_imessage(
    db_path: Path,
    *,
    self_name: str = "Me",
    read_attributed_body: bool = True,
    stats: ParseStats | None = None,
) -> Iterator[Event]:
    """Yield one :class:`Event` per (message, chat) row of an iMessage
    ``chat.db``.

    A message that belongs to more than one chat yields one event per chat:
    the thread is part of an event's identity, and the same text in two
    conversations is two pieces of evidence.

    Raises :class:`ConnectorError` -- naming the path and saying where a
    chat.db normally lives -- when the file is missing, is not a database, or
    lacks the expected tables.
    """
    db_path = Path(db_path)
    if not db_path.exists():
        raise ConnectorError(
            f"iMessage database not found: {db_path}. {CHAT_DB_LOCATION_HINT}"
        )
    if db_path.is_dir():
        raise ConnectorError(
            f"iMessage database path is a directory: {db_path}. "
            f"Point at the chat.db file itself. {CHAT_DB_LOCATION_HINT}"
        )
    uri = db_path.resolve().as_uri() + "?mode=ro"
    try:
        conn = sqlite3.connect(uri, uri=True)
    except sqlite3.Error as exc:
        raise ConnectorError(
            f"cannot open iMessage database {db_path}: {exc}. "
            f"{CHAT_DB_LOCATION_HINT}"
        ) from exc
    conn.row_factory = sqlite3.Row
    source_file = str(db_path)
    try:
        try:
            missing = _missing_tables(conn)
        except sqlite3.DatabaseError as exc:
            raise ConnectorError(
                f"{db_path} is not a readable SQLite database: {exc}. "
                f"{CHAT_DB_LOCATION_HINT}"
            ) from exc
        if missing:
            raise ConnectorError(
                f"{db_path} does not look like an iMessage chat.db: missing "
                f"table(s) {', '.join(missing)} (expected "
                f"{', '.join(REQUIRED_TABLES)}). {CHAT_DB_LOCATION_HINT}"
            )
        try:
            cursor = conn.execute(_QUERY)
        except sqlite3.DatabaseError as exc:
            raise ConnectorError(
                f"cannot query iMessage database {db_path}: {exc}. "
                f"{CHAT_DB_LOCATION_HINT}"
            ) from exc
        for row in cursor:
            row_ref = f"rowid={row['message_rowid']};guid={row['message_guid'] or ''}"
            raw_date = row["date"]
            if raw_date is None:
                if stats is not None:
                    stats.skip("imessage_null_date", f"{db_path} {row_ref}")
                continue
            try:
                ts = apple_epoch_to_datetime(raw_date)
            except (TypeError, ValueError, OverflowError, OSError) as exc:
                if stats is not None:
                    stats.skip(
                        "imessage_bad_date", f"{db_path} {row_ref}: {raw_date!r} {exc}"
                    )
                continue
            is_from_me = bool(row["is_from_me"])
            body = row["text"]
            if body is None:
                recovered = (
                    extract_attributed_body_text(row["attributed_body"])
                    if read_attributed_body
                    else None
                )
                if recovered is None:
                    body = ""
                    if stats is not None:
                        stats.note("imessage_body_unrecoverable", row_ref)
                else:
                    body = recovered
                    if stats is not None:
                        stats.note("imessage_body_from_attributed_body", row_ref)
            chat_identifier = row["chat_identifier"] or f"chat-{row['chat_rowid']}"
            if is_from_me:
                sender = self_name
            else:
                sender = row["handle_id"] or ""
            if stats is not None:
                stats.records_read += 1
            yield Event.create(
                source_kind=SourceKind.IMESSAGE,
                source_file=source_file,
                source_row_ref=row_ref,
                thread_id="imessage:" + chat_identifier,
                sender=sender,
                sender_is_user=is_from_me,
                timestamp=ts,
                body=body,
            )
    finally:
        conn.close()
