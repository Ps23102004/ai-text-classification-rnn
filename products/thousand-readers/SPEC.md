# SPEC -- Thousand Readers

This is the build contract for modules M1-M8. `thousand_readers/types.py` is the normative
datatype contract (read its module docstring first: it fixes the ablation design, the
composite score, the z-scoring scheme, and the sign conventions). This file fixes public
APIs, algorithms, and the tests each module must ship. Deviations require a comment in the
code explaining why, and must not change any type in `types.py` or any signature marked
NORMATIVE.

## 0. Ground rules (apply to every module)

1. Python 3.11, type hints on every public function and method. No emoji anywhere in source
   or CLI output.
2. Dependencies are frozen: numpy 2.x, scipy 1.17, jinja2 3.1, pytest, pytest-cov, stdlib.
   Do NOT add packages. No torch, no sentence-transformers, no nltk/spacy.
3. No network in tests. The Ollama backend is tested through an injected fake transport.
   Everything else runs on `SimulatedBackend` / `HashingEmbedder`.
4. Determinism: all randomness flows from `numpy.random.default_rng` seeded via
   `types.stable_seed(...)` or seeds derived from it. Never call `random.*`, never seed from
   time, never use built-in `hash()` for anything persistent.
5. Honesty rule: no string in code, CLI output, report templates, or docs may claim or imply
   the tool predicts real human behaviour. `types.VALIDITY_DISCLAIMER` is the single source
   of truth and must appear verbatim in the HTML report, the terminal report, and `run`'s
   human-readable output.
6. No silent grid truncation, no silent NaN handling, no significance without FDR
   correction. Raise loud `ValueError`s.
7. Every module ships its tests in `tests/test_m<k>_<name>.py` and keeps the whole suite
   green. Budget: the full suite must finish in under 120 s on a laptop CPU (the coverage
   test in section 10 gets at most 45 s of that).
8. Build order and allowed imports (a module may import only from types and modules above
   it): types -> M1 personas, M2 document -> M3 backends (may import M1 axis level names)
   -> M4 panel, M5 stats, M6 objections -> M7 report -> M8 cli -> integration tests.

## 1. Contract recap (see types.py for the full statement)

* Variants: `baseline` plus `ablate_{i:03d}` for each measured sentence i; variant text is
  built by code (M2), differing from baseline by exactly sentence i.
* Read identity: `ReadKey(persona_id, variant_id, repeat_index)`; per-read seed is
  NORMATIVE: `read_seed(persona.seed, variant_id, repeat_index)`.
* Scalar under analysis: `Rubric.composite` = mean of the four 1-7 item scores.
* z-scoring: per persona, against that persona's own baseline mean and shrunk sd.
* `SentenceEffect.mean_z_delta` > 0 means the panel scored the document better WITHOUT the
  sentence (the sentence is costing you). Reports label it "score change when removed".
* Ground truth `effect` is the opposite (authoring) sign: contribution while present.
* `significant` is only ever `q_value <= alpha` (Benjamini-Hochberg).

---

## M1 personas -- `thousand_readers/personas/`

Files: `axes.py`, `sampling.py`, `render.py`; re-export public API from `__init__.py`.

### Public API (NORMATIVE)

```python
# axes.py
PROMPT_VERSION: str = "pv1"          # bump when any fragment or the template changes
DEFAULT_AXES: tuple[PersonaAxis, ...]  # exactly these axes and level names:
#   role:               gatekeeper | decision_maker | domain_expert | generalist
#   seniority:          junior | mid | senior
#   skepticism:         trusting | neutral | skeptical
#   time_pressure:      rushed | steady | unhurried
#   domain_familiarity: novice | familiar | expert
# 4 * 3 * 3 * 3 * 3 = 324 distinct cells.

# render.py
def render_system_prompt(assignment: Mapping[str, str],
                         axes: Sequence[PersonaAxis] = DEFAULT_AXES) -> str
def persona_id(position: int, assignment: Mapping[str, str]) -> str
    # f"p{position:02d}-{sha8}" where sha8 = sha256 of (PROMPT_VERSION + sorted assignment) first 8 hex
def persona_seed(panel_seed: int, assignment: Mapping[str, str]) -> int
    # stable_seed("persona", panel_seed, *flattened sorted assignment) -- position-independent

# sampling.py
def sample_personas(n: int, panel_seed: int,
                    axes: Sequence[PersonaAxis] = DEFAULT_AXES) -> tuple[Persona, ...]
def axis_marginals(personas: Sequence[Persona],
                   axes: Sequence[PersonaAxis] = DEFAULT_AXES) -> dict[str, dict[str, int]]
```

### Behavior

* Every AxisLevel's `prompt_fragment` is one or two concrete second-person sentences (e.g.
  skeptical: "You have been burned by polished documents before and you look for the catch.").
  Fragments must describe reading disposition only -- no demographic attributes, no real
  names, no employer names.
* `render_system_prompt` produces: a fixed header stating the persona is ONE specific reader
  who judges only what is on the page and answers in strict JSON, then the five fragments in
  fixed axis order (role, seniority, skepticism, time_pressure, domain_familiarity). The
  result must be byte-identical for equal assignments (it is the cacheable prompt prefix).
* `sample_personas` -- STRATIFIED sampling, not uniform random. Required comment in the code
  justifying it, in substance: with n=32 uniform draws over 324 cells, individual axis
  levels routinely end up with 5-vs-16 imbalances (multinomial noise); panel means then
  overweight whatever disposition was overdrawn, inflating between-run variance and breaking
  the symmetry that split-half reliability assumes. Stratification pins every marginal to
  within 1 without biasing anything.
  Algorithm (deterministic given panel_seed):
  1. For each axis independently, build a level column of length n containing each level
     floor(n/L) or ceil(n/L) times (as equal as possible), then shuffle it with
     `default_rng(stable_seed("axis-column", panel_seed, axis.name))`.
  2. Zip the columns into n assignments.
  3. Repair duplicate assignments by swapping the values of ONE axis column between the
     duplicate row and another row (choose via the rng; a column swap preserves that axis's
     marginal exactly). Bounded at 500 swaps; raise RuntimeError if still duplicated
     (practically unreachable for n <= 64).
  4. Personas are returned in row order with `persona_id(position, assignment)`,
     `persona_seed(panel_seed, assignment)`, rendered prompt.
