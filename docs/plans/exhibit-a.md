# Exhibit A — continuation plan

**Written:** 2026-08-22, against commit `d770bcd` plus uncommitted work in the tree
(`exhibit_a/pipeline.py`, `tests/test_e2e_pipeline.py`, a README edit — all untracked/modified at
the time of writing; `git status` will tell you whether they landed).
**Product root:** `/home/user/ai-text-classification-rnn/products/exhibit-a`
**Audience:** you, six months from now, with no memory of building this and no AI agent.

Everything in this document was read out of the actual code or produced by running the actual
commands on this machine. Where a number appears, it was measured, not remembered. Where
something does not work, it says so.

> **One thing was still in flight when this was written.** `exhibit_a/pipeline.py::run_case` and
> `tests/test_e2e_pipeline.py` appeared in the working tree during this session. I read them, ran
> them, and they work — the numbers in §1 and §5 are from my own runs. But `cli.cmd_demo` had not
> yet been rewired to use `run_case`, so there are two end-to-end code paths. Check §5 against the
> code before trusting it.

---

## 0. The two-minute orientation

Exhibit A takes your personal message archive (WhatsApp exports, an mbox, an iMessage `chat.db`,
a CSV, a folder of photos), ingests it into one local SQLite store, finds the messages about
*one issue you describe in plain words*, clusters them into incidents, and renders a numbered
exhibit PDF where every quoted character is hash-verified against the store.

Two rules govern the whole codebase. If you refactor away either one you have destroyed the
product's reason to exist:

1. **The model selects, the code copies.** A model only ever produces (a) a relevance score plus
   a rationale that is audit-only, and (b) a short proposed incident label that is always rendered
   next to `types.MODEL_PROPOSED_MARKER`. Evidence text in any output is copied byte-for-byte out
   of `EventStore` by `exhibit_a/provenance.py`, and every entry carries a sha256 that
   `verify_exhibit` re-derives from the store. `ExhibitEntry` has **no field** that could carry
   model text — that is structural, deliberate, and tested
   (`tests/test_types.py::TestExhibit::test_exhibit_entry_has_no_rationale_field`).
2. **Never claim completeness.** `types.NON_COMPLETENESS_STATEMENT` must appear verbatim in every
   exhibit manifest; `ExhibitManifest.__post_init__` refuses to construct otherwise.
   `CoverageReport.unknowns` must contain every sentence in `COVERAGE_BASE_UNKNOWNS`.

The contract is `exhibit_a/types.py` (781 lines). Read its docstrings before anything else.
The build contract is `SPEC.md` (923 lines) — modules M1..M8, with the test list for each.

### The honest headline

All eight modules are built, the suite is green, and the end-to-end demo produces a
hash-verifying PDF. **What is weak is selection quality, and it is weak because there are no
model weights on this machine.** With the shipped offline stand-ins the demo selects 140 messages
of which 41 of the 43 ground-truth relevant ones are present: recall 0.95, **precision 0.29**,
and it reports 49 incidents where the truth is 9. The plumbing is right; the judge is a word
counter. Section 9 is how you fix that with a real local model.

---

## 1. Real current state (measured 2026-08-22)

### Test suite

```
cd /home/user/ai-text-classification-rnn/products/exhibit-a
python3 -m pytest tests/ --no-header -o addopts="" -q
```

```
221 passed in 37.9s
```

**221 collected, 221 passed, 0 failed, 0 skipped, 0 xfail.** There is **no failing test to
report.** Two things worth knowing about that number:

- It was **207** for most of this session and became 221 when `tests/test_e2e_pipeline.py`
  (14 tests) landed mid-write. Run it yourself; do not trust the constant.
- I saw exactly one transient red, `test_e2e_pipeline.py::test_nothing_claims_completeness`, in a
  single full-suite run while that file was being edited under me. It passed in isolation
  immediately after and the next two full runs were clean (221/221 twice). It was in-flight work,
  not a flake in shipped code — but if you ever see that test red, check it in isolation first.

Per-file counts (from `--collect-only`):

| file | tests | covers |
|---|---:|---|
| `tests/test_corpus.py` | 9 | corpus fixture integrity, regeneration determinism |
| `tests/test_environment.py` | 5 | FTS5 present, deps import, forbidden deps absent, reportlab renders |
| `tests/test_types.py` | 19 | the type contract itself |
| `tests/test_m1_connectors.py` | 24 | five connectors + goldens |
| `tests/test_m2_store.py` | 14 | schema, dedup, FTS, integrity, thread windows |
| `tests/test_m3_retrieve.py` | 31 | embedder, index, RRF, retrieval recall, windows |
| `tests/test_m4_judge.py` | 33 | prompt, judging, promotion, Ollama privacy, keyword backend |
| `tests/test_m5_calibrate.py` | 15 | sampling, Wilson, weighted sweep vs census, threshold policy |
| `tests/test_m6_incidents.py` | 10 | segmentation, labels, coverage |
| `tests/test_m7_exhibit.py` | 24 | assemble, PDF, text/json, verify, tamper detection |
| `tests/test_m8_cli.py` | 17 | every subcommand, demo end-to-end |
| `tests/test_e2e_pipeline.py` | 14 | `run_case` end to end: ingest, promotion, calibration curve, missed estimate, oracle run recovering exactly 9 incidents, byte-identical bodies, tamper detection, determinism, uncalibrated run |

### The demo, actually run

```
exhibit-a demo --out ./demo-out     # 2.0 seconds wall clock
```

| measurement | value |
|---|---:|
| events ingested | 2026 |
| span | 2022-09-05 .. 2025-08-10 |
| candidates retrieved (limit 400) | 400 |
| messages judged (after 2 promotion rounds) | 516 |
| threshold chosen | 0.34 |
| weighted recall at threshold (on 40 labels) | 1.000, 95% CI [0.476, 1.000] |
| weighted precision at threshold | 0.406, 95% CI [0.170, 0.695] |
| exhibit entries | **140** |
| incidents | **49** |
| coverage gaps found | 1 (2023-11-10 .. 2024-03-19, 130 days) |
| `verify_exhibit` | PASS, 140 entries, 0 failures |

### Demo quality against ground truth (computed by hand from `demo-out/exhibit.json`)

| | selected | ground truth | TP | precision | recall |
|---|---:|---:|---:|---:|---:|
| demo (keyword judge, offline embedder) | 140 | 43 | 41 | **0.293** | **0.953** |
| incidents | 49 | 9 | — | — | — |

That is the true picture: it finds nearly everything and drags in 99 extra messages, then shatters
9 occasions into 49. The recall-first threshold policy is *working as designed* (missing evidence
is worse than reading extra), but 3.3× over-selection is what a keyword heuristic buys you.

### Retrieval-only recall (offline `HashingNgramEmbedder`, ground-truth issue text, no seeds)

| candidate limit | relevant found / 43 | recall | non-short recall (/39) |
|---:|---:|---:|---:|
| 100 | 27 | 0.628 | 0.667 |
| 300 (default) | 31 | 0.721 | **0.769** |
| 400 (demo) | 35 | 0.814 | 0.872 |
| 1000 | 37 | 0.860 | 0.923 |

`tests/test_m3_retrieve.py::test_retrieval_covers_every_incident` asserts non-short recall
`>= 0.75` at limit 300. Measured: **0.769**. That is a 0.019 margin, i.e. **less than one event**.
See §11, trap T1.

### CI

`.github/workflows/tests.yml` runs one product: **`mailroom` only**. Exhibit A is not in the
matrix. Adding it is one line in `matrix.product` — but the workflow's install step is
`pip install -e ".[test]"` and exhibit-a's `pyproject.toml` declares the extra as `dev`, not
`test`. See §8 item 1.

---

## 2. Data flow, end to end

```
sources on disk
   |  exhibit_a/connectors/*        iter_whatsapp / iter_mbox / iter_generic_csv
   |                                iter_imessage / iter_photos   (or iter_source dispatch)
   v  Event.create()  -> content_hash = sha256(length-prefixed canonical fields)
EventStore (SQLite: events + events_fts + event_attachments + judgments + labels)
   |  exhibit_a/retrieve/           HashingNgramEmbedder -> VectorIndex
   |                                store.search_bm25 (FTS5) + index.search (cosine)
   |                                rrf_fuse -> Candidate[]  -> expand_windows -> ThreadWindow[]
   v
   |  exhibit_a/judge/              build_prompt(issue, window) -> backend.generate_json
   |                                judge_with_expansion -> RelevanceJudgment[] + JudgeFailure[]
   |                                (promote_neighbours is how "again?" gets judged at all)
   v  store.save_judgments()
   |  exhibit_a/calibrate/          stratified_sample -> LabelingSession (human y/n)
   |                                -> weighted (Horvitz-Thompson) sweep -> choose_threshold
   v  CalibrationResult + MissedEstimate
   |  exhibit_a/incidents/          selected_event_ids -> segment_incidents (72h gap)
   |                                build_coverage (gap scan over ALL events)
   v
   |  exhibit_a/exhibit/            assemble_exhibit  <-- re-fetches + re-verifies every body
   |                                render_pdf (+ .manifest.json sidecar), render_text, render_json
   v                                verify_exhibit(sidecar, store)
exhibit.pdf + exhibit.pdf.manifest.json + exhibit.txt + exhibit.json + coverage.json
```

The **only** network-capable code in the entire product is `OllamaBackend._post_chat`
(`exhibit_a/judge/backends.py:508`), and `OllamaBackend.__init__` refuses any non-loopback URL at
construction time via `require_loopback` (`backends.py:403`). It also passes an empty
`ProxyHandler({})` so a shell `HTTP_PROXY` cannot relay the user's messages through a third party
— that is deliberate; do not "simplify" it back to `urllib.request.urlopen`.

---

## 3. File-by-file inventory, with exact public entry points

### `exhibit_a/types.py` — 781 lines. The contract. **Finished.**

Constants: `TOOL_NAME`, `TOOL_VERSION` ("0.1.0"), `NON_COMPLETENESS_STATEMENT`,
`COVERAGE_BASE_UNKNOWNS`, `MODEL_PROPOSED_MARKER` (`"[model-proposed]"`).

Enums: `SourceKind` (IMESSAGE, WHATSAPP, EMAIL_MBOX, SMS_XML, INSTAGRAM_JSON, PHOTO_EXIF,
GENERIC_CSV — the two XML/JSON members are **reserved placeholders with no parser**),
`DecidedBy` (MODEL, HUMAN_LABEL, THRESHOLD).

Functions:
```python
ensure_aware(ts: datetime, *, what: str = "timestamp") -> datetime
canonical_timestamp(ts: datetime) -> str            # UTC isoformat, microseconds
compute_content_hash(source_kind, thread_id, sender, timestamp, body) -> str
event_id_from_hash(content_hash: str) -> str        # "ev_" + hash[:16]
to_jsonable(value: Any) -> Any
```

Dataclasses (all `frozen=True, slots=True`): `Attachment`, `Event` (+ `Event.create(...)`,
`.recompute_content_hash()`, `.verify_content_hash()`), `Thread`, `Issue`, `Candidate`,
`ThreadWindow` (+ `.events_in_order()`), `RelevanceJudgment`, `JudgeFailure`, `Label`,
`ConfidenceInterval`, `CalibrationResult`, `Incident`, `SourceCoverage`, `CoverageGap` (+ `.days`),
`CoverageReport`, `ExhibitEntry`, `ExhibitManifest`, `Exhibit`.

