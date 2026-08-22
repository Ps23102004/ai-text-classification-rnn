# Exhibit A — Build Specification

Issue-scoped evidence selection over a personal message archive, fully
offline. This document is the contract for modules M1–M8. The type contract
lives in `exhibit_a/types.py`; read its docstrings first. The shared test
corpus lives in `tests/fixtures/corpus/` with ground truth; every module
tests against it through the `corpus` fixture in `tests/conftest.py`.

## The two rules (non-negotiable)

**Rule 1 — THE MODEL SELECTS. THE CODE COPIES.**
Evidence text in any output is copied byte-for-byte from the event store by
deterministic code. The model never rewrites, summarizes-in-place,
paraphrases, corrects a typo, or emits any string that lands in an evidence
block. The model's only outputs are: a relevance score with a rationale
(audit-only), and a proposed incident label (always rendered with
`types.MODEL_PROPOSED_MARKER`). Every exhibit entry carries the event's
`content_hash`; `verify_exhibit` must be able to re-derive every quoted
character from the store. A single altered character is a spoliation
problem, so treat any hash mismatch as a hard failure.

**Rule 2 — NEVER CLAIM COMPLETENESS.**
No output may say or imply "these are all the relevant messages." Outputs
report what was selected, at what threshold, with what measured recall on
the labeled sample (with confidence intervals), and which date ranges have
no data. `types.NON_COMPLETENESS_STATEMENT` must appear verbatim in every
exhibit manifest (`ExhibitManifest` enforces this). Do not add wording
anywhere that softens or contradicts it.

## Global constraints

- Python 3.11. Dependencies are already installed and pinned in
  `pyproject.toml`: numpy, rapidfuzz, python-dateutil, jinja2, reportlab,
  tzdata (+ pytest, pytest-cov). **Install nothing else.** stdlib
  `sqlite3` has FTS5 (verified by `tests/test_environment.py`).
- Nothing leaves the machine. The only permitted network I/O in the entire
  codebase is `judge.OllamaBackend` talking to a user-configured
  **localhost** URL, and it must refuse non-loopback hosts (raise
  `PrivacyError`). No telemetry, no CDN, no other sockets. Tests never
  need a network.
- No emoji anywhere in source or CLI output. Type hints throughout.
  Dataclasses (`frozen=True, slots=True`) for structured data. No stubs or
  TODOs on the main path.
- Every module ships real pytest tests in `tests/test_m<N>_*.py` and you
  must run them (`python3 -m pytest tests/ -q` from the product root).
  The whole suite runs offline on the deterministic backends.
- Timestamps are timezone-aware everywhere (`types.ensure_aware`).
- Determinism: given the same store, issue, backend and parameters, every
  module produces identical output. Seed any RNG explicitly.

## Canonical identity (normative)

An event's identity is defined by `types.compute_content_hash`:
sha256 over length-prefixed `(source_kind.value, thread_id, sender,
timestamp as UTC isoformat(timespec="microseconds"), body)`;
`event id = "ev_" + hash[:16]`.

Consequences you must preserve:
- `source_file` / `source_row_ref` are provenance, **not** identity:
  re-ingesting the same export from a different path deduplicates.
- Attachments are not hashed; attachment placeholders already appear
  verbatim in body text.
- Two genuinely identical messages (same thread, sender, timestamp, body)
  deduplicate. That is intended. Known limitation, documented in README:
  the Android WhatsApp format has minute precision, so two *identical*
  bodies from the same sender in the same minute would collapse.

Per-source `thread_id` conventions (normative; the reference parsers in
`tests/fixtures/make_corpus.py` implement them exactly):

| source | thread_id | sender | timestamp |
|---|---|---|---|
| WhatsApp | `whatsapp:` + slug of chat key. Chat key = parent dir name when the file is `_chat.txt`, else the file stem. `slugify` = lowercase, `[^a-z0-9]+` -> `-`, strip `-`. | display name before the first `": "`; `""` for system lines | wall time in the file, localized with `ZoneInfo(default_tz)` (exports carry no zone) |
| Email mbox | `email:` + slug of subject after repeatedly stripping `^(re|fwd|fw)(\[\d+\])?:\s*` (case-insensitive); `email:no-subject` when empty | `Name <addr>` if the From header has a display name, else bare addr (via `email.utils.parseaddr`) | `parsedate_to_datetime(Date header)` (offset preserved) |
| Generic CSV | the `thread_id` column | the `sender` column | `datetime.fromisoformat(timestamp)`; must carry an offset, else `ConnectorError` |
| iMessage | `imessage:` + `chat.chat_identifier` | `handle.id` (phone/email), `"Me"` for `is_from_me=1` | Apple epoch (2001-01-01 UTC); value > 1e12 means nanoseconds, else seconds |
| Photos | `photos:camera-roll` | the configured `self_name` | EXIF `DateTimeOriginal` + `OffsetTimeOriginal`; fall back to `default_tz` when the offset tag is absent |

## Golden provenance examples (from the committed corpus)

Any M1 implementation must reproduce these exact ids (they are also all in
`ground_truth.json`; the corpus tests check the full set):

- `whatsapp/landlord-dale/_chat.txt` line 44, raw
  `[4/8/24, 9:12:03 AM] Priya Sharma: Dale, there is black mold ...`
  -> thread `whatsapp:landlord-dale`, sender `Priya Sharma`,
  ts `2024-04-08T09:12:03-04:00`, id **ev_e192f5bd9026f2e4**.
- Attachment line (leading `‎` before `[`, second `‎` retained
  verbatim at the start of body):
  body `‎<attached: 00000041-PHOTO-2024-04-08-09-13-27.jpg>`
  -> id **ev_2b65039f0ad95815**.
- Android system line `9/5/22, 18:02 - Anita Sharma created group "Sharma
  Fam"` -> sender `""`, body `Anita Sharma created group "Sharma Fam"`,
  id **ev_a6087fd7c8806c27**.
- mbox message-id `<m00218@corpus.example>` (formal mold complaint) ->
  thread `email:mold-in-bathroom-unit-4b`, sender
  `Priya Sharma <priya.sharma@fastmail.example>`,
  ts `2024-05-06T08:58:00-04:00`, id **ev_46fc8f6cbdf140c3**.
