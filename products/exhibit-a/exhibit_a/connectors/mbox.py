"""Unix mbox reader (stdlib ``mailbox`` + ``email`` with the modern policy).

Header decoding
---------------
Messages are parsed with ``email.policy.default``, which performs RFC 2047
decoding for structured and unstructured headers: a Subject encoded as
``=?utf-8?q?Mold_in_bathroom?=`` reaches this module already decoded to
Unicode. :func:`decode_header_value` is a belt-and-braces fallback for
archives written by tools that put encoded words where the policy does not
look for them (some exporters double-encode); it is a no-op for well-formed
mail. Header decoding matters here because the Subject drives the thread id
and the From header drives the sender, and both are inside the content hash.

Body selection
--------------
The body is ``msg.get_body(preferencelist=("plain",)).get_content()`` -- the
first ``text/plain`` part, chosen over any ``text/html`` alternative -- and
``""`` when the message has no plain part at all (an HTML-only message yields
an empty body rather than machine-converted text: rendering HTML to text
would be *rewriting evidence*, which rule 1 forbids). The empty body is
counted in :class:`ParseStats` so the user can be told which messages
carried no plain-text part.

Quoted reply chains
-------------------
``Event.body`` is the full verbatim ``get_content()`` output, quote block
included. Deleting the quoted tail would destroy evidence (the quoted text is
often the very message being replied to, and the fact that the sender saw it
is the point). Instead, :func:`split_quoted_reply` returns the two halves
*without modifying the event*, so a renderer or a reviewer can collapse the
quoted chain for reading while the exhibit keeps every byte.

Timestamps
----------
``Date`` header via ``parsedate_to_datetime`` with its original UTC offset
preserved. Two degradations, both counted and never silent:

* No ``Date`` header (or an unparseable one): fall back to the timestamp in
  the mbox ``From_`` envelope line, which is written by the delivering agent.
* A ``-0000`` offset, which RFC 5322 defines as "time zone unknown" and
  which ``parsedate_to_datetime`` returns as a naive datetime: interpreted as
  UTC, counted as ``date_zone_unknown_assumed_utc``.

If neither a Date header nor an envelope date is usable the message is
skipped and counted -- an event with an invented timestamp would be worse
than a reported hole.
"""
from __future__ import annotations

import email
import mailbox
import re
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import datetime, timezone
from email import policy
from email.header import decode_header, make_header
from email.message import EmailMessage
from email.utils import parsedate_to_datetime, parseaddr
from pathlib import Path

from exhibit_a.types import Attachment, Event, SourceKind

from .base import (
    ConnectorError,
    ParseStats,
    canonical_email_sender,
    email_thread_id,
    guess_media_type,
    require_file,
)

__all__ = [
    "iter_mbox",
    "decode_header_value",
    "split_quoted_reply",
    "QuotedSplit",
]


def decode_header_value(raw: object) -> str:
    """RFC 2047 decode a header value to Unicode.

    ``email.policy.default`` already decodes; this only re-decodes when an
    encoded word survived, and returns the input unchanged on any failure
    rather than raising -- a mangled Subject must not stop an archive from
    loading.
    """
    if raw is None:
        return ""
    text = str(raw)
    if "=?" not in text:
        return text
    try:
        return str(make_header(decode_header(text)))
    except Exception:  # noqa: BLE001 - a bad header must not abort ingest
        return text


# ---------------------------------------------------------------------------
# Quoted reply chains (never removed from the body -- only located)
# ---------------------------------------------------------------------------

_ATTRIBUTION_RE = re.compile(
    r"^(?:On .{4,120}\s(?:wrote|schrieb|a écrit):\s*$"
    r"|-{2,}\s*Original Message\s*-{2,}\s*$"
    r"|_{10,}\s*$"
    r"|From:\s.+$)",
)
_QUOTE_LINE_RE = re.compile(r"^\s*>")


@dataclass(frozen=True, slots=True)
class QuotedSplit:
    """A body split into the newly written part and the quoted reply chain.

    ``visible + quoted`` reconstructs the original body exactly (the split
    point is a line boundary and no characters are dropped), which is what
    makes this safe to use next to an evidence body.
    """

    visible: str
    quoted: str

    def __post_init__(self) -> None:
        if not isinstance(self.visible, str) or not isinstance(self.quoted, str):
            raise ValueError("QuotedSplit fields must be str")


def split_quoted_reply(body: str) -> QuotedSplit:
    """Locate the start of a quoted reply chain in ``body``.

    Returns both halves; nothing is deleted, and
    ``split.visible + split.quoted == body`` always holds. The split point is
    the first line that is either an attribution line (``On ... wrote:``,
    ``-----Original Message-----``, an Outlook separator rule, a forwarded
    ``From:`` block) or the first of a run of ``>``-quoted lines.
    """
    if not body:
        return QuotedSplit("", "")
    lines = body.splitlines(keepends=True)
    for i, line in enumerate(lines):
        stripped = line.rstrip("\r\n")
        if _QUOTE_LINE_RE.match(stripped) or _ATTRIBUTION_RE.match(stripped):
            return QuotedSplit("".join(lines[:i]), "".join(lines[i:]))
    return QuotedSplit(body, "")


# ---------------------------------------------------------------------------


def _attachments_of(msg: EmailMessage, source_ref: str) -> tuple[Attachment, ...]:
    out: list[Attachment] = []
    for part in msg.iter_attachments():
        filename = decode_header_value(part.get_filename()) or ""
        if not filename:
            # A nameless attachment still exists; name it by its content type
            # so the exhibit can say something true about it.
            subtype = part.get_content_type().replace("/", "-")
            filename = f"unnamed-attachment.{subtype}"
        try:
            payload = part.get_payload(decode=True)
        except Exception:  # noqa: BLE001 - malformed MIME must not abort
            payload = None
        out.append(
            Attachment(
                filename=filename,
                media_type=part.get_content_type() or guess_media_type(filename),
                source_ref=source_ref,
                size_bytes=len(payload) if payload is not None else None,
            )
        )
    return tuple(out)