* Constraints: `2 <= n <= 324` else ValueError.

### Tests (`tests/test_m1_personas.py`)

1. `test_marginal_balance`: for n in (24, 32, 40), every axis's level counts differ by at
   most 1 (`axis_marginals`).
2. `test_deterministic_in_seed`: same (n, seed) twice -> identical tuple (ids, assignments,
   prompts, seeds); different seed -> different assignment sequence.
3. `test_no_duplicate_assignments`: n=64, three seeds -> all 64 assignments distinct.
4. `test_prompt_contains_all_five_fragments_in_order`: rendered prompt contains each
   assigned level's fragment, in the fixed axis order, and starts with the fixed header.
5. `test_persona_seed_position_independent`: two panels with different n containing the same
   assignment give that assignment the same `persona_seed` (cache stability), while ids
   differ only in the position prefix.
6. `test_bounds`: n=1 and n=325 raise ValueError.

---

## M2 document -- `thousand_readers/document/`

Files: `segmenter.py`, `variants.py`; re-export from `__init__.py`.

### Public API (NORMATIVE)

```python
# segmenter.py
ABBREVIATIONS: frozenset[str]   # see list below
def segment(text: str) -> tuple[Sentence, ...]
def document_from_text(text: str, document_id: str, title: str = "") -> Document
def load_document(path: str | Path, document_id: str | None = None, title: str = "") -> Document
    # document_id defaults to the file stem; text is the file content VERBATIM (no strip)

# variants.py
class VariantConstructionError(ValueError): ...
def build_variant(document: Document, ablated_index: int | None) -> DocumentVariant
def all_variants(document: Document, max_sentences: int) -> tuple[tuple[DocumentVariant, ...], tuple[int, ...]]
    # returns (variants, dropped_sentence_indices); variants[0] is ALWAYS the baseline,
    # then ablations in ascending sentence order for sentences [0, min(n, max_sentences)).
    # Never raises for oversized docs -- the CALLER (M4) decides whether dropping is allowed.
def removed_text(document: Document, variant: DocumentVariant) -> str
    # recovers exactly what build_variant removed; raises VariantConstructionError if the
    # variant does not correspond to a single-sentence deletion of this document.
```

### Segmenter: choice and rules

Hand-written rule-based segmenter. Justification (required as a comment): the input domain
is short-form edited prose (cover letters, abstracts, pitch emails) with conventional
punctuation; pysbd/nltk/spacy would add a heavy or model-downloading dependency for no
accuracy gain on this domain, and offline determinism is a hard product requirement. The
fixture ground-truth files pin the expected output exactly, which is a stronger guarantee
than any library's changelog.

Rules (in order):
1. Normalize nothing. Work on the original string; spans must satisfy
   `text[start:end] == sentence.text` (Document enforces this).
2. Paragraph boundaries (two-plus consecutive newlines) always end a sentence, whether or
   not terminal punctuation is present (greetings "Dear Dr. Chen,", sign-offs). Single
   newlines are NOT boundaries (a sign-off block "Sincerely,\nPriya Nair" is one sentence).
3. Within a paragraph, a sentence ends at `.`, `!` or `?` when:
   * optionally followed by closing quotes/brackets (`"`, `'`, U+2019, U+201D, `)`, `]`) --
     the break comes AFTER those, and
   * followed by whitespace and then an uppercase letter, digit, or opening quote, and
   * the token ending at the punctuation is not a known abbreviation, and
   * the punctuation is not between digits (decimals: `1.2M`, `99.9%`, `0.81`).
4. `ABBREVIATIONS` (token immediately before the period, matched with its internal periods,
   case-sensitive): Dr, Mr, Mrs, Ms, Prof, Sr, Jr, St, vs, etc, al, e.g, i.e, cf, ca, Inc,
   Ltd, Co, Corp, No, Fig, Eq, approx, dept, U.S, U.K, B.S, M.S, B.A, M.A, Ph.D, a.m, p.m,
   P.S. A known abbreviation never ends a sentence, even before a capital ("Dr. Okafor",
   "e.g. The", "P.S. Relay").
5. A line whose first non-space chars are a bullet (`- `, `* `) or an enumerator (`1. `,
   `2) `) starts a new sentence, and the marker chars belong to that sentence's span (so
   ablation removes the whole item). The enumerator period is not a sentence break.
6. Sentence spans exclude surrounding inter-sentence whitespace; every non-whitespace char
   of the document belongs to exactly one sentence.

### Variant construction (NORMATIVE algorithm)

`build_variant(doc, None)` returns the baseline: `text` identical to `doc.text`.
`build_variant(doc, i)`:
1. `left = doc.text[:s.start]`, `right = doc.text[s.end:]`.
2. Seam cleanup on `left + right`, applied only at the join: collapse runs of spaces/tabs to
   one space; collapse 3+ newlines to exactly 2; if the seam leaves a space immediately
   before a newline or at the start/end of the text, drop it. If deleting the sentence
   empties its paragraph, the paragraph's blank-line separator collapses too (no empty
   paragraph remains).
3. The result must be non-empty (deleting the only sentence raises VariantConstructionError).

`removed_text` is the guard: align variant text against baseline text around the recorded
span and return the removed substring; after whitespace normalization
(`" ".join(x.split())`) it must equal the normalized sentence text, else raise. M4 runs this
guard on every variant it schedules.

### Tests (`tests/test_m2_document.py`)

1. `test_fixture_segmentation_matches_ground_truth` (the anchor test): for each of the three
   fixtures, `load_document` yields exactly `GroundTruth.n_sentences` sentences and
   `sentences[i].text == gt.sentences[i].text` for all i.
2. `test_span_exactness_and_coverage`: for every fixture sentence,
   `doc.text[s.start:s.end] == s.text`; spans are ascending, non-overlapping; every
   non-whitespace char index of `doc.text` is inside some span.
3. `test_tricky_tokens_do_not_split`: direct `segment()` calls covering: "Dr. Chen was
   there.", "It saved $1.2M in costs.", "We met at 3 p.m. and left.", "See Alvarez et al.
   for details.", "P.S. We integrate with Xero." -- each is ONE sentence; and
   'He wrote, "It works." Then he left.' is TWO with the break after the closing quote.
