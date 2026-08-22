"""Shared type vocabulary for Mailroom. Every module codes against this file.

Design rules enforced here:

* THE MODEL READS. THE CODE DECIDES. Every user-visible number, date, amount,
  deadline, identifier, and sender identity is carried by :class:`ExtractedFact`
  (or a type built from it) with provenance back into the source OCR text.
* ``OcrPage.text`` is the CANONICAL text of a page: ``"\\n".join(line.text)``
  where ``line.text`` is ``" ".join(word.text)``. Every character span stored on
  a fact indexes into that exact string; ``fact.raw_text`` must equal
  ``page.text[fact.char_start:fact.char_end]`` verbatim.
* ``Document.text`` is ``"\\f".join(page.text for page in pages)`` (form feed
  between pages). Spans are always page-local; ``Document.text`` exists for
  whole-document regex scans where spans are not recorded.
* This file must not import any other mailroom module and no third-party
  package, so it can never participate in an import cycle.

Later phases MUST NOT edit this file. If a module believes a type is wrong, it
adapts inside its own module and documents the friction in its docstring.
"""

from __future__ import annotations

import datetime as dt
import hashlib
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from enum import StrEnum
from pathlib import Path
from typing import Any, Mapping, Protocol, Sequence, Union, runtime_checkable

SCHEMA_VERSION: int = 1

# ---------------------------------------------------------------------------
# Errors
# ---------------------------------------------------------------------------


class MailroomError(Exception):
    """Base class for all Mailroom errors."""


class OcrUnavailableError(MailroomError):
    """A real OCR backend (or PDF rasterization) is not available here."""


class LlmUnavailableError(MailroomError):
    """The configured LLM backend cannot be reached."""


class TranslationUnavailableError(MailroomError):
    """A real translation backend is not available here."""


class RegistryError(MailroomError):
    """The sender registry file is missing or malformed."""


# ---------------------------------------------------------------------------
# Geometry and OCR text model
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class BBox:
    """Axis-aligned box in page pixel coordinates; origin at top-left."""

    x0: float
    y0: float
    x1: float
    y1: float

    def __post_init__(self) -> None:
        if self.x1 < self.x0 or self.y1 < self.y0:
            raise ValueError(f"degenerate bbox: {self!r}")

    @staticmethod
    def union(boxes: Sequence["BBox"]) -> "BBox | None":
        """Smallest box containing all ``boxes``; None for an empty sequence."""
        if not boxes:
            return None
        return BBox(
            min(b.x0 for b in boxes),
            min(b.y0 for b in boxes),
            max(b.x1 for b in boxes),
            max(b.y1 for b in boxes),
        )


@dataclass(frozen=True, slots=True)
class OcrWord:
    """One recognized word. ``confidence`` is 0.0..1.0 (backends normalize)."""

    text: str
    bbox: BBox
    confidence: float = 1.0

    def __post_init__(self) -> None:
        if not 0.0 <= self.confidence <= 1.0:
            raise ValueError(f"confidence out of range: {self.confidence}")


@dataclass(slots=True)
class OcrLine:
    """One physical line. A line with no words renders as the empty string
    (blank lines are meaningful: they separate blocks)."""

    words: list[OcrWord] = field(default_factory=list)

    @property
    def text(self) -> str:
        """Canonical line text: words joined by single spaces."""
        return " ".join(w.text for w in self.words)

    @property
    def bbox(self) -> BBox | None:
        return BBox.union([w.bbox for w in self.words])

    @property
    def confidence(self) -> float:
        """Mean word confidence; 1.0 for an empty line."""
        if not self.words:
            return 1.0
        return sum(w.confidence for w in self.words) / len(self.words)


