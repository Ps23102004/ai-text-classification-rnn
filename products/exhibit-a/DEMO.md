# Exhibit A -- demo transcript

This is the real, unedited output of one command, run offline in this
repository on 2026-08-22:

    cd products/exhibit-a
    python3 -m exhibit_a.cli demo --out ./demo-out

(equivalently `exhibit-a demo --out ./demo-out` after `pip install -e .`).
The command ingests the bundled 2,026-event synthetic corpus, retrieves,
judges, calibrates, clusters, renders the exhibit PDF, and then verifies its
own output against the store. Exit code: 0.

Two things to know before reading it:

- The demo's judge is `keyword-heuristic-v1`, a deterministic keyword
  heuristic, NOT a language model -- the transcript says so itself. Its
  precision is honest and mediocre (0.41): it selects 140 messages to be
  sure of catching the ~76 it estimates are relevant. A real local LLM via
  `--backend ollama` should judge far more precisely. The plumbing,
  statistics, hashing and verification below are exactly the production
  path.
- In real use a human hand-labels the 40 calibration messages
  interactively. The demo labels them from the corpus's bundled answer key
  so it can run unattended, and prints that disclosure.

## Verbatim output

```text
Exhibit A 0.1.0 -- demo run on the bundled corpus
==============================================================================
ingest  _chat.txt                         inserted   109  deduplicated 0
ingest  sharma-fam.txt                    inserted   959  deduplicated 0
ingest  archive.mbox                      inserted   409  deduplicated 0
ingest  sms_export.csv                    inserted   545  deduplicated 0
ingest  photos                            inserted     4  deduplicated 0
Store now holds 2026 event(s).

Issue: My landlord Dale has been ignoring the black mold in our bathroom at Unit 4B since April 2024. I reported it to him over text, then to Harborview Property Management by email. They sent someone who just wiped it down and it keeps coming back. I need every message where I told the landlord or the management company about the mold, everything they said back, the maintenance visit scheduling texts, and my texts with Marcus about it.

Retrieval: 400 candidate(s) out of 2026 total events (embedding backend: hashing-ngram-v1-d512, a deterministic offline hashing n-gram vectorizer -- a weaker stand-in for a real embedding model; see README).

JUDGING BACKEND: this demo scores relevance with 'keyword-heuristic-v1', a deterministic KEYWORD HEURISTIC -- NOT a language model. It counts word overlap between your issue description and each message; it has no understanding of meaning. Point --backend at a local Ollama model ('exhibit-a judge --backend ollama') for real judging.
Judged 516 message(s); 0 failure(s).

CALIBRATION: in real use, a human hand-labels these 40 sampled messages here, in the terminal, one at a time, with full thread context and no visibility into the model's score. This demo instead labels them from the bundled corpus's ground truth (tests/fixtures/corpus/ground_truth.json) so the whole pipeline runs unattended -- that is a demo shortcut, not something the real tool ever does on your archive.

CALIBRATION ON HAND LABELS
  Labeled sample: 40 message(s), 9 labeled relevant.
  Every figure below is estimated from that sample, weighted to undo the
  stratified sampling, and applies to the judged messages in this store.

PRECISION / RECALL CURVE
1.00 |**  *    *
     |
     |
     |            *
     |         *  *
     |            *
     |            *
     |            *               *
0.50 |                      *     *
     |            *
     |            *               *                           O
     |            *               *                           *
     |                                                        *
     |                                                        *
     |                                                        *
     |
0.00 |
     +---------------------------------------------------------
      0.00                     recall                      1.00

     y axis: precision   x axis: recall   *  sweep point   O  chosen threshold

THRESHOLD SWEEP
  threshold  precision     recall         F1
  ------------------------------------------
       0.00      0.147      1.000      0.256
       0.10      0.159      1.000      0.275
       0.20      0.204      1.000      0.340
       0.30      0.338      1.000      0.505
       0.34      0.406      1.000      0.578  <- chosen
       0.40      0.401      0.501      0.445
       0.50      0.481      0.393      0.433
       0.60      0.466      0.214      0.293
       0.70      0.750      0.214      0.333
       0.80      0.765      0.164      0.270
       0.90      1.000      0.000      0.000
       1.00      1.000      0.000      0.000

CHOSEN OPERATING POINT
  Threshold: 0.34
  Precision: 0.41   95% CI [0.17, 0.70]
  Recall:    1.00   95% CI [0.48, 1.00]
  Recall-first policy: chose the highest threshold (0.34) whose measured
  recall on the labeled sample (1.00) still meets the target recall of 0.90.
  Among the thresholds that meet that floor this is the one with the best
  precision (0.41). For evidence work, missing a relevant message (low
  recall) is worse than reviewing extra ones (low precision): an extra
  message costs you and your lawyer a few seconds of reading, while a
  missing one can lose the point it would have proved. Recall is measured on
  the labeled calibration sample only.

ESTIMATED RELEVANT MESSAGES MISSED AT THIS THRESHOLD
  Best estimate: 0 relevant message(s) were NOT selected at threshold 0.34 (95% interval 0 to 40).
  Out of an estimated 75.8 relevant messages among the 516 judged, about
  75.8 were selected (recall 1.00, 95% CI [0.48, 1.00]).
  A best estimate of 0 does NOT mean nothing was missed. It means no labeled
  relevant message fell below the threshold; the interval above is the
  honest range, and it is not zero.
  This is an estimate, not a count, and it covers only messages that were
  judged: it projects the labeled calibration sample onto the judged
  population using the sampling weights. It cannot count relevant messages
  that retrieval never surfaced, that the relevance pass failed on, or that
  were never ingested from any source. The interval carries the sampling
  uncertainty in recall and nothing else. Read it together with the coverage
  report.

==============================================================================
RESULT
==============================================================================
Ingested:            2026 event(s), 2022-09-05 .. 2025-08-10 span
Candidates retrieved: 400
Messages judged:      516
Incidents found:      49
Threshold chosen:     0.34  (Recall-first policy: chose the highest threshold (0.34) whose measured recall on the labeled sample (1.00) still meets the target recall of 0.90. Among the thresholds that meet that floor this is the one with the best precision (0.41). For evidence work, missing a relevant message (low recall) is worse than reviewing extra ones (low precision): an extra message costs you and your lawyer a few seconds of reading, while a missing one can lose the point it would have proved. Recall is measured on the labeled calibration sample only.)
Measured recall:      1.000 (95% CI 0.476-1.000) on 40 hand-labeled messages
Measured precision:   0.406 (95% CI 0.170-0.695)
Exhibit entries:      140
Coverage gaps found:  1
  gap: 2023-11-10 .. 2024-03-19 (130 days) -- the tool cannot know whether messages existed then
Wrote: demo-out/exhibit.pdf, exhibit.pdf.manifest.json, exhibit.txt, exhibit.json, coverage.json
Verification: PASS (140 entries checked, 0 failure(s))

This exhibit contains the messages selected by the process described in this manifest, at the stated relevance threshold, from the data actually ingested into the local store. It is NOT a statement that these are all of the relevant messages that exist, and it is NOT a statement that the ingested data is complete. Measured recall applies only to the labeled calibration sample. Consult the coverage report for date ranges in which the ingested sources contain no data at all.
```

