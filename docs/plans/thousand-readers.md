# Thousand Readers — continuation plan

**Written 2026-08-22 ~03:00 UTC, against commit `76905a6` plus uncommitted working-tree changes
to `thousand_readers/panel/runner.py` and `tests/test_m4_panel.py`.**

Everything below was read from the actual source or produced by running the actual code on this
machine. Numbers are measured unless the text says otherwise. Where I could not verify something
(no Ollama on this box, no real-human data anywhere), I say so in the same sentence.

Product root: `/home/user/ai-text-classification-rnn/products/thousand-readers/`
All paths below are relative to that root unless they start with `/`.

---

## 0. The sixty-second orientation

Thousand Readers answers one question — *which sentence in this document is costing you?* — by
**intervention, not introspection**. It never asks a model "which sentence lost you?" (the least
reliable thing a language model does). Instead it:

1. Segments the document into sentences with exact character spans.
2. Builds one *variant* per sentence, with exactly that sentence deleted, by **code** (never by a
   model).
3. Samples a stratified panel of reader personas across five explicit axes.
4. Has every persona score every variant on a fixed 4-item rubric, several times.
5. z-scores each persona's reads against **that persona's own** unablated baseline.
6. Reports, per sentence, the mean z-shift caused by deleting it, with a **bootstrap CI that
   resamples personas**, a **Benjamini–Hochberg corrected q-value**, and a **split-half
   reliability** figure at the top of the report telling you whether the instrument was stable
   enough to read at all.

The sign convention is the single most important thing to remember:

> `SentenceEffect.mean_z_delta > 0` means the panel scored the document **better without** the
> sentence → **the sentence is costing you**.
> Ground-truth files use the **opposite** (authoring) sign: `effect > 0` means the sentence
> **helps while present**. The simulator negates internally. There is no other sign flip anywhere
> in the codebase. Do not add one.

**The one thing this product may never claim:** that it predicts what real humans will do. See
§9.

---

## 1. State of the world (verified)

### 1.1 Test suite — real numbers

```
$ cd /home/user/ai-text-classification-rnn/products/thousand-readers
$ python -m pytest -q
165 passed in 5.67s
```

That is with the **uncommitted** working-tree changes applied. As committed at `76905a6` the
suite is **163 passed, 2 failed** — see §4 for exactly what those two failures were and how they
were fixed, because you may find yourself re-deriving that fix if the working tree was lost.

Per-file collection counts (from `pytest --collect-only -q`):

| File | Tests | Covers |
|---|---:|---|
| `tests/test_skeleton.py` | 25 | types.py contract, seeds, fixture drift guards, CLI surface |
| `tests/test_m1_personas.py` | 10 | stratified sampling, marginals, prompt rendering, seeds |
| `tests/test_m2_document.py` | 26 | segmentation vs fixtures, spans, variants, seams |
| `tests/test_m3_backends.py` | 25 | simulator model, objections, Ollama payload, embedder |
| `tests/test_m4_panel.py` | 6 | plan order/seeds, truncation, cost arithmetic, cache, resume |
| `tests/test_m5_stats.py` | 20 | baselines, bootstrap, BH, reliability, Wilson, recovery |
| `tests/test_m6_objections.py` | 6 | kmeans, silhouette, cluster→tag alignment, single label call |
| `tests/test_m7_report.py` | 35 | disclaimer order, self-containment, escaping, bands, manifest |
| `tests/test_m8_cli.py` | (in file, 323 lines) | estimate/run/resume/report/personas/demo |
| **Total collected** | **165** | |

Slowest tests (`--durations`): `test_pvalues_uniform_under_null` 0.63 s,
`test_bootstrap_ci_coverage` 0.60 s, `test_bootstrap_matches_normal_theory_and_scipy` 0.47 s.
Nothing is near the SPEC's 120 s budget; the whole suite is under 6 s.

### 1.2 Module status — honest

| Module | Files | Status | Notes |
|---|---|---|---|
| types | `types.py` (1109 ln) | **Complete, normative** | Do not change a type or a NORMATIVE signature without reading §11. |
| M1 personas | `personas/{axes,sampling,render}.py` | **Complete** | 324-cell axis product, stratified to within-1 marginals. |
| M2 document | `document/{segmenter,variants}.py` | **Complete** | Hand-written segmenter; fixtures pin it exactly. |
| M3 backends | `backends/{base,simulated,ollama,embeddings}.py` | **Complete**; Ollama path **never executed against a real server in this repo** | Ollama tested only through an injected fake transport. See §8.5. |
| M4 panel | `panel/{grid,cost,cache,runner}.py` | **Complete with two real defects** | See §5.1 (negative `n_calls_made`) and §5.2 (estimator constant drift). |
| M5 stats | `stats/{baselines,effects,fdr,reliability,proportions}.py` | **Complete and well tested** | The credibility core. §6. |
| M6 objections | `objections/{cluster,pipeline}.py` | **Complete**; ranking metric saturates | See §5.6. |
| M7 report | `report/{common,html,terminal}.py`, `templates/report.html.j2` | **Complete** | Self-contained HTML verified: 40 613 bytes, 0 external refs, 2 `prefers-color-scheme` blocks. |
| facade | `pipeline.py` (116 ln) | **Landed 03:06 UTC 2026-08-22** | One-call `run_panel(document, backend, *, grid, stats, cache_root, personas, embedder, ...)`. Samples personas for you; deliberately does **not** default the backend. Inherits §5.1 (its `progress` defaults to `None`). |
| M8 cli | `cli.py` (557 ln) | **Complete**, plus an unspecified `demo` command | No stats flags; crashes late on short documents (§5.5). |
| §10 acceptance | `tests/test_recovery.py` | **DOES NOT EXIST** | The biggest single gap. §7.4 and §10 item 3. |
| CI | `.github/workflows/*.yml` | **Thousand Readers is NOT in the CI matrix** | Only `mailroom` is. §10 item 8. |
| README | `README.md` | **Stale and in one place wrong** | Says "M1–M8 are specified but not yet implemented". Also overstates the naive grid ~2.7×. §5.7, §10 item 6. |

### 1.2b A note on when this was written

This repository was being actively worked in a parallel session while this plan was being
written. Between my first and last test runs (02:48 → 03:06 UTC on 2026-08-22) the suite went
from 118 collected / 2 failed, to 153, to 165 passed, and `tests/test_m7_report.py`,
`tests/test_m8_cli.py`, a real `cli.py`, and `thousand_readers/pipeline.py` all appeared. **The
final verified state is 165 passed in 5.67 s.** If you find files this document does not
mention, they landed after 03:06 UTC — check `git log` for `products/thousand-readers/` after
commit `76905a6`. Everything I assert about a defect (§5) was re-verified against the newest
code I saw, and the two most important ones (§5.1, §5.2) were still present at 03:06.

Two items from that session's own task list were still open when I finished:
`tests/test_recovery.py` (§10 item 3) and the README/DEMO rewrite (§10 items 6–7). If they have
landed, check them against §7.4's measured numbers rather than assuming they are right.

### 1.3 Things a fresh reader will assume and be wrong about

- **`README.md` says the modules are not implemented.** They are. The README was written at the
  architecture commit and never updated. Trust the code and this document.
- **`SPEC.md` is a build contract, not a description of the built thing.** It is ~95 % accurate
  but has at least four places where the code deliberately and correctly deviates (§11.2), and at
  least one place where it contradicts itself (§4.2).
- **The suite passing does not mean the product works end to end against a real model.** No test,
  and no run on this machine, has ever touched an actual Ollama server. Everything is the
  simulator.

---

## 2. Cold start: the exact commands

```bash
cd /home/user/ai-text-classification-rnn/products/thousand-readers

# Python 3.11 required (3.11.15 is what this was built and verified on).
python -m pip install -e ".[dev]"      # NOTE: the extra is named `dev`, not `test`.

python -m pytest -q                    # expect: 165 passed in ~6s

# See the whole product work in 1.4 seconds, no model required:
python -m thousand_readers.cli demo --fixture cold_pitch --personas 24

# Cost arithmetic only, zero model calls:
python -m thousand_readers.cli estimate tests/fixtures/cover_letter.txt

# A real simulated run over your own document:
python -m thousand_readers.cli run mydoc.txt --personas 24 --cache-dir data/runs
python -m thousand_readers.cli report data/runs/<run_id>/result.json --html out.html
```

The console-script entry point is `thousand-readers` (`pyproject.toml` `[project.scripts]`), and
it works when installed. `python -m thousand_readers.cli` is equivalent and needs no PATH.

**Packaging trap:** the install on this machine is *editable*. `cli._cmd_demo` locates fixtures
via `Path(__file__).resolve().parent.parent / "tests" / "fixtures"` (`cli.py:437-441`). Under a
real (non-editable) wheel install that resolves to `site-packages/tests/fixtures`, which does not
exist, and `demo` will exit 1 with "this build is missing tests/fixtures". `pyproject.toml`
packages only `thousand_readers*` plus `**/*.j2`. Either move the three fixture `.txt` +
`.effects.json` pairs into `thousand_readers/demo_data/` and add them to `package-data`, or
document `demo` as source-checkout-only. Do not leave the current docstring, which claims it
"works from any cwd once installed."

---

## 3. The measurement, end to end, in real function names

Read this once and the rest of the codebase is navigable.

```
load_document(path)                     document/segmenter.py:179
  → segment(text)                       document/segmenter.py:99      exact spans, no normalization
  → Document(...)                       types.py                      re-validates every span

sample_personas(n, panel_seed)          personas/sampling.py:98       stratified, within-1 marginals
  → persona_id / persona_seed / render_system_prompt   personas/render.py:63/78/33

build_read_plan(doc, personas, grid)    panel/grid.py:65
  → all_variants(doc, max_sentences)    document/variants.py:87       baseline first, then ascending
  → PlanEntry(key, persona, variant, seed=read_seed(persona.seed, variant_id, repeat))

run_panel(...)                          panel/runner.py:96            THE integration point
  → _guard_variants → removed_text      document/variants.py:107      re-derives the deletion
  → ReadCache.load / .append            panel/cache.py:93/138         append-only jsonl, resumable
  → backend.read(...)                   backends/simulated.py:549  or backends/ollama.py:267
  → compute_baselines                   stats/baselines.py:34
  → persona_sentence_matrix             stats/effects.py:63           the (P × S) z-matrix
  → estimate_effects                    stats/effects.py:241          delta + CI + p + q + flag
  → split_half_reliability              stats/reliability.py:39
  → cluster_objections                  objections/pipeline.py:84     the ONE label call
  → PanelResult + result.json + manifest.json

render_terminal / render_html           report/terminal.py:353, report/html.py:295
```

