# Mailroom

An offline reader for official mail.

Point Mailroom at a folder of letters -- text files, born-digital PDFs, or
photos (with OCR installed) -- and it produces one **action card** per letter:

- **who sent it**, identified against a bundled registry of real senders
  (IRS, SSA, USCIS, state Medicaid agencies, utilities, major collectors),
  never guessed by a model;
- **what it says**, in at most four sentences at roughly a 5th-grade reading
  level;
- **the deadline**, as a real calendar date, with the computation shown
  ("30 days from the notice date August 15, 2026: September 14, 2026");
- **the amount owed**, if any, quoted verbatim from the letter;
- **what to do next**, as fixed plain-language steps;
- **REAL or LIKELY SCAM**, decided by a deterministic rules engine, with the
  specific evidence quoted ("payments are only accepted by Apple gift card");
- **a documents-to-gather checklist** when the letter is a request for
  evidence (Medicaid renewals, USCIS RFEs).

Deadlines export as an `.ics` calendar feed with alarms at -7, -3, and -1
days. Every letter lands in a local SQLite full-text archive, so "what did
SSA send me in March" is a search query.

## Who it is for

People who receive high-stakes official mail and cannot risk misreading it:
immigrant families, elderly readers, and the adult children helping either.
These letters are written at a 14th-grade reading level, bury the deadline in
paragraph six, and arrive interleaved with scam mail engineered to look
identical. Missing the real deadline can mean losing health coverage; paying
the fake letter means losing money.

These same readers will never paste a letter carrying an SSN and an A-number
into a cloud chatbot -- correctly. So **nothing leaves the machine**: OCR,
extraction, scam screening, summarization, search, and the web UI all run
locally. The web UI refuses to bind anything but loopback, *and* refuses any
request that did not come from this machine, however it was started. The only
network call Mailroom can ever make is to a local Ollama daemon at
`127.0.0.1` -- a loopback address it validates, over a client that ignores
any ambient HTTP proxy -- and only if you opt in with `--llm ollama`.

## The architecture: the model reads, the code decides

This is the load-bearing rule of the whole product:

> Every number, date, dollar amount, deadline, case number, and sender
> identity that appears on an action card is produced by **deterministic
> code** -- regex, dateparser, a registry lookup, arithmetic -- operating on
> the OCR text, and carries provenance (page and character span) back into
> that text.

The model has exactly two jobs, both fenced:

1. **Labelling blocks** of the page (SENDER, DEADLINE, EVIDENCE_REQUEST, ...)
   from a closed enum. An unknown label is coerced to OTHER; a malformed
   reply discards itself. The label choices affect which section a block
   shows up in, never any value.
2. **Writing the plain-language summary sentences.** These are the only
   model-authored words a reader ever sees, and they pass through a
   validator first.

### The validator

`mailroom/llm/validate.py` screens every generated sentence,
reject-by-default:

- Every numeric token (`$2,473.00`, `1,247`, `2026`) must equal a **whole**
  number token of the letter, or a *sanctioned rendering* of an extracted
  fact or a code-computed deadline -- the same value written the several ways
  a careful writer might (`$2,473.00`, `2,473.00`, `$2,473`). Grounding is by
  token, not by substring: `1-800-829-8310` is a phone number, not a licence
  to write "you owe 8310 dollars", and `$2,473.00` does not license "473.00".
- Numbers written as **words** are screened the same way. "You must reply
  within ninety days" is converted to 90 and rejected when the letter says
  30; a run of number words this code cannot convert is rejected outright. So
  is a scale word stuck onto a real number ("2,473 million").
- **Dates are screened as dates, in every shape the extractor parses** --
  `September 4, 2026`, `Sept. 4 2026`, `4 September 2026`, `9/4/2026`,
  `2026-09-04`, and a month plus an ordinal word ("the fourth of September").
  A date is checked against the *set of dates the letter actually carries*,
  not decomposed into two- and four-digit fragments that ground on a ZIP code.
- A date attached to an **instruction** ("reply by", "send", "due") must be a
  deadline date, and `summarize_letter` applies a second, stricter screen: it
  must be the deadline the card itself will print. The summary paragraph and
  the deadline box cannot disagree.
- Sanctioned renderings are what make a **computed** deadline sayable:
  "September 14, 2026" appears nowhere in the Medicaid letter, but it is the
  long-date form of notice date + 30 days, computed by code with the
  arithmetic shown -- so `build_action_card` passes the assembled `Deadline`
  objects into the validator, and a sentence may then state that date.
