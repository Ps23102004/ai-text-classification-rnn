# DEMO -- Thousand Readers, run for real

Everything below is the verbatim output of the commands shown, executed in this repository
with the offline seeded simulator backend (no network, no GPU, no model weights). The
simulator has known ground truth planted in the fixture documents, which is what makes this
demo checkable: you can see whether the instrument found what is actually there.

Honesty note, before any number: this tool measures what a language model, prompted to
role-play readers, believes about a document. Nothing below is a prediction of real human
behaviour, and every report says so in its own first section.

## 1. The cost estimate comes first, and it is arithmetic, not vibes

`thousand-readers estimate` makes zero model calls. Every number in it can be re-derived by
hand from the assumptions paragraph it prints. On a real Ollama backend these would be your
actual calls and your actual half hour; on the simulator the same grid runs in about a second.

```console
$ thousand-readers estimate tests/fixtures/cover_letter.txt
Cost estimate for 'cover_letter' (18 sentences, 32 personas, panel_seed=1234):
  calls:              1345
  prompt tokens:      1323840
  completion tokens:  120960
  total tokens:       1444800
  wall clock:         0:28:02 (1682s)

1345 model calls total: 1344 persona reads (32 personas x (6 baseline repeats + 18 measured
sentences x 2 ablated repeats)) plus 1 objection-cluster labeling call. Tokens are estimated as
ceil(chars / 4): each read's prompt is 318 tokens (persona preamble, ~1272 chars) + 155 tokens
(fixed rubric instructions, ~620 chars) + ~472 tokens (mean document-variant text actually
scheduled, ~1887 chars) + 40 tokens (JSON-schema/formatting overhead); completion is a fixed 90
tokens per read (four rubric integers plus a one-sentence objection, as JSON). Of each read's
prompt, the 473-token persona preamble and rubric block are byte-identical across every read by
that persona (SPEC.md M3) and are expected to be prefix-cache hits after that persona's first
read; only the ~472-token variant text changes per read. Wall clock assumes concurrency=2 (that
many reads in flight at once) and 2.5s latency per call: ceil(1345 / 2) * 2.5s = 1682s (~28.0
min).
```

## 2. The budget gate refuses before it spends

`run` re-prints the estimate, then refuses past `--max-calls` unless you confirm. A refused
run creates no run directory and makes no calls (exit code 2).

```console
$ thousand-readers run tests/fixtures/cover_letter.txt \
    --ground-truth tests/fixtures/cover_letter.effects.json --max-calls 100
[... cost estimate as above, then:]
1344 new reads (0 cache hits of 1344 planned reads) plus 1 objection-labeling call = 1345 new model call(s) for this invocation.
thousand-readers run: refusing to proceed -- this invocation would make 1345 new model calls, which exceeds --max-calls=100. Pass --yes to confirm, raise --max-calls, or shrink the grid (--personas/--max-sentences/--baseline-repeats/--ablated-repeats).
$ echo $?
2
```

## 3. The full run, and the full report

`--yes` confirms. The cover letter fixture has three planted strong negatives (sentence 4:
salary demands, effect -0.9; sentence 8: desperation, -0.8; sentence 12: arrogance, -0.7),
one planted positive (sentence 2: the $1.2M results sentence, +0.5), one -0.10 decoy
(sentence 10) that must NOT be flagged, and thirteen near-zero sentences. Watch what
survives FDR correction.

Progress goes to stderr:

```console
$ thousand-readers run tests/fixtures/cover_letter.txt \
    --ground-truth tests/fixtures/cover_letter.effects.json --yes
1344 new reads (0 cache hits of 1344 planned reads) plus 1 objection-labeling call = 1345 new model call(s) for this invocation.
progress: 25/1344 reads done (0 were cache hits)
progress: 50/1344 reads done (0 were cache hits)
[... progress every 25 reads ...]
progress: 1325/1344 reads done (0 were cache hits)
progress: 1344/1344 reads done (0 were cache hits)
```

Stdout -- the estimate again, then the complete terminal report, verbatim:

```text
Cost estimate for 'cover_letter' (18 sentences, 32 personas, panel_seed=1234):
  calls:              1345
  prompt tokens:      1323840
  completion tokens:  120960
  total tokens:       1444800
  wall clock:         0:28:02 (1682s)

1345 model calls total: 1344 persona reads (32 personas x (6 baseline repeats + 18 measured
sentences x 2 ablated repeats)) plus 1 objection-cluster labeling call. Tokens are estimated as
ceil(chars / 4): each read's prompt is 318 tokens (persona preamble, ~1272 chars) + 155 tokens
(fixed rubric instructions, ~620 chars) + ~472 tokens (mean document-variant text actually
scheduled, ~1887 chars) + 40 tokens (JSON-schema/formatting overhead); completion is a fixed 90
tokens per read (four rubric integers plus a one-sentence objection, as JSON). Of each read's
prompt, the 473-token persona preamble and rubric block are byte-identical across every read by
that persona (SPEC.md M3) and are expected to be prefix-cache hits after that persona's first
read; only the ~472-token variant text changes per read. Wall clock assumes concurrency=2 (that
many reads in flight at once) and 2.5s latency per call: ceil(1345 / 2) * 2.5s = 1682s (~28.0
min).
====================================================================================================
THOUSAND READERS -- sentence-level ablation measurement
document: cover_letter
run 0216aaecabd5  |  32 sampled personas  |  18 of 18 sentences measured  |  1345 reads made
====================================================================================================

WHAT THIS MEASURES
------------------
Thousand Readers measures what one language model, prompted to role-play readers, believes about
your document. Every number in this report describes the model's simulated panel, not real people.
It does not predict human behaviour, and no claim of human predictive validity is made or implied.
Treat flagged sentences as leads to investigate with real readers, not as facts about your audience.

1. PANEL RELIABILITY
--------------------
Was the instrument stable? Two independent halves of the panel ranked the same sentences. If they
disagree, nothing below is worth reading.

  Spearman-Brown corrected split-half reliability: 0.949  --  stable instrument
  0.0 [--------------------------------------|------------|--------X---] 1.0
                                           0.60         0.80

  Two independent halves of the panel ranked the sentences the same way. The ordering below is
  reproducible at this panel size.

  spearman-brown ...... 0.949
  mean split-half r ... 0.903
  splits averaged ..... 20

  method: Split-half reliability over 20 random splits of the 32 personas into halves of 16 and 16.
  Each half's mean z-delta per sentence forms a vector over the 18 measured sentences; the two
  vectors are correlated with Pearson r, the split correlations are averaged as Fisher z, and the
  average is corrected back to full panel size once with the Spearman-Brown formula 2r/(1+r). Splits
  are deterministic given the stats seed.
  This statistic is an average over the splits of one panel, not an estimate of a population
  quantity, so it is reported without an interval. Every sentence-level number below carries one.

2. ABLATION MAP -- score change when removed (z)
------------------------------------------------
Each sentence was deleted and the whole panel re-read the document. Positive means the panel scored
the document HIGHER without the sentence, so the sentence is costing you. Negative means removing it
hurt, so it is helping.
Intervals are 95% percentile bootstrap intervals resampling whole personas. A sentence whose
interval spans zero has not been shown to do anything.
Marks: ** q <= 0.01, * q <= 0.05, '.' did NOT survive FDR correction and is not a finding. 4 of 18
sentences survived. Bars are '#' scaled to the largest measured change (1.30 z), centred on zero.

   idx    delta        95% CI               q  fdr  -1.30                  |                  +1.30
   ---  -------  ------------------  --------  ---  ------------------------------------------------
     4   +1.304  [  1.005,   1.605]   <0.0001  **                          |#######################
        "Before I go further, I should state that I expect a starting salary of at least $145,000,
        four weeks of vacation, and a signing bonus, all of which I consider non-negotiable."

     8   +1.232  [  0.951,   1.527]   <0.0001  **                          |######################
        "To be candid, my current role has become a dead end, and I am desperate to get out before
        the next reorganization lands."

    12   +1.046  [  0.733,   1.374]   <0.0001  **                          |##################
        "Frankly, I expect I would be operating at a level above most of your current engineers
        within a month of starting."

    10   +0.237  [ -0.027,   0.493]    0.2731  .                           |####
        "I am a passionate self-starter who thinks outside the box and gives 110% every day."

     5   +0.127  [ -0.138,   0.396]    0.5770  .                           |##
        "Your team's work on real-time claims processing caught my attention because I have spent
        six years solving similar problems at smaller scale."

    15   +0.074  [ -0.209,   0.364]    0.9266  .                           |#
        "Thank you for considering my application."

    14   +0.062  [ -0.248,   0.371]    0.9718  .                           |#
        "I am available to interview any weekday after 3 p.m. and could start four weeks after an
        offer."

     3   +0.006  [ -0.218,   0.233]    0.9886  .                           |
        "I led the four-person team that kept that system above 99.9% uptime through two major cloud
        migrations."

     9   -0.002  [ -0.321,   0.337]    0.9886  .                           |
        "I also mentor two junior engineers, e.g. running weekly design reviews and pairing
        sessions, which I would be glad to continue here."

    13   -0.011  [ -0.230,   0.218]    0.9886  .                           |
        "I hold a B.S. in computer science from Rutgers and completed my M.S. part time while
        working full time."

     0   -0.032  [ -0.344,   0.268]    0.9886  .                          #|
        "Dear Dr. Chen,"

    17   -0.036  [ -0.331,   0.281]    0.9886  .                          #|
        "Sincerely, Priya Nair"

     7   -0.134  [ -0.376,   0.124]    0.5609  .                         ##|
        "My day-to-day toolkit is Python, Spark, Airflow, and dbt, and I am comfortable owning
        infrastructure as code."

    16   -0.203  [ -0.474,   0.099]    0.3746  .                       ####|
        "I would welcome the chance to walk your team through the claims pipeline design in detail."

     6   -0.216  [ -0.473,   0.050]    0.2999  .                       ####|
        "I have read the engineering posts by Dr. Okafor and the U.S. interoperability white paper
        your group published, and the architectural choices align with how I like to build."

    11   -0.223  [ -0.576,   0.118]    0.4089  .                       ####|
        "In my last performance review, my director wrote, "This pipeline is the most reliable
        system our department runs.""

     1   -0.239  [ -0.519,   0.043]    0.2999  .                       ####|
        "I am writing to apply for the Senior Data Engineer opening on your platform team, which I
        saw posted on your careers page last week."

     2   -0.697  [ -1.033,  -0.359]    0.0015  **              ############|
        "At Meridian Health I designed the ingestion pipeline that consolidated 14 hospital data
        feeds, cut nightly processing from 11 hours to 90 minutes, and saved the company $1.2M in
        annual vendor costs."

q-values are Benjamini-Hochberg adjusted across all 18 sentences; sentences are flagged only on
corrected q <= 0.05. 18 sentences means 18 simultaneous tests, so an uncorrected p-value here would
be meaningless.

3. OBJECTION CLUSTERS
---------------------
Free-text objections from every read, clustered by wording and ranked by persona share. Cluster
labels are the one place this product asks the model to interpret rather than measure, and every
label below is model-proposed.

  #1  salary_demand  (model-proposed label)
      100% of objecting personas (32 of 32), 95% CI [89.3%, 100.0%]  |  648 reads
      "Leading with salary demands and vacation terms upfront reads as entitled."
      "I stopped at the salary demands; naming vacation terms upfront is premature."
      "The salary and vacation demands stated upfront put me off completely."

  #2  desperation  (model-proposed label)
      100% of objecting personas (32 of 32), 95% CI [89.3%, 100.0%]  |  412 reads
      "Sounding desperate to escape a dead end job made me doubt the motivation."
      "The desperate tone about escaping a dead end role undercut everything else."
      "I read desperation there: a dead end role and an urge to escape, not to join us."

  #3  arrogance  (model-proposed label)
      100% of objecting personas (32 of 32), 95% CI [89.3%, 100.0%]  |  284 reads
      "Claiming to be operating above the current engineers is arrogant."
      "That arrogant line about operating above the current engineers was condescending."
      "The arrogant comparison, ranking themselves above the current engineers, landed badly."

4. RUN MANIFEST
---------------
  run id ................. 0216aaecabd5
  document ............... cover_letter (sha256 da76155528759943)
  backend ................ simulated
  model .................. simulated
  grid ................... 32 personas x (6 baseline + 18 x 2 ablated) reads, max_sentences 25
  calls planned .......... 1345
  calls made ............. 1345
  cache hits ............. 0
  panel seed ............. 1234
  stats seed ............. 7
  bootstrap draws ........ 2000
  reliability splits ..... 20
  alpha (FDR) ............ 0.05
  sd floor / shrink k .... 0.25 / 4
  rubric items ........... clarity, credibility, interest, intent_to_act
  personas / baselines ... 32 / 32
  sentences measured ..... 18 of 18
  dropped sentences ...... none
  started at ............. 2026-08-22T03:08:46.950433+00:00
  duration ............... 0.39 s
  schema version ......... 1
```