`estimate_cost` (`panel/cost.py:44`) is off to the side: it makes zero calls and is run *before*
anything by both `estimate` and `run`.

---

## 4. The two failures that existed at `76905a6`, and the fix

You will see these again if the working tree was lost, or if someone reverts the runner.

### 4.1 What failed

```
FAILED tests/test_m4_panel.py::test_truncation_is_loud
FAILED tests/test_m4_panel.py::test_resume_makes_only_missing_calls
ValueError: split-half reliability needs at least 4 personas to form two halves of at
least 2, got 3.   (thousand_readers/stats/reliability.py:74)
```

Both M4 tests drive `run_panel` with **3 personas** over a **2-sentence** document. M5's
`split_half_reliability` (`stats/reliability.py:70-84`) requires `P >= 4` **and** `S >= 3` and
raises otherwise. `run_panel` called it unconditionally at what was then line 203.

### 4.2 Why this is a genuine SPEC contradiction, not just a sloppy test

`SPEC.md` M4 test 5 explicitly prescribes "*run a tiny grid (3 personas, 2-sentence doc …)*".
`SPEC.md` M5 explicitly prescribes "*Requires P >= 4 and S >= 3, else ValueError*". Those two
cannot both hold once M4's runner calls M5. This is a spec bug, and the resolution below is a
judgment call — record whichever one you keep, because a future reader will otherwise "fix" it
back.

### 4.3 The fix that is in the working tree (and why it is the right one)

`thousand_readers/panel/runner.py` now does two things:

1. **Rejects a persona/grid mismatch loudly** (new, at the top of `run_panel`):

   ```python
   if len(personas) != grid.n_personas:
       raise ValueError(
           f"run_panel got {len(personas)} personas but grid.n_personas={grid.n_personas}; "
           "the grid describes the run (and names its cache), so the two must match exactly."
       )
   ```

   This closes a real latent hole: `run_id_for` hashes the **grid**, while the reads executed
   come from the **personas list**. Before this guard, `GridConfig()` (default `n_personas=32`)
   plus a 4-persona list produced a cache directory whose id claimed 32 personas, and
   `grid.total_reads()` — which the cost estimator and the CLI's budget refusal both use —
   reported 8× the reads that would actually happen.

2. **Degrades reliability instead of dying** when the matrix is too small:

   ```python
   if n_matrix_personas >= 4 and n_matrix_sentences >= 3:
       reliability = split_half_reliability(matrix, stats)
   else:
       logger.warning(...)
       reliability = Reliability(split_half_r=0.0, spearman_brown=0.0, n_splits=1,
                                 method="Not estimated: ... Reported as 0.0 -- the unstable "
                                        "band -- because a panel this small cannot demonstrate "
                                        "its own stability.")
   ```

   0.0 lands in the report's `< 0.60` band, whose verdict string is *"unstable: increase repeats
   or panel size before trusting any single sentence below"* (`report/common.py:110-121`). That
   is the honest message, and the `method` string says the number was not estimated rather than
   pretending it was.

   **This is a trap that looks wrong.** Reporting a hard-coded 0.0 for a statistic looks like
   fabrication. It is the opposite: `Reliability.__post_init__` has no "unknown" state and
   `PanelResult` requires a `Reliability`, so the choices were (a) crash a legal small run, (b)
   make the field optional and break the normative type contract, or (c) report the value that
   routes the reader to "do not trust this". (c) is chosen. If you ever make it (b), the
   `method` string is the thing to preserve.

### 4.4 The alternative fix, if you prefer the tests to change instead

I verified this path works too, before the runner change landed: raise the two M4 tests to
**4 personas** and **≥3 measured sentences** (a 4-sentence doc with `max_sentences=3` for the
truncation test, a 3-sentence doc for the resume test), and set `n_personas` on the `GridConfig`
to match. With that, all 6 M4 tests pass. Note the resume test has a **second** latent bug that
the reliability crash was masking: `assert total_reads == 3 * (2 + 2 * 1)` compares 12 against
`GridConfig(...).total_reads(2)` = `32 * (2 + 2*1)` = **128**, because the grid's default
`n_personas=32` was never overridden. The persona/grid guard in §4.3 now makes that class of
mistake impossible.

---

## 5. Defects and drifts found by inspection and experiment — none of these are caught by the suite

Ranked by how much damage they do.

### 5.1 HIGH — `RunManifest.n_calls_made` goes **negative** on any resume with `progress=None`

`panel/runner.py:129-132` increments the `done` counter for cache hits **only when a progress
callback was supplied**:

```python
done = 0
if progress is not None:               # <-- the guard is on the wrong thing
    for _ in range(n_cache_hits):
        done += 1
        progress(done, total, n_cache_hits)
...
n_calls_made_reads = done - n_cache_hits          # line 167
```

Reproduced on this machine, current working tree:

```
cold  : made 103 hits 0 planned 103
resume: made -101 hits 102        <-- should be 1 (the labeling call)
```

**Fix (one line):**

```python
done = n_cache_hits
if progress is not None:
    for i in range(1, n_cache_hits + 1):
        progress(i, total, n_cache_hits)
```

**Why the suite misses it:** `test_resume_makes_only_missing_calls` asserts on a counting
backend's `read_calls`, and its `_stable()` helper *pops* `n_calls_made` and `n_cache_hits` out
of the manifest before comparing results. The CLI always passes a progress callback
(`cli.py:329`), so the bug is invisible from the command line and only bites library callers and
`manifest.json` on disk. **The new `pipeline.run_panel` facade defaults `progress=None`, so
every library caller who uses the documented entry point hits this.**

**Test to add** (`tests/test_m4_panel.py`):

```python
def test_manifest_call_counts_are_correct_without_a_progress_callback(tmp_path):
    ...  # run twice into the same cache_root with progress=None
    assert second.manifest.n_cache_hits == total_reads
    assert second.manifest.n_calls_made == 1          # only the labeling call
    assert second.manifest.n_calls_planned == total_reads + 1
```

### 5.2 HIGH — the cost estimator understates prompt tokens by ~1.8× on its rubric constant

`panel/cost.py:29` declares `RUBRIC_BLOCK_CHARS: int = 620`. The real block, produced by
`backends/ollama.py:77 build_rubric_instructions(DEFAULT_RUBRIC)`, is **1130 characters**
(measured). That is 155 estimated tokens against 283 real — **128 tokens per read** missing.
On the shipped 1 792-read grid that is ~229 000 prompt tokens unaccounted for.

Same class of drift, one level down: `estimate_cost`'s default `persona_prompt_chars=700`
against a real mean of **1271.6 chars** over 32 personas at seed 1234 (min 1180, max 1356). The
CLI does not suffer this one — `cli.py:200 _avg_persona_prompt_chars` measures the real personas
and passes the true value — but any library caller using the default is 1.8× light on that
component too.

**Fix:** either compute the constant, or pin it with a drift test. M4 is allowed to import M3
(`SPEC.md` §0.8 build order), so the computed form is legal:

```python
# panel/cost.py
from thousand_readers.backends.ollama import build_rubric_instructions
from thousand_readers.types import DEFAULT_RUBRIC
RUBRIC_BLOCK_CHARS: int = len(build_rubric_instructions(DEFAULT_RUBRIC))
```

If you would rather keep `cost.py` dependency-free (defensible — it is otherwise pure
arithmetic), keep the literal and add to `tests/test_m4_panel.py`:

```python
def test_rubric_block_constant_has_not_drifted():
    from thousand_readers.backends.ollama import build_rubric_instructions
    from thousand_readers.panel.cost import RUBRIC_BLOCK_CHARS
    from thousand_readers.types import DEFAULT_RUBRIC
    actual = len(build_rubric_instructions(DEFAULT_RUBRIC))
    assert abs(RUBRIC_BLOCK_CHARS - actual) <= 20, (
        f"cost.py says {RUBRIC_BLOCK_CHARS} chars, the real rubric block is {actual}"
    )
```

Note this affects only the **token** line of the estimate. Wall clock is
`ceil(n_calls / concurrency) * latency_s_per_call` and does not read tokens at all (§8.2).

### 5.3 MEDIUM — `estimate` and `run` do not honour the same persona-prompt path

`_cmd_estimate` and `_run_or_resume` both call `_avg_persona_prompt_chars(personas)`, so they
agree with each other. But `estimate_cost`'s signature default (`700`) is what the *docstring in
`SPEC.md` M4* pins as normative. If you change one, change `SPEC.md` too, and say why in the
code. Right now the code and the SPEC disagree silently.

### 5.4 MEDIUM — the CLI has no statistics flags at all

`_run_or_resume` hard-codes `StatsConfig()` (`cli.py:341`). There is no way from the command line
to set `--alpha`, `--bootstrap-n`, `--stats-seed`, `--reliability-splits`, `--sd-floor`, or
`--sd-shrink-k`. `StatsConfig` is not part of `run_id_for` either, so two runs with different
alpha share a cache directory and overwrite each other's `result.json` — which is arguably
correct (the reads are identical; only the analysis differs) but is undocumented and will
surprise someone. Decide and write it down. If you add the flags, add `stats` to the manifest
comparison in any determinism test.

### 5.5 MEDIUM — a short document burns the entire call budget and *then* fails

Reproduced:

```
$ printf 'Alpha beta gamma. Delta epsilon zeta.\n' > two.txt
$ python -m thousand_readers.cli run two.txt --personas 6 --baseline-repeats 3 --ablated-repeats 1
progress: 30/30 reads done (0 were cache hits)
thousand-readers run: unexpected error: split-half reliability correlates two per-sentence
vectors, so it needs at least 3 measured sentences, got 2. ...
EXIT=1
```

Thirty model calls spent before the failure. Against a real 4B model that is ~75 seconds thrown
away; against a longer near-miss document it is minutes. Also note the wording: `main()`
(`cli.py:551`) wraps every `ValueError` as `"unexpected error:"`, which is exactly wrong for a
`ValueError` that is a deliberate, well-worded guard.

**Fix:** add a pre-flight check in `_run_or_resume`, *before* the budget check and before any
call:

```python
n_measured = min(document.n_sentences, grid.max_sentences)
if n_measured < 3:
    sys.stderr.write(
        f"thousand-readers {command}: {document.id!r} has {n_measured} measurable "
        "sentence(s). Thousand Readers needs at least 3 to produce a sentence ranking and "
        "a reliability figure; with fewer there is nothing for a second half of the panel "
        "to agree or disagree about. No calls were made.\n")
    return 1
```

Note the working-tree runner change (§4.3) means the run no longer *crashes* — it now returns a
result with reliability 0.0. That is worse in one way, not better: the user pays for a run whose
headline statistic is a placeholder. The pre-flight check is still the right move. Consider the
same treatment for `len(personas) < 4`.

### 5.6 MEDIUM — `persona_share`, the objection ranking metric, saturates at 1.0

`persona_share` is *distinct personas with a read in this cluster ÷ distinct personas with any
objection* (`objections/pipeline.py:153`). On the shipped grid every persona reads every
variant several times, so every persona voices every planted complaint at least once. Measured
across all three fixtures at 32 personas:

| Fixture | Cluster shares | Member read counts |
|---|---|---|
| cover_letter | 1.0, 1.0, 1.0 | 621, 429, 294 |
| grant_abstract | 1.0, 1.0, 1.0 | 599, 297, 192 |
| cold_pitch | 1.0, 1.0, 1.0 | 457, 316, 315 |

The ranking is therefore decided entirely by the **tiebreak** (`raw.sort(key=lambda t: (-t[0],
-t[1], t[2]))` — member count, then cluster id), not by the metric the report displays. The
report shows "100% of objecting personas (24 of 24), 95% CI [86.2%, 100.0%]" three times in a
row, which reads as three equally-weighted complaints when the underlying read counts differ
2×.

**This is a design decision to make, not a bug to patch blindly.** The rationale for
`persona_share` over raw read count is sound and documented (`objections/pipeline.py:5-15`): raw
counts let one repeatedly-triggered persona dominate. But at the shipped grid the metric has no
resolution. Options, in the order I would try them:

1. Report **both**: `persona_share` (the honest denominator) *and* the share of that persona's
   reads that landed in the cluster — a per-persona intensity averaged across personas. That
   preserves the anti-domination property while restoring resolution.
2. Compute `persona_share` over **baseline reads only** (one condition per persona × 6 repeats),
   which is where "what did the panel object to about the document as written?" actually lives.
   Ablated reads are, by construction, complaints about a document the user did not write.
3. Leave it and change the report copy so the tie is visible rather than implied.

Whatever you choose, note it here and in `objections/pipeline.py`, because the current
docstring's justification is correct in principle and misleading about what the number does in
practice.

### 5.7 LOW — `README.md` overstates the naive grid by ~2.7×

> "The naive grid (400 personas x 30 sentences x 3 repeats) is ~100,000 reads"

400 × 30 × 3 = 36 000. Including 6 baseline repeats: 400 × (30×3 + 6) = 38 400. The largest
grid this code can actually construct is bounded at 324 personas (`sample_personas` raises
outside `2 <= n <= 324`), and `GridConfig(n_personas=324, ablated_repeats=3, max_sentences=30)`
gives `total_reads(30) = 31 104` (measured). Fix the number to ~36 000 or drop the claim. On a
product whose entire argument is *"we tell you the real number before you spend it"*, an inflated
headline number in the README is a self-inflicted wound.

### 5.8 LOW — `GridConfig.n_personas` is unbounded above; `sample_personas` caps at 324

`GridConfig(n_personas=400)` constructs fine and `estimate_cost` will happily quote you a price
for it. `sample_personas(400, ...)` raises `ValueError: n must be in [2, 324]`. The CLI will
therefore estimate, print, and *then* fail. Add the bound to `GridConfig.__post_init__` or to
CLI argument validation. (324 = 4×3×3×3×3, the size of the axis product; sampling more personas
than there are distinct cells is not meaningful under the no-duplicates rule.)

### 5.9 LOW — `resume` on a complete cache still makes one model call

`cluster_objections` runs on every invocation and the labeling call has no `ReadKey`, so it is
never cached. `cli.py:307-309` documents this correctly and reports "*N new reads … plus 1
objection-labeling call*". But `SPEC.md` M8 test 4 asks for `resume` to report "**0 new calls**",
which is not achievable. The CLI's wording is right and the SPEC is wrong; fix the SPEC, or cache
the labels keyed by `(cluster exemplar tuple, seed)`.

---

## 6. The statistics, explained for someone who has forgotten all of it

This is the part of the product that is the product. If you refactor it away you have a
plausible-sounding text generator, which is what every competitor already is.

### 6.1 What is being estimated

Let `p` index personas (rows) and `s` index sentences (columns).

- Persona `p` reads the untouched document `baseline_repeats` times (default 6). Those give
  `mean_p` and `sd_p`.
- Persona `p` reads each ablated variant `ablated_repeats` times (default 2). Each such read's
  composite score `x` becomes `z = (x - mean_p) / sd_used_p`.
- `M[p, s]` = the mean of persona `p`'s z-scores on variant `ablate_s`.
- The reported effect for sentence `s` is `M[:, s].mean()` — the **panel mean of per-persona
  mean z-shifts**.

The baseline z is 0 by construction, so the ablated mean *is* the delta. Nothing is subtracted
twice. (`stats/effects.py:63` `persona_sentence_matrix`, `stats/effects.py:241`
`estimate_effects`.)

**Why z-score against the persona's own baseline at all?** Because personas differ enormously in
where they sit on the 1–7 scale. In the simulator, a `skeptical`+`senior` persona has bias −0.80
and a `trusting`+`junior` one +0.60 — 1.4 raw points apart out of a 6-point range. Averaging raw
scores across a panel measures the panel's composition, not the document. Centring each persona
on itself removes their constitutional level; dividing by their own spread puts a "rushed"
reader (noise sd 0.85) and an "unhurried" one (0.35) on a common scale.
`tests/test_m5_stats.py:131 test_z_scoring_removes_constitutional_bias` is the assertion:
two hand-built personas with identical effects but means 3.0 vs 5.0 produce rows of `M` that
agree within 0.05.

### 6.2 The shrunk sd — implemented at `stats/baselines.py:34`

```
w       = (n_p - 1) / (n_p - 1 + cfg.sd_shrink_k)        # k = 4.0 default
pooled  = sqrt(mean over personas of sd_raw^2)           # panel pooled sd (RMS of per-persona sds)
sd_used = max(cfg.sd_floor, sqrt(w * sd_raw^2 + (1 - w) * pooled^2))    # floor = 0.25
```

**Why.** With `n_p = 6` baseline reads, the relative standard error of a sd estimate is roughly
`1/sqrt(2(n-1))` ≈ **32 %**. In a panel of 32, one persona will land near half its true sd by
luck alone. Dividing that persona's z-scores by its own too-small sd roughly doubles every delta
it contributes, and because the panel mean is an *unweighted* average over personas, one lucky
persona then dominates every sentence in the report. Shrinking toward the pooled sd (James–Stein
flavour: weight the noisy individual estimate by how much data stands behind it) bounds that.
The 0.25 floor bounds the pathological `sd_raw = 0` case where z would be ±∞.

**Why partial and not full pooling.** The `time_pressure` axis is *supposed* to produce genuinely
different reader noise levels (0.85 / 0.55 / 0.35 in the simulator, a factor of 2.4). Pooling
those away would misstate the scale of every rushed persona's reaction. At `n_p = 6, k = 4`,
`w = 5/9` — a persona keeps most of its own estimate.

Verified by `tests/test_m5_stats.py:167 test_sd_shrinkage_and_floor` (asserts the exact `w`
values: `w = 1/5` at `n_p = 2`, `w = 5/9` at `n_p = 6`) and
`:210 test_sd_floor_binds_for_a_uniformly_tight_panel`.

### 6.3 Why the bootstrap resamples **personas**, not reads

Implemented at `stats/effects.py:155 bootstrap_persona_ci`. The whole routine is:

```python
rng = np.random.default_rng(stable_seed("bootstrap", cfg.stats_seed))
idx = rng.integers(0, n_personas, size=(block, n_personas))   # resample ROW INDICES
boot_means[start:stop] = matrix[idx].mean(axis=1)             # whole rows travel together
lo, hi = np.percentile(boot_means, [2.5, 97.5], axis=0)
```

**The reason, stated plainly.** A persona contributes several reads of the same sentence. Those
reads are not independent observations of "the panel" — they are repeated measurements of *one
reader*, and they share that reader's bias, sensitivity and noise level. Resampling individual
reads would treat `P × R` correlated observations as `P × R` independent ones. The variance you
compute then is the *within-reader* variance, not the *between-reader* variance, and the interval
shrinks by roughly `sqrt(R)` — more when the between-persona spread dominates, which it does
here.

The result would be intervals that look impressively tight and are wrong in the anti-conservative
direction: they would say "this sentence definitely costs you 0.9 z" when a different panel of
readers drawn the same way would have said 0.3. That is precisely the failure mode that makes
this whole product category untrustworthy, so the product refuses it.

Resampling whole persona rows asks the right question: **"if I drew a new panel of readers from
the same axis distribution, how much would this number move?"** That is the inference the report
makes, so that is the interval it must show.

**Verified, with a number.** `tests/test_m5_stats.py:266
test_cluster_bootstrap_wider_than_read_bootstrap` builds a matrix with a persona random effect
of sd 0.5 and read noise 0.1, computes both intervals, and asserts the persona interval is at
least **1.5×** wider on every sentence, with a mean ratio > **1.7**. That test exists to make the
choice falsifiable, not decorative. Do not delete it to speed up the suite.

**The honest caveat about coverage.** The percentile bootstrap is not exact at small `n`. It
resamples the plug-in distribution, so it inherits neither the `n/(n-1)` variance correction nor
the heavier t-tails. Measured on this machine:

| Panel size | Nominal | Measured coverage | Source |
|---:|---:|---:|---|
| 16 personas | 95 % | **90.0 %** (288/320, Wilson 95 % CI 0.862–0.928) | SPEC §10 COVERAGE harness, run by hand (§7.4) |
| 32 personas | 95 % | ~93 % | `test_m5_stats.py:482 test_bootstrap_ci_coverage` |
| 128 personas | 95 % | 93–97 % | same test, second half |

`test_bootstrap_ci_coverage`'s docstring states this shortfall explicitly rather than tuning
around it, and the second half of that test (the large panel converging to nominal) is what
identifies it as a small-sample property rather than a bias in the persona resampling. **If you
change anything about the CI, re-run that test and update these numbers here.**

