"""M4 llm -- the only package allowed to talk to a model.

THE MODEL READS. THE CODE DECIDES. This package has exactly two jobs for a
model to do: (a) label pre-segmented text blocks from the closed
:class:`~mailroom.types.BlockLabel` set (``blocks.py``), and (b) write
plain-language summary sentences that are screened before anything sees them
(``summarize.py`` + ``validate.py``). Nothing here ever puts a model-chosen
number, date, or identifier in front of a user unvalidated.

Public API (SPEC M4)::

    OllamaBackend, ScriptedBackend        -- backend.py
    segment_page, classify_blocks         -- blocks.py
    summarize_letter, template_summary    -- summarize.py
    SummaryValidation, validate_summary,
    sanctioned_renderings,
    deadline_contradictions,
    unsanctioned_proper_nouns             -- validate.py

Honest gap noted here rather than in the SPEC's per-file listing: at the time
this package was completed, ``backend.py`` and ``validate.py`` already existed
(written by the M4 phase) but ``blocks.py``, ``summarize.py``, and this
``__init__.py`` did not -- ``mailroom.card`` (M6) cannot be built or tested
without them, since :func:`~mailroom.card.assemble.build_action_card` calls
``classify_blocks`` and ``summarize_letter`` directly. They are written here
strictly to the SPEC's normative prompt contracts (matching the scripted
heuristics already implemented in ``backend.py``'s ``ScriptedBackend``), so
they are a drop-in completion of M4 rather than a parallel implementation --
anyone revisiting M4 should treat ``blocks.py``/``summarize.py`` as the M4
deliverable, not as M6-owned code that happens to live in this package.
"""

from __future__ import annotations

from mailroom.llm.backend import (
    DEFAULT_TIMEOUT,
    OllamaBackend,
    ScriptedBackend,
    prompt_fingerprint,
)
from mailroom.llm.blocks import SYSTEM_CLASSIFY, classify_blocks, segment_page
from mailroom.llm.summarize import SYSTEM_SUMMARIZE, summarize_letter, template_summary
from mailroom.llm.validate import (
    DATE_SHAPE_RES,
    LONG_DATE_RE,
    NUMERIC_TOKEN_RE,
    SSN_SHAPE_RE,
    SummaryValidation,
    deadline_contradictions,
    sanctioned_renderings,
    unsanctioned_proper_nouns,
    validate_summary,
)

__all__ = [
    # backend
    "OllamaBackend",
    "ScriptedBackend",
    "DEFAULT_TIMEOUT",
    "prompt_fingerprint",
    # blocks
    "segment_page",
    "classify_blocks",
    "SYSTEM_CLASSIFY",
    # summarize
    "summarize_letter",
    "template_summary",
    "SYSTEM_SUMMARIZE",
    # validate
    "SummaryValidation",
    "validate_summary",
    "sanctioned_renderings",
    "unsanctioned_proper_nouns",
    "deadline_contradictions",
    "NUMERIC_TOKEN_RE",
    "LONG_DATE_RE",
    "DATE_SHAPE_RES",
    "SSN_SHAPE_RE",
]
