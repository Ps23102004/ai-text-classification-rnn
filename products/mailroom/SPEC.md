# Mailroom build contract (SPEC)

Seven modules, built in parallel by seven engineers who do not talk to each
other. This file plus `mailroom/types.py` is the entire agreement. If your
module needs something not written here, build the smallest deterministic
version inside your own module and document it in your module docstring.

## 0. Ground rules (all modules)

1. **THE MODEL READS. THE CODE DECIDES.** Every number, date, dollar amount,
   deadline, case number, and sender identity on an action card comes from
   deterministic code (`regex`, `dateparser`, registry lookup, arithmetic)
   operating on OCR text, carried as `ExtractedFact` with provenance. The
   model's only jobs: (a) labelling blocks from the closed `BlockLabel` set,
   (b) writing plain-language sentences, which the M4 validator screens.
2. Python 3.11. Type hints everywhere. Dataclasses over dicts. No emoji in
   source or output. No new dependencies (`pyproject.toml` is frozen; heavy
   optional backends are optional imports that degrade with a clear
   `*UnavailableError`).
3. Tests: pytest, offline, zero network, zero model weights, no tesseract, no
   poppler, no argos models. Every module ships tests named
   `tests/test_m<N>_<module>*.py` that you run and see pass. Use
   `mailroom.testing` helpers and the shared fixtures; never re-implement
   text-to-page conversion.
4. Do not edit files owned by other modules. Frozen for everyone:
   `mailroom/types.py`, `mailroom/config.py`, `mailroom/testing.py`,
   `tests/conftest.py`, `tests/fixtures/*`, `pyproject.toml`,
   `tests/test_types.py`, `tests/test_testing_helpers.py`,
   `tests/test_fixtures.py`. M2 alone may extend `data/senders.json`
   (add entries/values; never remove or rename existing ones).
5. Never invent legal, medical, or immigration advice. Fixed strings that
   explain process ("call the official number you look up yourself") are fine.
   Every rendering includes `mailroom.config.DISCLAIMER`.
6. All phrase-level regexes MUST separate words with `\s+` (letters wrap lines)
   and MUST run against the canonical `OcrPage.text` so recorded char spans are
   valid. Never search a whitespace-collapsed copy and then record spans.
7. Determinism: no `date.today()` / `datetime.now()` in any code path a test
   exercises without an explicit `as_of`/`now` parameter. Public functions that
   need "today" take `as_of: dt.date | None = None` and only then default.
8. Run everything from the product root:
   `cd /home/user/ai-text-classification-rnn/products/mailroom && python3 -m pytest`.

## 1. Shared contracts (already built, frozen)

* `mailroom/types.py` -- every shared dataclass, enum, protocol, error,
  `format_long_date`, `format_amount`, `card_to_dict`/`card_from_dict`.
  Read it top to bottom before writing code.
* Canonical text: `OcrPage.text == "\n".join(line.text)`;
  `line.text == " ".join(word.text)`; `Document.text == "\f".join(pages)`.
  Fact invariant: `fact.raw_text == page.text[fact.char_start:fact.char_end]`
  and `type(fact.normalized) is NORMALIZED_TYPE_BY_KIND[fact.kind]`
  (enforced at construction).
* `mailroom/testing.py` -- `page_from_text`, `document_from_text`,
  `load_fixture(name)`, `list_fixture_names()`, `assert_fact_spans_valid`.
  Run every fact your tests produce through `assert_fact_spans_valid`.
* `mailroom/config.py` -- paths, defaults, `DISCLAIMER`, `MailroomConfig`.
* Extractor naming: the `ExtractedFact.extractor` field is
  `"<module>.<function>/v1"`, e.g. `"extract.dates/v1"`.

## 2. Composition (who calls whom)

```
ingest (M1)  -> Document
llm (M4)     -> segment_page -> classify_blocks (labels only)
extract (M3) -> facts + deadlines            (pure code)
sender (M2)  -> SenderMatch + ScamAssessment (pure code)
llm (M4)     -> summarize_letter -> VALIDATOR -> sentences
card (M6)    -> build_action_card composes all of the above -> ActionCard
outputs (M5) -> ICS + SQLite FTS archive + translation backends
app (M7)     -> CLI + local FastAPI UI, calls M6/M5 only
```

M6 is the only module that imports M1-M5 together. M7 imports M6/M5/M1/M4
factories. M1-M5 import only `mailroom.types`, `mailroom.config`, stdlib, and
their own third-party tools.

---

## M1 ingest -- `mailroom/ingest/`

Files: `mailroom/ingest/__init__.py` (public API re-exports), plus internal
modules as you like (`discover.py`, `pdf.py`, `ocr.py`).

```python
SUPPORTED_EXTENSIONS: frozenset[str]  # {".pdf", ".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp", ".txt"}

def discover_files(root: Path) -> list[Path]:
    """Recursively find supported letter files under root, sorted by path.
    Skips hidden files/dirs (leading dot) and files with other extensions.
    A .txt that has a sibling of the same stem with an image/pdf extension is
    still returned once per file (no dedup magic)."""

def load_document(path: Path, ocr: OcrBackend) -> Document:
    """.txt -> mailroom.testing.document_from_text(file text, source=path,
    born_digital=True). .pdf -> extract_pdf_text_pages; if that returns None
    (scanned), fall back to ocr.recognize(path) IF the backend can handle the
    path (FixtureOcrBackend can); TesseractOcrBackend cannot rasterize PDFs
    here (no poppler) and must raise OcrUnavailableError with a message naming
    the gap. Images -> ocr.recognize(path). born_digital=True only for .txt
    and text-layer PDFs."""

def extract_pdf_text_pages(path: Path) -> list[OcrPage] | None:
    """Born-digital extraction via pdfplumber extract_words (x0, top, x1,
    bottom -> BBox; confidence 1.0). Group words into lines by 'top' within a
    3.0pt tolerance, sort lines by top then words by x0. Insert a blank
    OcrLine between groups whose vertical gap exceeds 1.8x the median line
    height, so block segmentation (M4) sees paragraph breaks. Returns None if
    ALL pages yield fewer than 5 words total (treat as scanned)."""

class FixtureOcrBackend:
    """Deterministic OCR: for input path X, reads X.with_suffix('.txt') if it
    exists, else <fixture_dir>/<X.stem>.txt, and builds the page with
    mailroom.testing.page_from_text. Raises FileNotFoundError otherwise."""
    def __init__(self, fixture_dir: Path | None = None) -> None: ...  # default: config.FIXTURES_DIR
    def recognize(self, image_path: Path, *, page_index: int = 0) -> OcrPage: ...

class TesseractOcrBackend:
    """Real OCR via pytesseract.image_to_data(Output.DICT). Import pytesseract
    and PIL lazily inside __init__; raise OcrUnavailableError if the import
    fails OR the tesseract binary is missing (pytesseract.get_tesseract_version
    throws). Convert conf 0..100 (-1 -> 0.0) to 0.0..1.0. Compose lines from
    (block_num, par_num, line_num)."""
    def __init__(self, lang: str = "eng") -> None: ...
    def recognize(self, image_path: Path, *, page_index: int = 0) -> OcrPage: ...
```