4. `test_paragraph_break_ends_unpunctuated_line`: "Dear Dr. Chen,\n\nThanks." -> two
   sentences; "Sincerely,\nPriya Nair\n" at end of text -> one sentence containing the
   newline.
5. `test_variant_differs_by_exactly_one_sentence`: for every sentence of every fixture,
   `removed_text(doc, build_variant(doc, i))` normalizes to sentence i's normalized text;
   variant text contains no double spaces, no triple newlines, and does not contain the
   deleted sentence's text.
6. `test_all_variants_order_and_truncation`: baseline first, ablations ascending;
   `max_sentences=10` on the 18-sentence cover letter returns dropped indices (10..17) and
   11 variants; `max_sentences >= n` drops nothing. Bullet-list micro-doc: deleting an item
   removes its marker line entirely.

---

## M3 backends -- `thousand_readers/backends/`

Files: `base.py` (BackendError), `simulated.py`, `ollama.py`, `embeddings.py`.

### Public API (NORMATIVE)

```python
# base.py
class BackendError(RuntimeError): ...

# simulated.py
@dataclass(frozen=True)
class SimPersonaParams:
    bias: float          # raw points added to the latent score
    noise_sd: float      # per-read latent noise sd
    sensitivity: float   # multiplies sentence effects

class SimulatedBackend:  # implements LlmBackend
    name: str  # "simulated"
    def __init__(self, ground_truth: GroundTruth, base_score: float = 4.2,
                 item_noise_sd: float = 0.25) -> None
    def read(self, persona, variant, rubric, key, seed) -> Read
    def label_objection_clusters(self, exemplar_groups, seed) -> list[str]
    def persona_params(self, persona: Persona) -> SimPersonaParams
    def expected_read_mean(self, persona: Persona, variant: DocumentVariant) -> float
    def expected_objection_tag(self, variant: DocumentVariant) -> str | None
    def expected_panel_z_delta(self, personas: Sequence[Persona], sentence_index: int,
                               n_mc: int = 4000, mc_seed: int = 99) -> float

def synthetic_ground_truth(document: Document, seed: int) -> GroundTruth
    # for arbitrary user docs run under --backend simulated without an effects file:
    # every sentence gets effect ~ Normal(0, 0.06) clipped to [-0.15, 0.15] from
    # default_rng(stable_seed("synthetic-gt", seed, document.text_sha256, index)), tag None.

# ollama.py
class OllamaBackend:  # implements LlmBackend
    name: str  # f"ollama:{model}"
    def __init__(self, model: str, host: str = "http://localhost:11434",
                 timeout_s: float = 120.0, temperature: float = 0.7,
                 max_retries: int = 2,
                 transport: Callable[[str, dict], dict] | None = None) -> None
    # transport(url, payload_dict) -> response_dict; default uses urllib.request with
    # the timeout. Injectable so tests never touch the network.

# embeddings.py
class HashingEmbedder:  # implements EmbeddingBackend
    name: str  # "hashing-tfidf-char35-d512"
    def __init__(self, dim: int = 512, ngram_min: int = 3, ngram_max: int = 5) -> None
    def embed(self, texts: Sequence[str]) -> npt.NDArray[np.float64]

class OllamaEmbedder:  # implements EmbeddingBackend; optional real backend
    name: str  # f"ollama-embed:{model}"
    def __init__(self, model: str = "nomic-embed-text",
                 host: str = "http://localhost:11434", timeout_s: float = 60.0,
                 transport: Callable[[str, dict], dict] | None = None) -> None
```

### SimulatedBackend: the mathematical model (NORMATIVE -- this is the test instrument)

Ground truth: per-sentence effects beta_i in authoring sign (positive = helps while
present), from the fixture JSON or `synthetic_ground_truth`.

Persona parameters, derived from axis level names plus a persona-seeded idiosyncrasy:

    bias        b_p = skepticism{trusting +0.50, neutral 0.00, skeptical -0.60}
                    + seniority{junior +0.10, mid 0.00, senior -0.20}
                    + Normal(0, 0.15) drawn from default_rng(stable_seed("sim-persona", persona.seed))
    noise sd    s_p(noise) = time_pressure{rushed 0.85, steady 0.55, unhurried 0.35}
    sensitivity s_p = domain_familiarity{novice 0.7, familiar 1.0, expert 1.3}
                    * exp(Normal(0, 0.05)) from the same persona rng (second draw)
    role        gives ZERO-SUM per-item tilts t_{p,k} in [-0.15, +0.15]:
                gatekeeper favors clarity and intent_to_act; domain_expert favors
                credibility; generalist favors interest; decision_maker flat. Zero-sum so
                the composite is untouched and the latent model below stays exact.

One read of variant v (present-sentence set P(v)) with the read seed passed in:

    rng   = numpy.random.default_rng(seed)                # the seed given to read()
    L     = base_score + b_p + s_p * sum_{i in P(v)} beta_i + rng.normal(0, noise_sd_p)
    x_k   = clamp(round(L + t_{p,k} + rng.normal(0, item_noise_sd)), 1, 7)   per item k
    composite ~= L up to item noise, rounding, and rare clamping (base 4.2 keeps the latent
    mid-scale so clamping is negligible for |sum effects| <= ~1.5)

Objection: `expected_objection_tag(v)` = the tag of the WORST present sentence with
effect <= -0.3 and a non-None tag, else None. `read` renders it via a fixed template table:
3 phrasings per canonical tag (types.OBJECTION_TAGS -- all nine used by the fixtures), all
phrasings of one tag sharing distinctive content words so char-n-gram clustering can find
them; phrasing chosen by `rng.integers(3)`. If the tag is None: 3 mild generic phrasings
("Nothing major stood out to object to.", ...). Unknown tags (future GTs) fall back to a
template embedding the tag string itself. The objection depends only on (variant, seed) --
deterministic.

Determinism contract: `read(...)` with equal arguments returns an identical `Read`,
byte-for-byte, across processes. All rng draws come from the two rngs named above, in a
FIXED order (document the order in code; changing it is a breaking change to pinned tests).

`expected_read_mean` = base + b_p + s_p * sum(beta_i present) (no noise -- closed form).
`expected_panel_z_delta(personas, i)` = mean over personas of
    (E[comp | ablate i] - E[comp | baseline]) / SD[comp | baseline]