@dataclass(slots=True)
class OcrPage:
    """One page of recognized text.

    ``text`` is THE canonical string for the page. All ``ExtractedFact`` char
    spans index into it. Do not derive spans from any other rendering.
    """

    page_index: int
    width: float
    height: float
    lines: list[OcrLine] = field(default_factory=list)

    @property
    def text(self) -> str:
        return "\n".join(line.text for line in self.lines)

    def line_spans(self) -> list[tuple[int, int]]:
        """(char_start, char_end) of each line within :attr:`text`.

        ``text[start:end]`` equals ``lines[i].text`` (the trailing newline is
        not included in the span).
        """
        spans: list[tuple[int, int]] = []
        offset = 0
        for line in self.lines:
            t = line.text
            spans.append((offset, offset + len(t)))
            offset += len(t) + 1  # +1 for the joining newline
        return spans

    def line_index_at(self, char_pos: int) -> int:
        """Index of the line containing character offset ``char_pos``."""
        for i, (start, end) in enumerate(self.line_spans()):
            if start <= char_pos <= end:
                return i
        raise IndexError(f"char_pos {char_pos} outside page text of length {len(self.text)}")


@dataclass(slots=True)
class Document:
    """A letter: one source file, one or more pages."""

    source_path: Path
    pages: list[OcrPage] = field(default_factory=list)
    born_digital: bool = False

    @property
    def text(self) -> str:
        """All pages joined with a form feed. Spans remain page-local."""
        return "\f".join(page.text for page in self.pages)

    @property
    def doc_id(self) -> str:
        """Stable content id: sha256 of file name + canonical text, first 16 hex."""
        h = hashlib.sha256()
        h.update(self.source_path.name.encode("utf-8"))
        h.update(b"\n")
        h.update(self.text.encode("utf-8"))
        return h.hexdigest()[:16]


# ---------------------------------------------------------------------------
# Block labelling (the model's ONLY classification job; closed set)
# ---------------------------------------------------------------------------


class BlockLabel(StrEnum):
    """Closed set of block kinds a page block may be labelled with."""

    SENDER = "SENDER"
    RECIPIENT = "RECIPIENT"
    SUBJECT = "SUBJECT"
    DEADLINE = "DEADLINE"
    AMOUNT = "AMOUNT"
    ACTION_REQUIRED = "ACTION_REQUIRED"
    EVIDENCE_REQUEST = "EVIDENCE_REQUEST"
    PAYMENT_INSTRUCTIONS = "PAYMENT_INSTRUCTIONS"
    LEGAL_BOILERPLATE = "LEGAL_BOILERPLATE"
    CONTACT = "CONTACT"
    OTHER = "OTHER"


@dataclass(slots=True)
class TextBlock:
    """A contiguous run of non-blank lines on one page.

    ``line_start``/``line_end`` index into ``page.lines`` (end exclusive).
    Blocks are formed by deterministic code; only ``label`` may come from a
    model, and it must be coerced into :class:`BlockLabel` (unknown -> OTHER).
    """

    page_index: int
    line_start: int
    line_end: int
    lines: list[OcrLine]
    label: BlockLabel = BlockLabel.OTHER

    def __post_init__(self) -> None:
        if self.line_end <= self.line_start:
            raise ValueError("empty block: line_end must exceed line_start")
        if len(self.lines) != self.line_end - self.line_start:
            raise ValueError("lines length must equal line_end - line_start")

    @property
    def text(self) -> str:
        return "\n".join(line.text for line in self.lines)

    @property
    def bbox(self) -> BBox | None:
        boxes = [b for line in self.lines if (b := line.bbox) is not None]
        return BBox.union(boxes)


# ---------------------------------------------------------------------------
# Sender registry
# ---------------------------------------------------------------------------


class AgencyKind(StrEnum):
    FEDERAL = "FEDERAL"
    STATE = "STATE"
    COUNTY = "COUNTY"
    CITY = "CITY"
    UTILITY = "UTILITY"
    COLLECTIONS = "COLLECTIONS"
    INSURANCE = "INSURANCE"
    COURT = "COURT"
    OTHER = "OTHER"


