# BUILD-PLAN — the master handoff

**Written 2026-08-22. Every number below was produced by running the command on this machine
on that day, not remembered.** Where something does not work, it says so in those words.
Where a number was measured by another document and not re-measured by me, it says so.

You are reading this because you are continuing three local-first AI products alone, with no
AI agent, possibly months from now, possibly on a different machine. This is the first thing
to open. It is a map, not a tutorial: it tells you what is true, what is broken, what is
deliberate, and what to do next. The four documents in `docs/plans/` carry the detail.

---

## 0. READ THIS BEFORE YOU DO ANYTHING ELSE

### 0.1 There is 730 KB of uncommitted work in this tree

`git status --porcelain`, run 2026-08-22:

```
?? docs/plans/frontends.md                       141,868 bytes
?? docs/plans/glass.md                            76,970 bytes
?? products/shared/glass/components-lab.html      25,407 bytes
?? products/shared/glass/css/components.css       48,809 bytes
?? products/shared/glass/css/data.css             79,113 bytes
?? products/shared/glass/data-gallery.html        14,541 bytes
?? products/shared/glass/gallery.html            239,373 bytes
?? products/shared/glass/js/components.js         32,879 bytes
?? products/shared/glass/js/data.js               71,346 bytes
                                          TOTAL  730,306 bytes
```

`git rev-list --left-right --count origin/claude/local-llm-product-ideas-wnpw40...HEAD` returns
`0 0` — the branch is in sync with the remote, which means **none of the nine files above exist
on GitHub.** They are the entire component layer and the entire data-display layer of the design
system, the three lab/harness pages, and two of the four continuation plans. If this container is
discarded, or you clone fresh from `origin`, all of it is gone.

```bash
cd /home/user/ai-text-classification-rnn
git add docs/plans products/shared/glass
git commit -m "Glass component and data layers; frontends and glass continuation plans"
git push
```

Do that first. Everything else in this document assumes those files exist.

### 0.2 The tree was moving while these documents were written

A parallel session was actively writing files during the hours these five documents were
produced. Consequences you will meet:

- `gallery.html` was 70,795 bytes when `docs/plans/glass.md` was written at 03:37 and 239,373
  bytes forty minutes later. `docs/plans/glass.md` §1.2 says `gallery.html` **does not exist**.
  It does. That entry is stale; the rest of glass.md's measurements (tokens, material, motion,
  the lens) predate the churn and stand.
- `docs/plans/thousand-readers.md` §1.1 reports **165 passed** and §1.2 says
  `tests/test_recovery.py` **DOES NOT EXIST**. The suite is now **179 passed** and
  `tests/test_recovery.py` is 14 tests of it.
- `docs/plans/thousand-readers.md` §1.2 says the README is "stale and in one place wrong". It
  has since been rewritten and is now accurate.
- Both `docs/plans/exhibit-a.md` §7 item 1 and `docs/plans/thousand-readers.md` §10 item 8 say
  CI runs `mailroom` only and installs the `[test]` extra. **Both are stale.**
  `.github/workflows/tests.yml` runs all three products in its matrix and installs
  `-e ".[dev]"`, which is the extra all three `pyproject.toml` files actually declare. There is
  nothing to fix; do not "fix" it.

**The rule for reading all five documents:** where a plan and the code disagree, the code is
right. Re-run the command. Then correct the document, because the next person to open it is
also you.

---

## 1. STATUS AT HANDOFF

All test numbers below were produced by me on 2026-08-22 with:

```bash
cd products/<product> && python -m pytest -p no:cacheprovider --no-header -o addopts="" -q
```

### 1.1 The four components

| Component | Tests | Wall clock | State | The honest version |
|---|---:|---:|---|---|
| **mailroom** | **624 passed**, 0 failed, 1 warning | 5.80 s | **Complete** | The only product that is finished. CLI, pipeline, archive, ICS export, and a 5-route FastAPI web app all work. Never run against a live Ollama. No scanned-PDF rasterization; no real translation (argostranslate absent); registry is a 49-sender snapshot. |
| **exhibit-a** | **221 passed**, 0 failed | 37.69 s | **Substantially built; plumbing correct, judge weak** | All eight modules (M1–M8) built, `demo` produces a hash-verifying PDF end to end. **Selection quality is poor with the offline stand-ins:** the demo selects 140 messages where the truth is 43 (precision 0.293, recall 0.953) and reports 49 incidents where the truth is 9. Two full end-to-end code paths exist (`cli.cmd_demo` and `pipeline.run_case`) and nothing keeps them agreeing. |
| **thousand-readers** | **179 passed**, 0 failed | 18.19 s | **Substantially built; two real defects shipping** | All eight modules plus a `pipeline.run_panel` facade and a 14-test acceptance suite (`tests/test_recovery.py`) that proves the instrument recovers planted effects at r ≥ 0.95. Two arithmetic defects are live and no test catches either — see §1.3. Never run against a live Ollama. |
| **shared/glass** | **21 node tests passed**, 0 failed | 0.33 s | **Partially built; not used by anything** | `tokens.css` (1,174 ln), `material.css` (829), `motion.css` (613), `components.css` (1,433), `data.css`, and six JS modules all render. `css/base.css` does not exist. The refraction lens is measurably broken (§1.3). **No product loads a single byte of it.** `grep -rn glass products/mailroom products/exhibit-a products/thousand-readers` returns nothing. |

**Total: 1,024 Python tests + 21 Node tests. All green.**

### 1.2 Verification commands that pass right now

```bash
# Python — all three, back to back, ~62 s total
for p in mailroom exhibit-a thousand-readers; do
  (cd products/$p && python -m pytest -q)
done
# 624 passed / 221 passed / 179 passed

# Glass — node 22 is on this box; no npm, no package.json, no dependencies
cd products/shared/glass
node js/spring.test.js      # 21 tests, 21 pass, 0 fail
node js/spring.js --check   # "16 declaration(s) checked, 0 drifted."  exit 0
python3 scripts/gen_filters.py /tmp/x.svg && diff /tmp/x.svg svg/filters.svg   # empty
python3 scripts/spring.py ; python3 scripts/color2.py
python3 scripts/glass2.py  ; python3 scripts/lens.py      # all exit 0
```

`scripts/gen_filters.py` **with no argument writes `filters.svg` into the current working
directory**. Always pass the output path.

### 1.3 What is broken RIGHT NOW

Six items. The first four I reproduced myself today; the last two are measured in
`docs/plans/glass.md` and I did not re-measure them (no browser run in this pass).

---

**B1 — Thousand Readers reports a negative call count on every resume.** *(reproduced)*

`thousand_readers/panel/runner.py`, the `done` counter is initialised to 0 and only advanced
past the cache hits when a `progress` callback was supplied:

```python
done = 0
if progress is not None:            # the guard is on the wrong thing
    for _ in range(n_cache_hits):
        done += 1
        progress(done, total, n_cache_hits)
...
n_calls_made_reads = done - n_cache_hits
```

Reproduced today through the documented library entry point `thousand_readers.pipeline.run_panel`
(4 personas, cold_pitch, `max_sentences=6`, same cache dir twice):

```
cold  : made  33  hits  0  planned 33
resume: made -31  hits 32  planned 33        <-- should be made 1
```

The CLI always passes a progress callback (`cli.py:329`) so this is invisible from the command
line. **`pipeline.run_panel` defaults `progress=None`, so every library caller who uses the
documented entry point hits it**, and `manifest.json` on disk records the lie permanently.

Fix (one line, `runner.py`):

```python
done = n_cache_hits
if progress is not None:
    for i in range(1, n_cache_hits + 1):
        progress(i, total, n_cache_hits)
```

Regression test to add — `tests/test_m4_panel.py`; note that the existing
`test_resume_makes_only_missing_calls` cannot catch this because its `_stable()` helper *pops*
`n_calls_made` and `n_cache_hits` out of the manifest before comparing:

```python
def test_manifest_call_counts_are_correct_without_a_progress_callback(tmp_path):
    # run twice into the same cache_root with progress=None
    assert second.manifest.n_cache_hits  == total_reads
    assert second.manifest.n_calls_made  == 1                 # the labeling call
    assert second.manifest.n_calls_planned == total_reads + 1
```

Detail: `docs/plans/thousand-readers.md` §5.1.

---

**B2 — Thousand Readers' cost estimator understates prompt tokens by 1.82×.** *(reproduced)*

`thousand_readers/panel/cost.py:29` declares `RUBRIC_BLOCK_CHARS: int = 620`. Measured today:

```python
len(build_rubric_instructions(DEFAULT_RUBRIC))   # backends/ollama.py:77
# declared 620   actual 1130   ratio 1.82
```

That is 128 missing tokens per read; on the shipped 1,792-read grid, ~229,000 unaccounted prompt
tokens. `cost.py`'s other default, `persona_prompt_chars=700`, is against a real mean of 1,271.6
chars — the CLI measures the real personas and passes the true value (`cli.py:200
_avg_persona_prompt_chars`) so the CLI is fine, but any library caller using the default is 1.8×
light there too.

This matters more than a rounding error would, because *the estimator is the product's headline
promise*: "we tell you the real number before you spend it."

Fix, either shape (M4 may import M3; `SPEC.md` §0.8 build order allows it):

```python
# compute it
from thousand_readers.backends.ollama import build_rubric_instructions
from thousand_readers.types import DEFAULT_RUBRIC
RUBRIC_BLOCK_CHARS: int = len(build_rubric_instructions(DEFAULT_RUBRIC))

# or keep cost.py dependency-free and pin it in tests/test_m4_panel.py
def test_rubric_block_constant_has_not_drifted():
    assert abs(RUBRIC_BLOCK_CHARS - len(build_rubric_instructions(DEFAULT_RUBRIC))) <= 20
```

Only the *token* line changes. Wall clock is `ceil(n_calls / concurrency) * latency_s_per_call`
and never reads tokens.

Detail: `docs/plans/thousand-readers.md` §5.2.

---

**B3 — Exhibit A writes verbatim evidence world-readable.** *(reproduced today)*

`exhibit-a demo --out ./demo-out`, then `ls -la`:

```
-rw-------  exhibit.pdf                  <- render_pdf chmods 0600
-rw-------  exhibit.pdf.manifest.json    <- render_pdf chmods 0600
-rw-r--r--  exhibit.txt                  <- 0644, and it is the SAME evidence
-rw-r--r--  exhibit.json                 <- 0644
-rw-r--r--  coverage.json                <- 0644
```

`render_pdf.py:475,493` chmods its two outputs. Everything else is a bare `write_text` inheriting
the umask. Six call sites across three files:

- `exhibit_a/cli.py::_write_json` (~line 154) — covers `coverage.json`, `issue.json`,
  `incidents.json`, `calibration.json`, `meta.json` in one edit
- `exhibit_a/cli.py::cmd_exhibit` (~lines 721, 723) — the `.txt` and `.json` exports
- `exhibit_a/pipeline.py::run_case` (~lines 424, 444, 448)

Best shape: one `_write_private(path, text)` helper (new `exhibit_a/fsutil.py`, or in
`provenance.py`) that all six route through, so site number seven cannot reintroduce it.

The existing `tests/test_m7_exhibit.py::test_rendered_files_are_not_world_readable` only checks
the two files `render_pdf` writes and will not catch any of these. Add to
`tests/test_m8_cli.py::test_exhibit_verify_roundtrip` **and** `tests/test_e2e_pipeline.py`:

```python
for p in (result.text_path, result.json_path, result.coverage_path):
    assert Path(p).stat().st_mode & 0o077 == 0
```

Detail: `docs/plans/exhibit-a.md` §7 item 4.

---

**B4 — `exhibit-a incidents --propose-labels` is a silent no-op on the default backend.**

`DeterministicKeywordBackend.generate_json` (`judge/backends.py:1105`) raises
`BackendCapabilityError` for a schema containing `label`;
`incidents/segment.py::propose_incident_labels` (line ~180) catches bare `Exception` and keeps
`""`. Result: every incident comes back unlabeled and **nothing is printed**. Swallowing the
exception is correct — a naming step must never fail an evidence run — but swallowing the
*information* is not. Change the signature to return `(incidents, skips)` and have
`cli.cmd_incidents` print the first reason once. Detail: `docs/plans/exhibit-a.md` §7 item 3.

---

**B5 — The Glass refraction lens does essentially nothing.** *(measured in glass.md §6, not
re-measured by me)*

The displacement map is composited with `mix-blend-mode: multiply`, which halves the neutral
twice: the map's flat centre is `rgb(32,32,32)` where it must be `rgb(128,128,128)`, and the
gradient range is compressed from `[0,255]` to `[1,64]`. `feDisplacementMap` displaces by
`scale · (v − 0.5)`, so a centre of `v = 32/255` produces a **constant +7px translation of the
entire backdrop** with almost no edge bend. That is invisible, and it costs the entire p95 frame
budget plus about a point of dark-mode contrast. It is why the "refraction on" and "refraction
off" panels look identical.

The fix is five lines across two files (`scripts/gen_filters.py::map_datauri` and
`js/material.js::lensMapURI`, which must stay byte-identical): give each ramp exactly one channel
and composite with `screen` instead of `multiply`. Then
`python3 scripts/gen_filters.py svg/filters.svg`. Verified in glass.md §6.3: centre goes to
`(128,128,128)`, the middle 80% stops moving, and the acceptance test in DESIGN.md §2.5 passes
for the first time.

Do this **before** re-measuring anything else in the material layer — every contrast number in
glass.md §5 was taken against a lens that is not doing its job.

---

**B6 — In reduced-transparency light mode, an opaque block on a card is invisible.** *(measured
in glass.md §2, not re-measured by me)*

`--bg-opaque`, `--g1-opaque` and `--g3-opaque` all resolve to `--n-000` (`#FFFFFF`). An evidence
quote or a heat surface sitting on an L1 card measures **1.00:1 against its own container**.
One-line fix, four places: add `--bg-opaque: var(--n-025)` to the light-mode
reduced-transparency and increased-contrast blocks in `tokens.css` §8/§9.

### 1.4 What does not exist at all

| Missing | Where it was supposed to be | Cost |
|---|---|---|
| **Any front end on Glass** | all three products | This is the largest remaining piece of work in the repository. `docs/plans/frontends.md` (2,406 lines) is the plan. |
| `products/shared/glass/css/base.css` | glass | ~150–250 lines. `components.css` restates the `:focus-visible` rule at `:where()` specificity *precisely because base.css is missing* — see its header comment at line 38. Every lab page hand-rolls `html{font-size:100%}`. |
| `js/glass-verify.js`, `js/glass-quality.js`, `js/glass-lens.js` | glass | The contrast walker, the perf governor (~25 lines; every consumer already honours `data-glass-quality`), and the Tier-2 SDF lens. |
| HTTP server for **exhibit-a** and **thousand-readers** | both | Neither declares fastapi/uvicorn; they import here only because mailroom pulled them in globally. Use `http.server.ThreadingHTTPServer` — verified working with SSE in frontends.md §3.2. |
| `SMS_XML` and `INSTAGRAM_JSON` connectors | exhibit-a | Reserved `SourceKind` enum members with no parser. |
| Identity resolution | exhibit-a | `Incident.participants` are raw per-source sender strings; one human appears twice in real output. |
| Scanned-PDF rasterization, real translation | mailroom | Documented honestly in its README §"What is NOT implemented yet". |
| Any front-end test | all | 1,024 back-end tests, zero front-end tests. |

---

## 2. START HERE — the five-minute path

Everything in this section I ran today, in this order, and the output is pasted verbatim.

### 2.1 Get the code

```bash
git clone https://github.com/Ps23102004/ai-text-classification-rnn
cd ai-text-classification-rnn
git checkout claude/local-llm-product-ideas-wnpw40
```

Python **3.11** (built and verified on 3.11.15). Node 22 only for the Glass checks.

### 2.2 Install (30 seconds)

```bash
cd products/mailroom && python -m pip install -e ".[dev]"
```

The extra is named **`dev`** in all three products, and CI installs `-e ".[dev]"`. Two of the
plans say otherwise; they are stale.

### 2.3 Run the one thing that works best

```bash
cd products/mailroom
python -m mailroom.cli scan tests/fixtures \
  --archive /tmp/mr/archive.sqlite3 --as-of 2026-08-22
```

Real output, 0.88 s wall clock:

```
[1/8] tests/fixtures/collections_midland.txt -> Midland Credit Management, Inc.: LIKELY_LEGITIMATE
[2/8] tests/fixtures/irs_cp2000.txt -> Internal Revenue Service: LIKELY_LEGITIMATE
[3/8] tests/fixtures/medicaid_redetermination.txt -> Ohio Department of Medicaid: LIKELY_LEGITIMATE
[4/8] tests/fixtures/scam_gift_card.txt -> Internal Revenue Service: LIKELY_SCAM
[5/8] tests/fixtures/scam_lookalike_domain.txt -> Internal Revenue Service: LIKELY_SCAM
[6/8] tests/fixtures/ssa_overpayment.txt -> Social Security Administration: LIKELY_LEGITIMATE
[7/8] tests/fixtures/uscis_rfe.txt -> U.S. Citizenship and Immigration Services: LIKELY_LEGITIMATE
[8/8] tests/fixtures/utility_shutoff.txt -> Commonwealth Edison Company: LIKELY_LEGITIMATE
scanned 8 of 8 letter(s) successfully.
  75bf2f94c8592614  LIKELY_LEGITIMATE  tests/fixtures/collections_midland.txt
  7392910984c64d7f  LIKELY_LEGITIMATE  tests/fixtures/irs_cp2000.txt
  5ccd45b60cd516d4  LIKELY_LEGITIMATE  tests/fixtures/medicaid_redetermination.txt
  10aafe6502bad048  LIKELY_SCAM        tests/fixtures/scam_gift_card.txt
  cc775285e9352a29  LIKELY_SCAM        tests/fixtures/scam_lookalike_domain.txt
  63c9f051db4fcb69  LIKELY_LEGITIMATE  tests/fixtures/ssa_overpayment.txt
  020c39db3ba3b93a  LIKELY_LEGITIMATE  tests/fixtures/uscis_rfe.txt
  06a96113cdd4500f  LIKELY_LEGITIMATE  tests/fixtures/utility_shutoff.txt
```

Now look at one card. The document ids are stable — `7392910984c64d7f` is the IRS CP2000 letter:

```bash
python -m mailroom.cli show 7392910984c64d7f --archive /tmp/mr/archive.sqlite3
```

```
Internal Revenue Service
========================

FROM
  Internal Revenue Service (FEDERAL)
  Identification confidence: 99 percent
  - letterhead pattern "(?i)\binternal revenue service\b" matched line 1
  - header line 1: "Internal Revenue Service"
  - registry phone number +18008298310 appears in the letter
  - return ZIP 45280 is a known Internal Revenue Service mailing ZIP

SUMMARY
  This letter is from Internal Revenue Service.
  The letter shows an amount of $2,473.00.
  Answer by September 4, 2026.
  Read the card below for the exact steps.

DEADLINE
  Reply or act by: September 4, 2026
  That is 13 day(s) from today.
  How we got this date: Stated in the letter: "Response form and return it to us so we
    receive it by September 4, 2026."

AMOUNT DUE
  $2,473.00
  As stated in the letter: "$2,473.00"

DO NEXT
  1. Reply or act before September 4, 2026.
  ...

FACTS
  17 facts extracted from this letter, each with a
  page and character location back into the original text.
```

**That last block is the whole product argument.** Every number on that card carries a page and
character span back into the letter it came from. Nothing there was written by a model except the
four SUMMARY sentences, and those passed a validator that rejects any number it cannot ground.

### 2.4 The other two, one command each

```bash
cd ../exhibit-a && python -m pip install -e ".[dev]" && exhibit-a demo --out /tmp/ea
```

2.08 s. Real tail of the output:

```
Ingested:            2026 event(s), 2022-09-05 .. 2025-08-10 span
Candidates retrieved: 400
Messages judged:      516
Incidents found:      49
Threshold chosen:     0.34
Measured recall:      1.000 (95% CI 0.476-1.000) on 40 hand-labeled messages
Measured precision:   0.406 (95% CI 0.170-0.695)
Exhibit entries:      140
Coverage gaps found:  1
  gap: 2023-11-10 .. 2024-03-19 (130 days) -- the tool cannot know whether messages existed then
Verification: PASS (140 entries checked, 0 failure(s))
```

Ground truth for that corpus is **43 relevant messages in 9 incidents**. It found 41 of the 43
and dragged in 99 extras, then shattered 9 occasions into 49. That is what a keyword judge buys
you; see §5.

```bash
cd ../thousand-readers && python -m pip install -e ".[dev]" \
  && thousand-readers demo --cache-dir /tmp/tr
```

1.12 s, 817 model calls against the simulator, and it prints a complete report ending in a full
run manifest (run id `8570486db69a`, 24 personas × (6 baseline + 14 × 2 ablated), panel seed 1234,
stats seed 7, 2000 bootstrap draws, alpha 0.05, duration 0.32 s).

### 2.5 Look at Glass

```bash
cd ../shared/glass
python3 -m http.server 8791 --bind 127.0.0.1
# open http://127.0.0.1:8791/gallery.html          <- the test harness (largest, newest)
#      http://127.0.0.1:8791/components-lab.html   <- the component bench
#      http://127.0.0.1:8791/data-gallery.html     <- the data-component bench
#      http://127.0.0.1:8791/motion-lab.html       <- springs, live
```

`components-lab.html` and `motion-lab.html` use relative stylesheet paths and also work over
`file://`. Chromium 141 is on this box at
`/opt/pw-browsers/chromium-1194/chrome-linux/chrome` if you want headless screenshots.

### 2.6 Then read, in this order

1. This file.
2. The product's own `README.md` — all three are current and honest.
3. The product's `SPEC.md` — the build contract, module by module, with each module's test list.
4. The product's `types.py` — every one of the three is a frozen, documented contract and is the
   fastest way into the codebase.
5. The matching `docs/plans/*.md` when you need file-level detail.

---

## 3. THE ARCHITECTURE RULES, AND WHY THEY EXIST

These three rules are the intellectual content of this repository. Each one is a specific,
enforced answer to "how do you use a language model without letting it lie to a person who is
relying on you?" Each is enforced by named code and named tests, not by discipline.

**If you refactor any of them away, the product it belongs to becomes an ordinary AI wrapper.**
There is no shortage of tools that ask a model for a summary and print it. What is scarce — and
what these three products are — is a tool that structurally cannot print something the model made
up. That property is not a feature you can add back later; it is the shape of the code. Every one
of these rules will, at some point, look like unnecessary indirection. It is not.

### 3.1 Mailroom: *the model reads, the code decides*

**The rule.** Every number, date, dollar amount, deadline, case number, and sender identity that
appears on an action card is produced by deterministic code — regex, `dateparser`, a registry
lookup, arithmetic — operating on the OCR text, and carries provenance (page and character span)
back into that text. The model gets exactly two jobs, both fenced. It labels blocks of the page
from a closed enum (an unknown label coerces to `OTHER`; a malformed reply discards itself; the
label affects which *section* a block appears in, never any value). And it writes the
plain-language summary sentences — the only model-authored words a reader ever sees — which pass
through validators before anyone sees them.

**Why.** The reader of a Medicaid redetermination notice cannot check the answer. If the card says
"reply by March 3, 2027" and the letter says September 14, 2026, they miss the deadline and lose
their coverage. There is no acceptable rate of invented deadlines. So instead of trying to make
the model reliable, the design removes the model from the position where being unreliable would
matter, and puts a reject-by-default gate in front of the one place it still speaks.

**Where it lives.**

- `mailroom/__init__.py:3` states the rule in the package docstring.
- `mailroom/extract/` — `dates.py`, `money.py`, `deadlines.py`, `idnum.py`, `phones.py`,
  `addresses.py`, `urls.py`. Every value on the card comes from here, with spans.
- `mailroom/llm/blocks.py` — job one: closed-enum block labelling.
- `mailroom/llm/summarize.py` — job two, and the retry-then-fallback machinery.
- **`mailroom/llm/validate.py` — the screens. This is the most load-bearing file in Mailroom.**
  Its own docstring says so, and it earns it.
  - `validate_summary(sentences, doc, facts, deadlines=...)` — screen one. Every numeric token
    must equal a **whole** number token of the letter or a *sanctioned rendering* of an extracted
    fact or a code-computed deadline. Grounding is by token, not substring: `1-800-829-8310` is a
    phone number, not a licence to write "you owe 8310 dollars". Numbers written as words
    ("ninety") are converted and screened the same way. Dates are screened **as dates** in every
    shape the extractor parses, never decomposed into digit fragments that would ground on a ZIP
    code. A token shaped like an SSN is always a violation, even when it is verbatim in the
    letter — summaries are read aloud, printed and archived, and repeating an SSN there has no
    upside.
  - `unsanctioned_proper_nouns(sentences, doc, facts, allowed=...)` — screen two. Catches a model
    that writes "the Department of Justice" about a utility bill while inventing no digits at all.
  - `deadline_contradictions(sentences, primary_due_date)` — the stricter date rule: a date
    attached to an instruction ("reply by", "send", "due") must be *the* deadline the card itself
    will print. The summary paragraph and the deadline box cannot disagree.
  - `summarize.py::_validate_all` (line 149) runs all three; its docstring calls them "All three
    M4 screens". The README describes it as two screens plus a stricter date rule. Same code.
- `mailroom/llm/summarize.py::summarize_letter` — one retry with the violations appended to the
  prompt, then `template_summary()`, a deterministic English fallback built entirely out of
  verbatim fact renderings, flagged `summary_is_fallback` so the card says so. **No unvalidated
  sentence has a code path to the reader.**

**The tests that make it a product property, not an intention:**

- `tests/test_e2e_pipeline.py::test_no_card_contains_an_ungrounded_number` (line 364) re-runs the
  real validator over every fixture card's summary, then audits every other user-visible string —
  next steps, checklist, deadline computations, scam evidence, the rendered card — and fails if
  any number on it is absent from the source letter and not a verifiable computation.
- `tests/test_e2e_pipeline.py::test_lying_model_never_reaches_the_card`, parametrized over
  `HOSTILE_SENTENCES` (a wholly invented deadline, an invented amount, a number smuggled in as a
  word, an echoed SSN, a grounded-but-wrong date). The backend lies on the first call *and* the
  retry. The assertion is that the card is unchanged and still states the correct computed date.
- `tests/test_e2e_pipeline.py::test_lying_model_leaves_the_rendered_card_and_calendar_clean` —
  because the guarantee has to survive rendering and `.ics` export, not just the dataclass.

### 3.2 Exhibit A: *the model selects, the code copies*

**The rule.** A model only ever produces two things: a relevance score plus a rationale that is
**audit-only**, and a short proposed incident label that is always rendered next to
`types.MODEL_PROPOSED_MARKER` (`"[model-proposed]"`). Evidence text in any output is copied
byte-for-byte out of the `EventStore`, and every entry carries a sha256 that the verifier
re-derives from the store. There is a second rule alongside it: **never claim completeness.**

**Why.** The output is an exhibit — a numbered document a person may hand to a lawyer, a
regulator, or a court. A summary that is 98% faithful is worthless there; the quoted text must be
exactly the text, and it must be provable that it is. Equally, an exhibit that reads as "here is
everything relevant" when it is actually "here is what a keyword heuristic surfaced from what you
happened to export" is a lie about the shape of the evidence, which is a worse failure than
missing a message.

**Where it lives.**

- `exhibit_a/types.py` (781 lines) — the contract. Read its docstrings before anything else.
  `ExhibitEntry` **has no field that could carry model text.** That is structural and deliberate.
  `ExhibitManifest.__post_init__` refuses to construct unless `NON_COMPLETENESS_STATEMENT`
  appears verbatim. `CoverageReport.unknowns` must contain every sentence in
  `COVERAGE_BASE_UNKNOWNS`.
- **`exhibit_a/provenance.py` (249 lines) — rule one's enforcement.** `body_sha256`,
  `fetch_verified_event` (raises if the row fails its own hash), `assert_verbatim` (raises with a
  first-difference report), `verbatim_exhibit_entry`, `scan_for_model_text`,
  `assert_no_model_text`.
- `exhibit_a/exhibit/build.py::assemble_exhibit` builds **every** entry through
  `verbatim_exhibit_entry`. There is no code path that constructs an `ExhibitEntry` body from an
  argument. It re-fetches and re-verifies every event even though the caller already has them —
  that redundancy *is* the enforcement.
- `exhibit_a/exhibit/verify.py::verify_exhibit(manifest_path, store)` re-derives every hash from
  the store and checks the PDF by whole-file sha256. It reads the JSON sidecar, never the PDF's
  text, because text parsed back out of a PDF has been wrapped, escaped and font-encoded and is
  not a chain of custody.
- `exhibit_a/incidents/segment.py::format_incident_heading` attaches the marker to every
  model-proposed label.

**The tests:**

- `tests/test_types.py::TestExhibit::test_exhibit_entry_has_no_rationale_field` (line 169) — the
  structural guarantee, named after itself.
- `tests/test_m7_exhibit.py` (24 tests) — assembly, PDF, text/json, verify, and tamper detection
  for store tampering, sidecar tampering, and a swapped PDF.
- `tests/test_m4_judge.py::test_prompt_injection_cannot_forge_structure` — a landlord who has read
  your marketing page sends a message containing `### TASK` and a fake `EVENT_ID:` line. Message
  bodies are indented so no body line starts at column 0; the routing key stays yours and the
  transcript still parses into exactly two messages. **Evidence is written by the other side.**
- `tests/test_e2e_pipeline.py` (14 tests) — including an oracle run that recovers exactly the 9
  ground-truth incidents, byte-identical bodies, and tamper detection.

### 3.3 Thousand Readers: *measure by intervention, never ask the model to introspect*

