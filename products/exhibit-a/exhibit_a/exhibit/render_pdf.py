"""The PDF exhibit, and the JSON sidecar that is its chain of custody.

The PDF is what gets filed; the sidecar is what gets verified. That split is
deliberate. Text drawn into a PDF has been through a layout engine -- it is
wrapped, it is font-escaped -- and pulling characters back out of page
streams to compare them against a database is a parlour trick, not a chain
of custody. So every rendered exhibit is written twice: once as pages a
person reads, and once as ``<out_path>.manifest.json``, carrying the exact
stored text, the full content hashes, the sha256 of the PDF file itself, and
a count of every character the font could not draw.
:mod:`exhibit_a.exhibit.verify` reads the sidecar, never the PDF's text.

Four choices in here look like defaults and are not:

* **The low-level Canvas, not Platypus.** Platypus's ``Paragraph`` parses a
  small XML-like markup language out of its input, so a body containing a
  literal ``<`` -- every WhatsApp attachment placeholder in the corpus looks
  like ``<attached: ...>`` -- would have to be escaped on the way in. An
  escaping bug in an evidence renderer is precisely the silent text
  alteration rule 1 exists to prevent. ``drawString`` never parses its
  argument: what goes in is what appears, subject only to
  :func:`~exhibit_a.exhibit.layout.renderable`'s explicit, counted
  substitution of characters the font cannot encode.
* **Uncompressed page streams.** An exhibit may have to be examined
  adversarially, and text readable straight out of the file with ``strings``
  is easier both to attack and to defend than text behind a Flate stream.
  The cost is a few hundred kilobytes.
* **reportlab's ``invariant`` mode.** It drops the generation timestamp
  reportlab would otherwise embed, so the same exhibit renders to
  byte-identical PDF bytes every time. That is what makes ``pdf_sha256`` a
  usable check rather than a value that changes on every re-render.
* **Two explicit layout passes.** The first counts pages, the second draws
  them, which is how page 3 can say "Page 3 of 14". Pagination depends on
  nothing that differs between the passes, and the renderer refuses to write
  a file if the two counts disagree.
"""
from __future__ import annotations

import hashlib
import io
import json
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from reportlab.lib import colors
from reportlab.lib.pagesizes import letter
from reportlab.pdfgen import canvas as pdfcanvas

from exhibit_a.exhibit.layout import (
    ManifestSection,
    WrappedLine,
    count_substitutions,
    entry_attachment_line,
    entry_detail,
    incident_detail_lines,
    incident_entries,
    entry_attribution,
    entry_label,
    incident_heading,
    manifest_sections,
    renderable,
    short_hash,
    wrap_measured,
    wrap_words_measured,
)
from exhibit_a.provenance import to_body_hashes
from exhibit_a.types import (
    TOOL_NAME,
    TOOL_VERSION,
    Exhibit,
    ExhibitEntry,
    Incident,
    to_jsonable,
)

PAGE_SIZE = letter
PAGE_WIDTH, PAGE_HEIGHT = PAGE_SIZE
MARGIN = 54.0
CONTENT_TOP = PAGE_HEIGHT - MARGIN
CONTENT_BOTTOM = 78.0
CONTENT_WIDTH = PAGE_WIDTH - 2 * MARGIN
FOOTER_BASELINE = 40.0

#: Evidence bodies are set in a monospaced face: alignment carries meaning in
#: a quoted message (a pasted address block, a forwarded mail header) and a
#: proportional font destroys it without telling anybody.
BODY_FONT = "Courier"
BODY_SIZE = 8.5
BODY_LEADING = 10.5
BODY_INDENT = 16.0
BODY_RULE_X = MARGIN + 7.0
CONTINUATION_INDENT = 6.0

LABEL_WIDTH = 172.0

_INK = colors.black
_MUTED = colors.Color(0.34, 0.34, 0.34)
_FAINT = colors.Color(0.55, 0.55, 0.55)
_RULE = colors.Color(0.70, 0.70, 0.70)

SIDECAR_FORMAT = "exhibit-a/exhibit-manifest/1"


def sidecar_path(out_path: Path) -> Path:
    """``exhibit.pdf`` -> ``exhibit.pdf.manifest.json``.

    The whole PDF filename is kept rather than its stem, so two exhibits
    rendered into one directory cannot collide on their sidecars.
    """
    target = Path(out_path)
    return target.with_name(target.name + ".manifest.json")


# ---------------------------------------------------------------------------
# A very small layout engine
# ---------------------------------------------------------------------------


