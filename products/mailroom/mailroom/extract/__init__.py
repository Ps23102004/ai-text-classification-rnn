r"""M3 extract -- the code half of "THE MODEL READS. THE CODE DECIDES."

Every number, date, dollar amount, deadline, and identifier that can reach an
action card is produced here by regexes, ``dateparser``, and arithmetic over
the canonical OCR text. No model is consulted, nothing is inferred, and every
return value is an :class:`~mailroom.types.ExtractedFact` whose ``raw_text``
reads back verbatim from ``page.text[char_start:char_end]`` -- facts are built
by one helper that reads the span out of the page rather than trusting a
caller's copy, so provenance is structural, not aspirational.

Public API (SPEC M3)::

    extract_dates(page)               -> list[ExtractedFact]   # DATE / DEADLINE_DATE
    find_notice_date(page)            -> ExtractedFact | None  # NOTICE_DATE
    extract_relative_deadlines(page)  -> list[ExtractedFact]   # RELATIVE_DEADLINE, MAIL_ALLOWANCE
    extract_amounts(page)             -> list[ExtractedFact]   # AMOUNT
    select_amount_due(facts, page)    -> ExtractedFact | None
    extract_identifiers(page)         -> list[ExtractedFact]   # ids + masked SSN
    extract_phone_numbers(page)       -> list[ExtractedFact]   # PHONE
    extract_urls(page)                -> list[ExtractedFact]   # URL
    extract_zip_codes(page)           -> list[ExtractedFact]   # ZIP_CODE
    extract_all(doc)                  -> list[ExtractedFact]
    compute_deadlines(doc, facts, *, as_of=None) -> list[Deadline]
    uncomputable_windows(doc, facts)  -> list[str]   # business-day windows
    primary_deadline(deadlines)       -> Deadline | None

Additive beyond the SPEC's named list (nothing else in the build depends on
them; they only ever ADD facts): ``extract_emails`` (EMAIL) and
``extract_addresses`` (ADDRESS) -- both FactKinds already exist in
``mailroom.types`` -- plus the SSN-safety helpers ``redact_ssns``,
``mask_ssn``, and ``fact_log_line``, which every module that logs, prints, or
persists free text should route that text through.

Honest gaps, each one a deliberate "return nothing rather than a guess":

* Two-digit years, bare ``Month YYYY``, and date ranges yield no dates.
* ``within N business days`` yields no deadline (no holiday calendar), but
  ``uncomputable_windows`` returns a sentence naming it so the card can.
* ``within 48 hours`` yields no Deadline: deadlines here are whole dates.
  Hour-scale pressure is a scam signal for M2, not a calendar entry.
* An anchorless ``respond within 30 days`` yields no deadline; there is no
  defensible date to count from.
* A bare number with no ``$``/``USD``/``dollars`` marker is not money.
* ``find_notice_date`` returns None rather than picking a mid-body date, and
  also rather than picking between two unlabelled header dates.

SSN discipline: an SSN fact keeps the verbatim digits in ``raw_text`` because
the provenance invariant is absolute, but its ``normalized`` value is the mask
``***-**-6789``, and M3 itself never prints or logs anything. SSA claim
numbers such as ``987-65-4321A`` fail the SSN validity filter and are reported
as case numbers, never as Social Security numbers.
"""

from __future__ import annotations

from mailroom.types import Document, ExtractedFact, OcrPage

from ._common import sort_facts
from .addresses import (
    EXTRACTOR_ADDRESSES,
    EXTRACTOR_ZIPS,
    ZIP_RE,
    extract_addresses,
    extract_zip_codes,
)
from .dates import (
    DEADLINE_CUE_RE,
    EXTRACTOR_DATES,
    EXTRACTOR_NOTICE_DATE,
    EXTRACTOR_NOTICE_DATE_INFERRED,
    extract_dates,
    find_notice_date,
    notice_date_was_inferred,
    parse_date_text,
)
from .deadlines import (
    EXTRACTOR_MAIL_ALLOWANCE,
    EXTRACTOR_RELATIVE,
    MAIL_ALLOWANCE_RE,
    compute_deadlines,
    extract_relative_deadlines,
    primary_deadline,
    uncomputable_windows,
)
from .idnum import (
    EXTRACTOR_IDENTIFIERS,
    aba_checksum_ok,
    extract_identifiers,
    fact_log_line,
    is_valid_ssn,
    mask_ssn,
    redact_ssns,
)
from .money import (
    AMOUNT_DUE_CUES,
    EXTRACTOR_AMOUNTS,
    extract_amounts,
    select_amount_due,
    words_to_int,
)
from .phones import EXTRACTOR_PHONES, extract_phone_numbers, normalize_phone
from .urls import EXTRACTOR_URLS, extract_emails, extract_urls, normalize_host


def extract_page_facts(page: OcrPage) -> list[ExtractedFact]:
    """Every extractor except the notice-date anchor, over one page.

    Ordered by character position, so the caller reads facts in the order the
    letter states them.
    """
    facts: list[ExtractedFact] = []
    facts.extend(extract_dates(page))
    facts.extend(extract_relative_deadlines(page))
    facts.extend(extract_amounts(page))
    facts.extend(extract_identifiers(page))
    facts.extend(extract_phone_numbers(page))
    facts.extend(extract_urls(page))
    facts.extend(extract_emails(page))
    facts.extend(extract_zip_codes(page))
    facts.extend(extract_addresses(page))
    return sort_facts(facts)


def extract_all(doc: Document) -> list[ExtractedFact]:
    """Every fact in the document: notice dates first, then page and position.

    The NOTICE_DATE fact is an ADDITIONAL fact over the same span as the DATE
    fact it was chosen from; both are kept so the anchor is explicit and no
    extraction is silently dropped.
    """
    notice_facts: list[ExtractedFact] = []
    other_facts: list[ExtractedFact] = []
    for page in doc.pages:
        notice = find_notice_date(page)
        if notice is not None:
            notice_facts.append(notice)
        other_facts.extend(extract_page_facts(page))
    return notice_facts + sort_facts(other_facts)


__all__ = [
    # dates
    "extract_dates",
    "find_notice_date",
    "notice_date_was_inferred",
    "parse_date_text",
    "DEADLINE_CUE_RE",
    "EXTRACTOR_DATES",
    "EXTRACTOR_NOTICE_DATE",
    "EXTRACTOR_NOTICE_DATE_INFERRED",
    # deadlines
    "extract_relative_deadlines",
    "compute_deadlines",
    "uncomputable_windows",
    "primary_deadline",
    "MAIL_ALLOWANCE_RE",
    "EXTRACTOR_RELATIVE",
    "EXTRACTOR_MAIL_ALLOWANCE",
    # money
    "extract_amounts",
    "select_amount_due",
    "words_to_int",
    "AMOUNT_DUE_CUES",
    "EXTRACTOR_AMOUNTS",
    # identifiers and SSN safety
    "extract_identifiers",
    "is_valid_ssn",
    "mask_ssn",
    "redact_ssns",
    "fact_log_line",
    "aba_checksum_ok",
    "EXTRACTOR_IDENTIFIERS",
    # phones, urls, addresses
    "extract_phone_numbers",
    "normalize_phone",
    "EXTRACTOR_PHONES",
    "extract_urls",
    "extract_emails",
    "normalize_host",
    "EXTRACTOR_URLS",
    "extract_zip_codes",
    "extract_addresses",
    "ZIP_RE",
    "EXTRACTOR_ZIPS",
    "EXTRACTOR_ADDRESSES",
    # aggregation
    "extract_page_facts",
    "extract_all",
]