estimated by vectorized Monte Carlo with `default_rng(stable_seed("sim-truth", mc_seed))`,
n_mc simulated composite draws per persona per condition (use the full item pipeline:
rounding and clamping included, which is why this is MC and not closed form). This value is
"truth" for the recovery and coverage tests. Cache it per (persona tuple, i).

`label_objection_clusters`: ONE call semantics for the panel; the simulator returns, per
group, the most common canonical tag among exemplar texts (reverse-matched from its own
template table), else "misc objections". Deterministic in `seed`.

### OllamaBackend behavior

* `read` POSTs to `{host}/api/chat` with payload:
  `{"model": model, "messages": [{"role": "system", "content": persona.system_prompt},
  {"role": "user", "content": user_block}], "stream": False, "format": <json schema>,
  "options": {"temperature": temperature, "seed": seed, "num_predict": 220}}`.
  The persona preamble is ALWAYS messages[0] and byte-identical across the persona's reads
  (prefix-cache-friendly); `user_block` is: fixed rubric instructions (identical across all
  reads in the run, listing each item's question, scale and anchors, and demanding strict
  JSON `{"clarity": int, ..., "objection": str}` with a one-sentence objection), then
  "DOCUMENT:\n" + variant.text LAST, so the shared prefix is maximal.
* `format` is the JSON-schema dict for the rubric object (Ollama structured outputs); on a
  non-JSON or schema-violating reply, retry up to max_retries with the same seed, then raise
  BackendError. Parsed scores are clamped to each item's scale with `RubricItem.clamp`.
* Timeouts and connection errors raise BackendError with the url and attempt count.
  Latency of the successful attempt is recorded in `Read.latency_s`.
* `label_objection_clusters` is ONE `/api/chat` call for all groups (numbered exemplar
  lists in, JSON array of <= 6-word labels out).

### HashingEmbedder behavior

Char n-grams (n = 3..5) over lowercased text padded with single spaces; each n-gram hashed
with `hashlib.blake2b(ngram, digest_size=8)`; bucket = digest % dim, sign = +1/-1 from the
next digest bit (signed hashing reduces collision bias). Term frequency `1 + log(count)`;
IDF `log((1 + N) / (1 + df)) + 1` computed over the texts passed to THIS `embed` call
(documented: vectors comparable only within one call -- fine, M6 embeds one batch); rows
L2-normalized; empty/whitespace texts get zero rows. Pure numpy; deterministic; no fitting
state kept between calls.

### Tests (`tests/test_m3_backends.py`)

1. `test_simulated_read_deterministic`: same (persona, variant, rubric, key, seed) twice ->
   identical Read (scores, objection, everything); different seed -> different draw
   somewhere over 10 repeats.
2. `test_simulated_mean_tracks_ground_truth`: cover_letter fixture; one persona; 300 reads
   of baseline vs 300 of `ablate_004` (salary demand, beta=-0.9): observed mean composite
   difference within 0.1 of `expected_read_mean` difference (which is `-s_p * beta_4`... sign:
   ablated minus baseline = +s_p*0.9).
3. `test_z_scale_expected_delta_sign_and_size`: `expected_panel_z_delta` over a 16-persona
   panel is positive for all three planted negatives, negative for the planted positive, and
   |z| < 0.25 for every near-zero sentence of every fixture.
4. `test_objection_tag_and_templates`: baseline variant of cover_letter ->
   `expected_objection_tag` == "salary_demand" (worst present); ablating sentence 4 ->
   "desperation" (next worst); reads render a phrasing from the right template family;
   protocol conformance: `isinstance(SimulatedBackend(...), LlmBackend)` and
   `isinstance(HashingEmbedder(), EmbeddingBackend)`.
5. `test_ollama_payload_shape_and_prefix_order`: fake transport captures payloads; the
   system message is exactly `persona.system_prompt` and identical across two different
   variants for the same persona; document text appears after the rubric block in the user
   message; `options.seed` equals the passed seed; scores clamped; a transport raising
   twice then succeeding -> Read returned with max_retries=2; always-failing transport ->
   BackendError.