The p-value uses the same unit for the same reason: `scipy.stats.ttest_1samp(M[:, s], 0.0)` over
per-persona means, `df = P - 1` (`stats/effects.py:203 _column_p_values`). Zero-variance columns
are handled explicitly (p = 1.0 when the constant is 0, p = 0.0 otherwise) rather than left as
NaN — see `test_m5_stats.py:688`.

### 6.4 Why FDR correction is mandatory here, not optional rigour

Implemented at `stats/fdr.py:25 benjamini_hochberg`, applied at `stats/effects.py:298`.

A 25-sentence document is **25 simultaneous hypothesis tests**. At α = 0.05 with no correction,
a document with *nothing wrong with it* produces at least one "significant" sentence in
`1 − 0.95²⁵ ≈ 72 %` of runs. The tool would then confidently point at a sentence chosen by noise,
and the user would rewrite a perfectly good line. That is not a rounding error in the product's
value proposition — it *is* the product's value proposition, inverted.

So: `SentenceEffect.significant` is set from the corrected q-value **and nothing else**, and
`types.py` deliberately provides **no field** for "significant before correction" so that no
caller can be tempted (`types.py:619-660`; the module docstring at `types.py:52` says so explicitly: *"There is no field for 'significant before correction' on purpose"*).

The rule (classic step-up, Benjamini & Hochberg 1995): sort the m p-values ascending, scale each
by `m / rank`, take a running minimum from the largest rank downward to enforce monotonicity,
clamp to [0, 1], return in the original order. Twelve lines, hand-rolled so the rule is auditable
in one place.

**Why BH and not Bonferroni/Holm.** The quantity a writer cares about is "of the sentences you
flagged, what fraction are noise?" — that is the false *discovery* rate. Familywise methods
control something stricter (the probability of *any* false positive), and on 25 correlated tests
they are so conservative that real effects get missed. BH is valid under independence and under
positive regression dependence (Benjamini & Yekutieli 2001); the ablation tests share a panel and
are positively dependent, which is the case BH is valid for. That justification is in
`stats/fdr.py:1-15` — do not delete it, it is the answer to the obvious reviewer question.

**Verified three ways:**
- `test_m5_stats.py:315 test_bh_matches_scipy_and_published_example` — 200 random p-vectors vs
  `scipy.stats.false_discovery_control(method="bh")` to < 1e-12, plus the 15 p-values of the
  Needleman study from Table 1 of the 1995 paper.
- `test_m5_stats.py:358 test_pvalues_uniform_under_null` — 400 null replications; the
  uncorrected `p < 0.05` rate must land in [0.03, 0.075], a KS test against uniform must not
  reject at 0.01, and BH must let through **< 0.15 false discoveries per replication**.
- `test_m5_stats.py:387 test_significance_requires_correction` — a matrix with one modest real
  effect among 25 tests; a sentence with uncorrected p below α is *not* flagged on its own.

**End-to-end null check, run by hand on this machine** (see §7.4 — the automated version does not
exist yet). Cover letter with an all-zero ground truth, 24 personas, four seeds:

| seed | sentences flagged | Spearman-Brown | clusters |
|---:|---:|---:|---|
| 101 | 0 | −0.094 | 1, "misc objections", *single cluster: clustering criterion found no separation* |
| 202 | 0 | +0.304 | 1, same |
| 303 | 0 | +0.032 | 1, same |
| 404 | 0 | −0.881 | 1, same |

Zero false positives in 4/4 seeds and reliability in the "unstable" band in 4/4. The tool does
not invent villains.

### 6.5 What split-half reliability means **in this design**

Implemented at `stats/reliability.py:39 split_half_reliability`.

The question it answers is **not** "is this measurement accurate?" It is: *if I had run this with
a different half of the panel, would I have got the same sentence ranking?* Concretely, for each
of `cfg.reliability_splits` (default 20) deterministic random splits:

1. Permute the personas, cut into halves of `P//2` and the rest.
2. Each half produces a **per-sentence mean z-delta vector** of length S.
3. Pearson-correlate the two vectors → one `r` per split.
4. Average the `r`s in **Fisher z space** (`arctanh`, clamped to ±0.999), back-transform.
5. Apply **Spearman-Brown once**: `r_sb = 2 r̄ / (1 + r̄)`, clamped to [−1, 1].

**Why the persona is the splitting unit.** Same reason as the bootstrap. The report's claim is
about a *panel of readers*, so the halves must be halves of the panel.

**Why 20 splits and not 1.** A single split is itself a coin flip. With 32 personas a lone
split's r moves by ~0.2 depending on which half two high-sensitivity readers land in, and
reporting one such draw as "the" reliability would be the same self-deception the rest of the
module exists to refuse.

**Why Fisher z averaging.** r is bounded and its sampling distribution is skewed near ±1, so a
plain mean of correlations is biased toward zero.

**Why Spearman-Brown once, at the end.** Each split estimates the reliability of a **half-sized**
panel. Spearman-Brown projects that up to the panel the user actually paid for. Applying it per
split and *then* averaging would compound the correction with the skew — which is why the code
does it last, and says so.

