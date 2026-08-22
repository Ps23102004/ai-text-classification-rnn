"""Shared presentation logic for every exhibit renderer.

Additive to SPEC.md's file list, and deliberately so. The PDF and the plain
text export are two views of one document, and if they compute the manifest
wording separately they will eventually disagree -- one will get a
correction the other does not, and a party will file a PDF whose cover says
something the text export does not. So the wording lives here once and both
renderers draw it.

The other reason this module exists is the wrapping rule. Presentation may
decide where a line breaks; it may never decide what characters are on it.
:func:`wrap_columns` and :func:`wrap_measured` therefore split text without
consuming a single character -- no word-boundary trimming, no collapsing of
runs of spaces, no ellipsis. A wrapped continuation is marked by indenting
it, which adds nothing to the text itself.

:func:`renderable` handles the one case where a renderer genuinely cannot
show what is stored: a character the PDF font cannot encode. reportlab's
default behaviour there is to quietly substitute a glyph from another font,
which in an evidence document means a message displaying a character nobody
typed. This module replaces such characters with a visible ``<U+200E>``
escape and counts them, so the substitution is stated instead of silent and
the count lands in the JSON sidecar.
"""
from __future__ import annotations

import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import datetime
from pathlib import PurePosixPath, PureWindowsPath

from reportlab.pdfbase.pdfmetrics import stringWidth

from exhibit_a.exhibit.build import (
    describe_missed_estimate,
    estimate_missed_messages,
)
from exhibit_a.incidents.segment import format_incident_heading
from exhibit_a.types import (
    NON_COMPLETENESS_STATEMENT,
    ConfidenceInterval,
    Exhibit,
    ExhibitEntry,
    Incident,
)

#: Text-export wrap width for evidence bodies, in characters.
TEXT_COLUMNS = 92

#: How many hex digits of the content hash are printed next to each entry.
#: The full digest is in the JSON sidecar; this is the human-checkable
#: prefix, wide enough that two entries in one exhibit will not collide.
HASH_PREFIX_CHARS = 16

#: Anything that can tell how wide a string will be: ``len`` for a column
#: count, a ``stringWidth`` closure for a PDF font.
Measure = Callable[[str], float]


# ---------------------------------------------------------------------------
# Scalar formatting
# ---------------------------------------------------------------------------


def format_timestamp(ts: datetime) -> str:
    """Full ISO-8601 with offset -- the form a filing can be checked against."""
    return ts.isoformat()


def format_instant(ts: datetime) -> str:
    """Readable instant that still shows the offset it was recorded in.

    Same offset spelling as :func:`format_timestamp` (``-04:00``, not
    ``-0400``) so that two lines of one document never appear to be quoting
    two different conventions.
    """
    return ts.isoformat(sep=" ", timespec="seconds")


def format_day(ts: datetime) -> str:
    return ts.date().isoformat()


def format_proportion(value: float | None) -> str:
    return "not measured" if value is None else f"{value:.3f}"


def format_ci(ci: ConfidenceInterval | None) -> str:
    if ci is None:
        return "no interval"
    return f"95% CI {ci.low:.3f} to {ci.high:.3f}"


def short_hash(content_hash: str) -> str:
    return f"sha256:{content_hash[:HASH_PREFIX_CHARS]}"


# ---------------------------------------------------------------------------
# Character-preserving wrapping
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class WrappedLine:
    """One drawable line. ``continuation`` is True when the break before it
    was introduced by wrapping rather than being present in the text."""

    text: str
    continuation: bool


#: A line terminator is a line terminator: CRLF, a lone CR and a lone LF all
#: mean "the next character starts a new line", and all three are rendered
#: as one break. This is normalization of a terminator, not of content --
#: no visible character is added, removed or changed by it, and the stored
#: bytes keep whatever they had.
_LINE_BREAK = re.compile(r"\r\n|\r|\n")


def split_lines(text: str) -> list[str]:
    """Split on any line terminator without touching anything else."""
    return _LINE_BREAK.split(text)


