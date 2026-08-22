"""Shared plumbing for the M1 connectors.

Design rules that every connector in this package obeys:

1. **Bodies are verbatim.** A connector never calls ``strip()``,
   ``unicodedata.normalize()``, whitespace collapsing, typo correction or any
   other transform on the text that lands in ``Event.body``. Line marks that a
   source format puts *around* a record (a U+200E at the very start of a
   WhatsApp line, the ``\\n`` that terminates it) are framing and are removed
   as part of reading the record; everything inside the record survives
   byte-for-byte. When a format is ambiguous about whether a character is
   framing or content, the connector keeps the character.
2. **Identity comes from :func:`exhibit_a.types.Event.create`.** No connector
   computes a hash or an id by hand.
3. **A connector fails loudly at the file level and quietly at the record
   level.** A missing/unreadable/structurally wrong file raises
   :class:`ConnectorError` naming the path and the problem. A single record
   that cannot be represented (a photo with no EXIF date, an email with no
   parseable date) is skipped, counted in :class:`ParseStats`, and logged --
   never silently dropped and never allowed to abort the other records.

``ParseStats`` exists because "we skipped 3 files" is evidence-relevant: the
CLI reports it and the coverage report is the place a user learns what the
tool could not read.
"""
from __future__ import annotations

import logging
import mimetypes
import re
from dataclasses import dataclass, field
from email.utils import parseaddr
from pathlib import Path

from exhibit_a.types import SourceKind

logger = logging.getLogger("exhibit_a.connectors")

__all__ = [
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
]


class ConnectorError(Exception):
    """Raised when a source file is missing, malformed, or unusable.

    The message must say which file and what is wrong with it: this exception
    is shown verbatim to a non-technical user who is trying to work out why
    their export did not load.
    """


@dataclass
class ParseStats:
    """Mutable per-run counters for records a connector could not represent.

    Deliberately not frozen and deliberately not part of the identity path:
    this is diagnostics, not evidence. Callers pass one in when they want to
    report "read 409 messages, skipped 2 with no Date header".
    """

    records_read: int = 0
    records_skipped: int = 0
    files_skipped: int = 0
    #: reason -> count, e.g. {"no_exif_datetime": 2}
    reasons: dict[str, int] = field(default_factory=dict)
    #: human-readable, order-preserving detail lines (path + reason)
    notes: list[str] = field(default_factory=list)

    def skip(self, reason: str, detail: str = "") -> None:
        """Record one skipped record and log it at WARNING."""
        self.records_skipped += 1
        self.reasons[reason] = self.reasons.get(reason, 0) + 1
        note = f"{reason}: {detail}" if detail else reason
        self.notes.append(note)
        logger.warning("connector skipped a record (%s)", note)

    def note(self, reason: str, detail: str = "") -> None:
        """Record a non-skipping observation (for example, a body recovered
        from an attributedBody blob rather than the text column)."""
        self.reasons[reason] = self.reasons.get(reason, 0) + 1
        if detail:
            self.notes.append(f"{reason}: {detail}")


# ---------------------------------------------------------------------------
# Thread-id helpers (normative: these must agree with the reference parsers in
# tests/fixtures/make_corpus.py, which generated the committed golden ids)
# ---------------------------------------------------------------------------

_SUBJECT_PREFIX_RE = re.compile(r"^(re|fwd|fw)(\[\d+\])?:\s*", re.IGNORECASE)


def slugify(text: str) -> str:
    """Lowercase, collapse every non ``[a-z0-9]`` run to ``-``, trim ``-``."""
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")


def normalize_subject(subject: str) -> str:
    """Strip repeated ``Re:`` / ``Fwd:`` / ``Fw:`` / ``Re[2]:`` prefixes.

    Applied only to thread-id derivation. The Subject header itself is never
    rewritten in any output.
    """
    s = subject.strip()
    while True:
        s2 = _SUBJECT_PREFIX_RE.sub("", s)
        if s2 == s:
            break
        s = s2.strip()
    return s