**How to read the number.** Bands are fixed in `report/common.py:85 reliability_band` and are
deliberately not tunable ("a report that could move its own goalposts is not a reliability
statement"):

| Spearman-Brown | Verdict shown to the user |
|---|---|
| ≥ 0.80 | "stable instrument" — two halves ranked the sentences the same way |
| 0.60 – 0.79 | "moderate: treat the ranking as approximate" — trust the extremes, not the middle |
| < 0.60 | "unstable: increase repeats or panel size before trusting any single sentence below" |
| NaN | "not computable" — never reported as good |

Measured on the fixtures at 32 personas: cover_letter **0.944**, grant_abstract **0.950**,
cold_pitch **0.967**. On the all-zero null panel: −0.881 to +0.304. The instrument distinguishes
signal from noise.

**Honest limitation, currently undisclosed to the user.** This statistic is an average over
splits of *one* panel, not an estimate of a population quantity, and it is reported **without an
interval**. The terminal report says exactly that in one sentence (`report/terminal.py:142`, mirrored in
`templates/report.html.j2:282`): "This statistic is an average over the splits of one panel, not
an estimate of a population quantity, so it is reported without an interval. Every sentence-level
number below carries one." That is honest as far as it goes — but a reader can still not tell 0.62 from 0.58
when the band boundary sits at 0.60. `test_m5_stats.py:522` documents the distributional
behaviour under noise (median |r_sb| ≤ 0.45, ≥ 75 % of noise matrices inside ±0.45, max < 0.60
over 40 replications) and deliberately refuses to make the single-matrix assertion SPEC.md asked
for, because ~1 noise matrix in 10 lands outside ±0.45 by luck. That refusal, with the reasoning
in the test's own docstring, is one of the better things in this codebase. Do not "fix" the test
by seed-hunting.

### 6.6 Wilson intervals — additive, and worth keeping

`stats/proportions.py:25 wilson_interval` is **not in SPEC.md**. It was added so proportions the
product reports as bare fractions get honest intervals: CI coverage rates in the calibration
tests, and `persona_share` in the report ("2 of 24 personas is not 8 %, it is 8 %, 1 % to 26 %").
Wilson rather than Wald because Wald has poor coverage at small n and degenerates to a zero-width
interval at p = 0 or 1 — which would let this tool print "0 %, exactly" from 12 observations.
Verified against published values at `test_m5_stats.py:597` (e.g. 1 of 10 → 0.0179–0.4042).

### 6.7 What is NOT verified, stated plainly

- **No calibration against real readers exists, anywhere, for anything.** Every "recovery" and
  "coverage" number in this repo is recovery of the *simulator's* planted truth. See §7.5.
- **The Ollama path's statistical behaviour is entirely unmeasured.** Every coverage,
  reliability, and false-positive figure above was produced by `SimulatedBackend`, whose noise is
  Gaussian and whose effects are additive. A real 4B model's read-to-read variability may be
  heavier-tailed, may be non-additive across sentences, and may correlate with document position
  in ways the persona-resampling bootstrap does not capture. Nothing in the repo tells you
  whether the intervals hold up there. §10 item 5 is the experiment that would find out.
- **`Reliability` has no interval** (§6.5).
- **The z-denominator is estimated from 6 reads**, and the shrinkage constant `k = 4` was chosen
  by argument, not fitted. It is defensible; it is not tuned.

---

## 7. The ground-truth simulator: the product's entire evidence base

`thousand_readers/backends/simulated.py` (787 lines). **Read its module docstring before
touching anything.** If you do not understand this file you cannot evaluate any claim the
product makes, because every claim is tested against it.

### 7.1 It is not a mock

A mock returns canned data. `SimulatedBackend` returns draws from a **specified probability
model whose parameters the tests hold**. That is what lets the suite ask the only question that
matters about a measurement instrument: *does it recover a truth that was fixed before any read
happened, and do its intervals cover that truth as often as they promise?*

### 7.2 The model, exactly

Ground truth is a per-sentence effect `beta_i` in **authoring sign** (positive = the sentence
helps while present), from a fixture JSON or `synthetic_ground_truth`.

Persona parameters — `persona_params` at `simulated.py:393`, tables at `simulated.py:168-184`:

| Quantity | Formula | Source |
|---|---|---|
| bias `b_p` | `skepticism{trusting +0.50, neutral 0.00, skeptical −0.60}` + `seniority{junior +0.10, mid 0.00, senior −0.20}` + `Normal(0, 0.15)` | rng draw 1 from `default_rng(stable_seed("sim-persona", persona.seed))` |
| noise sd `sd_p` | `time_pressure{rushed 0.85, steady 0.55, unhurried 0.35}` | deterministic from axis |
| sensitivity `s_p` | `domain_familiarity{novice 0.7, familiar 1.0, expert 1.3} × exp(Normal(0, 0.05))` | rng draw 2, same rng |
| item tilts `t_{p,k}` | role-dependent, in [−0.15, +0.15], **re-centred to sum to zero** over the rubric's items | `_role_tilts`, `simulated.py:421` |

One read of variant `v` with present-sentence set `P(v)`, given the scheduler's seed
(`read` at `simulated.py:549`):

```
rng  = default_rng(seed)
L    = base_score + b_p + s_p * sum_{i in P(v)} beta_i + rng.normal(0, sd_p)     # draw 1
x_k  = clamp(round(L + t_{p,k} + rng.normal(0, item_noise_sd)), 1, 7)            # draw 2 (vector)
u    = rng.random()                                                              # draw 3
ph   = rng.integers(3)                                                           # draw 4
composite = mean_k x_k
```

Defaults: `base_score = 4.2`, `item_noise_sd = 0.25`, `objection_temperature = 0.25`.

**Consequences the whole test suite leans on:**

- `E[composite | ablate i] − E[composite | baseline] = −s_p · beta_i`. Deleting a sentence with
  true effect `beta` shifts the score by `−beta` in expectation, scaled by that persona's
  sensitivity. This is why a *hurting* sentence produces a **positive** measured "score change
  when removed".
- Dividing by the persona's own baseline sd removes `b_p` entirely. A harsh persona
  (`b_p = −0.8`) and a generous one (`+0.6`) produce the **same** z-delta in expectation. That is
  assertable only because `b_p` is known.
- The **role tilts are zero-sum**, so role does not touch the composite at all and the closed-form
  `expected_read_mean` stays exact. The re-centring (`raw - raw.mean()`) makes that true for *any*
  rubric, including one whose item keys the role table has never seen — verified by
  `test_m3_backends.py:413 test_role_tilts_are_zero_sum_for_any_rubric`.

### 7.3 The two traps in this file

**Trap 1 — the RNG draw order is load-bearing.** `read` consumes its rng in a fixed order and
always the same number of draws, *whatever branch the objection takes* (note that `u` is drawn
unconditionally at `simulated.py:558`, even when there is no flaw to select). Changing the order,
or the count, changes every pinned test in the suite and every cached `reads.jsonl` on disk. It
is a breaking change. The module docstring says so; treat it as a versioned interface.

**Trap 2 — the objection text is a softmax, and this is a deliberate, documented deviation from
SPEC.md.** `expected_objection_tag(variant)` is exactly as specified — the tag of the *worst*
present sentence with `effect <= -0.3` and a non-None tag. But the rendered free text is drawn
from a **severity-weighted softmax over all present tagged sentences** (`_choose_flaw`,
`simulated.py:494`). SPEC.md M3 reads as though the worst tag is always rendered.

That version was tried and rejected, and the reason is good: it makes the simulator emit at most
*two* distinct objection families per run (the worst present flaw, plus the runner-up only in the
one variant where the worst is deleted). M6's clustering module would then be tested against a
degenerate one-cluster corpus, which tests nothing. With effects −0.9 / −0.8 / −0.7 present, the
softmax weights are 0.47 / 0.32 / 0.21 — the worst flaw is still the modal complaint, severity
still orders the complaint frequencies, but every planted flaw gets voiced by someone. Set
`objection_temperature=0.0` to restore the strict SPEC behaviour;
`test_m3_backends.py:495 test_objection_temperature_zero_restores_strict_worst_flaw` pins that.

**Trap 3 — the scale floor, disclosed in the docstring.** `base_score = 4.2` and the fixtures
have total effects of −1.17 to −1.65, so a sensitive reader (`s_p = 1.3`) sits near 2.0 before
noise and a sensitive-and-harsh one near 1.3. On the cover letter at 32 personas, **17 %** of
simulated item scores land on a scale end (almost all the floor of 1); on the other two fixtures
it is 7–9 %. Clamping is a non-linearity, so the latent identity is attenuated — by ~25 % for the
most extreme reader, negligibly for the rest. This does **not** invalidate the instrument,
because `expected_panel_z_delta` runs the *full* item pipeline (rounding and clamping included),
so truth and estimate are attenuated identically. It does mean the simulated panel rates these
documents harshly in absolute terms (mean composite ~2.5, not ~4), which matters if you ever read
a simulated report's raw scores as if they were calibrated. Tests needing the exact closed form
must assert their headroom.

### 7.4 The truth function, and how the recovery tests use it

`expected_panel_z_delta(personas, sentence_index, n_mc=4000, mc_seed=99)` —
`simulated.py:670`. It is **the** ground truth for recovery and coverage:

```
mean over personas of  (E[composite | ablate i] − E[composite | baseline]) / SD[composite | baseline]
```

estimated by vectorised Monte Carlo through the **full** item pipeline. It is MC and not closed
form precisely because rounding and clamping are non-linear: the latent answer
`−s_p·beta_i / sd_p` is only an approximation, and the pipeline is being asked to recover the
real thing, not the approximation.

Two implementation details you must not "optimise" away:

- `_mc_draws` (`simulated.py:623`) caches standard-normal draws keyed by *shape and seed only*,
  so the **same** draws are used for the baseline and the ablated condition. Those **common
  random numbers** cut the MC error on their difference by an order of magnitude. Re-drawing per
  condition would add noise to the truth vector and make R4/R5 flaky for no reason.
- Both `_mc_draw_cache` and `_mc_baseline_cache` are deliberately **single-slot** dicts
  (`self._mc_draw_cache = {key: value}` replaces rather than inserts). That bounds memory when a
  test sweeps panel sizes. It looks like a bug. It is not.

**Recovery, as currently tested** — `tests/test_m5_stats.py:752
test_recovery_from_fixture_ground_truth`, parametrised over all three fixtures, **24 personas**,
`baseline_repeats=6`, `ablated_repeats=2`, `bootstrap_n=1500`, `stats_seed=7`:

| Assertion | What it checks |
|---|---|
| R1 | every sentence with planted `effect <= −0.6` has `mean_z_delta > 0` **and** `significant` |
| R2 | the single planted positive has `mean_z_delta < 0` **and** `significant` |
| R3 | at most **1** of the near-zero sentences (`|effect| < 0.15`, including the −0.10 decoy) is flagged |
| R4 | the CI contains `expected_panel_z_delta` for **≥ 80 %** of sentences |
| R5 | Pearson r(estimated vector, truth vector) **≥ 0.90** |
| R6 | `split_half_reliability(...).spearman_brown ≥ 0.70` |

Note it builds reads directly rather than going through `run_panel`, and uses 24 personas where
SPEC §10 says 32. Both are reasonable; both should be written down (§10 item 3).

**Measured end-to-end through `run_panel` at 32 personas, seed 101, on this machine:**

| Fixture | Reliability (SB) | Sentences flagged | Planted | r(est, truth) | CI coverage | Mean CI width |
|---|---:|---|---|---:|---:|---:|
| cover_letter | 0.944 | 2 (−0.53), 4 (+1.36), 8 (+1.54), 12 (+1.33) | 2 (+0.5), 4 (−0.9), 8 (−0.8), 12 (−0.7) | **0.980** | 17/18 | 0.611 |
| grant_abstract | 0.950 | 4 (+1.41), 5 (−0.77), 9 (+1.37), 11 (+0.81) | 4 (−0.9), 5 (+0.5), 9 (−0.7), 11 (−0.6) | — | — | — |
| cold_pitch | 0.967 | 1 (+1.35), 4 (−1.08), 6 (+1.35), 9 (+1.33) | 1 (−0.8), 4 (+0.6), 6 (−0.7), 9 (−0.7) | — | — | — |

Every planted effect recovered with the correct sign, in every fixture, with **zero** false
positives. That is the strongest single piece of evidence this product has, and it is about the
simulator, not about people.

### 7.5 The fixtures — the planted design

`tests/fixtures/` holds three realistic single-page documents plus a `.effects.json` per
document. The JSON is **both** the simulator's truth **and** the normative segmentation (M2's
anchor test asserts `sentences[i].text` equality). `text_sha256` is a drift guard: do not
hand-edit a `.txt` without regenerating the JSON.

Planted design per document: **3 strong negatives** with distinct canonical tags, **exactly 1
positive**, everything else in the near-zero band, including one deliberate **−0.10 decoy** that
must NOT be flagged.

| Document | Sentences | Strong negatives (index, effect, tag) | Positive | Total effect |
|---|---:|---|---|---:|
| cover_letter | 18 | 4 −0.90 `salary_demand`; 8 −0.80 `desperation`; 12 −0.70 `arrogance` | 2 (+0.50) | −1.65 |
| grant_abstract | 14 | 4 −0.90 `overclaim`; 9 −0.70 `jargon`; 11 −0.60 `vague_filler` | 5 (+0.50) | −1.17 |
| cold_pitch | 14 | 1 −0.80 `generic_flattery`; 6 −0.70 `buzzword`; 9 −0.70 `pushy_cta` | 4 (+0.60) | −1.32 |

The decoy in cover_letter is sentence 10 (−0.10): *"I am a passionate self-starter who thinks
outside the box…"* — a cliché that a naive tool would love to flag. It must stay unflagged.

Deliberate segmentation traps baked into the `.txt` files: `Dear Dr. Chen,` / `Dr. Okafor` /
`U.S.,` / `e.g. the SUMMIT` / `et al. demonstrated` / `$1.2M` / `99.9%` / `37.5%` / `0.81 AUC` /
`3 p.m. and` / `9 a.m., or` / terminal periods inside closing quotes / `P.S. Relay` / sign-off
blocks spanning an internal newline. `tests/test_m2_document.py` covers all of them.

**`synthetic_ground_truth(document, seed)`** (`simulated.py:748`) is what `--backend simulated`
uses for a document with no effects file: every sentence gets `Normal(0, 0.06)` clipped to
[−0.15, 0.15], no tag. The point is explicitly **not** to guess what is wrong with the user's
document — the simulator cannot know, and pretending otherwise would be exactly the overclaim
this product refuses. The point is that an arbitrary document still produces a complete,
well-formed, honest run in which a correctly working pipeline flags almost nothing. Its
`scale_note` says so in the output JSON.

### 7.6 What the simulator proves and what it does not

**Proves:** that the estimator recovers effects planted in advance; that the intervals cover the
truth at approximately their nominal rate under this noise model; that per-persona z-scoring
neutralises a constitutionally harsh reader; that BH keeps false discoveries near α; that the
reliability figure tracks real signal and collapses on noise; that the clustering recovers the
planted objection families.

**Does not prove:** anything at all about a real language model, and nothing whatsoever about
real humans. The simulator's effects are **additive** and its noise is **Gaussian**. A real model
may violate both. This is the single most important sentence in this document after §9.

---

## 8. The honest compute story

### 8.1 Real grid sizes and call counts

`GridConfig` defaults: `n_personas=32`, `baseline_repeats=6`, `ablated_repeats=2`,
`max_sentences=25`, `panel_seed=1234`.

```
total_reads(n) = n_personas × (baseline_repeats + min(n, max_sentences) × ablated_repeats)
n_calls        = total_reads + 1          # the one objection-cluster labeling call
```

Measured from `estimate_cost` on this machine:

| Document | Sentences | Reads | **Calls** | Prompt tok | Completion tok | Wall clock @ 2.5 s, conc. 2 |
|---|---:|---:|---:|---:|---:|---:|
| synthetic 25-sentence (the shipped worst case) | 25 | 1 792 | **1 793** | 930 048 | 161 280 | **37.4 min** |
| cover_letter | 18 | 1 344 | **1 345** | 1 131 648 | 120 960 | 28.0 min |
| grant_abstract | 14 | 1 088 | **1 089** | 940 032 | 97 920 | 22.7 min |
| cold_pitch | 14 | 1 088 | **1 089** | 738 752 | 97 920 | 22.7 min |

`1793` is the number `SPEC.md` §13 pins and `test_m4_panel.py:test_cost_estimate_arithmetic`
asserts. Remember §5.2: the prompt-token column is **understated by ~128 tokens per read**
because `RUBRIC_BLOCK_CHARS` has drifted. Corrected, the shipped grid is closer to **1.16 M**
prompt tokens.

Naive grid for comparison: `GridConfig(n_personas=324, ablated_repeats=3, max_sentences=30)`
gives `total_reads(30) = 31 104` — the largest this code can construct. The README's "~100,000"
is wrong (§5.7).

### 8.2 The wall-clock model, and what it does and does not know

```python
est_wall_clock_s = ceil(n_calls / concurrency) * latency_s_per_call     # panel/cost.py
```

That is all it is. It does **not** model tokens, prefill vs decode, model size, or your machine.
It is a knob the user sets (`--latency`, `--concurrency`) and the assumptions string states every
constant so the number can be argued with. That is the honest design: the estimator does not
pretend to know your hardware.

Scenarios on the cover letter (1 345 calls), all measured from `estimate_cost`:

| latency/call | concurrency | Wall clock |
|---:|---:|---|
| 1.0 s | 4 | 5.6 min |
| 2.5 s | 2 | **28.0 min** (the shipped default) |
| 1.5 s | 1 | 33.6 min |
| 4.0 s | 1 | 1.49 h |
| 6.0 s | 2 | 1.12 h |

### 8.3 What a 4B model actually costs — **derived, not measured**

**There is no Ollama on this machine** (`which ollama` → not found), so nothing below was
observed. It is arithmetic from the real token counts, and you should replace it with measured
numbers the first time you have a model in front of you (§8.4).

Real per-read prompt composition, measured:

| Component | Chars | ≈ Tokens (chars/4) | Cacheable prefix? |
|---|---:|---:|---|
| Persona system prompt | 1 271.6 mean (1 180–1 356) | 318 | **yes**, byte-identical across all of that persona's reads |
| Rubric instructions block | 1 130 | 283 | **yes**, identical across the entire run |
| Variant document text | ~1 234 (cold_pitch) | ~309 | no — changes every read |
| JSON-schema / framing overhead | — | 40 | no |
| **Prompt total** | | **~950** | ~601 of it cacheable |
| Completion | | ~90 actual, `num_predict` capped at 220 | — |

Per-read time ≈ `prefill_tokens / prefill_rate + completion_tokens / decode_rate`.

| Machine class (4B model, e.g. `gemma3:4b`, `qwen3:4b`) | Prefill | Decode | Per read, prefix cached (350 new tok) | Per read, cold (950 tok) |
|---|---|---|---|---|
| Apple Silicon (M-series, GPU) | ~300–800 tok/s | ~30–60 tok/s | **~2–3 s** | ~3–4.5 s |
| Discrete NVIDIA laptop GPU | ~1000+ tok/s | ~50–90 tok/s | ~1.3–2.2 s | ~1.5–2.5 s |
| CPU-only x86 laptop | ~50–150 tok/s | ~8–20 tok/s | ~7–13 s | ~11–20 s |

So, for the shipped 25-sentence grid (1 793 calls):

| Machine | Concurrency | Estimated wall clock |
|---|---:|---|
| Apple Silicon, prefix cache working | 2 | **~37 min** (the default estimate is well calibrated here) |
| Apple Silicon, no prefix reuse | 1 | ~2.0 h |
| CPU-only laptop | 1 | **~4–6 h** — an overnight job, and say so to the user |

**The `--latency 2.5` default is an Apple-Silicon-with-caching number.** On a CPU-only box the
default estimate is optimistic by 3–5×. Consider making the CLI print a line telling the user to
measure their own latency with a single call and pass `--latency`.

### 8.4 Prefix caching — the assumption that most likely breaks first