Protocols: `EmbeddingBackend` (name/dim/deterministic/embed), `LlmBackend` (name/generate_json).

### `exhibit_a/connectors/` — M1. **Finished.**

| file | lines | public entry points |
|---|---:|---|
| `base.py` | 230 | `ConnectorError`, `ParseStats`, `slugify`, `normalize_subject`, `email_thread_id`, `canonical_email_sender`, `guess_media_type`, `require_file`, `require_dir`, `detect_source_kind` |
| `whatsapp.py` | 321 | `iter_whatsapp(path, *, default_tz, self_name, chat_key=None, stats=None)`, `whatsapp_thread_id`, `whatsapp_attachments`, `body_was_edited`, `MEDIA_OMITTED_RE`, `WA_BRACKET_RE`, `WA_DASH_RE` |
| `mbox.py` | 325 | `iter_mbox(path, *, self_addrs, stats=None)`, `decode_header_value`, `split_quoted_reply`, `QuotedSplit` |
| `csvfile.py` | 101 | `iter_generic_csv(path, *, stats=None)`, `REQUIRED_COLUMNS` |
| `imessage.py` | 316 | `iter_imessage(db_path, *, self_name="Me", read_attributed_body=True, stats=None)`, `extract_attributed_body_text`, `apple_epoch_to_datetime`, `APPLE_EPOCH_OFFSET_S`, `REQUIRED_TABLES`, `CHAT_DB_LOCATION_HINT` |
| `photos.py` | 235 | `iter_photos(dir_path, *, default_tz, self_name, stats=None)`, `read_exif_datetime`, `ExifDatetime`, `PHOTO_THREAD_ID`, `PHOTO_SUFFIXES` |
| `__init__.py` | 155 | re-exports all of the above **plus** `iter_source(path, *, kind=None, default_tz="UTC", self_name="Me", self_addrs=frozenset(), stats=None)` — the `--kind auto` dispatcher |

Beyond SPEC (all deliberate): `ParseStats` (counted degradations), `iter_source`,
`_detect_day_first` (whole-file D/M vs M/D detection for WhatsApp), `split_quoted_reply`,
`body_was_edited`, `extract_attributed_body_text`, envelope-date fallback in mbox.

### `exhibit_a/store/db.py` — M2, 552 lines. **Finished.**

```python
SCHEMA_VERSION = 1
class InsertStats:      inserted: int; deduplicated: int
class IntegrityReport:  events_checked: int; mismatched_event_ids: tuple[str,...]; .ok
class StoreStats:       # additive: totals, thread count, per-kind counts, overall span
class EventStore:
    __init__(path: Path | str)          # ":memory:" allowed; file chmod 0600; migrate() on open
    close(); __enter__; __exit__; migrate()
    insert_events(events: Iterable[Event]) -> InsertStats
    count() -> int
    get_event(event_id) -> Event | None
    get_events(event_ids: Sequence[str]) -> list[Event]
    all_events() -> Iterator[Event]                     # (ts_utc, id) order
    thread_events(thread_id) -> list[Event]             # (ts_utc, source_row_ref) order
    thread_window(event_id, *, before=3, after=3) -> ThreadWindow
    sources() -> list[SourceCoverage]                   # GROUP BY source_file
    search_bm25(query, *, limit=200) -> list[tuple[str, float]]   # score = -bm25, higher better
    verify_integrity() -> IntegrityReport               # re-reads rows, never trusts objects
    save_judgments / load_judgments / save_labels / load_labels
    stats() -> StoreStats
```

Schema: `events` (id PK, UNIQUE index on `content_hash`, indexes on `(thread_id, ts_utc)` and
`ts_utc`), `event_attachments` (child table, `(event_id, ordinal)` PK), `events_fts` (FTS5,
`content='events'`, kept in sync by AFTER INSERT/UPDATE/DELETE **triggers** — so raw SQL writes
stay consistent; proven by `test_fts_stays_in_sync_on_raw_update`), `judgments`, `labels`,
`schema_version`.

`_fts_query_from_text` (`db.py:175`) turns arbitrary user text into `"word" OR "word" OR ...`
with internal quotes doubled. User text can never reach FTS5 as syntax. Do not "optimize" this
into a raw MATCH.

### `exhibit_a/retrieve/` — M3. **Finished.**

| file | lines | entry points |
|---|---:|---|
| `embed.py` | 293 | `HashingNgramEmbedder(dim=512, ngram_range=(3,5))` → name `"hashing-ngram-v1-d512"`; `SentenceTransformerEmbedder(model_name="all-MiniLM-L6-v2")`; `get_embedding_backend(name="offline")`; `OFFLINE_BACKEND_CAVEAT` |
| `index.py` | 294 | `VectorIndex(backend)`, `.build(events)`, `.search(query_text, *, limit=200)`, `.save(path)`, `VectorIndex.load(path, backend)` (classmethod), `build_index(backend, events)`, `INDEX_FORMAT_VERSION = 1` |
| `fuse.py` | 127 | `rrf_fuse(rankings, *, k=60, limit=None) -> list[Candidate]`, `renumber(candidates)`, `DEFAULT_RRF_K = 60` |
| `pipeline.py` | 264 | `issue_query_text(issue, store)`, `retrieve_candidates(store, index, issue, *, limit=300, k=60, per_ranker_limit=None)`, `expand_windows(store, candidates, *, before=3, after=3, max_gap_hours=None)`, `DEFAULT_CANDIDATE_LIMIT=300`, `DEFAULT_WINDOW_BEFORE/AFTER=3` |

`.npz` is loaded with `allow_pickle=False` (`index.py:258`) and `.save` chmods 0600. Loading with a
backend whose `.name` differs from the meta raises `ValueError`.

### `exhibit_a/judge/` — M4. **Finished.**

`backends.py` (1169 lines):
```python
BackendError, PrivacyError(BackendError), BackendCapabilityError(BackendError)
require_loopback(base_url) -> str          # the privacy gate
OllamaBackend(base_url="http://127.0.0.1:11434", model="llama3.1:8b", timeout_s=120.0)
    .name -> "ollama:<model>"; .base_url; .model; .timeout_s
    .generate_json(*, system, prompt, schema) -> dict     # format=json, temperature 0, seed 7
ScriptedBackend(responses, default_response=None)          # deterministic test double
    .oracle(...) / .noisy_oracle(...) classmethods; .calls, .calls_for(key)
NoisyOracle / ScoreBands                                   # a judge that makes real mistakes
DeterministicKeywordBackend(issue_keywords=None)  -> name "keyword-heuristic-v1"
    .score_prompt(prompt) -> (score, rationale); .keywords_for(issue_text)
parse_judge_prompt / extract_prompt_key / validate_json_object / tokenize / extract_keywords
SECTION_CASE/ISSUE/TRANSCRIPT/TASK/RETRY, FOCUS_BEGIN/FOCUS_END, EVENT_ID_PREFIX, ...
```

`judge.py` (535 lines):
```python
JUDGMENT_SCHEMA, LABEL_SCHEMA, JUDGE_SYSTEM_PROMPT, LABEL_SYSTEM_PROMPT, MAX_LABEL_CHARS = 60
build_prompt(issue, window) -> str
build_label_prompt(issue, incident, members) -> str
judge_candidates(backend, issue, windows, *, max_retries=1) -> (list[RelevanceJudgment], list[JudgeFailure])
promote_neighbours(store, judgments, *, min_score=0.5, before=3, after=3, already_judged=frozenset()) -> list[ThreadWindow]
judge_with_expansion(backend, store, issue, windows, *, promote_min_score=0.5, rounds=1, max_retries=1)
selected_event_ids(judgments, threshold) -> list[str]      # the one >= comparison, shared
```

### `exhibit_a/calibrate/` — M5. **Finished.**

| file | lines | entry points |
|---|---:|---|
| `sample.py` | 247 | `stratified_sample(judgments, *, n=40, n_bins=8, seed=7) -> StratifiedSample`, `bin_index_for_score`, `DEFAULT_SAMPLE_SIZE/N_BINS/SEED` |
| `session.py` | 191 | `LabelingSession(store, sample, *, now=..., before=3, after=3)`, `.next_unlabeled()`, `.window_for(id)`, `.record(id, relevant, note="")`, `.skip(id)`, `.labels()`, `.remaining`, `.total`, `.completed`, `.positives`, `.skipped` |
| `stats.py` | 676 | `wilson_interval(successes, n, z=1.959964)`, `effective_sample_size(weights)` (Kish), `weighted_labels`, `confusion_at`, `sweep`, `sweep_unweighted` (**diagnostic only**), `choose_threshold(thresholds, precision, recall, *, target_recall=0.90)`, `calibrate(...)`, `estimate_missed_relevant(...)`, `summarize_calibration(...) -> CalibrationSummary`, `MissedEstimate`, `MISSED_ESTIMATE_BASIS`, `RECALL_FIRST_RATIONALE`, `DEFAULT_TARGET_RECALL=0.90`, `DEFAULT_THRESHOLD_STEP=0.02` |
| `curve.py` | 275 | `curve_points`, `render_pr_curve`, `render_sweep_table`, `render_missed_estimate`, `render_calibration_text(summary)`, `render_curve_rows`, `format_labeling_prompt` — **additive to SPEC**, the ASCII report the CLI prints |

The statistics are the credibility core. Every labeled event is weighted
`w_i = N_bin(i) / n_labeled_in_bin(i)` — a Horvitz–Thompson estimate of population confusion
counts. `sweep_unweighted` exists **only** so `test_weighted_sweep_matches_census_on_oracle` can
prove the weighted version is closer to a full census. Never print the unweighted numbers to a
user.

### `exhibit_a/incidents/` — M6. **Finished.**

```python
# segment.py (194 lines)
DEFAULT_GAP_HOURS: float = 72.0
segment_incidents(events, *, gap_hours=72.0) -> list[Incident]   # ValueError on empty input
format_incident_heading(incident) -> str                          # adds MODEL_PROPOSED_MARKER
propose_incident_labels(backend, issue, incidents, store) -> list[Incident]
# coverage.py (105 lines)
build_coverage(store, *, min_gap_days=14.0, generated_at: datetime) -> CoverageReport
```

**Incident clustering exists and works. The coverage report also exists and works.** Both are
real, both are tested (`test_segmentation_recovers_nine_incidents` reproduces exactly the 9
ground-truth incidents when fed exactly the 43 ground-truth events;
`test_coverage_finds_the_seeded_gap` finds the one >60-day gap).

### `exhibit_a/exhibit/` — M7. **Finished.**