6. `test_hashing_embedder_properties`: deterministic across calls and processes (pin one
   vector's first 5 components); rows unit-norm; cosine("asking about salary and vacation
   upfront", "the salary demands put me off") > cosine(same, "the jargon made my eyes
   glaze"); empty text -> zero row.

---

## M4 panel -- `thousand_readers/panel/`

Files: `grid.py`, `cost.py`, `cache.py`, `runner.py`.

### Public API (NORMATIVE)

```python
# grid.py
class GridTooLargeError(ValueError): ...

@dataclass(frozen=True)
class PlanEntry:
    key: ReadKey
    persona: Persona
    variant: DocumentVariant
    seed: int              # = types.read_seed(persona.seed, key.variant_id, key.repeat_index)

def build_read_plan(document: Document, personas: Sequence[Persona], grid: GridConfig,
                    allow_truncate: bool = False) -> tuple[tuple[PlanEntry, ...], tuple[int, ...]]
    # Returns (entries, dropped_sentence_indices).
    # Raises GridTooLargeError when document.n_sentences > grid.max_sentences and
    # allow_truncate is False; the error message names the counts and the flag.
    # When truncating IS allowed, it logs (logging.getLogger("thousand_readers.panel"),
    # WARNING) exactly which sentence indices were dropped. Never drops silently.
    # Entry order (prefix-cache-friendly, NORMATIVE): personas outermost in panel order --
    # all of one persona's reads are contiguous so the server reuses the persona-preamble
    # prefix; within a persona the baseline repeats come first (resume yields baselines
    # early), then ablations ascending, repeats innermost.

# cost.py
def estimate_cost(document: Document, grid: GridConfig,
                  persona_prompt_chars: int = 700,
                  latency_s_per_call: float = 2.5, concurrency: int = 2) -> CostEstimate
    # n_calls = grid.total_reads(n_measured) + 1   (the one cluster-labeling call)
    # tokens(text) = ceil(chars / 4)
    # per-read prompt tokens = tokens(persona_prompt_chars) + tokens(rubric block ~= 620
    #   chars) + tokens(mean variant length) + 40 overhead; completion = 90 per read.
    # est_wall_clock_s = ceil(n_calls / concurrency) * latency_s_per_call
    # assumptions: one plain-language string stating every number above, plus how many
    # prompt tokens are expected to be prefix-cache hits (all but the variant text after
    # each persona's first read). No probing, no network: this is arithmetic the user can
    # check, produced BEFORE any call.

# cache.py
def run_id_for(document: Document, backend_name: str, grid: GridConfig) -> str
    # sha256 of (document.text_sha256, backend_name, canonical grid json, SCHEMA_VERSION),
    # first 12 hex chars. Any change to doc, backend, or grid = a different run.

class ReadCache:
    def __init__(self, root: Path, run_id: str) -> None   # dir root/run_id; created lazily
    @property
    def dir(self) -> Path
    def load(self) -> dict[ReadKey, Read]      # reads.jsonl, one Read.to_dict per line;
                                               # tolerates a torn final line (drops it with a warning)
    def append(self, read: Read) -> None       # append + flush; safe under the runner's lock
    def write_manifest(self, manifest: RunManifest) -> None    # manifest.json
    def read_manifest(self) -> RunManifest | None

# runner.py
def run_panel(document: Document, personas: Sequence[Persona], backend: LlmBackend,
              embedder: EmbeddingBackend, grid: GridConfig, stats: StatsConfig,
              cache_root: Path, max_workers: int = 2,
              progress: Callable[[int, int, int], None] | None = None,   # (done, total, cache_hits)
              allow_truncate: bool = False) -> PanelResult
```

### Runner behavior

1. Build the plan; run the M2 `removed_text` guard on every distinct variant once.
2. Load the cache; partition plan entries into hits and misses. `n_cache_hits` counts hits.
3. Execute misses with `concurrent.futures.ThreadPoolExecutor(max_workers)` (I/O-bound
   Ollama; the simulator does not care). Each completed Read is appended to the cache
   immediately under a lock -- an interrupted run resumes losslessly. Call `progress` after
   every completion (and once per cache hit at start).
4. A read that raises BackendError fails the run after the executor drains; the cache keeps
   everything completed, so `resume` continues. Wrap and re-raise with counts.
5. When all reads exist: M5 baselines -> z-matrix -> effects -> reliability; M6 clusters
   (this is where the single labeling call happens); assemble PanelResult with manifest
   (run_id, timing, calls planned/made/hits, dropped indices) and write `result.json`
   (PanelResult.to_json) into the cache dir.
6. The runner never reorders or drops plan entries. If the backend returns a Read whose key
   differs from the requested key, raise BackendError (protocol violation).

### Tests (`tests/test_m4_panel.py`)

1. `test_plan_size_order_and_seeds`: cover_letter, 4 personas, defaults ->
   4 * (6 + 18*2) entries; per persona: 6 baselines first then ablations ascending with 2
   repeats each; every entry's seed equals `read_seed(persona.seed, variant_id, repeat)`;
   all keys unique.
2. `test_truncation_is_loud`: grid.max_sentences=10 raises GridTooLargeError without the
   flag; with allow_truncate=True returns dropped indices 10..17 and logs them (caplog);
   manifest records them after a run.
3. `test_cost_estimate_arithmetic`: n_calls == grid.total_reads + 1; wall clock ==
   ceil(n_calls/concurrency)*latency; doubling ablated_repeats doubles only the ablated
   share; assumptions string mentions the latency, the concurrency, and prefix caching;
   `--personas 32 --max-sentences 25` on a 25-sentence doc yields 1793 calls.
4. `test_cache_roundtrip_and_torn_line`: append 5 reads, reload -> equal dict; append a
   garbage half-line to the file, reload -> 5 reads and a warning, no crash.
5. `test_resume_makes_only_missing_calls`: run a tiny grid (3 personas, 2-sentence doc,
   counting wrapper around SimulatedBackend) to completion; delete 4 lines from
   reads.jsonl; run again: exactly 4 backend calls, result identical (compare to_dict
   minus manifest timing/calls fields); run a third time: 0 calls.
6. `test_run_id_sensitivity`: run_id changes when document text, backend name, or any grid
   field changes; stable otherwise.

---

## M5 stats -- `thousand_readers/stats/`

Files: `baselines.py`, `effects.py`, `reliability.py`, `fdr.py`. Pure numpy/scipy: no I/O,
no backends. This module is the credibility core; every constant below is NORMATIVE.

### Public API (NORMATIVE)

```python
# baselines.py
def compute_baselines(reads: Sequence[Read], rubric: Rubric,
                      cfg: StatsConfig) -> dict[str, PersonaBaseline]
    # Uses only reads with key.variant_id == BASELINE_VARIANT_ID. Raises ValueError if any
    # persona has < 2 baseline reads. mean = sample mean of composites; sd_raw = ddof=1 sd.
    # sd_used (NORMATIVE):
    #   w      = (n_p - 1) / (n_p - 1 + cfg.sd_shrink_k)          # k=4 default
    #   pooled = sqrt(mean over personas of sd_raw^2)             # panel pooled sd
    #   sd_used = max(cfg.sd_floor, sqrt(w*sd_raw^2 + (1-w)*pooled^2))
    # Required comment, in substance: with 6 baseline reads a raw per-persona sd estimate
    # has ~32% relative error; dividing z-scores by it would let one lucky-tight persona
    # dominate every sentence effect. Shrinking toward the panel pooled sd (James-Stein
    # flavor) and flooring at 0.25 raw points bounds that failure mode while preserving
    # genuine persona noise differences (the time-pressure axis) in expectation.

# effects.py
def persona_sentence_matrix(reads: Sequence[Read], baselines: Mapping[str, PersonaBaseline],
                            rubric: Rubric) -> tuple[npt.NDArray[np.float64],  # M (P, S)
                                                     npt.NDArray[np.int64],    # counts (P, S)
                                                     tuple[str, ...],          # persona ids, row order
                                                     tuple[int, ...]]          # sentence indices, col order
    # M[p, s] = mean over that persona's repeats of z-scored composites of ablate_s reads,
    # z = (composite - baseline.mean) / baseline.sd_used. Raises ValueError if any cell has
    # zero reads (the grid is complete by construction; incompleteness is a bug upstream,
    # not something to nan over silently).

def estimate_effects(M, counts, sentence_indices, sentence_texts, cfg: StatsConfig
                     ) -> tuple[SentenceEffect, ...]
    # mean_z_delta[s] = M[:, s].mean()
    # CI: cluster bootstrap, resampling unit = PERSONA (rows of M). Required comment, in
    #   substance: reads within a persona share that persona's bias, sensitivity and noise
    #   level, so they are correlated; resampling individual reads would treat them as
    #   independent, understate the variance, and produce anti-conservatively narrow CIs --
    #   the exact failure that makes this product category untrustworthy. Resampling whole
    #   personas preserves the within-persona correlation structure.
    #   B = cfg.bootstrap_n draws of P row indices with replacement via
    #   default_rng(stable_seed("bootstrap", cfg.stats_seed)); vectorized: idx (B, P),
    #   means M[idx].mean(axis=1) -> (B, S); CI = percentiles ((1-ci)/2, 1-(1-ci)/2).
    # p-values: scipy.stats.ttest_1samp(M[:, s], 0.0) -- one-sample t over PER-PERSONA
    #   means, df = P-1, consistent with the persona being the sampling unit.
    # q-values: fdr.benjamini_hochberg over all S p-values of this run.
    # significant = q <= cfg.alpha. Never any other rule.

# fdr.py
def benjamini_hochberg(p_values: Sequence[float]) -> npt.NDArray[np.float64]
    # Classic step-up: sort ascending, q_(i) = min_{j >= i} p_(j) * m / j, clamp to <= 1,
    # return in the original order. Hand-rolled (~12 lines) and cross-checked in tests
    # against scipy.stats.false_discovery_control(method="bh").

# reliability.py
def split_half_reliability(M: npt.NDArray[np.float64], cfg: StatsConfig) -> Reliability
    # Scheme (NORMATIVE, and restated in the returned .method string): repeat
    # cfg.reliability_splits times with default_rng(stable_seed("split-half",
    # cfg.stats_seed, t)): permute personas, split into halves (P//2, rest), compute each
    # half's per-sentence mean vector, Pearson r between the two vectors. Average the split
    # correlations via Fisher z (clamp each r to [-0.999, 0.999]), back-transform to r_bar,
    # then Spearman-Brown ONCE: r_sb = 2*r_bar / (1 + r_bar), clamped to [-1, 1].
    # Rationale comment: SB corrects the halved panel size back to the full panel; averaging
    # in z-space avoids the skew of averaging correlations directly.
    # Requires P >= 4 and S >= 3, else ValueError.
```

### Tests (`tests/test_m5_stats.py`)

1. `test_z_scoring_removes_constitutional_bias`: two synthetic personas with identical
   effects but means 3.0 vs 5.0 (hand-built reads) -> their rows of M agree within 0.05;
   the harsh persona does not shift any mean_z_delta by more than its share.
2. `test_sd_shrinkage_and_floor`: persona with sd_raw=0.02 gets sd_used >= 0.25; persona
   with sd_raw far above pooled is pulled toward pooled by exactly the w formula (assert
   the number); n_p=2 shrinks harder (w=1/5) than n_p=6 (w=5/9).
3. `test_cluster_bootstrap_wider_than_read_bootstrap`: synthetic M built from strongly
   persona-correlated reads (persona random effect sd 0.5, read noise 0.1): the specced
   persona-bootstrap CI must be at least 1.5x wider than a (deliberately wrong, local to
   the test) read-level bootstrap CI. This test is the reason the resampling unit exists.
4. `test_bh_matches_scipy_and_hand_example`: 200 random p-vectors -> max abs diff vs
   scipy.stats.false_discovery_control < 1e-12; the worked example p=(0.01, 0.02, 0.03,
   0.04, 0.9) -> q=(0.04, 0.04, 0.04, 0.05, 0.9); q is monotone in p order.
5. `test_pvalues_uniform_under_null`: 400 null replications (M ~ iid normal, 16 personas,
   8 sentences) -> fraction of p < 0.05 in [0.03, 0.075]; with BH at alpha=0.05 the mean
   number of false discoveries per replication < 0.15.
6. `test_reliability_high_signal_low_noise_and_zero_signal`: M = strong fixed sentence
   effects + small noise -> spearman_brown >= 0.85; M = pure noise -> |spearman_brown| <=
   0.45; method string mentions "Spearman-Brown", the number of splits, and "personas".

---

## M6 objections -- `thousand_readers/objections/`

Files: `cluster.py` (kmeans + silhouette + selection), `pipeline.py`.

### Public API (NORMATIVE)

```python
# cluster.py
def kmeans(X: npt.NDArray[np.float64], k: int, seed: int, n_init: int = 10,
           max_iter: int = 100, tol: float = 1e-6) -> tuple[npt.NDArray[np.int64],
                                                            npt.NDArray[np.float64], float]
    # (labels, centers, inertia); k-means++ init; best of n_init restarts by inertia;
    # rng = default_rng(stable_seed("kmeans", seed, restart)). Pure numpy.
def mean_silhouette(X: npt.NDArray[np.float64], labels: npt.NDArray[np.int64]) -> float
    # Euclidean; singleton clusters contribute 0 (standard convention); pure numpy.
def choose_k(X: npt.NDArray[np.float64], seed: int, k_min: int = 2, k_max: int = 8
             ) -> tuple[int, dict[int, float]]
    # Try k in [k_min, min(k_max, n_distinct_rows - 1)]; pick max mean silhouette.
    # Required comment justifying the criterion, in substance: k is unknown and there are
    # no labels; silhouette is an internal criterion that trades cohesion against
    # separation and does not grow monotonically with k the way inertia does, so it can
    # be maximized rather than elbow-guessed. Known limitation (state it): silhouette
    # favors convex, similar-sized clusters -- acceptable for short single-complaint
    # texts, and the honest fallback below covers the degenerate cases.

# pipeline.py
def cluster_objections(reads: Sequence[Read], embedder: EmbeddingBackend,
                       backend: LlmBackend, seed: int, k_max: int = 8
                       ) -> tuple[ObjectionCluster, ...]
```

### `cluster_objections` behavior

1. Keep reads with non-empty objection text. Deduplicate NOTHING (share math needs every
   read), but embed unique texts once.
2. Degenerate/fallback path (honest, not clever): fewer than 6 unique texts, or best
   silhouette < 0.05 -> ONE cluster containing everything, label taken from the same
   single backend call, `label_source` = "model-proposed (single cluster: clustering
   criterion found no separation)".