- CSV data row 268 -> thread `sms:fixit-maintenance`,
  ts `2024-05-27T16:10:26-04:00`, id **ev_354cf8d98f816fe8**.
- `photos/IMG_2101.jpg` EXIF -> ts `2024-04-08T09:13:27-04:00`,
  id **ev_24476253d62c0871**.
- The short message `again?` (only judgeable in context) ->
  id **ev_1e22e77ba16f9267**, ts `2024-10-03T07:58:05-04:00`.

## The corpus fixture (built; do not regenerate casually)

2,026 events, 2022-09-05 .. 2025-08-10 (America/New_York), across
`whatsapp/landlord-dale/_chat.txt` (109, iOS 12h format),
`whatsapp/sharma-fam.txt` (959, Android 24h format), `email/archive.mbox`
(409), `sms/sms_export.csv` (545), `photos/*.jpg` (4, real EXIF).
Ground truth: 43 relevant events in 9 incidents (I1..I9, all >= 10 days
apart, intra-incident spacing < 66h), 35 tagged hard negatives (a
dishwasher-repair saga with the same landlord, building notices about
plumbing/exhaust-fan work from the same management domain, mold jokes),
4 short context-dependent relevant messages (`again?`, `it's back.`,
`any update?`, `still nothing`), and a deliberate coverage gap
2023-11-12 .. 2024-03-18 (127 days, empty in every source).
Access it via the `corpus` fixture (`tests/corpus_fixture.py`):
paths, `relevant_ids`, `hard_negative_ids`, `short_relevant_ids`,
`seed_ids`, `incidents`, `incident_by_event`, `gap`, `issue_description`,
`self_name`, `self_email`, `default_tz`, `total_events`.
Regenerating: `python3 tests/fixtures/make_corpus.py` is byte-identical;
if you change the generator you must recommit corpus + updated goldens.

---

# M1 — Connectors (`exhibit_a/connectors/`)

Files: `base.py` (errors, shared helpers), `whatsapp.py`, `mbox.py`,
`csvfile.py`, `imessage.py`, `photos.py`; re-export everything from
`exhibit_a/connectors/__init__.py`.

```python
# base.py
class ConnectorError(Exception):
    """Raised when a source file is missing, malformed, or unusable.
    The message must say which file and what is wrong with it."""

def slugify(text: str) -> str: ...
def normalize_subject(subject: str) -> str: ...
def email_thread_id(subject: str) -> str: ...
def canonical_email_sender(from_header: str) -> str: ...

# whatsapp.py  (handles BOTH the iOS and Android formats, auto-detected
# per line; U+200E/U+200F/U+FEFF stripped from line starts only;
# U+202F or space accepted before AM/PM; continuation lines appended to
# the previous body with "\n"; system lines get sender="")
def iter_whatsapp(
    path: Path,
    *,
    default_tz: str,
    self_name: str,
    chat_key: str | None = None,
) -> Iterator[Event]: ...

# mbox.py  (stdlib mailbox with factory=email.message_from_binary_file
# using email.policy.default; body = get_body(preferencelist=("plain",))
# .get_content(), "" when absent; attachments via iter_attachments();
# source_row_ref = f"key={key};message-id={msgid}")
def iter_mbox(path: Path, *, self_addrs: frozenset[str]) -> Iterator[Event]: ...

# csvfile.py  (header: timestamp,thread_id,sender,is_me,body;
# source_row_ref = f"row={n}" with n starting at 1 for the first data row)
def iter_generic_csv(path: Path) -> Iterator[Event]: ...

# imessage.py  (real chat.db schema: message/handle/chat +
# chat_message_join/chat_handle_join; date is Apple-epoch ns or s;
# missing file or missing tables -> ConnectorError with a clear message
# that names the path and explains where chat.db normally lives)
def iter_imessage(db_path: Path, *, self_name: str = "Me") -> Iterator[Event]: ...

# photos.py  (jpg/jpeg, EXIF APP1 walk for 0x9003/0x9011; files without
# EXIF datetime are skipped with a counted warning, never a crash)
def iter_photos(dir_path: Path, *, default_tz: str, self_name: str) -> Iterator[Event]: ...
```

Every connector yields `Event.create(...)` — never construct hashes by
hand. Bodies are VERBATIM: no strip(), no whitespace normalization, no
unicode normalization. The reference parsers in
`tests/fixtures/make_corpus.py` are normative for WhatsApp, mbox, CSV and
photos; read them before writing anything.

iMessage schema to code against (M1's own tests create a temp chat.db with
exactly this shape and Apple-epoch timestamps in BOTH units):

```sql
CREATE TABLE handle (ROWID INTEGER PRIMARY KEY, id TEXT, service TEXT);
CREATE TABLE chat (ROWID INTEGER PRIMARY KEY, guid TEXT,
                   chat_identifier TEXT, display_name TEXT);
CREATE TABLE message (ROWID INTEGER PRIMARY KEY, guid TEXT, text TEXT,
                      handle_id INTEGER, date INTEGER, is_from_me INTEGER,
                      attributedBody BLOB);
CREATE TABLE chat_message_join (chat_id INTEGER, message_id INTEGER);
CREATE TABLE chat_handle_join (chat_id INTEGER, handle_id INTEGER);
```
Apple epoch = 2001-01-01T00:00:00Z (offset 978307200s from Unix). Rows
with NULL `text` yield body `""` (typedstream decoding of
`attributedBody` is out of scope; count and report them).

**Tests (`tests/test_m1_connectors.py`):**
1. `test_whatsapp_ios_golden`: parse the landlord chat; assert 109 events;
   assert the G1 golden id, sender, timestamp and byte-exact body; assert
   the attachment-line event `ev_2b65039f0ad95815` has verbatim body
   starting with `"‎<attached: "` and one `Attachment` with filename
   `00000041-PHOTO-2024-04-08-09-13-27.jpg`.
2. `test_whatsapp_android_golden`: parse the family chat; assert 959
   events; assert the system-line event `ev_a6087fd7c8806c27` has
   `sender == ""`; assert the multi-line grocery-list event
   `ev_fe22785624ba7331` body contains exactly three `"\n- "` joins and
   its `source_row_ref` points at the first line of the message.