MUST NOT: import pytesseract/PIL at module import time (only inside
`TesseractOcrBackend`); silently return empty pages when OCR is unavailable;
reorder or rewrite text (canonical text discipline); require poppler/pdf2image.

Tests (`tests/test_m1_ingest.py`), at minimum:
1. `discover_files` on a tmp tree with nested dirs, a hidden dir, and mixed
   extensions returns exactly the supported files, sorted.
2. `load_document` on `tests/fixtures/irs_cp2000.txt` returns a 1-page
   Document whose `pages[0].text` equals the file text minus trailing newline,
   `born_digital=True`.
3. `FixtureOcrBackend.recognize(Path(".../scam_gift_card.png"))` (no such png
   needed on disk) resolves the sibling/fixture txt and round-trips its text.
4. Born-digital PDF: no PDF writer is installed, so hand-build a minimal
   single-page PDF in tmp as a bytes literal (a ~20-line PDF with one BT/Tj
   text object parses fine with pdfplumber) and assert
   `extract_pdf_text_pages` returns 1 page containing the words. If the
   hand-built PDF proves unworkable, unit-test the word->line grouping
   function directly with synthetic pdfplumber-shaped word dicts instead, and
   document that choice in the module docstring.
5. `TesseractOcrBackend()` in this container raises `OcrUnavailableError`
   (assert the message mentions tesseract), and `load_document` on a fake
   scanned PDF path with FixtureOcrBackend still works via the stem lookup.
6. Every page produced anywhere satisfies `page.text` round-trip: joining
   lines reproduces the text (spot-check with `line_spans`).

## M2 sender -- `mailroom/sender/`

Files: `mailroom/sender/__init__.py` (re-exports), `registry.py`,
`identify.py`, `scam.py`. Also EXTEND `data/senders.json` to 30-60 real US
senders (keep the 6 seeded entries intact; same schema, validated by
`Sender.from_dict`). Include at least: IRS, SSA, USCIS, CMS/Medicare, 8-10
state Medicaid/health agencies (OH, CA, TX, NY, FL, IL, PA, GA, NC, MI), 6-10
major collections agencies (Midland, Portfolio Recovery, LVNV/Resurgent,
Transworld, IC System, Convergent, Radius Global), 6-10 major utilities
(ComEd, PG&E, ConEd, Duke, National Grid, Georgia Power, DTE, Xcel), state DMV
or court examples, and USPS. Real domains/phones only; when unsure of a ZIP,
leave `official_return_zips` empty rather than guessing.

```python
def load_registry(path: Path | None = None) -> list[Sender]:
    """Parse data/senders.json (default config.REGISTRY_PATH) strictly via
    Sender.from_dict; raise RegistryError on duplicate ids or bad entries."""

def identify_sender(doc: Document, registry: Sequence[Sender]) -> SenderMatch | None:
    """Header zone = first 12 lines of page 0. Deterministic scoring:
    1) any letterhead_pattern matches in the header zone -> confidence 0.95,
       evidence 'letterhead pattern <pat> matched line <i>'.
    2) else alias whole-token match (case-insensitive, re.escape, \b bounds)
       in the header zone -> 0.80.
    3) else rapidfuzz token_set_ratio(display_name.lower(), line.lower()) >= 90
       for some header line -> 0.85; >= 80 -> 0.70.
    Boosts: +0.03 if any registry phone digits appear in the document,
    +0.02 if any header-zone ZIP prefix-matches official_return_zips (cap
    0.99). Best confidence wins; ties break by sender id ascending. Return
    None below 0.70. A match means 'claims to be'; it is NOT legitimacy."""

def assess_scam(
    doc: Document,
    facts: Sequence[ExtractedFact],
    match: SenderMatch | None,
    registry: Sequence[Sender],
) -> ScamAssessment:
    """Deterministic rules engine; see rule table. score = sum of fired
    severity weights (Severity.weight). Verdict: score >= 4 -> LIKELY_SCAM
    (even with a matched letterhead); else match and match.confidence >= 0.8
    and score <= 1 -> LIKELY_LEGITIMATE; else UNVERIFIED."""
```

Rule table (codes from `ScamSignalCode`; regexes are normative minimums, all
case-insensitive, `\s+` between words; evidence quotes the matched text):