3. Otherwise k = choose_k, labels = kmeans.
4. Rank clusters by `persona_share` descending: distinct personas with a read in the
   cluster / distinct personas with any objection.
5. Exemplars: up to 3 unique texts nearest their centroid.
6. Labels: ONE `backend.label_objection_clusters(exemplar_groups, seed)` call for ALL
   clusters (this is the run's only auxiliary model call; M4 counts it). label_source =
   "model-proposed".
7. `cluster_id` is the rank position; `member_keys` are the ReadKeys.

### Tests (`tests/test_m6_objections.py`)

1. `test_kmeans_recovers_separated_blobs`: 3 gaussian blobs in 8-d (sep 10 sd) ->
   choose_k picks 3; label partition matches blob assignment up to permutation (ARI-style
   check by pair counting >= 0.95); deterministic in seed.
2. `test_silhouette_sanity`: well-separated 2-blob data -> silhouette > 0.7; single blob
   split in 2 -> silhouette < 0.2.
3. `test_end_to_end_clusters_align_with_tags`: run SimulatedBackend reads over the
   cover_letter grid (8 personas, 1 repeat), cluster objections: for each planted tag, at
   least one cluster whose members' majority expected tag is that tag; cluster purity
   (majority tag share) >= 0.6 per cluster.
4. `test_persona_share_and_ranking`: hand-built reads (3 personas complain about salary, 1
   about jargon) -> salary cluster ranked first with persona_share 0.75.
5. `test_single_label_call_and_marking`: counting backend wrapper -> exactly one
   label_objection_clusters call regardless of k; every returned cluster's label_source
   contains "model"; fallback path (all objections identical) yields one cluster with the
   documented label_source.

---

## M7 report -- `thousand_readers/report/`

Files: `html.py`, `terminal.py`, `templates/report.html.j2`.

### Public API (NORMATIVE)

```python
def render_html(result: PanelResult) -> str
def write_html(result: PanelResult, path: str | Path) -> Path
def render_terminal(result: PanelResult, width: int = 100) -> str
```

### Layout (NORMATIVE order, both renderers)

1. Title + the validity disclaimer, verbatim `result.disclaimer`, visually prominent (HTML:
   a banner before any number; terminal: first block).
2. RELIABILITY: spearman_brown value, split_half_r, n_splits, method sentence, and a band
   interpretation: >= 0.80 "stable instrument"; 0.60-0.79 "moderate: treat the ranking as
   approximate"; < 0.60 "unstable: increase repeats or panel size before trusting any
   single sentence below". The reliability section must appear before the first sentence
   effect in the output string.
3. ABLATION MAP: the document text sentence by sentence in document order, each sentence
   tinted by mean_z_delta (positive = red family = "scored better without it"; negative =
   blue/green family = helping), with full saturation only for significant effects; each
   sentence annotated with mean_z_delta, [ci_low, ci_high], q-value; significance marked
   `*` (q <= alpha) and `**` (q <= alpha/5) -- markers, not color alone. Below it a table
   ranked by mean_z_delta descending with inline-SVG CI error bars. Column header for the
   delta: "score change when removed (z)". A footnote states the FDR correction: "q-values
   are Benjamini-Hochberg adjusted across all N sentences; sentences are flagged only on
   corrected q <= alpha."
4. OBJECTIONS: clusters ranked by persona_share, each with label + "(model-proposed
   label)" adjacent, share as percent + n personas, exemplar quotes.