3. `test_mbox_golden`: parse the mbox; assert 409 events; assert
   `ev_46fc8f6cbdf140c3` (thread, canonical sender, offset-preserving
   timestamp); assert its jpg attachment surfaced as an `Attachment`;
   assert an html-alternative newsletter yields the text/plain body.
4. `test_csv_and_photos_golden`: CSV gives 545 events incl.
   `ev_354cf8d98f816fe8`; a quoted multi-line CSV body survives verbatim;
   photos give 4 events incl. `ev_24476253d62c0871` with body `""`.
5. `test_full_corpus_reproduces_ground_truth`: run all connectors over the
   corpus; the resulting id set contains every id in
   `corpus.relevant_ids | corpus.hard_negative_ids` and totals 2,026
   unique ids (this is the acceptance test for the whole module).
6. `test_imessage_reader_and_degradation`: build a temp chat.db with the
   schema above containing 3 messages (one ns-dated, one s-dated, one
   NULL-text); assert ids/threads/senders and Apple-epoch conversion
   to tz-aware UTC; then assert `iter_imessage(Path("/nonexistent"))`
   raises `ConnectorError` whose message names the path; a CSV row with a
   naive timestamp also raises `ConnectorError`.

---

# M2 — Store (`exhibit_a/store/`)

Files: `db.py` (schema + EventStore), `__init__.py` re-exports.

```python
@dataclass(frozen=True, slots=True)
class InsertStats:
    inserted: int
    deduplicated: int

@dataclass(frozen=True, slots=True)
class IntegrityReport:
    events_checked: int
    mismatched_event_ids: tuple[str, ...]
    @property
    def ok(self) -> bool: ...

class EventStore:
    def __init__(self, path: Path | str) -> None: ...   # ":memory:" allowed
    def close(self) -> None: ...
    def __enter__(self) -> "EventStore": ...
    def __exit__(self, *exc: object) -> None: ...
    def migrate(self) -> None: ...                      # idempotent, versioned
    def insert_events(self, events: Iterable[Event]) -> InsertStats: ...
    def count(self) -> int: ...
    def get_event(self, event_id: str) -> Event | None: ...
    def get_events(self, event_ids: Sequence[str]) -> list[Event]: ...
    def all_events(self) -> Iterator[Event]: ...        # (timestamp, id) order
    def thread_events(self, thread_id: str) -> list[Event]: ...
    def thread_window(self, event_id: str, *, before: int = 3,
                      after: int = 3) -> ThreadWindow: ...
    def sources(self) -> list[SourceCoverage]: ...      # per source_file
    def search_bm25(self, query: str, *,
                    limit: int = 200) -> list[tuple[str, float]]: ...
    def verify_integrity(self) -> IntegrityReport: ...
    # judgments / labels persistence used by M4/M5/M8:
    def save_judgments(self, judgments: Iterable[RelevanceJudgment]) -> None: ...
    def load_judgments(self) -> list[RelevanceJudgment]: ...
    def save_labels(self, labels: Iterable[Label]) -> None: ...
    def load_labels(self) -> list[Label]: ...
```

Schema notes (normative):
- `events` table keyed by `id`; UNIQUE index on `content_hash`; secondary
  index on `(thread_id, timestamp)`. Store timestamps as UTC ISO strings
  plus the original UTC offset in seconds so events reconstruct with a
  `timezone(timedelta(seconds=off))` tzinfo preserving the same instant.
  Attachments in a child table or JSON column; reconstruct tuples.
- FTS5: `CREATE VIRTUAL TABLE events_fts USING fts5(body,
  content='events', content_rowid='rowid')` kept in sync by triggers (or
  by the insert path — either way prove it with a test). `search_bm25`
  returns `(event_id, score)` with score = `-bm25(events_fts)` so higher
  is better, filtered to score ordering, query passed as a quoted-string
  OR-query built from the raw user text (escape double quotes; never let
  user text reach FTS5 syntax as operators).
- `insert_events` is a single transaction; dedup = `INSERT OR IGNORE` on
  the content_hash unique index, counted precisely.
- `migrate()` records a schema_version and is a no-op when current.
- `verify_integrity` recomputes every event's hash via
  `Event.verify_content_hash` and reports mismatches (evidence-grade
  paranoia: it must actually re-read rows, not trust cached objects).
- `thread_window` orders the thread by `(timestamp, source_row_ref)` and
  takes N strictly-previous and N strictly-following events; no time cap —
  the previous message in a sparse thread may be weeks old, and that IS
  the context (see the corpus message `again?`).

**Tests (`tests/test_m2_store.py`):**
1. `test_ingest_corpus_counts`: ingest all five corpus sources through M1;
   `InsertStats.inserted == 2026`, `count() == 2026`; re-ingest the same
   files -> `inserted == 0, deduplicated == 2026`.
2. `test_migrate_idempotent`: `migrate()` twice on the same path, then
   reopen the file and migrate again; no error, schema_version stable,
   data intact.
3. `test_roundtrip_verbatim`: for the golden ids in this SPEC,
   `get_event(id).body` is byte-identical to the connector output
   (compare against a fresh parse), tzinfo offset preserved
   (`-04:00`/`-05:00`), attachments reconstructed;
   `verify_integrity().ok` over the whole store.
4. `test_integrity_detects_tampering`: `UPDATE events SET body = body || 'x'`
   on one row via raw SQL; `verify_integrity()` reports exactly that id.
5. `test_bm25_finds_mold`: `search_bm25("black mold bathroom ceiling")`
   returns >= 10 hits; the G1 event ranks in the top 5; scores strictly
   descending; a query containing `"` and `OR` does not raise.
6. `test_thread_window_context`: `thread_window(ev_1e22e77ba16f9267)`
   ("again?") returns 3 before / 3 after from `whatsapp:landlord-dale`
   only, in chronological order, and the before-window includes the
   photo-attachment message sent seconds earlier.

---

# M3 — Retrieval (`exhibit_a/retrieve/`)

Files: `embed.py`, `index.py`, `fuse.py`, `pipeline.py`.