def _envelope_line(box: mailbox.mbox, key: int) -> str:
    """The mbox ``From_`` line for ``key``.

    ``mailbox`` hides this line when a custom message factory is in use (it
    hands the factory a file positioned after it), so it is read directly.
    Returns ``""`` when it cannot be read; callers treat that as "no
    fallback date available".
    """
    try:
        with box.get_file(key, from_=True) as handle:
            first = handle.readline()
    except Exception:  # noqa: BLE001 - a fallback must never raise
        return ""
    if isinstance(first, bytes):
        first = first.decode("ascii", errors="replace")
    return first.rstrip("\r\n")


def _parse_envelope_date(text: str) -> datetime | None:
    """Parse the date part of a ``From addr <date>`` envelope line.

    Delivering agents write either an RFC 5322 date or -- far more commonly --
    the C ``asctime`` form ``Mon Apr 08 13:12:03 2024``, which carries no zone
    at all. The asctime form is read as UTC and the caller records that
    assumption; it is a fallback for a message that would otherwise be
    dropped entirely.
    """
    try:
        ts = parsedate_to_datetime(text)
    except (TypeError, ValueError):
        ts = None
    if ts is not None:
        return ts
    for fmt in ("%a %b %d %H:%M:%S %Y", "%a %b  %d %H:%M:%S %Y"):
        try:
            return datetime.strptime(text, fmt).replace(tzinfo=timezone.utc)
        except ValueError:
            continue
    return None


def _timestamp_of(
    msg: EmailMessage,
    box: mailbox.mbox,
    key: int,
    stats: ParseStats | None,
) -> datetime | None:
    raw_date = msg.get("Date")
    if raw_date is not None:
        try:
            ts = parsedate_to_datetime(str(raw_date))
        except (TypeError, ValueError):
            ts = None
        if ts is not None:
            if ts.tzinfo is None:
                # RFC 5322: "-0000" means the zone is unknown. Say so.
                if stats is not None:
                    stats.note("date_zone_unknown_assumed_utc", str(raw_date))
                ts = ts.replace(tzinfo=timezone.utc)
            return ts
    # Fall back to the mbox From_ envelope line ("From addr Mon Sep 05 ...").
    parts = _envelope_line(box, key).split(None, 2)
    if len(parts) == 3 and parts[0] == "From":
        ts = _parse_envelope_date(parts[2])
        if ts is not None:
            if ts.tzinfo is None:
                ts = ts.replace(tzinfo=timezone.utc)
            if stats is not None:
                stats.note("date_from_mbox_envelope_line", parts[2])
            return ts
    return None


def iter_mbox(
    path: Path,
    *,
    self_addrs: frozenset[str],
    stats: ParseStats | None = None,
) -> Iterator[Event]:
    """Yield one :class:`Event` per message in a Unix mbox archive.

    ``self_addrs`` is the set of the user's own addresses; a message whose
    From address is in the set is marked ``sender_is_user``.
    """
    path = require_file(Path(path), what="mbox archive")
    try:
        box = mailbox.mbox(
            str(path),
            factory=lambda f: email.message_from_binary_file(
                f, policy=policy.default
            ),
        )
    except Exception as exc:  # noqa: BLE001 - surface as a ConnectorError
        raise ConnectorError(f"cannot open mbox archive {path}: {exc}") from exc
    source_file = str(path)
    try:
        try:
            keys = sorted(box.keys())
        except Exception as exc:  # noqa: BLE001
            raise ConnectorError(
                f"cannot read mbox archive {path}: {exc} "
                "(is it really an mbox file? Maildir and .pst are not mbox)"
            ) from exc
        for key in keys:
            try:
                msg = box[key]
            except Exception as exc:  # noqa: BLE001
                if stats is not None:
                    stats.skip("unparseable_message", f"{path} key={key}: {exc}")
                continue
            from_header = decode_header_value(msg.get("From", ""))
            subject = decode_header_value(msg.get("Subject", ""))
            msgid = decode_header_value(msg.get("Message-ID", "")).strip()
            row_ref = f"key={key};message-id={msgid}"
            ts = _timestamp_of(msg, box, key, stats)
            if ts is None:
                if stats is not None:
                    stats.skip(
                        "no_usable_date",
                        f"{path} {row_ref}: no Date header and no usable "
                        "envelope date",
                    )
                continue
            try:
                part = msg.get_body(preferencelist=("plain",))
                body = part.get_content() if part is not None else ""
            except Exception as exc:  # noqa: BLE001 - broken MIME/charset
                if stats is not None:
                    stats.skip("undecodable_body", f"{path} {row_ref}: {exc}")
                continue
            if not isinstance(body, str):
                body = ""
            if part is None and stats is not None:
                stats.note("no_text_plain_part", row_ref)
            _name, addr = parseaddr(from_header)
            if stats is not None:
                stats.records_read += 1
            yield Event.create(
                source_kind=SourceKind.EMAIL_MBOX,
                source_file=source_file,
                source_row_ref=row_ref,
                thread_id=email_thread_id(subject),
                sender=canonical_email_sender(from_header),
                sender_is_user=addr in self_addrs,
                timestamp=ts,
                body=body,
                attachments=_attachments_of(msg, f"{source_file}:{row_ref}"),
            )
    finally:
        box.close()