@dataclass
class _Sheet:
    """Cursor over a canvas: knows the y position and when to break a page.

    Small on purpose. Every rule about where a page breaks and how a long
    line is dealt with is visible in this one class, and the wrapping rule
    (no character is ever consumed) lives in
    :func:`~exhibit_a.exhibit.layout.wrap_measured` rather than inside some
    paragraph engine's word splitter.
    """

    canvas: pdfcanvas.Canvas
    total_pages: int | None
    page: int = 1
    y: float = CONTENT_TOP

    # -- page mechanics --------------------------------------------------
    def _draw_footer(self) -> None:
        self.canvas.setStrokeColor(_RULE)
        self.canvas.setLineWidth(0.4)
        self.canvas.line(
            MARGIN,
            FOOTER_BASELINE + 10.0,
            PAGE_WIDTH - MARGIN,
            FOOTER_BASELINE + 10.0,
        )
        self.canvas.setFont("Helvetica", 7.5)
        self.canvas.setFillColor(_MUTED)
        self.canvas.drawString(
            MARGIN, FOOTER_BASELINE, f"Generated by {TOOL_NAME} {TOOL_VERSION}"
        )
        label = (
            f"Page {self.page}"
            if self.total_pages is None
            else f"Page {self.page} of {self.total_pages}"
        )
        self.canvas.drawRightString(PAGE_WIDTH - MARGIN, FOOTER_BASELINE, label)
        self.canvas.setFillColor(_INK)

    def new_page(self) -> None:
        self._draw_footer()
        self.canvas.showPage()
        self.page += 1
        self.y = CONTENT_TOP

    def close(self) -> int:
        """Footer the final page and report how many pages were drawn."""
        self._draw_footer()
        return self.page

    @property
    def at_page_top(self) -> bool:
        return self.y == CONTENT_TOP

    def need(self, height: float) -> None:
        if self.y - height < CONTENT_BOTTOM:
            self.new_page()

    def gap(self, height: float) -> None:
        self.y -= height

    # -- drawing ---------------------------------------------------------
    def text_line(
        self,
        text: str,
        *,
        font: str = "Helvetica",
        size: float = 9.0,
        leading: float = 11.5,
        x: float = MARGIN,
        color: colors.Color = _INK,
    ) -> None:
        self.need(leading)
        self.canvas.setFont(font, size)
        self.canvas.setFillColor(color)
        self.canvas.drawString(x, self.y - size, text)
        self.canvas.setFillColor(_INK)
        self.y -= leading

    def paragraph(
        self,
        text: str,
        *,
        font: str = "Helvetica",
        size: float = 8.8,
        leading: float = 11.2,
        x: float = MARGIN,
        color: colors.Color = _INK,
    ) -> None:
        available = CONTENT_WIDTH - (x - MARGIN)
        drawable, _ = renderable(text)
        for line in wrap_words_measured(
            drawable, font=font, size=size, max_width=available
        ):
            offset = CONTINUATION_INDENT if line.continuation else 0.0
            self.text_line(
                line.text,
                font=font,
                size=size,
                leading=leading,
                x=x + offset,
                color=color,
            )

    def rule(self, *, color: colors.Color = _RULE, width: float = 0.6) -> None:
        self.canvas.setStrokeColor(color)
        self.canvas.setLineWidth(width)
        self.canvas.line(MARGIN, self.y, PAGE_WIDTH - MARGIN, self.y)
        self.y -= 5.0

    def heading(self, text: str, *, size: float = 10.0) -> None:
        # Keep a heading with at least two lines of what it heads: a section
        # title alone at the foot of a page reads as if the section were
        # empty, which in this document would be a misleading thing to read.
        self.need(size + 5.0 + 5.0 + 2 * 11.5)
        self.text_line(
            text, font="Helvetica-Bold", size=size, leading=size + 5.0
        )
        self.rule()


# ---------------------------------------------------------------------------
# Document sections
# ---------------------------------------------------------------------------


def _draw_manifest_section(sheet: _Sheet, section: ManifestSection) -> None:
    sheet.heading(section.heading)
    for row in section.rows:
        sheet.need(11.5)
        baseline = sheet.y - 8.8
        sheet.canvas.setFillColor(_INK)
        sheet.canvas.setFont("Helvetica-Bold", 8.8)
        sheet.canvas.drawString(MARGIN, baseline, row.label)
        sheet.canvas.setFont("Helvetica", 8.8)
        sheet.canvas.drawString(MARGIN + LABEL_WIDTH, baseline, row.value)
        sheet.y -= 11.5
    if section.rows and section.paragraphs:
        sheet.gap(4.0)
    for paragraph in section.paragraphs:
        sheet.paragraph(paragraph)
        sheet.gap(4.0)
    sheet.gap(6.0)


