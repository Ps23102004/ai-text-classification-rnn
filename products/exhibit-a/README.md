# Exhibit A

Issue-scoped evidence selection over your own message archive. Offline.
The model selects; the code copies.

## What it is, and who it is for

Your lawyer says "send me every text about the late pickups." You have four
years of iMessages, a WhatsApp export, an email archive, and photos with
timestamps. Today people spend weekends screenshotting messages one at a
time into a Word document. Enterprise eDiscovery does this properly but is
priced for law firms and requires handing an outside vendor your complete
intimate archive -- sexual, medical, financial, your children -- 99% of
which is irrelevant to the case.

Exhibit A is for the person in a custody dispute, a landlord dispute, a
workplace harassment claim, or an insurance fight. It runs entirely on your
own machine:

1. **Connectors** normalize every source (WhatsApp exports in both iOS and
   Android formats, mbox email, iMessage `chat.db`, generic CSV, photo
   EXIF timestamps) into one local SQLite event store. Bodies are stored
   verbatim -- no trimming, no unicode normalization, nothing.
2. You describe the issue in plain words and optionally tag a few example
   messages as seeds.
3. **Hybrid retrieval** (SQLite FTS5 BM25 + a vector index, fused by
   reciprocal rank) cuts thousands of messages to a few hundred
   candidates. Each candidate is expanded into a **thread window** --
   the messages around it -- because "again?" is only judgeable in context.
4. A **per-message relevance pass** scores each window: a local LLM via
   Ollama if you run one, or the built-in deterministic stand-in. A
   scoring failure is flagged for human review, never treated as a zero.
   Short messages that retrieval could never surface are recovered by
   **neighbour promotion**: anything sitting next to a strong hit gets
   judged too.
5. **Calibration, the visible kind:** you hand-label about 40 sampled
   messages (seeing the same context the model saw), the tool shows you
   the precision/recall curve with confidence intervals, and you pick
   your own threshold -- or accept the recall-first default.
6. Surviving messages are clustered into **incidents** by time-gap
   segmentation, so the output reads as nine events, not forty
   disconnected lines.
7. The deliverable is a numbered **exhibit PDF** with verbatim message
   text and a sha256 content hash per entry, plus a JSON sidecar, plus a
   **coverage report** stating which date ranges of your archive contain
   no data at all.
8. `exhibit-a verify` re-derives every quoted character from the store and
   fails loudly on a single-character difference.

See `DEMO.md` for a real, unedited end-to-end transcript.

## The two rules

**Rule 1 -- the model selects; the code copies.** Evidence text in an
exhibit is copied byte-for-byte from the event store by deterministic code
(`assemble_exhibit` re-fetches every event and re-verifies its hash before
copying). The model never rewrites, summarizes-in-place, paraphrases,
corrects a typo, or emits any string that lands in an evidence block. Its
entire authority is: a relevance score with a rationale (kept for audit,
structurally excluded from exhibits -- `ExhibitEntry` has no field that
could carry it), and a proposed incident label, always rendered with the
`[model-proposed]` marker. Every entry carries a content hash traceable to
its source row; verification re-derives every quoted character from the
store. When opposing counsel asks whether an AI touched the evidence, the
answer is: an AI *chose which* verbatim messages to include (and its
choices are measured and disclosed); deterministic, testable code produced
every quoted character, and you can re-derive all of them from the source
data right now.

**Rule 2 -- never claim completeness.** The tool reports what it selected,
at what threshold, with what measured recall on the labeled sample (with
confidence intervals), and which date ranges have no data. Every exhibit
manifest embeds this statement verbatim, and the `Exhibit` type refuses to
construct without it:

> This exhibit contains the messages selected by the process described in
> this manifest, at the stated relevance threshold, from the data actually
> ingested into the local store. It is NOT a statement that these are all
> of the relevant messages that exist, and it is NOT a statement that the
> ingested data is complete. Measured recall applies only to the labeled
> calibration sample. Consult the coverage report for date ranges in which
> the ingested sources contain no data at all.

## The calibration story (why "estimated messages missed" is the headline)

Any tool in this space will show you what it found. The number that
actually decides cases is what it *did not* find -- and most tools stay
silent there, which is a quiet claim of completeness.

Exhibit A's relevance pass produces a score per message. A threshold turns
scores into a selection, and every threshold is a trade: lower catches more
relevant messages (recall) at the cost of more junk to review (precision).
Instead of hardcoding that trade, the tool makes you the measuring
instrument:

- It draws a **stratified sample** (~40 messages) across the score range --
  deliberately not uniform-random, which would waste your labels on obvious
  cases and starve the decision boundary. Because stratification skews the
  sampling distribution, every statistic is **Horvitz-Thompson weighted**
  back to the judged population; an unweighted average over that sample
  would be biased, and there is a test in the suite designed to catch
  exactly that mistake.