def wrap_columns(text: str, columns: int = TEXT_COLUMNS) -> list[WrappedLine]:
    """Wrap evidence on a fixed character count, preserving every character.

    Stored line breaks survive as line breaks; everything else is a hard
    break at ``columns`` characters. Nothing is trimmed, because a trailing
    space that a person actually typed is part of what they typed.
    """
    if columns < 1:
        raise ValueError(f"columns must be >= 1, got {columns!r}")
    out: list[WrappedLine] = []
    for raw in split_lines(text):
        if not raw:
            out.append(WrappedLine("", False))
            continue
        for start in range(0, len(raw), columns):
            out.append(WrappedLine(raw[start:start + columns], start > 0))
    return out


def wrap_measured(
    text: str, *, font: str, size: float, max_width: float
) -> list[WrappedLine]:
    """Wrap evidence on measured width, preserving every character.

    Character-by-character rather than word-by-word: word wrapping normally
    swallows the space it broke on, and an evidence body may not lose a
    character to make a margin look tidier.
    """
    if max_width <= 0:
        raise ValueError(f"max_width must be > 0, got {max_width!r}")
    out: list[WrappedLine] = []
    for raw in split_lines(text):
        if not raw:
            out.append(WrappedLine("", False))
            continue
        current: list[str] = []
        width = 0.0
        continuation = False
        for char in raw:
            char_width = stringWidth(char, font, size)
            if current and width + char_width > max_width:
                out.append(WrappedLine("".join(current), continuation))
                continuation = True
                current = [char]
                width = char_width
            else:
                current.append(char)
                width += char_width
        out.append(WrappedLine("".join(current), continuation))
    return out


# --- word wrapping, for prose this tool wrote about the evidence -----------
#
# Word wrapping drops the space it breaks on, which is why evidence never
# goes through it. Everything else in the document -- the manifest wording,
# the reading notes, the entry metadata lines, the user's own description of
# the issue -- is prose about the evidence rather than evidence, and reading
# it in hard-broken chunks ("...since April 202 / 4. I reported...") makes a
# document that looks careless in exactly the place it needs to look careful.


def _chunk(word: str, measure: Measure, max_width: float) -> list[str]:
    """Break a single word too long for any line, losing no character."""
    pieces: list[str] = []
    current = ""
    for char in word:
        candidate = current + char
        if current and measure(candidate) > max_width:
            pieces.append(current)
            current = char
        else:
            current = candidate
    pieces.append(current)
    return pieces


def _wrap_words_line(
    line: str, measure: Measure, max_width: float
) -> list[str]:
    out: list[str] = []
    current = ""
    for word in line.split(" "):
        candidate = word if not current else f"{current} {word}"
        if measure(candidate) <= max_width:
            current = candidate
            continue
        if current:
            out.append(current)
            current = ""
        if measure(word) <= max_width:
            current = word
            continue
        pieces = _chunk(word, measure, max_width)
        out.extend(pieces[:-1])
        current = pieces[-1]
    out.append(current)
    return out


def _wrap_words(
    text: str, measure: Measure, max_width: float
) -> list[WrappedLine]:
    out: list[WrappedLine] = []
    for raw in split_lines(text):
        if not raw:
            out.append(WrappedLine("", False))
            continue
        for index, piece in enumerate(_wrap_words_line(raw, measure, max_width)):
            out.append(WrappedLine(piece, index > 0))
    return out


def wrap_words_columns(
    text: str, columns: int = TEXT_COLUMNS
) -> list[WrappedLine]:
    """Word-wrap prose on a character count. Not for evidence."""
    if columns < 1:
        raise ValueError(f"columns must be >= 1, got {columns!r}")
    return _wrap_words(text, len, float(columns))


def wrap_words_measured(
    text: str, *, font: str, size: float, max_width: float
) -> list[WrappedLine]:
    """Word-wrap prose on measured width. Not for evidence."""
    if max_width <= 0:
        raise ValueError(f"max_width must be > 0, got {max_width!r}")
    return _wrap_words(
        text, lambda s: stringWidth(s, font, size), max_width
    )