def email_thread_id(subject: str) -> str:
    """``email:<slug of the reply-prefix-stripped subject>``.

    An empty or punctuation-only subject threads as ``email:no-subject`` so
    that such messages still land in a stable, inspectable thread rather than
    each becoming its own singleton.
    """
    return "email:" + (slugify(normalize_subject(subject)) or "no-subject")


def canonical_email_sender(from_header: str) -> str:
    """``Name <addr>`` when the From header carries a display name, else the
    bare address. This string is part of the content hash, so it must be
    derived exactly this way in every code path."""
    name, addr = parseaddr(from_header)
    return f"{name} <{addr}>" if name else addr


# ---------------------------------------------------------------------------
# Small file helpers
# ---------------------------------------------------------------------------

_EXTRA_MEDIA_TYPES = {
    ".heic": "image/heic",
    ".heif": "image/heif",
    ".webp": "image/webp",
    ".opus": "audio/opus",
    ".caf": "audio/x-caf",
    ".m4a": "audio/mp4",
    ".amr": "audio/amr",
    ".vcf": "text/vcard",
}


def guess_media_type(filename: str) -> str:
    """Best-effort media type from a filename extension.

    Only ever used for :class:`~exhibit_a.types.Attachment` metadata, which is
    excluded from the content hash, so a wrong guess cannot affect identity.
    """
    ext = Path(filename).suffix.lower()
    if ext in _EXTRA_MEDIA_TYPES:
        return _EXTRA_MEDIA_TYPES[ext]
    guessed, _encoding = mimetypes.guess_type(filename)
    return guessed or "application/octet-stream"


def require_file(path: Path, *, what: str) -> Path:
    """Return ``path`` or raise a :class:`ConnectorError` naming it."""
    if not path.exists():
        raise ConnectorError(f"{what} not found: {path}")
    if path.is_dir():
        raise ConnectorError(f"{what} is a directory, expected a file: {path}")
    if not path.is_file():
        raise ConnectorError(f"{what} is not a regular file: {path}")
    return path


def require_dir(path: Path, *, what: str) -> Path:
    """Return ``path`` or raise a :class:`ConnectorError` naming it."""
    if not path.exists():
        raise ConnectorError(f"{what} not found: {path}")
    if not path.is_dir():
        raise ConnectorError(f"{what} is not a directory: {path}")
    return path


def detect_source_kind(path: Path) -> SourceKind:
    """Guess which connector should read ``path`` (for the CLI's ``--kind auto``).

    Filename and extension only -- deliberately no content sniffing, because a
    wrong guess should be obvious and correctable with an explicit ``--kind``
    rather than subtly re-interpreting a user's archive. Raises
    :class:`ConnectorError` when nothing matches, naming the path.
    """
    if path.is_dir():
        try:
            jpgs = any(
                p.suffix.lower() in (".jpg", ".jpeg") for p in path.iterdir()
            )
        except OSError as exc:
            raise ConnectorError(f"cannot list directory {path}: {exc}") from exc
        if jpgs:
            return SourceKind.PHOTO_EXIF
        raise ConnectorError(
            f"cannot tell what kind of source this directory is: {path} "
            "(no .jpg/.jpeg files found; pass --kind explicitly)"
        )
    name = path.name.lower()
    suffix = path.suffix.lower()
    if suffix == ".mbox" or name == "mbox":
        return SourceKind.EMAIL_MBOX
    if suffix == ".db" or name.startswith("chat.db"):
        return SourceKind.IMESSAGE
    if suffix == ".csv":
        return SourceKind.GENERIC_CSV
    if suffix in (".jpg", ".jpeg"):
        return SourceKind.PHOTO_EXIF
    if suffix == ".txt":
        # WhatsApp exports are either `_chat.txt` (iOS) or `<Chat name>.txt`
        # (Android). Nothing else in this product reads .txt.
        return SourceKind.WHATSAPP
    raise ConnectorError(
        f"cannot tell what kind of source this file is: {path} "
        "(expected a WhatsApp .txt export, an .mbox archive, a .csv export, "
        "an iMessage chat.db, or a directory of .jpg photos; "
        "pass --kind explicitly)"
    )