| file | lines | entry points |
|---|---:|---|
| `build.py` | 359 | `assemble_exhibit(store, issue, incidents, *, threshold, judge_backend, embedding_backend, calibration, coverage, title, generated_at, candidates_considered=None, events_judged=None) -> Exhibit`; `ExhibitIntegrityError`; `MissedEstimate`; `estimate_missed_messages(manifest)`; `describe_missed_estimate(estimate)` |
| `render_pdf.py` | 503 | `render_pdf(exhibit, out_path) -> Path` (two-pass pagination, writes `<out>.manifest.json` sidecar, both chmod 0600); `sidecar_path(out_path)`; `build_sidecar(...)`; `SIDECAR_FORMAT = "exhibit-a/exhibit-manifest/1"` |
| `render_text.py` | 170 | `render_text(exhibit) -> str`, `render_json(exhibit) -> str` |
| `verify.py` | 430 | `verify_exhibit(manifest_path, store) -> VerificationReport`; `VerificationFailure`; `VerificationReport(entries_checked, pdf_present, pdf_sha256_matches, manifest_statement_ok, failures, pdf_expected=True)` + `.ok`, `.summary()` |
| `layout.py` | 622 | **additive to SPEC** — all shared presentation logic: `wrap_columns`, `wrap_measured`, `renderable(text, encoding="cp1252")`, `manifest_sections`, `incident_heading`, `entry_heading`, `entry_attribution`, `display_source`, `READING_NOTES`, `NOT_CALIBRATED_PARAGRAPH`, `TEXT_COLUMNS=92`, `HASH_PREFIX_CHARS=16` |

`layout.py` exists so the PDF and the text export cannot drift apart in wording — both consume the
same `ManifestSection` objects. That is why `render_pdf.py` has almost no strings of its own.

### `exhibit_a/provenance.py` — 249 lines. **Additive to SPEC. Finished.** This is rule 1's enforcement.

```python
VerbatimViolation(Exception)
EventSource(Protocol)                      # anything with get_event()
body_sha256(body: str) -> str
fetch_verified_event(store, event_id) -> Event          # raises if the row fails its own hash
assert_verbatim(store, event_id, text) -> Event         # raises with a first-difference report
verbatim_exhibit_entry(store, *, number, incident_ordinal, event_id) -> ExhibitEntry
model_texts(...) / scan_for_model_text(...) / assert_no_model_text(...)
entry_is_verbatim(store, entry) -> bool
to_body_hashes(entries) -> dict[str, str]
```

`assemble_exhibit` builds **every** entry through `verbatim_exhibit_entry`. There is no code path
that constructs an `ExhibitEntry` body from an argument.

### `exhibit_a/pipeline.py` — 494 lines. **The whole-case facade. Built this session; see §5.**

```python
DEFAULT_PIPELINE_CANDIDATE_LIMIT = 400;  DEFAULT_PROMOTE_ROUNDS = 2
PipelineError(Exception);  LabelProvider = Callable[[ThreadWindow], bool | None]
SourceSpec(path, kind=None);  IngestOutcome(path, inserted, deduplicated, records_read, records_skipped)
CaseResult(...)  # every stage's artifact + .ok
ingest_sources(store, sources, *, default_tz, self_name, self_addrs) -> tuple[IngestOutcome, ...]
collect_labels(store, sample, label_provider) -> tuple[Label, ...]
run_case(sources, issue, *, out_dir, ...) -> CaseResult
```
Also re-exported lazily as `exhibit_a.run_case` via `__init__.py`'s `__getattr__`.

### `exhibit_a/cli.py` — M8, 1207 lines. **Finished, with the gaps in §7.**

```python
main(argv: list[str] | None = None) -> int
build_parser() -> argparse.ArgumentParser
cmd_ingest / cmd_issue_set / cmd_issue_show / cmd_search / cmd_judge / cmd_calibrate
cmd_incidents / cmd_exhibit / cmd_verify / cmd_coverage / cmd_demo
EXIT_OK=0  EXIT_OPERATIONAL=1  EXIT_USAGE=2
```

`--data-dir` (default `./data`) holds `store.db`, `index.npz` (+ `.meta.json`), `issue.json`,
`incidents.json`, `calibration.json`, `meta.json`. Judgments and labels live **in the store**, not
in files. `--data-dir` and `--json` are `SUPPRESS`-defaulted on every subparser so they work
before *or* after the subcommand name; `main()` resolves the real defaults after parsing.

---

## 4. Finished / partial / missing — be precise

### Finished (built, tested, and verified working end to end)

- All five connectors, including iMessage `attributedBody` best-effort recovery and WhatsApp
  iOS/Android/mixed format auto-detection with whole-file day-first detection.
- The event store: schema, dedup by content hash, FTS5 with triggers, `verify_integrity`,
  thread windows with no time cap.
- Retrieval: offline embedder, vector index with save/load and backend-name guard, RRF fusion,
  date-bounded retrieval, thread-window expansion.
- Judging: prompt construction, scripted/keyword/noisy-oracle backends, the real `OllamaBackend`
  with the loopback gate and proxy suppression, failure-is-not-zero semantics,
  neighbour promotion.
- Calibration: stratified sampling, resumable labeling session, Horvitz–Thompson weighted sweep,
  Wilson intervals on Kish effective sample sizes, recall-first threshold policy, missed-message
  estimate with its basis statement, ASCII PR curve + sweep table.
- Incidents: 72h gap segmentation, participant extraction, model-proposed labels with the marker.
- **Coverage report: exists, works, finds the seeded 130-day gap.**
- Exhibit: assembly with per-entry hash re-verification, two-pass PDF with stable page numbers,
  JSON sidecar, text and JSON exports, and a verifier that catches store tampering, sidecar
  tampering, and a swapped PDF.
- CLI: all ten subcommands, both output modes, all three exit codes.
- **`pipeline.run_case`**: one call from raw exports to a self-verified exhibit, with the human
  labeling step as a `label_provider` callback and an honest uncalibrated mode. 14 e2e tests.

### Partial

| thing | what exists | what does not |
|---|---|---|
| Real embedding backend | `SentenceTransformerEmbedder` class, wired into `get_embedding_backend("sentence-transformers")` and the CLI's `--embedding-backend` choices | no weights installed, `sentence_transformers` not importable here, `.embed` is `# pragma: no cover` — **never executed by any test** |
| Real LLM judging | `OllamaBackend` fully written, privacy-gated, retry-on-bad-JSON | never run against a live Ollama in this repo. `_post_chat` is the only untested-against-reality method. `test_ollama_generate_json_parses_retries_and_validates` monkeypatches `_post_chat` |
| Incident labels | `propose_incident_labels` + `--propose-labels` flag + `format_incident_heading` | the default `keyword` backend **refuses** to label (raises `BackendCapabilityError`), and `propose_incident_labels` swallows the exception silently, so `--propose-labels --backend keyword` is a **silent no-op**. Verified by running it: all 35 incidents came back unlabeled with no message |
| Vector index persistence | `VectorIndex.save` / `.load` both implemented and tested | **`.load` is never called by the CLI.** `cli._build_index` (line 451) rebuilds from scratch on every `search` and `judge` invocation and then saves. On the 2,026-event corpus this is ~1s; on 200,000 messages it is minutes, every time |
| `verify --json` | works | uses `dataclasses.asdict(report)` rather than `to_jsonable`, so it is the only `--json` path not going through the shared serializer |

### Missing (not built at all)

| thing | notes |
|---|---|
| `cmd_demo` wired to `run_case` | `run_case` exists (§5) but `cli.cmd_demo` still hand-rolls its own copy of the same sequence. Two paths, one product |
| `SMS_XML` connector | `SourceKind.SMS_XML` is a reserved enum member with no parser. SMS Backup & Restore XML is the obvious target |
| `INSTAGRAM_JSON` connector | same: reserved enum member, no parser |
| Identity resolution / people merge | `Incident.participants` are raw per-source sender strings. Running the real corpus produced an incident whose participants are both `Priya Sharma` and `Priya Sharma <priya.sharma@fastmail.example>` — the same human, twice |
| Exhibit A in CI | `.github/workflows/tests.yml` matrix lists `mailroom` only |
| Any UI | there is no glass/HTML front end for this product. `grep -rn glass products/exhibit-a` returns nothing. `products/shared/glass` exists but is not wired to anything here |
| Redaction, stress test, deep pass, handoff package | design-only, in `docs/FEATURES.md:163` onward |

---

## 5. The end-to-end path: `pipeline.run_case`

**Status: EXISTS and works.** `exhibit_a/pipeline.py` (494 lines) landed during this session.
I read it, ran it, and it reproduces the demo's numbers exactly. Note the name collision: this is
**`exhibit_a/pipeline.py`** (the whole-case facade), *not* `exhibit_a/retrieve/pipeline.py`
(the retrieval funnel). Two different modules, both called `pipeline`. Import the full path.

### The API, as written

```python
from exhibit_a.pipeline import run_case, SourceSpec, CaseResult, PipelineError
# also: from exhibit_a import run_case      (lazy __getattr__ re-export in __init__.py)

LabelProvider = Callable[[ThreadWindow], bool | None]   # True / False / None(skip)

@dataclass(frozen=True, slots=True)
class SourceSpec:
    path: Path
    kind: SourceKind | None = None       # None => detect_source_kind infers it

def run_case(
    sources: Sequence[SourceSpec | Path | str],
    issue: Issue | str,
    *,
    out_dir: Path | str,
    store_path: Path | str | None = None,        # default: out_dir/store.db
    judge_backend: LlmBackend | None = None,     # default DeterministicKeywordBackend()
    embedding_backend_name: str = "offline",
    label_provider: LabelProvider | None = None, # None => UNCALIBRATED run
    default_tz: str = "UTC",
    self_name: str = "Me",
    self_addrs: frozenset[str] = frozenset(),
    candidate_limit: int = DEFAULT_PIPELINE_CANDIDATE_LIMIT,   # 400, not 300
    promote_rounds: int = DEFAULT_PROMOTE_ROUNDS,              # 2, not 1
    calibration_n: int = 40,
    calibration_seed: int = 7,
    target_recall: float = 0.90,
    threshold_override: float | None = None,
    default_threshold: float = 0.5,
    gap_hours: float = 72.0,
    min_gap_days: float = 14.0,
    propose_labels: bool = False,
    title: str | None = None,
    generated_at: datetime | None = None,
    write_text: bool = True,
    write_json: bool = True,
) -> CaseResult
```

Helpers exported alongside it: `ingest_sources(store, sources, *, default_tz, self_name,
self_addrs) -> tuple[IngestOutcome, ...]` and `collect_labels(store, sample, label_provider)
-> tuple[Label, ...]`.

`CaseResult` carries every stage's real artifact — not a summary: `store_path`, `ingests`,
`total_events`, `issue`, `candidates`, `judgments`, `judge_failures`, `sample`, `labels`,
`calibration`, `threshold`, **`threshold_source`** (`"override"` / `"calibrated"` / `"default"`),
`selected_event_ids`, `incidents_count`, `coverage`, `exhibit`, `pdf_path`, `manifest_path`,
`text_path`, `json_path`, `coverage_path`, `verification`, and `.ok`
(= `verification.ok and not judge_failures`).

`PipelineError` is raised — never a partial result — when: a source will not parse, the store is
empty after ingest, retrieval returns nothing, the judge produced no usable judgments, every
sampled message was skipped, or nothing scored above the threshold. Each message names the stage
and what the caller can change.

### Verified by running it (`generated_at` pinned, seeds default, ground-truth label provider)

```
total_events=2026  candidates=400  judged=516  failures=0
threshold=0.34  threshold_source=calibrated  incidents=49  entries=140
vs ground truth: TP=41/43  precision=0.293  recall=0.953
gaps=1  verify_ok=True  entries_checked=140  result.ok=True
recall@chosen=1.000 CI[0.476,1.000]  precision@chosen=0.406
wrote: exhibit.pdf, exhibit.pdf.manifest.json, exhibit.txt, exhibit.json, coverage.json, store.db
```