class PaymentMethod(StrEnum):
    """Payment channels. Registry entries list what a sender officially
    accepts; the scam engine flags demands for channels no official sender
    uses (gift cards, wire, crypto, prepaid cards)."""

    CHECK = "CHECK"
    MONEY_ORDER = "MONEY_ORDER"
    ONLINE_PORTAL = "ONLINE_PORTAL"
    BANK_ACCOUNT = "BANK_ACCOUNT"
    CREDIT_CARD = "CREDIT_CARD"
    DEBIT_CARD = "DEBIT_CARD"
    CASH = "CASH"
    GIFT_CARD = "GIFT_CARD"
    WIRE_TRANSFER = "WIRE_TRANSFER"
    CRYPTOCURRENCY = "CRYPTOCURRENCY"
    PREPAID_CARD = "PREPAID_CARD"


@dataclass(slots=True)
class Sender:
    """One entry in the bundled sender registry (data/senders.json).

    * ``id``: stable slug, e.g. ``us-irs``. Never renamed once shipped.
    * ``letterhead_patterns``: case-insensitive regex strings matched against
      the top of page 0 to identify the letterhead.
    * ``aliases``: short names; a 2-4 char alias only matches as a whole token.
    * ``official_domains``: lowercased registrable domains; a host matches if
      it equals a domain or ends with ``"." + domain``.
    * ``official_return_zips``: 5-digit ZIPs (or shorter prefixes) the sender
      really mails from; prefix match.
    * ``phone_numbers``: normalized ``+1XXXXXXXXXX``.
    * ``known_notice_codes``: notice/form codes this sender uses (``CP2000``).
    """

    id: str
    display_name: str
    agency_kind: AgencyKind
    aliases: list[str] = field(default_factory=list)
    letterhead_patterns: list[str] = field(default_factory=list)
    official_domains: list[str] = field(default_factory=list)
    official_return_zips: list[str] = field(default_factory=list)
    accepted_payment_methods: list[PaymentMethod] = field(default_factory=list)
    known_notice_codes: list[str] = field(default_factory=list)
    phone_numbers: list[str] = field(default_factory=list)

    @classmethod
    def from_dict(cls, d: Mapping[str, Any]) -> "Sender":
        """Strictly parse one registry entry; raise RegistryError on bad data."""
        try:
            return cls(
                id=str(d["id"]),
                display_name=str(d["display_name"]),
                agency_kind=AgencyKind(d["agency_kind"]),
                aliases=[str(a) for a in d.get("aliases", [])],
                letterhead_patterns=[str(p) for p in d.get("letterhead_patterns", [])],
                official_domains=[str(x).lower() for x in d.get("official_domains", [])],
                official_return_zips=[str(z) for z in d.get("official_return_zips", [])],
                accepted_payment_methods=[
                    PaymentMethod(m) for m in d.get("accepted_payment_methods", [])
                ],
                known_notice_codes=[str(c) for c in d.get("known_notice_codes", [])],
                phone_numbers=[str(p) for p in d.get("phone_numbers", [])],
            )
        except (KeyError, ValueError) as exc:
            raise RegistryError(f"bad registry entry {d.get('id', '<no id>')!r}: {exc}") from exc

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "display_name": self.display_name,
            "agency_kind": self.agency_kind.value,
            "aliases": list(self.aliases),
            "letterhead_patterns": list(self.letterhead_patterns),
            "official_domains": list(self.official_domains),
            "official_return_zips": list(self.official_return_zips),
            "accepted_payment_methods": [m.value for m in self.accepted_payment_methods],
            "known_notice_codes": list(self.known_notice_codes),
            "phone_numbers": list(self.phone_numbers),
        }


@dataclass(slots=True)
class SenderMatch:
    """Registry identification result. ``evidence`` is human-readable, e.g.
    'letterhead pattern "internal revenue service" matched line 2'. A match
    means "the letter claims to be from this sender and matches its
    letterhead"; legitimacy is judged separately by :class:`ScamAssessment`."""

    sender: Sender
    confidence: float
    evidence: list[str] = field(default_factory=list)

    def __post_init__(self) -> None:
        if not 0.0 <= self.confidence <= 1.0:
            raise ValueError(f"confidence out of range: {self.confidence}")


# ---------------------------------------------------------------------------
# Extracted facts: the provenance backbone
# ---------------------------------------------------------------------------