What to check against the planted truth:

* Flagged after Benjamini-Hochberg: exactly sentences 4, 8, 12 (positive delta: the panel
  scored the document better without them) and sentence 2 (negative delta: removing the
  strongest results sentence hurt). Four findings, four plants, zero false positives.
* The -0.10 decoy (sentence 10) shows a small positive delta whose interval spans zero and
  q = 0.27: correctly NOT a finding. Fifteen of eighteen intervals span zero and say so.
* The report opens with the disclaimer and the split-half reliability (0.949, "stable
  instrument") before any per-sentence number.
* The objection clusters recover the three planted complaint families, ranked by the share
  of personas voicing them, and every cluster label is marked model-proposed -- the one
  model-interpreted string in the product.

## 4. Resume is free: the cache is the run

Running the same document, backend and grid again finds every read on disk. Only the single
objection-labeling call (which has no cache key) is repeated.

```console
$ thousand-readers resume tests/fixtures/cover_letter.txt \
    --ground-truth tests/fixtures/cover_letter.effects.json --yes
0 new reads (1344 cache hits of 1344 planned reads) plus 1 objection-labeling call = 1 new model call(s) for this invocation.
[... identical report re-rendered from cached reads ...]
```

## 5. Re-render anytime; the HTML report is self-contained

```console
$ thousand-readers report data/runs/0216aaecabd5/result.json --html report.html
```

`report.html` (46,970 bytes for this run) was checked mechanically: it parses with balanced
tags; contains no `http://`, `https://`, or protocol-relative URL anywhere; no `<script>`,
no `<link>`, no `<img>`, no `@import`, no webfonts -- CSS and the CI error-bar SVGs are
inline, the font stack is the system stack, and it renders in light and dark via
`prefers-color-scheme`. The validity disclaimer appears verbatim in a banner before any
number, and re-rendering from `result.json` reproduces the file byte for byte.

## 6. The panel is sampled, not hand-written

```console
$ thousand-readers personas --n 8 --seed 1234
Note: Thousand Readers measures what one language model, prompted to role-play readers, believes about your document. Every number in this report describes the model's simulated panel, not real people. It does not predict human behaviour, and no claim of human predictive validity is made or implied. Treat flagged sentences as leads to investigate with real readers, not as facts about your audience.

p00-e0762a79  domain_familiarity=novice role=domain_expert seniority=junior skepticism=skeptical time_pressure=rushed
p01-e5de4069  domain_familiarity=familiar role=generalist seniority=senior skepticism=trusting time_pressure=unhurried
p02-8988de71  domain_familiarity=expert role=generalist seniority=junior skepticism=neutral time_pressure=rushed
p03-33534cfd  domain_familiarity=novice role=gatekeeper seniority=senior skepticism=skeptical time_pressure=steady
p04-9480c10a  domain_familiarity=expert role=decision_maker seniority=mid skepticism=trusting time_pressure=steady
p05-91736f5a  domain_familiarity=novice role=decision_maker seniority=junior skepticism=trusting time_pressure=steady
p06-3f21f0eb  domain_familiarity=familiar role=domain_expert seniority=mid skepticism=neutral time_pressure=rushed
p07-b5a2d6be  domain_familiarity=familiar role=gatekeeper seniority=mid skepticism=neutral time_pressure=unhurried

axis marginals over 8 personas:
  role: gatekeeper=2, decision_maker=2, domain_expert=2, generalist=2
  seniority: junior=3, mid=3, senior=2
  skepticism: trusting=3, neutral=3, skeptical=2
  time_pressure: rushed=3, steady=3, unhurried=2
  domain_familiarity: novice=3, familiar=3, expert=2
```

Every axis marginal is balanced to within one persona (stratified sampling), so no
disposition is overrepresented by luck of the draw.

## 7. One-command demo

`thousand-readers demo` runs a bundled fixture end to end with the simulator and leads with
the headline numbers:

```console
$ thousand-readers demo --fixture cold_pitch

========================================================================
THOUSAND READERS -- DEMO RESULT
========================================================================
Thousand Readers measures what one language model, prompted to role-play readers, believes about
your document. Every number in this report describes the model's simulated panel, not real
people. It does not predict human behaviour, and no claim of human predictive validity is made
or implied. Treat flagged sentences as leads to investigate with real readers, not as facts
about your audience.

Reliability (Spearman-Brown split-half): 0.95 over 20 splits.
Sentences measured: 14. Flagged significant after Benjamini-Hochberg FDR correction (q <= 0.05): 4.

Single costliest sentence (score change when removed, z=+1.55, 95% CI [+1.22, +1.92], q=0.0000):
  "Our AI-powered synergy platform leverages best-in-class paradigms to unlock frictionless value creation at scale."

Full ablation map, reliability detail and objection clusters below.
========================================================================
[... full report follows ...]
```

## Numbers behind this demo

From the integration acceptance suite (`tests/test_recovery.py`), which runs this same
pipeline against the simulator's known ground truth:

* Recovery: estimated per-sentence effects correlate with the known truth at Pearson
  r = 0.980 (cover_letter), 0.980 (grant_abstract), 0.984 (cold_pitch) at the pinned seeds.
* Interval honesty: across 40 independently re-seeded 16-persona panels (320 nominal-95%
  bootstrap CIs), measured coverage of the known truth is 0.903 with mean width 0.81 z --
  the small-sample percentile-bootstrap shortfall is real, measured, and stated, not hidden.
* A persona made 1.5 raw points harsher moves its own baseline by 1.33 points and the
  panel's effect estimates by at most 0.048 z (r = 0.9986 between estimate vectors).
* An all-zero ground truth produces zero flagged sentences, and the report calls its own
  reliability unstable -- the tool does not invent villains.