**The rule.** Never ask a model "which sentence lost you?" That is among the least reliable things
a language model does — the answer is a plausible story about its own processing, not an
observation of it. Instead: segment the document into sentences with exact character spans; build
one variant per sentence with exactly that sentence deleted, **by code**; sample a stratified panel
of personas across five explicit axes; have every persona score every variant several times against
a fixed four-item rubric; z-score each persona's reads against **that persona's own** unablated
baseline; and report, per sentence, the mean z-shift caused by deleting it — with a bootstrap CI
that **resamples personas, not reads**, a Benjamini–Hochberg corrected q-value, and a split-half
reliability figure at the top telling you whether the instrument was stable enough to read at all.

**Why.** This is causal attribution by ablation. The model is used as a Monte Carlo instrument — a
noisy meter read many times under controlled conditions — not as an oracle. Everything downstream
follows from that one decision: z-scoring per persona is why a grumpy persona cannot skew the
panel; resampling personas is why the intervals do not shrink toward zero just because you bought
more repeats; the FDR correction is why a 25-sentence document does not produce a "finding" by
chance. Take any one of those out and you have a plausible-sounding text generator, which is what
every competitor already is.

**Where it lives.**

- `thousand_readers/types.py` (1,109 lines) — the normative contract.
- `document/segmenter.py::segment` — exact spans, **no normalization**. `text[start:end] ==
  sentence.text` must hold exactly or the whole ablation design falls apart.
- `document/variants.py::all_variants`, `removed_text` — the deletion is code, never a model.
- `panel/grid.py::build_read_plan` — persona-contiguous ordering so a real server can reuse the
  persona-preamble KV prefix.
- `panel/runner.py::run_panel` — `_guard_variants` **re-derives** the deletion before any call.
- `stats/baselines.py::compute_baselines`, `stats/effects.py::persona_sentence_matrix` (the P × S
  z-matrix) and `::estimate_effects` (delta + CI + p + q + flag).
- `stats/reliability.py::split_half_reliability`, `stats/fdr.py`, `stats/proportions.py`.
- `objections/pipeline.py::cluster_objections` — **the one place** the model is asked to interpret
  rather than measure: the label on each objection cluster. `ObjectionCluster.__post_init__`
  (`types.py:719-724`) **raises** unless the word `"model"` appears in `label_source`. You cannot
  construct an unmarked model label.
- `types.VALIDITY_DISCLAIMER` (`types.py:77`) — the single source of truth for what may never be
  claimed. See §6.3.

**The sign convention, which is the single most important thing to remember:**

> `SentenceEffect.mean_z_delta > 0` means the panel scored the document **better without** the
> sentence → **the sentence is costing you.**
> The ground-truth fixture files use the **opposite** (authoring) sign: `effect > 0` means the
> sentence **helps while present**. The simulator negates internally. **There is no other sign
> flip anywhere in the codebase. Do not add one.**

**The tests:** `tests/test_recovery.py` (14 tests) is the acceptance suite and the product's entire
evidence base — recovery (r = 0.980, 0.980, 0.984 on the three fixtures), CI coverage (288/320 =
0.900 across 40 re-seeded panels), persona neutralization, the resampling-unit proof, determinism,
and a null panel that produces zero flags. `tests/test_m7_report.py::test_disclaimer_first_and_verbatim`
(line 229) asserts the disclaimer appears verbatim and that its index precedes the reliability
number, which precedes the first sentence.

---

## 4. WHAT TO BUILD NEXT

Effort estimates assume one person who has read this document and the relevant area plan.
The four area plans carry the file-level detail:

| Plan | Lines | Owns |
|---|---:|---|
| `docs/plans/exhibit-a.md` | 1,469 | Exhibit A internals: file inventory, work queue, Ollama recipe, traps |
| `docs/plans/thousand-readers.md` | 1,445 | Thousand Readers internals: the statistics explained from scratch, defects, compute story |
| `docs/plans/glass.md` | 1,210 | The design system's own internals: tokens, material, refraction, contrast, performance |
| `docs/plans/frontends.md` | 2,406 | Integration: three servers, every screen, the build order, cross-cutting traps |

Where glass.md and frontends.md overlap: **glass.md owns material, token, refraction, contrast
and performance facts; frontends.md owns "how does Mailroom serve `/shared/glass/css/tokens.css`".**

### Tier 0 — under two hours, do it today

| # | Item | Effort | Where |
|---|---|---:|---|
| 0.1 | **Commit the nine untracked files and push.** | 5 min | §0.1 |
| 0.2 | Fix `n_calls_made` going negative + regression test | 20 min | §1.3 B1, thousand-readers.md §5.1 |
| 0.3 | Fix `RUBRIC_BLOCK_CHARS` drift + drift test | 20 min | §1.3 B2, thousand-readers.md §5.2 |
| 0.4 | chmod Exhibit A's `.txt`/`.json`/`coverage.json` to 0600 | 20 min | §1.3 B3, exhibit-a.md §7.4 |
| 0.5 | Make `--propose-labels` say why it labeled nothing | 1 h | §1.3 B4, exhibit-a.md §7.3 |

Every one of these is a case where the code currently tells a small lie. Clear them before you
build on top.

### Tier 1 — one to two days, unblocks everything visual

| # | Item | Effort | Where |
|---|---|---:|---|
| 1.1 | **Fix the refraction lens map.** Five lines, two files, one regeneration. | 30 min | §1.3 B5, glass.md §6 |
| 1.2 | Add a map-correctness assertion (`js/material.test.js` under `node --test`): centre pixel `(128,128,128)`, four rim midpoints at the extremes. | 30 min | glass.md §10.4 |
| 1.3 | Add a drift check that `gen_filters.py` and `material.js::lensMapURI` still agree. Export `filtersMarkup()` and diff. | 30 min | glass.md §10.5, trap 9.2.2 |
| 1.4 | Write `css/base.css` (~150–250 lines): box-sizing reset, `html{font-size:100%}`, body type, `[hidden]{display:none!important}`, the canonical `:focus-visible` rule, `.lg-sr-only`, `::selection`, the print base. **Do not delete `components.css`'s restatement of the focus rule** — it names custom-role parts the base selector list will not. | 4 h | glass.md §10.2, frontends.md §3.4 |
| 1.5 | Add a fourth CI matrix entry running `node js/spring.test.js`, `node js/spring.js --check`, and 1.2/1.3. No dependencies — Node 22 is on the box. | 30 min | glass.md §10.6 |
| 1.6 | Collapse `cli.cmd_demo` onto `pipeline.run_case` so there is one end-to-end path. **Pass `store_path` explicitly** or `test_demo_end_to_end` breaks. | 2 h | exhibit-a.md §7.5 |
| 1.7 | Fix Exhibit A's calibration UI showing the human a *model* prompt (JSON schema and all). Build the transcript from `window.events_in_order()`. | 1 h | exhibit-a.md §7.2 |

### Tier 2 — the demo. Two to three weeks, in this order.

This is `docs/plans/frontends.md` §7, and the ordering principle is: something demoable at the end
of every stage, riskiest unknown retired first.

**Stage 0 — prove Glass works in a product page. 1 day.** Do **not** start with a screen. Build
one throwaway route `/glass-check` in Mailroom's existing FastAPI app that loads
`tokens → base → material → motion → components → data` and renders one of each component, served
by Python from disk under the real CSP. Load it at `data-product="mailroom"` and `"exhibit-a"`, in
light, dark, and unstamped system default. `file://` is not the same test — no CSP, different
module resolution, no server-side theme attribute. If something breaks when served rather than
opened, you find out on day one on a throwaway page instead of on day nine inside the triage board.

**Stage 1 — Mailroom triage board. 2–3 days. First demo.** Archive migration (`handled`,
`idx_documents_due`), `GET /api/cards`, the shell template, a `mailroom web` subcommand. Smallest
screen, biggest visible change, on the only product that already has a working server, and it
needs zero new interaction machinery — it is rows in bands. It forces the shell, toolbar, theme
toggle, text-size control and toast region into existence, all of which every later screen reuses.
*Demo:* empty archive → "try the eight bundled letters" → the board fills with OVERDUE / THIS WEEK
/ LIKELY SCAM / NO DEADLINE FOUND → mark one handled → it moves.

**Stage 2 — Mailroom tap-to-source split view. 3–4 days. The headline demo.**
`Archive.get_doc_text`, `GET /api/letters/{id}` + `/pages`, the split-view template,
`provenance.js`. **This is the single most persuasive thing in the entire repository**, and it
needs one new Python method — every fact already carries its page and character span.
*Demo:* open the IRS letter → click "Reply or act by September 4, 2026" → the letter scrolls and
highlights the exact seventeen characters that produced it → click the amount → `$2,473.00`
highlights → press `n` to walk every fact in the letter.

**Stage 3 — Thousand Readers report screens. 3–4 days.** The data is already on disk, the
rendering logic already exists in `report/html.py` and `report/common.py`, and there is nothing
live to get wrong. Cheapest way to get the second product onto Glass, and it forces the stdlib
server, router and static handler into existence — which Exhibit A then inherits.

**Stages 4–7** — Exhibit A shell + search + provenance drawer (4–5 d), Exhibit A calibration
screen (4–5 d), Exhibit A incident timeline (4–5 d), Thousand Readers live grid (4–5 d). Detail in
frontends.md §5, §6, §7.

**If time runs out:** cut Stage 8 entirely, then 7, then 6. **Do not cut Stage 0** (you will pay
for it five times over) and **do not cut Stage 2** (it is the reason the repository exists).

### Tier 3 — the unmeasured half. Half a day per product, needs Ollama.

Everything in §5. This is the highest-value experiment in the whole backlog and nothing in the
repository substitutes for it. Do it after Tier 0 and before Tier 2 if you have a machine with a
GPU handy, because it may change what the front ends need to show.

### Tier 4 — quality, once the above is done

- **Exhibit A over-selection** (1–2 days, exhibit-a.md §7.7): incident minimum size with
  *reported* orphans, and an optional precision floor in `choose_threshold`. **Do not fix this by
  changing `DEFAULT_GAP_HOURS`** — segmentation is provably correct.
- **Exhibit A identity resolution** (1 day, exhibit-a.md §7.8): a separate `exhibit_a/identity.py`
  mapping. **Do not normalize `Event.sender`** — it is inside `compute_content_hash`, so touching
  it changes every event id in every archive and invalidates every existing exhibit.