def renderable(text: str, *, encoding: str = "cp1252") -> tuple[str, int]:
    """Return ``(drawable_text, substitutions)`` for a PDF font.

    reportlab's built-in fonts are WinAnsi (close enough to cp1252) and its
    fallback for anything outside that is to pull a glyph from another font
    -- so U+200E, the invisible mark that begins every WhatsApp attachment
    line, silently renders as the letter "n". A message that displays a
    character nobody typed is not acceptable in an exhibit, so anything
    unencodable, plus every control character, becomes a visible
    ``<U+XXXX>`` escape and gets counted.

    Line terminators are the one exception, and are not substitutions: CRLF
    and lone CR are normalized to LF so that the wrappers turn them into the
    line breaks they are. Escaping them instead would print ``<U+000A>``
    down the middle of every email in the exhibit, which is not more honest,
    only less readable.

    The count is what makes this honest rather than merely tidy: it goes in
    the sidecar, so a reader can tell an entry that was drawn exactly from
    one that needed a substitution, and the stored bytes remain available
    either way.
    """
    out: list[str] = []
    substitutions = 0
    for char in _LINE_BREAK.sub("\n", text):
        code = ord(char)
        if char == "\n":
            out.append(char)
            continue
        if code < 32 or code == 127:
            out.append(f"<U+{code:04X}>")
            substitutions += 1
            continue
        try:
            char.encode(encoding)
        except UnicodeEncodeError:
            out.append(f"<U+{code:04X}>")
            substitutions += 1
        else:
            out.append(char)
    return "".join(out), substitutions


def count_substitutions(entries: Sequence[ExhibitEntry]) -> dict[str, int]:
    """``{event_id: substitutions}`` for entries that needed any."""
    out: dict[str, int] = {}
    for entry in entries:
        _, count = renderable(entry.body)
        if count:
            out[entry.event_id] = count
    return out


# ---------------------------------------------------------------------------
# The manifest, as structure both renderers can lay out
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class ManifestRow:
    label: str
    value: str


@dataclass(frozen=True, slots=True)
class ManifestSection:
    heading: str
    rows: tuple[ManifestRow, ...] = ()
    paragraphs: tuple[str, ...] = ()


NOT_CALIBRATED_PARAGRAPH = (
    "This exhibit is NOT CALIBRATED. No messages were hand-labeled for this "
    "run, so no recall and no precision have been measured. Nothing here "
    "estimates how many relevant messages fell below the threshold, and the "
    "threshold itself has not been checked against any human judgment."
)

READING_NOTES: tuple[str, ...] = (
    "Every quoted message below was copied byte-for-byte out of the local "
    "event store by deterministic code. No language model wrote, corrected, "
    "shortened, translated or rephrased any quoted text.",
    "A language model was used for two things only: scoring each candidate "
    "message for relevance to the issue described above, and proposing the "
    "wording of an incident heading. Both are selection and labeling; "
    "neither produces evidence text.",
    "Each entry shows its event id and the leading digits of a sha256 hash "
    "over the message's source, thread, sender, timestamp and body. The JSON "
    "sidecar written next to this document carries the full text and the "
    "full hashes, and the verify command re-derives every one of them from "
    "the store. A single altered character breaks verification.",
    "Quoted text is wrapped to fit the page by breaking it at the margin, "
    "never between words: wrapping a message must not consume even the "
    "space it broke on. A line that continues a wrapped line is indented "
    "slightly. Line breaks stored in the message appear as line breaks with "
    "no indent, whether the source recorded them as LF or as CRLF.",
    "The wording written by this tool -- these notes, the cover page, the "
    "line above each entry naming its sender and source -- is wrapped "
    "between words instead, because it is description rather than evidence.",
    "A character this document's font cannot draw is shown as an escape such "
    "as <U+200E>, and the sidecar records how many such substitutions each "
    "entry needed. The stored message is unchanged.",
    "An incident heading tagged [model-proposed] is wording a model "
    "suggested for a group of messages. It is a proposal about grouping, not "
    "a finding, and it is not part of any message.",
    "Incidents are groups of selected messages separated by gaps in time. "
    "The grouping is a presentation choice made by code from timestamps, not "
    "a conclusion about what happened.",
)


