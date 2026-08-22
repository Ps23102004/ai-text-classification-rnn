# Thousand Readers

Measures which sentence in a short document is costing you -- by deleting it and re-running a
simulated reader panel, then reporting the measured score change per sentence with a confidence
interval.

## What this is not

**This tool measures what one language model, prompted to role-play readers, believes about your
document. Its numbers describe the model's simulated panel, not real people. It does not predict
human behaviour and makes no claim of human predictive validity.** Treat flagged sentences as
leads to investigate, not facts about your audience. Every report repeats this disclaimer.

## Why it might still be useful

Every AI writing-feedback tool asks the model to introspect ("which sentence lost you?"), which is
the least reliable thing a language model does. Thousand Readers never asks. It measures, by
intervention: it re-runs a whole persona panel on variants of the document with each sentence
deleted, and reports the score delta per sentence. Causal attribution by ablation, not self-report.

The rigour is the product:

- Personas are sampled along explicit axes (role, seniority, skepticism, time pressure, domain
  familiarity), stratified for marginal balance -- not hand-written characters.
- Every read is z-scored against that persona's own unablated baseline, so a constitutionally
  harsh persona cannot skew the panel.
- Every reported delta carries a bootstrap confidence interval (resampling personas, the correct
  unit, because reads within a persona are correlated).
- 25 sentences are 25 simultaneous hypothesis tests, so Benjamini-Hochberg FDR correction is
  mandatory and visible: a sentence is flagged only if its corrected q-value clears the threshold.
- The report opens with a split-half reliability statistic (Spearman-Brown corrected), so you know
  whether the instrument was stable before you trust any single number.

## Honest compute

The naive grid (400 personas x 30 sentences x 3 repeats) is ~100,000 reads -- weeks of CPU. The
shipped default is a single-page document, <= 25 sentences, 32 personas, 2 repeats per ablation
plus 6 baseline repeats per persona: about 1,800 short reads, prefix-cache friendly (the persona
preamble is a stable prefix). `thousand-readers estimate` prints the real call count and estimated
wall clock before anything runs, and `run` refuses to start past a configurable budget without
explicit confirmation.

## Planned CLI (see SPEC.md)

    thousand-readers estimate letter.txt            # call count + wall clock, no calls made
    thousand-readers run letter.txt --backend ollama --model llama3.1:8b
    thousand-readers resume letter.txt              # picks up an interrupted run from cache
    thousand-readers report data/runs/<id>/result.json
    thousand-readers personas --n 32 --seed 7       # inspect the sampled panel

Every command takes `--json`. The offline `simulated` backend (the default) is a seeded generative
simulator with built-in ground truth; the entire test suite runs against it, including tests that
the pipeline recovers known sentence effects within its stated confidence intervals.

## Status

Architecture commit: package skeleton, complete type contract (`thousand_readers/types.py`),
module spec with per-module test plans (`SPEC.md`), and ground-truthed test fixtures. Modules
M1-M8 are specified but not yet implemented; `tests/test_skeleton.py` passes.

## Layout

    thousand_readers/types.py    the contract: every datatype, protocol, and sign convention
    thousand_readers/personas/   axis definitions, stratified sampling, prompt rendering   (M1)
    thousand_readers/document/   sentence segmentation, ablation variants                  (M2)
    thousand_readers/backends/   LlmBackend: Ollama + seeded simulator; embeddings         (M3)
    thousand_readers/panel/      grid scheduler, cost estimator, resumable read cache      (M4)
    thousand_readers/stats/      z-scoring, cluster bootstrap, BH-FDR, reliability         (M5)
    thousand_readers/objections/ embed + cluster free-text objections                      (M6)
    thousand_readers/report/     self-contained HTML + terminal report                     (M7)
    thousand_readers/cli.py      estimate / run / resume / report / personas               (M8)
    tests/fixtures/              3 documents + ground-truth effects JSON (normative segmentation)
    data/runs/                   default location for read caches and results
