"""M1 -- connectors: every source normalized into one local event store.

Five readers ship in this build:

===================  ==========================================  ==================
source               entry point                                 thread id
===================  ==========================================  ==================
WhatsApp export      :func:`iter_whatsapp`                       ``whatsapp:<slug>``
Email (mbox)         :func:`iter_mbox`                           ``email:<slug>``
Generic CSV          :func:`iter_generic_csv`                    the CSV's own column
iMessage chat.db     :func:`iter_imessage`                       ``imessage:<chat id>``
Photos (EXIF)        :func:`iter_photos`                         ``photos:camera-roll``
===================  ==========================================  ==================

Every reader yields :class:`~exhibit_a.types.Event` objects built with
``Event.create``, which derives the content hash and id. Two rules bind this
package:

* **Bodies are verbatim.** No connector strips, trims, normalizes,
  re-encodes, spell-corrects or otherwise touches the text that becomes
  ``Event.body``. What the export said is what the exhibit will quote.
* **A gap is reported, never filled.** When a record cannot be represented
  honestly -- a photo with no capture time, an email with no date, an
  iMessage body that will not decode -- the connector skips or empties it and
  counts it in :class:`ParseStats`. Nothing is invented.

Nothing in this package opens a network socket.
"""
from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

from exhibit_a.types import Event, SourceKind

from .base import (
    ConnectorError,
    ParseStats,
    canonical_email_sender,
    detect_source_kind,
    email_thread_id,
    guess_media_type,
    normalize_subject,
    require_dir,
    require_file,
    slugify,
)
from .csvfile import REQUIRED_COLUMNS, iter_generic_csv
from .imessage import (
    APPLE_EPOCH_OFFSET_S,
    CHAT_DB_LOCATION_HINT,
    REQUIRED_TABLES,
    apple_epoch_to_datetime,
    extract_attributed_body_text,
    iter_imessage,
)
from .mbox import QuotedSplit, decode_header_value, iter_mbox, split_quoted_reply
from .photos import (
    PHOTO_SUFFIXES,
    PHOTO_THREAD_ID,
    ExifDatetime,
    iter_photos,
    read_exif_datetime,
)
from .whatsapp import (
    MEDIA_OMITTED_RE,
    body_was_edited,
    iter_whatsapp,
    whatsapp_attachments,
    whatsapp_thread_id,
)

__all__ = [
    # errors and shared helpers
    "ConnectorError",
    "ParseStats",
    "slugify",
    "normalize_subject",
    "email_thread_id",
    "canonical_email_sender",
    "guess_media_type",
    "require_file",
    "require_dir",
    "detect_source_kind",
    # connectors
    "iter_whatsapp",
    "iter_mbox",
    "iter_generic_csv",
    "iter_imessage",
    "iter_photos",
    "iter_source",
    # WhatsApp helpers
    "whatsapp_thread_id",
    "whatsapp_attachments",
    "body_was_edited",
    "MEDIA_OMITTED_RE",
    # mbox helpers
    "decode_header_value",
    "split_quoted_reply",
    "QuotedSplit",
    # csv helpers
    "REQUIRED_COLUMNS",
    # imessage helpers
    "extract_attributed_body_text",
    "apple_epoch_to_datetime",
    "APPLE_EPOCH_OFFSET_S",
    "REQUIRED_TABLES",
    "CHAT_DB_LOCATION_HINT",
    # photo helpers
    "read_exif_datetime",
    "ExifDatetime",
    "PHOTO_THREAD_ID",
    "PHOTO_SUFFIXES",
]


def iter_source(
    path: Path,
    *,
    kind: SourceKind | None = None,
    default_tz: str = "UTC",
    self_name: str = "Me",
    self_addrs: frozenset[str] = frozenset(),
    stats: ParseStats | None = None,
) -> Iterator[Event]:
    """Dispatch one path to the right connector (the CLI's ``--kind auto``).

    ``kind=None`` infers the kind from the path with
    :func:`detect_source_kind`, which looks at names and extensions only --
    an explicit ``kind`` always wins. Parameters that a given connector does
    not use are ignored, so a caller ingesting a mixed folder can pass one
    set of options for everything.
    """
    path = Path(path)
    resolved = kind if kind is not None else detect_source_kind(path)
    if resolved is SourceKind.WHATSAPP:
        return iter_whatsapp(
            path, default_tz=default_tz, self_name=self_name, stats=stats
        )
    if resolved is SourceKind.EMAIL_MBOX:
        return iter_mbox(path, self_addrs=self_addrs, stats=stats)
    if resolved is SourceKind.GENERIC_CSV:
        return iter_generic_csv(path, stats=stats)
    if resolved is SourceKind.IMESSAGE:
        return iter_imessage(path, self_name=self_name, stats=stats)
    if resolved is SourceKind.PHOTO_EXIF:
        directory = path if path.is_dir() else path.parent
        return iter_photos(
            directory, default_tz=default_tz, self_name=self_name, stats=stats
        )
    raise ConnectorError(
        f"no connector for source kind {resolved.value!r} (path {path}); "
        "this build ships whatsapp, email_mbox, generic_csv, imessage and "
        "photo_exif readers"
    )