- A token shaped like a Social Security number is **always** a violation,
  even when it appears verbatim in the letter. Summaries are read aloud,
  printed, and archived; repeating an SSN there has no upside. SSN facts are
  also stripped from the prompt before it is built, so on the `--llm ollama`
  path the digits never leave the process at all.
- A second screen rejects invented proper nouns: a model that writes "the
  Department of Justice" about a utility bill is caught even though it
  invented no digits.

A failing reply gets exactly one retry with the violations appended to the
prompt. If it fails again -- or the model backend is unreachable at all --
the card ships a deterministic **template summary** built entirely out of
fact renderings, flagged `summary_is_fallback` so the card says so. No
unvalidated sentence has a code path to the reader.

The end-to-end test suite enforces this as a product property:
`tests/test_e2e_pipeline.py::test_no_card_contains_an_ungrounded_number`
re-runs the real validator over every fixture card's summary (with that
card's own deadlines), then audits every other user-visible string -- next
steps, checklist, deadline computations, scam evidence, and the fully
rendered card -- and fails if any number on it is absent from the source
letter and not a verifiable deterministic computation. Companion tests tamper
a card with an invented amount, a number spelled out in words, a fabricated
date in five different shapes, an echoed SSN, and a grounded-but-wrong
deadline ("reply by October 31" when the computed deadline is September 14),
and assert the audit catches each one.

### Adapter seams

Every capability that needs heavyweight machinery is behind a protocol with
a real implementation and a deterministic offline one:

| Seam        | Real backend                        | Offline backend (used by all tests)           |
|-------------|-------------------------------------|-----------------------------------------------|
| OCR         | `TesseractOcrBackend` (pytesseract) | `FixtureOcrBackend` (**test-only**, see below) |
| LLM         | `OllamaBackend` (`/api/chat`, `format=json`) | `ScriptedBackend` (default; deterministic)     |
| Translation | `ArgosTranslationBackend` (argostranslate) | `IdentityTranslationBackend` (English)         |

`FixtureOcrBackend` answers an image by reading a `.txt` file of the same
stem. That makes it a perfect test double and a dangerous default, so it now
requires an explicit `fixture_dir` and no shipping code path constructs one:
the CLI needs `--ocr fixture --fixture-dir DIR`, and the web UI never uses it.
When it was the default, a photo named `ssa_overpayment.jpg` was answered with
the bundled SSA test letter -- a complete, confident card, with a sender, a
deadline and an amount, none of which came from the user's file. Without
tesseract installed, an image now fails loudly instead: `.txt` letters and
PDFs with a text layer never touch an OCR backend and still process normally.

The test suite passes with zero network access, zero model weights, and no
tesseract binary installed. The offline LLM stack is not a mock of the
product; it *is* a fully working configuration of the product.

### Pipeline

```
letter file --(ingest + OcrBackend)-->  Document (canonical text + spans)
  --(llm: segment + classify, labels only)--> TextBlocks
  --(extract: pure code)---------------> ExtractedFacts + Deadlines
  --(sender: registry lookup)----------> SenderMatch ("claims to be")
  --(sender: rules engine)-------------> ScamAssessment
  --(llm: summarize -> VALIDATOR)------> 4 plain sentences
  --(card: assemble + fixed steps)-----> ActionCard
  --(outputs)--------------------------> .ics / SQLite FTS archive / renderers
```

One call runs the whole thing:

```python
import datetime as dt
from mailroom.pipeline import Backends, process_document

card = process_document(
    "letters/notice.txt",
    Backends.offline(),          # or Backends.real() with tesseract + Ollama
    as_of=dt.date.today(),
)
# Backends.offline() has NO OCR engine: text letters and text-layer PDFs work,
# and an image raises OcrUnavailableError naming tesseract. Pass
# Backends.offline(fixture_dir=...) only in tests.
print(card.deadline.due_date, card.deadline.computation)
```

A sender match means "the letter claims to be from this sender and matches
its letterhead" -- it is **not** a legitimacy finding. The scam engine runs
regardless of the match: the gift-card fixture matches the IRS letterhead
with 95 percent confidence and is still verdict LIKELY_SCAM, because
letterheads are exactly what scammers copy.

## Install

Python 3.11+. From this directory:

```bash
cd /home/user/ai-text-classification-rnn/products/mailroom
pip install -e .            # runtime dependencies
pip install -e '.[test]'    # + pytest, to run the suite
```

Optional, for the real backends (none are required for the offline stack):

- **OCR of photos/scans**: install the `tesseract` binary
  (e.g. `apt install tesseract-ocr`); `pytesseract` is already a dependency.
- **Local LLM**: install [Ollama](https://ollama.com), then
  `ollama pull llama3.2:3b` and `ollama serve`.
- **Translation**: `pip install argostranslate` and install the language
  packages you need.

## Usage

```bash
# Read every letter in a folder, write cards + a calendar, archive everything.
# Cards are named <stem>.<short doc id>.card.txt so two letters called
# notice.txt in different subfolders cannot overwrite each other.
python3 -m mailroom.cli scan letters/ --out-dir cards/ --archive ~/.mailroom/archive.sqlite3

# The bundled demo letters work with no OCR and no model installed:
python3 -m mailroom.cli scan tests/fixtures --out-dir /tmp/mailroom-demo \
    --archive /tmp/mailroom-demo/a.db --as-of 2026-08-21

# Machine-readable output
python3 -m mailroom.cli scan tests/fixtures --json --archive /tmp/mailroom-demo/a.db

# Search the archive ("what did SSA send me in March")
python3 -m mailroom.cli search "overpayment" --archive /tmp/mailroom-demo/a.db

# Print one card
python3 -m mailroom.cli show DOC_ID --archive /tmp/mailroom-demo/a.db

# Export every archived deadline as a calendar with -7/-3/-1 day alarms
python3 -m mailroom.cli export-ics --archive /tmp/mailroom-demo/a.db --out deadlines.ics

# List the bundled sender registry
python3 -m mailroom.cli senders
```

The local web UI (loopback only, no JavaScript required):

```bash
python3 -c "from mailroom.web import run; run()"   # http://127.0.0.1:8899
```

Upload a letter, get its card page, search, and download the `.ics` feed.
`run(host=...)` raises for any non-loopback host by design -- and so does the
app itself: `create_app()` refuses any request whose peer is not loopback, or
whose `Host` header is not a loopback name, so
`uvicorn mailroom.web:create_app --factory --host 0.0.0.0` serves 403 to the
network rather than serving somebody's mail to the coffee shop.

### Pointing it at Ollama

```bash
python3 -m mailroom.cli scan letters/ --llm ollama --ocr tesseract
```

`--llm ollama` talks to `http://127.0.0.1:11434` with model `llama3.2:3b`
(both set in `mailroom/config.py` and overridable with `$MAILROOM_OLLAMA_HOST`
/ `$MAILROOM_OLLAMA_MODEL`; construct `mailroom.llm.OllamaBackend(host=...,
model=...)` directly, or use `mailroom.pipeline.Backends.real(ollama_host=...,
ollama_model=...)`, to override them programmatically). The request uses
`/api/chat` with `stream=false` and `format="json"` (or a JSON schema for
structured output). Everything the model returns is still validated --
switching to a real model changes the prose quality, never the numbers,
because the numbers never come from the model.

The request body is the whole letter, so two things about that call are
security properties rather than conveniences:

- **The host must be loopback.** `OllamaBackend` raises for anything else
  unless you pass `allow_remote=True` yourself; nothing in the CLI, the web
  UI, or `Backends.real` sets it.
- **No proxy can see it.** The client is built with `trust_env=False`, so an
  ambient `HTTP_PROXY` -- normal on corporate, school and managed machines --
  cannot intercept a call to `127.0.0.1` and take the letter with it.

If the daemon is down, letters do not fail: block labelling falls back to
"every block is OTHER", the summarizer falls back to the deterministic
template summary, and the card says so. Every number on the card is produced
by code, so a missing model costs legibility, not correctness.

## Running the tests

```bash
cd /home/user/ai-text-classification-rnn/products/mailroom
python3 -m pytest            # full suite, fully offline
python3 -m pytest tests/test_e2e_pipeline.py -v   # the end-to-end thesis tests
```

The suite (619 tests, no skips) requires no network, no model weights, no
tesseract, no poppler, and no argos models. It covers every module plus an
end-to-end run of all 8 fixture letters -- six realistic legitimate notices
(IRS CP2000, SSA overpayment, Ohio Medicaid redetermination, USCIS RFE,
Midland collections, ComEd shutoff) and two scams (gift-card demand,
look-alike domain refund bait).

## What is NOT implemented yet

Stated plainly, because this tool's users deserve honesty more than most:

- **Scanned-PDF rasterization.** Born-digital PDFs work (pdfplumber text
  layer). A scanned PDF needs rasterization (poppler/pdf2image), which is
  not wired; `TesseractOcrBackend` raises `OcrUnavailableError` naming the
  gap. Photos (`.png`/`.jpg`/...) OCR fine once tesseract is installed, and
  fail loudly, per file, when it is not -- a photo is never answered from
  some other document.
- **Live-model verification.** `OllamaBackend` matches the documented
  `/api/chat` contract and is unit-tested against recorded payload shapes,
  but no Ollama daemon exists in the build container, so it has never been
  run against live weights here. The scripted backend is the proven path.
- **Real translation.** `--language` is wired end to end: the CLI builds an
  `ArgosTranslationBackend`, and `translate_card_fields` re-screens every
  translated summary sentence, next step, and checklist item for numeric
  drift, keeping the English original when a number changes, moves, or
  disappears. argostranslate and its language packs are not installed here,
  so `--language es` prints one warning line naming that and writes the card
  in English. It is no longer silently ignored. The English disclaimer is
  always present regardless.
- **Web uploads of images/scans** need the tesseract binary, which this
  container does not have; such an upload returns a 400 page saying so in
  plain language. `.txt` (any of UTF-8, cp1252, latin-1) and born-digital PDF
  uploads work.
- **Multi-page letters** are handled by the code paths (spans are page-local,
  blocks are classified per page) but every bundled fixture is single-page,
  so multi-page behavior is untested beyond unit level.
- **The sender registry is a bundled snapshot** (49 senders), not a
  comprehensive database, and its phone/ZIP/domain lists are incomplete for
  the senders it does have. Anyone not in it comes back UNVERIFIED, which is
  a statement about the registry, not about the letter. Because the registry
  is incomplete by construction, a mismatch against it can no longer produce
  a LIKELY_SCAM verdict on its own: `PHONE_MISMATCH`, `RETURN_ZIP_MISMATCH`
  and `NON_OFFICIAL_DOMAIN` are capped at UNVERIFIED, and a scam verdict
  always requires at least one signal read off the letter's own content.
- **`mailroom forget`.** There is no command to delete one letter from the
  archive, and the web UI keeps the original uploaded file (see "Where your
  letters live" below). Removing a letter today means deleting the archive
  file and the upload by hand.

## Accuracy and limitations

**Mailroom is not legal advice, tax advice, or immigration advice.** It
explains what a letter says and what deadline the letter's own words imply.
Every card and every calendar entry carries this disclaimer.

- **Verify deadlines against the letter.** The computation is shown on the
  card ("How we got this date: ...") precisely so a human can check it.
  Receipt-anchored deadlines ("within 30 days of receiving this notice")
  are computed from the notice date -- the earliest possible start -- and
  say so; the true deadline may be later, never earlier. When a letter and
  this tool disagree, the letter wins.
- **UNVERIFIED does not mean fake.** It means the sender is not in the
  bundled registry or did not match cleanly. Plenty of real mail -- a small
  county office, a local hospital, a landlord's lawyer -- will be
  UNVERIFIED. The card's next step for these is to look up the sender's
  number yourself and ask; it is never "ignore this."
- **LIKELY_SCAM is a strong signal, not a verdict of record.** It fires on
  concrete evidence (gift-card demands, look-alike domains, threat
  language, mismatched phone numbers) that is quoted on the card so you can
  judge it yourself. Scammers adapt; a letter passing every rule is not
  thereby proven real.
- **OCR can misread.** Confidence is tracked per word, but a crisp photo of
  a bad photocopy can still yield wrong digits. The card quotes the raw
  matched text next to every amount and date so errors are visible.
- **The summary is commentary.** The load-bearing values are the fact
  fields on the card (deadline, amount, sender), which carry provenance to
  a page and character span in the source text. If a summary sentence and a
  fact field ever disagree, trust the fact field, then the letter itself.
  The validator now enforces that they cannot disagree about the deadline,
  and that no number in a sentence is ungrounded -- but grounding proves a
  number came from the letter, not that the sentence around it is true.

### Known ways Mailroom can be wrong

These are reproduced behaviours, not hypotheticals. They are listed because
this tool's readers deserve to know where its edges are.

- **A deadline this tool cannot compute is announced, not hidden.** Three
  common phrasings still yield no date: an anchorless "return the form within
  30 days" (there is no defensible date to count from), "within 30 business
  days" (no holiday calendar), and any deadline expressed in hours. In every
  such case the card now prints **"WE DID NOT FIND A DEADLINE IN THIS
  LETTER"** and says to read the letter yourself; the business-day case also
  names the window and tells you to count it on a calendar. A card that
  simply omitted the section used to read as "this letter has no deadline".
- **The notice-date anchor.** A computed deadline needs a notice date. When a
  header line labels one ("Notice date:", "Bill date:", "Date of this
  letter:"), that is used. When nothing is labelled and exactly one date sits
  in the header, that date is used and the computation line says so in
  words -- "...the first date printed on the letter (no notice date was
  labelled)". When two unlabelled dates sit in the header, Mailroom computes
  **no** deadline rather than guessing which one is the anchor.
- **The amount due is cue-driven and conservative.** It is read from a label
  ("Amount due:", "you owe", "overpayment of") within that label's own
  sentence, and money introduced as already paid or credited is skipped. It
  errs toward showing nothing: an abbreviation ending in a period ("Midland
  Credit Management, Inc. $1,247.63") ends the label's sentence early, and
  the card then shows no amount. Read the letter for the figure whenever the
  card shows none.
- **A letter renamed is a letter re-added.** A card's identity is a hash of
  the file NAME plus its text. Rename a letter and re-scan it, or scan both a
  photo and its transcript, and you get two archive rows and two calendar
  events for one piece of mail.
- **`search` requires every word.** "what did SSA send me in March" matches
  only letters containing all of those words. Search for a distinctive term
  ("overpayment", "renewal", a case number) instead.

### Where your letters live

Nothing leaves the machine -- and it is worth knowing exactly where on the
machine things land:

- `~/.mailroom/archive.sqlite3` (or `$MAILROOM_ARCHIVE`, or `--archive`): the
  card, the full letter text, and the search index for every letter scanned.
  Created `0600` inside a `0700` directory, so no other account on a shared
  computer can read it. Social Security numbers are masked before anything is
  written -- in every form, including the `546-22-9187A` shape SSA prints as a
  claim number, and the separator-free forms real OCR produces.
- `~/.mailroom/uploads/`: the web UI keeps the **original file** of everything
  uploaded through it, byte for byte. This is the one place redaction is
  deliberately not applied: it is your letter as it arrived. `0700`/`0600`,
  never pruned, and a failed upload is deleted immediately. Delete files here
  by hand when you no longer want them.
- `--out-dir`: the printable `.card.txt`/`.card.html` files and
  `deadlines.ics`, written `0600`. These are snapshots -- the "N days from
  today" countdown in a file on disk was true when it was written. The card
  served by the web UI recomputes it every time you open the page.
- Calendar export contains **no letter Mailroom judged a scam**, and names an
  UNVERIFIED letter "Unverified letter" rather than the agency it claims to
  be from. A calendar reminder outlives the card that explained it.

When in doubt, contact the sender using a phone number you look up
yourself -- never one printed on a suspicious letter -- or talk to a
qualified professional or a legal aid organization.

## Repository layout

```
mailroom/
  types.py         shared vocabulary: OcrPage, ExtractedFact, Deadline, ActionCard ...
  config.py        paths, defaults, the disclaimer
  testing.py       fixture loaders and the fact-span invariant checker
  pipeline.py      Backends + process_document: file in, ActionCard out
  ingest/          M1: discovery, PDF text layer, OCR backends
  sender/          M2: registry loading, letterhead identification, scam rules engine
  extract/         M3: dates, deadlines, money, identifiers, phones, URLs (pure code)
  llm/             M4: Ollama/scripted backends, block labelling, summary + VALIDATOR
  outputs/         M5: .ics builder, SQLite FTS5 archive, translation seam
  card/            M6: card assembly, fixed next-steps, text/HTML renderers
  cli.py, web.py   M7: argparse CLI and loopback-only FastAPI UI
data/senders.json  the bundled sender registry
tests/fixtures/    8 realistic letters + expected-value sidecars
SPEC.md            the frozen build contract the modules were written against
                   (deliberate, documented deviations: --ocr defaults to
                   tesseract rather than the fixture backend, and
                   FixtureOcrBackend requires an explicit fixture_dir)
DEMO.md            a 60-second scripted demo
```