- **Thousand Readers copy-overclaim test** (30 min, thousand-readers.md §9.3): the single
  highest-value-per-line test in the backlog. Every existing guard proves the disclaimer *is
  present*; none proves an overclaim is *absent*.
- **Thousand Readers `persona_share` saturation** (thousand-readers.md §5.6): the metric reads
  1.0, 1.0, 1.0 on all three fixtures. This is a design decision to make, not a bug to patch.
- **Thousand Readers short-document pre-flight** (thousand-readers.md §5.5): today a 2-sentence
  document burns the entire call budget and *then* fails.
- **Glass**: `js/glass-verify.js` (the contrast walker), `js/glass-quality.js` (~25 lines; every
  consumer already honours the attribute), the reduced-transparency `--bg-opaque` fix,
  reconciling DESIGN.md Appendix A/B with reality.

`docs/FEATURES.md` (463 lines) holds 36 designed-but-unbuilt features, twelve per product, with a
`demo` weighting on each. `docs/IDEAS.md` and `docs/LEFTOVER-IDEAS.txt` hold the fifteen unbuilt
product concepts. Do not start any of that before Tier 2.

---

## 5. RUNNING WITH REAL MODELS

**Read this paragraph twice.** Every one of these three products was built and tested against
deterministic offline backends, because the build container had no Ollama, no GPU and no model
weights. `which ollama` returns nothing here. **The offline backends are honest stand-ins, not
mocks — but they are weak, and the quality you will get from a real model is UNMEASURED.** Nobody
has ever seen any of these three products talk to a live daemon. Every "expect it to improve"
below is a prediction, not a result.

That is also the opportunity: the seams are all written, the CLI flags all exist, and the privacy
gates are all real and tested. What is missing is one afternoon of evidence.

### 5.1 What the offline stand-ins actually are

| Product | Offline judge/reader | Offline embedder | What it cannot do |
|---|---|---|---|
| mailroom | `ScriptedBackend` (canned JSON), `mailroom/llm/backend.py:377` | — | Write a summary that is better than the deterministic `template_summary` fallback. |
| exhibit-a | `DeterministicKeywordBackend` → `"keyword-heuristic-v1"` | `HashingNgramEmbedder` (`"hashing-ngram-v1-d512"`) | Distinguish the seeded hard negatives — a dishwasher-repair saga with the same landlord, building notices about plumbing from the same management domain, mold *jokes* — because they share the words "landlord", "unit", "still not fixed" and even "mold". The embedder is lexical only: it does not know "fungus" and "mildew" relate to "mold". |
| thousand-readers | `SimulatedBackend` over a seeded `GroundTruth` — 53 µs per read, ~18,850 reads/s | `HashingEmbedder` (fits IDF per call, keeps no state) | Tell you anything about *your* document. Its ground truth is planted; the numbers prove the **instrument** recovers planted effects, not that a real model would find real ones. |

### 5.2 Mailroom with Ollama

```bash
ollama serve                     # 127.0.0.1:11434
ollama pull llama3.2:3b          # the configured default
cd products/mailroom
python -m mailroom.cli scan tests/fixtures --llm ollama --archive /tmp/mr2.sqlite3
```

Config lives in `mailroom/config.py`: `DEFAULT_OLLAMA_HOST = "http://127.0.0.1:11434"`,
`DEFAULT_OLLAMA_MODEL = "llama3.2:3b"`, overridable by `MAILROOM_OLLAMA_HOST` /
`MAILROOM_OLLAMA_MODEL`.

**The privacy gate is real.** `OllamaBackend.__init__` (`mailroom/llm/backend.py:105`) refuses any
non-loopback hostname with:

> Mailroom talks to a LOCAL model only (got …). The letter text, including any Social Security
> number on it, is sent in the request body.

`allow_remote=True` is the deliberate escape hatch; the CLI, the web app and `Backends.real` never
set it. If you need a daemon on another box, **do not weaken the check** — SSH-forward the port:
`ssh -N -L 11434:127.0.0.1:11434 user@box`.

**What gets better:** the four SUMMARY sentences read like a person wrote them, and block
labelling improves so sections land more sensibly. **What cannot change: any number on the card.**
That is the point of §3.1. A better model produces prettier sentences that pass the same screens.

**What to re-verify.** Run the fixture scan with `--llm scripted` and again with `--llm ollama`,
and diff. Specifically: does `summary_is_fallback` go False on all eight? How often does the model
need the retry? Does any card's deadline, amount or sender change? (It must not — if one does, you
have found a real bug in §3.1's enforcement, which is a discovery worth the whole afternoon.)
Models worth trying: `llama3.2:3b` (default), `qwen2.5:7b-instruct`, `gemma2:9b`.

### 5.3 Exhibit A with Ollama and a real embedder

```bash
ollama serve
ollama pull qwen2.5:14b-instruct
exhibit-a --data-dir ./mycase judge \
  --backend ollama --ollama-model qwen2.5:14b-instruct \
  --ollama-base-url http://127.0.0.1:11434 --ollama-timeout 120 \
  --limit 400 --promote-rounds 2
```

Defaults if you pass nothing: `http://127.0.0.1:11434`, model `llama3.1:8b`, timeout 120 s.
Request shape (`judge/backends.py:508-612`): `POST {base}/api/chat`, `format="json"`,
`options={"temperature": 0, "seed": 7}`, `stream=false`, one reprompt on unparseable JSON with the
parse error fed back under `### CORRECTION`, then `BackendError` → `JudgeFailure`.

**The privacy gate refuses**, verified: `example.com`, `10.0.0.5`, `192.168.1.20`,
`[2001:db8::1]`, any `https://` vendor URL, `ftp://127.0.0.1`, and `http://user:pass@127.0.0.1`
(credentials in a loopback URL are suspicious enough to reject). It accepts `127.0.0.1`,
`localhost`, `::1` without opening a socket at construction time. It also installs an empty
`ProxyHandler({})` so a shell `HTTP_PROXY` cannot relay the user's messages through a third
party — **do not "simplify" that back to `urllib.request.urlopen`.**

Judging is a short, structured, JSON-output task over a ~7-message transcript, so instruction
following and JSON discipline matter far more than world knowledge:

| model | size | why |
|---|---|---|
| `qwen2.5:14b-instruct` | ~9 GB | best JSON discipline per GB in this class; start here |
| `llama3.1:8b` | ~4.7 GB | current default; fine on 16 GB RAM, weaker at holding to schema |
| `mistral-nemo:12b` | ~7 GB | long context, good with transcripts |
| `gemma2:9b` | ~5.4 GB | strong instruction following, occasionally chatty around JSON |
| `qwen2.5:32b-instruct` | ~20 GB | where quality stops improving cheaply |

For retrieval: `python -m pip install sentence-transformers`, then
`--embedding-backend sentence-transformers` (or `run_case(..., embedding_backend_name=
"sentence-transformers")`). Worth trying: `all-MiniLM-L6-v2` (the hard-coded default, 384-dim),
`BAAI/bge-small-en-v1.5` (usually better at the same size), `BAAI/bge-base-en-v1.5` (768, the
sweet spot). There is **no CLI flag for the embedding model name** — you either edit
`embed.py:237`'s default or call `get_embedding_backend` yourself. Adding `--embedding-model` is
about five lines and is worth doing while you are in there.

**What gets better.** Today, measured: precision 0.293, recall 0.953, 49 incidents against a truth
of 9; retrieval recall at limit 300 is 0.769 on non-short messages. Expect precision to roughly
double and the incident count to fall toward 9, and expect retrieval to surface relevant messages
that share no vocabulary with the issue description — exactly the class the current stack loses.
Expect runtime to go from 2 seconds to roughly 500 windows × 2–6 s ≈ **20–50 minutes** for a
judging pass on 14B.

**Three things that will change, all already handled — do not be surprised.**
1. `VectorIndex` stores the backend name in its meta and **refuses to load an index built by a
   different backend**. Delete `index.npz` when you switch.
2. `EmbeddingBackend.deterministic` becomes `False` (`embed.py:263`). Retrieval order can move
   between runs. Evidence text cannot — the code copies it.
3. `tests/test_m3_retrieve.py:229::test_real_backend_is_absent_and_says_so` starts skipping. That
   is correct behaviour.

> **Installing `sentence-transformers` will turn the Exhibit A suite RED, on purpose.**
> `tests/test_environment.py::test_forbidden_dependencies_absent` asserts `torch` and
> `sentence_transformers` are **not importable**. That is the right test for CI — it guarantees
> the product runs with no model weights. It is the wrong test for a workstation that has them.
> **Do not delete it.** Make it skip when `EXHIBIT_A_ALLOW_MODEL_WEIGHTS=1` is set, or split it
> behind a CI-only marker, so CI keeps proving the offline guarantee.

**What to re-verify.** Fill in exhibit-a.md §1's tables with real numbers. Target, stated in
exhibit-a.md §7.7: on the bundled corpus with a real local model, ≥ 38 of the 43 true events at
precision ≥ 0.6 and ≤ 15 incidents. Also add `OllamaBackend.probe()` (a `GET /api/tags` called
from `cli._build_backend`) before you start — today a typo'd model name fails once per candidate,
400 times.

**Do not expect determinism to survive.** `temperature=0, seed=7` gets close, but Ollama does not
guarantee bit-identical output across restarts or model versions. The *evidence text* stays
bit-exact regardless; only *which* messages were selected can move.

### 5.4 Thousand Readers with Ollama

```bash
ollama pull gemma3:4b                      # or qwen3:4b — any small instruct model with JSON
OLLAMA_NUM_PARALLEL=2 ollama serve &

# 1. MEASURE YOUR OWN LATENCY before committing to a 1,800-call run
time python -m thousand_readers.cli run tests/fixtures/cold_pitch.txt \
    --backend ollama --model gemma3:4b \
    --personas 4 --baseline-repeats 2 --ablated-repeats 1 \
    --concurrency 2 --cache-dir data/runs
# divide wall clock by call count; feed it back in as --latency

# 2. The real run — resumable, budget-guarded
python -m thousand_readers.cli run tests/fixtures/cold_pitch.txt \
    --backend ollama --model gemma3:4b --personas 32 \
    --latency <measured> --concurrency 2 --max-calls 2000 --yes \
    --cache-dir data/runs
# if it dies:  python -m thousand_readers.cli resume <same flags>
```