class FactKind(StrEnum):
    NOTICE_DATE = "NOTICE_DATE"          # the date printed on the letter
    DATE = "DATE"                        # any other full calendar date
    DEADLINE_DATE = "DEADLINE_DATE"      # a date in a deadline context
    RELATIVE_DEADLINE = "RELATIVE_DEADLINE"  # "within N days of ..."; normalized = N
    MAIL_ALLOWANCE = "MAIL_ALLOWANCE"    # "assume received N days after"; normalized = N
    AMOUNT = "AMOUNT"                    # currency amount; normalized = Decimal
    CASE_NUMBER = "CASE_NUMBER"
    ACCOUNT_NUMBER = "ACCOUNT_NUMBER"
    RECEIPT_NUMBER = "RECEIPT_NUMBER"    # USCIS 3 letters + 10 digits
    NOTICE_CODE = "NOTICE_CODE"          # CP2000, LTR 3219, ...
    ROUTING_NUMBER = "ROUTING_NUMBER"    # 9 digits, ABA checksum verified
    SSN = "SSN"                          # normalized is MASKED: ***-**-1234
    PHONE = "PHONE"                      # normalized +1XXXXXXXXXX
    URL = "URL"                          # normalized lowercased host, no www.
    EMAIL = "EMAIL"
    ZIP_CODE = "ZIP_CODE"                # normalized 5-digit string
    ADDRESS = "ADDRESS"                  # normalized single-line address


Normalized = Union[dt.date, Decimal, int, str]

# The one normalized type each fact kind carries. ExtractedFact enforces this
# at construction; extractors and (de)serialization must follow it.
NORMALIZED_TYPE_BY_KIND: dict[FactKind, type] = {
    FactKind.NOTICE_DATE: dt.date,
    FactKind.DATE: dt.date,
    FactKind.DEADLINE_DATE: dt.date,
    FactKind.RELATIVE_DEADLINE: int,
    FactKind.MAIL_ALLOWANCE: int,
    FactKind.AMOUNT: Decimal,
    FactKind.CASE_NUMBER: str,
    FactKind.ACCOUNT_NUMBER: str,
    FactKind.RECEIPT_NUMBER: str,
    FactKind.NOTICE_CODE: str,
    FactKind.ROUTING_NUMBER: str,
    FactKind.SSN: str,
    FactKind.PHONE: str,
    FactKind.URL: str,
    FactKind.EMAIL: str,
    FactKind.ZIP_CODE: str,
    FactKind.ADDRESS: str,
}


@dataclass(frozen=True, slots=True)
class ExtractedFact:
    """One fact with provenance. NOTHING reaches an action card without one.

    Invariants (checked at construction where possible, and by
    ``mailroom.testing.assert_fact_spans_valid`` against the page):

    * ``raw_text == page.text[char_start:char_end]`` for the page at
      ``page_index`` -- verbatim, no normalization.
    * ``type(normalized) is NORMALIZED_TYPE_BY_KIND[kind]``.
    * ``extractor`` names the deterministic code that produced the fact,
      e.g. ``"extract.dates/v1"``. Never a model.
    * For ``kind == SSN`` the normalized form is masked (``***-**-1234``);
      renderers must never show ``raw_text`` for SSN facts.
    """

    kind: FactKind
    raw_text: str
    normalized: Normalized
    page_index: int
    char_start: int
    char_end: int
    extractor: str
    bbox: BBox | None = None

    def __post_init__(self) -> None:
        expected = NORMALIZED_TYPE_BY_KIND[self.kind]
        if type(self.normalized) is not expected:  # bool is not int-compatible here on purpose
            raise TypeError(
                f"{self.kind.value} fact requires normalized {expected.__name__}, "
                f"got {type(self.normalized).__name__}"
            )
        if self.page_index < 0:
            raise ValueError("page_index must be >= 0")
        if self.char_start < 0 or self.char_end < self.char_start:
            raise ValueError(f"bad char span ({self.char_start}, {self.char_end})")
        if not self.raw_text:
            raise ValueError("raw_text must be non-empty")
        if len(self.raw_text) != self.char_end - self.char_start:
            raise ValueError("raw_text length must equal char span length")
        if not self.extractor:
            raise ValueError("extractor name required")

    # Typed accessors ------------------------------------------------------
    def as_date(self) -> dt.date:
        if not isinstance(self.normalized, dt.date):
            raise TypeError(f"{self.kind.value} fact is not a date")
        return self.normalized

    def as_amount(self) -> Decimal:
        if not isinstance(self.normalized, Decimal):
            raise TypeError(f"{self.kind.value} fact is not an amount")
        return self.normalized

    def as_int(self) -> int:
        if not isinstance(self.normalized, int) or isinstance(self.normalized, bool):
            raise TypeError(f"{self.kind.value} fact is not an int")
        return self.normalized

    def as_str(self) -> str:
        if not isinstance(self.normalized, str):
            raise TypeError(f"{self.kind.value} fact is not a str")
        return self.normalized