- You label those messages by hand, in context, without seeing the scores.
- The tool sweeps every threshold and prints the weighted
  precision/recall curve with **Wilson confidence intervals** (on Kish
  effective sample sizes -- weighted labels carry less information than raw
  counts, and the intervals say so).
- The default policy picks the highest threshold whose measured recall
  still clears 0.90, and states its reasoning: in evidence work, missing a
  relevant message is worse than reviewing extra ones. You can override it
  with your own threshold; the manifest records the number actually used.
- The headline is then **"estimated relevant messages missed at this
  threshold: X (95% interval A to B)"** -- the weighted false-negative
  estimate, with the recall interval propagated through it, plus the
  explicit caveat that it covers only judged messages and cannot count what
  retrieval never surfaced or what was never ingested.

That number is honest in a way "we found 140 messages" never is. In the
end-to-end test suite, a deliberately imperfect simulated judge misses 5
truly relevant messages; the tool -- knowing only 40 labels -- reports an
interval of 0.06 to 12.2 missed, which brackets the truth. That property is
asserted as a test, not just described here.

## Install

Python 3.11+. From this directory:

    pip install -e .

Dependencies (pinned in `pyproject.toml`): numpy, rapidfuzz,
python-dateutil, jinja2, reportlab, tzdata. Dev extras: pytest,
pytest-cov. Nothing else, and nothing that phones home.

## Usage

The 30-second version -- the whole pipeline against the bundled synthetic
corpus, offline, verified at the end:

    exhibit-a demo --out ./demo-out

On your own archive:

    exhibit-a --data-dir ./mycase ingest ~/export/whatsapp-chat.txt ~/mail.mbox \
        --tz America/New_York --self-name "Priya" --self-addr priya@example.com
    exhibit-a --data-dir ./mycase issue set "late pickups and missed handoffs" \
        --seed ev_0123456789abcdef
    exhibit-a --data-dir ./mycase search                    # preview candidates
    exhibit-a --data-dir ./mycase judge --backend keyword   # or --backend ollama
    exhibit-a --data-dir ./mycase calibrate                 # interactive y/n/skip
    exhibit-a --data-dir ./mycase incidents
    exhibit-a --data-dir ./mycase exhibit --out exhibit.pdf --text
    exhibit-a --data-dir ./mycase verify --manifest exhibit.pdf.manifest.json
    exhibit-a --data-dir ./mycase coverage

Every subcommand accepts `--json` for machine-readable output and `--help`
for its flags. Exit codes: `0` success, `1` operational problem (missing
prerequisite, judge failures needing review, failed verification), `2`
usage error. The `--data-dir` holds the store and run state; the store file
is chmod 600.

Programmatic use: `exhibit_a.pipeline.run_case()` runs the same path in one
call (ingest through verify) and returns every intermediate artifact.
Human labeling enters through a `label_provider` callback; the end-to-end
tests in `tests/test_e2e_pipeline.py` are the reference usage.

## Pointing it at real models

This container ships **no model weights**; both model seams are adapters
with deterministic offline implementations that the whole test suite runs
on.