The shipped 25-sentence grid is **1,793 calls**. Derived (not measured) wall clock: ~37 min on
Apple Silicon with prefix caching working, ~2 h without, **4–6 h on a CPU-only laptop** — an
overnight job, and the UI should say so. **The `--latency 2.5` default is an
Apple-Silicon-with-caching number; on a CPU-only box it is optimistic by 3–5×.**

**The assumption most likely to break:** Ollama reuses a KV prefix per model *slot*. The read plan
is deliberately persona-contiguous (`panel/grid.py:65`) and the payload puts the persona prompt in
`messages[0]` with the document text last, so the shared prefix is maximal. But running
`--concurrency 2` against a server with `OLLAMA_NUM_PARALLEL=1` interleaves two personas onto one
slot and destroys the reuse — the exact thing the plan order exists to protect. Nothing in the
code warns about this. Set `OLLAMA_NUM_PARALLEL >= concurrency`, or run at `--concurrency 1`, and
measure both. That is a 30-minute experiment that either validates or invalidates the estimator's
headline claim.

**Then answer these four questions in writing, in the README** (thousand-readers.md §10 item 5):

1. What is the real latency per call, with and without `OLLAMA_NUM_PARALLEL`?
2. Does the model's `mean_z_delta` profile on `cold_pitch` correlate with the fixture's planted
   effects at all — and if not, is that the model failing or the fixtures being about a different
   kind of badness?
3. How often does a read fail JSON parsing and need a retry?
4. **What is the split-half reliability of a *real* model panel?**

If (4) comes back below 0.60, the honest product decision is to say so loudly, raise the default
repeats, or ship the tool as a simulator-only research instrument. **Do not skip this because the
simulator tests are green.** They prove the instrument works; they cannot prove a real model is a
usable meter.

---

## 6. THE TEST PHILOSOPHY

### 6.1 Every suite runs with no network, no weights, no OCR engine and no Ollama

That is stated in `.github/workflows/tests.yml` in the words that matter:

> These suites are offline by design: no network, no model weights, no OCR engine, no Ollama.
> **If a test ever needs any of those, it is the test that is wrong** — every model seam has a
> deterministic backend.

Three reasons, all load-bearing:

1. **These are privacy products.** A test that reaches the network is a test that proves nothing
   about a product whose entire claim is that it does not. `exhibit_a/tests/test_environment.py`
   goes further and asserts that `torch` and `sentence_transformers` are *not installed*, so the
   green suite is positive evidence that the product runs on a machine with no weights on it.
2. **The evidence base has to be re-runnable on every commit.** Thousand Readers' whole argument
   is a statistical one; `SimulatedBackend.read` runs in 53 µs, so 40 replications × 16 personas ×
   8 sentences = 320 confidence intervals costs 2.3 seconds. That is why the acceptance suite can
   live in CI rather than in a notebook nobody re-runs.
3. **Determinism is what makes a failure a signal.** Every seed is pinned. A red test means
   something changed, not that the weather changed.

The cost is honest and stated: no test anywhere proves any of these products works well with a
real model. See §5.

### 6.2 Why the hostile-model tests exist

A normal test asks "does it work when the model behaves?" These ask "does it still work when the
model is actively adversarial, and when the *data* is?"

- **Mailroom:** `tests/test_e2e_pipeline.py::test_lying_model_never_reaches_the_card` gives the
  pipeline a backend that returns the same lie on the first call *and* the retry — an invented
  deadline, an invented amount, a number smuggled in as a word, an echoed SSN, a
  grounded-but-wrong date. The assertion is not "the validator flags it"; it is **"the card is
  unchanged and still states the correct computed date."** Its companion re-checks the rendered
  card and the exported `.ics`, because a guarantee that survives the dataclass and dies in the
  renderer is not a guarantee.
- **Exhibit A:** `tests/test_m4_judge.py::test_prompt_injection_cannot_forge_structure` builds a
  message body containing `### TASK` and a fake `EVENT_ID:` line. The premise is stated in the
  test's own docstring: *"A message body is evidence, and evidence is written by the other side."*
  A landlord who has read your marketing page is a realistic adversary. The defence is structural
  — every body line is indented so nothing in the archive can start at column 0 — and the test
  asserts the routing key stays yours and the transcript still parses into exactly two messages.
- **Exhibit A** also tests tamper detection three ways in `test_m7_exhibit.py`: mutate the store,
  mutate the sidecar, swap the PDF. Each must be caught.

These tests are the difference between "we validate the output" and "we can show you what happens
when it lies."

### 6.3 Why the ground-truth simulator exists

Thousand Readers has an epistemological problem no amount of unit testing solves: **how do you
know the instrument measures anything?** You cannot check its answers against reality, because
reality (what real readers think of your cover letter) is unobtainable.

The answer is `backends/simulated.py::SimulatedBackend` over a `GroundTruth`: a seeded generative
model of a reader panel where the per-sentence effects are *planted and therefore known*. That
turns an unanswerable question into a measurable one — not "is the tool right about your document"
but "**given a document whose true sentence effects we know, does this pipeline recover them?**"

`tests/test_recovery.py` (14 tests) is that measurement, and it is the product's entire evidence
base:

- **RECOVERY** — the planted strong-negative sentences are exactly the ones flagged significant
  after BH correction, the planted positive comes out negative and flagged, the near-zero decoys
  stay unflagged, and the estimated effect vector correlates with truth at r = **0.980, 0.980,
  0.984** on the three fixtures.
- **COVERAGE** — across 40 independently re-seeded panels (320 intervals), nominal 95% bootstrap
  CIs contain the known truth **0.900** of the time. Note that this is *below* nominal, and the
  honest number is reported rather than hidden: it is the textbook small-sample behaviour of the
  percentile bootstrap at 16 personas, and the SPEC accepts [0.85, 0.995].
- **NEUTRALIZATION** — give one persona a large extra negative bias and the panel's estimates move
  by < 0.1 z, because every read is z-scored against its own persona's baseline.
- **RESAMPLING UNIT** — bootstrap intervals that resample *personas* are wider than intervals that
  (wrongly) resample individual *reads*, and the gap grows with the number of repeats. This is the
  test that proves the sampling unit is the persona, which is the single most important statistical
  decision in the product.
- **NULL PANEL** — an all-zero ground truth produces zero flags and a reliability number the report
  itself calls unstable. **The tool does not invent villains.**

Exhibit A has the same instinct in a smaller form: `judge/backends.py::NoisyOracle` + `ScoreBands`
is a judge that makes *real, calibrated mistakes*, and `stats.py::sweep_unweighted` exists only as
the control in `test_weighted_sweep_matches_census_on_oracle`, proving the Horvitz–Thompson
weighting is closer to a census than naive counting. Never show `sweep_unweighted`'s numbers to a
user — that would be reporting a biased estimate.

### 6.4 The rule: never weaken a test to make it pass

Written down here because it is the rule most likely to be quietly broken by a tired person at
2 a.m., and because the codebase already contains a test that *refuses* to be weakened:
`tests/test_m5_stats.py:522` declines to make the single-matrix reliability assertion the SPEC
asked for, on the grounds that seed-hunting for a passing noise matrix would be exactly the
self-deception the product exists to refuse. Read that test's docstring.

Concretely:

- **`test_retrieval_covers_every_incident` will fail one day.** It asserts non-short retrieval
  recall ≥ 0.75 at limit 300; measured is **0.769** — a margin of *less than one event out of 39*.
  Anything that re-rolls hash bucket assignment (`dim`, `ngram_range`, the blake2b key derivation,
  even NFKC behaviour across Python versions) can flip it red. **If it fails, measure before
  assuming the bar is wrong.** If you widen the embedder to 1024 buckets the number should go
  *up*, not down; if it went down, you broke something.
- **`filterwarnings = ["error::DeprecationWarning:exhibit_a.*"]`** means a numpy or reportlab
  deprecation can turn Exhibit A red with no code change. That is intentional — you want to know.
  Fix the deprecation, do not remove the filter.
- **`test_forbidden_dependencies_absent` will go red the day you install a real embedder.** That
  is the one test in the repository with a legitimate reason to be modified, and even then the
  modification is "skip it behind an explicit env var", not "delete it". See §5.3.
- If a module busts its runtime budget, **fix the vectorisation, do not raise the budget**
  (`thousand-readers/SPEC.md` §12).

---

## 7. TRAPS AND DELIBERATE ODDITIES

Gathered from all four plans plus what I verified today. Roughly ordered by how much time each
costs you if you meet it unprepared.

### 7.1 Things that look wrong and are deliberate — do not "fix" these

**Cross-cutting**

| Looks wrong | Actually |
|---|---|
| Every model seam has a deterministic stand-in that no production path uses | That is what makes the suite offline. `ScriptedBackend`, `DeterministicKeywordBackend`, `SimulatedBackend`, `NoisyOracle` are stand-ins, not mocks: they implement the real protocol and are honest about being weak. |
| `data-product` on `<html>` looks like decoration | It selects an entire token block. Without it Mailroom renders at scale 1.0 with 44px targets and 5:1 verdict colours — a different, non-compliant product. Set it server-side in the shell template, never from JS. |
| Print artefacts (Mailroom's card, Exhibit A's PDF) do not share the web templates | Deliberate. They use the same type ramp and semantics with **no glass and no accent** — the accent is the app's voice, and the app has no voice inside an exhibit or on a card taped to a refrigerator. Do not "unify" them. |

**Mailroom**