Identical to `exhibit-a demo` — which is the point, and is what
`test_e2e_pipeline.py::test_pipeline_is_deterministic` guards.

### What is still missing here

**`cli.cmd_demo` (line 827) does not call `run_case`.** It still hand-rolls the same sequence
against the bundled corpus, importing `tests.corpus_fixture` and mutating `sys.path`. So the
product currently has **two end-to-end code paths that can silently drift apart** — and they are
already slightly different in defaults (`cmd_demo` uses `limit = max(300, 400)` and `rounds=2`
inline; `run_case` names those `DEFAULT_PIPELINE_CANDIDATE_LIMIT = 400` and
`DEFAULT_PROMOTE_ROUNDS = 2`). Closing this is work item 5.

Note also that `run_case` writes `exhibit.txt`, `exhibit.json` and `coverage.json` with a bare
`write_text` (lines ~424, ~444, ~448), so they land **world-readable** while the PDF and sidecar
are 0600 — the same bug as the CLI's, in a third place. See work item 4.

---

## 6. How to run it — verified commands

### Install

```bash
cd /home/user/ai-text-classification-rnn/products/exhibit-a
python3 -m pip install -e ".[dev]"      # note: the extra is called "dev", not "test"
python3 -m pytest tests/ -q             # expect: 207 passed
```

Python 3.11. Runtime deps (pinned in `pyproject.toml`): numpy, rapidfuzz, python-dateutil,
jinja2, reportlab, tzdata. Installed here: numpy 2.4.6, RapidFuzz 3.14.5, python-dateutil
2.9.0.post0, Jinja2 3.1.6, reportlab 5.0.1, tzdata 2026.3, pytest 9.1.1, pytest-cov 7.1.0.
`tests/test_environment.py::test_forbidden_dependencies_absent` will fail if you install
something the product is not supposed to have — read it before adding a dependency.

### The 30-second version

```bash
exhibit-a demo --out ./demo-out
```

Runs the whole pipeline on the bundled synthetic corpus in ~2 seconds and verifies its own output.
Writes `exhibit.pdf`, `exhibit.pdf.manifest.json`, `exhibit.txt`, `exhibit.json`, `coverage.json`,
and `data/store.db`.

### The full manual path (all of this was run; outputs are quoted)

```bash
C=/home/user/ai-text-classification-rnn/products/exhibit-a/tests/fixtures/corpus
D="--data-dir ./mycase"

# 1. ingest
exhibit-a $D ingest \
  "$C/whatsapp/landlord-dale/_chat.txt" \
  "$C/whatsapp/sharma-fam.txt" \
  "$C/email/archive.mbox" \
  "$C/sms/sms_export.csv" \
  "$C/photos" \
  --tz America/New_York \
  --self-name "Priya Sharma" \
  --self-addr priya.sharma@fastmail.example
# -> OK ... inserted 109 / 959 / 409 / 545 / 4 ; Total: inserted 2026, deduplicated 0

# 2. describe the issue in plain words
exhibit-a $D issue set "landlord ignoring black mold complaint in the bathroom of unit 4B" \
  --name mold
# optional: --seed EVENT_ID (repeatable), --from 2024-01-01, --to 2025-12-31
exhibit-a $D issue show

# 3. look at retrieval before spending judging time
exhibit-a $D search --limit 20
exhibit-a $D --json search --limit 300 > candidates.json

# 4. judge  (keyword heuristic by default; see §9 for a real model)
exhibit-a $D judge --backend keyword --limit 400 --promote-rounds 2
# -> Judged 497 message(s) with backend 'keyword-heuristic-v1'. No judging failures.

# 5. calibrate — interactive: y / n / skip per message, resumable
exhibit-a $D calibrate --n 40 --target-recall 0.90
# non-interactive (for scripts and tests):
exhibit-a $D calibrate --n 40 --label ev_xxxx=yes --label ev_yyyy=no ...
# -> Threshold: 0.42  Precision: 0.36 [0.19,0.57]  Recall: 1.00 [0.69,1.00]

# 6. cluster
exhibit-a $D incidents --gap-hours 72
# -> 35 incident(s) from 119 selected message(s) at threshold 0.42 (gap 72h)

# 7. render
exhibit-a $D exhibit --out ./mycase-exhibit.pdf --text --json-export
# -> Wrote mycase-exhibit.pdf (119 entries, 35 incidents)

# 8. verify — this is the one that matters
exhibit-a $D verify --manifest ./mycase-exhibit.pdf.manifest.json
# -> Entries checked: 119 / PDF hash matches: True / VERIFY: PASS   (exit 0)

# 9. coverage
exhibit-a $D coverage --min-gap-days 14
# -> Total events in store: 2026 ; Gaps > 14 day(s): 1 ; 2023-11-10 .. 2024-03-19 (130 days)
```

Every subcommand takes `--json` (before or after the subcommand name) and `--help`.
Exit codes: `0` ok, `1` operational (missing store, judge failures remaining, verify FAIL),
`2` usage. Error paths confirmed working:

```bash
exhibit-a --data-dir ./empty coverage
# -> error: no event store at empty/store.db. Run 'exhibit-a ingest PATH...' first.   (exit 1)
exhibit-a --data-dir ./empty ingest /nonexistent/file.mbox
# -> FAILED  /nonexistent/file.mbox: path does not exist: ...                          (exit 1)
```

### The same thing as one library call

```python
from datetime import datetime, timezone
from pathlib import Path
from exhibit_a.pipeline import run_case, SourceSpec
from exhibit_a.types import Issue, SourceKind

C = Path("tests/fixtures/corpus")
result = run_case(
    [SourceSpec(C / "whatsapp/landlord-dale/_chat.txt", SourceKind.WHATSAPP),
     SourceSpec(C / "whatsapp/sharma-fam.txt",          SourceKind.WHATSAPP),
     SourceSpec(C / "email/archive.mbox",               SourceKind.EMAIL_MBOX),
     SourceSpec(C / "sms/sms_export.csv",               SourceKind.GENERIC_CSV),
     SourceSpec(C / "photos",                           SourceKind.PHOTO_EXIF)],
    Issue(description="landlord ignoring black mold in unit 4B", name="mold"),
    out_dir="./rc-out",
    default_tz="America/New_York",
    self_name="Priya Sharma",
    self_addrs=frozenset({"priya.sharma@fastmail.example"}),
    label_provider=lambda window: ask_the_human(window),   # or None => uncalibrated
    generated_at=datetime(2025, 1, 1, tzinfo=timezone.utc),  # pin for reproducibility
)
assert result.ok            # verification passed AND no judge failures
print(result.threshold, result.threshold_source, result.incidents_count,
      len(result.exhibit.entries), result.pdf_path)
```

With `label_provider=None` the run is **uncalibrated**: threshold falls back to
`default_threshold` (0.5), `calibration` is `None`, and the exhibit cover says "not calibrated".
That is honest and supported — it is just weaker, and the manifest says so.

### Regenerating the corpus

```bash
python3 tests/fixtures/make_corpus.py     # byte-identical output; tested by
                                          # test_corpus.py::test_regeneration_is_deterministic
```

`tests/fixtures/make_corpus.py` (1541 lines) is **normative** for WhatsApp, mbox, CSV and photo
parsing. If a connector and the generator disagree, the generator is right and the golden ids in
`SPEC.md` prove it. If you change the generator you must recommit the corpus **and** update the
golden ids in `SPEC.md` and in `tests/test_m1_connectors.py`.

---

## 7. Remaining work, ordered

Each item names the file, the function, the test, and how you know it is done. Items 1–4 are
cheap and high-value; 5–7 are the quality work; 8+ are expansion.

---

### 1. Put Exhibit A in CI *(15 minutes)*

**Edit:** `products/exhibit-a/pyproject.toml` — rename the extra so it matches what CI installs:
```toml
[project.optional-dependencies]
test = ["pytest>=8.0", "pytest-cov>=5.0"]
```
(keep `dev` as an alias if you like, but `test` must exist).

**Edit:** `.github/workflows/tests.yml`, `matrix.product`:
```yaml
        product:
          - mailroom
          - exhibit-a
```

**Done when:** the workflow's `exhibit-a` job goes green on a push. Verify locally first with
`python3 -m pip install -e ".[test]" && python3 -m pytest -q`.

**Why now:** the suite is green today. Every day it is not in CI is a day it can silently rot.

---

### 2. Fix the labeling UI showing the human a model prompt *(1 hour)*

**Bug, reproduced:** run `exhibit-a --data-dir ./mycase calibrate --n 4`. The human labeler is
shown this:

```
### CASE
EVENT_ID: ev_7717dc6c9effce09
...
### TASK
Score how relevant message [4] (the FOCUS message) is to the issue described above.
Reply with only: {"score": <number between 0 and 1>, "rationale": "<one or two sentences>"}
Relevant? [y/n/skip]:
```

**Cause:** `cli._render_window_lines` (line 546) calls `judge.build_prompt(issue, window)` — the
*model* prompt — and hands it to `format_labeling_prompt`.

**Severity, verified independently:** this does NOT leak the model's answer, and the
calibration numbers are not invalid because of it. `build_prompt(issue, window)` takes no
judgment argument, and the interactive loop in `cmd_calibrate` prints nothing else before
reading the keypress — so the score, the rationale and the threshold are all genuinely
unseen by the labeler. DEMO.md's claim of "no visibility into the model's score" is true as
written. What the labeler actually sees is the model's *task framing*: an `EVENT_ID` line, a
`### TASK` heading, and a JSON schema instructing a reply of `{"score": ...}`. The cost is
that a human is asked to answer a question posed to a machine, which is confusing and frames
relevance in the model's terms rather than the user's own. Fix it because a labeling screen
should read like one, not because the calibration is currently wrong.

**Fix:** add a human renderer next to the labeling text, in
`exhibit_a/calibrate/curve.py`:

```python
def render_window_for_human(issue: Issue, window: ThreadWindow) -> list[str]:
    """The transcript a human labeler reads. Same evidence the model saw, none of
    the machine instructions: no EVENT_ID line, no JSON schema, no '### TASK'."""
```
Reuse `judge.backends.parse_judge_prompt` on `build_prompt` output and drop the CASE/TASK
sections, or build it directly from `window.events_in_order()` — the second is cleaner and
avoids a parse round-trip. Keep the `>>> FOCUS` marker; it is genuinely useful to a human.
Then change `cli._render_window_lines` to call it.

**Test:** `tests/test_m8_cli.py::test_calibrate_interactive` already drives this path — extend it:
```python
assert "EVENT_ID:" not in out
assert '{"score"' not in out
assert ">>> FOCUS" in out
assert window_body_text in out          # the evidence is still shown
```

**Done when:** that assertion passes and a manual `calibrate --n 4` shows a readable transcript.

---

### 3. Make `--propose-labels` tell the truth *(1 hour)*

**Bug, reproduced:** `exhibit-a $D incidents --propose-labels` with the default `keyword` backend
produced 35 incidents, all with an empty label, and printed nothing about why.
`DeterministicKeywordBackend.generate_json` (`backends.py:1105`) raises `BackendCapabilityError`
for a schema containing `label`, and `propose_incident_labels` (`segment.py:180`) catches
`Exception` and silently keeps `""`.