**Judging (LLM).** Run [Ollama](https://ollama.com) locally, pull a model,
then:

    exhibit-a --data-dir ./mycase judge --backend ollama \
        --ollama-base-url http://127.0.0.1:11434 --ollama-model llama3.1:8b

The backend POSTs to `/api/chat` with `format=json` and temperature 0, and
**refuses at construction time to talk to any non-loopback host** -- that
is a `PrivacyError`, not a warning. This is the only network capability in
the entire codebase. The default `--backend keyword` is a deterministic
keyword-overlap heuristic whose every rationale states that it is not a
language model; it keeps the tool runnable with no model installed, at
visibly lower precision.

**Embeddings.** The default `--embedding-backend offline` is
`HashingNgramEmbedder`: a real, deterministic character-n-gram + word
hashing vectorizer (numpy, no weights, no downloads). It is a **weaker
stand-in for a real embedding model** -- it captures lexical similarity
only, no semantics -- but it is a real vectorizer, not random noise, so the
retrieval-quality tests mean something. If you install
`sentence-transformers` (and accept its weights on your disk), pass
`--embedding-backend sentence-transformers` to slot the real model in
behind the same protocol. BM25 does not need either; retrieval always
fuses both rankers.

## What is NOT implemented

- No connectors yet for Signal, Telegram, Instagram/Facebook JSON
  exports, or SMS XML backups (`SourceKind` reserves enum members for the
  latter two). Generic CSV is the escape hatch.
- iMessage `attributedBody` typedstream decoding: messages whose text
  lives only in that blob (rare; NULL `text` column) are counted and
  reported, not decoded.
- No OCR and no image content analysis. Photos contribute their EXIF
  capture time as timeline events; the pictures themselves are not read.
- No PDF text-layer extraction on verify: verification reads the JSON
  sidecar (exact bytes), not text scraped back out of the PDF -- that is a
  design decision, not a gap.
- No GUI. Terminal only.
- No redaction workflow: the exhibit quotes selected messages in full.
  Review before filing.
- The demo labels its calibration sample from the corpus's bundled ground
  truth so it can run unattended. The real tool has no ground truth for
  your life; you label.

## Limitations, and the legal part (read this)

- **This is a preparation tool, not eDiscovery, and not certification.**
  It does not preserve chain of custody from the original device, does not
  produce load files, Bates numbering, or a custodian affidavit, and its
  hash verification covers the path from *its own store* to the exhibit --
  not the path from your phone to the export file. Courts have rules about
  authenticating message evidence; those rules, not this tool, decide what
  is admissible.
- **Verify everything with your attorney before relying on it.** What is
  relevant to your case is a legal judgment. This tool's relevance scores
  are a reading aid for making your lawyer's review tractable, not a legal
  opinion, and its selection is only as good as the archive you fed it,
  the words you used to describe the issue, and the labels you gave it.
- **The tool never claims completeness, and neither should you.** Measured
  recall applies to the labeled sample and, via weighting, to the judged
  population only. Messages that were deleted before export, live on a
  device you did not export, fall in a coverage gap, or were never
  surfaced by retrieval are invisible to every number printed. If you
  represent the output to anyone as "all the messages," you are making a
  claim the tool explicitly did not make.
- **Selection is itself a choice opposing counsel may probe.** Exhibit A
  makes that choice auditable: the manifest records the threshold, the
  backends, the measured recall/precision with intervals, and the missed-
  message estimate; judgments and rationales persist in the store for
  audit. Auditable is not the same as unchallengeable.
- **Synthetic corpus.** Every name, message, and event in the test corpus
  is fabricated for testing. No real conversations are included.
- **Privacy stance.** Everything runs on your machine. No telemetry, no
  CDN assets, no cloud, no outbound HTTP except the loopback-only Ollama
  backend you may configure. The store file is created chmod 600. The test
  suite runs with no network at all. Treat the `--data-dir` with the same
  care as the exports themselves: it contains your messages.

## Layout

    exhibit_a/types.py       the shared contract (events, judgments,
                             incidents, exhibits; hashing canonicalization)
    exhibit_a/connectors/    M1: WhatsApp, mbox, CSV, iMessage, photo EXIF
    exhibit_a/store/         M2: SQLite event store, FTS5, integrity checks
    exhibit_a/retrieve/      M3: hashing-ngram embedder, vector index, RRF
    exhibit_a/judge/         M4: prompts, Ollama/keyword/scripted backends,
                             neighbour promotion
    exhibit_a/calibrate/     M5: stratified sampling, labeling session,
                             weighted sweep, Wilson intervals, missed-
                             message estimate
    exhibit_a/incidents/     M6: time-gap segmentation, coverage report
    exhibit_a/exhibit/       M7: exhibit assembly, PDF/text/JSON renderers,
                             verification
    exhibit_a/pipeline.py    run_case(): the whole path in one call
    exhibit_a/cli.py         M8: the exhibit-a command
    tests/                   pytest suite incl. tests/test_e2e_pipeline.py;
                             conftest provides the shared corpus fixture
    tests/fixtures/          seeded deterministic corpus generator + the
                             committed 2,026-event synthetic archive
    SPEC.md                  module-by-module build contract
    DEMO.md                  real transcript of `exhibit-a demo`

## The test corpus

A seeded, deterministic, fully synthetic archive (nothing in it is real):
three years of family group chat, spouse SMS, newsletters, receipts and
work email -- with one seeded issue buried inside: a landlord ignoring a
black mold complaint across 43 messages in 9 incidents, spread over
WhatsApp (iOS and Android export formats), email, and SMS, including short
context-dependent messages ("again?", "it's back.", "any update?", "still
nothing") that are only judgeable with their surrounding thread, and 35
tagged hard negatives (a dishwasher-repair saga with the same landlord,
building notices from the same management domain, mold jokes). There is a
deliberate 127-day hole across all sources to exercise the coverage
report. Regenerate with `python3 tests/fixtures/make_corpus.py` -- output
is byte-identical.

## Development

    cd products/exhibit-a
    pip install -e .
    python3 -m pytest tests/

221 tests, all offline, all on the deterministic backends. The end-to-end
suite (`tests/test_e2e_pipeline.py`) runs the full pipeline twice -- once
with a perfect oracle judge to prove the plumbing loses nothing, once with
a deliberately imperfect judge to prove the statistics stay honest -- and
asserts, among other things, that every quoted character in the exhibit is
byte-identical to the store and that a single-character tamper is caught.

Python 3.11. No packages beyond `pyproject.toml`. No emoji in source or
CLI output. Type hints throughout; frozen dataclasses for structured data.
