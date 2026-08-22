"""Photo EXIF connector: a timestamped photo is evidence.

A photo of the mold on the bathroom ceiling, taken at 09:13:27 on the morning
it was first reported, corroborates the message sent at 09:12:03. This
connector turns each JPEG into an :class:`Event` with an EMPTY body -- the
tool has no business describing what is in a picture, and a model-written
caption in an evidence block would violate rule 1 outright. The photo file
itself is carried as an :class:`~exhibit_a.types.Attachment`.

Implementation: a dependency-free walk of the JPEG marker segments to the
APP1 (0xFFE1) ``Exif\\0\\0`` payload, then the TIFF structure inside it:
IFD0 -> ExifIFDPointer (0x8769) -> DateTimeOriginal (0x9003) and
OffsetTimeOriginal (0x9011). Little- and big-endian TIFF are both handled.

* ``DateTimeOriginal`` is when the shutter fired -- not file mtime, which any
  copy operation rewrites, and not ``DateTime`` (0x0132), which editing tools
  update. Only 0x9003 is read, so a file whose original-capture time is
  absent is REPORTED as unreadable rather than silently backfilled from a
  weaker tag.
* When ``OffsetTimeOriginal`` is absent (very common: most cameras never
  wrote it before EXIF 2.31) the wall-clock time is localized with
  ``default_tz`` and the assumption is counted as
  ``exif_offset_assumed_from_default_tz``.
* A file with no EXIF, no APP1, a truncated segment, or a malformed IFD is
  SKIPPED and counted -- never a crash, and never an event with a made-up
  time. Cameras and phones produce broken EXIF constantly, and one bad file
  in a folder of 4,000 must not take the ingest down.

Deliberately no third-party imaging dependency: the product's declared
dependency set does not include Pillow, and this walk reads exactly the two
tags the product needs.
"""
from __future__ import annotations

import struct
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from exhibit_a.types import Attachment, Event, SourceKind

from .base import ConnectorError, ParseStats, require_dir

__all__ = [
    "iter_photos",
    "read_exif_datetime",
    "ExifDatetime",
    "PHOTO_THREAD_ID",
    "PHOTO_SUFFIXES",
]

PHOTO_THREAD_ID = "photos:camera-roll"
PHOTO_SUFFIXES = (".jpg", ".jpeg")

_TAG_EXIF_IFD = 0x8769
_TAG_DATETIME_ORIGINAL = 0x9003
_TAG_OFFSET_TIME_ORIGINAL = 0x9011
#: Markers that carry no length field and must be stepped over as 2 bytes.
_STANDALONE_MARKERS = frozenset({0x01, *range(0xD0, 0xD8)})


class _ExifError(ValueError):
    """Internal: this file has no usable EXIF capture time."""


@dataclass(frozen=True, slots=True)
class ExifDatetime:
    """A photo's capture time plus how its zone was determined."""

    timestamp: datetime
    offset_from_exif: bool


def _find_app1_tiff(data: bytes) -> bytes:
    """Return the TIFF payload of the ``Exif\\0\\0`` APP1 segment."""
    if data[:2] != b"\xff\xd8":
        raise _ExifError("not a JPEG (missing SOI marker)")
    i = 2
    while i + 4 <= len(data):
        if data[i] != 0xFF:
            raise _ExifError(f"malformed JPEG segment structure at byte {i}")
        marker = data[i + 1]
        while marker == 0xFF and i + 1 < len(data):  # fill bytes
            i += 1
            marker = data[i + 1] if i + 1 < len(data) else 0
        if marker in (0xD8, *_STANDALONE_MARKERS):
            i += 2
            continue
        if marker in (0xD9, 0xDA):  # end of image / start of scan
            break
        (seg_len,) = struct.unpack(">H", data[i + 2 : i + 4])
        if seg_len < 2 or i + 2 + seg_len > len(data):
            raise _ExifError(f"truncated JPEG segment at byte {i}")
        segment = data[i + 4 : i + 2 + seg_len]
        if marker == 0xE1 and segment[:6] == b"Exif\x00\x00":
            return segment[6:]
        i += 2 + seg_len
    raise _ExifError("no EXIF APP1 segment")


def _read_ifd(
    tiff: bytes, endian: str, offset: int
) -> dict[int, tuple[int, int, int]]:
    if offset < 0 or offset + 2 > len(tiff):
        raise _ExifError("EXIF IFD offset outside the APP1 segment")
    (count,) = struct.unpack(endian + "H", tiff[offset : offset + 2])
    entries: dict[int, tuple[int, int, int]] = {}
    for k in range(count):
        base = offset + 2 + 12 * k
        if base + 12 > len(tiff):
            raise _ExifError("EXIF IFD is truncated")
        tag, typ, n, value = struct.unpack(endian + "HHII", tiff[base : base + 12])
        entries[tag] = (typ, n, value)
    return entries