**Fix, in two places:**

- `exhibit_a/incidents/segment.py::propose_incident_labels` — return the skips too:
  ```python
  def propose_incident_labels(
      backend, issue, incidents, store
  ) -> tuple[list[Incident], list[tuple[str, str]]]:   # (incidents, [(incident_id, reason)])
  ```
  This is a breaking signature change; the only caller is `cli.cmd_incidents` line 659 and
  `tests/test_m6_incidents.py::test_proposed_labels_are_marked`. Keep swallowing the exception —
  a naming step must not fail a run — but stop swallowing the *information*.
- `exhibit_a/cli.py::cmd_incidents` — when every incident came back unlabeled, print
  the first reason once:
  ```
  No incident labels were proposed: the keyword heuristic backend cannot propose incident
  labels ... Run --backend ollama for labels, or leave incidents unlabeled.
  ```

**Test:** `tests/test_m6_incidents.py::test_proposed_labels_are_marked` — add a case asserting
`DeterministicKeywordBackend` yields `len(skips) == len(incidents)` and each reason mentions
`"keyword"`. And in `tests/test_m8_cli.py::test_incidents_propose_labels_with_keyword_backend_does_not_crash`,
assert the explanation appears in stdout.

**Done when:** running `incidents --propose-labels` with the keyword backend prints why nothing
was labeled.

---

### 4. chmod the CLI's text/JSON exports to 0600 *(20 minutes)*

**Bug, reproduced:**
```
-rw------- 1 root root 137363  case1-exhibit.pdf
-rw------- 1 root root 105295  case1-exhibit.pdf.manifest.json
-rw-r--r-- 1 root root  56104  case1-exhibit.txt      <-- world readable
-rw-r--r-- 1 root root  93712  case1-exhibit.json     <-- world readable
-rw-r--r-- 1 root root   4731  demo-out/coverage.json <-- world readable
```
`render_pdf` chmods its two outputs 0600 (`render_pdf.py:475, 493`). The CLI writes the `.txt`,
`.json` and `coverage.json` with a bare `write_text` and inherits the umask. Those files contain
the *same verbatim evidence* as the PDF.

`run_case` has the same bug in a third place — verified, its `rc-out/` had `exhibit.txt`,
`exhibit.json` and `coverage.json` at `0644`.

**Fix — three sites, all `write_text` calls that need a following `chmod(0o600)`:**
- `exhibit_a/cli.py::_write_json` (line 154) — covers `coverage.json`, `issue.json`,
  `incidents.json`, `calibration.json`, `meta.json` in one edit
- `exhibit_a/cli.py::cmd_exhibit` lines ~721 and ~723 — the `.txt` and `.json` exports
- `exhibit_a/pipeline.py::run_case` lines ~424 (`coverage_path`), ~444 (`text_path`),
  ~448 (`json_path`)

Best shape: put a `_write_private(path, text)` helper somewhere shared (`provenance.py` or a new
`exhibit_a/fsutil.py`) and route all six through it, so site number seven cannot reintroduce it.

**Test:** extend `tests/test_m8_cli.py::test_exhibit_verify_roundtrip` **and**
`tests/test_e2e_pipeline.py`:
```python
for p in (result.text_path, result.json_path, result.coverage_path):
    assert Path(p).stat().st_mode & 0o077 == 0
```
(`tests/test_m7_exhibit.py::test_rendered_files_are_not_world_readable` only checks the two files
`render_pdf` writes; it will not catch any of these.)

**Done when:** every file either the CLI or `run_case` writes is `0600`.

---

### 5. Collapse the two end-to-end paths: make `cmd_demo` call `run_case` *(2 hours)*

`run_case` already exists and works (§5). What has not happened is deleting its duplicate.
`exhibit_a/cli.py::cmd_demo` (lines 827–1003) still hand-rolls ingest → index → retrieve → judge →
sample → label → calibrate → segment → coverage → assemble → render → verify. Every one of those
lines now exists twice, and the two copies already disagree on where their defaults live.

**Edit:** `exhibit_a/cli.py::cmd_demo` — keep the printing (it is good: the keyword-heuristic
disclosure, the "a human labels in real use" disclosure, the RESULT block, the verbatim
non-completeness statement, all asserted by `test_demo_end_to_end`), replace the mechanics with:

```python
result = run_case(
    [SourceSpec(corpus.wa_landlord_path, SourceKind.WHATSAPP), ...],
    Issue(description=corpus.issue_description, name="demo",
          seed_event_ids=corpus.seed_ids),
    out_dir=out_dir,
    store_path=out_dir / "data" / "store.db",     # test_demo_end_to_end opens this exact path
    default_tz=corpus.default_tz, self_name=corpus.self_name,
    self_addrs=frozenset({corpus.self_email}),
    label_provider=lambda w: w.focus.id in corpus.relevant_ids,
    title=f"{TOOL_NAME} Exhibit - Demo",
)
```
then print from `result`. Keep `_save_issue`/`_save_calibration`/`_save_incidents`/`_save_meta`
if you want `demo --out X` to leave a `--data-dir` a user can continue from — that is genuinely
useful and `run_case` does not do it.

**Watch for:** `test_m8_cli.py::test_demo_end_to_end` asserts `out_dir/"data"/"store.db"`,
`out_dir/"exhibit.pdf"`, `out_dir/"exhibit.pdf.manifest.json"` and `out_dir/"coverage.json"` all
exist. `run_case` defaults `store_path` to `out_dir/store.db`, so you **must** pass `store_path`
explicitly or that test breaks.

**Done when:** `cmd_demo` contains no `assemble_exhibit`/`render_pdf`/`judge_with_expansion` call
of its own, the full suite is green, and `exhibit-a demo --out ./demo-out` still prints
140 entries / 49 incidents / verify PASS.

---

### 6. Actually run it against a local Ollama and write down what changes *(half a day, needs a machine with Ollama)*

Everything for this is written. What is missing is evidence that it works and a record of the
quality delta. Procedure in §9.

**Add:** `exhibit_a/judge/backends.py::OllamaBackend.probe()` —
```python
def probe(self) -> str:
    """GET {base_url}/api/tags and return the daemon's version/model list, or raise
    BackendError with a message telling the user to start Ollama. Called by the CLI
    before a long judging run so a typo'd model name fails in one second, not 400."""
```
Call it from `cli._build_backend` when `spec == "ollama"`. Right now a wrong model name fails
once per candidate, 400 times.

**Test:** `tests/test_m4_judge.py` — monkeypatch the opener, assert `probe()` raises a
`BackendError` naming the base URL when the connection is refused, and returns the tag list when
it succeeds. **Do not add a test that requires a running Ollama** — the suite is offline by
design and CI has no daemon.

**Done when:** `probe()` exists and is called, and §9's table in this document is filled in with
real numbers from a real model.

---

### 7. Reduce over-selection: the 49-incidents problem *(1–2 days)*

The demo reports 49 incidents where the truth is 9, because 140 messages were selected where the
truth is 43. **Do not fix this by changing `DEFAULT_GAP_HOURS`** — segmentation is correct;
`test_segmentation_recovers_nine_incidents` proves it reproduces exactly 9 when fed exactly the 43
true events. The precision is the problem, and precision comes from the judge.

In order of expected value:

a. **A real model (item 6).** This is most of the fix and costs no new code.

b. **Incident minimum size.** Add to `exhibit_a/incidents/segment.py`:
   ```python
   def segment_incidents(events, *, gap_hours=DEFAULT_GAP_HOURS,
                         min_events: int = 1) -> list[Incident]: ...
   ```
   Members of dropped clusters must be **reported, not silently discarded** — return them, or
   the tool violates rule 2 by quietly narrowing the record. Suggested shape: return
   `(incidents, orphans: tuple[Event, ...])` and have `cmd_incidents` print
   `"N selected message(s) did not join an incident of >= K messages and are not in the exhibit"`.
   Ordinals must stay 1..m contiguous after dropping (`Exhibit.__post_init__` enforces it).
   **Test:** `test_min_events_drops_singletons_and_reports_them` — feed the 43 ground-truth events
   plus 20 isolated noise events, assert `min_events=2` yields 9 incidents and 20 orphans.

c. **A precision floor in the threshold policy.** `choose_threshold` currently maximizes
   precision subject to `recall >= target_recall`. Add an optional `min_precision: float | None`
   that, when the recall floor is met by many thresholds, prefers one meeting both — and when
   nothing meets both, **says so in the policy string** (the existing code already does this for
   an unreachable recall floor; copy that wording pattern).
   **Test:** `tests/test_m5_calibrate.py::test_choose_threshold_prefers_recall` — add a case with
   `min_precision=0.6` over the oracle judgments asserting the policy text names the conflict.

**Done when:** on the bundled corpus with a real local model, the exhibit contains ≥ 38 of the 43
true events with precision ≥ 0.6 and ≤ 15 incidents. Record the numbers here.

---

### 8. Identity resolution for participants *(1 day)*

**Observed:** an incident from the real run listed participants
`Dale Kowalski, Marcus Webb, Priya Sharma, Priya Sharma <priya.sharma@fastmail.example>` — one
person counted twice because senders are raw per-source strings.

**Design constraint that makes this hard, and is the reason it was not done:** `sender` is inside
`compute_content_hash`. You **cannot** normalize senders at ingest without changing every event id
in every archive and invalidating every existing exhibit. So:

**Build a separate mapping, do not touch `Event.sender`.**

- New file `exhibit_a/identity.py`:
  ```python
  @dataclass(frozen=True, slots=True)
  class Person:
      key: str                     # stable slug, e.g. "priya-sharma"
      display_name: str
      aliases: tuple[str, ...]     # every raw sender string that is this person

  def propose_people(store: EventStore) -> list[Person]:
      """Cluster raw sender strings by email localpart, rapidfuzz name similarity and
      phone-number normalization. PROPOSALS ONLY -- a wrong merge attributes a message
      to the wrong person, which is worse than two entries for one person."""

  def load_people(data_dir: Path) -> list[Person]
  def save_people(data_dir: Path, people: Sequence[Person]) -> None   # people.json, 0600
  def resolve(people: Sequence[Person], sender: str) -> str           # display name or sender
  ```
- `segment_incidents` gains `people: Sequence[Person] = ()` and maps senders through `resolve`
  before deduping into `participants`.
- New CLI subcommand `exhibit-a people` (list / merge / split), writing `people.json`.

**Test:** `tests/test_identity.py::test_proposes_the_corpus_self_identity` — over the ingested
corpus, assert `propose_people` puts `Priya Sharma` and
`Priya Sharma <priya.sharma@fastmail.example>` in one `Person`, and that it does **not** merge
`Dale Kowalski` with `Dee Alvarez`. Plus
`test_m6_incidents.py::test_participants_collapse_with_people` asserting the incident above lists
three participants, not four.

**Done when:** the exhibit's incident headers name each human once, and a merge is always a
user-visible decision, never automatic at ingest.

---

### 9. Load the vector index instead of rebuilding it *(2 hours)*

`cli._build_index` (line 451) always calls `build_index(...)` from scratch. `VectorIndex.load` is
implemented, tested (`test_vector_index_roundtrip`, `test_vector_index_load_refuses_mismatched_backend`)
and **never called in production code**.