def selection_rows(exhibit: Exhibit) -> tuple[ManifestRow, ...]:
    manifest = exhibit.manifest
    return (
        ManifestRow("Generated", format_timestamp(manifest.generated_at)),
        ManifestRow(
            "Tool", f"{manifest.tool_name} {manifest.tool_version}"
        ),
        ManifestRow("Relevance threshold", f"{manifest.threshold:.3f}"),
        ManifestRow("Relevance judge backend", manifest.judge_backend),
        ManifestRow("Embedding backend", manifest.embedding_backend),
        ManifestRow(
            "Events in local store", str(manifest.total_events_in_store)
        ),
        ManifestRow(
            "Candidates considered", str(manifest.candidates_considered)
        ),
        ManifestRow("Events judged", str(manifest.events_judged)),
        ManifestRow("Events selected", str(manifest.events_selected)),
        ManifestRow("Entries in this exhibit", str(len(exhibit.entries))),
        ManifestRow("Incidents", str(len(exhibit.incidents))),
    )


def calibration_section(exhibit: Exhibit) -> ManifestSection:
    manifest = exhibit.manifest
    heading = "CALIBRATION (measured on a hand-labeled sample only)"
    if manifest.calibration_sample_size is None:
        return ManifestSection(
            heading="CALIBRATION",
            paragraphs=(NOT_CALIBRATED_PARAGRAPH,),
        )
    estimate = estimate_missed_messages(manifest)
    rows = (
        ManifestRow(
            "Messages hand-labeled", str(manifest.calibration_sample_size)
        ),
        ManifestRow(
            "Recall at threshold",
            f"{format_proportion(manifest.recall_at_threshold)}  "
            f"({format_ci(manifest.recall_ci)})",
        ),
        ManifestRow(
            "Precision at threshold",
            f"{format_proportion(manifest.precision_at_threshold)}  "
            f"({format_ci(manifest.precision_ci)})",
        ),
        ManifestRow(
            "Relevant messages not selected",
            describe_missed_estimate(estimate),
        ),
    )
    return ManifestSection(
        heading=heading, rows=rows, paragraphs=(estimate.basis,)
    )


def coverage_section(exhibit: Exhibit) -> ManifestSection:
    count = exhibit.manifest.coverage_gap_count
    if count:
        first = (
            f"{count} date range(s) in the ingested archive contain no data "
            "at all from any source."
        )
    else:
        first = (
            "No date range in the ingested archive was found to be empty at "
            "the gap threshold used. That is not a statement that nothing is "
            "missing: a range with data present is not evidence that every "
            "message from it was exported or retained."
        )
    return ManifestSection(
        heading="COVERAGE OF THE INGESTED ARCHIVE",
        paragraphs=(
            first,
            "The coverage report generated alongside this exhibit lists the "
            "exact ranges, the span of every ingested source file, and what "
            "cannot be known from the ingested data. Read it with this "
            "document.",
        ),
    )


def manifest_sections(exhibit: Exhibit) -> tuple[ManifestSection, ...]:
    """The cover-page record, identical in the PDF and the text export."""
    return (
        ManifestSection(
            heading="ISSUE AS DESCRIBED BY THE REQUESTING PARTY",
            paragraphs=(exhibit.manifest.issue_description,),
        ),
        ManifestSection(heading="SELECTION RECORD", rows=selection_rows(exhibit)),
        calibration_section(exhibit),
        ManifestSection(
            heading="WHAT THIS EXHIBIT DOES NOT SAY",
            paragraphs=(NON_COMPLETENESS_STATEMENT,),
        ),
        coverage_section(exhibit),
        ManifestSection(
            heading="HOW TO READ THIS EXHIBIT", paragraphs=READING_NOTES
        ),
    )


# ---------------------------------------------------------------------------
# Incident and entry headings
# ---------------------------------------------------------------------------


def incident_entries(
    exhibit: Exhibit, incident: Incident
) -> tuple[ExhibitEntry, ...]:
    return tuple(
        entry
        for entry in exhibit.entries
        if entry.incident_ordinal == incident.ordinal
    )