| Looks wrong | Actually |
|---|---|
| `_ocr_for_web()` pointedly never returns `FixtureOcrBackend` | It used to, and a file whose stem matched a bundled test letter was answered *with that letter* — a fabricated sender, deadline and amount on a card naming the user's own upload. **Never put a fixture backend anywhere a user-supplied file can reach.** |
| The loopback guard is `@app.middleware("http")`, not inside `run()` | `_is_local_request` (`web.py:196`) checks the peer address **and** the `Host` header. The peer check stops another machine on the Wi-Fi; the Host check stops DNS rebinding, where a browser on *this* machine is pointed at an attacker-controlled name resolving to 127.0.0.1. Every new route inherits it automatically. **Do not add a route on a second app object and do not mount a sub-application that bypasses middleware.** |
| A registry mismatch cannot produce LIKELY_SCAM on its own | The registry is an incomplete 49-sender snapshot by construction. `PHONE_MISMATCH`, `RETURN_ZIP_MISMATCH` and `NON_OFFICIAL_DOMAIN` are capped at UNVERIFIED; a scam verdict always needs at least one signal read off the letter's own content. UNVERIFIED is a statement about the registry, not about the letter. |
| A LIKELY_SCAM card refuses to open "This letter is from the IRS" | A scam verdict means the letterhead is exactly what was forged, and that opening sentence is the one an ESL or elderly reader relies on most. `_opening_sentence` handles all three verdicts separately. |
| An SSN is a violation even when it is verbatim in the letter | Summaries are read aloud, printed and archived. Repeating an SSN there is a harm with no upside. SSN facts are also stripped from the prompt before it is built, so on the `--llm ollama` path the digits never leave the process. |

**Exhibit A**

| Looks wrong | Actually |
|---|---|
| `Event.body` is never stripped, normalized or trimmed anywhere | Rule 1. Bodies are verbatim including leading U+200E marks, `<This message was edited>` and full quoted reply chains. `test_whatsapp_bodies_are_never_trimmed` enforces it. |
| `source_file` / `source_row_ref` are excluded from `compute_content_hash` | So re-ingesting the same export from a different path deduplicates. The consequence — two *genuinely identical* messages (same thread, sender, minute, body) collapse — is real for minute-precision Android WhatsApp and is documented in `types.py` and the README. |
| `thread_window` has **no** time cap; the "previous" message can be weeks old | That *is* the context. The corpus message `again?` is only judgeable against a photo sent seconds earlier; `still nothing` answers a complaint from the day before while its other neighbours are two weeks out. `expand_windows(max_gap_hours=…)` exists if you want a bound; the default is `None` on purpose. |
| A backend failure produces a `JudgeFailure`, not a score of 0.0 | "The model judged this irrelevant" and "nobody has judged this and a human must look" are opposite statements. Collapsing them is how a relevant message silently disappears. `cmd_judge` exits 1 when failures remain. |
| `assemble_exhibit` re-fetches every event and re-verifies its hash although the caller already has them | It never accepts bodies from arguments. That redundancy is the entire enforcement of rule 1 at the document level. |
| `render_pdf` renders the document **twice** | Two-pass pagination for `Page X of Y`. If the two passes disagree it raises rather than writing wrong page numbers. |
| `verify_exhibit` reads the JSON sidecar and never the PDF's text | Text parsed back out of a PDF has been wrapped, escaped and font-encoded — that is not a chain of custody. The sidecar is the record; the PDF is checked by whole-file sha256. |
| `_fts_query_from_text` wraps every token in quotes and ORs them | Users type sentences, not query syntax. A description containing `OR`, `NOT`, `NEAR`, `*` or an unbalanced `"` must search for those words, not raise an FTS5 syntax error. |
| `build_coverage` requires `generated_at` instead of calling `datetime.now()` | Coverage is a fact about ingested data; the moment it was computed must not silently change the output. Same reason `LabelingSession` takes an injectable `now`. |
| `stratified_sample` shuffles the selected ids before returning | Score-blind presentation order. If the labeler could read the model's ranking off the question order, the labels stop being independent evidence. |
| `precision = 1.0` at thresholds that select nothing | Stated convention in `stats.py::sweep`. Recall is 0.0 there, so it never wins the recall-first policy. |
| The demo labels its own calibration sample from `ground_truth.json` | It says so loudly in stdout — "that is a demo shortcut, not something the real tool ever does on your archive" — and `test_demo_end_to_end` asserts the disclosure is printed. |

**Thousand Readers**

| Looks wrong | Actually |
|---|---|
| `stats/effects.py` imports `scipy` for one t-test | The t-test unit is the **persona mean**, `df = P−1`. Do not "simplify" to a z-test or a per-read test — that silently changes the sampling unit, which is the one thing the design forbids. |
| `simulated.py` draws `u = rng.random()` even when there is no flaw to pick | The draw order must be identical across branches or the RNG stream diverges and every pinned test breaks. |
| `panel/runner.py` imports M5/M6 *inside* the function | Build-order isolation: M4 lands before M5/M6, and a top-level import would break every M4 test for reasons unrelated to M4. Same call graph, not a smaller one. |
| `run_panel` reports `Reliability(0.0, 0.0, …)` for a tiny panel | 0.0 routes the reader to the "unstable — do not trust" band, and `method` records that the number was not estimated. |
| Terminal renderer *raises* below `MIN_WIDTH = 56` rather than dropping columns | "Silently dropping columns would hide intervals — which is the one thing this report may not do." Pinned by `test_m7_report.py:456`. |
| The report marks non-surviving effects with a `.` **and** spells it out | "did NOT survive FDR correction and is not a finding". Markers, not colour alone. Accessibility *and* honesty. |
| `HashingEmbedder` fits IDF per `embed()` call and keeps no state | Vectors are only comparable within one call; M6 embeds one batch, so this is fine, and it makes the embedder trivially deterministic. |
| `cache.load()` tolerates a torn **final** line but raises on a torn **middle** line | A torn final line is the signature of an interrupted append. A torn middle line is corruption, and silently dropping it would make read counts and z-scores wrong with no trace. |
| `persona_seed` is position-independent while `persona_id` embeds the position | The seed enables cache reuse across differently-sized panels; the id keeps panel ordering readable. |
| The segmenter never normalizes its input | `text[start:end] == sentence.text` must hold exactly or `removed_text`'s guard and the whole ablation design fall apart. |

**Glass**

| Looks wrong | Actually |
|---|---|
| `--lens-sm: ;` — an empty custom property value | An empty custom property substitutes to *nothing*, which is legal inside a `filter` list. `none` is **not** a legal list item and would invalidate the whole chain. This is how refraction is switched off. |
| `tokens.css` §5 and §6 are two identical 62-line mapping lists | `prefers-color-scheme` and `[data-theme="dark"]` need the same mapping and there is no build step. They are kept adjacent and banner-marked. **Edit both or neither. Nothing checks them.** |
| `motion.css` §1 restates the four springs `tokens.css` already declares | Deliberate: this is the file that owns motion and a reader should see the parameters next to the curve. Both are machine-checked by `node js/spring.js --check`. |
| Reduced motion sets durations to **1 ms**, not 0 and not `transition: none` | `transitionend` / `animationend` still fire, so no JS state machine stalls waiting for an event that never comes. |
| `material.css` §0 registers `--lg-clip-margin` as a `<length>` alias | `overflow-clip-margin` silently computes a `calc()` to `0px` in this Chromium. Remove the alias and every focus ring at a surface's edge is clipped, with no warning. |
| The sheen `::after` sits at `z-index: -1` | Paint order puts it on the tint and under the text. Move it above the text and `plus-lighter` adds white to the glyphs too, and every contrast number falls. |
| `.lg-scroll-edge` uses `contain: layout size style`, **not** `paint` | Paint containment creates a *backdrop root*, which cuts child `backdrop-filter`s off from the page and renders the whole effect as nothing. Same reason opacity is on each layer and never on the container. |
| `border-control` is `--n-400` in **both** themes | `n-500` on `n-800` measures 2.65:1 and fails the 3:1 non-text floor. This was caught in verification; it is not "one step in from the ink". |
| `data.css` components are never `.lg-l1/2/3` | **Rule 1 of the design system**, and it is a correctness constraint, not a style preference: data-encoding colour on a translucent surface changes apparent value with the backdrop. If a review says "this card would look better as glass", the answer is DESIGN.md §0, not a compromise. |

### 7.2 Things that look fine and are fragile

**Naming collisions that will bite you at 2 a.m.**

- **Two modules named `pipeline` in Exhibit A.** `exhibit_a/pipeline.py` is the whole-case facade
  (`run_case`); `exhibit_a/retrieve/pipeline.py` is the retrieval funnel. Import the full path.
- **Two classes named `MissedEstimate` in Exhibit A.** `calibrate/stats.py:450` is a population
  Horvitz–Thompson estimate over judged events; `exhibit/build.py:76` is derived from the manifest
  alone as `selected × precision × (1−recall)/recall`. **Same name, different fields, different
  arithmetic**, and both print "about N missed" to a user. `from … import MissedEstimate` gets you
  whichever you typed last. Rename them `PopulationMissedEstimate` / `ManifestMissedEstimate`
  before you confuse them.
- **`.lg-ab` is taken.** It is the ablation heatmap, not an action bar.
- **Reliability band names do not match token names.** `report/common.py::reliability_band` returns
  `stable | moderate | unstable | unusable`; the CSS tokens are `--reliability-good | -caution |
  -critical`. Map them explicitly and once: stable→good, moderate→caution, unstable→critical,
  unusable→critical. Do not rename either side.

**Silent-wrongness hazards**

- **`select_autoescape`'s defaults are wrong for `.j2` templates.** It matches the *final* suffix,
  so `"letter.html.j2".endswith("html")` is `False` and autoescape is silently **off** for exactly
  the templates where it is a security requirement. `mailroom/card/render.py:60` documents this and
  passes `enabled_extensions=("html.j2",)`. There is no warning if you get it wrong; you just start
  serving OCR text as markup.
- **`data.js`'s Benjamini–Hochberg default disagrees with the product's alpha.**
  `benjaminiHochberg(pvalues, q = 0.1)` and `new Ablation({q = 0.1})` default to 0.1;
  `StatsConfig.alpha` defaults to **0.05** and is recorded per run in `result.manifest.stats.alpha`.
  Always pass the run's own value, and write a test comparing the JS decision to Python's
  `effect.significant` for every sentence of a real `result.json`. **Two FDR implementations that
  disagree on one sentence is the worst bug this product can have, and neither side will complain.**
