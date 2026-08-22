# Exhibit A

Issue-scoped evidence selection over your own message archive. Offline.

Your lawyer says "send me every text about the late pickups" — and you have
four years of iMessages, a WhatsApp export, an email archive, and photos.
Exhibit A ingests all of it into one local store, finds the messages about
*your issue*, groups them into incidents, and produces a numbered exhibit
PDF with verbatim message text, a calibration report with measured recall,
and a coverage report saying which date ranges have no data at all.

## The two rules

**The model selects. The code copies.** Evidence text in an exhibit is
copied byte-for-byte from the event store by deterministic code. The model
(a local LLM you point at localhost, or the offline stand-in) only scores
relevance and proposes incident labels — clearly marked as proposals. Every
exhibit entry carries a sha256 content hash, and `exhibit-a verify`
re-derives every quoted character from the store. If a single character
differs, verification fails loudly.

**Never claim completeness.** The tool reports what it selected, at what
threshold, with what measured recall on the sample you hand-labeled — with
confidence intervals — and which date ranges contain no data. It will not
say "these are all the relevant messages," because it cannot know that.

## Privacy stance

Everything runs on your machine. No telemetry, no CDN assets, no cloud.
The only network connection the code is capable of making is to a local
Ollama server on 127.0.0.1, if you configure one; the backend refuses any
non-loopback host. The test suite runs with no network at all.

## Status

All eight modules are built and tested against the shared corpus:

| piece | state |
|---|---|
| `exhibit_a/types.py` — the full type contract | done, tested |
| `SPEC.md` — signatures + test cases for M1–M8 | done |
| `tests/fixtures/corpus/` — 2,026-event synthetic archive with ground truth | done, tested |
| M1 connectors, M2 store, M3 retrieval, M4 judge, M5 calibration, M6 incidents/coverage, M7 exhibit PDF, M8 CLI | done, tested (`python3 -m pytest tests/ -q`) |

## Quickstart

    exhibit-a demo --out ./demo-out

runs the whole pipeline — ingest, retrieve, judge (keyword heuristic),
calibrate (labeled from the corpus's own ground truth so it runs
unattended), cluster into incidents, render the exhibit PDF, and verify it
— against the bundled synthetic corpus, and prints the headline numbers.
That is the 30-second pitch; nothing in it touches the network.

On your own archive:

    exhibit-a --data-dir ./mycase ingest ~/whatsapp-export ~/mail.mbox
    exhibit-a --data-dir ./mycase issue set "late pickups and missed handoffs"
    exhibit-a --data-dir ./mycase judge --backend keyword   # or --backend ollama
    exhibit-a --data-dir ./mycase calibrate                 # interactive y/n/skip
    exhibit-a --data-dir ./mycase incidents
    exhibit-a --data-dir ./mycase exhibit --out exhibit.pdf --text
    exhibit-a --data-dir ./mycase verify --manifest exhibit.pdf.manifest.json

Every subcommand accepts `--json` (before or after the subcommand name) for
machine-readable output, and `--help` for its exact flags. Exit codes: `0`
success, `1` an operational problem (missing prerequisite, judge failures,
failed verification), `2` a usage error.

## Layout

    exhibit_a/            the package (types.py is the contract)
    tests/                pytest suite; conftest provides the `corpus` fixture
    tests/fixtures/make_corpus.py   seeded deterministic corpus generator
    tests/fixtures/corpus/          the committed synthetic archive
    data/                 runtime stores (created by the CLI; gitignored dbs)
    SPEC.md               module-by-module build contract

## The test corpus

A seeded, deterministic, fully synthetic archive (nothing in it is real):
three years of family group chat, spouse SMS, newsletters, receipts and
work email — with one seeded issue buried inside: a landlord ignoring a
black mold complaint across 43 messages in 9 incidents, spread over
WhatsApp (iOS and Android export formats), email, and SMS, including short
context-dependent messages ("again?", "still nothing") that are only
judgeable with their surrounding thread. There is a deliberate 127-day
hole across all sources to exercise the coverage report. Regenerate with
`python3 tests/fixtures/make_corpus.py` — output is byte-identical.

## Offline model stand-ins (honesty note)

This build runs with **no model weights installed**:

- Embeddings: `HashingNgramEmbedder`, a deterministic character-n-gram
  hashing vectorizer (numpy). It is a real vectorizer, not random noise —
  retrieval-quality tests mean something — but it captures lexical
  similarity only. It is a **weaker stand-in** for a real embedding model;
  a sentence-transformers backend slots in behind the same protocol when
  weights are available.
- Judging: `OllamaBackend` talks to a local LLM if you run one. The demo
  and tests use deterministic backends (`ScriptedBackend`, and a keyword
  heuristic that says so in every rationale). Expect noticeably better
  selection quality with a real local model.

## Development

    cd products/exhibit-a
    pip install -e .          # deps are pinned in pyproject.toml
    python3 -m pytest tests/ -q

Python 3.11. No packages beyond `pyproject.toml`. No emoji in source or
CLI output. Type hints throughout; frozen dataclasses for structured data.