The plan order is deliberately persona-contiguous (`panel/grid.py:65`, "*all of one persona's
reads are contiguous so the server reuses the persona-preamble prefix*") and the Ollama payload
always puts the persona prompt in `messages[0]` and the document text **last** in the user
message, so the shared prefix is maximal (`backends/ollama.py:111 build_user_block`).

**But:** Ollama reuses a KV prefix per model *slot*. Running `--concurrency 2` against a server
with `OLLAMA_NUM_PARALLEL=1` interleaves two personas onto one slot and destroys the reuse — the
exact thing the plan order exists to protect. Nothing in the code or the CLI warns about this.

Concrete follow-up: set `OLLAMA_NUM_PARALLEL >= concurrency`, or run at `--concurrency 1`, and
measure both. Add the finding to the README's compute section. This is a 30-minute experiment
that either validates or invalidates the estimator's headline claim.

### 8.5 The simulator path is effectively free

Measured on this machine:

| Operation | Time |
|---|---|
| `SimulatedBackend.read` | **53 µs** (18 851 reads/s) |
| Full `run_panel`, 32 personas × 18 sentences = 1 344 reads + stats + clustering | **1.21 s** |
| Same run, everything cache-hit | 0.10 s |
| `thousand-readers demo --personas 24` (817 calls, full report) | 1.40 s total, 0.24 s panel |
| SPEC §10 COVERAGE harness: 40 replications × 16 personas × 8 sentences = 320 CIs | **2.3 s** (SPEC budget: 45 s) |
| Whole pytest suite | 5.67 s |

This is why the entire evidence base can be re-run on every commit. Keep it that way: if a module
busts its budget, fix the vectorisation, do not weaken the test (`SPEC.md` §12).

### 8.6 On-disk footprint

From the demo run (24 personas, cold_pitch, 817 reads):

```
manifest.json      743 B
reads.jsonl    262 518 B      # ~321 bytes per read
result.json    164 402 B      # embeds document, personas, baselines, effects, clusters
report.html     40 613 B      # fully self-contained, 0 external refs
```

Scale linearly: the shipped 1 792-read grid produces ~580 KB of `reads.jsonl`. `data/runs/*` is
gitignored (with a `!data/runs/.gitkeep` exception).

---

## 9. What must NEVER be claimed, and where that rule lives

### 9.1 The rule

> **Thousand Readers measures what one language model, prompted to role-play readers, believes
> about your document. It does not predict real human behaviour, and no claim of human predictive
> validity is made or implied.**

The canonical text is `types.VALIDITY_DISCLAIMER` (`types.py:77-85`), verbatim:

```
Thousand Readers measures what one language model, prompted to role-play readers, believes
about your document. Every number in this report describes the model's simulated panel, not
real people. It does not predict human behaviour, and no claim of human predictive validity
is made or implied. Treat flagged sentences as leads to investigate with real readers, not as
facts about your audience.
```

**Forbidden in any copy, anywhere — code strings, CLI output, templates, README, marketing:**

- that a flagged sentence *will* cost you real readers, or a real reply/interview/funding rate;
- any percentage or probability attached to real people ("62 % of readers would…");
- "predicts", "forecasts", "validated against", "correlates with human judgment" — unless someone
  actually runs that study and reports the result honestly;
- calling personas "readers" without qualification in a claim sentence (using the word
  descriptively in the UI is fine; "the readers said X" as an assertion is not);
- implying the simulator's ground truth says anything about the user's own document
  (`synthetic_ground_truth`'s `scale_note` is careful about this — keep it that way).

### 9.2 Where the rule is enforced today

| Point | Mechanism | Strength |
|---|---|---|
| `types.py:77` | Single source of truth constant | Strong — one place to change |
| `types.py:924-928` | `PanelResult.disclaimer` defaults to it; `__post_init__` rejects blank | **Weak** — any non-blank string passes |
| `report/html.py:235` + `templates/report.html.j2:249` | Rendered verbatim in a banner **before any number** | Strong |
| `report/terminal.py:78 _disclaimer_block` | First block after the header | Strong |
| `cli.py:71, :508` | `_CLI_DISCLAIMER_NOTE`; printed by `run`, `report`, `personas`, `demo` | Strong |
| `test_skeleton.py:142` | Asserts three substrings of the constant | Weak but useful |
| `test_m7_report.py:229 test_disclaimer_first_and_verbatim` | Verbatim, and its index precedes the reliability number, which precedes the first sentence | **Strong — this is the good one** |
| `test_m8_cli.py` (several) | Disclaimer present in `run` stdout, `report.html`, `personas`, `demo` | Strong |
| `types.py:719-724` | `ObjectionCluster.__post_init__` **raises** unless `"model"` appears in `label_source` | Strong, and clever |

### 9.3 The gap — and the test to close it

**There is no automated check that forbidden phrasing does not appear anywhere.** Every guard
above proves the disclaimer *is present*; none proves an overclaim is *absent*. Someone can add
"predicts how real hiring managers respond" to the README, a report heading, or a CLI help
string and the suite stays green. I verified this: a repo-wide grep for `predict|human
behaviour|validity` outside the disclaimer returns only `num_predict` (an Ollama parameter), the
CLI's own parser description (which correctly says "does **not** predict"), and the tests.

Add this to `tests/test_skeleton.py` — it is the single highest-value-per-line test in the
backlog:

```python
_FORBIDDEN = (
    "predicts human", "predict how readers", "predict what readers",
    "real readers will", "readers will react", "% of readers",
    "validated against human", "human predictive validity is",   # only legal inside the disclaimer
    "proven to", "guarantees",
)

def test_no_copy_claims_real_human_predictive_validity() -> None:
    """No string anywhere may promise the tool predicts real people.

    The disclaimer is the ONLY place the phrase 'human predictive validity' may appear,
    and there it appears in a negation. Everything else is an overclaim, and an overclaim
    in this product is not a marketing sin -- it is the failure mode the whole design
    exists to prevent.
    """
    import pathlib
    root = pathlib.Path(__file__).resolve().parent.parent
    targets = [
        *root.joinpath("thousand_readers").rglob("*.py"),
        *root.joinpath("thousand_readers").rglob("*.j2"),
        root / "README.md",
    ]
    offenders = []
    for path in targets:
        text = path.read_text(encoding="utf-8")
        body = text.replace(T.VALIDITY_DISCLAIMER, "")      # the disclaimer itself is exempt
        for phrase in _FORBIDDEN:
            if phrase.lower() in body.lower():
                offenders.append(f"{path.relative_to(root)}: {phrase!r}")
    assert not offenders, "predictive-validity overclaim in copy: " + "; ".join(offenders)
```

Two further hardening steps, in priority order:

1. **Make `PanelResult.disclaimer` un-substitutable.** Today `disclaimer="fine"` passes
   validation. Change `__post_init__` to require `VALIDITY_DISCLAIMER in self.disclaimer` (allows
   prepending context, forbids replacing). This is a change to a normative type; write the reason
   in the docstring.
2. **Extend the forbidden-phrase test to `docs/FEATURES.md` and `docs/IDEAS.md`**, where the
   roadmap copy lives, once the wording there has been audited. That file describes features that
   do not exist yet; make sure none of the descriptions promise human validity.

### 9.4 The one honest way to earn a stronger claim

If you ever want to say more than the disclaimer allows, the study is: collect real reader
responses on the same rubric for the same documents (n ≥ 30 readers per document, ≥ 5 documents),
compute the human panel's per-sentence ablation profile the same way, and report the **rank
correlation between the model panel's profile and the human panel's**, with its interval, and the
sample size, and the documents' domain. Then the claim is "on N documents in domain D, the
model panel's sentence ranking correlated ρ = X [lo, hi] with a human panel's" — which is a
finding, not a promise. Anything short of that study, the disclaimer stands unchanged.

---

## 10. The work queue

Ordered so that each item is independently shippable and the earlier ones de-risk the later ones.
Each has a concrete definition of done.

**1. Fix `n_calls_made` (§5.1).** One line in `panel/runner.py`, plus the regression test.
*Done when:* a resume with `progress=None` reports `n_calls_made == 1`, `n_cache_hits == total`,
and a new test asserts it.

**2. Fix the estimator constant drift (§5.2).** Either compute `RUBRIC_BLOCK_CHARS` or pin it
with a drift test; update `persona_prompt_chars`'s default or the SPEC.
*Done when:* `estimate` on the shipped grid reports prompt tokens within 5 % of what a real run
would send, and a test fails if the rubric text changes without the constant.

**3. Write `tests/test_recovery.py` — SPEC §10, the acceptance suite (biggest gap).**
Four blocks, all of which I ran by hand and all of which pass today:

| Block | Config | Result on this machine | Runtime |
|---|---|---|---|
| RECOVERY | 32 personas, seed 101, all three fixtures, through `run_panel` | all planted effects recovered, correct signs, 0 false positives; r(est, truth) = 0.980 on cover_letter; coverage 17/18; SB 0.944–0.967 | ~4 s total |
| COVERAGE | synthetic 8-sentence doc, effects `[0,0,−0.8,0,+0.5,0,−0.6,0]`, 16 personas, `baseline_repeats=5`, `ablated_repeats=2`, `bootstrap_n=600`, 40 replications with `panel_seed=1000+r` | **288/320 = 0.900**, Wilson 95 % [0.862, 0.928]; mean CI width **0.812** — inside SPEC's [0.85, 0.995] and < 1.2 | **2.3 s** (budget 45 s) |
| DETERMINISM | two full `run_panel` runs of cold_pitch, fresh cache dirs | `to_dict()` **identical** after deleting `manifest.started_at` and `duration_s` | ~1 s |
| NULL PANEL | cover_letter with all-zero ground truth, 24 personas, 4 seeds | **0 flagged in 4/4**; SB ≤ 0.45 in **4/4** (−0.881, −0.094, +0.032, +0.304); one cluster labelled "misc objections" with the documented fallback `label_source` | ~2 s |

*Done when:* all four exist as tests, pass, and the suite still finishes under 60 s. Note the
existing `test_m5_stats.py:752` recovery test uses 24 personas and bypasses `run_panel` — keep it
(it isolates M5) and add the `run_panel` version, so a regression in the runner cannot hide.

**4. Add the copy-overclaim test (§9.3).** Small, and it is the thing that protects the product's
integrity when someone else edits the README six months from now.

**5. Run the pipeline against a real Ollama model — the missing evidence (§6.7, §8.3, §8.4).**
This is the highest-value experiment in the backlog and nothing in the repo substitutes for it.
Recipe:

```bash
ollama pull gemma3:4b            # or qwen3:4b -- any small instruct model with JSON support
OLLAMA_NUM_PARALLEL=2 ollama serve &

# 1. Measure YOUR latency before committing to a 1,800-call run:
time python -m thousand_readers.cli run tests/fixtures/cold_pitch.txt \
    --backend ollama --model gemma3:4b \
    --personas 4 --baseline-repeats 2 --ablated-repeats 1 \
    --concurrency 2 --cache-dir data/runs
# -> divide wall clock by call count, feed back in as --latency

# 2. The real run, resumable, budget-guarded:
python -m thousand_readers.cli run tests/fixtures/cold_pitch.txt \
    --backend ollama --model gemma3:4b --personas 32 \
    --latency <measured> --concurrency 2 --max-calls 2000 --yes \
    --cache-dir data/runs
# If it dies: python -m thousand_readers.cli resume <same flags>
```

Then answer, in writing, in the README: (a) what is the real latency per call, with and without
`OLLAMA_NUM_PARALLEL`? (b) does the model's `mean_z_delta` profile on `cold_pitch` correlate with
the fixture's planted effects at all — and if not, is that the model failing or the fixtures being
about a different kind of badness? (c) how often does a read fail JSON parsing and need a retry?
(d) what is the split-half reliability of a *real* model panel? If (d) comes back below 0.60 the
honest product decision is to say so loudly, raise the default repeats, or ship the tool as a
simulator-only research instrument. **Do not skip this because the simulator tests are green.**

**6. Rewrite `README.md` against the built thing (§1.3, §5.7).** Delete "M1–M8 are specified but
not yet implemented". Fix the naive-grid number. Add: real call counts from §8.1, real wall-clock
scenarios from §8.3, the measured recovery table from §7.4, and the reliability bands. Keep the
"What this is not" section verbatim — it is the best copy in the repo.

**7. Write `DEMO.md` with real captured output.** `thousand-readers demo --fixture cold_pitch
--personas 24` runs in 1.4 s and produces a complete report; paste it, do not paraphrase it.

**8. Add Thousand Readers to CI.** `.github/workflows/tests.yml` has a `matrix.product` list
containing only `mailroom`, with the comment "*Products are listed here only once their suite is
green*". Add `thousand-readers` **after** item 1 and item 3 land. **Watch out:** the workflow runs
`pip install -e ".[test]"` and this product's extra is named **`dev`**. Either rename the extra in
`pyproject.toml` to `test` (matching mailroom) or make the workflow step per-product. Renaming is
cleaner; exhibit-a has the same mismatch.

**9. Decide the `persona_share` saturation question (§5.6)** and implement the decision.

**10. Add the short-document pre-flight check (§5.5)** and bound `GridConfig.n_personas` (§5.8).

**11. Fix the `demo` fixture path for non-editable installs (§2)**, or document the limitation
where the docstring currently claims the opposite.

**12. Optional, from `docs/FEATURES.md`:** the roadmap there ("Live read grid", "Marked-up
document with sentence drawer", "Instrument check", "Would this conclusion survive") is well
thought through and mostly reachable from the existing contract — `Document.text` plus exact
`Sentence.start/end` spans make the marked-up view pure string slicing, and re-analysis over
cached reads is free. Do not start any of it before items 1–6.

---

## 11. Traps

### 11.1 Things that look wrong and are deliberate

| Looks like | Actually |
|---|---|
| `stats/effects.py` imports `scipy` for one t-test | The t-test unit is the persona mean, `df = P−1`. Do not "simplify" to a z-test or a per-read test — that would silently change the sampling unit and is exactly what §6.3 forbids. |
| `simulated.py` draws `u = rng.random()` even when there is no flaw to pick | The draw order must be identical across branches or the RNG stream diverges and every pinned test breaks. §7.3 trap 1. |
| `_mc_draw_cache = {key: value}` replaces the whole dict instead of inserting | Deliberate single-slot cache to bound memory across panel sizes. §7.4. |
| `run_panel` imports M5/M6 *inside* the function | Build-order isolation: M4 lands before M5/M6, and a top-level import would break every M4 test for reasons unrelated to M4. The module docstring explains it. Same call graph, not a smaller one. |
| `run_panel` reports `Reliability(0.0, 0.0, ...)` for a tiny panel | 0.0 routes the reader to the "unstable — do not trust" band, and `method` says the number was not estimated. §4.3. |
| The report shows a `.` marker for effects that did not survive FDR, spelled out as "did NOT survive FDR correction and is not a finding" (`report/terminal.py:190`) | Markers, not colour alone; colour is desaturated for unflagged effects. Accessibility *and* honesty. |
| Terminal renderer raises below `MIN_WIDTH = 56` rather than dropping columns | "*silently dropping columns would hide intervals -- which is the one thing this report may not do*" (`report/terminal.py:23-25`). Pinned by `test_m7_report.py:456`. |
| `HashingEmbedder` fits IDF per `embed()` call and keeps no state | Vectors are only comparable within one call. M6 embeds one batch, so this is fine — and it makes the embedder trivially deterministic. Documented in `types.EmbeddingBackend`. |
| `cache.load()` tolerates a torn **final** line but raises on a torn middle line | A torn final line is the signature of an interrupted append. A torn middle line means corruption, and silently dropping it would make `n_reads` counts and z-scores wrong with no trace. |
| `test_m5_stats.py:522` refuses the single-matrix reliability assertion SPEC asked for | Seed-hunting for a passing noise matrix would be the exact self-deception the product exists to refuse. The distributional assertion is the honest one. Read that test's docstring. |
| `persona_seed` is position-independent while `persona_id` embeds the position | Deliberate: the seed enables cache reuse across differently-sized panels; the id keeps panel ordering readable. |
| The segmenter never normalizes its input | `text[start:end] == sentence.text` must hold exactly, or `removed_text`'s guard and the whole ablation design fall apart. |

### 11.2 Places the code deliberately deviates from `SPEC.md`

Record any further deviation here, or the next reader will "fix" it back.

1. **Objection softmax** (`simulated.py:494`) — §7.3 trap 2. Documented at length in the module
   docstring.
2. **`stats/proportions.py`** — additive, not in SPEC. §6.6.
3. **`report/common.py`** — additive shared layer, not in SPEC's file list. Justified in its
   docstring: two renderers must not drift on the reliability verdict, ranking order, flag set,
   FDR footnote, or `persona_share` denominator.
4. **`objections/cluster.py:39 kmeans_seed_for_k`** — additive helper so `pipeline` can reproduce
   exactly the labelling `choose_k` scored, without re-deriving the mapping in two places.
5. **`cli.py` `demo` command** — not in SPEC's five-command surface.
6. **`simulated.py` `objection_tag_for_read` / `tag_of_objection` / `persona_overrides`** —
   additive test hooks.
7. **Recovery test at 24 personas, bypassing `run_panel`** — SPEC §10 says 32 and full pipeline.
   §10 item 3.
8. **The M4/M5 tiny-grid contradiction** — §4.2, now resolved in favour of M5's guard plus
   graceful degradation.

### 11.3 Things that look fine and are fragile

- **`n_calls_made` (§5.1)** — the manifest lies on resume and no test notices.
- **`RUBRIC_BLOCK_CHARS` (§5.2)** — a literal that drifted from the thing it describes. Every
  other constant of this kind in the codebase should be audited the same way.
- **`persona_share` (§5.6)** — a well-justified metric with no resolution at the shipped grid.
- **Prefix caching (§8.4)** — the plan order protects it, and a default Ollama config destroys it.
  The estimator's headline promise depends on an assumption nothing verifies.
- **`_advance_past_score_draws` (`simulated.py:534`)** — assumes `DEFAULT_RUBRIC`'s item count.
  Correct today (it is the only rubric any run uses) and silently wrong the day someone adds a
  fifth rubric item. Add an assertion, or pass the rubric.
- **`_fixture_path` (§2)** — works under `pip install -e`, breaks under a real wheel.
- **The `GridConfig` / `personas` coupling** — now guarded in `run_panel` (§4.3), but
  `estimate_cost`, `build_read_plan`, and `run_id_for` each still read one side or the other. If
  you add another entry point, re-check it.
- **`StatsConfig` is not in `run_id_for`** — two analyses with different α share a cache dir and
  overwrite each other's `result.json` (§5.4).

---

## 12. Appendix

### 12.1 Public API index (verified signatures)

```python
# types.py -- the contract. Read its module docstring first.
stable_seed(*parts) -> int
read_seed(persona_seed: int, variant_id: str, repeat_index: int) -> int      # NORMATIVE
ablation_variant_id(sentence_index: int) -> str                              # "ablate_%03d"
VALIDITY_DISCLAIMER: str;  SCHEMA_VERSION = "1";  BASELINE_VARIANT_ID = "baseline"
OBJECTION_TAGS: frozenset  # 9 tags;  DEFAULT_RUBRIC: Rubric  # 4 items, 1-7
# dataclasses: AxisLevel PersonaAxis Persona Sentence Document DocumentVariant RubricItem
#   Rubric ReadKey Read PersonaBaseline SentenceEffect Reliability ObjectionCluster
#   GridConfig StatsConfig CostEstimate RunManifest PanelResult TrueSentenceEffect GroundTruth
# protocols: LlmBackend, EmbeddingBackend  (both @runtime_checkable)

# personas/
DEFAULT_AXES: tuple[PersonaAxis, ...]        # role, seniority, skepticism, time_pressure,
PROMPT_VERSION: str = "pv1"                  #   domain_familiarity -> 4*3*3*3*3 = 324 cells
sample_personas(n, panel_seed, axes=DEFAULT_AXES) -> tuple[Persona, ...]     # 2 <= n <= 324
axis_marginals(personas, axes=DEFAULT_AXES) -> dict[str, dict[str, int]]
render_system_prompt(assignment, axes=DEFAULT_AXES) -> str
persona_id(position, assignment) -> str;  persona_seed(panel_seed, assignment) -> int

# document/
ABBREVIATIONS: frozenset[str]                # 34 entries incl. "e.g", "U.S", "Ph.D", "P.S"
segment(text) -> tuple[Sentence, ...]
document_from_text(text, document_id, title="") -> Document
load_document(path, document_id=None, title="") -> Document
build_variant(document, ablated_index) -> DocumentVariant
all_variants(document, max_sentences) -> tuple[tuple[DocumentVariant, ...], tuple[int, ...]]
removed_text(document, variant) -> str       # the guard; raises VariantConstructionError

# backends/
class BackendError(RuntimeError)
class SimulatedBackend:  # name == "simulated"
    __init__(ground_truth, base_score=4.2, item_noise_sd=0.25, *,
             objection_temperature=0.25, persona_overrides=None)
    read(persona, variant, rubric, key, seed) -> Read
    label_objection_clusters(exemplar_groups, seed) -> list[str]
    persona_params(persona) -> SimPersonaParams
    expected_read_mean(persona, variant) -> float
    expected_objection_tag(variant) -> str | None
    expected_panel_z_delta(personas, sentence_index, n_mc=4000, mc_seed=99) -> float
    objection_tag_for_read(variant, seed) -> str | None      # additive
    tag_of_objection(text) -> str | None                     # additive
synthetic_ground_truth(document, seed) -> GroundTruth
class OllamaBackend:  # name == f"ollama:{model}"
    __init__(model, host="http://localhost:11434", timeout_s=120.0, temperature=0.7,
             max_retries=2, transport=None)
rubric_json_schema(rubric) -> dict;  build_rubric_instructions(rubric) -> str
build_user_block(rubric, variant) -> str
class HashingEmbedder:  # name == "hashing-tfidf-char35-d512"
    __init__(dim=512, ngram_min=3, ngram_max=5);  embed(texts) -> NDArray
class OllamaEmbedder:  __init__(model="nomic-embed-text", host=..., timeout_s=60.0, transport=None)

# panel/
class GridTooLargeError(ValueError);  @dataclass PlanEntry(key, persona, variant, seed)
build_read_plan(document, personas, grid, allow_truncate=False)
    -> tuple[tuple[PlanEntry, ...], tuple[int, ...]]
estimate_cost(document, grid, persona_prompt_chars=700,
              latency_s_per_call=2.5, concurrency=2) -> CostEstimate
run_id_for(document, backend_name, grid) -> str          # 12 hex chars
class ReadCache:  __init__(root, run_id); .dir; load(); append(read);
                  write_manifest(m); read_manifest()
run_panel(document, personas, backend, embedder, grid, stats, cache_root,
          max_workers=2, progress=None, allow_truncate=False) -> PanelResult

# stats/
compute_baselines(reads, rubric, cfg) -> dict[str, PersonaBaseline]
persona_sentence_matrix(reads, baselines, rubric) -> (M, counts, persona_ids, sentence_indices)
bootstrap_persona_ci(matrix, cfg) -> (lo, hi)
estimate_effects(matrix, counts, sentence_indices, sentence_texts, cfg)
    -> tuple[SentenceEffect, ...]
benjamini_hochberg(p_values) -> NDArray
split_half_reliability(matrix, cfg) -> Reliability        # requires P>=4, S>=3
wilson_interval(successes, n_trials, z=1.959963984540054) -> (lo, hi)

# objections/
kmeans(X, k, seed, n_init=10, max_iter=100, tol=1e-6) -> (labels, centers, inertia)
mean_silhouette(X, labels) -> float
choose_k(X, seed, k_min=2, k_max=8) -> (best_k, {k: silhouette})
kmeans_seed_for_k(seed, k) -> int                          # additive
cluster_objections(reads, embedder, backend, seed, k_max=8) -> tuple[ObjectionCluster, ...]

# report/
render_html(result) -> str;  write_html(result, path) -> Path
render_terminal(result, width=100) -> str
# report/common.py additive: reliability_band, fdr_footnote, ranked_effects, cluster_rows,
#   document_segments, significance_marker, tint_strength, delta_scale, ci_domain, fmt_*, wrap
DELTA_COLUMN_HEADER = "score change when removed (z)"      # NORMATIVE

# pipeline.py -- the one-call library facade (landed late; prefer this over panel.runner)
run_panel(document, backend, *, grid=None, stats=None, cache_root="data/runs",
          personas=None, embedder=None, max_workers=2, progress=None,
          allow_truncate=False) -> PanelResult
document_from_text, load_document          # re-exported for convenience
# Samples stratified personas from grid.panel_seed when `personas` is None; defaults the
# embedder to HashingEmbedder; deliberately does NOT default the backend, because
# "simulator or a live model" is the one choice with a real cost and a real meaning.

# cli.py
build_parser() -> argparse.ArgumentParser;  main(argv=None) -> int
# commands: estimate run resume report personas demo    (demo is additive)
# exit codes: 0 success | 1 runtime error | 2 refused (budget/--max-calls without --yes)
```

### 12.2 Glossary

| Term | Meaning here |
|---|---|
| **variant** | The document with exactly one sentence deleted, built by code. `baseline` = untouched. |
| **read** | One (persona, variant, repeat) triple → four rubric integers + one free-text objection. |
| **composite** | The plain mean of the four rubric item scores. The only scalar analysed. |
| **z-delta** | A read's composite, centred and scaled by *that persona's own* baseline mean and shrunk sd. |
| **mean_z_delta** | Panel mean of per-persona mean z-deltas for one sentence. **Positive = the sentence costs you.** |
| **effect** (ground truth) | The **opposite** sign: the sentence's contribution while present. Positive = helps. |
| **q-value** | Benjamini–Hochberg adjusted p. `significant` is `q <= alpha`, never anything else. |
| **Spearman-Brown** | The correction that projects a half-panel reliability back to full panel size: `2r/(1+r)`. |
| **persona_share** | Distinct personas with a read in a cluster ÷ distinct personas with any objection. |
| **run_id** | 12 hex chars of sha256(doc text sha, backend name, canonical grid json, schema version). |

### 12.3 Reference documents in this repo

- `products/thousand-readers/SPEC.md` — the build contract, 844 lines. Accurate but see §11.2.
- `products/thousand-readers/thousand_readers/types.py` — the normative datatype contract. Its
  module docstring is the shortest correct statement of the design.
- `products/thousand-readers/tests/fixtures/README.md` — the fixture design and the drift rules.
- `docs/FEATURES.md` — the product roadmap (Thousand Readers section starts at line 314).
- `docs/IDEAS.md` — earlier ideation.