def _draw_cover(sheet: _Sheet, exhibit: Exhibit) -> None:
    title, _ = renderable(exhibit.title)
    for line in wrap_words_measured(
        title, font="Helvetica-Bold", size=16.0, max_width=CONTENT_WIDTH
    ):
        sheet.text_line(
            line.text, font="Helvetica-Bold", size=16.0, leading=20.0
        )
    sheet.text_line(
        f"{exhibit.manifest.tool_name} {exhibit.manifest.tool_version}"
        "  --  messages selected from a local archive and quoted verbatim",
        font="Helvetica-Oblique",
        size=9.0,
        leading=14.0,
        color=_MUTED,
    )
    sheet.rule(color=_INK, width=1.1)
    sheet.gap(6.0)
    for section in manifest_sections(exhibit):
        _draw_manifest_section(sheet, section)


def _draw_incident_header(
    sheet: _Sheet, exhibit: Exhibit, incident: Incident
) -> None:
    # Every incident starts a page. An exhibit gets cited, excerpted and
    # re-filed by section, so an incident beginning halfway down a page under
    # the tail of another one is a practical problem, not just an untidy one.
    if not sheet.at_page_top:
        sheet.new_page()
    heading, _ = renderable(incident_heading(incident))
    for line in wrap_words_measured(
        heading, font="Helvetica-Bold", size=12.5, max_width=CONTENT_WIDTH
    ):
        sheet.text_line(
            line.text, font="Helvetica-Bold", size=12.5, leading=15.5
        )
    for detail in incident_detail_lines(exhibit, incident):
        sheet.paragraph(detail, size=8.5, leading=10.8, color=_MUTED)
    sheet.gap(2.0)
    sheet.rule(color=_INK, width=0.9)
    sheet.gap(6.0)


def _stroke_body_rule(sheet: _Sheet, rule_top: float) -> None:
    """The vertical rule that marks a block as quoted, not authored."""
    if rule_top <= sheet.y:
        return
    sheet.canvas.setStrokeColor(_FAINT)
    sheet.canvas.setLineWidth(1.2)
    sheet.canvas.line(BODY_RULE_X, rule_top, BODY_RULE_X, sheet.y + 1.0)


def _draw_evidence_lines(
    sheet: _Sheet, lines: Sequence[WrappedLine], entry_number: int
) -> None:
    rule_top = sheet.y
    for line in lines:
        if sheet.y - BODY_LEADING < CONTENT_BOTTOM:
            _stroke_body_rule(sheet, rule_top)
            sheet.new_page()
            sheet.text_line(
                f"Entry {entry_number}, continued",
                font="Helvetica-Oblique",
                size=7.5,
                leading=10.5,
                color=_FAINT,
            )
            rule_top = sheet.y
        offset = CONTINUATION_INDENT if line.continuation else 0.0
        sheet.canvas.setFont(BODY_FONT, BODY_SIZE)
        sheet.canvas.setFillColor(_INK)
        sheet.canvas.drawString(
            MARGIN + BODY_INDENT + offset, sheet.y - BODY_SIZE, line.text
        )
        sheet.y -= BODY_LEADING
    _stroke_body_rule(sheet, rule_top)


def _draw_entry(sheet: _Sheet, entry: ExhibitEntry) -> None:
    drawable_body, _ = renderable(entry.body)
    body_lines = wrap_measured(
        drawable_body,
        font=BODY_FONT,
        size=BODY_SIZE,
        max_width=CONTENT_WIDTH - BODY_INDENT - CONTINUATION_INDENT,
    )
    # Keep the header with at least two lines of the message it heads.
    sheet.need(12.5 + 10.6 + 9.6 + 2.0 + min(2, len(body_lines)) * BODY_LEADING)

    baseline = sheet.y - 9.5
    sheet.canvas.setFillColor(_INK)
    sheet.canvas.setFont("Helvetica-Bold", 9.5)
    sheet.canvas.drawString(MARGIN, baseline, entry_label(entry))
    sheet.canvas.setFont("Courier", 7.5)
    sheet.canvas.setFillColor(_MUTED)
    sheet.canvas.drawRightString(
        PAGE_WIDTH - MARGIN, baseline, short_hash(entry.content_hash)
    )
    sheet.canvas.setFillColor(_INK)
    sheet.y -= 12.5

    sheet.paragraph(
        entry_attribution(entry), font="Helvetica-Bold", size=8.3, leading=10.6
    )
    sheet.paragraph(entry_detail(entry), size=7.5, leading=9.6, color=_MUTED)
    sheet.gap(2.0)
    _draw_evidence_lines(sheet, body_lines, entry.number)

    attachments = entry_attachment_line(entry)
    if attachments is not None:
        sheet.gap(1.0)
        sheet.paragraph(
            attachments,
            font="Helvetica-Oblique",
            size=7.5,
            leading=9.6,
            x=MARGIN + BODY_INDENT,
            color=_MUTED,
        )
    sheet.gap(9.0)