| Code | Sev | Fires when |
|---|---|---|
| GIFT_CARD_DEMAND | HIGH | `gift\s+card` anywhere |
| WIRE_OR_CRYPTO_DEMAND | HIGH | `wire\s+transfer|western\s+union|moneygram|bitcoin|cryptocurrency|crypto\s+wallet` |
| LOOKALIKE_DOMAIN | HIGH | a URL fact host is not official for ANY registry sender (host == domain or endswith "."+domain) AND (a dot/hyphen-split token of the host equals a lowercased alias token of some sender, e.g. "irs", OR the host contains the token `gov` while its TLD is not `gov`) |
| SENSITIVE_INFO_REQUEST | HIGH | `(enter|provide|confirm|verify)` within 120 chars before `social\s+security\s+number` AND `(bank\s+account|routing)\s+number` present |
| NON_OFFICIAL_DOMAIN | MEDIUM | matched sender; URL facts exist; none official for that sender (do not fire when LOOKALIKE already fired for the same host) |
| PHONE_MISMATCH | MEDIUM | matched sender with nonempty registry phones; PHONE facts exist; none equals a registry phone |
| RETURN_ZIP_MISMATCH | MEDIUM | matched sender with nonempty official_return_zips; ZIP_CODE facts exist in the first 20 lines of page 0; none prefix-matches |
| THREAT_LANGUAGE | MEDIUM | `arrest|warrant|seiz(e|ure|ed)|criminal\s+(charges|investigation)|deport` -- note: 'disconnection' must NOT fire |
| PRESSURE_DEADLINE | MEDIUM | `within\s+(24|48|72)\s+hours` OR `within\s+([1-9]|10)\s+days` |
| PAYMENT_METHOD_MISMATCH | MEDIUM | matched sender; letter demands GIFT_CARD / WIRE_TRANSFER / CRYPTOCURRENCY / PREPAID_CARD (map from the same regexes) not in accepted_payment_methods |
| UNKNOWN_SENDER | LOW | match is None |

MUST NOT: use a model anywhere; guess sender when nothing matches; let a
letterhead match suppress scam signals; fabricate registry data (unsure ZIP ->
empty list); mutate the seeded registry entries.

Tests (`tests/test_m2_sender.py`), at minimum:
1. `load_registry()` parses the bundled file, >= 30 entries after your
   extension, unique ids, and contains the six seeded ids.
2. For each of the 6 legit fixtures: `identify_sender` returns the sidecar's
   `sender_id` with confidence >= 0.8 and at least one evidence string.
3. `scam_gift_card`: identification returns `us-irs` (it claims IRS), and
   `assess_scam` (feed it facts built inline or via M3 if you want, but the
   rules must work from doc text + simple PHONE/URL/ZIP facts you construct)
   returns LIKELY_SCAM with at least the sidecar's four signal codes.
4. `scam_lookalike_domain`: LIKELY_SCAM including LOOKALIKE_DOMAIN and
   SENSITIVE_INFO_REQUEST; evidence for LOOKALIKE names the host.
5. All six legit fixtures: verdict LIKELY_LEGITIMATE with score 0 (build
   PHONE/URL/ZIP facts from the sidecar values; positions may be synthetic
   via `page.text.index`).
6. `utility_shutoff` does not fire THREAT_LANGUAGE; `medicaid_redetermination`
   (30 days) does not fire PRESSURE_DEADLINE.

## M3 extract -- `mailroom/extract/`

Files: `mailroom/extract/__init__.py` (re-exports everything below),
`dates.py`, `deadlines.py`, `money.py`, `idnum.py`, `phones.py`, `urls.py`,
`addresses.py`.