def _read_ascii(tiff: bytes, endian: str, entry: tuple[int, int, int]) -> str:
    _typ, n, value = entry
    if n > 4:
        if value + n > len(tiff):
            raise _ExifError("EXIF ASCII value outside the APP1 segment")
        raw = tiff[value : value + n]
    else:
        raw = struct.pack(endian + "I", value)[:n]
    try:
        return raw.rstrip(b"\x00").decode("ascii")
    except UnicodeDecodeError as exc:
        raise _ExifError(f"EXIF ASCII value is not ASCII: {exc}") from exc


def read_exif_datetime(data: bytes, *, default_tz: ZoneInfo) -> ExifDatetime:
    """Capture time of a JPEG from EXIF ``DateTimeOriginal``.

    Raises :class:`ValueError` (``_ExifError``) when the file carries no
    usable capture time. Callers in this module turn that into a counted skip.
    """
    tiff = _find_app1_tiff(data)
    if len(tiff) < 8:
        raise _ExifError("EXIF APP1 segment is too short to hold a TIFF header")
    if tiff[:2] == b"II":
        endian = "<"
    elif tiff[:2] == b"MM":
        endian = ">"
    else:
        raise _ExifError("EXIF TIFF header has no byte-order marker")
    (ifd0_offset,) = struct.unpack(endian + "I", tiff[4:8])
    ifd0 = _read_ifd(tiff, endian, ifd0_offset)
    if _TAG_EXIF_IFD not in ifd0:
        raise _ExifError("no Exif IFD pointer (tag 0x8769)")
    exif_ifd = _read_ifd(tiff, endian, ifd0[_TAG_EXIF_IFD][2])
    if _TAG_DATETIME_ORIGINAL not in exif_ifd:
        raise _ExifError("no DateTimeOriginal (tag 0x9003)")
    raw_dt = _read_ascii(tiff, endian, exif_ifd[_TAG_DATETIME_ORIGINAL])
    try:
        naive = datetime.strptime(raw_dt, "%Y:%m:%d %H:%M:%S")
    except ValueError as exc:
        raise _ExifError(
            f"DateTimeOriginal {raw_dt!r} is not in EXIF 'YYYY:MM:DD HH:MM:SS' "
            f"form: {exc}"
        ) from exc
    if _TAG_OFFSET_TIME_ORIGINAL in exif_ifd:
        raw_off = _read_ascii(tiff, endian, exif_ifd[_TAG_OFFSET_TIME_ORIGINAL])
        try:
            sign = -1 if raw_off[0] == "-" else 1
            hours, minutes = int(raw_off[1:3]), int(raw_off[4:6])
        except (IndexError, ValueError) as exc:
            raise _ExifError(
                f"OffsetTimeOriginal {raw_off!r} is not in '+HH:MM' form"
            ) from exc
        tzinfo = timezone(sign * timedelta(hours=hours, minutes=minutes))
        return ExifDatetime(naive.replace(tzinfo=tzinfo), True)
    return ExifDatetime(naive.replace(tzinfo=default_tz), False)


def iter_photos(
    dir_path: Path,
    *,
    default_tz: str,
    self_name: str,
    stats: ParseStats | None = None,
) -> Iterator[Event]:
    """Yield one :class:`Event` per JPEG in ``dir_path`` that has EXIF
    ``DateTimeOriginal``. Files without it are skipped and counted."""
    dir_path = require_dir(Path(dir_path), what="photo directory")
    try:
        tz = ZoneInfo(default_tz)
    except (ZoneInfoNotFoundError, ValueError) as exc:
        raise ConnectorError(
            f"unknown time zone {default_tz!r} for photo directory "
            f"{dir_path}: {exc}"
        ) from exc
    paths = sorted(
        (p for p in dir_path.iterdir()
         if p.is_file() and p.suffix.lower() in PHOTO_SUFFIXES),
        key=lambda p: p.name,
    )
    for path in paths:
        try:
            data = path.read_bytes()
        except OSError as exc:
            if stats is not None:
                stats.skip("unreadable_file", f"{path}: {exc}")
            continue
        try:
            exif = read_exif_datetime(data, default_tz=tz)
        except ValueError as exc:
            if stats is not None:
                stats.skip("no_exif_datetime", f"{path}: {exc}")
            continue
        if stats is not None:
            stats.records_read += 1
            if not exif.offset_from_exif:
                stats.note(
                    "exif_offset_assumed_from_default_tz", f"{path}: {default_tz}"
                )
        yield Event.create(
            source_kind=SourceKind.PHOTO_EXIF,
            source_file=str(path),
            source_row_ref=path.name,
            thread_id=PHOTO_THREAD_ID,
            sender=self_name,
            sender_is_user=True,
            timestamp=exif.timestamp,
            body="",
            attachments=(
                Attachment(
                    filename=path.name,
                    media_type="image/jpeg",
                    source_ref=str(path),
                    size_bytes=len(data),
                ),
            ),
        )