# ---------------------------------------------------------------------------
# Deadlines
# ---------------------------------------------------------------------------


class DeadlineBasis(StrEnum):
    EXPLICIT_DATE = "EXPLICIT_DATE"                      # the letter states the date
    COMPUTED_FROM_NOTICE_DATE = "COMPUTED_FROM_NOTICE_DATE"  # notice date + N days


@dataclass(slots=True)
class Deadline:
    """A real due date plus how it was obtained.

    * ``source``: the DEADLINE_DATE or RELATIVE_DEADLINE fact it came from.
    * ``anchor``: for COMPUTED_FROM_NOTICE_DATE, the NOTICE_DATE fact used as
      the anchor (required); None for EXPLICIT_DATE.
    * ``computation``: one human-readable sentence showing the arithmetic,
      e.g. '30 days from the notice date August 15, 2026: September 14, 2026'.
    * ``days_from_now``: filled at card-assembly time from an explicit
      ``as_of`` date (tests always pass one; never call ``date.today()`` in
      library code paths that tests exercise without an ``as_of``).
    """

    due_date: dt.date
    basis: DeadlineBasis
    source: ExtractedFact
    computation: str
    anchor: ExtractedFact | None = None
    days_from_now: int | None = None

    def __post_init__(self) -> None:
        if self.basis is DeadlineBasis.COMPUTED_FROM_NOTICE_DATE and self.anchor is None:
            raise ValueError("computed deadline requires an anchor NOTICE_DATE fact")
        if not self.computation:
            raise ValueError("computation explanation required")

    def days_from(self, today: dt.date) -> int:
        return (self.due_date - today).days


# ---------------------------------------------------------------------------
# Scam assessment
# ---------------------------------------------------------------------------


class Severity(StrEnum):
    LOW = "LOW"
    MEDIUM = "MEDIUM"
    HIGH = "HIGH"

    @property
    def weight(self) -> int:
        """Score contribution: LOW=1, MEDIUM=2, HIGH=4."""
        return {"LOW": 1, "MEDIUM": 2, "HIGH": 4}[self.value]


class ScamSignalCode(StrEnum):
    GIFT_CARD_DEMAND = "GIFT_CARD_DEMAND"              # HIGH
    WIRE_OR_CRYPTO_DEMAND = "WIRE_OR_CRYPTO_DEMAND"    # HIGH
    LOOKALIKE_DOMAIN = "LOOKALIKE_DOMAIN"              # HIGH
    SENSITIVE_INFO_REQUEST = "SENSITIVE_INFO_REQUEST"  # HIGH
    NON_OFFICIAL_DOMAIN = "NON_OFFICIAL_DOMAIN"        # MEDIUM
    PHONE_MISMATCH = "PHONE_MISMATCH"                  # MEDIUM
    RETURN_ZIP_MISMATCH = "RETURN_ZIP_MISMATCH"        # MEDIUM
    THREAT_LANGUAGE = "THREAT_LANGUAGE"                # MEDIUM
    PRESSURE_DEADLINE = "PRESSURE_DEADLINE"            # MEDIUM
    PAYMENT_METHOD_MISMATCH = "PAYMENT_METHOD_MISMATCH"  # MEDIUM
    UNKNOWN_SENDER = "UNKNOWN_SENDER"                  # LOW