```python
def extract_dates(page: OcrPage) -> list[ExtractedFact]:
    """Full calendar dates only. Candidate regexes (normative):
    r'(January|February|...|December)\s+\d{1,2},\s+\d{4}' and
    r'\b\d{1,2}/\d{1,2}/\d{4}\b' and r'\b\d{1,2}\s+(January|...)\s+\d{4}\b'.
    Normalize each candidate substring (and only the substring) with
    dateparser.parse(..., languages=['en'], settings={'STRICT_PARSING': True});
    drop candidates dateparser rejects. Kind is DEADLINE_DATE when a cue
    matches within the 60 chars of page.text preceding the match start or on
    the match itself: r'(?i)(no\s+later\s+than|not\s+later\s+than|due\s+by|
    due|deadline|receive\s+it\s+by|respond\s+by|reply\s+by|is\s+due\s+by|
    postmarked\s+by|\bby\b|before|on\s+or\s+after|disconnect\w*\s+on)';
    else kind DATE. raw_text spans may contain a newline (wrapped dates are
    NOT expected in fixtures, but wrapped cue windows are)."""

def find_notice_date(page: OcrPage) -> ExtractedFact | None:
    """Priority: (1) a line in the first 20 lines matching
    r'(?i)^(notice\s+date|date)\s*[:]' -> the DATE on that line becomes kind
    NOTICE_DATE; (2) else the first DATE fact whose line index < 15 and which
    is not kind DEADLINE_DATE. Returns a NEW fact with kind NOTICE_DATE and
    the same span. None if the page has no qualifying date."""

def extract_relative_deadlines(page: OcrPage) -> list[ExtractedFact]:
    """Kind RELATIVE_DEADLINE, normalized = int days. Normative pattern:
    r'(?i)within\s+(\d{1,3})\s+days?\s+(?:of|after|from)\s+(?:the\s+date\s+of\s+this\s+notice|
    the\s+date\s+on\s+this\s+notice|this\s+notice|the\s+date\s+you\s+receive\s+this\s+notice|
    receiving\s+this\s+notice|receipt\s+of\s+this\s+notice)'.
    The raw_text is the full matched phrase. 'for the last 30 days' MUST NOT
    match. Also extract MAIL_ALLOWANCE facts:
    r'(?i)assume(?:d)?\s+you\s+received\s+this\s+notice\s+(\d{1,2})\s+days\s+after'."""

def extract_amounts(page: OcrPage) -> list[ExtractedFact]:
    """r'\$\s?\d{1,3}(?:,\d{3})*(?:\.\d{2})?|\$\s?\d+(?:\.\d{2})?' ->
    kind AMOUNT, normalized Decimal (strip $ , and space; no cents -> .00)."""

def select_amount_due(facts: Sequence[ExtractedFact], page: OcrPage) -> ExtractedFact | None:
    """Owed-amount cue list in priority order (first cue found wins; the
    AMOUNT fact must sit within 80 chars after the cue in page.text):
    ['proposed amount due', 'amount due', 'past due balance',
     'past due amount', 'current balance', 'balance owed', 'overpayment of',
     'tax debt of', 'debt of', 'you owe', 'amount owed'].
    Cue matching is case-insensitive with \s+ between words. Refund bait
    ('refund of $X') is NOT a cue and must yield None when no cue matches."""

def extract_identifiers(page: OcrPage) -> list[ExtractedFact]:
    """USCIS receipt r'\b(EAC|WAC|LIN|SRC|NBC|MSC|IOE|YSC)\d{10}\b' ->
    RECEIPT_NUMBER. A-Number r'\bA\d{3}-?\d{3}-?\d{3}\b' -> CASE_NUMBER
    (normalized with hyphens removed). IRS notice codes
    r'\b(CP\s?\d{1,4}[A-Z]?|LTR\s?\d{1,4}[A-Z]?|LT\s?\d{1,2})\b' ->
    NOTICE_CODE (normalized without internal space). SSN
    r'\b\d{3}-\d{2}-\d{4}\b' with validity filter (area not 000/666/900-999,
    group not 00, serial not 0000) -> kind SSN, normalized MASKED
    '***-**-1234'; invalid-area candidates are skipped entirely. Labeled ids:
    r'(?im)^(claim|case|account|reference|renewal\s+id|bnc|refund\s+reference|case\s+id)
    \s*(?:number|no|id)?\s*[:#]\s*(\S+)' -> claim/case/renewal/bnc/case id ->
    CASE_NUMBER, account/reference/refund reference -> ACCOUNT_NUMBER; the
    fact's raw_text/span covers only the captured value token. Routing numbers:
    9-digit runs passing the ABA checksum (3(d1+d4+d7)+7(d2+d5+d8)+(d3+d6+d9))
    % 10 == 0 AND within 80 chars of the word 'routing' -> ROUTING_NUMBER."""

def extract_phone_numbers(page: OcrPage) -> list[ExtractedFact]:
    """r'(?<!\d)(?:\+?1[-. ]?)?(?:\(\d{3}\)\s?|\d{3}[-. ])\d{3}[-. ]\d{4}(?!\d)'
    -> kind PHONE, normalized '+1' + 10 digits. Dedupe by normalized value
    (keep first occurrence)."""

def extract_urls(page: OcrPage) -> list[ExtractedFact]:
    """Hosts with a real TLD from {com, org, net, gov, us, edu, info, io} and
    optional scheme/path; strip trailing punctuation ,.);: from the match
    before recording the span. kind URL, normalized = lowercased host with a
    leading 'www.' removed (path dropped). Dedupe by normalized."""

def extract_zip_codes(page: OcrPage) -> list[ExtractedFact]:
    """r'\b[A-Z]{2}\s+(\d{5})(?:-\d{4})?\b' (state abbrev context required)
    -> kind ZIP_CODE, normalized first 5 digits; span covers the ZIP only."""

def extract_all(doc: Document) -> list[ExtractedFact]:
    """Run every extractor over every page; per page, run find_notice_date and
    include its NOTICE_DATE fact. Order: notice date first, then page order,
    then char_start."""

def compute_deadlines(
    doc: Document,
    facts: Sequence[ExtractedFact],
    *,
    as_of: dt.date | None = None,
) -> list[Deadline]:
    """DEADLINE_DATE facts -> Deadline(basis=EXPLICIT_DATE, computation
    f'Stated in the letter: "{raw line text containing the date}"').
    RELATIVE_DEADLINE facts require a NOTICE_DATE fact (else skipped):
    due = notice + days; if the phrase anchors to receipt ('receive'/'receiving'
    /'receipt' in raw_text): add a MAIL_ALLOWANCE fact's days when one exists
    (computation f'{days} days after receipt, plus the {n}-day receipt
    assumption stated in the letter, counted from the notice date {long}:
    {long_due}'), else computation f'{days} days after receipt; counted from
    the notice date {long} (earliest possible start): {long_due}'. Notice-date
    anchored: f'{days} days from the notice date {long}: {long_due}'.
    {long} strings use types.format_long_date. Dedupe identical
    (due_date, basis) pairs keeping the first. days_from_now filled from as_of
    when provided. An explicit deadline equal to the notice date itself is
    kept; never drop data."""

def primary_deadline(deadlines: Sequence[Deadline]) -> Deadline | None:
    """Earliest due_date wins; tie -> EXPLICIT_DATE over computed; then first."""
```

MUST NOT: call dateparser on whole pages (candidate substrings only); produce
any fact whose raw_text is not verbatim at its span (M3 tests must run every
fact through `assert_fact_spans_valid`); interpret laws (the receipt-anchored
computation string states its assumption instead); emit unmasked SSN in
`normalized`.

Tests (`tests/test_m3_extract.py`), at minimum:
1. For every fixture: `find_notice_date` returns the sidecar `notice_date`.
2. For every fixture with a sidecar `deadline`:
   `primary_deadline(compute_deadlines(...))` due_date and basis match; for
   `ssa_overpayment` the 2026-10-07 secondary (60+5) is also present and its
   computation mentions the 5-day receipt assumption.
3. For every fixture: `select_amount_due` matches the sidecar `amount_due`
   (None where null -- in particular scam_lookalike_domain despite $1,483.00
   appearing three times).
4. Identifier sweep: sidecar identifiers found with exact raw_text; SSN in
   irs_cp2000 masked as '***-**-6789'; 987-65-4321 NOT reported as SSN;
   routing checksum unit test: 021000021 accepted near 'routing', 123456789
   rejected.
5. Phones and URLs: sidecar sets are a subset of extracted normalized values;
   trailing-punctuation URLs normalized ('www.midlandcredit.com,' ->
   'midlandcredit.com').
6. Every fact from `extract_all` over all 8 fixtures passes
   `assert_fact_spans_valid`, and 'for the last 30 days' yields no
   RELATIVE_DEADLINE in medicaid_redetermination.

## M4 llm -- `mailroom/llm/`

Files: `mailroom/llm/__init__.py` (re-exports), `backend.py`, `blocks.py`,
`summarize.py`, `validate.py`.