- **A backend wrapper must pass through `.name`.** Both `run_id_for(document, backend_name, grid)`
  and Exhibit A's manifest hash or record it. A `PausableBackend` or `SlowBackend` that reports its
  own name gets its own cache directory, misses every resume, and writes a manifest naming a thing
  that does not exist.
- **`as_of` must be one value per request.** Mailroom's bands come from SQL over `due_date` while
  countdowns come from `Archive._refresh_countdown`. Two dates in one response produces
  "THIS WEEK / 3 days ago". Thread one value.
- **Never render a card that has not been through the archive.** `add_card` redacts the whole
  `card_json` blob; a freshly built `ActionCard` carries the real SSN in `fact.raw_text` by the
  provenance invariant. The current upload flow is correct because it 303s to a route that reads
  from the archive. **Any "preview" screen breaks that.**
- **Exhibit A judgments are `INSERT OR REPLACE` and never cleared.** Judge with `keyword`, then
  judge with `ollama`, and the ~97 unjudged-by-the-second-backend keyword scores **survive and mix
  silently**. `calibrate` then samples a population with two judges' scores in it and estimates a
  chimera. Fix: require `--replace` or `--keep-stale` when the backend name changes.
- **`cli._build_index` rebuilds the whole vector index on every `search` and every `judge`.**
  `VectorIndex.load` is written, tested, and **never called in production code**. 1 s on 2,026
  events; minutes on a real archive, every time.
- **`svg/filters.svg` and `js/material.js` hold two hand-maintained copies of the same generator**,
  and `installFilters()` no-ops if `svg.lg-filters` already exists. Fix one and forget the other
  and half your surfaces get a different lens depending on whether the product pasted the SVG.
- **`background-attachment: fixed` is the whole trick behind the sheen.** Inside an ancestor with a
  `transform`, `filter`, or `will-change` of either, it resolves against that ancestor and the light
  field becomes panel-local. **Add a `transform` to a layout wrapper and you silently break the
  sheen across the whole page.**
- **`_advance_past_score_draws` (`simulated.py:534`) assumes `DEFAULT_RUBRIC`'s item count.**
  Correct today, silently wrong the day someone adds a fifth rubric item.
- **`StatsConfig` is not in `run_id_for`.** Two analyses with different alpha share a cache dir and
  overwrite each other's `result.json`.

**Things that only work from a source checkout**

- `exhibit-a demo` imports `tests.corpus_fixture` and mutates `sys.path`. `pip install exhibit-a`
  then `demo` gives you an operational error. It is a development feature, not a product one.
- `thousand-readers demo` locates fixtures via `Path(__file__).parent.parent / "tests" / "fixtures"`
  (`cli.py:437-441`), which under a real wheel resolves to `site-packages/tests/fixtures`. Its
  docstring currently claims it "works from any cwd once installed" — that is false. Either move
  the three fixture pairs into `thousand_readers/demo_data/` and add them to `package-data`, or fix
  the docstring.
- `GLASS_DIR = Path(__file__).resolve().parents[2] / "shared" / "glass"` works **only** because all
  three products are installed editable. Assert it at startup rather than serving 404s all
  afternoon.

**Scale limits nobody has tested**

- `iter_mbox` uses stdlib `mailbox.mbox`, which indexes the entire file in memory. Never tested
  above 409 messages; a 20 GB Takeout is unproven.
- `EventStore.sources()` groups by `source_file`, so 4,000 photos produce 4,000 coverage rows.
- `email_thread_id` threads by normalized subject only, not `References`/`In-Reply-To`. Renamed
  threads split; unrelated same-subject threads merge.
- `whatsapp._detect_day_first` reads the entire file a second time before parsing — correct, but
  O(2n) I/O on very large exports.
- `CoverageGap.start`/`.end` are the timestamps of the **bracketing events**, not the empty span's
  edges. The corpus's true hole is 2023-11-12 .. 2024-03-18 (127 days); the report says
  2023-11-10 .. 2024-03-19 (130 days). The sentence "No source contains any message between X and
  Y" is still true — `between` excludes the endpoints — but it reads as if it were the hole itself.
- `GridConfig.n_personas` is unbounded above; `sample_personas` caps at 324 (= 4×3×3×3×3, the axis
  product). `GridConfig(n_personas=400)` constructs fine, `estimate_cost` quotes you a price, and
  then the run fails.

**Untested surfaces**

- `SentenceTransformerEmbedder.embed` is `# pragma: no cover` — **never executed by any test.**
- `OllamaBackend._post_chat`, in all three products — the only sockets in the codebase, tested only
  via monkeypatch. **Nobody has ever seen any of them talk to a real daemon.**
- Every `@supports` fallback in Glass. On Chromium 141 every probed feature is `true`, so no
  degradation path in the design system has ever been exercised. The Safari/Firefox support column
  in glass.md §7.1 is stated from knowledge, not measured — no other engine was available.
- Multi-page letters in Mailroom: the code paths handle them (spans are page-local, blocks are
  classified per page) but every bundled fixture is single-page.

### 7.3 Ten deleted diagnostic pages worth restoring

Ten Glass lab pages existed at commit `6a9ea12` and were removed in a cleanup pass. They are the
evidence behind several measurements in glass.md — especially `_lens.html`, which is the page that
demonstrates B5:

```bash
cd /home/user/ai-text-classification-rnn
for f in _clip _contrast _contrast2 _focus _lab _lens _ocm _paint _perf _sheen; do
  git show 6a9ea12:products/shared/glass/$f.html > products/shared/glass/$f.html
done
```

They link `/css/tokens.css` **absolutely**, so they need `glass/` served at the server root
(`python3 -m http.server 8791` from inside `products/shared/glass`). `_lab.html` is the most useful
page in the set: it wires `?theme= ?bed= ?transparency= ?contrast= ?motion= ?glass-quality=
?glass-refraction= ?product= ?density= ?lx= ?ly= ?focus=` to `<html>` attributes.

---

## 8. IF YOU ONLY DO ONE THING

**For the repository:** commit and push the nine untracked files (§0.1) — 730 KB including the
entire Glass component and data layers and two of the four plans exist nowhere but this container.

**For Mailroom:** build the tap-to-source split view (frontends.md §7 Stage 2) — clicking "Reply
or act by September 4, 2026" and watching the letter scroll to the exact seventeen characters that
produced it is the whole product argument in one gesture, and every fact already carries the span.

**For Exhibit A:** point it at a real local model (§5.3) and write the new numbers into
`docs/plans/exhibit-a.md` §1 — precision 0.293 and 49 incidents for 9 real ones is the entire gap
between "the plumbing is provably correct", which 221 tests and a hash-verifying PDF say it is,
and "the tool is good".

**For Thousand Readers:** run one real panel against Ollama and report the split-half reliability
of a live model (§5.4, question 4) — every statistic in the product is conditional on the
instrument being stable, and that number has only ever been measured on a simulator.

**For Glass:** fix the refraction lens map (§1.3 B5) — five lines across two files, after which
every other measurement in the material layer means something.

---

## Appendix — where everything is

```
docs/
  BUILD-PLAN.md            this file — the master document
  plans/exhibit-a.md       1,469 ln  Exhibit A internals, work queue, Ollama recipe, traps
  plans/thousand-readers.md 1,445 ln Thousand Readers internals, the statistics from scratch
  plans/glass.md           1,210 ln  design-system internals: tokens, material, refraction
  plans/frontends.md       2,406 ln  the three front ends: servers, screens, build order
  FEATURES.md                463 ln  36 designed-but-unbuilt features, 12 per product
  IDEAS.md                   548 ln  the 30-idea slate; 18 survived, 3 were built
  LEFTOVER-IDEAS.txt         782 ln  the other 15, paste-ready

products/mailroom/          624 tests   README.md · SPEC.md · DEMO.md
  mailroom/llm/validate.py       the screens — the most load-bearing file in the product
  mailroom/llm/summarize.py      retry-then-fallback
  mailroom/extract/              every number on a card comes from here, with spans
  mailroom/web.py                5 routes, loopback-guarded by middleware
  tests/test_e2e_pipeline.py     the hostile-model tests

products/exhibit-a/         221 tests   README.md · SPEC.md (923 ln, the build contract) · DEMO.md
  exhibit_a/types.py             the contract — READ FIRST
  exhibit_a/pipeline.py          run_case: the whole case as one call — READ SECOND
  exhibit_a/provenance.py        rule 1's enforcement
  exhibit_a/{connectors,store,retrieve,judge,calibrate,incidents,exhibit}/   M1..M7
  exhibit_a/cli.py               M8, ten subcommands
  tests/fixtures/make_corpus.py  1,541 ln — NORMATIVE reference parsers + corpus generator

products/thousand-readers/  179 tests   README.md · SPEC.md · DEMO.md
  thousand_readers/types.py      1,109 ln, normative — READ FIRST
  thousand_readers/pipeline.py   run_panel facade — prefer this over panel.runner
  thousand_readers/stats/        the credibility core
  thousand_readers/backends/simulated.py   the ground-truth simulator
  tests/test_recovery.py         the acceptance suite — the product's evidence base

products/shared/glass/      21 node tests   DESIGN.md (1,461 ln)
  css/{tokens,material,motion,components,data}.css      base.css is MISSING
  js/{spring,material,glass-motion,glass-morph,components,data}.js
  js/spring.test.js              node --test, 21 tests
  scripts/{spring,color2,glass2,lens,gen_filters}.py    the derivations
  gallery.html · components-lab.html · data-gallery.html · motion-lab.html
```

### Before you trust any number in this document

```bash
cd /home/user/ai-text-classification-rnn
git log --oneline -5
for p in mailroom exhibit-a thousand-readers; do (cd products/$p && python -m pytest -q); done
cd products/shared/glass && node js/spring.test.js && node js/spring.js --check
cd ../../mailroom && python -m mailroom.cli scan tests/fixtures --archive /tmp/x.sqlite3
cd ../exhibit-a && exhibit-a demo --out /tmp/ea
cd ../thousand-readers && thousand-readers demo --cache-dir /tmp/tr
```

If those disagree with §1, **§1 is stale and the code is right.** Update §1.
