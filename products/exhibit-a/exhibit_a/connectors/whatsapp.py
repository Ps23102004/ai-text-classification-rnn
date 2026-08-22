"""WhatsApp ``_chat.txt`` / ``<Chat name>.txt`` export reader.

WhatsApp has no single export format. What actually arrives on a user's disk
varies by platform, locale and app version, and this parser handles the
variants that occur in practice:

* **iOS** ``[4/8/24, 9:12:03<U+202F>AM] Priya Sharma: text`` -- square
  brackets, seconds, a 12-hour clock, and a NARROW NO-BREAK SPACE (U+202F)
  rather than an ordinary space before ``AM``/``PM``. iOS also emits
  LEFT-TO-RIGHT MARK (U+200E) at the start of lines that carry attachments.
* **Android** ``9/5/22, 18:02 - Anita Sharma: text`` -- no brackets, a
  hyphen separator, minute precision, usually a 24-hour clock.
* Mixed variants: brackets with a 24-hour clock, hyphens with a 12-hour
  clock, ``a.m.``/``p.m.`` spellings, seconds present or absent, and
  U+00A0 instead of U+202F.

Other real-format facts handled here:

* **Multi-line bodies.** Any line that is not a new timestamped header is a
  continuation of the previous message and is appended with ``"\\n"``.
* **System lines** (``... created group "Sharma Fam"``, ``... added Rohan``,
  the end-to-end-encryption notice) have no ``"Sender: "`` part and get
  ``sender == ""``.
* **Attachment placeholders** -- iOS ``<attached: NAME>`` and Android
  ``NAME (file attached)`` -- stay in the body verbatim AND surface as
  :class:`~exhibit_a.types.Attachment` metadata.
* **``<Media omitted>``** (and its localized siblings ``image omitted``,
  ``audio omitted``, ...) means the export was taken WITHOUT media. There is
  no filename to attach, so no Attachment is produced; the placeholder stays
  in the body and the occurrence is counted in :class:`ParseStats` so the
  user can be told that this chat was exported without media.
* **Edited messages.** WhatsApp appends ``<This message was edited>`` to the
  body of an edited message. That marker is part of the message text as
  exported and is kept verbatim -- it is evidence that the message was
  edited, which is exactly the sort of thing a dispute turns on.
  :func:`body_was_edited` recognizes it without touching the body.

**Verbatim guarantee.** Only three things are removed from a raw line: the
trailing newline, the header itself (timestamp, separator, ``Sender: ``), and
leading U+200E/U+200F/U+FEFF marks that sit *before* the ``[`` of a header.
A U+200E that begins the message text (as in
``<U+200E>[4/8/24, ...] Priya Sharma: <U+200E><attached: ...>``) is inside
the record and is kept. Nothing else is stripped, normalized or corrected.

**Known limitation** (inherited from the format, shared with the normative
reference parser in ``tests/fixtures/make_corpus.py``): a system line whose
text happens to contain ``": "`` -- for example a locale where the group
subject change reads ``You changed the subject to: "Trip"`` -- is parsed as
if the text before ``": "`` were a sender name. The Android format offers no
way to distinguish that case from a real message, and guessing would mean
inventing structure the export does not contain.
"""
from __future__ import annotations

import re
from collections.abc import Iterator
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from exhibit_a.types import Attachment, Event, SourceKind

from .base import ConnectorError, ParseStats, guess_media_type, require_file, slugify

__all__ = [
    "iter_whatsapp",
    "whatsapp_thread_id",
    "whatsapp_attachments",
    "body_was_edited",
    "MEDIA_OMITTED_RE",
]

# Line marks WhatsApp/iOS puts before the opening bracket of a header line.
_LINE_MARKS = "‎‏﻿"

# Space-ish characters that may sit between the clock and AM/PM.
_AMPM_SPACE = "[   ]?"
_AMPM = r"(?:([AaPp])\.?[Mm]\.?)"

#: ``[M/D/YY, H:MM(:SS)?( AM|PM)?] rest`` -- iOS and bracketed variants.
WA_BRACKET_RE = re.compile(
    r"^\[(\d{1,2})/(\d{1,2})/(\d{2,4}), "
    r"(\d{1,2}):(\d{2})(?::(\d{2}))?" + _AMPM_SPACE + _AMPM + r"?\] (.*)$"
)

