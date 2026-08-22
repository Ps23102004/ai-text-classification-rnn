# Thousand Readers

Measures which sentence in a short document is costing you -- by deleting it and re-running a
simulated reader panel, then reporting the measured score change per sentence with a confidence
interval, an FDR-corrected q-value, and a reliability statistic for the whole run.

For the person about to send a cover letter, a grant abstract, a pitch email, a personal
statement, or a landing page: real feedback is slow, expensive, and n=1. This is fast, cheap,
n=32 -- and honest about what that n is made of.

## What this is not (read first)

**Thousand Readers measures what one language model, prompted to role-play readers, believes
about your document. Every number it reports describes the model's simulated panel, not real
people. It does not predict human behaviour, and no claim of human predictive validity is made
or implied.** Treat flagged sentences as leads to investigate with real readers, not as facts
about your audience. Every report opens with this disclaimer, verbatim, before any number; the
test suite fails if any shipped text makes the affirmative claim.

## Measurement by ablation, not introspection

Every AI writing-feedback tool asks the model to introspect -- "which sentence lost you?" --
which is among the least reliable things a language model does: the answer is a plausible
story about the model's own processing, not an observation of it. Thousand Readers never asks
that question. It measures, by intervention:

1. Segment the document into sentences with exact character spans.
2. Build one variant per sentence with exactly that sentence deleted (by code, never by a model).
3. Have every persona in a sampled panel read every variant several times, scoring a fixed
   four-item rubric (clarity, credibility, interest, intent to act; the analysed scalar is the
   composite).
4. Report, per sentence, the measured change in score when the sentence is removed.

That is causal attribution by ablation. The model is used as a Monte Carlo instrument -- a noisy
meter read many times under controlled conditions -- not as an oracle. The one place the product
asks the model to interpret rather than measure is the label on each objection cluster, and that
label is marked "model-proposed" everywhere it appears.

## The statistics, and why each piece is there

**Sampled personas, stratified.** Personas are sampled along five explicit axes (role,
seniority, skepticism, time pressure, domain familiarity -- 324 cells), not hand-written
characters. Sampling is stratified so every axis level's count is balanced to within one:
with 32 uniform draws, individual levels routinely land 5-vs-16, and the panel mean then
overweights whatever disposition was overdrawn.

**Per-persona z-scoring.** Each persona reads the unablated document 6 times; that baseline's
mean and (shrunken, floored) sd are that persona's personal scale. Every ablated read is
z-scored against its own persona's baseline, so a constitutionally harsh reader moves its own
centre, not the panel's estimates. Measured end to end: making one persona 1.5 raw points
harsher (its baseline mean drops 1.33 points on the 1-7 scale) shifts the panel's per-sentence
estimates by at most 0.048 z.

**Bootstrap CIs that resample personas, not reads.** Reads within a persona share that
persona's bias, sensitivity, and noise level -- they are repeated measurements of one reader,
not independent observations of the panel. Resampling individual reads would treat P x R
correlated reads as independent and shrink the interval toward zero as you buy more repeats;
resampling whole personas keeps each reader's reads together, so the interval reflects drawing
a new panel, which is the inference actually being made. The acceptance suite measures the
difference on real pipeline output: at 6 repeats per ablation, the honest persona-level
intervals are wider than the wrong read-level ones for every sentence (mean ratio 1.32), and
the gap grows with repeat count -- which is precisely the anti-conservative failure the wrong
unit produces.

**Benjamini-Hochberg FDR, always.** A 25-sentence document is 25 simultaneous hypothesis
tests. The pipeline computes a one-sample t-test per sentence over per-persona means (the
persona is the sampling unit there too), corrects all p-values with Benjamini-Hochberg, and
flags a sentence only when the corrected q-value clears alpha (default 0.05). There is no
field anywhere for "significant before correction"; the report states the correction in a
footnote. A tool that reports 25 uncorrected p-values and highlights the biggest one is doing
exactly the thing that makes this category untrustworthy.