def incident_detail_lines(
    exhibit: Exhibit, incident: Incident
) -> tuple[str, ...]:
    entries = incident_entries(exhibit, incident)
    if entries:
        span = (
            f"Entry {entries[0].number}"
            if len(entries) == 1
            else f"Entries {entries[0].number} to {entries[-1].number}"
        )
        numbering = f"{span} ({len(entries)} message(s))"
    else:
        numbering = "No entries"
    participants = (
        ", ".join(incident.participants)
        if incident.participants
        else "none recorded"
    )
    return (
        f"{format_instant(incident.start)}  to  "
        f"{format_instant(incident.end)}",
        f"Participants: {participants}",
        numbering,
    )


def incident_heading(incident: Incident) -> str:
    """Always via M6's formatter, so the model-proposed marker cannot be
    dropped by a renderer that formats the heading its own way."""
    return format_incident_heading(incident)


def entry_label(entry: ExhibitEntry) -> str:
    """The citable name of an entry. Short on purpose: this is the string a
    filing refers to, and it shares its line with the content hash."""
    return f"Entry {entry.number}"


def entry_attribution(entry: ExhibitEntry) -> str:
    """Who sent it, when, and through what -- on its own line.

    Kept separate from the entry label because senders are long ("Harborview
    Property Management <maintenance@harborviewpm.example>") and the
    alternative to giving them a line of their own is truncating them, which
    is not something to do to a name in an exhibit.
    """
    sender = entry.sender if entry.sender else "(system message, no sender)"
    if entry.sender_is_user:
        sender = f"{sender} (archive owner)"
    return (
        f"{format_timestamp(entry.timestamp)}   {entry.source_kind.value}"
        f"   {sender}"
    )


def entry_heading(entry: ExhibitEntry) -> str:
    """Label and attribution as one line, for callers with room for it."""
    return f"{entry_label(entry)}   {entry_attribution(entry)}"


def display_source(source_file: str) -> str:
    """The source file as an exhibit should name it: enough to find the row
    in the export, not enough to publish the user's home directory.

    ``source_file`` is stored as an absolute path, which is right for the
    store and wrong for a document that gets handed to the other side -- a
    filed exhibit should not disclose a machine layout, an account name or
    where somebody keeps their message archive. The last two path
    components locate the file inside the export; the thread id printed
    beside it removes any remaining ambiguity, and the sidecar still carries
    the full stored value for verification.
    """
    if not source_file:
        return "(no source file recorded)"
    path = PurePosixPath(PureWindowsPath(source_file).as_posix())
    if path.parent.name:
        return f"{path.parent.name}/{path.name}"
    return path.name


def entry_detail(entry: ExhibitEntry) -> str:
    parts = [
        f"event {entry.event_id}",
        f"thread {entry.thread_id}",
        f"source {display_source(entry.source_file)}",
    ]
    if entry.source_row_ref:
        parts.append(entry.source_row_ref)
    return "  |  ".join(parts)


def entry_attachment_line(entry: ExhibitEntry) -> str | None:
    if not entry.attachment_names:
        return None
    return (
        "Attachments referenced by this message (the files themselves are "
        "not reproduced here): " + ", ".join(entry.attachment_names)
    )


__all__ = [
    "HASH_PREFIX_CHARS",
    "NOT_CALIBRATED_PARAGRAPH",
    "READING_NOTES",
    "TEXT_COLUMNS",
    "ManifestRow",
    "ManifestSection",
    "Measure",
    "WrappedLine",
    "calibration_section",
    "count_substitutions",
    "coverage_section",
    "entry_attachment_line",
    "display_source",
    "entry_detail",
    "entry_attribution",
    "entry_heading",
    "entry_label",
    "format_ci",
    "format_day",
    "format_instant",
    "format_proportion",
    "format_timestamp",
    "incident_detail_lines",
    "incident_entries",
    "incident_heading",
    "manifest_sections",
    "renderable",
    "selection_rows",
    "short_hash",
    "split_lines",
    "wrap_columns",
    "wrap_measured",
    "wrap_words_columns",
    "wrap_words_measured",
]