```python
# embed.py
class HashingNgramEmbedder:
    """Deterministic offline embedding: character 3–5-grams plus
    lowercased word unigrams, hashed (blake2b, seeded by construction
    params) into `dim` buckets, log-tf weighted, L2-normalized, float32.
    THIS IS A WEAKER STAND-IN for a real embedding model: it captures
    lexical similarity only, no semantics. Say exactly that in its
    docstring and in README. It exists so retrieval-quality tests are
    meaningful without downloadable weights."""
    def __init__(self, dim: int = 512,
                 ngram_range: tuple[int, int] = (3, 5)) -> None: ...
    name: str            # "hashing-ngram-v1-d512"
    dim: int
    deterministic: bool  # True
    def embed(self, texts: Sequence[str]) -> np.ndarray: ...

class SentenceTransformerEmbedder:
    """Optional real backend. Import sentence_transformers lazily inside
    __init__; if unavailable raise RuntimeError telling the user this
    container has no model weights and the offline backend is in use.
    deterministic = False. NOT importable at module top level."""
    def __init__(self, model_name: str = "all-MiniLM-L6-v2") -> None: ...

def get_embedding_backend(name: str = "offline") -> EmbeddingBackend: ...
    # "offline" -> HashingNgramEmbedder; "sentence-transformers" -> real

# index.py
class VectorIndex:
    def __init__(self, backend: EmbeddingBackend) -> None: ...
    def build(self, events: Iterable[Event]) -> None: ...
    def search(self, query_text: str, *,
               limit: int = 200) -> list[tuple[str, float]]: ...  # cosine
    def save(self, path: Path) -> None: ...   # .npz + json meta w/ backend name
    @classmethod
    def load(cls, path: Path, backend: EmbeddingBackend) -> "VectorIndex": ...
        # refuses (ValueError) a backend whose name differs from the meta

# fuse.py
def rrf_fuse(rankings: Sequence[Sequence[tuple[str, float]]], *,
             k: int = 60, limit: int | None = None) -> list[Candidate]: ...
    """Reciprocal rank fusion: score(id) = sum(1/(k + rank_i)). Populate
    Candidate.bm25_score / vector_score from rankings[0] / rankings[1]
    (None when absent), fused_score, and 1-based rank. Ties broken by
    event id for determinism."""

# pipeline.py
def issue_query_text(issue: Issue, store: EventStore) -> str: ...
    """Issue description + the verbatim bodies of any seed events (pulled
    from the store; unknown seed ids raise ValueError)."""

def retrieve_candidates(store: EventStore, index: VectorIndex, issue: Issue,
                        *, limit: int = 300) -> list[Candidate]: ...
    """BM25 + vector search with issue_query_text, RRF-fused, truncated to
    limit, then filtered to issue date bounds when set."""

def expand_windows(store: EventStore, candidates: Sequence[Candidate], *,
                   before: int = 3, after: int = 3) -> list[ThreadWindow]: ...
    """One ThreadWindow per candidate (same order). THE key design: an
    8-word message is only judgeable with its neighbours."""
```