**Split-half reliability first.** The report opens with a Spearman-Brown corrected split-half
reliability: the panel is split into halves 20 ways, each half's per-sentence effect profile is
correlated with the other's, the correlations are averaged in Fisher z space, and the average
is corrected once for the halved panel size. It answers the question that decides whether the
rest of the report deserves reading: would a different half of this same panel have ranked
your sentences the same way? Below 0.60 the report says, in words, that the instrument was
unstable and the per-sentence ranking should not be trusted; an all-zero-signal document is
supposed to land there, and the test suite checks that it does.

## The instrument is tested against known truth

The offline backend is not a mock -- it is a seeded generative simulator of a persona reading a
document, with ground truth built in: each sentence has a known true effect, each persona a
known bias, noise level, and sensitivity, and the simulated rubric score is a specified
function of those plus seeded noise. That makes the product's central claim falsifiable, and
the acceptance suite (`tests/test_recovery.py`) falsifies or confirms it on every run:

* **Recovery.** On three fixture documents with planted effects (three strong negatives, one
  positive, near-zero filler, and a -0.10 decoy each), the full pipeline flags exactly the
  planted sentences after FDR and nothing else. The estimated effect vector correlates with
  the simulator's known panel-specific truth at Pearson r = 0.980, 0.980, and 0.984.
* **Interval honesty.** Across 40 independently re-seeded 16-persona panels (320 nominal-95%
  bootstrap intervals), measured coverage of the known truth is 0.903, mean width 0.81 z. The
  shortfall from 95% is the textbook small-sample behaviour of the percentile bootstrap (the
  same estimator measured at 128 personas covers ~95%); it is measured and stated, not hidden.
* **Null honesty.** An all-zero ground truth yields zero flagged sentences, and the report
  labels its own reliability unstable. The tool does not invent villains.
* **Determinism.** Two runs of the same document, backend, grid, and seeds -- in fresh cache
  directories -- produce identical results, timing fields aside.

## Honest compute

The naive grid -- 400 personas x 30 sentences x 3 repeats over a 2k-token document -- is about
100,000 reads: weeks of CPU on a local model. Shipped defaults are sized for a single-page
document and a real machine:

    32 personas x (6 baseline repeats + 25 sentences x 2 ablated repeats) = 1,792 reads
    + 1 objection-cluster labeling call = 1,793 calls

On the 18-sentence cover-letter fixture that is 1,345 calls, an estimated ~1.4M prompt tokens,
and about 28 minutes of wall clock at 2.5 s/call with 2 calls in flight. Most of each prompt is
a prefix-cache hit: the read plan keeps each persona's reads contiguous and its preamble
byte-identical, so a server with prefix caching pays for the persona preamble and rubric block
(~473 tokens) once per persona, and only the variant text (~472 tokens) changes per read.

`thousand-readers estimate` prints exactly this arithmetic -- call count, token estimate, wall
clock, and the assumptions paragraph that lets you re-derive every number -- before anything
runs. `run` re-prints it and refuses to start past `--max-calls` (default 3000) without an
explicit `--yes`; a refused run makes no calls and creates no files. Every completed read is
appended to an on-disk cache immediately, so an interrupted run resumes losslessly with
`thousand-readers resume`, paying only for the missing reads.

## Install

Python 3.11+. Dependencies: numpy, scipy, jinja2 (plus pytest for the test suite). No torch,
no GPU, no model downloads.

    cd products/thousand-readers
    pip install -e .            # or: pip install -e ".[dev]" for pytest
    python -m pytest            # 179 tests, entirely offline, ~20 s

## Usage

    # 1. See what a run would cost. Makes zero model calls.
    thousand-readers estimate letter.txt

    # 2. Run against the offline simulator (the default backend).
    #    Without a ground-truth file the simulator plants only near-zero effects,
    #    so this exercises the full pipeline and reports honestly that it found
    #    little -- it cannot know what is wrong with your document.
    thousand-readers run letter.txt

    # 3. Inspect the sampled panel for a seed.
    thousand-readers personas --n 32 --seed 1234

    # 4. Re-render a finished run's report.
    thousand-readers report data/runs/<run_id>/result.json --html report.html

    # 5. Full demo on a bundled ground-truthed fixture (see DEMO.md for real output).
    thousand-readers demo --fixture cover_letter

Every command takes `--json` for machine-readable output on stdout. `run` writes
`result.json` and a fully self-contained `report.html` (inline CSS and SVG, system fonts,
no external requests, light and dark via `prefers-color-scheme`) into the run's cache
directory, and prints the terminal report.