#: ``M/D/YY, H:MM(:SS)?( AM|PM)? - rest`` -- Android and dash variants.
WA_DASH_RE = re.compile(
    r"^(\d{1,2})/(\d{1,2})/(\d{2,4}), "
    r"(\d{1,2}):(\d{2})(?::(\d{2}))?" + _AMPM_SPACE + _AMPM + r"? - (.*)$"
)

#: iOS attachment placeholder: ``<attached: 00000041-PHOTO-...jpg>``.
_IOS_ATTACHED_RE = re.compile(r"<attached:\s*([^>\n]+?)\s*>")
#: Android attachment placeholder: ``IMG-20240408-WA0001.jpg (file attached)``.
_ANDROID_ATTACHED_RE = re.compile(
    r"(?m)^‎?([^\n‎][^\n]*?) \(file attached\)$"
)
#: Media-free export placeholder. No filename exists, so no Attachment.
MEDIA_OMITTED_RE = re.compile(
    r"<Media omitted>|\b(?:image|video|audio|sticker|GIF|document|Contact card)"
    r" omitted\b",
    re.IGNORECASE,
)

#: Marker WhatsApp appends to the body of an edited message.
_EDITED_MARKERS = ("<This message was edited>",)


def body_was_edited(body: str) -> bool:
    """True when the exported body carries WhatsApp's edited-message marker.

    Does not modify the body: the marker is part of the exported text and
    stays in the evidence.
    """
    return any(marker in body for marker in _EDITED_MARKERS)


def whatsapp_attachments(body: str, *, source_ref: str = "") -> tuple[Attachment, ...]:
    """Attachment metadata implied by placeholders inside ``body``.

    Recognizes both the iOS ``<attached: NAME>`` and Android
    ``NAME (file attached)`` forms. Returns ``()`` for ``<Media omitted>``,
    which names no file. The body is not modified; attachments are not part
    of the content hash.
    """
    names: list[str] = []
    for match in _IOS_ATTACHED_RE.finditer(body):
        names.append(match.group(1))
    for match in _ANDROID_ATTACHED_RE.finditer(body):
        names.append(match.group(1))
    out: list[Attachment] = []
    seen: set[str] = set()
    for name in names:
        if not name or name in seen:
            continue
        seen.add(name)
        out.append(
            Attachment(
                filename=name,
                media_type=guess_media_type(name),
                source_ref=source_ref,
            )
        )
    return tuple(out)


def whatsapp_thread_id(path: Path, chat_key: str | None = None) -> str:
    """``whatsapp:<slug>``.

    The chat key is the parent directory name for an iOS ``_chat.txt`` export
    (iOS names the folder after the chat and the file always ``_chat.txt``),
    otherwise the file stem (Android names the file after the chat).
    """
    if chat_key is None:
        chat_key = path.parent.name if path.name == "_chat.txt" else path.stem
    slug = slugify(chat_key)
    if not slug:
        raise ConnectorError(
            f"cannot derive a WhatsApp thread id from {path}: the chat name "
            f"{chat_key!r} slugifies to an empty string; pass chat_key "
            "explicitly"
        )
    return "whatsapp:" + slug


def _wa_year(y: int) -> int:
    """WhatsApp writes 2-digit years; 24 means 2024."""
    return y + 2000 if y < 100 else y


def _detect_day_first(path: Path) -> bool:
    """Whether this export writes D/M/YY rather than M/D/YY.

    WhatsApp follows the exporting phone's locale. The two orders are
    indistinguishable for a single line like ``5/6/24``, but a whole file is
    not ambiguous: if any header's FIRST component exceeds 12 it cannot be a
    month, so the file is day-first. Scanning the file settles it
    deterministically instead of guessing per line (a per-line guess would
    silently produce two different date orders inside one exhibit).
    """
    saw_first_gt_12 = False
    saw_second_gt_12 = False
    with path.open("r", encoding="utf-8", errors="strict") as handle:
        for line in handle:
            stripped = line.rstrip("\n").lstrip(_LINE_MARKS)
            match = WA_BRACKET_RE.match(stripped) or WA_DASH_RE.match(stripped)
            if match is None:
                continue
            first, second = int(match.group(1)), int(match.group(2))
            saw_first_gt_12 |= first > 12
            saw_second_gt_12 |= second > 12
    if saw_first_gt_12 and saw_second_gt_12:
        raise ConnectorError(
            f"{path}: date fields are inconsistent -- some lines have a first "
            "component > 12 and others a second component > 12, so the export "
            "is neither purely M/D/YY nor D/M/YY. Refusing to guess "
            "timestamps for evidence."
        )
    return saw_first_gt_12