**Fix:** in `_build_index`, try `VectorIndex.load(_index_path(data_dir), backend)` first, and fall
back to a rebuild when the file is missing, the backend name mismatches, the format version
mismatches, or `len(index) != store.count()` (that last check is what makes it safe after new
ingest). Log which happened.

**Test:** `tests/test_m8_cli.py` — run `search` twice on the same data dir, monkeypatch
`exhibit_a.cli.build_index` to raise on the second call, assert the second `search` still
succeeds (proving it loaded). Then `ingest` one more event and assert the rebuild path is taken.

**Done when:** a second `search`/`judge` on an unchanged store does no embedding work.

---

### 10. Stale-judgment hygiene *(2 hours)*

`EventStore.save_judgments` is `INSERT OR REPLACE` keyed on `event_id` and never deletes. So:

```bash
exhibit-a $D judge --backend keyword     # 497 judgments, backend "keyword-heuristic-v1"
exhibit-a $D judge --backend ollama      # judges maybe 400 of the same ids; the other ~97
                                         # keyword judgments SURVIVE and are silently mixed in
```
`calibrate` then samples from a population with two different judges' scores in it, and the
weighted estimate is measuring a chimera.

**Fix, minimal and honest:** in `cmd_judge`, before saving, compare
`{j.backend_name for j in store.load_judgments()}` against the new backend name. If they differ,
require `--replace` (which deletes all judgments first) or `--keep-stale`, and refuse otherwise
with a message naming both backends. Add `EventStore.clear_judgments() -> int`.

**Test:** `tests/test_m8_cli.py::test_switching_backends_requires_an_explicit_choice` —
judge with `scripted:`, judge again with `keyword`, assert exit 1 and a message naming both;
then with `--replace` assert `load_judgments()` has exactly one distinct `backend_name`.

**Done when:** it is impossible to end up with mixed-backend judgments without saying so.

---

### 11. `SMS_XML` connector (SMS Backup & Restore) *(1 day)*

`SourceKind.SMS_XML` is a reserved member with no parser. The format is a flat XML of `<sms>` and
`<mms>` elements with `date` in **Unix milliseconds** and `address` as a phone number.

**File:** `exhibit_a/connectors/smsxml.py`:
```python
def iter_sms_xml(path: Path, *, default_tz: str, self_name: str = "Me",
                 stats: ParseStats | None = None) -> Iterator[Event]: ...
```
`thread_id = "sms:" + normalized_address`; `sender = self_name` when `type == "2"` (sent),
else the address; `timestamp = datetime.fromtimestamp(int(date)/1000, tz=ZoneInfo(default_tz))`
— **an instant, so the offset is real, not assumed**; body is `body` verbatim; MMS parts with
`ct="text/plain"` concatenated in `seq` order, image parts as `Attachment`s.
Register it in `connectors/__init__.py::iter_source` and in `detect_source_kind` (`.xml`), and
in `cli._KIND_MAP`.

**Test:** `tests/test_m1_connectors.py::test_sms_xml_reader` with a small inline fixture covering
a sent SMS, a received SMS, an MMS with two parts, and a row with a malformed `date` (skipped and
counted).

**Done when:** the round-trip through `EventStore` produces stable ids and the ParseStats reports
skips.

---

### 12. Longer tail

- `INSTAGRAM_JSON` connector (Instagram data export DMs; note its JSON is mojibake-encoded
  latin-1-over-utf-8 and un-mangling it is *editing evidence* — decide the policy first, write it
  into the module docstring, and make it visible in the coverage unknowns).
- Deep Pass / census judging (`docs/FEATURES.md:163`) — this is the feature that removes the
  retrieval recall ceiling entirely, and it is the thing a cloud product cannot afford to offer.
- A UI on `products/shared/glass`. Nothing is wired today.
- The rest of `docs/FEATURES.md` under "## Exhibit A" (line 163): stress test, provenance drawer,
  handoff package, disagreement queue, redaction overlay.

---

## 8. Pointing it at a real Ollama and a real embedding model

Nothing here is speculative — the seams are written and the CLI flags exist. What has *not*
happened is anyone running it against a live daemon.

### Ollama

```bash
# on the machine with the archive:
ollama serve                       # listens on 127.0.0.1:11434
ollama pull qwen2.5:14b-instruct   # or one of the alternatives below

exhibit-a --data-dir ./mycase judge \
  --backend ollama \
  --ollama-model qwen2.5:14b-instruct \
  --ollama-base-url http://127.0.0.1:11434 \
  --ollama-timeout 120 \
  --limit 400 --promote-rounds 2
```

Defaults if you pass nothing: `http://127.0.0.1:11434`, model `llama3.1:8b`, timeout 120s
(`cli.py:1110-1112`).

**The privacy gate is real and will stop you.** Verified:
```
$ exhibit-a $D judge --backend ollama --ollama-base-url http://example.com:11434
error: refusing to use 'http://example.com:11434': 'example.com' is a remote host name, not a
loopback address. Exhibit A only ever talks to a model running on this machine. ...
```
It refuses `http://10.0.0.5`, `http://192.168.1.20`, `http://[2001:db8::1]`, any `https://` vendor
URL, `ftp://127.0.0.1`, and `http://user:pass@127.0.0.1` (credentials in a loopback URL are
suspicious enough to reject). Accepts `127.0.0.1`, `localhost`, `::1` — without opening a socket
at construction time. If you need a model on another box, **do not weaken `require_loopback`** —
SSH-forward the port: `ssh -N -L 11434:127.0.0.1:11434 user@box`. That keeps the guarantee the
README makes.

The request shape (`backends.py:508-612`): `POST {base}/api/chat`, `format="json"`,
`options={"temperature": 0, "seed": 7}`, `stream=false`. One reprompt on unparseable JSON, with
the parse error fed back under `### CORRECTION`. Two total attempts, then `BackendError` →
`JudgeFailure` (never a score of 0).

**Models worth trying,** in the order I would try them (judging is a short, structured,
JSON-output task over a ~7-message transcript — instruction-following and JSON discipline matter
far more than world knowledge):

| model | size | why |
|---|---|---|
| `qwen2.5:14b-instruct` | ~9 GB | best JSON discipline per GB in this class; start here |
| `llama3.1:8b` | ~4.7 GB | the current default; fine on 16 GB RAM, weaker at holding to schema |
| `mistral-nemo:12b` | ~7 GB | long context, good with transcripts |
| `gemma2:9b` | ~5.4 GB | strong instruction following, occasionally chatty around JSON |
| `qwen2.5:32b-instruct` | ~20 GB | if you have the RAM, this is where quality stops improving cheaply |
| `phi4:14b` | ~9 GB | good reasoning, worth a comparison run |

**What changes in quality.** With the keyword heuristic the measured result on the corpus is
precision 0.293 / recall 0.953 / 49 incidents. The keyword backend *cannot* distinguish the
seeded hard negatives — a dishwasher-repair saga with the same landlord, building notices about
plumbing from the same management domain, mold jokes — because they share the words "landlord",
"unit", "still not fixed" and even "mold". A real model can. Expect precision to roughly double
and the incident count to fall toward the true 9. Expect a runtime change from 2 seconds to
roughly 500 windows × 2–6 s/window ≈ **20–50 minutes** for a judging pass on 14B — that is the
real cost, and it is why item 6 asks for `probe()`.

**Do not** expect determinism to survive. `temperature=0, seed=7` gets you close but Ollama does
not guarantee bit-identical output across restarts or model versions. Bake that into the manifest
narrative if you rely on reproducibility — the *evidence text* is still bit-exact regardless,
because the code copies it; only *which* messages were selected can move.

### A real embedding model

> **Installing this will turn the test suite red, on purpose.**
> `tests/test_environment.py::test_forbidden_dependencies_absent` asserts that **`torch` and
> `sentence_transformers` are NOT importable**:
> ```python
> for name in ("torch", "sentence_transformers"):
>     assert importlib.util.find_spec(name) is None, f"{name} must not be installed ..."
> ```
> That test exists to guarantee the product runs with no model weights, and it is the right test
> for CI. It is the wrong test for *your* machine once you have weights. **Do not delete it** —
> change it to skip when a `EXHIBIT_A_ALLOW_MODEL_WEIGHTS=1` env var is set, or split it into a
> CI-only marker, so CI keeps proving the offline guarantee while your workstation can run the
> real backend. Also expect `tests/test_m3_retrieve.py:229`'s
> `test_real_backend_is_absent_and_says_so` to start skipping (it already has the skip written).

```bash
python3 -m pip install sentence-transformers      # brings torch; ~2 GB
exhibit-a --data-dir ./mycase search --embedding-backend sentence-transformers --limit 300
exhibit-a --data-dir ./mycase judge --embedding-backend sentence-transformers ...
# library: run_case(..., embedding_backend_name="sentence-transformers")
```

`--embedding-backend` accepts exactly `offline` and `sentence-transformers` (`cli.py:1094`,
`cli.py:1108`). To choose a model other than the default `all-MiniLM-L6-v2` you currently have to
edit `SentenceTransformerEmbedder.__init__`'s default (`embed.py:237`) or call
`get_embedding_backend` yourself — **there is no CLI flag for the model name**. Adding
`--embedding-model` is a 5-line change to `cli.py` + `get_embedding_backend(name, model_name=...)`
and is worth doing when you do item 6.

Models worth trying, cached locally (point at a **local directory path** to guarantee no
download — the class does not fetch on its own, but the underlying library would):

| model | dim | notes |
|---|---:|---|
| `all-MiniLM-L6-v2` | 384 | the default; fast, small, a real step up from n-grams |
| `BAAI/bge-small-en-v1.5` | 384 | usually better retrieval than MiniLM at the same size |
| `BAAI/bge-base-en-v1.5` | 768 | the sweet spot if you can afford it |
| `intfloat/e5-base-v2` | 768 | needs `"query: "` / `"passage: "` prefixes — if you use it, add them in `VectorIndex.build`/`search`, not in the query text, or you will pollute BM25 too |

**What changes in quality.** The offline `HashingNgramEmbedder` is documented, honestly, as
lexical-only: "it does not know that 'fungus' and 'mildew' are related to 'mold'"
(`embed.py:63`). Measured non-short retrieval recall at limit 300 is **0.769**. A real sentence
encoder should push that well above 0.9 and, more importantly, surface relevant messages that
share no vocabulary with the issue description — which is exactly the class of message the
current stack loses.

**Three things will change when you switch,** and the code already handles all three, so do not
be surprised:
1. `VectorIndex` stores the backend name in its meta and **refuses to load an index built by a
   different backend** (`ValueError`). Delete `index.npz` when you switch. Once item 9 lands the
   fallback is automatic.
2. `deterministic` becomes `False` (`embed.py:263`) — floating-point kernels and thread counts
   perturb the last bits. Retrieval order can move between runs. Evidence text cannot.
3. `tests/test_m3_retrieve.py:229` has `pytest.skip("sentence-transformers is installed here")` —
   `test_real_backend_is_absent_and_says_so` will start skipping. That is correct behaviour, not
   a regression. `test_forbidden_dependencies_absent` will *fail*, which is not — see the box above.

---

## 9. Pointing it at a real archive

### WhatsApp

**Export:** in WhatsApp, open the chat → ⋮ / chat name → **Export chat** → *Without media*
(with-media exports are enormous and the connector only reads the text file anyway; media
placeholders are counted, see below). You get a `.zip` containing either `_chat.txt` (iOS) or
`<Chat name>.txt` (Android).