Library use is one call:

    from thousand_readers.pipeline import run_panel, load_document
    from thousand_readers.backends import SimulatedBackend, synthetic_ground_truth

    doc = load_document("letter.txt")
    result = run_panel(doc, SimulatedBackend(synthetic_ground_truth(doc, seed=1234)))
    print(result.reliability.spearman_brown, [e.mean_z_delta for e in result.effects])

## Pointing it at Ollama

The measurements only mean something about *a model's beliefs* when a real model does the
reading. With [Ollama](https://ollama.com) running locally:

    ollama pull llama3.1:8b
    thousand-readers run letter.txt --backend ollama --model llama3.1:8b \
        --ollama-host http://localhost:11434

The Ollama backend sends each persona's preamble as a byte-identical first message (prefix-
cache friendly), requests strict JSON via Ollama's structured-output `format`, passes the
per-read seed through, clamps returned scores to the rubric scales, and retries malformed
replies before failing loudly. A failed run keeps everything completed in the cache;
`resume` continues it. Expect the estimate's wall-clock number to be real: about half an
hour for a one-page document on a typical 8B model at default settings. `--concurrency`
raises the number of calls in flight if your server can take it.

## Validity and limitations

Plainly: **this instrument measures what a model believes readers do, and nothing else.**

* The panel is a language model role-playing 32 dispositions. Its scores are the model's
  simulated judgments; their agreement with any real audience is unknown and is not measured
  by this tool. Nothing in the report -- not the CIs, not the q-values, not the reliability
  statistic -- speaks to external validity. They quantify precision and stability *of the
  simulated measurement*, which is necessary for it to mean anything, and nothing more.
* The statistics bound the instrument's noise honestly, and that is all: measured CI coverage
  at the default panel size is ~90% for nominal 95% intervals (small-sample percentile
  bootstrap); reliability below 0.60 means the run cannot even rank sentences reproducibly.
* Model biases are panel biases. Whatever a model systematically rewards -- fluency, length,
  hedging, familiar phrasing -- is baked into every simulated read, is shared across the whole
  panel, and does not shrink with panel size, repeats, or any statistic in this product.
  z-scoring removes each persona's level, not the model's taste.
* Ablation measures one sentence at a time against the intact rest. Sentences that are
  redundant with each other can each measure as cheap to remove even though removing both
  would hurt; interaction effects are outside the design.
* The offline simulator is a test instrument, not a critic. Run against `--backend simulated`
  without a ground-truth file, it plants only near-zero effects: it proves the pipeline works
  end to end on your document; it cannot know what is wrong with your writing.
* Scope: short-form edited prose with conventional punctuation (letters, abstracts, pitch
  emails), up to 25 sentences by default. The segmenter is rule-based and pinned by fixture
  tests; it is not built for dialogue, code, or long-form documents.

The honest use: run it, read the reliability number, look at the two or three sentences whose
corrected q-values survived, and test those cuts on people whose behaviour actually matters
to you.

## Layout

    thousand_readers/types.py    the contract: every datatype, protocol, and sign convention
    thousand_readers/pipeline.py one-call entry point: document -> PanelResult
    thousand_readers/personas/   axis definitions, stratified sampling, prompt rendering   (M1)
    thousand_readers/document/   sentence segmentation, ablation variants                  (M2)
    thousand_readers/backends/   Ollama backend + seeded ground-truth simulator; embeddings (M3)
    thousand_readers/panel/      grid scheduler, cost estimator, resumable read cache      (M4)
    thousand_readers/stats/      z-scoring, persona bootstrap, BH-FDR, split-half reliability (M5)
    thousand_readers/objections/ embed + cluster free-text objections                      (M6)
    thousand_readers/report/     self-contained HTML + terminal report                     (M7)
    thousand_readers/cli.py      estimate / run / resume / report / personas / demo        (M8)
    tests/fixtures/              3 documents + ground-truth effects JSON (normative segmentation)
    tests/test_recovery.py       the acceptance suite: recovery, coverage, neutralization
    data/runs/                   read caches, result.json, report.html per run

`SPEC.md` is the build contract (module APIs, algorithms, and per-module test plans);
`DEMO.md` is a real captured session.