5. MANIFEST: grid, calls planned/made/cache hits, backend/model, seed, duration, run id,
   dropped sentences (with a warning styling if non-empty), schema version.

### Constraints

* Self-contained: no external requests of any kind -- no http(s):// or protocol-relative
  URLs in src/href, no @import, no CDN, no webfonts; CSS and SVG inline; system font stack.
* Light and dark: CSS custom properties on `:root` with a `@media (prefers-color-scheme:
  dark)` override block; body gets an explicit background token in both.
* All text HTML-escaped (documents are user input); jinja2 autoescape ON.
* Terminal renderer: plain ASCII (no ANSI color required; if used, gate on a `color: bool
  = False` parameter), CI shown as `[lo, hi]`, bar chart in `#` characters scaled to
  max |delta|.

### Tests (`tests/test_m7_report.py`)

1. `test_disclaimer_first_and_verbatim`: in both renderers, `VALIDITY_DISCLAIMER` appears
   verbatim, and its index precedes the reliability number's index, which precedes the
   first sentence text's index.
2. `test_no_external_assets`: rendered HTML contains no `http://`, `https://`, `//` inside
   src/href attributes, no `@import`, no `<script src`; and contains `prefers-color-scheme`.
3. `test_all_sentences_and_flags_rendered`: every sentence of the fixture result appears
   escaped; significant ones carry `*`; the q-value footnote and "score change when
   removed" header are present; ranked table is sorted by delta descending.
4. `test_objection_labels_marked_model_proposed`: every cluster label is adjacent to a
   "model-proposed" marker in both renderers.
5. `test_html_escaping`: a sentence containing `<script>alert(1)</script>` renders escaped
   (no raw `<script>` tag in output).
6. `test_terminal_width_and_manifest`: terminal output lines <= width; manifest section
   shows calls made, cache hits, run id; dropped sentences render a WARNING line when
   present.

---

## M8 cli -- `thousand_readers/cli.py`

The argparse tree already in `cli.py` is the NORMATIVE flag surface; replace the
`_not_built` dispatch with real handlers, keep `build_parser` and `main(argv) -> int`.

### Behavior

* `estimate DOC`: segment, build grid from flags, `estimate_cost`, print a human block
  (calls, prompt/completion tokens, wall clock as h:mm:ss, the assumptions string) or
  `--json` (CostEstimate.to_dict). Makes zero backend calls. Exit 0.