**Where the thread id comes from** (`whatsapp.py::whatsapp_thread_id`): for `_chat.txt` it is the
**parent directory name**; otherwise it is the **file stem**. So unzip an iOS export into a folder
named after the chat:
```
~/archive/whatsapp/landlord-dale/_chat.txt   ->  thread whatsapp:landlord-dale
~/archive/whatsapp/Sharma Fam.txt            ->  thread whatsapp:sharma-fam
```
If you unzip several iOS chats into folders all called `WhatsApp Chat - X`, you get sensible slugs;
if you unzip them all into one folder as `_chat.txt`, they collide. Pass `chat_key=` (library) —
note there is **no CLI flag for `chat_key`**; rename the directory instead.

**Formats handled** (auto-detected per line): iOS `[4/8/24, 9:12:03 AM] Name: text` including the
U+202F narrow no-break space before AM/PM; Android `9/5/22, 18:02 - Name: text`; and mixed
variants (brackets + 24h, hyphen + 12h, `a.m.`/`p.m.`, seconds present or absent, U+00A0).

**Day-first locales are handled correctly** (`_detect_day_first`, `whatsapp.py:157`): the parser
scans the **whole file** first and decides D/M/YY vs M/D/YY once, from whether any header's first
or second component exceeds 12. If both do, it raises `ConnectorError` rather than guessing — an
evidence timestamp with a guessed date order is worse than a refusal. Cost: the file is read
twice. On a 200 MB export that is 2 passes, not a problem, but know it.

**Time zone is an assumption, always.** WhatsApp exports carry wall-clock time with no zone.
`--tz America/New_York` is required and is applied to the whole file. If the phone travelled, or
the export was made in a different zone from where the messages were sent, the timestamps are
wrong and nothing in the tool can detect it — which is exactly what
`COVERAGE_BASE_UNKNOWNS[2]` says.

**Attachments and edits:** `<attached: NAME>` (iOS) and `NAME (file attached)` (Android) stay in
the body **verbatim** and also surface as `Attachment` metadata. `<Media omitted>` names no file,
so no Attachment, but it is counted in `ParseStats` as `media_omitted_placeholder` so you can tell
the user this chat was exported without media. `<This message was edited>` is kept in the body
on purpose — it is evidence that the message was edited.

### iMessage (macOS `chat.db`)

**Where it lives:** `~/Library/Messages/chat.db`. **Copy `chat.db-wal` and `chat.db-shm` next to
it** or the newest messages are missing (they are still in the write-ahead log). Your terminal
needs **Full Disk Access** (System Settings → Privacy & Security → Full Disk Access). From an
iPhone backup it is domain `HomeDomain`, relative path `Library/SMS/sms.db`, stored under a hashed
filename. All of this is in `connectors.CHAT_DB_LOCATION_HINT` and is printed in the error when
the file is missing.

```bash
cp ~/Library/Messages/chat.db ~/Library/Messages/chat.db-wal ~/Library/Messages/chat.db-shm \
   ~/archive/imessage/
exhibit-a --data-dir ./mycase ingest ~/archive/imessage/chat.db --kind imessage --self-name "Me"
```

The database is opened **read-only** (`file:...?mode=ro`) — `iter_imessage` never writes to a
user's evidence, and `test_imessage_never_writes_to_the_database` proves it.

**Timestamps:** `message.date` is on the Apple/Core Data epoch (2001-01-01Z, +978307200s from
Unix). macOS 10.13+ stores **nanoseconds**; earlier versions store **seconds**. Both appear in
real archives, sometimes in the same migrated database. `apple_epoch_to_datetime` decides **per
row** by magnitude (`> 1e12` → ns). Events come out as timezone-aware **UTC** — unlike a WhatsApp
export this source records a true instant, so nothing is assumed.

**A message in two chats yields two events.** The thread is part of an event's identity; the same
text in two conversations is two pieces of evidence. That is deliberate.

#### The `attributedBody` problem — what is implemented

Since roughly macOS Ventura, `message.text` is frequently `NULL` and the real text lives in
`message.attributedBody`: an `NSAttributedString` archived in the NeXT **typedstream** format
(the blob starts `\x04\x0bstreamtyped`). If you ignore it, large stretches of a modern archive
look empty.

`extract_attributed_body_text(blob)` (`imessage.py:120`) is implemented and does this: find the
`NSString` class name, scan forward at most 64 bytes for the `+` (0x2B) inline-string marker, read
the length (1 byte if < 128; marker `0x81` → 2-byte LE; `0x82` → 4-byte LE), and decode that many
bytes as **strict** UTF-8.

**What it deliberately will not do,** and why (this is the part you will be tempted to "improve"):

- It is a **heuristic over a reverse-engineered format**, not a typedstream decoder. It does not
  build the object graph, so it cannot tell the message string from some other string an unusual
  archive happens to place first.
- It recovers plain characters only. Attribute runs — link ranges, mention spans, message-effect
  metadata — are discarded. They are not message text.
- **It returns `None` rather than guessing** whenever the layout does not match or the bytes are
  not strict UTF-8. A partially decoded body would be an *altered evidence body*, which rule 1
  forbids. `None` becomes a counted, reported gap instead.
- Attachment-only messages contain U+FFFC OBJECT REPLACEMENT CHARACTER and little else. That is
  the true content and is returned verbatim.

When it returns `None`, `iter_imessage` stores `body=""` and counts
`imessage_body_unrecoverable` in `ParseStats`, so the message still appears in the archive with
its correct timestamp and sender — **visibly empty rather than invisibly absent**. Successful
recoveries are counted as `imessage_body_from_attributed_body`.

Tested by `tests/test_m1_connectors.py::test_attributed_body_extraction_limits`. If you ever
replace this with a full typedstream decoder (`pytypedstream` exists), keep the
`None`-rather-than-guess contract and keep the counters — and note that adding a dependency will
trip `test_environment.py::test_forbidden_dependencies_absent` until you update it.

**Also note:** `iter_imessage` reads `message.handle_id` for attribution, not `chat_handle_join`.
A received message with a NULL handle (happens in group chats after a participant is removed)
yields `sender == ""`. Group-chat sender attribution in old databases is therefore imperfect.

### Email — Gmail Takeout mbox

**Export:** <https://takeout.google.com> → *Deselect all* → tick **Mail** → optionally choose
specific labels → export as `.zip` (or `.tgz`). You get
`Takeout/Mail/All mail Including Spam and Trash.mbox`. It is one giant file; a 10-year account is
commonly 5–30 GB.

```bash
exhibit-a --data-dir ./mycase ingest "~/Takeout/Mail/All mail Including Spam and Trash.mbox" \
  --self-addr you@gmail.com --self-addr you@work.example
```

`--self-addr` is repeatable and sets `sender_is_user`. Threading is by **normalized subject**
(`email_thread_id`): repeated `Re:`/`Fwd:`/`Fw:`/`Re[2]:` prefixes stripped, then slugified;
an empty subject becomes `email:no-subject`. **Not** by `References`/`In-Reply-To` — a deliberate
simplification that groups a renamed thread apart and merges two unrelated "Hi" threads together.
If that bites you on a real archive, that is the first mbox improvement to make.

**Body selection:** `msg.get_body(preferencelist=("plain",)).get_content()` — the first
`text/plain` part, preferred over any `text/html` alternative. An HTML-only message yields an
**empty body**, counted in `ParseStats`, because rendering HTML to text would be rewriting
evidence. Quoted reply chains are **kept in full** in `Event.body`; `split_quoted_reply(body)`
returns the two halves without modifying the event, for a renderer that wants to collapse them.

**Timestamps:** the `Date` header via `parsedate_to_datetime`, offset preserved. Two counted
degradations: no/unparseable `Date` falls back to the mbox `From_` envelope line written by the
delivering agent; a `-0000` offset (RFC 5322 "zone unknown") is interpreted as UTC and counted
as `date_zone_unknown_assumed_utc`. If neither is usable the message is **skipped and counted** —
an invented timestamp would be worse than a reported hole.

**Performance warning:** `iter_mbox` uses stdlib `mailbox.mbox`, which builds a full in-memory
index of message offsets on first access. On a 20 GB Takeout this is slow and memory-hungry.
It has never been run on anything larger than the 409-message fixture here. If you hit this,
splitting the mbox by label before ingest is the cheap workaround.

### Generic CSV — the escape hatch for everything else

Exact header, first row: `timestamp,thread_id,sender,is_me,body`.
`timestamp` must be ISO 8601 **with a UTC offset** — a naive timestamp raises `ConnectorError`
naming the file and row, because a two-hour error can put a message on the wrong side of a
court-relevant deadline. `is_me` accepts `1`/`true`/`yes`/`y`. Bodies survive embedded newlines
from quoted fields verbatim. `source_row_ref` is `row=N` with N=1 for the first **data** row.

### Photos

```bash
exhibit-a --data-dir ./mycase ingest ~/archive/photos --kind photos --tz America/New_York
```
`.jpg`/`.jpeg` only. Body is **empty by design** — the tool has no business describing what is in
a picture, and a model-written caption in an evidence block would violate rule 1 outright. The
file is carried as an `Attachment`. Only EXIF `DateTimeOriginal` (0x9003) is read — not file
mtime (any copy rewrites it) and not `DateTime` (0x0132, which editors update). Missing
`OffsetTimeOriginal` (0x9011) means the wall time is localized with `--tz` and counted as
`exif_offset_assumed_from_default_tz`. Files with no/broken EXIF are skipped and counted, never a
crash. Deliberately no Pillow dependency; it is a hand-rolled JPEG marker walk.

**One consequence to know:** `EventStore.sources()` groups by `source_file`, and `iter_photos`
sets `source_file` to each individual JPEG. So four photos produce **four rows** in the coverage
report. Ingesting 4,000 photos produces 4,000 rows. That is a real reporting problem at scale —
group photo sources by directory in `build_coverage` when it matters.

---

## 10. Traps and fragilities

### Things that look wrong but are deliberate — do not "fix" these

