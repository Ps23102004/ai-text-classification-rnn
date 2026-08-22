"""Plain-text and JSON exports of an assembled exhibit.

The text export is not a downgrade of the PDF. It draws the same manifest
sections, the same incident groupings and the same entries in the same
order, from the same wording in :mod:`exhibit_a.exhibit.layout`, so the two
views cannot quietly disagree about what the cover page says. It exists
because a lawyer can grep it, paste it into an email or diff two runs of it,
and because a test can assert on exhibit content without inflating a PDF
byte stream.

Both exports obey rule 1 the way the PDF does: every quoted character comes
from ``ExhibitEntry.body``, which
:func:`~exhibit_a.provenance.verbatim_exhibit_entry` already copied out of
the store. Neither function receives a store handle, so neither can
substitute anything; and neither has a path by which model-authored text --
a rationale, a proposed label -- can enter an evidence block. The only model
text in either is an incident heading, rendered through M6's formatter,
which is what attaches the ``[model-proposed]`` marker.

One difference from the PDF: the text export substitutes no characters at
all. A terminal can show what a PDF font cannot, so this is the closest
human-readable form to the stored bytes. The JSON export is closer still --
it is the stored bytes.
"""
from __future__ import annotations

import json

from exhibit_a.exhibit.layout import (
    TEXT_COLUMNS,
    ManifestSection,
    entry_attachment_line,
    entry_attribution,
    entry_detail,
    entry_label,
    incident_detail_lines,
    incident_entries,
    incident_heading,
    manifest_sections,
    short_hash,
    wrap_columns,
    wrap_words_columns,
)
from exhibit_a.types import Exhibit, to_jsonable

#: Width of the horizontal rules. Wider than the body wrap so that quoted
#: text sits visibly inside its frame.
RULE_WIDTH = TEXT_COLUMNS + 8

#: Quoted lines are prefixed so a body cannot be mistaken for the tool's own
#: commentary when the document is pasted into a mail client. The prefix is
#: a frame around the text, not part of it; a continuation prefix is two
#: spaces wider, which is how a wrap is told apart from a stored line break
#: without a single character being added to what is quoted.
QUOTE_PREFIX = "    | "
CONTINUATION_PREFIX = "    |   "


def _rule(char: str = "-") -> str:
    return char * RULE_WIDTH


def _section_lines(section: ManifestSection) -> list[str]:
    out: list[str] = [section.heading, _rule()]
    if section.rows:
        width = max(len(row.label) for row in section.rows)
        for row in section.rows:
            out.append(f"  {row.label.ljust(width)}   {row.value}")
    if section.rows and section.paragraphs:
        out.append("")
    for index, paragraph in enumerate(section.paragraphs):
        if index:
            out.append("")
        for line in wrap_words_columns(paragraph, TEXT_COLUMNS):
            out.append(("    " if line.continuation else "  ") + line.text)
    out.append("")
    return out


def _header_line(label: str, hash_text: str) -> str:
    """Entry label with the content hash pushed to the right margin."""
    pad = max(1, RULE_WIDTH - len(label) - len(hash_text))
    return label + " " * pad + hash_text


def render_text(exhibit: Exhibit) -> str:
    """Render ``exhibit`` as a plain-text document."""
    lines: list[str] = [_rule("="), exhibit.title, _rule("="), ""]
    for section in manifest_sections(exhibit):
        lines.extend(_section_lines(section))

    if exhibit.incidents:
        lines.append(_rule("="))
        lines.append("EXHIBIT ENTRIES")
        lines.append(_rule("="))
        lines.append("")

    for incident in exhibit.incidents:
        lines.append(incident_heading(incident))
        for detail in incident_detail_lines(exhibit, incident):
            lines.append(f"  {detail}")
        lines.append(_rule())
        lines.append("")
        for entry in incident_entries(exhibit, incident):
            lines.append(
                _header_line(
                    entry_label(entry), short_hash(entry.content_hash)
                )
            )
            for line in wrap_words_columns(
                entry_attribution(entry), TEXT_COLUMNS
            ):
                lines.append(("    " if line.continuation else "  ") + line.text)
            for line in wrap_words_columns(entry_detail(entry), TEXT_COLUMNS):
                lines.append(("    " if line.continuation else "  ") + line.text)
            for line in wrap_columns(entry.body, TEXT_COLUMNS):
                prefix = (
                    CONTINUATION_PREFIX if line.continuation else QUOTE_PREFIX
                )
                lines.append(prefix + line.text)
            attachments = entry_attachment_line(entry)
            if attachments is not None:
                for line in wrap_words_columns(attachments, TEXT_COLUMNS):
                    lines.append("    " + line.text)
            lines.append("")

    if not exhibit.entries:
        lines.append(_rule("="))
        lines.append("NO ENTRIES")
        lines.append(_rule("="))
        lines.append("")
        for line in wrap_words_columns(
            "No message in the ingested archive scored at or above the "
            "threshold recorded above. That is a result about this threshold "
            "and this archive; it is not a finding that no relevant message "
            "exists.",
            TEXT_COLUMNS,
        ):
            lines.append("  " + line.text)
        lines.append("")

    lines.append(
        f"Generated by {exhibit.manifest.tool_name} "
        f"{exhibit.manifest.tool_version}."
    )
    return "\n".join(lines) + "\n"


def render_json(exhibit: Exhibit) -> str:
    """The exhibit as JSON: the bodies here are the stored bytes, unwrapped.

    Sorted keys and a trailing newline so two runs of one exhibit diff to
    nothing, and ``ensure_ascii=False`` so a body keeps its own characters
    instead of being re-encoded into escapes.
    """
    return (
        json.dumps(
            to_jsonable(exhibit), ensure_ascii=False, indent=2, sort_keys=True
        )
        + "\n"
    )


__all__ = [
    "CONTINUATION_PREFIX",
    "QUOTE_PREFIX",
    "RULE_WIDTH",
    "render_json",
    "render_text",
]