**Tests (`tests/test_m3_retrieve.py`)** (build the store once per module
via an ingest fixture):
1. `test_offline_embedder_properties`: deterministic across instances
   (same config -> identical matrices); rows L2-normalized; empty string
   embeds to a zero vector without warnings; similar strings ("black mold
   on the ceiling" vs "mold on the bathroom ceiling") have cosine > 0.35
   while an unrelated string ("dinner at Lucia's on Friday") scores lower
   than the similar pair.
2. `test_vector_index_roundtrip`: build over the corpus store, save, load,
   identical search results; loading with a mismatched backend name raises
   `ValueError`.
3. `test_rrf_fusion_math`: hand-built rankings; an id ranked 1st+1st beats
   1st+3rd; ids present in only one ranking carry `None` for the other
   score; ranks are 1..n contiguous; equal-score ties order by event id.
4. `test_retrieval_covers_every_incident`: with the ground-truth issue
   description (`corpus.issue_description`, no seeds), the top 300 fused
   candidates contain >= 1 ground-truth relevant event from EACH of the 9
   incidents, and overall recall of non-short relevant events
   (`relevant_ids - short_relevant_ids`, 39 events) is >= 0.75. (Short
   messages are recovered by M4's neighbour promotion, not retrieval.)
5. `test_seed_events_help`: adding `corpus.seed_ids` to the issue does not
   lower the incident-coverage count from test 4.
6. `test_windows_carry_context`: retrieve, expand; for any candidate in
   `whatsapp:landlord-dale` the window events all share that thread and
   are chronologically ordered around the focus.

---

# M4 — Judge (`exhibit_a/judge/`)

Files: `backends.py`, `judge.py`.

```python
# backends.py
class PrivacyError(Exception):
    """Raised when a backend would talk to a non-loopback host."""

class OllamaBackend:
    """Real LLM seam. POSTs to {base_url}/api/chat with format="json" and
    options={"temperature": 0, "seed": 7}; retries malformed JSON once by
    reprompting with the parse error. __init__ raises PrivacyError unless
    the URL host resolves to 127.0.0.1/::1/localhost. Uses only stdlib
    urllib; timeout parameter required. Never imported by tests that run
    in CI; construction with the default localhost URL must not connect."""
    def __init__(self, base_url: str = "http://127.0.0.1:11434",
                 model: str = "llama3.1:8b", timeout_s: float = 120.0) -> None: ...
    name: str
    def generate_json(self, *, system: str, prompt: str,
                      schema: Mapping[str, Any]) -> dict[str, Any]: ...

class ScriptedBackend:
    """Deterministic test backend. The judge prompt ALWAYS contains a line
    `EVENT_ID: <id>` (see build_prompt); ScriptedBackend extracts it and
    returns responses[id], else default_response, else raises KeyError.
    A response of Exception instance is raised instead (for failure-path
    tests). Records every prompt it saw in .calls for assertions."""
    def __init__(self, responses: Mapping[str, dict[str, Any] | Exception],
                 default_response: dict[str, Any] | None = None) -> None: ...

class DeterministicKeywordBackend:
    """Transparent offline stand-in used by the demo: scores relevance as
    weighted keyword overlap between the issue text and the window text
    (rapidfuzz token_set_ratio is available if useful). Its rationale
    string must state it is a keyword heuristic, not a language model.
    Deterministic. This keeps `exhibit-a demo` honest and runnable with
    no model on the machine."""
    def __init__(self, issue_keywords: Sequence[str] | None = None) -> None: ...

# judge.py
JUDGMENT_SCHEMA: dict[str, Any]  # {"score": number 0..1, "rationale": str}
LABEL_SCHEMA: dict[str, Any]     # {"label": str}  (<= 60 chars enforced)

def build_prompt(issue: Issue, window: ThreadWindow) -> str: ...
    """Contains: the issue description; the numbered window transcript
    with sender names and timestamps, focus marked with `>>> FOCUS`; and
    a line `EVENT_ID: <focus id>`. The model reads evidence — that is fine
    and necessary. It is the OUTPUT path that never carries its text."""

def judge_candidates(
    backend: LlmBackend, issue: Issue, windows: Sequence[ThreadWindow], *,
    max_retries: int = 1,
) -> tuple[list[RelevanceJudgment], list[JudgeFailure]]: ...
    """One judgment per window (decided_by=MODEL, backend_name set,
    score clamped to [0,1]). Backend exceptions / bad shapes become
    JudgeFailure — NEVER a silent score of 0; failures mean 'a human must
    look', not 'irrelevant'."""

def promote_neighbours(
    store: EventStore, judgments: Sequence[RelevanceJudgment], *,
    min_score: float = 0.5, before: int = 3, after: int = 3,
    already_judged: AbstractSet[str] = frozenset(),
) -> list[ThreadWindow]: ...
    """Second-round windows for the unjudged thread-neighbours of every
    event judged >= min_score. This is how 'again?' gets judged even when
    retrieval could never surface it: it neighbours a strong hit."""

def judge_with_expansion(
    backend: LlmBackend, store: EventStore, issue: Issue,
    windows: Sequence[ThreadWindow], *, promote_min_score: float = 0.5,
    rounds: int = 1, max_retries: int = 1,
) -> tuple[list[RelevanceJudgment], list[JudgeFailure]]: ...
    """judge_candidates, then `rounds` promotion passes. Judgments are
    unique per event id (first round wins on duplicates)."""
```

Rationales are persisted via `store.save_judgments` for audit and shown in
the labeling UI, but no rationale string may be passed to M6/M7 output
types (ExhibitEntry structurally cannot carry one — keep it that way).

**Tests (`tests/test_m4_judge.py`):**
1. `test_prompt_contains_window_and_event_id`: for the `again?` window,
   `build_prompt` includes the photo-attachment neighbour text, the
   `>>> FOCUS` marker on `again?`, the line `EVENT_ID:
   ev_1e22e77ba16f9267`, and the issue description.
2. `test_scripted_judging_and_clamping`: ScriptedBackend returns 1.3 and
   -0.2 for two ids -> scores clamp to 1.0 / 0.0; decided_by == MODEL;
   backend_name recorded.
3. `test_failures_are_not_zero_scores`: a backend that raises for one id
   and returns `{"score": "not a number"}` for another yields exactly two
   `JudgeFailure`s after retries, zero judgments for those ids, and
   `.calls` shows `max_retries + 1` attempts for the malformed one.
4. `test_neighbour_promotion_recovers_short_messages`: oracle
   ScriptedBackend (ground truth -> 0.95, else 0.05) over the top-300
   retrieval windows; after `judge_with_expansion(rounds=1)`, every id in
   `corpus.short_relevant_ids` has a judgment; selecting >= 0.5 yields
   overall ground-truth recall >= 0.95 and precision 1.0 (the oracle
   isolates the plumbing: any loss is OUR bug, not the model's). If 300
   candidates genuinely cannot reach it, raising the test's retrieval
   limit to 400 is acceptable; weakening the recall bar is not.
5. `test_ollama_backend_refuses_remote_hosts`: construction with
   `http://example.com:11434` and `http://10.0.0.5:11434` raises
   PrivacyError; `http://127.0.0.1:11434` and `http://localhost:11434`
   construct fine without any socket I/O.
6. `test_keyword_backend_is_deterministic_and_honest`: two instances give
   identical scores over 20 corpus windows; its rationale contains
   "keyword heuristic"; it scores the G1 mold-report window strictly
   higher than a `Dinner at Lucia's` family window.

---

# M5 — Calibration (`exhibit_a/calibrate/`)

This is the credibility core: pure numpy/stdlib statistics, no model
anywhere. The user hand-labels ~40 sampled messages, sees the
precision/recall curve, and picks a threshold with honest uncertainty.

Files: `sample.py`, `session.py`, `stats.py`.

```python
# sample.py
@dataclass(frozen=True, slots=True)
class StratifiedSample:
    event_ids: tuple[str, ...]          # to be labeled, deterministic order
    bin_edges: tuple[float, ...]        # len == n_bins + 1, spans [0, 1]
    bin_of_event: dict[str, int]        # sampled id -> bin index
    population_bin_counts: tuple[int, ...]  # ALL judged events per bin

def stratified_sample(judgments: Sequence[RelevanceJudgment], *,
                      n: int = 40, n_bins: int = 8,
                      seed: int = 7) -> StratifiedSample: ...
```

Sampling is stratified over the score range, NOT uniform-random, for two
reasons you must restate in comments: (a) judged scores pile up near 0 and
1, so uniform sampling spends most labels on obvious cases and starves the
decision boundary where the threshold will actually sit; (b) stratification
guarantees every score region contributes labels, so the sweep is defined
across the whole range. Allocation: as equal as possible per non-empty bin
(round-robin from the fullest bins for the remainder), sampled without
replacement per bin with `random.Random(seed)`.

BUT stratified sampling changes the sampling distribution, so **unweighted
precision/recall over the labeled set would be biased**. Every estimate in
`stats.py` therefore weights each labeled event by
`w_i = N_bin(i) / n_bin(i)` (population count over labeled count in that
event's bin) — a Horvitz–Thompson estimate of the population confusion
counts. Get this wrong and the tool lies to a lawyer; the oracle test
below is designed to catch it.

```python
# session.py
class LabelingSession:
    """Drives hand-labeling. Presents windows (the human sees context,
    like the model did), records Labels, persists via store.save_labels
    incrementally so an interrupted session resumes."""
    def __init__(self, store: EventStore, sample: StratifiedSample) -> None: ...
    def next_unlabeled(self) -> ThreadWindow | None: ...
    def record(self, event_id: str, relevant: bool, note: str = "") -> None: ...
        # rejects ids outside the sample (ValueError)
    def labels(self) -> list[Label]: ...
    @property
    def remaining(self) -> int: ...

# stats.py
def wilson_interval(successes: float, n: float,
                    z: float = 1.959964) -> ConfidenceInterval: ...
    """Wilson score interval; accepts non-integer weighted counts.
    n == 0 -> ConfidenceInterval(0.0, 1.0) (total ignorance, stated)."""

def effective_sample_size(weights: Sequence[float]) -> float: ...
    """Kish: (sum w)^2 / sum(w^2). Used as n for intervals on weighted
    estimates; comment that this is an approximation and conservative
    relative to raw counts."""

def sweep(judgments: Sequence[RelevanceJudgment],
          labels: Sequence[Label], sample: StratifiedSample, *,
          thresholds: Sequence[float] | None = None,  # default 0.00..1.00 step 0.02
          ) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]: ...
    """(thresholds, precision, recall, f1), all weighted as above.
    precision at thresholds selecting nothing = 1.0 by convention (state
    it); recall with zero weighted positives raises ValueError('no
    positive labels; label more or lower the sampling floor')."""

def choose_threshold(thresholds: np.ndarray, precision: np.ndarray,
                     recall: np.ndarray, *,
                     target_recall: float = 0.90) -> tuple[float, str]: ...
    """DEFAULTS TO HIGH RECALL and says so: picks the HIGHEST threshold
    whose weighted recall >= target_recall (maximizing precision subject
    to the recall floor); if no threshold reaches the floor, picks the
    threshold with maximum recall (ties -> higher precision) and the
    policy string must say the floor was unreachable. Returned policy
    text states: the rule, the target, and that for evidence work missing
    a relevant message (low recall) is worse than reviewing extra ones
    (low precision)."""

def calibrate(judgments: Sequence[RelevanceJudgment],
              labels: Sequence[Label], sample: StratifiedSample, *,
              target_recall: float = 0.90) -> CalibrationResult: ...
    """Assembles types.CalibrationResult: sweep arrays as tuples, chosen
    threshold, sample_size=len(labels), positives_in_sample, the weighted
    precision/recall at the chosen threshold, and Wilson intervals at the
    chosen threshold using effective_sample_size of the weights involved
    (precision: weights of selected labeled events; recall: weights of
    positive labeled events)."""
```

**Tests (`tests/test_m5_calibrate.py`):**
1. `test_stratified_sample_covers_bins`: judgments spread over [0,1]
   (e.g. oracle judgments over corpus retrieval, or synthetic); every
   non-empty bin contributes >= 1 sampled id; deterministic for a fixed
   seed; different seed -> different sample; n respected when population
   allows; all sampled ids exist in the judgments.
2. `test_wilson_known_values`: wilson_interval(8, 10) ==
   (0.4901, 0.9433) to 3 decimal places (standard published value);
   (0, 10) has low == 0.0 and high approx 0.2775; (10, 10) high == 1.0;
   n=0 -> (0.0, 1.0).
3. `test_weighted_sweep_matches_census_on_oracle`: construct judgments
   for ALL 2,026 corpus events with a deterministic score generator that
   spreads scores (ground truth relevant -> high-ish, noise -> low-ish,
   with seeded jitter and a few hard negatives mid-range). Compute exact
   population precision/recall at every threshold (census over the full
   judgment set vs corpus.relevant_ids). Then: stratified-sample 40,
   label them from ground truth, weighted sweep. Assert the weighted
   estimates track the census within 0.15 absolute at every threshold
   where the census selects >= 20 events, and that an UNWEIGHTED sweep
   is farther from the census than the weighted one at the chosen
   threshold (this is the test that catches missing weights).
4. `test_choose_threshold_prefers_recall`: on the same data, the chosen
   threshold's weighted recall >= 0.90 when achievable; policy string
   contains "recall"; when no threshold achieves the floor (force with
   target_recall=1.0 over noisy scores) the policy says the floor was
   not reachable.
5. `test_labeling_session_flow`: session over an in-memory store; labels
   persist across a simulated interrupt (new session object, same store);
   `next_unlabeled` returns windows until exhaustion; recording an
   out-of-sample id raises ValueError; sample size ~40 stays practical
   (assert sample.event_ids length == min(40, judged population)).
6. `test_calibration_result_shape`: CalibrationResult arrays parallel;
   chosen threshold appears in thresholds; CIs within [0,1] and contain
   the point estimates; positives_in_sample matches the labels.

---

# M6 — Incidents and coverage (`exhibit_a/incidents/`)

Files: `segment.py`, `coverage.py`.

```python
# segment.py
DEFAULT_GAP_HOURS: float = 72.0
"""Why 72h: disputes move in day-scale bursts (a report, the reply, the
follow-up two mornings later), while distinct occasions are typically a
week or more apart. 72h merges a weekend pause into one incident but
still splits occasions separated by >= 4 days. It is a parameter, not a
truth; the CLI exposes --gap-hours."""

def segment_incidents(events: Sequence[Event], *,
                      gap_hours: float = DEFAULT_GAP_HOURS) -> list[Incident]: ...
    """Sort selected events chronologically (across sources — an incident
    interleaves WhatsApp, email, SMS); split where consecutive events are
    > gap_hours apart; Incident ids "inc_<n>", ordinals 1..m chronological,
    start/end from member timestamps, participants = sorted unique senders
    (empty-string system senders excluded), model_proposed_label = ""."""

def propose_incident_labels(backend: LlmBackend, issue: Issue,
                            incidents: Sequence[Incident],
                            store: EventStore) -> list[Incident]: ...
    """Asks the backend (LABEL_SCHEMA) for a <= 60 char label per incident
    from the member events; returns NEW Incident objects with
    model_proposed_label set. On backend failure the label stays "" —
    never a made-up fallback string pretending to be a summary. Labels
    are proposals; every renderer must show MODEL_PROPOSED_MARKER."""

# coverage.py
def build_coverage(store: EventStore, *, min_gap_days: float = 14.0,
                   generated_at: datetime) -> CoverageReport: ...
    """sources() per file; global gap scan over ALL events sorted by
    timestamp, reporting every consecutive delta > min_gap_days as a
    CoverageGap; unknowns = COVERAGE_BASE_UNKNOWNS + one computed
    sentence per gap ("No source contains any message between X and Y
    (N days). The tool cannot know whether messages existed.") + a
    sentence naming each ingested source's covered range. generated_at
    is a parameter for determinism in tests."""
```

**Tests (`tests/test_m6_incidents.py`):**
1. `test_segmentation_recovers_nine_incidents`: feed exactly the 43
   ground-truth relevant events (fetched from the ingested store);
   default 72h gap yields exactly 9 incidents whose event-id sets equal
   `corpus.incidents` (order and membership).
2. `test_gap_parameter_sensitivity`: gap_hours=48 splits incident I4
   (its internal 58.7h silence) into two -> 10 incidents; gap_hours=24*14
   merges I1+I2 (13 days apart) -> fewer than 9.
3. `test_participants_and_bounds`: the I4 incident's participants ==
   {"Priya Sharma", "Dale Kowalski", "FixIt Maintenance"}; start/end
   match ground truth start/end instants; ordinals strictly chronological.
4. `test_proposed_labels_are_marked`: ScriptedBackend returns labels;
   propose_incident_labels sets them; a label > 60 chars from the backend
   is rejected as a JudgeFailure-style skip (stays "");
   MODEL_PROPOSED_MARKER appears next to the label in
   `exhibit_a.incidents.segment.format_incident_heading` (provide it)
   whenever the label is non-empty.
5. `test_coverage_finds_the_seeded_gap`: over the full corpus store,
   exactly one gap > 60 days is reported and it brackets 2023-11-12 ..
   2024-03-18 (within a day either side); total_events == 2026;
   per-source first/last match the corpus manifest span; unknowns
   include every COVERAGE_BASE_UNKNOWNS sentence plus one naming the gap.
6. `test_coverage_honesty_with_min_gap`: min_gap_days=200 -> zero gaps
   BUT the unknowns still carry the base statements (the report never
   implies completeness just because no gap crossed the threshold).

---

# M7 — Exhibit rendering (`exhibit_a/exhibit/`)

Files: `build.py`, `render_pdf.py`, `render_text.py`, `verify.py`.

```python
# build.py
def assemble_exhibit(
    store: EventStore, issue: Issue, incidents: Sequence[Incident], *,
    threshold: float, judge_backend: str, embedding_backend: str,
    calibration: CalibrationResult | None, coverage: CoverageReport,
    title: str, generated_at: datetime,
) -> Exhibit: ...
```
`assemble_exhibit` is THE code path of rule 1: it re-fetches every incident
member event from the store (`get_events`), verifies each
`Event.verify_content_hash()` (raise `ExhibitIntegrityError` on any
failure), orders entries chronologically within incident ordinal order,
numbers them 1..n, and copies `event.body` into `ExhibitEntry.body`
untouched. It never accepts bodies from arguments. Manifest counts, the
calibration numbers when present, `coverage_gap_count`, and the verbatim
`NON_COMPLETENESS_STATEMENT` fill the `ExhibitManifest`.

```python
# render_pdf.py
def render_pdf(exhibit: Exhibit, out_path: Path) -> Path: ...
```
reportlab, letter size. Layout: cover page (title; issue description;
manifest block including threshold, counts, calibration recall/precision
with CIs or the words "not calibrated"; the non-completeness statement in
full; coverage gap count with a pointer to the coverage report). Then
incidents in ordinal order: a header block per incident (`Incident N -
<label> [model-proposed]` when labeled, date range, participants), then
each entry: a header line `Entry <n>  <timestamp with offset>
<source_kind>  <sender>` plus `sha256:<first 16 hex>` right-aligned, and
the verbatim body in Courier 8.5 with wrapped long lines (wrapping is
presentation; the manifest carries the exact bytes). Multi-line bodies keep
their line breaks. Page numbers `Page X of Y` on every page (two-pass
canvas). Also `Generated by Exhibit A <version>` in the footer.

Alongside the PDF, `render_pdf` writes `<out_path>.manifest.json`:
`types.to_jsonable(exhibit)` plus `{"pdf_sha256": <hash of the written
pdf>, "body_sha256": {event_id: sha256(utf-8 body bytes)}}`. This sidecar
is what verification consumes (parsing text back out of a PDF is not a
chain of custody).

```python
# render_text.py
def render_text(exhibit: Exhibit) -> str: ...   # same structure, plain text
def render_json(exhibit: Exhibit) -> str: ...   # json.dumps(to_jsonable(...))

# verify.py
@dataclass(frozen=True, slots=True)
class VerificationFailure:
    entry_number: int
    event_id: str
    reason: str

@dataclass(frozen=True, slots=True)
class VerificationReport:
    entries_checked: int
    pdf_present: bool
    pdf_sha256_matches: bool
    manifest_statement_ok: bool
    failures: tuple[VerificationFailure, ...]
    @property
    def ok(self) -> bool: ...

def verify_exhibit(manifest_path: Path, store: EventStore) -> VerificationReport: ...
```
`verify_exhibit` re-reads the sidecar, and for every entry: fetches the
event from the store, recomputes the content hash from store fields,
compares to the entry's `content_hash`, compares the store body byte-for-
byte against the manifest body AND its recorded `body_sha256`; checks the
pdf file's sha256 against `pdf_sha256`; checks the embedded
non-completeness statement is verbatim. Any drift -> a failure row naming
the entry. It must catch: a store row edited after rendering, a manifest
edited by hand, a swapped pdf.

**Tests (`tests/test_m7_exhibit.py`)** (fixture: ingested corpus store +
the 9 ground-truth incidents + a fixed `generated_at`):
1. `test_assemble_verbatim_and_numbering`: 43 entries numbered 1..43,
   chronological within incidents; every entry body is byte-identical to
   `store.get_event(id).body` (including the `‎<attached:` marks and
   multi-line email bodies); incident ordinals 1..9.
2. `test_pdf_renders_and_carries_manifest`: pdf exists, starts `%PDF-`,
   >= 10 pages (extract `/Type /Page` count or use reportlab's page
   counter return); sidecar exists; sidecar body for the `again?` entry
   == `again?`; the non-completeness statement appears in the sidecar and
   in the extracted pdf text stream at least once (reportlab compresses
   streams — check via zlib-decompressing stream objects, or assert
   against the cover-page text you drew; keep it robust, not fragile).
3. `test_verify_clean_pass`: verify_exhibit -> ok, entries_checked == 43,
   pdf_sha256_matches, no failures.
4. `test_verify_catches_store_tamper`: after rendering, alter one event
   body in the store via raw SQL; verify reports exactly that entry with
   a hash-mismatch reason; restore; alter the manifest JSON body of one
   entry (add a space); verify reports it; replace the pdf with other
   bytes; pdf_sha256_matches becomes False.
5. `test_no_rationale_can_reach_output`: construct judgments with
   rationales, run the full assemble+render path, and assert a sentinel
   rationale string (`"RATIONALE_SENTINEL_9Q4"` set on every judgment)
   appears nowhere in the pdf bytes, the sidecar, render_text, or
   render_json output.
6. `test_exhibit_without_calibration_says_so`: calibration=None renders
   "not calibrated" wording on the cover and manifest fields null in the
   sidecar; the non-completeness statement is still present (it is never
   conditional).

---

# M8 — CLI (`exhibit_a/cli.py`)

Extend the existing argparse scaffold. Global flags: `--data-dir PATH`
(default `./data`, holds `store.db`, `index.npz`, `issue.json`,
`judgments`, exports) and `--json` (machine-readable output on stdout;
human text otherwise). Exit codes: 0 success, 1 operational failure
(missing store, judge failures remaining), 2 usage error.

```python
def main(argv: list[str] | None = None) -> int: ...

# subcommands (each a cmd_<name>(args) -> int function):
# ingest   PATH...            [--kind auto|whatsapp|mbox|csv|imessage|photos]
#                             [--tz ZONE] [--self-name NAME] [--self-addr ADDR]...
#          prints InsertStats + per-file counts; unknown/failed files are
#          reported per-file and set exit 1 without aborting other files.
# issue    set "DESCRIPTION" [--name N] [--seed EVENT_ID]... [--from DATE]
#          [--to DATE] | show
# search   [--limit N]        retrieval only; table of candidates with
#                             both scores; --json emits Candidates.
# judge    [--backend keyword|ollama|scripted:FILE] [--limit N]
#          [--promote-rounds N]; persists judgments; prints failure count.
# calibrate [--n 40] [--target-recall 0.9] [--label EVENT_ID=yes|no]...
#          without --label args: interactive loop showing each window and
#          reading y/n/skip from stdin (testable via monkeypatched input);
#          prints the sweep table, CIs, and the chosen-threshold policy.
# incidents [--threshold T] [--gap-hours H] [--propose-labels]
# exhibit  --out PATH.pdf [--threshold T] [--title T] [--text] [--json-export]
# verify   --manifest PATH [--json]   exit 1 on any failure
# coverage [--min-gap-days D]
# demo     [--out DIR]  runs the WHOLE pipeline on the bundled corpus with
#          DeterministicKeywordBackend, and labels the calibration sample
#          from tests/fixtures/corpus/ground_truth.json, PRINTING CLEARLY
#          that in real use a human labels and that the demo judge is a
#          keyword heuristic stand-in for a local LLM. Produces the pdf +
#          manifest + coverage report in DIR and verifies at the end.
```

Implementation notes: subcommand functions live in `cli.py` or a thin
`exhibit_a/app.py`; everything through the module APIs above (no SQL in
the CLI). `--json` output is `types.to_jsonable` structures; never print
rationales in `--json exhibit` paths (they are in `judge --json`, which
is an audit view, with a note). The console script is already wired
(`exhibit-a = exhibit_a.cli:main`).

**Tests (`tests/test_m8_cli.py`)** (drive `main([...])` in-process with
tmp data dirs; capture stdout):
1. `test_ingest_and_coverage_json`: ingest the corpus paths; `--json`
   coverage reports total_events 2026 and the seeded gap; exit 0.
2. `test_issue_search_judge_flow`: set the ground-truth issue; search
   --json returns 300 candidates; judge --backend keyword persists
   judgments (count > 0, failures == 0); exit codes 0.
3. `test_calibrate_noninteractive`: judge first, then calibrate with
   forty `--label id=yes/no` args taken from ground truth; output
   contains a threshold, "recall", and a Wilson interval; --json emits a
   CalibrationResult.
4. `test_exhibit_verify_roundtrip`: incidents + exhibit to a tmp pdf;
   verify --manifest exits 0; corrupt the pdf file; verify exits 1 and
   names the mismatch.
5. `test_demo_end_to_end`: `demo --out tmp` exits 0, writes pdf +
   manifest + coverage; stdout contains the keyword-heuristic disclosure,
   the non-completeness statement, and NO claim of completeness; the
   produced exhibit contains >= 30 of the 43 ground-truth events and
   every entry hash-verifies (run verify_exhibit on it).
6. `test_unknown_and_bad_input_paths`: ingest of a nonexistent file exits
   1 with the filename in stderr/stdout; malformed CSV (naive timestamps)
   reported per-file; `exhibit` before `judge` fails with a message
   telling the user what to run first (exit 1).

---

# Build order and integration gates

M1 -> M2 -> M3 -> M4 -> M5 -> M6 -> M7 -> M8. After each module: run the
full suite (`python3 -m pytest tests/ -q`), keep everything green. The
acceptance gate for the finished product is `tests/test_m8_cli.py::
test_demo_end_to_end` plus `verify_exhibit` passing over the demo output.

Two cross-module invariants to re-test at the end (M8 owns them):
- grep the produced demo pdf bytes and sidecar for the rationale sentinel
  (M7 test 5 pattern) — nothing model-authored in evidence output;
- the demo stdout and pdf must contain the non-completeness statement and
  the coverage gap; if either is missing the build is wrong, not the test.
