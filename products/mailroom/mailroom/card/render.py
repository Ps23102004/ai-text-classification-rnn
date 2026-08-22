r"""M6 rendering: turn a validated ActionCard into text or a printable page.

Renderers FORMAT. They never GENERATE. Every value a template touches is one
of: a fixed English section header baked into the ``.j2`` file itself, a
literal from ``card.next_steps`` (chosen by :func:`mailroom.card.assemble.build_next_steps`
from a closed set of strings), a sentence from ``card.summary`` (already
screened by :mod:`mailroom.llm.validate` before the card was built), or a
field read straight off an :class:`~mailroom.types.ExtractedFact` /
:class:`~mailroom.types.Deadline` / :class:`~mailroom.types.ScamSignal` --
every one of those types carries its own provenance back into the source OCR
text. There is no code path in either template that can put arbitrary free
text on the card; the only two Python functions handed to the templates,
``format_amount`` and ``format_long_date``, format values that are already on
the card and add no new information. Nothing in this module reads a fact's
SSN ``raw_text`` -- there is no SSN section, and no template line references
``kind == SSN`` at all, so no template edit could accidentally surface one:
the masked value never travels further than ``ExtractedFact.normalized``, and
only :mod:`mailroom.extract` reads it.

Two templates, both loaded from ``mailroom/card/templates/`` via one
:class:`jinja2.Environment` and nowhere else:

* ``card.txt.j2`` -- 72-column-target, plain-ASCII sections; every long
  string (a summary sentence, a deadline's ``computation``, a scam
  signal's ``explanation``, the disclaimer) goes through Jinja's built-in
  ``wordwrap`` filter so no rendered line runs away, whatever the model or a
  registry entry happened to write.
* ``card.html.j2`` -- one self-contained page: inline CSS only, no external
  requests, no ``<script>``. Autoescape is ON for this template (the
  Environment's ``select_autoescape`` turns it on for ``.html``/``.htm``/
  ``.xml`` template names and off for everything else, so ``card.txt.j2``
  stays plain text) -- a letter whose OCR text happens to contain
  ``<b>evil</b>`` renders as the literal four characters ``<b>``, never as
  markup, because every value in the template is interpolated through
  ``{{ }}`` and nothing in either template ever applies the ``|safe`` filter.

Sections with no data are omitted in both renderers (an ``{% if %}`` guard
per section), per the SPEC.
"""

from __future__ import annotations

from pathlib import Path

from jinja2 import Environment, FileSystemLoader, select_autoescape

from mailroom import config
from mailroom.types import ActionCard, ScamVerdict, format_amount, format_long_date

__all__ = ["TEMPLATES_DIR", "render_text", "render_html"]

TEMPLATES_DIR: Path = Path(__file__).resolve().parent / "templates"

# jinja2.select_autoescape's stock enabled_extensions=('html','htm','xml')
# matches the template's FINAL suffix -- both this package's templates end in
# '.j2', so "card.html.j2".endswith('.html') is False and the stock defaults
# would silently turn autoescape OFF for the one template where it is a
# security requirement, not a style choice. Passing the full two-part suffix
# as the "extension" makes the same helper match correctly.
_ENV = Environment(
    loader=FileSystemLoader(str(TEMPLATES_DIR)),
    autoescape=select_autoescape(
        enabled_extensions=("html.j2",), default_for_string=False
    ),
    trim_blocks=True,
    lstrip_blocks=True,
)
_ENV.globals["format_amount"] = format_amount
_ENV.globals["format_long_date"] = format_long_date


def _banner(card: ActionCard) -> tuple[str, str]:
    """(banner text, banner CSS/kind class) per SPEC M6's three banner states."""
    if card.scam.verdict is ScamVerdict.LIKELY_SCAM:
        return "LIKELY SCAM - DO NOT PAY", "scam"
    if card.scam.verdict is ScamVerdict.UNVERIFIED or card.sender is None:
        return "UNVERIFIED SENDER", "unverified"
    return card.sender.sender.display_name, "legitimate"


def render_text(card: ActionCard) -> str:
    """Render a 72-column-target plain-text action card. No emoji."""
    banner_text, banner_kind = _banner(card)
    template = _ENV.get_template("card.txt.j2")
    return template.render(
        card=card,
        banner_text=banner_text,
        banner_kind=banner_kind,
        disclaimer=config.DISCLAIMER,
    )


def render_html(card: ActionCard) -> str:
    """Render one self-contained, printable HTML page. Autoescape is on."""
    banner_text, banner_kind = _banner(card)
    template = _ENV.get_template("card.html.j2")
    return template.render(
        card=card,
        banner_text=banner_text,
        banner_kind=banner_kind,
        disclaimer=config.DISCLAIMER,
    )