* `run DOC`: estimate first and PRINT it (also under --json: estimate goes to stderr as
  text, result json to stdout). If planned NEW calls (grid total + 1 - cache hits) >
  --max-calls and not --yes: print refusal naming both numbers and the flag, exit 2.
  Otherwise construct backend (simulated: GroundTruth from --ground-truth file, else
  synthetic_ground_truth; ollama: OllamaBackend with --model/--ollama-host), personas via
  sample_personas(--personas, --seed), run_panel with a progress line to stderr every 25
  reads, write result.json + report.html into the run dir (or --out), print the terminal
  report (which includes the disclaimer). Exit 0 on success, 1 on BackendError with a
  message naming the cache dir and that `resume` will continue.
* `resume DOC`: identical to run but requires the cache dir to exist (else exit 1 with a
  message); by construction only missing reads execute.
* `report RESULT_JSON`: load PanelResult.from_json_file, render terminal (stdout) and
  --html PATH if given; --json re-emits result JSON. Exit 0; 1 on missing/invalid file.
* `personas`: sample and print id + axis levels per line (or --json: list of
  Persona.to_dict); exit 0.
* All human output goes through one small formatting helper; no emoji; the disclaimer is
  printed by run and report always.

### Tests (`tests/test_m8_cli.py`) -- drive `main([...])` directly, capsys for output

1. `test_estimate_json_matches_formula`: on cover_letter with --personas 8: parsed JSON
   n_calls == 8*(6+18*2) + 1; text mode mentions wall clock and assumptions; exit 0.
2. `test_run_simulated_end_to_end_tiny`: cold_pitch with --personas 6 --baseline-repeats 3
   --ablated-repeats 1 --ground-truth fixture json --cache-dir tmp: exit 0; result.json
   loads as PanelResult; report.html exists and contains the disclaimer; stdout contains
   the disclaimer and the reliability line before any sentence line.
3. `test_budget_refusal_and_yes`: same run with --max-calls 10: exit 2, no cache dir
   created, refusal names 10 and the real count; adding --yes runs (exit 0).
4. `test_resume_zero_calls`: after a completed tiny run, `resume` exits 0 and reports 0 new
   calls (assert on the counting backend via monkeypatched constructor, or on stderr
   "0 new calls"); `resume` on a fresh cache dir exits 1.
5. `test_report_roundtrip_and_personas_json`: `report` on the tiny run's result.json exits
   0 and prints the reliability line; `personas --n 24 --json` parses, has 24 entries, and
   marginals are balanced within 1 (reuse axis_marginals).

---

## 10. Integration acceptance tests -- `tests/test_recovery.py` (the point of the product)

These prove the instrument measures. They run entirely on SimulatedBackend + HashingEmbedder.

```
RECOVERY (per fixture; parametrized over all three, seeds pinned):
  personas = sample_personas(32, panel_seed=101)
  grid     = GridConfig(n_personas=32, ablated_repeats=2, baseline_repeats=6, panel_seed=101)
  stats    = StatsConfig(bootstrap_n=1500, stats_seed=7)
  run_panel with SimulatedBackend(fixture ground truth)
  truth[i] = backend.expected_panel_z_delta(personas, i)
  Assert:
  R1. every planted sentence with effect <= -0.6: significant == True and mean_z_delta > 0.
  R2. the planted positive: mean_z_delta < 0 and significant == True.
  R3. false positives: among near-zero sentences (|effect| < 0.15), at most 1 is flagged
      significant.
  R4. calibration: CI contains truth[i] for >= 80% of sentences (binomial slack on one run
      of ~14-18 CIs at nominal 95%).
  R5. Pearson r(estimated mean_z_delta vector, truth vector) >= 0.90.
  R6. reliability.spearman_brown >= 0.70 (three planted large effects give real signal).

COVERAGE (the instrument's error bars are approximately honest):
  synthetic 8-sentence document (build via document_from_text; effects
  [0, 0, -0.8, 0, +0.5, 0, -0.6, 0] via a hand-built GroundTruth), 16 personas,
  baseline_repeats=5, ablated_repeats=2, bootstrap_n=600.
  For 40 replication seeds (panel_seed fixed, vary read repeats by re-deriving read seeds
  with replication r folded into stats_seed and persona seeds via panel_seed=1000+r):
  each replication yields 8 CIs; truth from expected_panel_z_delta for THAT panel.
  Assert: overall coverage across 320 CIs in [0.85, 0.995]; mean CI width < 1.2 z-units.
  Runtime budget: 45 s (vectorize the bootstrap; the simulator is numpy arithmetic).

DETERMINISM:
  two full runs of the cold_pitch recovery config in fresh cache dirs -> PanelResult
  to_dict equal after deleting manifest.started_at / duration_s / run cache paths.

NULL PANEL (the tool does not invent villains):
  cover_letter document with an all-zero GroundTruth (effects 0.0, tags None), 24 personas:
  zero sentences flagged significant in >= 3 of 4 seeds, and reliability.spearman_brown
  <= 0.45 in at least 3 of 4 seeds (no signal -> the report SAYS unstable; that is the
  honest outcome).
```

## 11. Fixtures

See `tests/fixtures/README.md`. The effects JSON files are the normative segmentation (M2
test 1) and the simulator truth (M3, section 10). Planted design per document: 3 strong
negatives with distinct canonical tags, exactly 1 positive, everything else |effect| < 0.15
including one deliberate -0.10 decoy that must NOT be flagged.

## 12. Performance budgets

* SimulatedBackend.read: < 1 ms typical (numpy scalars, no allocation-heavy work).
* estimate_effects with B=2000, P=32, S=25: < 0.5 s (one (B, P) integer draw + one take +
  mean; never a Python loop over B).
* expected_panel_z_delta cached; a full recovery run in tests: < 20 s per fixture.
* Full pytest suite: < 120 s. If a module busts its budget, fix the vectorization, do not
  weaken the test.

## 13. Decisions already made (do not relitigate in module code)

* Baseline gets 6 repeats vs 2 for ablations: the z-denominator comes from the baseline;
  precision belongs at the reference. Default grid honest size: 32 * (6 + 25*2) = 1792
  reads + 1 labeling call, ~37 min at 2.5 s/call, concurrency 2 -- and the estimator says so
  before any call.
* Persona is the resampling unit everywhere (bootstrap rows, t-test units, split halves).
* The single cluster-labeling call is the ONLY free-text model interpretation in the
  product, and it is marked model-proposed wherever it surfaces.
* The simulator negates ground-truth effects internally; pipeline output stays in
  "z-delta when removed" sign everywhere. No other sign flips anywhere.