def _draw_document(
    canvas_obj: pdfcanvas.Canvas, exhibit: Exhibit, total_pages: int | None
) -> int:
    sheet = _Sheet(canvas=canvas_obj, total_pages=total_pages)
    _draw_cover(sheet, exhibit)
    for incident in exhibit.incidents:
        _draw_incident_header(sheet, exhibit, incident)
        for entry in incident_entries(exhibit, incident):
            _draw_entry(sheet, entry)
    if not exhibit.entries:
        sheet.heading("NO ENTRIES")
        sheet.paragraph(
            "No message in the ingested archive scored at or above the "
            "threshold recorded above. That is a result about this threshold "
            "and this archive; it is not a finding that no relevant message "
            "exists."
        )
    return sheet.close()


def _make_canvas(target: io.BytesIO, exhibit: Exhibit) -> pdfcanvas.Canvas:
    canvas_obj = pdfcanvas.Canvas(
        target, pagesize=PAGE_SIZE, pageCompression=0, invariant=1
    )
    canvas_obj.setTitle(exhibit.title)
    canvas_obj.setSubject("Messages selected from a local archive")
    canvas_obj.setCreator(f"{TOOL_NAME} {TOOL_VERSION}")
    # Explicitly empty: document metadata is a classic place for a machine
    # name or an account name to escape a file that is otherwise local-only.
    canvas_obj.setAuthor("")
    canvas_obj.setKeywords("")
    return canvas_obj


def build_sidecar(
    exhibit: Exhibit, *, pdf_bytes: bytes, pdf_filename: str, page_count: int
) -> dict[str, object]:
    """The verification record written next to the PDF.

    ``to_jsonable(exhibit)`` already carries the exact stored body of every
    entry; the added keys let a verifier check the file it was handed as
    well as the text. ``pdf_filename`` is a bare name, never a path: a
    sidecar travels with its exhibit and must not carry the directory layout
    of the machine that produced it.
    """
    data = dict(to_jsonable(exhibit))
    data["sidecar_format"] = SIDECAR_FORMAT
    data["pdf_filename"] = pdf_filename
    data["pdf_sha256"] = hashlib.sha256(pdf_bytes).hexdigest()
    data["page_count"] = page_count
    data["body_sha256"] = to_body_hashes(exhibit.entries)
    data["font_substitutions"] = count_substitutions(exhibit.entries)
    return data


def render_pdf(exhibit: Exhibit, out_path: Path) -> Path:
    """Render ``exhibit`` to ``out_path`` and write its JSON sidecar.

    Returns the PDF path; the sidecar is at :func:`sidecar_path` of it. Both
    files are written 0600. This is the most sensitive material the user
    owns, and a world-readable exhibit sitting in a shared home directory is
    a disclosure the tool should not make on their behalf.
    """
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)

    # Pass 1: identical layout with the page total unknown. Nothing in the
    # layout depends on that total, so this count is the next pass's count --
    # asserted below rather than assumed.
    total_pages = _draw_document(
        _make_canvas(io.BytesIO(), exhibit), exhibit, None
    )

    buffer = io.BytesIO()
    canvas_obj = _make_canvas(buffer, exhibit)
    final_pages = _draw_document(canvas_obj, exhibit, total_pages)
    if final_pages != total_pages:
        raise RuntimeError(
            f"pagination is not stable: the first pass produced "
            f"{total_pages} page(s) and the second produced {final_pages}. "
            "Refusing to write an exhibit whose page numbers would be wrong."
        )
    canvas_obj.save()
    pdf_bytes = buffer.getvalue()

    out_path.write_bytes(pdf_bytes)
    out_path.chmod(0o600)

    sidecar = sidecar_path(out_path)
    sidecar.write_text(
        json.dumps(
            build_sidecar(
                exhibit,
                pdf_bytes=pdf_bytes,
                pdf_filename=out_path.name,
                page_count=final_pages,
            ),
            ensure_ascii=False,
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    sidecar.chmod(0o600)
    return out_path


__all__ = [
    "BODY_FONT",
    "BODY_SIZE",
    "PAGE_SIZE",
    "SIDECAR_FORMAT",
    "build_sidecar",
    "render_pdf",
    "sidecar_path",
]