```python
# backend.py
class OllamaBackend:
    """POST {host}/api/chat with json {model, messages: [{'role':'system',...},
    {'role':'user',...}], stream: False, format: <schema dict if given else
    'json'>, options: {'temperature': temperature}}. Parse
    resp['message']['content'] with json.loads. httpx.ConnectError/timeout ->
    LlmUnavailableError. Non-dict JSON -> raise LlmUnavailableError('model
    returned non-object JSON')."""
    def __init__(self, host: str = config.DEFAULT_OLLAMA_HOST, model: str = config.DEFAULT_OLLAMA_MODEL, timeout: float = 120.0) -> None: ...
    def complete_json(self, *, system: str, prompt: str, schema: Mapping[str, Any] | None = None, temperature: float = 0.0) -> dict[str, Any]: ...

class ScriptedBackend:
    """Deterministic stand-in used by every test AND the default CLI backend.
    If constructed with queued responses, pops them in order (raises
    LlmUnavailableError when exhausted mid-test to expose miscounts). With no
    queue, applies built-in deterministic heuristics keyed on the first line
    of the prompt: 'TASK: classify_blocks' or 'TASK: summarize' (see prompt
    contracts below). Unknown task -> {}."""
    def __init__(self, responses: Sequence[Mapping[str, Any]] | None = None) -> None: ...
    def complete_json(self, *, system: str, prompt: str, schema: Mapping[str, Any] | None = None, temperature: float = 0.0) -> dict[str, Any]: ...

# blocks.py
def segment_page(page: OcrPage) -> list[TextBlock]:
    """Split page.lines into maximal runs of non-blank lines (a line is blank
    when line.text.strip() == ''). Every non-blank line belongs to exactly one
    block; labels default OTHER."""

def classify_blocks(backend: LlmBackend, page: OcrPage, blocks: Sequence[TextBlock]) -> list[TextBlock]:
    """Prompt contract (exact): system = SYSTEM_CLASSIFY (your constant);
    prompt = 'TASK: classify_blocks\nLABELS: ' + ','.join(BlockLabel values) +
    '\nBLOCKS: ' + json.dumps([{'index': i, 'text': b.text} for ...]).
    Expected reply {'labels': [str, ...]} same length. Coercion: unknown label
    -> OTHER; wrong length or missing key -> all OTHER (no retry loop in v1).
    Returns NEW TextBlock objects; never mutates inputs."""

# scripted heuristic for classify (normative, first match wins per block):
#  1 PAYMENT_INSTRUCTIONS: payable to|pay online|payment options|how to pay|money order
#  2 EVIDENCE_REQUEST: (evidence|proof of|send with|documents) AND a line starting '- '
#  3 DEADLINE: within \d+ days|no later than|due by|is due|deadline|disconnect
#  4 AMOUNT: \$\d AND (amount due|balance|overpaid|owe|debt)
#  5 SENDER: block index 0
#  6 RECIPIENT: 2-4 lines, >= 60% of alpha chars uppercase, contains a ZIP
#  7 CONTACT: call us|questions|contact center|tty|hotline
#  8 ACTION_REQUIRED: what you need to do|you must|action required|how to
#  9 LEGAL_BOILERPLATE: debt collector|rights|law|section \d+
# 10 OTHER

# summarize.py
def summarize_letter(
    backend: LlmBackend,
    doc: Document,
    facts: Sequence[ExtractedFact],
    sender: SenderMatch | None,
    *,
    language: str = "en",
    max_sentences: int = 4,
) -> tuple[list[str], bool]:
    """Prompt contract (exact): system = SYSTEM_SUMMARIZE (states: 5th-grade
    reading level, at most {max_sentences} sentences, use ONLY numbers/dates
    present in FACTS or the letter, never include a Social Security number);
    prompt = 'TASK: summarize\nLANGUAGE: {language}\nSENDER: {display_name or
    Unknown}\nFACTS: {json.dumps([fact summary dicts])}\nLETTER:\n{doc.text}'.
    Fact summary dict: {'kind', 'raw_text', 'normalized': str(...)}. Expected
    reply {'sentences': [str, ...]}. Pipeline: get sentences -> truncate to
    max_sentences -> validate_summary. On failure, retry ONCE appending
    '\nVIOLATIONS: ' + '; '.join(violations) to the prompt; if still invalid,
    return (template_summary(...), True). Success -> (sentences, False).
    LlmUnavailableError from the backend -> (template_summary(...), True)."""

def template_summary(doc: Document, facts: Sequence[ExtractedFact], sender: SenderMatch | None) -> list[str]:
    """Deterministic English fallback, must ALWAYS pass validate_summary:
    sentence 1 'This letter is from {display_name}.' or 'Mailroom could not
    verify who sent this letter.'; sentence 2 amount ('It says you owe
    {format_amount(...)}.') when an owed AMOUNT fact kind exists in facts via
    M6's chosen amount (pass it inside facts; template just uses the first
    AMOUNT fact) else notice-code sentence else generic 'It is about your
    account or case.'; sentence 3 deadline from the first DEADLINE_DATE or
    RELATIVE_DEADLINE fact ('Act by {format_long_date(...)}.' /
    'You have {n} days from the notice date.'); sentence 4 'Read the card
    below for exact steps.' Skip sentences whose facts are absent."""

# validate.py  (THE most important code in this module)
@dataclass(slots=True)
class SummaryValidation:
    ok: bool
    violations: list[str]

def sanctioned_renderings(facts: Sequence[ExtractedFact]) -> set[str]:
    """For each fact: raw_text; str(normalized); dates also format_long_date,
    ISO, '%m/%d/%Y' with and without zero-padding; amounts also
    format_amount(v), f'{v:,.2f}', and the no-cents forms when integral;
    ints also the bare str."""

def validate_summary(
    sentences: Sequence[str],
    doc: Document,
    facts: Sequence[ExtractedFact],
) -> SummaryValidation:
    """Reject-by-default numeric screening:
    * Numeric tokens = every regex match of r'\$?\d[\d,]*(?:\.\d+)?' in each
      sentence, plus every long-date phrase match of
      r'(January|...|December)\s+\d{1,2},\s+\d{4}'.
    * A token passes iff it is a substring of doc.text OR a substring of some
      sanctioned rendering. Otherwise violation
      'sentence {i}: {token!r} not grounded in the letter'.
    * Any token matching r'\d{3}-\d{2}-\d{4}' (SSN shape) is ALWAYS a
      violation, even if verbatim in the letter.
    * len(sentences) == 0 or > max allowed (caller passes truncated list; the
      validator itself flags 0) -> violation.
    ok iff no violations."""
```

