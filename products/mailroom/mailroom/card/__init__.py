"""M6 card: assembly and rendering -- the module every user-visible card goes through.

``mailroom.card`` is the only package that imports M1 through M5 together
(SPEC composition rule). It contributes nothing new to what the reader is
told: it decides ORDER (a ``LIKELY_SCAM`` verdict outranks everything; a
deadline within days outranks the amount in ``next_steps`` priority) and
SUPPRESSION (never a payment instruction on a scam card, never an SSN
anywhere), and renders the result.

Public API (SPEC M6)::

    extract_evidence_checklist(page, blocks) -> list[str]
    build_next_steps(scam, deadline, amount_due, evidence_checklist, sender) -> list[str]
    build_action_card(doc, *, llm, registry, translator=None, language="en",
                       as_of=None, now=None) -> ActionCard
    render_text(card) -> str
    render_html(card) -> str

See ``mailroom/card/assemble.py`` and ``mailroom/card/render.py`` for the
design notes, and the module docstring of ``mailroom/llm/__init__.py`` for an
honest note about ``blocks.py``/``summarize.py`` (M4 files this module
depends on and completed, since they did not exist yet when this module was
written -- see that docstring for the full story).
"""

from __future__ import annotations

from mailroom.card.assemble import build_action_card, build_next_steps, extract_evidence_checklist
from mailroom.card.render import TEMPLATES_DIR, render_html, render_text

__all__ = [
    "extract_evidence_checklist",
    "build_next_steps",
    "build_action_card",
    "render_text",
    "render_html",
    "TEMPLATES_DIR",
]