class ScamVerdict(StrEnum):
    LIKELY_LEGITIMATE = "LIKELY_LEGITIMATE"
    UNVERIFIED = "UNVERIFIED"
    LIKELY_SCAM = "LIKELY_SCAM"


@dataclass(slots=True)
class ScamSignal:
    """One fired rule. ``explanation`` is plain language for the card;
    ``evidence`` quotes the letter or names the mismatched value."""

    code: ScamSignalCode
    severity: Severity
    explanation: str
    evidence: list[str] = field(default_factory=list)


@dataclass(slots=True)
class ScamAssessment:
    """Deterministic rules-engine output. ``score`` is the sum of signal
    severity weights. Verdict rule (normative, see SPEC M2):
    score >= 4 -> LIKELY_SCAM (even when the letterhead matched);
    else matched sender with confidence >= 0.8 and score <= 1 -> LIKELY_LEGITIMATE;
    else UNVERIFIED."""

    verdict: ScamVerdict
    score: int
    signals: list[ScamSignal] = field(default_factory=list)


# ---------------------------------------------------------------------------
# The action card: everything the user sees
# ---------------------------------------------------------------------------


@dataclass(slots=True)
class ActionCard:
    """One card per letter. Renderers (M6) may format, but must not invent.

    * ``summary``: at most 4 validated plain-language sentences, in
      ``language``. ``summary_is_fallback`` is True when the deterministic
      template summary replaced a model summary that failed validation.
    * ``deadline`` is the primary (earliest) deadline; others in
      ``secondary_deadlines``.
    * ``amount_due`` is None when the letter demands no payment (or when the
      only amounts are bait, e.g. a fake refund).
    * ``evidence_checklist`` items are verbatim lines from the letter's
      evidence-request block (minus the bullet marker), possibly translated.
    * ``facts`` carries every extracted fact for the archive and provenance UI.
    """

    doc_id: str
    source_path: str
    created_at: dt.datetime
    language: str
    sender: SenderMatch | None
    summary: list[str]
    summary_is_fallback: bool
    deadline: Deadline | None
    secondary_deadlines: list[Deadline]
    amount_due: ExtractedFact | None
    next_steps: list[str]
    evidence_checklist: list[str]
    scam: ScamAssessment
    facts: list[ExtractedFact]


# ---------------------------------------------------------------------------
# Search results (archive)
# ---------------------------------------------------------------------------


@dataclass(slots=True)
class SearchHit:
    """One archive search result row."""

    doc_id: str
    source_path: str
    title: str
    snippet: str
    score: float
    created_at: dt.datetime
    due_date: dt.date | None = None


# ---------------------------------------------------------------------------
# Backend protocols (adapter seams; every test uses the deterministic side)
# ---------------------------------------------------------------------------


@runtime_checkable
class OcrBackend(Protocol):
    """Turns an image file into an OcrPage. Implementations:
    ``mailroom.ingest.FixtureOcrBackend`` (deterministic, reads a sibling or
    fixture ``.txt``) and ``mailroom.ingest.TesseractOcrBackend`` (real,
    optional import)."""

    def recognize(self, image_path: Path, *, page_index: int = 0) -> OcrPage: ...


@runtime_checkable
class LlmBackend(Protocol):
    """A JSON-only chat completion. Implementations:
    ``mailroom.llm.OllamaBackend`` (real, /api/chat with format=json) and
    ``mailroom.llm.ScriptedBackend`` (deterministic; used by every test).

    ``schema`` is a JSON-schema dict the reply must conform to; backends that
    can enforce it (Ollama structured outputs) pass it through, others prompt
    with it. Callers MUST still validate the reply -- the model is never
    trusted."""

    def complete_json(
        self,
        *,
        system: str,
        prompt: str,
        schema: Mapping[str, Any] | None = None,
        temperature: float = 0.0,
    ) -> dict[str, Any]: ...


