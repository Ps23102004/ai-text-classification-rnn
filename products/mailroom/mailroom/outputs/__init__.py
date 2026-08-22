"""M5 outputs -- public API.

Three independent concerns, one package, per the SPEC:

* ``ics.py``       -- deadlines as an .ics calendar feed (``build_ics``).
* ``archive.py``   -- SQLite + FTS5 full-text archive (``Archive``), with
                       SSN redaction at rest (``redact_ssns``).
* ``translate.py`` -- translation backends and card-field translation.

Import discipline (SPEC composition section): this package imports only
``mailroom.types``, ``mailroom.config``, stdlib, and its own third-party
libraries (``icalendar``, and optionally ``argostranslate``). It never
imports M1-M4 or M6/M7 -- M6 is the only module allowed to import M1-M5
together.
"""

from __future__ import annotations

from .archive import Archive, redact_ssns, secure_path
from .ics import build_ics
from .translate import ArgosTranslationBackend, IdentityTranslationBackend, translate_card_fields

__all__ = [
    "build_ics",
    "Archive",
    "redact_ssns",
    "secure_path",
    "IdentityTranslationBackend",
    "ArgosTranslationBackend",
    "translate_card_fields",
]