def _parse_header(
    stripped: str, *, tz: ZoneInfo, day_first: bool
) -> tuple[datetime, str] | None:
    """Parse a header line into ``(timestamp, rest)``, or ``None``."""
    match = WA_BRACKET_RE.match(stripped)
    if match is None:
        match = WA_DASH_RE.match(stripped)
    if match is None:
        return None
    a, b, y, hh, mm, ss, ampm, rest = match.groups()
    day, month = (int(a), int(b)) if day_first else (int(b), int(a))
    hour = int(hh)
    if ampm is not None:
        hour = hour % 12 + (12 if ampm.lower() == "p" else 0)
    ts = datetime(
        _wa_year(int(y)),
        month,
        day,
        hour,
        int(mm),
        int(ss) if ss is not None else 0,
        tzinfo=tz,
    )
    return ts, rest


def iter_whatsapp(
    path: Path,
    *,
    default_tz: str,
    self_name: str,
    chat_key: str | None = None,
    stats: ParseStats | None = None,
) -> Iterator[Event]:
    """Yield one :class:`Event` per message in a WhatsApp text export.

    ``default_tz`` is required because WhatsApp exports carry wall-clock time
    with no zone at all; the timestamps are localized into that zone and the
    assumption is recorded in the coverage report's unknowns.

    ``stats`` is optional and additive: pass a :class:`ParseStats` to collect
    counts of media-free placeholders and edited messages.
    """
    path = require_file(Path(path), what="WhatsApp export")
    try:
        tz = ZoneInfo(default_tz)
    except (ZoneInfoNotFoundError, ValueError) as exc:
        raise ConnectorError(
            f"unknown time zone {default_tz!r} for WhatsApp export {path}: {exc}"
        ) from exc
    thread_id = whatsapp_thread_id(path, chat_key)
    day_first = _detect_day_first(path)
    source_file = str(path)

    pending_ts: datetime | None = None
    pending_sender = ""
    pending_body = ""
    pending_line = 0
    saw_any_header = False

    def build() -> Event:
        assert pending_ts is not None
        row_ref = f"line={pending_line}"
        if stats is not None:
            stats.records_read += 1
            if MEDIA_OMITTED_RE.search(pending_body):
                stats.note("media_omitted_placeholder", row_ref)
            if body_was_edited(pending_body):
                stats.note("edited_message", row_ref)
        return Event.create(
            source_kind=SourceKind.WHATSAPP,
            source_file=source_file,
            source_row_ref=row_ref,
            thread_id=thread_id,
            sender=pending_sender,
            sender_is_user=pending_sender == self_name,
            timestamp=pending_ts,
            body=pending_body,
            attachments=whatsapp_attachments(
                pending_body, source_ref=f"{source_file}:{row_ref}"
            ),
        )

    with path.open("r", encoding="utf-8", errors="strict") as handle:
        for lineno, line in enumerate(handle, start=1):
            raw = line.rstrip("\n")
            parsed = _parse_header(
                raw.lstrip(_LINE_MARKS), tz=tz, day_first=day_first
            )
            if parsed is None:
                if pending_ts is not None:
                    # Continuation of the previous message. The raw line is
                    # appended unmodified (leading marks included): inside a
                    # multi-line body those characters are content.
                    pending_body += "\n" + raw
                elif raw and stats is not None and not saw_any_header:
                    stats.note("preamble_line_before_first_message", f"line={lineno}")
                continue
            saw_any_header = True
            if pending_ts is not None:
                yield build()
            ts, rest = parsed
            if ": " in rest:
                sender, body = rest.split(": ", 1)
            else:
                # System/join/notice line: WhatsApp writes no sender for these.
                sender, body = "", rest
            pending_ts, pending_sender, pending_body, pending_line = (
                ts,
                sender,
                body,
                lineno,
            )
    if pending_ts is not None:
        yield build()
    elif stats is not None:
        stats.files_skipped += 1
        stats.notes.append(
            f"no WhatsApp messages parsed from {path}"
        )