@runtime_checkable
class TranslationBackend(Protocol):
    """Text translation. Implementations: ``mailroom.outputs.IdentityTranslationBackend``
    (returns input unchanged; used by tests and English) and
    ``mailroom.outputs.ArgosTranslationBackend`` (real, optional import)."""

    def translate(self, text: str, *, source: str = "en", target: str) -> str: ...

    def languages(self) -> list[str]: ...


# ---------------------------------------------------------------------------
# Shared deterministic renderings (used by M3 computation strings, M4
# validator sanctioned renderings, M6 templates -- one definition, no drift)
# ---------------------------------------------------------------------------

_MONTH_NAMES = (
    "January", "February", "March", "April", "May", "June",
    "July", "August", "September", "October", "November", "December",
)


def format_long_date(d: dt.date) -> str:
    """'September 4, 2026' -- locale-independent, no platform strftime quirks."""
    return f"{_MONTH_NAMES[d.month - 1]} {d.day}, {d.year}"


def format_amount(x: Decimal) -> str:
    """'$1,247.63' -- always two decimal places, comma-grouped."""
    return f"${x:,.2f}"


# ---------------------------------------------------------------------------
# JSON (de)serialization for the archive. One implementation, used by M5.
# ---------------------------------------------------------------------------


def _bbox_to_dict(b: BBox | None) -> list[float] | None:
    return None if b is None else [b.x0, b.y0, b.x1, b.y1]


def _bbox_from_dict(v: Sequence[float] | None) -> BBox | None:
    return None if v is None else BBox(*[float(x) for x in v])


def _fact_to_dict(f: ExtractedFact) -> dict[str, Any]:
    n = f.normalized
    if isinstance(n, dt.date):
        norm: Any = n.isoformat()
    elif isinstance(n, Decimal):
        norm = str(n)
    else:
        norm = n
    return {
        "kind": f.kind.value,
        "raw_text": f.raw_text,
        "normalized": norm,
        "page_index": f.page_index,
        "char_start": f.char_start,
        "char_end": f.char_end,
        "extractor": f.extractor,
        "bbox": _bbox_to_dict(f.bbox),
    }


def _fact_from_dict(d: Mapping[str, Any]) -> ExtractedFact:
    kind = FactKind(d["kind"])
    expected = NORMALIZED_TYPE_BY_KIND[kind]
    raw_norm = d["normalized"]
    normalized: Normalized
    if expected is dt.date:
        normalized = dt.date.fromisoformat(str(raw_norm))
    elif expected is Decimal:
        try:
            normalized = Decimal(str(raw_norm))
        except InvalidOperation as exc:
            raise ValueError(f"bad amount {raw_norm!r}") from exc
    elif expected is int:
        normalized = int(raw_norm)
    else:
        normalized = str(raw_norm)
    return ExtractedFact(
        kind=kind,
        raw_text=str(d["raw_text"]),
        normalized=normalized,
        page_index=int(d["page_index"]),
        char_start=int(d["char_start"]),
        char_end=int(d["char_end"]),
        extractor=str(d["extractor"]),
        bbox=_bbox_from_dict(d.get("bbox")),
    )


def _deadline_to_dict(x: Deadline) -> dict[str, Any]:
    return {
        "due_date": x.due_date.isoformat(),
        "basis": x.basis.value,
        "source": _fact_to_dict(x.source),
        "computation": x.computation,
        "anchor": None if x.anchor is None else _fact_to_dict(x.anchor),
        "days_from_now": x.days_from_now,
    }


def _deadline_from_dict(d: Mapping[str, Any]) -> Deadline:
    return Deadline(
        due_date=dt.date.fromisoformat(d["due_date"]),
        basis=DeadlineBasis(d["basis"]),
        source=_fact_from_dict(d["source"]),
        computation=str(d["computation"]),
        anchor=None if d.get("anchor") is None else _fact_from_dict(d["anchor"]),
        days_from_now=d.get("days_from_now"),
    )


