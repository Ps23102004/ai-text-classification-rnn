"""M7 -- exhibit assembly and rendering: the code path that enforces rule 1
(the model selects, the code copies) and carries rule 2 (never claim
completeness) onto every generated page.

:mod:`build` assembles an :class:`~exhibit_a.types.Exhibit` by re-fetching
every quoted event from the store and hash-verifying it.
:mod:`layout` holds presentation logic shared by both renderers so the PDF
and the plain-text export can never quietly disagree about wording.
:mod:`render_pdf` and :mod:`render_text` are the two views. :mod:`verify`
re-derives a rendered exhibit from the store and reports any drift.
"""
from exhibit_a.exhibit.build import (
    ExhibitIntegrityError,
    MissedEstimate,
    assemble_exhibit,
    describe_missed_estimate,
    estimate_missed_messages,
)
from exhibit_a.exhibit.render_pdf import render_pdf, sidecar_path
from exhibit_a.exhibit.render_text import render_json, render_text
from exhibit_a.exhibit.verify import (
    VerificationFailure,
    VerificationReport,
    verify_exhibit,
)

__all__ = [
    "ExhibitIntegrityError",
    "MissedEstimate",
    "VerificationFailure",
    "VerificationReport",
    "assemble_exhibit",
    "describe_missed_estimate",
    "estimate_missed_messages",
    "render_json",
    "render_pdf",
    "render_text",
    "sidecar_path",
    "verify_exhibit",
]