## What to notice

- **The funnel:** 2,026 events -> 400 retrieval candidates -> 516 judged
  (neighbour promotion pulls in short context-dependent messages like
  "again?" that no retriever could surface alone) -> 140 selected at the
  calibrated threshold.
- **The calibration is the product.** The threshold 0.34 was not a magic
  constant: it came from a recall-first sweep over 40 labels, printed as a
  curve with confidence intervals. The headline number is the ESTIMATED
  RELEVANT MESSAGES MISSED block -- a best estimate of 0 with an honest
  interval of 0 to 40, and an explicit statement that 0 does not mean
  nothing was missed.
- **The coverage gap is found and disclosed:** the corpus deliberately
  contains no data in any source from 2023-11-12 to 2024-03-18; the report
  brackets it (2023-11-10 .. 2024-03-19, the last message before the hole
  to the first after) and says the tool cannot know whether messages
  existed then.
- **Verification is not a claim, it is a re-derivation:** `PASS (140
  entries checked)` means every quoted character in the exhibit was
  re-derived byte-for-byte from the event store and every content hash
  matched. Try it yourself: change one character anywhere in
  `demo-out/exhibit.pdf.manifest.json` and run
  `python3 -m exhibit_a.cli --data-dir demo-out/data verify --manifest demo-out/exhibit.pdf.manifest.json` -- it exits 1 and names the entry.
- **The final paragraph is mandatory.** The non-completeness statement is
  embedded verbatim in the manifest; the `Exhibit` type refuses to
  construct without it.

## Files the demo writes

    demo-out/exhibit.pdf                the numbered exhibit (cover page,
                                        incidents, verbatim bodies, hashes)
    demo-out/exhibit.pdf.manifest.json  the verification sidecar: exact
                                        bytes + sha256 per entry + pdf hash
    demo-out/exhibit.txt                plain-text rendering, same content
    demo-out/exhibit.json               machine-readable export
    demo-out/coverage.json              the coverage report
    demo-out/data/store.db              the event store (sqlite, chmod 600)