MUST NOT: let any unvalidated model sentence escape `summarize_letter`; trust
`schema` enforcement instead of validating; make network calls outside
`OllamaBackend`; put numbers into `template_summary` other than through fact
renderings; retry more than once.

Tests (`tests/test_m4_llm.py`), at minimum:
1. `segment_page` on the medicaid fixture yields blocks exactly at blank-line
   boundaries (assert count and that block 0 starts with 'Ohio Department of
   Medicaid').
2. `classify_blocks` with the no-queue ScriptedBackend labels the medicaid
   evidence block EVIDENCE_REQUEST and the uscis evidence block
   EVIDENCE_REQUEST; an out-of-vocabulary label from a queued response is
   coerced to OTHER; a wrong-length reply coerces all to OTHER.
3. `validate_summary` rejects a sentence with a hallucinated amount
   ('You owe $9,999.00' against irs_cp2000), rejects an SSN echo even though
   '123-45-6789' is verbatim in the letter, and accepts 'Reply by
   September 4, 2026.' (long-date rendering of the extracted deadline).
4. `summarize_letter` with a queued bad response then a queued good response
   returns the good one with used_fallback False (retry path); with two bad
   responses returns template_summary with used_fallback True.
5. `template_summary` for every fixture passes `validate_summary`.
6. `OllamaBackend` unit test with a monkeypatched httpx client records the
   POSTed payload (assert format='json' default, schema pass-through,
   stream=False, temperature) and maps connection errors to
   LlmUnavailableError. No real network.

## M5 outputs -- `mailroom/outputs/`

Files: `mailroom/outputs/__init__.py` (re-exports), `ics.py`, `archive.py`,
`translate.py`.

```python
# ics.py
def build_ics(cards: Sequence[ActionCard], *, calendar_name: str = "Mailroom deadlines") -> bytes:
    """icalendar VCALENDAR (PRODID '-//Mailroom//EN', VERSION 2.0, X-WR-CALNAME).
    One all-day VEVENT per card WITH a deadline: DTSTART;VALUE=DATE = due_date,
    UID f'{doc_id}@mailroom.local', SUMMARY f'{sender display or "Unknown
    sender"}: reply by {format_long_date(due)}', DESCRIPTION = first summary
    sentence + '\n' + deadline.computation + '\n' + config.DISCLAIMER.
    Three VALARMs (ACTION DISPLAY): TRIGGER -P7D, -P3D, -P1D. Cards without a
    deadline are skipped. Deterministic output for a given input (no now())."""

# archive.py
class Archive:
    """SQLite archive with FTS5. Schema (normative):
    documents(doc_id TEXT PRIMARY KEY, source_path TEXT, created_at TEXT,
              sender_id TEXT NULL, sender_display TEXT NULL, due_date TEXT NULL,
              verdict TEXT, card_json TEXT, doc_text TEXT)
    docs_fts = CREATE VIRTUAL TABLE ... USING fts5(doc_id UNINDEXED, title,
              body) kept in sync manually on add/replace.
    If sqlite3 lacks FTS5 (OperationalError on create), set self.fts_enabled
    False and fall back to LIKE search; log one warning line to stderr."""
    def __init__(self, db_path: Path | str) -> None: ...
    def add_card(self, card: ActionCard, doc_text: str) -> None:  # upsert by doc_id
    def get_card(self, doc_id: str) -> ActionCard | None: ...    # via card_from_dict
    def all_cards(self) -> list[ActionCard]: ...                 # newest created_at first
    def search(self, query: str, *, sender_id: str | None = None, limit: int = 20) -> list[SearchHit]:
        """FTS5 MATCH over title+body (title = sender_display + ' ' + first
        summary sentence), snippet(docs_fts, 2, '[', ']', '...', 12), score =
        -bm25(docs_fts). sender_id filters. Sanitize the user query by
        wrapping each whitespace token in double quotes (so 'what did SSA
        send' cannot crash the FTS parser)."""
    def close(self) -> None: ...
    # also usable as a context manager

# translate.py
class IdentityTranslationBackend:
    """translate returns text unchanged; languages() -> ['en']."""

class ArgosTranslationBackend:
    """Optional import of argostranslate inside __init__; raise
    TranslationUnavailableError when the package or the requested language
    pair is missing (this container has neither -- that is the expected path).
    translate() uses argostranslate.translate; languages() lists installed
    package codes."""

def translate_card_fields(card: ActionCard, backend: TranslationBackend, *, target: str) -> ActionCard:
    """Returns a NEW ActionCard with summary, next_steps, evidence_checklist
    translated when target != 'en'; then re-checks every translated summary
    sentence with M4's numeric screening IF importable -- to avoid an M4
    import dependency, re-implement ONLY the numeric-token subset check here:
    every r'\$?\d[\d,]*(?:\.\d+)?' token in a translated sentence must appear
    in the original sentence; otherwise keep the original sentence untranslated.
    card.language set to target. Deadlines/amounts/facts are never translated."""
```

MUST NOT: store anything outside the given db_path; use FTS trigram/external
content tricks; emit floating VEVENT times (all-day only); download argos
models; translate numbers, dates, identifiers, or the disclaimer's meaning
(disclaimer is rendered by M6 in English plus translated text when available;
keep the English disclaimer always present).

Tests (`tests/test_m5_outputs.py`), at minimum:
1. `build_ics` for a card with deadline 2026-09-14: parse back with icalendar;
   assert one VEVENT, DTSTART value date 2026-09-14, UID ends
   '@mailroom.local', exactly 3 VALARMs with -P7D/-P3D/-P1D, and the
   DESCRIPTION contains the computation string and disclaimer.
2. A card without a deadline produces zero VEVENTs; two cards -> stable byte
   output across two calls.
3. Archive round-trip in tmp_path: add_card then get_card equals the original
   (uses card_to_dict/card_from_dict); add_card same doc_id twice keeps one
   row (upsert).
4. `search('CP2000')` returns the IRS card with a snippet containing
   '[CP2000]' bracket highlighting (FTS5 available in this container);
   `search('what did SSA send me in March')` does not raise; sender_id filter
   excludes other cards.
5. IdentityTranslationBackend round-trip; ArgosTranslationBackend() raises
   TranslationUnavailableError in this container.
6. `translate_card_fields` with a fake backend that mangles a number keeps
   that sentence in English (numeric re-check) while translating the others.

## M6 card -- `mailroom/card/`

Files: `mailroom/card/__init__.py` (re-exports), `assemble.py`, `render.py`,
`templates/card.txt.j2`, `templates/card.html.j2`.

```python
def extract_evidence_checklist(page: OcrPage, blocks: Sequence[TextBlock]) -> list[str]:
    """From blocks labelled EVIDENCE_REQUEST: bullet items are lines starting
    '- '; continuation lines (non-blank, not starting '- ') are joined with a
    space onto the previous item. Fallback when no block is labelled: find a
    line matching r'(?i)(evidence|need from you|send with your)' and collect
    the immediately following bullet group. Items are verbatim letter text
    minus the leading '- '."""

def build_next_steps(
    scam: ScamAssessment,
    deadline: Deadline | None,
    amount_due: ExtractedFact | None,
    evidence_checklist: Sequence[str],
    sender: SenderMatch | None,
) -> list[str]:
    """Fixed strings only (normative, in this order):
    LIKELY_SCAM -> exactly:
      1 'Do not pay, call, or share information using this letter.'
      2 'If you are worried, look up the sender\'s official phone number
         yourself and call to ask about it.'
      3 'You can report the letter at reportfraud.ftc.gov.'
    otherwise:
      - deadline: f'Reply or act before {format_long_date(due_date)}.' and
        'Add the deadline to your calendar.'
      - evidence_checklist nonempty: 'Gather the documents in the checklist
        below.'
      - amount_due and LIKELY_LEGITIMATE: 'If you agree you owe this amount,
        pay in a way the sender officially accepts.' and 'If you do not
        agree, contact the sender before the deadline.'
      - UNVERIFIED: 'Confirm this letter is real: look up the sender\'s
        official phone number yourself and ask about it.'
      - always last: 'Keep this letter in a safe place.'"""

def build_action_card(
    doc: Document,
    *,
    llm: LlmBackend,
    registry: Sequence[Sender],
    translator: TranslationBackend | None = None,
    language: str = "en",
    as_of: dt.date | None = None,
    now: dt.datetime | None = None,
) -> ActionCard:
    """The integration point. Order: extract_all -> compute_deadlines ->
    primary/secondary -> identify_sender -> assess_scam -> segment/classify
    blocks (page 0 at minimum) -> evidence checklist -> select_amount_due
    (forced to None when verdict is LIKELY_SCAM: never instruct payment on a
    scam card; keep the AMOUNT facts in card.facts) -> summarize_letter ->
    next steps -> optional translate_card_fields (M5) when translator given
    and language != 'en'. created_at = now or datetime.now() -- tests pass
    now explicitly. days_from_now on deadlines from as_of."""

def render_text(card: ActionCard) -> str:
    """Jinja2 card.txt.j2: 72-col plain text. Sections: banner ('LIKELY SCAM
    - DO NOT PAY' / 'UNVERIFIED SENDER' / sender display), FROM (+ evidence),
    SUMMARY sentences, DEADLINE (due date long form, days_from_now when set,
    and 'How we got this date: {computation}'), AMOUNT (format_amount +
    raw_text provenance), DO NEXT numbered steps, DOCUMENTS TO GATHER
    checklist, WHY WE THINK SO scam signals (explanation + first evidence
    quote), FACTS footer count, and config.DISCLAIMER. Sections with no data
    are omitted. No emoji."""

def render_html(card: ActionCard) -> str:
    """Jinja2 card.html.j2: one self-contained page, inline CSS only, no
    external requests, no <script>, base font 20px, max-width 42rem, print
    media rules, lang attribute = card.language, scam banner high-contrast,
    same sections as text renderer, disclaimer in a bordered footer.
    Autoescape ON (jinja2.select_autoescape); letter text must render as
    text, never as markup."""
```

MUST NOT: generate any sentence itself (renderers format; the summary comes
validated from M4; next steps are the fixed strings above); show `raw_text`
of SSN facts anywhere; show payment instructions on a LIKELY_SCAM card; load
templates from anywhere but `mailroom/card/templates/` via a Jinja2
`Environment` with autoescape on for html.

Tests (`tests/test_m6_card.py`), at minimum (use FixtureOcrBackend-free path:
`load_fixture(...).document`, ScriptedBackend, `load_registry()`,
`as_of=date(2026, 8, 21)`, `now=datetime(2026, 8, 21, 12, 0)`):
1. irs_cp2000 card: sender us-irs, deadline 2026-09-04 EXPLICIT_DATE,
   days_from_now 14, amount_due 2473.00, verdict LIKELY_LEGITIMATE, summary
   non-empty and (whether model or fallback) passes M4's validate_summary.
2. medicaid card: deadline 2026-09-14 computed with computation mentioning
   'August 15, 2026', evidence_checklist >= 3 items with the pay-stub item
   joined across its wrapped line, amount_due None.
3. scam_gift_card card: verdict LIKELY_SCAM, amount_due None (suppressed),
   next_steps == the three fixed scam strings, render_text contains
   'LIKELY SCAM' and does NOT contain 'pay in a way the sender officially
   accepts'.
4. ssa card: primary deadline 2026-09-02, secondary includes 2026-10-07 whose
   computation mentions the receipt assumption.
5. render_text(irs card) contains the disclaimer, 'September 4, 2026', and
   'How we got this date:'; no line exceeds 100 chars.
6. render_html(irs card) contains no '<script', has lang="en", contains the
   disclaimer and '$2,473.00'; render_html of a card whose letter text
   contains '<b>evil</b>' (build a tiny synthetic doc) escapes it.

## M7 app -- `mailroom/cli.py` and `mailroom/web.py`

```python
# cli.py  (argparse; no typer)
def main(argv: Sequence[str] | None = None) -> int: ...

# subcommands:
#  scan FOLDER [--archive PATH] [--out-dir DIR] [--language LANG]
#       [--llm scripted|ollama] [--ocr fixture|tesseract] [--as-of YYYY-MM-DD]
#     discover -> load -> build_action_card per letter -> add to Archive ->
#     when --out-dir: write <stem>.card.txt, <stem>.card.html, and one
#     deadlines.ics for the batch. Per-letter failures print one line to
#     stderr and continue. Exit 0 if any letter succeeded, 1 if none did,
#     2 for bad arguments. Default --llm scripted and --ocr fixture: the tool
#     must work end to end on this machine with no Ollama and no tesseract.
#  search QUERY [--archive PATH] [--sender ID] -- prints doc_id, title,
#     snippet lines; exit 0 (even for zero hits; print 'no matches').
#  show DOC_ID [--archive PATH] -- render_text to stdout; exit 1 if missing.
#  export-ics [--archive PATH] [--out FILE] -- all archived cards' deadlines.
```

```python
# web.py
def create_app(*, archive_path: Path | None = None, llm: str = "scripted") -> FastAPI:
    """Routes: GET / (upload form + recent cards list, inline CSS, no JS
    required); POST /letters (multipart file field 'letter'; .txt/.pdf/images;
    saves the upload under archive dir /uploads with a sanitized name, builds
    the card with the scripted or ollama backend, stores it, redirects 303 to
    /letters/{doc_id}); GET /letters/{doc_id} (render_html); GET /search?q=;
    GET /deadlines.ics (content-type text/calendar). 404s return plain
    HTMLResponse, no stack traces."""

def run(host: str = config.DEFAULT_WEB_HOST, port: int = config.DEFAULT_WEB_PORT) -> None:
    """Refuse non-loopback binds: host must be in {'127.0.0.1', '::1',
    'localhost'} else raise ValueError('Mailroom binds loopback only'). Then
    uvicorn.run(create_app(), host=host, port=port)."""
```

MUST NOT: bind non-loopback; default to the Ollama backend; import tesseract
at startup; print emoji; let `scan` abort the whole batch on one bad letter.

Tests (`tests/test_m7_cli.py`, `tests/test_m7_web.py`), at minimum:
1. `main(['scan', str(fixtures_dir), '--archive', tmp/'a.db', '--out-dir',
   tmp/'out', '--as-of', '2026-08-21'])` returns 0; out dir contains 8
   *.card.txt, 8 *.card.html, and deadlines.ics with 7 VEVENTs (all fixtures
   except scam_gift_card have deadlines).
2. After that scan, `main(['search', 'CP2000', '--archive', ...])` exit 0 and
   stdout names the IRS letter; `show` of its doc_id prints a card containing
   'LIKELY_LEGITIMATE' or the sender name; `show` of 'nope' returns 1.
3. `export-ics` writes a parseable calendar; byte-identical when run twice.
4. Web: TestClient GET / is 200 and contains an upload form; POST /letters
   with irs_cp2000.txt upload redirects to a card page containing
   '$2,473.00'; GET /deadlines.ics parses.
5. `run(host='0.0.0.0')` raises ValueError without starting a server.
6. Bad subcommand and bad --as-of exit 2 with a usage message on stderr.

---

## Fixtures (built, frozen)

8 letters in `tests/fixtures/`, each `<name>.txt` + `<name>.expected.json`:

| fixture | sender | verdict | primary deadline | amount due |
|---|---|---|---|---|
| irs_cp2000 | us-irs | LIKELY_LEGITIMATE | 2026-09-04 explicit | 2473.00 |
| ssa_overpayment | us-ssa | LIKELY_LEGITIMATE | 2026-09-02 computed (+60/+5 secondary 2026-10-07) | 3180.00 |
| medicaid_redetermination | us-oh-medicaid | LIKELY_LEGITIMATE | 2026-09-14 computed | none |
| uscis_rfe | us-uscis | LIKELY_LEGITIMATE | 2026-11-05 explicit | none |
| collections_midland | us-midland-credit | LIKELY_LEGITIMATE | 2026-09-07 computed (receipt-anchored) | 1247.63 |
| utility_shutoff | us-comed | LIKELY_LEGITIMATE | 2026-09-02 explicit | 412.87 |
| scam_gift_card | us-irs (impersonation) | LIKELY_SCAM | none (48 hours) | 1980.00 |
| scam_lookalike_domain | us-irs (impersonation) | LIKELY_SCAM | 2026-08-24 computed | none (refund bait) |

Sidecar schema: `{"fixture_id", "description", "expected": {"sender_id",
"scam_verdict", "scam_signals" (minimum set), "notice_date", "deadline"
({due_date, basis} or null), "other_deadlines", "amount_due" (string or null),
"identifiers" (minimum [{kind, raw_text}]), "phones" (minimum, normalized),
"urls" (minimum, normalized hosts), "evidence_items_min", "must_contain"
(verbatim strings, checked against newline-to-space-joined text)}`.

## Definition of done (each module)

* `python3 -m pytest tests/test_m<N>_*.py` passes offline in this container.
* The full suite `python3 -m pytest` still passes (you broke nobody).
* Public API matches this SPEC exactly (names, signatures, semantics).
* Module docstring documents any honest gap (e.g. M1's scanned-PDF
  rasterization gap, M5's argos-model gap).
* After M6+M7: `python3 -m mailroom.cli scan tests/fixtures --out-dir
  /tmp/mailroom-demo --archive /tmp/mailroom-demo/a.db --as-of 2026-08-21`
  produces 8 cards, 2 marked LIKELY SCAM, and a 7-event deadlines.ics.