def card_to_dict(card: ActionCard) -> dict[str, Any]:
    """Serialize an ActionCard to a JSON-safe dict (schema_version tagged)."""
    return {
        "schema_version": SCHEMA_VERSION,
        "doc_id": card.doc_id,
        "source_path": card.source_path,
        "created_at": card.created_at.isoformat(),
        "language": card.language,
        "sender": None
        if card.sender is None
        else {
            "sender": card.sender.sender.to_dict(),
            "confidence": card.sender.confidence,
            "evidence": list(card.sender.evidence),
        },
        "summary": list(card.summary),
        "summary_is_fallback": card.summary_is_fallback,
        "deadline": None if card.deadline is None else _deadline_to_dict(card.deadline),
        "secondary_deadlines": [_deadline_to_dict(x) for x in card.secondary_deadlines],
        "amount_due": None if card.amount_due is None else _fact_to_dict(card.amount_due),
        "next_steps": list(card.next_steps),
        "evidence_checklist": list(card.evidence_checklist),
        "scam": {
            "verdict": card.scam.verdict.value,
            "score": card.scam.score,
            "signals": [
                {
                    "code": s.code.value,
                    "severity": s.severity.value,
                    "explanation": s.explanation,
                    "evidence": list(s.evidence),
                }
                for s in card.scam.signals
            ],
        },
        "facts": [_fact_to_dict(f) for f in card.facts],
    }


def card_from_dict(d: Mapping[str, Any]) -> ActionCard:
    """Inverse of :func:`card_to_dict`. Raises on unknown schema_version."""
    version = d.get("schema_version")
    if version != SCHEMA_VERSION:
        raise ValueError(f"unsupported card schema_version: {version!r}")
    sender = None
    if d.get("sender") is not None:
        sd = d["sender"]
        sender = SenderMatch(
            sender=Sender.from_dict(sd["sender"]),
            confidence=float(sd["confidence"]),
            evidence=[str(e) for e in sd.get("evidence", [])],
        )
    scam_d = d["scam"]
    scam = ScamAssessment(
        verdict=ScamVerdict(scam_d["verdict"]),
        score=int(scam_d["score"]),
        signals=[
            ScamSignal(
                code=ScamSignalCode(s["code"]),
                severity=Severity(s["severity"]),
                explanation=str(s["explanation"]),
                evidence=[str(e) for e in s.get("evidence", [])],
            )
            for s in scam_d.get("signals", [])
        ],
    )
    return ActionCard(
        doc_id=str(d["doc_id"]),
        source_path=str(d["source_path"]),
        created_at=dt.datetime.fromisoformat(d["created_at"]),
        language=str(d["language"]),
        sender=sender,
        summary=[str(s) for s in d.get("summary", [])],
        summary_is_fallback=bool(d.get("summary_is_fallback", False)),
        deadline=None if d.get("deadline") is None else _deadline_from_dict(d["deadline"]),
        secondary_deadlines=[_deadline_from_dict(x) for x in d.get("secondary_deadlines", [])],
        amount_due=None if d.get("amount_due") is None else _fact_from_dict(d["amount_due"]),
        next_steps=[str(s) for s in d.get("next_steps", [])],
        evidence_checklist=[str(s) for s in d.get("evidence_checklist", [])],
        scam=scam,
        facts=[_fact_from_dict(f) for f in d.get("facts", [])],
    )


__all__ = [
    "SCHEMA_VERSION",
    "MailroomError",
    "OcrUnavailableError",
    "LlmUnavailableError",
    "TranslationUnavailableError",
    "RegistryError",
    "BBox",
    "OcrWord",
    "OcrLine",
    "OcrPage",
    "Document",
    "BlockLabel",
    "TextBlock",
    "AgencyKind",
    "PaymentMethod",
    "Sender",
    "SenderMatch",
    "FactKind",
    "Normalized",
    "NORMALIZED_TYPE_BY_KIND",
    "ExtractedFact",
    "DeadlineBasis",
    "Deadline",
    "Severity",
    "ScamSignalCode",
    "ScamVerdict",
    "ScamSignal",
    "ScamAssessment",
    "ActionCard",
    "SearchHit",
    "OcrBackend",
    "LlmBackend",
    "TranslationBackend",
    "format_long_date",
    "format_amount",
    "card_to_dict",
    "card_from_dict",
]