| # | Looks like | Actually |
|---|---|---|
| D1 | `Event.body` is never stripped, normalized or trimmed anywhere | Rule 1. Bodies are verbatim including leading U+200E marks, `<This message was edited>`, and full quoted reply chains. `tests/test_m1_connectors.py::test_whatsapp_bodies_are_never_trimmed` enforces it |
| D2 | `source_file` / `source_row_ref` are excluded from `compute_content_hash` | Deliberate: re-ingesting the same export from a different path must deduplicate. The consequence — two *genuinely identical* messages (same thread, sender, minute, body) collapse — is documented in `types.py` and in the README, and is real for the minute-precision Android WhatsApp format |
| D3 | `thread_window` has **no** time cap; the "previous" message can be weeks old | That *is* the context. The corpus message "again?" is only judgeable against a photo sent seconds earlier, and "still nothing" answers a complaint from the day before while its other neighbours are two weeks out. `expand_windows(max_gap_hours=...)` exists if you want a bound; the default is `None` on purpose |
| D4 | A backend failure produces a `JudgeFailure`, not a score of 0.0 | "The model judged this irrelevant" and "nobody has judged this and a human must look" are opposite statements. Collapsing them is how a relevant message silently disappears. `cmd_judge` returns exit 1 when failures remain |
| D5 | `precision = 1.0` at thresholds that select nothing | Stated convention (`stats.py::sweep` docstring). Recall is 0.0 there, so it never wins the recall-first policy |
| D6 | `OllamaBackend` builds its own opener with `ProxyHandler({})` | Suppresses `HTTP_PROXY`/`ALL_PROXY` from the shell, which would otherwise relay the user's messages through a third party. `test_ollama_backend_ignores_environment_proxies` enforces it |
| D7 | `sweep_unweighted` exists but is never shown to a user | It is the control in `test_weighted_sweep_matches_census_on_oracle`, proving the Horvitz–Thompson weighting is closer to a census than naive counting. Reporting it to a user would be reporting a biased estimate |
| D8 | `stratified_sample` shuffles the selected ids before returning | Score-blind presentation order. If the labeler could read the model's ranking off the question order, the labels stop being independent evidence |
| D9 | `propose_incident_labels` catches bare `Exception` | A naming step failing must not fail an evidence run. The label stays `""` and renders as no label at all — never invented text standing in for a summary. (It *should* report the skip; that is work item 3) |
| D10 | `assemble_exhibit` re-fetches every event and re-verifies its hash even though the caller already has them | It never accepts bodies from arguments. That is the entire enforcement of rule 1 at the document level |
| D11 | `render_pdf` renders the document **twice** | Two-pass pagination for `Page X of Y`. If the two passes disagree it raises rather than writing wrong page numbers |
| D12 | `verify_exhibit` reads the JSON sidecar, never the PDF's text | Parsing text back out of a PDF is not a chain of custody: the text has been wrapped, escaped, and font-encoded. The sidecar is the record; the PDF is checked by whole-file sha256 |
| D13 | `_fts_query_from_text` wraps every token in quotes and ORs them | Users type sentences, not query syntax. A description containing `OR`, `NOT`, `NEAR`, `*` or an unbalanced `"` must search for those words, not raise an FTS5 syntax error |
| D14 | `build_coverage` requires `generated_at` instead of calling `datetime.now()` | Coverage is a fact about ingested data; the moment it was computed must not silently change the output. Same reason `LabelingSession` takes an injectable `now` |
| D15 | The demo labels its calibration sample from `ground_truth.json` | It says so, loudly, in stdout: "that is a demo shortcut, not something the real tool ever does on your archive." Asserted by `test_demo_end_to_end` |

### Fragilities — things that look fine and are not

| # | Where | The problem |
|---|---|---|
| **T1** | `tests/test_m3_retrieve.py:495` | The `recall >= 0.75` assertion passes at a measured **0.769** — a margin of less than one event out of 39. Any change that re-rolls hash bucket assignment (`dim`, `ngram_range`, the blake2b key derivation, even NFKC behaviour across Python versions) can flip it red. The code comment at line 486 already warns about this. **If it fails, measure before assuming the bar is wrong** — and if you widen the embedder to 1024 buckets the number should go *up*, not down |
| **T2** | `cli.cmd_judge` + `EventStore.save_judgments` | Judgments are `INSERT OR REPLACE` and never cleared. Switching backends leaves a silent mix. See work item 10 |
| **T3** | `cli._build_index` | Rebuilds the whole vector index on every `search` and every `judge`. 1s on 2,026 events; minutes on a real archive. `VectorIndex.load` is written and unused. See work item 9 |
| **T4** | `cli.cmd_demo` | Imports `tests.corpus_fixture` and mutates `sys.path`. The `demo` subcommand only works from a source checkout — `pip install exhibit-a` and run `demo` and you get an `_OperationalError`. That is handled, but it means `demo` is not a product feature, it is a development one |
| **T5** | `cmd_calibrate` interactive path | Shows the human the model's JSON-output instructions. See work item 2 |
| **T6** | `.txt` / `.json` / `coverage.json` exports, in **three** places (`cli.cmd_exhibit`, `cli._write_json`, `pipeline.run_case`) | Written world-readable (0644) while the PDF and sidecar are 0600 — and they contain the same verbatim evidence. Verified on both `exhibit-a exhibit` and `run_case` output. See work item 4 |
| **T6b** | `tests/test_environment.py::test_forbidden_dependencies_absent` | Asserts `torch` and `sentence_transformers` are absent. Installing a real embedding model **turns the suite red**. Correct for CI, wrong for a workstation with weights — see §8 |
| **T6c** | `exhibit_a/pipeline.py` vs `exhibit_a/retrieve/pipeline.py` | Two modules named `pipeline`. `from exhibit_a.pipeline import ...` is the whole-case facade; `from exhibit_a.retrieve.pipeline import ...` is the retrieval funnel. A bare `import pipeline` or a careless relative import will pick the wrong one |
| **T6d** | `cli.cmd_demo` vs `pipeline.run_case` | Two full end-to-end implementations of the same sequence. They agree today (both produce 140 entries / 49 incidents); nothing enforces that they keep agreeing. See work item 5 |
| **T7** | Two different `MissedEstimate` classes | `exhibit_a/calibrate/stats.py:450` and `exhibit_a/exhibit/build.py:76`. **Same name, different fields, different arithmetic.** The calibrate one is a population Horvitz–Thompson estimate over judged events with `judged_population` / `represented_population` / `unrepresented_population`; the exhibit one is derived from the manifest alone as `selected × precision × (1-recall)/recall`. Both are correct for their purpose, and both print "about N missed" to a user. If you `from ... import MissedEstimate` you will get whichever you typed last. **Rename one** — `PopulationMissedEstimate` and `ManifestMissedEstimate` — before you confuse them at 2 a.m. |
| **T8** | `email_thread_id` | Threads by normalized subject only, not `References`/`In-Reply-To`. Renamed threads split; unrelated same-subject threads merge |
| **T9** | `EventStore.sources()` | Groups by `source_file`, so every photo is its own "source". 4,000 photos → 4,000 coverage rows |
| **T10** | `Incident.participants` | Raw per-source sender strings, no identity resolution. One human can appear twice (observed). See work item 8 |
| **T11** | `iter_mbox` | Stdlib `mailbox.mbox` indexes the entire file in memory. Never tested above 409 messages. A 20 GB Takeout is unproven |
| **T12** | WhatsApp system lines containing `": "` | Documented in `whatsapp.py`'s module docstring: a locale where a subject change reads `You changed the subject to: "Trip"` parses the text before `": "` as a sender name. The format offers no way to distinguish it, and guessing would mean inventing structure. Shared with the normative reference parser, so the goldens agree |
| **T13** | `whatsapp._detect_day_first` | Reads the entire file a second time before parsing. Correct, but O(2n) I/O on very large exports |
| **T14** | Coverage gap edges | `CoverageGap.start`/`.end` are the timestamps of the **bracketing events**, not the empty span's edges. The corpus's true hole is 2023-11-12..2024-03-18 (127 days); the report says 2023-11-10..2024-03-19 (130 days). The test allows a 2-day tolerance and explains why (`test_m6_incidents.py:333`). The sentence "No source contains any message between X and Y" is still true — `between` excludes the endpoints — but it reads as if it were the hole itself |
| **T15** | `pyproject.toml` extra is `dev`, CI installs `[test]` | Adding exhibit-a to the CI matrix without renaming the extra fails at the install step |
| **T16** | `filterwarnings = ["error::DeprecationWarning:exhibit_a.*"]` | A future numpy/reportlab deprecation surfacing through exhibit_a code turns the suite red. That is intentional (you want to know), but it means a dependency bump can break CI without any code change |
| **T17** | `SentenceTransformerEmbedder.embed` | `# pragma: no cover`. **Never executed by any test.** The first person to install sentence-transformers is the first person to run that method |
| **T18** | `OllamaBackend._post_chat` | Same: the only socket in the codebase, tested only via monkeypatch. Nobody has ever seen this talk to a real daemon |

---

## 11. Quick reference

### Golden ids (from `SPEC.md`; also all in `tests/fixtures/corpus/ground_truth.json`)

| what | id |
|---|---|
| G1, the first mold report (WhatsApp iOS, `_chat.txt` line 44) | `ev_e192f5bd9026f2e4` |
| the attachment line (body starts with U+200E `<attached: `) | `ev_2b65039f0ad95815` |
| Android system line, `sender == ""` | `ev_a6087fd7c8806c27` |
| the formal mbox complaint (`<m00218@corpus.example>`) | `ev_46fc8f6cbdf140c3` |
| CSV data row 268 | `ev_354cf8d98f816fe8` |
| photo `IMG_2101.jpg` EXIF | `ev_24476253d62c0871` |
| `again?` — the whole reason `ThreadWindow` exists | `ev_1e22e77ba16f9267` |

### Corpus facts

2,026 events, 2022-09-05 .. 2025-08-10, America/New_York.
109 WhatsApp iOS + 959 WhatsApp Android + 409 mbox + 545 CSV + 4 photos.
43 relevant events in 9 incidents (all ≥ 10 days apart, intra-incident spacing < 66h).
35 tagged hard negatives. 4 short context-dependent relevant messages
(`again?`, `it's back.`, `any update?`, `still nothing`).
One deliberate 127-day hole, 2023-11-12 .. 2024-03-18, empty in every source.

### Where things are

```
products/exhibit-a/
  SPEC.md                       the build contract, M1-M8, with test lists  (READ THIS)
  README.md                     user-facing; the honesty notes are load-bearing
  exhibit_a/types.py            the contract                                (READ THIS SECOND)
  exhibit_a/pipeline.py         run_case: the whole case as one call        (READ THIS THIRD)
  exhibit_a/provenance.py       rule 1's enforcement
  exhibit_a/connectors/         M1
  exhibit_a/store/db.py         M2
  exhibit_a/retrieve/           M3
  exhibit_a/judge/              M4
  exhibit_a/calibrate/          M5
  exhibit_a/incidents/          M6
  exhibit_a/exhibit/            M7
  exhibit_a/cli.py              M8
  tests/fixtures/make_corpus.py normative reference parsers + corpus generator
  tests/fixtures/corpus/        the committed synthetic archive + ground_truth.json
docs/FEATURES.md:163            the designed-but-unbuilt feature set for this product
docs/IDEAS.md:35                where the product came from
```

### If you only do three things

1. **Put it in CI** (item 1) so the 221 green tests stay green. Two lines: rename the `dev` extra
   to `test` in `pyproject.toml`, add `exhibit-a` to the workflow matrix.
2. **Collapse `cmd_demo` onto `run_case`** (item 5) so there is one end-to-end path instead of
   two that already disagree about where their defaults live.
3. **Run it against a real Ollama and a real embedder** (items 6, 7a) and write the new numbers
   into §1 of this document. Today: precision 0.293, 49 incidents for 9 real ones. That gap is
   the whole difference between "the plumbing is correct" — which it demonstrably is, 221 tests
   and a hash-verifying PDF say so — and "the tool is good."

### Before you trust any number in this document

```bash
cd /home/user/ai-text-classification-rnn/products/exhibit-a
git log --oneline -5                                   # how far has the tree moved?
python3 -m pytest tests/ --no-header -o addopts="" -q   # expect 221 passed
exhibit-a demo --out /tmp/check                        # expect 140 entries, 49 incidents, PASS
```
If those three disagree with §1, §1 is stale and the code is right. Update §1.
