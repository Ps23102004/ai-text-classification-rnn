# Product idea slate

Thirty local-first AI product concepts were generated across six independent lenses, each web-audited
against what already ships, then scored by three separate judges (consumer need, small-model feasibility,
portfolio impact). Eighteen survived. Three were built: **Mailroom** (#2), **Exhibit A** (#1) and
**Thousand Readers** (#3). The other fifteen are recorded here with enough detail to build them.

Scores are 0-10. `novelty` is post-audit: it reflects what was actually found to exist, not what sounded
original. Where an audit contradicted an idea's novelty claim, the claim was rewritten rather than kept --
see each entry's *Why it is not already built*, which names real competing products.

| # | Name | Category | Effort | Scores |
|---|------|----------|--------|--------|
| 1 | Exhibit A **[BUILT]** | Privacy / Legal | 3+ weeks | need 7 / feasibility 6 / portfolio 9 / novelty 7 |
| 2 | Mailroom **[BUILT]** | Privacy / Civic | 1-2 weeks | need 9 / feasibility 7 / portfolio 8 / novelty 6 |
| 3 | Thousand Readers **[BUILT]** | Writing / Measurement instrument | few-days | need 5 / feasibility 6 / portfolio 9 / novelty 8 |
| 4 | Readpace | Media / Language learning | few-days | need 5 / feasibility 9 / portfolio 7 / novelty 8 |
| 5 | Dosebook | Privacy / Health | 1-2 weeks | need 8 / feasibility 6 / portfolio 6 / novelty 6 |
| 6 | BillHound | Privacy / Health finance | 1-2 weeks | need 8 / feasibility 6 / portfolio 8 / novelty 4 |
| 7 | Strata | Developer tools | 1-2 weeks | need 5 / feasibility 7 / portfolio 8 / novelty 7 |
| 8 | Plainsight | Accessibility / Reading | 1-2 weeks | need 6 / feasibility 7 / portfolio 7 / novelty 6 |
| 9 | Redaction QA | Privacy / Documents | weekend | need 6 / feasibility 9 / portfolio 6 / novelty 5 |
| 10 | BlastRadius | Developer tools / Security | 1-2 weeks | need 4 / feasibility 8 / portfolio 8 / novelty 4 |
| 11 | Listing Mill | Small business / Commerce | 1-2 weeks | need 7 / feasibility 5 / portfolio 6 / novelty 6 |
| 12 | Dossier | Privacy / Immigration | 3+ weeks | need 6 / feasibility 5 / portfolio 6 / novelty 7 |
| 13 | Cairn | Developer tools | few-days | need 4 / feasibility 8 / portfolio 6 / novelty 5 |
| 14 | Price Memory | Household money | few-days | need 6 / feasibility 8 / portfolio 5 / novelty 4 |
| 15 | Screenshot Harvest | Everyday chores | few-days | need 4 / feasibility 8 / portfolio 5 / novelty 3 |
| 16 | Settled | Small business | few-days | need 6 / feasibility 7 / portfolio 5 / novelty 4 |
| 17 | Restock | Household | 1-2 weeks | need 4 / feasibility 6 / portfolio 5 / novelty 6 |
| 18 | Drift | Health data | 1-2 weeks | need 6 / feasibility 7 / portfolio 5 / novelty 3 |

---

## 1. Exhibit A
*Turns 34,000 personal messages into a court-ready exhibit on one issue, offline.*  
> **Status: BUILT in this repository.**

**Category:** Privacy / Legal &nbsp;·&nbsp; **Effort:** 3+ weeks &nbsp;·&nbsp; **Scores:** need 7 / feasibility 6 / portfolio 9 / novelty 7

### The problem
Your lawyer says "send me every text about the late pickups." You have four years of iMessages with your ex, a WhatsApp export, and photos with timestamps, and people genuinely spend weekends screenshotting messages one at a time into Word. Enterprise eDiscovery does this properly but is firm-priced and would require handing an outside vendor your complete intimate archive — sexual, medical, financial, children's information, 99% of it irrelevant to the case.

### What it does
Connectors normalize every source into one local event store. You describe the issue in plain words and optionally tag 3-5 example messages; hybrid retrieval cuts 34,000 messages to a few hundred candidates, then a per-message relevance pass with a visible calibration step (hand-label 40, see the precision/recall curve, pick your own threshold) narrows further. Hits are clustered into incidents by time-gap segmentation so you get nine events, not forty disconnected lines. Output is a Bates-numbered exhibit PDF with verbatim message text copied by code and never rewritten by the model, plus a coverage report telling you which date ranges your archive is missing.

### Architecture
Python service behind a Tauri shell, plus a CLI. Connectors: macOS Messages chat.db via SQLite including NSKeyedArchiver/typedstream decoding of attributedBody (where modern message text actually lives), WhatsApp _chat.txt/zip, Google Takeout mbox via python mailbox, Instagram/Facebook JSON, Android SMS XML, photo EXIF via Pillow/exiftool. One normalized SQLite events table (sender, ts, body, thread, attachment path, source file + row id). Retrieval: SQLite FTS5 BM25 + sqlite-vec with bge-small-en-v1.5 embeddings served by llama.cpp. Relevance: Ollama with a JSON grammar. Calibration and threshold sweep in scikit-learn — direct continuity with the builder's GRU classifier notebook. Exhibit PDF via WeasyPrint or ReportLab.

### Model choice
Gemma 3 4B or Qwen3 4B for binary relevance plus a 12-word neutral gist, both grammar-constrained; bge-small for embeddings. The unit of work is one message plus its surrounding thread window — no long-context reasoning, and verbatim evidence is selected by code, never generated.

### Why it is not already built
The export step is a solved commodity and should not be sold: ReagentX/imessage-exporter already decodes attributedBody, and TextPort, MessageHarvest, Decipher and iMazing all run "for court / custody / divorce" landing pages — MessageHarvest already ships SHA-256 hashes and chain-of-custody, so Bates numbering and a declaration page are NOT differentiators. What is unoccupied is the middle: issue-scoped relevance selection and incident clustering across a multi-source archive. Every shipping consumer tool is a thread dumper — you pick a conversation and it prints all of it. Nothing takes "the landlord ignored the mold" and returns 40 messages out of 34,000 grouped into 9 incidents spanning Messages, WhatsApp, mbox and photo EXIF. The coverage report is a small, sharp, uncopied idea, and the architecture claim (model selects, code copies verbatim) is the correct answer when opposing counsel asks whether an AI touched the evidence.

### The demo
Point it at the public Enron corpus — half a million real emails, no private data required — type a claim, and watch a progress bar chew through it with the network off. Ninety seconds later a Bates-numbered exhibit PDF opens: chronological, verbatim, indexed, with a coverage report.

### Riskiest part
Recall on short context: a 4B model cannot tell whether an 8-word "again?" is about the late pickup or the dishwasher, and the exhibit's whole value is not missing incidents. Three mitigations, all shippable: judge at incident-window granularity so the model sees surrounding thread context rather than an isolated SMS; make the calibration harness a first-class screen so the user sets their own recall/precision tradeoff on a visible curve; and default to high recall with human review, with the tool never claiming completeness — it reports coverage instead.

---

## 2. Mailroom
*Photograph any official letter; get a plain-language action card and a dated deadline.*  
> **Status: BUILT in this repository.**

**Category:** Privacy / Civic &nbsp;·&nbsp; **Effort:** 1-2 weeks &nbsp;·&nbsp; **Scores:** need 9 / feasibility 7 / portfolio 8 / novelty 6

### The problem
An immigrant family or an 80-year-old gets a stack of mail: a Medicaid redetermination notice, an IRS CP2000, a USCIS request for evidence, a collections letter, and three pieces of scam mail engineered to look identical to the real ones. The letters run at a 14th-grade reading level, the deadline is buried in paragraph six, and missing it means losing coverage. Today the family pays a strip-mall preparer $150 to read the letter, waits weeks for a nonprofit appointment, or ignores it — and nobody sane pastes a letter carrying their A-number and SSN into a chatbot.

### What it does
Drop photos into a watched folder or send them from a phone over the LAN. Each letter gets an action card in the reader's own language: who sent it, what it says in four grade-5 sentences, the deadline, the amount, what to do next, and whether it is real. Deadlines become an .ics feed with reminders at minus 7, 3 and 1 days. A 'documents to gather' checklist is derived from any request-for-evidence block, and everything lands in a local full-text archive so "what did SSA send me in March" becomes a search.

### Architecture
Tauri desktop app + Python sidecar. OpenCV deskew/dewarp, PaddleOCR or Tesseract with layout blocks. Sender identification: letterhead regex plus rapidfuzz against a bundled JSON registry of ~300 senders carrying their real return-address ZIPs, payment methods and domains. The model does closed-set block classification under a GBNF grammar. Every fact is extracted by classical parsers — currency regex, dateparser anchored to the notice date, checksum-aware case/account patterns — and templated into the card, so the model physically cannot hallucinate a number. Translation runs on a dedicated offline NMT model (Argos Translate / OPUS-MT via ctranslate2, or NLLB-200-distilled-600M), NOT the LLM, which is the fix for the low-resource-language ceiling every multilingual local-AI pitch trips over. Scam score from rules: payment-method mismatch against what the agency actually uses, Levenshtein distance from any printed URL to the real domain, return-ZIP versus claimed sender. ICS via icalendar, archive in SQLite FTS5.

### Model choice
Gemma 3 4B or Qwen3 4B for block labeling and a four-sentence grade-5 explanation. Translation is handled by a 600M-class NMT model, which is both smaller and far better at Vietnamese, Amharic or Tagalog than any 4B general model.

### Why it is not already built
Document-to-deadline apps exist but are all receipts and all cloud: ReceiptShield, Reclaim, ReturnTrack, Warranto, ScanTicket, and Orlo for UK households — every one is a phone camera pointed at a paper receipt. Government-letter explainers exist as cloud chatbots you would have to trust with an SSN. Local folder-watchers with LLMs (Sortio, ai-file-organizer) produce filing, not obligations. What is genuinely unoccupied: identifying the sender against a registry rather than asking a model to know it, scoring look-alike scam mail with rules instead of vibes, templating every number in deterministically, and translating offline with a real NMT model. The scam-versus-real judgment on mail designed to impersonate an agency is the piece no incumbent offers at all.

### The demo
Airplane mode on. Twenty pieces of mail scanned in one pass; the screen fills with dated Spanish action cards, and one is flagged red: "This is not from the IRS. The IRS never asks for gift cards, and this return address is in a different state from the one printed on the letterhead."

### Riskiest part
Translation quality and a sender registry that goes stale silently. Mitigations: use a dedicated NMT model rather than the LLM, and always show the original English sentence beside the translation so a bad rendering is visible rather than authoritative; ship the registry as a versioned JSON data file the community can PR against, with the app degrading to "unknown sender" rather than guessing. The scam module never says "this is safe" — only "matches" or "does not match what this agency actually does."

---

## 3. Thousand Readers
*Measures which sentence costs you, by deleting it and re-running the panel.*  
> **Status: BUILT in this repository.**

**Category:** Writing / Measurement instrument &nbsp;·&nbsp; **Effort:** few-days &nbsp;·&nbsp; **Scores:** need 5 / feasibility 6 / portfolio 9 / novelty 8

### The problem
Before you send the cover letter, the grant abstract, or the pitch email, you want to know which specific line is the problem. Real feedback is slow, expensive and n=1 — one friend's opinion delivered as vibes. Every AI feedback tool on the market asks the model to introspect ("this is where I lost interest"), which is the single least reliable thing a language model does.

### What it does
It uses the model as a Monte Carlo instrument, not an oracle. Personas are sampled along explicit axes (role, seniority, skepticism, time pressure, domain familiarity); each fills a fixed rubric under constrained decoding. Then the actual idea: leave-one-out ablation — recompute the whole panel on variants with each sentence removed — so every sentence gets a measured score delta with a bootstrap confidence interval rather than a model's self-report. Objection free-texts are embedded, clustered and labeled, giving you the five things readers object to ranked by how many said it. The report opens with a split-half reliability number so you know whether the instrument is stable before you trust a single delta.

### Architecture
Python CLI emitting a self-contained HTML report. llama.cpp server with a shared persona system prompt and prompt-prefix caching so the persona preamble is prefilled once; GBNF grammar pins the rubric output. numpy/scipy for bootstrap CIs, per-persona z-scoring against that persona's own unablated baseline read (so a grumpy persona cannot skew the panel), and Spearman-Brown split-half reliability. sentence-transformers bge-small + scikit-learn KMeans for objection clustering, one LLM call per cluster to name it. Jinja2 renders the ablation heatmap over your document.

### Model choice
Qwen3 1.7B or Gemma 3 4B — deliberately small. The statistical power comes from N, not from any single read being smart, and averaging over thousands of samples cancels most small-model noise. This is the rare product where a small free model is arguably better, because it is the only thing that makes the sample size affordable at all.

### Why it is not already built
The synthetic-panel category is funded and crowded — Aaru (Series A, ~$1B headline valuation), Synthetic Users, Evelance, Viewpoints.ai, Qualtrics Edge Audiences, Simile — and the writing flavor is taken too: ProWritingAid's Virtual Beta Reader and CipherWrite's free AI Beta Reader both already report "the exact spots where readers would put the book down." Academically SimAB and Proxona cover persona-conditioned panels. What no product and no paper does, and I looked hard: per-sentence leave-one-out ablation as causal attribution. Every competitor asks the model to report which sentence lost it; this measures it by intervention. The surrounding rigor — per-persona baseline normalization, confidence intervals, a reliability statistic — is likewise absent from the commercial tools, which is exactly why their output reads as vibes. The loudest voice in this market is the backlash against Aaru; error bars and an explicit refusal to claim external validity are the opening that creates.

### The demo
The ablation heatmap: your cover letter with one sentence glowing red and a caption reading "removing this sentence raises callback intent 22% (95% CI 14-29%) across 800 reads; 61% of objections cluster on: sounds like a template." Above it, the reliability line: "split-half r = 0.81 — this panel is stable."

### Riskiest part
Compute and validity, and the original framing was wrong about both. The naive 400 personas x 30 sentences x 3 repeats grid is roughly 100,000 reads of a 2k-token document — weeks of CPU wall clock, not an overnight run. The scoped grid is the product: single-page documents, 25 sentences maximum, 24-40 personas, 2 repeats, prefix-cached persona preamble — about 2,500 short reads, genuinely an overnight job on a laptop and twenty minutes on any GPU. On validity: never claim the panel predicts human behavior. Ship split-half reliability (which is honest, cheap, and provable), state plainly that this measures what the model believes readers do, and let the intervention design carry the credibility the competitors' oracle framing cannot.

---

## 4. Readpace
*Rewrites only the subtitles that scroll past faster than you can read.*

**Category:** Media / Language learning &nbsp;·&nbsp; **Effort:** few-days &nbsp;·&nbsp; **Scores:** need 5 / feasibility 9 / portfolio 7 / novelty 8

### The problem
Auto-generated and many official subtitle tracks run at 20-25 characters per second against a professional standard of 15-17, and split mid-clause across shot cuts. Language learners, slow readers and older viewers physically cannot finish a line before it vanishes, so they rewind constantly or give up. Professional subtitlers fix this by condensing text to a reading-speed budget — a taught, billable, slow manual craft that no consumer tool automates.

### What it does
Point it at a file or a folder. A classical engine does the structural work first: per-cue chars-per-second against your target, cue merging and splitting at clause boundaries, minimum display duration, line-break balancing, and re-timing so no cue straddles a shot change. Only cues still over budget reach the model, with a hard character budget. A verification pass requires numbers, proper nouns, units and negation to survive; failures retry at a tighter budget, then fall back to a deterministic filler-stripping compressor. Optional second pass produces a CEFR-leveled track plus a timed glossary track that glosses idioms for learners. Output: a new SRT, a side-by-side diff, and a report with before/after CPS histograms and the model rejection rate.

### Architecture
Python CLI plus a small Textual or Tauri UI. ffmpeg for track extraction and its select='gt(scene,0.4)' filter for shot-change detection; pysubs2/srt for the cue model; pyphen for syllables; a spaCy sentencizer for clause boundaries. Constrained generation via Ollama or llama.cpp with a hard max-token cap. Verification: regex over numbers/units/currency, a proper-noun set diff, and an explicit negation-token check. Fallback compressor driven by a filler and discourse-marker stoplist. Matplotlib into a self-contained HTML report.

### Model choice
Gemma 3 4B or Qwen3 4B. Each call is one cue under ~120 characters rewritten shorter under an explicit budget — the shortest, most constrained generation task there is, and the place small models match frontier models.

### Why it is not already built
The field splits cleanly and the gap between the halves is real. Subtitle Edit (the dominant free editor) has a sortable CPS column that flags cues over 17 CPS but will not rewrite them, and a swarm of CPS calculators only measure. The entire LLM-subtitle open-source ecosystem — llm-subtrans, rockbenben/subtitle-translator, ai-subtitle-translator — is translation, not condensation. CueAlign is the closest commercial competitor and does condense, but at generation time as an AI subtitle generator, not as a retrofit for files you already have. Nothing takes an existing SRT and rewrites only the over-budget cues under a hard budget with a fact-preservation gate. Shot-change alignment (a professional standard essentially no automated tool respects) and the negation check are what make it credible past hobby-tool status. Be honest about the framing: UCL eye-tracking work (Szarkowska et al., PLoS ONE) found no comprehension benefit from edited-down subtitles for deaf viewers, so pitch this at language learners and professional subtitle QC, never at accessibility.

### The demo
Split screen: the original caption still half-unread when it disappears, next to the fitted one that lands comfortably. Then the before/after CPS histogram for an entire film sliding under the threshold line, with the model rejection rate printed underneath.

### Riskiest part
Small models are genuinely bad at obeying exact character budgets and will overshoot repeatedly, pushing a large fraction of cues onto the dumb fallback compressor. This degrades rather than breaks the product, and the honest handling is the differentiator: budget-aware retry at a tighter target, a hard token cap on the decode, and publishing the rejection rate and mean compression ratio in the report so the user sees exactly how much of the file the model actually improved.

---

## 5. Dosebook
*Eleven pharmacy label photos in; one large-print chart and a duplicate-ingredient warning out.*

**Category:** Privacy / Health &nbsp;·&nbsp; **Effort:** 1-2 weeks &nbsp;·&nbsp; **Scores:** need 8 / feasibility 6 / portfolio 6 / novelty 6

### The problem
An adult child ends up managing a parent on eleven prescriptions from four prescribers and two pharmacies. The complete list exists only as eleven sticker labels, so nobody has one, and the hospital asks for it at every visit and gets a guess. The dangerous part is boring: brand and generic names hide the same active ingredient, so a Norco plus over-the-counter Tylenol plus a cold medicine can stack acetaminophen with nobody noticing.

### What it does
Photograph each label; OCR plus constrained extraction produces one record per drug, and the sig string ("1 tab PO BID PRN pain") is parsed into a machine schedule. Every extracted field is shown beside the cropped label region for one-tap human confirmation, so the caregiver is the verification layer by design. Drug strings resolve against a bundled RxNorm extract to canonical active ingredients, and duplicate-ingredient detection plus daily-maximum arithmetic run in plain code against those tables with the source row shown as the citation. Output: a one-page large-print chart for the fridge, a refill forecast from quantity divided by daily dose, and an appointment packet PDF. The daily adherence-logging grid is deliberately cut — that loop has failed in every caregiving app ever shipped and it is not what makes this useful.

### Architecture
Tauri shell + Python. PaddleOCR with per-word boxes. Gemma 3 4B under a JSON grammar for two bounded extractions per label: the label fields, and the sig-to-schedule translation. RxNorm RRF files from NLM loaded into SQLite for ingredient resolution and ingredient-set comparison. Duplicate detection, daily-max totals and refill arithmetic in pure Python against the tables. WeasyPrint for the print artifact, which is the actual deliverable.

### Model choice
Gemma 3 4B, two ≤200-token structured extractions per label with grammar constraints. The model's known weakness — confidently wrong medical knowledge — is engineered out: it only reads text off a photo and never asserts a clinical fact.

### Why it is not already built
The reminder and tracker layer is saturated (Medisafe with its caregiver Medfriend, MyTherapy, CareMinder), and single-label reading exists commercially (Veryfi's prescription label OCR API, consumer med-scanner apps). Reconciliation and normalization are well covered in research and OSS (MedXN, jherskovic/MedRec, pillchecker-api). Printable charts exist only as blank static templates — the FDA ships a "What I'm Using" form precisely because the problem persists. Nothing closes the loop from a shoebox of labels from different pharmacies plus the OTC bottles to one populated, ingredient-deduplicated, printable artifact, offline. Interaction checking, pill identification and refill reminders are NOT novel here. The defensible claim is architectural: the model reads, code decides — which is the only viable answer in a category where a hallucinated maximum daily dose is a lawsuit.

### The demo
Eleven photos in, one page out, wifi off, and a red flag reading: "Norco and Tylenol Extra Strength both contain acetaminophen. Combined scheduled daily total exceeds the label maximum. Confirm with the pharmacist."

### Riskiest part
Curved amber-bottle photos give drug-name OCR errors on exactly the field where hydroxyzine versus hydralazine matters, and RxNorm matching amplifies a one-character slip into a confidently wrong ingredient. Mitigation is structural, not statistical: never auto-accept a drug string, restrict matching to the RxNorm vocabulary with an edit-distance ceiling and always show the top three candidates against the cropped image, and refuse to render the chart until every drug is confirmed by a human. The app states on every screen and on the printout that it is not a clinical decision tool.

---

## 6. BillHound
*Matches your itemized hospital bill against your EOB and finds what nobody adjudicated.*

**Category:** Privacy / Health finance &nbsp;·&nbsp; **Effort:** 1-2 weeks &nbsp;·&nbsp; **Scores:** need 8 / feasibility 6 / portfolio 8 / novelty 4

### The problem
An ER visit for a broken wrist produces a $6,200 itemized bill and an EOB saying you owe $1,900. Buried in it: an X-ray billed with 3 units against an NCCI unit cap of 2, a surgical tray billed separately from the procedure it bundles into, and a $340 line the insurer never adjudicated at all. Your options today are a billing office that stonewalls, or a cloud negotiation SaaS that takes 20-35% of savings and requires uploading documents full of diagnosis codes.

### What it does
Ingest bill and EOB PDFs or phone photos; word boxes are column-clustered into candidate line-item tables classically, then the model normalizes one row at a time into typed JSON. A deterministic rules engine runs against bundled public CMS data — NCCI procedure-to-procedure bundling pairs, Medically Unlikely Edit unit caps, and PFS/OPPS benchmark rates — flagging unbundling, unit-cap violations, duplicates and charges far above the Medicare benchmark. Then the part that actually finds money: bill lines are matched to EOB lines as an assignment problem, surfacing charges the insurer never saw and balance billing that violates the No Surprises Act. It ends with a dispute letter and a phone script citing the specific rule rows.

### Architecture
FastAPI with a drag-and-drop UI, packaged as a single binary with PyInstaller. pdfplumber for born-digital word coordinates, PaddleOCR for scans, x-position histograms for column clustering (no model). Ollama with format:json for row normalization plus a validator that re-parses currency and checks the code against the HCPCS set, with one retry. scipy.optimize.linear_sum_assignment over a (code, date, amount) similarity matrix for EOB reconciliation. bge-small embeddings for fuzzy description-to-code matching. Bundled data: CMS NCCI PTP and MUE files, HCPCS Level II (public domain), CMS fee schedules. Deliberately not bundled: AMA CPT descriptors.

### Model choice
3-4B with constrained decoding, ~200 tokens of context per call for a single table row. The model never reasons about medicine or billing law — every dollar claim comes from a CSV lookup and every citation from an NCCI/MUE row.

### Why it is not already built
The CMS-rules-engine half is table stakes now and claiming it as novel is simply false: BillAudit AI, OrbDoc Bill Analyzer, MediHelp, NilesAI, Bill Bodyguard and SolidAITech all ship CPT decode plus NCCI bundling plus MUE caps plus fee-schedule benchmarking plus a dispute-letter generator, and Goodbill, Resolve and CoPatient monetize a percentage of savings. Two things survive. First, true local-first: every named competitor is a web upload and several are lead-gen for negotiation services, so "your PHI never leaves the laptop" is a wedge none of them can copy without abandoning their business model. Second, bill-to-EOB reconciliation via assignment matching — nearly every tool audits the bill alone, and matching against the EOB to surface unadjudicated charges is the least-served step and the one that finds real money. Reposition around offline plus reconciliation, or do not build it.

### The demo
Airplane mode on stage, two PDFs dragged in, forty seconds later: "6 flagged lines, $1,840 in likely overcharges," each with a plain-English reason and a rule citation ("73110 billed 3 units; NCCI MUE cap is 2"), plus a ready-to-send appeal letter.

### Riskiest part
Two real hazards. Extraction accuracy on scanned itemized bills is nowhere near the "high 90s" the original pitch assumed, and one misread unit count produces a confidently wrong overcharge claim — mitigate by showing every flagged line next to its cropped source region and requiring confirmation before it enters the letter. And the licensing hole is genuine: AMA CPT descriptors are not redistributable, so ship code numbers and public CMS rows only, and render descriptions from the text on the user's own bill rather than from a bundled table. Getting that distinction right is itself a strong interview answer.

---

## 7. Strata
*why src/billing.py:210-224 — the real story of why those exact lines exist.*

**Category:** Developer tools &nbsp;·&nbsp; **Effort:** 1-2 weeks &nbsp;·&nbsp; **Scores:** need 5 / feasibility 7 / portfolio 8 / novelty 7

### The problem
You find a six-line block that makes no sense: a hardcoded sleep(0.25), a retry count of 3 with no comment, an if user.id == 4173 special case. git blame gives you one commit, "fix bug", 2021, by someone who left. Getting the real story means hand-walking git log -L through two file renames and a repo-wide Prettier run. Nobody has ninety minutes, so the weirdness gets cargo-culted forever, or gets deleted in a cleanup and causes the exact outage it was preventing.

### What it does
strata index warms a per-commit cache overnight. Then why file:start-end walks true line provenance through renames, skips whitespace-only and format-only commits so a repo-wide reformat cannot hijack the blame chain, folds in PR bodies and review comments imported once via gh, and prints a narrative timeline. Classical detectors run alongside with no model involved: revert-then-restore cycles, commits reverted within N days, and churn hotspots. An editor extension renders the same story as a lens over the selection.

### Architecture
CLI over libgit2 (pygit2 or the Rust binding) for the line-range walk with rename following. Format-only detection by normalized-diff hashing — strip whitespace and re-hash both sides, and if they match, the commit is cosmetic. One-time gh api import of PR bodies and review threads into SQLite. Map-reduce with Ollama: one bounded call per commit (the touched diff hunk plus the message, truncated to the relevant region) producing one sentence, cached permanently by SHA, then a final compose over roughly ten pre-summarized sentences. VS Code / Neovim extension as the second surface.

### Model choice
2-4B. One diff hunk plus one commit message in, one sentence out; the compose step sees sentences, never diffs. Per-SHA caching means the expensive pass happens once per repository ever, so tokens/sec is irrelevant.

### Why it is not already built
Nothing does this job. gitwhy is 100% local but reads Claude Code and Codex session transcripts off disk, so it only works for AI-written code going forward and never touches git history. gitlore summarizes commits repo-wide, not per line. hercules and git-of-theseus do aggregate statistics. VS Code's Timeline and git blame -M/-C are the manual baseline. Two design decisions are the actual moat: the normalized-diff hash that keeps a gofmt sweep from hijacking the chain (without it the tool confidently tells you a line exists because of a 2023 linting pass, which is worse than useless), and the PR-comment import, because the argument is where the "why" actually lives and the commit message is usually a lie by omission. Honest risk: Cursor, Copilot or Claude Code could ship "explain this code's history" in a sprint, so build it as a free OSS CLI for reputation, not as a business.

### The demo
Point it at the ugliest line in a famous open-source repo — publicly verifiable, no private data needed — and get back the revert, the incident, and the reviewer's comment saying the vendor never fixed it.

### Riskiest part
Output quality is hostage to commit-message quality, and most repos are full of "fix bug." The fix is to refuse to narrate: when a commit's message and diff carry no intent signal, print the raw facts and say so explicitly rather than generating confident mush. Score each repository up front on archaeology quality (PR-comment coverage, message length distribution, revert density) and tell the user what kind of answer to expect before they run it.

---

## 8. Plainsight
*Simplifies only the hard sentences, and proves it changed no numbers or negations.*

**Category:** Accessibility / Reading &nbsp;·&nbsp; **Effort:** 1-2 weeks &nbsp;·&nbsp; **Scores:** need 6 / feasibility 7 / portfolio 7 / novelty 6

### The problem
A community-college student with dyslexia has to read a 4,000-word insurance policy, a syllabus, and a dense chapter every week. Existing "simplify this page" tools rewrite the entire page in one shot, which is exactly when a small model quietly drops a "not", changes $1,200 to $1,000, or invents a clause — catastrophic on a document about money or medication. Meanwhile the genuinely useful accessibility features live in unrelated extensions that know nothing about difficulty and apply uniformly to easy and hard text alike.

### What it does
On an explicit trigger, it scores every sentence classically and rewrites only the 10-25% above your chosen grade threshold. Then the load-bearing part: a verification gate extracts every number, unit, date, currency amount, proper noun and negation token from the original and requires each to survive; a failure gets one retry, then the original sentence stays, marked with a dotted underline meaning "too risky to simplify." Around it sits a pure-classical layer — syllable-boundary coloring, adjustable spacing and rulers, a focus tunnel, a pinned three-bullet gist — plus hard-word glosses cached per domain so a re-read is instant.

### Architecture
MV3 extension plus a local sidecar to Ollama. Readability.js for extraction, sentence segmentation, then difficulty scoring from the Dale-Chall familiar-word list, syllable counts via a hyphenation dictionary, clause depth and passive markers. Rewrites are length- and grade-budgeted; verification diffs normalized entity and number sets between original and rewrite. IndexedDB caches glosses per domain. A companion "drop a PDF" local reader page handles coursework and government PDFs, where a few seconds of latency is expected.

### Model choice
3-4B. One sentence in, one shorter sentence out with an explicit length and grade budget — the easiest possible generation task and the one where a 4B matches a frontier model. Difficulty scoring, syllabification and the fact check are all deterministic code.

### Why it is not already built
Adjacent tools exist and should be named: Helperbird ships "Simplify Text" at a reading level you choose, Dyslexia Reader ships select-text AI simplification, and DistiLlama already pairs Readability.js extraction with a local LLM. The verification machinery exists only as research (HalluEntity, RefChecker, entity-preservation metrics) and is wired into nothing that ships. Two things are unoccupied: selective sentence-level triage, which is what makes a 4B viable both economically and qualitatively, and a verification gate with a visible failure state. Shipping a tool that openly refuses is the product insight, and it answers the exact adoption blocker a peer-reviewed Frontiers in Computer Science study named — enthusiasm limited by LLM accuracy. Honest risk: Helperbird has distribution and could bolt this on, so the defensibility is being the open, community-endorsed tool rather than the code.

### The demo
Drag the grade slider from 14 to 6 on a wall of insurance legalese and watch it reflow live, with a green badge reading "0 facts changed — 37 numbers preserved" and two sentences left deliberately untouched and underlined because the gate could not prove them safe.

### Riskiest part
Latency. The original pitch's "score and rewrite every paragraph you scroll past, continuously" does not survive CPU-only inference — text mutating under the reader's eyes seconds after they have read it gets the extension uninstalled the same day. The fix is a scoping decision, not an optimization: explicit trigger, process the article once with a progress bar, cache per URL, and make the PDF reader mode the primary surface where a few seconds of wait is the expected cost of a 4,000-word document.

---

## 9. Redaction QA
*Proves whether a redacted PDF is actually redacted, or still copy-pasteable.*

**Category:** Privacy / Documents &nbsp;·&nbsp; **Effort:** weekend &nbsp;·&nbsp; **Scores:** need 6 / feasibility 9 / portfolio 6 / novelty 5

### The problem
Law firms, federal courts and major newspapers have all published "redacted" PDFs where the black rectangles are drawn over live text — anyone can select all, copy, and read what was hidden. People draw boxes in Preview and believe they are finished. Every tool in this space produces redactions; nothing audits them, which is why the same failure keeps making news.

### What it does
Point it at any redacted PDF — from Acrobat, from Presidio, from a court docket, from your own pipeline. It re-extracts the text layer beneath every black region, re-OCRs the rendered page, and checks for incremental-update history, embedded page thumbnails, XMP and document metadata, and attached original files, then emits a pass/fail report naming exactly what is recoverable and by which route. A second mode performs the burn itself: rasterize at 300dpi, composite opaque rectangles, discard the text layer entirely, strip metadata and update history, and re-OCR only the surviving text so the file stays searchable.

### Architecture
Python CLI plus a drag-and-drop window. pypdfium2/pdfplumber for text with bounding boxes; PyMuPDF to find filled vector rectangles and any text whose bbox falls beneath one; incremental-update detection by scanning for multiple %%EOF markers and xref generations; pikepdf and exiftool for metadata and embedded files; Tesseract for the OCR round-trip on the rendered output. The local model is strictly a recall booster: per-line span tagging for context-dependent PII regex cannot get (a child's name, "the address above the signature line"), with every emitted span string-verified against the source line so hallucinated spans are silently dropped.

### Model choice
2-4B for line-granularity span tagging, which keeps it fast on CPU-only laptops. Deterministic detectors own the high-precision categories: Luhn-validated cards, ABA routing checksums, IBAN mod-97, contextually gated SSN patterns.

### Why it is not already built
The detect-and-burn pipeline is crowded and the original pitch's novelty claim was wrong on both halves. PII Blackout markets burn-in redaction with human review and verification; Local PDF Redactor is fully offline true redaction with built-in PII detection; Philterd Phileas is an open-source on-device PII engine with a shipping desktop app; Presidio is the standard. The clipboard-guard half is equally taken — PasteSecure, Privacy Guardrail (from DFKI), LLM Guard, Prompt Seal — and should be dropped entirely. The one sliver nobody sells is the verifier: a tool that audits somebody else's redaction output across the text layer, the OCR round-trip, metadata, thumbnails and incremental history, and produces an auditable report. That is a small, standalone, open-source tool with a demo nobody forgets.

### The demo
Open a real published court filing on screen, select all, copy, paste — the redacted name appears. Then the report: "3 of 14 redactions recoverable via text layer, 1 via embedded page thumbnail, 2 via a prior incremental save."

### Riskiest part
The verifier can only prove you destroyed what you decided to redact — it cannot prove the detector did not silently miss a name, which is exactly the recall the small model is weakest at. The mitigation is scoping the claim precisely: the report says "these 14 spans are unrecoverable by these five routes," never "this document is safe." Keep the model as a labelled recall booster stacked on regex, and report recall rather than implying it.

---

## 10. BlastRadius
*Finding the leaked key is easy; this tells you how far it already spread.*

**Category:** Developer tools / Security &nbsp;·&nbsp; **Effort:** 1-2 weeks &nbsp;·&nbsp; **Scores:** need 4 / feasibility 8 / portfolio 8 / novelty 4

### The problem
"There is a secret in this file" is the easy half. The hard half is blast radius: is that blob still reachable from any ref, which tags and release branches contain it, was it ever pushed, does deleting it from main help at all, and what is the rotation order. And the one thing you absolutely cannot do to answer that is paste the candidate secret into a chatbot — that is the exfiltration event you were trying to prevent.

### What it does
Detects candidates over the working tree and the full object graph, then computes reachability with pure git plumbing: every commit containing that blob, every branch and tag whose history reaches those commits, whether it is live or only dangling, whether it exists on a remote-tracking ref (meaning it is already public), first-introduced and last-seen dates, and the author. It ends with a rotation runbook — the provider-specific revoke command, the exact git filter-repo invocation with the real paths, and a note about who cloned after the introduction date. A local model annotates each candidate with a constrained enum and a one-line reason, but can only re-rank, never suppress, so recall never drops below the raw scanner.

### Architecture
Single-binary CLI over libgit2. git rev-list --all plus a packfile walk to reach long-deleted-but-still-reachable blobs; gitleaks-compatible rules plus entropy heuristics for detection; ref ancestry via merge-base computation for the reachability table. Ollama for the annotation pass with ±15 lines of context and a flag for whether the path sits under tests/, fixtures/, docs/ or examples/. Terminal report plus a standalone HTML report with a reachability graph. Pre-push hook as the second surface.

### Model choice
2-4B, short-context classification with a strong structural prior — filename plus twenty lines distinguishes AKIAIOSFODNN7EXAMPLE in a docs snippet from a live key in config/prod.py. Output is a constrained enum so a tiny model cannot ramble.

### Why it is not already built
Be blunt about what does not survive. gitleaks and detect-secrets are already local-only, so "the only scanner that never sends your secrets anywhere" is not a claim. trufflehog's live credential verification solves false positives better than any classifier can — an LLM guessing whether a key is real is strictly worse than asking the provider — so LLM triage must be a supporting feature, not the headline. And GitGuardian literally publishes a post titled "Blast Radius: What a Leaked Secret Breaks" and ships occurrence counts, validity checks and remediation playbooks behind an enterprise SKU with a server. The honest positioning is: GitGuardian's blast-radius and remediation output as a free local CLI, with the git-plumbing reachability report as the product and the model as annotation. That is a legitimate OSS niche, not an invention.

### The demo
blastradius scan . prints "AWS key introduced 2023-04-11 by @jdoe, still reachable from main, tag v2.1, and 6 unmerged branches — removing it from main will not help," with npm audit reporting zero issues in the pane beside it.

### Riskiest part
It sits on top of gitleaks rather than replacing it, so the reachability half must carry the entire pitch — and the GitHub Action story is weak, since pulling a multi-gigabyte model into a runner on every PR is minutes of cold start and cache thrash. Ship it as a local CLI and pre-push hook, make the model strictly optional, and make sure the reachability report and rotation runbook are fully useful with zero AI involved.

---

## 11. Listing Mill
*Sorts 137 unsorted product photos into 41 listings and a valid upload CSV.*

**Category:** Small business / Commerce &nbsp;·&nbsp; **Effort:** 1-2 weeks &nbsp;·&nbsp; **Scores:** need 7 / feasibility 5 / portfolio 6 / novelty 6

### The problem
A reseller photographs 40 items in an afternoon and loses the entire evening to the listing treadmill: a title under 140 characters that front-loads keywords, exactly 13 tags of at most 20 characters, a category, item specifics, and a description — forty times, in a browser form, after a full day of work. Generic AI writing tools make it worse, because they produce prose that violates the platform's field limits and has to be hand-trimmed anyway.

### What it does
The magic trick has no model in it: photos of the same item are clustered before anything else runs, by perceptual hash plus EXIF timestamp proximity plus a CLIP embedding, with a drag-to-fix grid so mistakes cost two seconds. Then a per-item vision pass extracts concrete attributes including visible flaws — accurate condition disclosure is what prevents returns. Keyword vocabulary is mined from the seller's own sold-listings export by sold-rate lift, not from generic marketplace trends. Composition runs under a per-marketplace schema with hard limits enforced by a post-validator, so nothing invalid can leave the tool. Output: the platform's own bulk-upload CSV plus renamed, ordered image folders.

### Architecture
Tauri app + Python sidecar. imagehash plus open_clip embeddings plus scipy agglomerative clustering for grouping; Pillow for EXIF. Qwen2.5-VL 3B or Gemma 3 4B multimodal via Ollama for per-item attributes under a JSON grammar, seeing only the two or three best shots. Keyword lift computed in pandas over the seller's sold CSV (TF-IDF plus a sold-rate lift score). Per-marketplace YAML profiles declare field names, hard character limits, tag counts, required item specifics and banned terms; the validator truncates at word boundaries and enforces exact tag counts.

### Model choice
3-4B VLM for concrete visual attributes only — what colour, what material, what does the tag say — never for judgment; a 4B text model for the formulaic short-form composition where small models are indistinguishable from frontier ones.

### Why it is not already built
The claim that this combination is unavailable at any price is overstated: FlowLister does batch AI photo-to-listing at 24 photos per upload, and eBay's own Magical Bulk Listing generates drafts from uploaded photos. Vendoo, List Perfectly and Crosslist own crosslisting at $29-249/month. Two of the four pillars are genuinely unserved and they are the two that matter. First, item grouping — every incumbent including eBay's own AI assumes you already sorted your photos into per-item sets, which is precisely the tedious part of a 50-item drop, and pHash + EXIF + CLIP agglomerative clustering with a drag-to-fix grid is shipped nowhere. Second, mining the seller's own sold-listings export for title-token and tag lift, since every keyword tool sells marketplace-wide trends and nobody personalizes against your own conversion history. Lead with clustering; schema-valid CSV output is hygiene, not a wedge.

### The demo
137 photos dragged in, airplane mode visible in the menu bar, and the app sorts them into 41 item cards by itself. Minutes later: 41 complete listings with green character-count meters on every field, and a CSV that imports into the bulk uploader with zero validation errors.

### Riskiest part
This has the weakest local-first claim in the set: CPU image prefill on a 3B VLM is seconds to tens of seconds per shot, so a naive 200-photo batch is an all-day grind, and a hallucinated "wool" or a wrong brand becomes a return, a refund and a policy strike. Mitigations that actually change the numbers: cluster first and send only two shots per item, so it is 41 vision calls rather than 137; make every attribute an editable chip the seller confirms; and leave brand and material blank rather than guessing when confidence is low, since a missing field costs nothing and a wrong one costs a rating.

---

## 12. Dossier
*Builds your residence and travel timeline, then audits it for the gaps forms reject.*

**Category:** Privacy / Immigration &nbsp;·&nbsp; **Effort:** 3+ weeks &nbsp;·&nbsp; **Scores:** need 6 / feasibility 5 / portfolio 6 / novelty 7

### The problem
N-400 wants five years of continuous residence and every trip outside the country with exact dates; I-485 wants every address and employer since age 16 with no gaps. The source material is a folder of phone photos, I-797 approval notices, old leases and W-2s. Six free physical-presence calculators exist and every single one makes you hand-transcribe your own trips first. Filing too early produces a denial that goes on a permanent immigration record.

### What it does
It skips the hardest input entirely: rather than OCR passport stamps, it imports the structured travel history you can download from CBP's own I-94 site, then extracts the rest from your scans. Every fact carries provenance — source file, page, bounding box, confidence. An interval-algebra engine merges address and employment spans, detects gaps and overlaps, reconciles trips, counts physical-presence days and evaluates the continuous-residence tests as explicit rules. It then fills the official AcroForm PDF, leaving low-confidence fields blank and flagged rather than guessing, and clicking any filled field pops up the cropped source image it came from.

### Architecture
Tauri desktop app + Python. CBP I-94 travel-history import for the trip record; pdfplumber and PaddleOCR with word boxes for documents; small model for document-type classification (over the top 300 OCR'd characters plus filename and layout heuristics) and per-type field extraction under a strict JSON grammar with format validators (does the date parse, is the receipt number the right shape, does the string appear in the OCR text). Interval logic in pure Python. pypdf for AcroForm field enumeration and filling against a per-form YAML mapping.

### Model choice
4B for one-document classification and a handful of fields per page, all grammar-constrained and validated. Every eligibility test, date computation and gap detection is deterministic code — the model never decides anything legally consequential, and the app says so on screen.

### Why it is not already built
Three directions cover parts of this and none meet in the middle. Boundless, SimpleCitizen and Fillvisa make you retype into their web forms and upload your file. Docketwise, INSZoom and Imagility do OCR extraction, document linking and even gap review, but are firm-priced cloud tools not sold to individuals. The six-plus free presence calculators (CitizenCalc, Immiva, n400tracker, GreenCardTrips) do the math and every one requires manual trip entry — their existence is textbook proof the demand for the math is real and commoditized, and that the input side is the unbuilt half. Scans plus I-94 import to a provenance-tracked fact store to a gap audit to a filled official PDF, offline, is unoccupied, and the click-a-field-see-the-source-crop UI is shipped nowhere.

### The demo
A red banner: "Gap detected — 2017-06-14 to 2017-09-02 has no address on file. N-400 Part 4 requires an unbroken five-year residence history," with lease thumbnails on either side of the hole, then the filled PDF where clicking any field pops the cropped source.

### Riskiest part
The original design staked everything on passport-stamp OCR, which is the single hardest input in this entire set and which Tesseract and PaddleOCR will not read at usable accuracy — the fix is to not do it at all and import CBP's own downloadable travel record instead. The remaining risk is stakes: nobody should file a naturalization application from a GitHub tool, so position it explicitly as a preparation and gap-audit tool for the attorney conversation, not a filing tool, and scope v1 to N-400 continuous residence only.

---

## 13. Cairn
*Turns three hours of messy shell history into a runbook, including what failed.*

**Category:** Developer tools &nbsp;·&nbsp; **Effort:** few-days &nbsp;·&nbsp; **Scores:** need 4 / feasibility 8 / portfolio 6 / novelty 5

### The problem
You just spent three hours SSH'd into a broken staging server. It works now, and your history holds 380 entries: 40 typos, three abandoned approaches, a dozen ls, and the four commands that actually mattered. The runbook never gets written, so the next person — often you, in four months — starts from zero. And the most valuable section of any runbook, the things that did not work, exists nowhere on earth.

### What it does
It reads the shell history Atuin already captures rather than rebuilding the capture layer, sessionizes it by idle gaps and cwd/ssh boundaries, then does the part everyone skips: aggressive classical pruning. Retry chains where a command failed and then succeeded with a small edit collapse to the success, with the failure retained as a gotcha; runs of failures followed by an unrelated approach are marked as dead-end branches; pure navigation is dropped; secret-shaped argv tokens are redacted. Twenty to forty surviving commands reach the model, which names the routine and emits numbered steps with a one-line why each, plus a "what didn't work" section built from the pruned failures.

### Architecture
CLI reading Atuin's SQLite history database (with a fallback zsh preexec/precmd and bash DEBUG hook where Atuin is not installed, capturing timestamp, cwd, exit code, duration and host). Retry-chain collapse via Levenshtein distance between consecutive failed and succeeded commands. Ollama with a JSON grammar for the runbook structure. Output as Markdown plus an optional commented bash script.

### Model choice
2-4B. By the time the model runs, the input is a short structured list with exit codes — it labels and groups, it does not reason about systems. One short call per session, so tokens/sec never matters.

### Why it is not already built
arsyadal/runbook-ai is a Rust MVP with this exact thesis including the failed-attempts section — but at one star, zero forks and unpublished to crates.io, it is corroboration that a developer reached the same idea and did not finish, not competition. Atuin is the real threat and should be treated as infrastructure rather than a rival: it already owns the SQLite history schema with exit codes and cwd, already ships Atuin Desktop runbooks with an AI assistant, and could add distillation in a sprint. Fighting it on data capture is a losing move; reading its database is the correct one. The classical pruning stage is where all the quality lives and is what nobody else does — butterfish, historai and how.sh all work on single commands in the moment, and asciinema records verbatim without distilling anything.

### The demo
A real debugging session distilled to a publishable runbook whose best line is: "Things that did not work: restarting the service alone — the unit file was stale and required systemctl daemon-reload first."

### Riskiest part
The deliverable drifts toward executable code, which is the punished category — deciding which literals become variables and writing a set -euo pipefail script that actually re-runs correctly is where a 4B produces plausible-but-broken output, and a bad replay is a second outage. Mitigation: default the output to documentation, make the executable script opt-in and always dry-run with per-step confirmation, and never promote a literal to a variable without asking.

---

## 14. Price Memory
*Walks into the retention call knowing the exact month they raised your price.*

**Category:** Household money &nbsp;·&nbsp; **Effort:** few-days &nbsp;·&nbsp; **Scores:** need 6 / feasibility 8 / portfolio 5 / novelty 4

### The problem
Two of your subscriptions went from $9.99 to $16.99 behind a "we're updating our terms" email nobody opened. When you finally call to cancel, the retention agent offers you a discount and you have no idea what you used to pay or when it changed, so you accept whatever they say. Auditing this properly means scrolling five years of email, which is why nobody ever does it, which is why the leak keeps running.

### What it does
It runs over a local mail archive, extracts merchant/date/amount triples from receipt-shaped mail, and does multi-year changepoint detection on each merchant's amount series — real time-series archaeology across a decade of receipts, not heuristics over recent mail. The output is deliberately not a subscription list. It is a per-service negotiating dossier: your full price timeline charted, the exact month each increase landed, the cumulative extra you have paid since, and a cancellation script pre-loaded with those dates and figures to quote back when the retention offer arrives.

### Architecture
Python over a local Maildir, mbox (including a Gmail Takeout export), Thunderbird store, or a one-time IMAP fetch — everything downstream is offline. Deterministic prefilter groups by sender domain and keeps only receipt-shaped mail via currency regex, keyword match and List-Unsubscribe headers, cutting 40,000 emails to a few thousand before the model runs once. Small model classifies receipt-versus-marketing and normalizes merchant strings, cached by sender-plus-subject template so 400 Netflix receipts cost one call. ruptures for changepoint detection, autocorrelation over inter-receipt intervals for cadence. Local web report with per-service price charts.

### Model choice
2-4B for short string classification and merchant normalization only. It never sees arithmetic — every claim about a price change comes from statistics on structured data, so it cannot fabricate a number.

### Why it is not already built
Be blunt: subscription discovery is a dead category and three of the four originally claimed differentiators are already shipped as free products. Gmail Subscription Price Watcher scans billing mail locally in the browser for price changes; CentryAI assigns each subscription a Zombie Score from usage patterns; Track-Subs, CostLoop, SubScan and SubTracker all do email-receipt scanning with no bank connection, marketed on exactly these privacy grounds. What is not built anywhere: multi-year changepoint detection across a full archive rather than heuristics over recent mail, and the retention-call dossier — competitors give you a cancel button or a link, never ammunition. Anything positioned as a subscription tracker is dead on arrival; this only works framed as a negotiating weapon.

### The demo
A per-service price chart with a labeled step in March 2023 and the line: "You have paid $312 more than your original rate. Quote these dates when they offer you a discount."

### Riskiest part
The blocker is ingestion friction, not AI. Rocket Money is one bank login and a tap; asking a non-technical person to point a tool at a Thunderbird store or configure an app password is a wall they will not climb for a privacy argument they only half feel. Mitigation: make a Gmail Takeout mbox the one-command happy path, since that is the file people already know how to obtain, and treat IMAP as an advanced mode.

---

## 15. Screenshot Harvest
*Dissolves the screenshot pile into lists: wifi passwords, wishlists, confirmation numbers.*

**Category:** Everyday chores &nbsp;·&nbsp; **Effort:** few-days &nbsp;·&nbsp; **Scores:** need 4 / feasibility 8 / portfolio 5 / novelty 3

### The problem
A phone holds thousands of screenshots and every one was taken as a to-do: buy this jacket, the wifi is Bramble2024, level 3 row 42, my confirmation number, the error to show IT. In the grid they all look identical, none are searchable unless you already remember the exact words, and about 85% went dead within a day. So a person keeps 11 GB of garbage AND loses the six things that mattered.

### What it does
Reframed away from "organizer," which is a saturated free-app category. This one dissolves screenshots into typed destination lists: wifi credentials to a file, purchase intents to a shopping list, receipts to CSV, parking spots and addresses to map pins, confirmation numbers to a searchable table. A deterministic liveness engine — never the model — decides what is dead: the flight date passed, the promo expired, an OTP is inherently single-use, a later screenshot supersedes this one. Nothing is hard-deleted; files move to a staging folder with a full undo journal.

### Architecture
Menu-bar app plus a local review UI on 127.0.0.1, with a LAN upload page and QR pairing because the hoard actually lives on the phone. Screenshot detection with zero model: filename patterns, exact-screen dimensions, DPI, EXIF absence. PaddleOCR reads pixels so the model only ever sees text. Ollama with a GBNF grammar for a 15-bucket intent label plus a typed payload. Liveness rules and date math in Python; near-duplicate supersession via imagehash plus text similarity. Keyboard-driven batch triage with bucket tabs.

### Model choice
2B text model over ≤300 tokens of OCR output, mapping to one of 15 labels plus three or four slots, with 8-10 few-shot examples per bucket cached in the prompt prefix. No vision model involved at all.

### Why it is not already built
This is the weakest novelty in the whole set and should be treated as such. Screenshot Cleanup AI already classifies into 60+ subcategories including receipts, orders and travel bookings; AI Screenshot Organizer buckets into bills, tickets and shopping on-device; Mirowl and PixelShot do local OCR search; Tidy, Swipe2Wipe and Mark handle deletion; cpbotha/ai-screenshot-namer and pneelamr/ai-file-organizer cover the OSS side. Two slivers survive: the deterministic liveness rule engine, since competitors delete by duplicate hash, size or age timer and nobody ships "this is worthless because the flight has flown," and payload harvesting into typed lists — the 60-category incumbent classifies a screenshot and leaves it a screenshot. The product is a screenshot-to-list extractor that happens to notice what is dead, not an organizer.

### The demo
You run it, go to bed, and wake up to: "3,412 screenshots → 2,847 dead (11.3 GB recoverable) → 565 alive: 38 things you meant to buy ($2,190 of wishlist), 12 wifi passwords, 9 parking spots, 7 confirmation numbers." Then it hands you a shopping list you never knew you had written.

### Riskiest part
The hoard is on the phone and this is a desktop app, so step zero is a camera-roll sync for a problem nobody was losing sleep over — and competitor copy shows people would rather buy more cloud storage than triage. Mitigations: the LAN upload page with QR pairing so the phone is just a scanner, and leading the pitch with harvesting (things you gain) rather than cleanup (a chore users demonstrably avoid).

---

## 16. Settled
*Chases unpaid invoices only when your bank statement says they really have not paid.*

**Category:** Small business &nbsp;·&nbsp; **Effort:** few-days &nbsp;·&nbsp; **Scores:** need 6 / feasibility 7 / portfolio 5 / novelty 4

### The problem
Freelancers carry thousands in receivables they have stopped chasing, because chasing requires knowing which invoices are actually unpaid, remembering how long each has been outstanding, and writing an uncomfortable email at 11pm. Invoicing tools nag on a fixed cadence because they genuinely do not know whether the deposit landed — so they nag people who already paid, which is worse than not nagging.

### What it does
Import your sent invoices and a bank or card CSV. Deposits are matched to invoices by a scored assignment matcher over amount tolerance, date window and client-name similarity, producing a real aging report in SQL. Dunning tone then escalates strictly by verified-unpaid status and aging bucket: a gentle nudge at 31 days, a firm one citing the contract's late-fee clause at 61, a final notice at 90 — always in the user's voice, always in a review queue, never auto-sent. Unmatched items on either side get their own keyboard-driven screen.

### Architecture
Local web app plus a CLI. pdfplumber and Tesseract for invoice PDFs, pandas for the bank CSV, rapidfuzz for client-name similarity, scipy.optimize.linear_sum_assignment for the match rather than a greedy loop, SQL for aging buckets. Small model for invoice field extraction under a JSON grammar and for chase-email drafting from a fixed skeleton with a filled-in fact block. Corrections write back to a per-client alias table.

### Model choice
3-4B for one-document extraction and short templated email prose — the place small models are strongest. All matching, aging, tolerance and money math is classical code, so the model never touches a number that matters.

### Why it is not already built
The bookkeeping half of the original pitch is dead and should be cut entirely: SparkReceipt, Keeper, Dext, Hurdlr and Receiptor AI already do receipt extraction and Schedule C export, Keeper already smart-matches receipt images to bank transactions, and beancount plus smart_importer already ships the learned-lookup-then-model categorization cascade with write-back. The one genuinely novel idea in the pitch was buried at the bottom: dunning tone driven by bank-verified payment status rather than a timer. Invoice Ninja, FreshBooks, Invoiced ("Smart Chasing") and Invoicera all escalate on a cadence because they have no deposit visibility. That is a small, sharp, honest product — the one that knows you got paid — rather than two products that both ship shallow.

### The demo
One card: "7 invoices totalling $8,940 unpaid, verified against your deposits — 3 are 90+ days overdue. Drafts ready." The $8,940 the user had forgotten they were owed is the entire pitch.

### Riskiest part
Bank and card CSV format chaos plus client-name mismatch between an invoice and a deposit descriptor leave a long unmatched tail the user has to clear by hand every month. Mitigation: make the unmatched queue a first-class keyboard-driven screen rather than an error state, and learn every correction into a per-client alias table so the tail shrinks month over month.

---

## 17. Restock
*Decodes GV SHRD MZZ 8Z off your receipt and learns when you run out.*

**Category:** Household &nbsp;·&nbsp; **Effort:** 1-2 weeks &nbsp;·&nbsp; **Scores:** need 4 / feasibility 6 / portfolio 5 / novelty 6

### The problem
Every pantry and meal-planning app dies the same death: it demands a human inventory the kitchen and then keep it updated forever, which lasts about nine days. Meanwhile the household already produces a perfect record of everything it consumes — the grocery receipt — and it is unreadable ("HNZ TOM KTC 32Z", "BNLS SKNLS CHKN BRST"), so it goes in the trash.

### What it does
Scan receipts through a LAN phone-camera page, an emailed e-receipt, or a loyalty CSV. Abbreviated line items are decoded by a cascade: exact match against a learned per-store alias cache, then character n-gram fuzzy match against a bundled canonical grocery vocabulary, then the model only for the leftovers, asked to pick from eight nearest candidates. Every resolution writes back to the store-specific alias cache, so the second Kroger receipt needs half the model calls and the tenth needs almost none. Depletion is classical: repurchase-interval distributions per canonical item with pack-size awareness, producing a ranked "probably out" list. The meal-suggestion feature is cut — that is the crowded part and it dilutes the pitch.

### Architecture
Local web UI plus a LAN capture page with QR pairing. PaddleOCR with layout preservation to recover the price column. SQLite alias cache keyed by (store, raw_string); rapidfuzz over character n-grams against a bundled few-thousand-item grocery vocabulary for candidate generation; interval statistics in numpy. Weekly list exports as plain text and prints on a half-sheet for the fridge.

### Model choice
2B, selecting one of eight supplied candidates for a 12-character abbreviation — a ranking task, not open generation, so it is accurate and hallucination-resistant under constrained output. Model usage decays toward zero as the alias cache fills, which is a genuinely nice engineering story: the product gets faster the longer you own it.

### Why it is not already built
Receipt scanning is thoroughly commoditized (Groceries Tracker, SpendScan, Fetch, Ibotta) and Grocyy already markets restock prediction from receipts, though thinly. Grocy — the dominant open-source option — requires manual inventory entry and a hand-set minimum-stock threshold per item. The genuinely underserved move is inverting purchase history into a depletion model instead of asking for inventory, and there is direct evidence of the gap: Grocy issue #2559 is an open feature request for consumption-rate-based prediction, filed by users of the leading tool in the category. The self-improving per-store alias cache that converges toward zero model calls is the defensible engineering story; abbreviation decoding otherwise exists only as academic work.

### The demo
Hold a crumpled Costco receipt up to a webcam. Thirty seconds later every line is decoded into plain English with prices, and the app says: "You buy ketchup every 7 weeks. Last purchase: 8 weeks ago. Add to list." You never told it anything about your kitchen.

### Riskiest part
Two real ones. Embeddings are useless on consonant-stripped store abbreviations — no embedding model has a meaningful representation for GV SHRD MZZ 8Z — so candidate generation must come from character n-gram fuzzy matching against the vocabulary, not semantic similarity, or the model gets a wrong candidate list before it ever runs. And depletion needs near-complete history, so one skipped week silently poisons predictions. Mitigation: show last-purchase date and confidence on every row rather than a bare assertion, and flag coverage gaps explicitly instead of predicting through them.

---

## 18. Drift
*The lab tracker that refuses to invent a trend your assay change actually caused.*

**Category:** Health data &nbsp;·&nbsp; **Effort:** 1-2 weeks &nbsp;·&nbsp; **Scores:** need 6 / feasibility 7 / portfolio 5 / novelty 3

### The problem
Your labs sit across three patient portals that use different analyte names and units and quietly delete history when you change insurers. Nobody has ever shown you your own ferritin or TSH as a line over eight years. Worse: when a lab changes its assay method or reference range between draws, every existing tracker plots the step as a real trend and its AI-insights layer confidently explains it to you.

### What it does
Parse lab PDFs from multiple vendors into a canonical time series, then do the two things the incumbents do not. First, flag when the printed reference interval or method string changed between draws for the same analyte, so a method artifact is never presented as a biological trend. Second, compute every trend claim as a statistic — Theil-Sen slope and Mann-Kendall on four or more points — rather than an LLM opinion. Output is a chart per analyte with reference bands and per-draw lab attribution, plus a one-page sheet for your appointment framed strictly as questions, never conclusions.

### Architecture
Local web app with a watched folder. Vendor identification by template fingerprinting on header text; pdfplumber coordinates for table extraction; small model turns one messy row into typed JSON under a grammar. Canonicalization is pure code and is where the product lives: a bundled LOINC subset, a hand-built synonym table, and a unit converter with molar masses. SQLite time series; pymannkendall and scipy Theil-Sen for trends. Drift detection by diffing the printed reference interval and method string across draws. Exports to CSV and FHIR-ish JSON so the user is never locked in.

### Model choice
3-4B for row-to-JSON extraction and for phrasing questions. Structurally barred from clinical reasoning — a design principle worth putting in the README, and itself a hiring signal.

### Why it is not already built
This category is solved seven ways and the unified longitudinal chart must not be claimed as novel: Hemo (Mac, handles MyChart/Epic exports and Quest/LabCorp panels), Meridian (iOS, on-device, fully offline), LabTracker, Health3, BloodId, OpenVitals, and the open-source elkimek/get-based all ship multi-vendor PDF import, unit normalization, LOINC mapping and reference bands. Two uncommon pieces survive: the assay and reference-range drift detector, which I could find no competitor advertising and which is a real, common, unhandled cause of fake trends; and trend claims as statistics rather than "AI insights," which is an anti-slop repositioning aimed at exactly the people who distrust the current crop. Honestly assessed this is a feature set an incumbent could patch in a quarter — its best form is an open-source library (drift detector plus canonicalization tables) the incumbents end up depending on.

### The demo
A TSH chart across three labs from 2018 to 2026 with one 2022 point greyed out and labeled: "Reference interval changed here. This step is a method artifact, not a trend."

### Riskiest part
The analyte synonym and unit-conversion table is the actual product and it is a hand-built long tail — the model can extract VITD25 perfectly and you still have nothing until a human maps it, and every new lab vendor restarts the work. Mitigation, which is also the honest reason to ship it as a library rather than an app: make the mapping table a community-maintained data repo with an unmapped-analyte queue surfaced in the UI, so users contribute the tail instead of hitting it.

---

## What was cut, and why

MERGES. The two 'Paper Trail' entries were a data collision: the evidence-packet one is Exhibit A with different words, so it was folded in (contributing the byte-match verbatim-quote gate and the cross-channel normalizer); the official-mail one was a genuinely distinct and much stronger idea buried under a duplicated audit, and it became Mailroom, absorbing Deadline Drawer's user-editable policy table and born-digital Downloads ingestion. Blackbar was cut down to its one unoccupied piece and became Redaction QA; Drip became Price Memory; Shoebox's bookkeeping half was deleted (beancount+smart_importer and Keeper already ship it) leaving Settled; Labrador's unified chart was deleted (Hemo, Meridian, LabTracker and get-based all ship it) leaving Drift.

NOTABLE THINGS CUT FROM THE TOP THREE. Dosebook scored highest with the judges and is ranked 5 here, but was kept out of the three: a medication-safety tool built by a student carries asymmetric downside, its headline artifact is a printed PDF that does not read as engineering, and its OCR failure mode (hydroxyzine vs hydralazine) is the one place a single wrong character has clinical consequences. BillHound has the best money demo in the batch and was cut on novelty — five shipping products already do NCCI/MUE/fee-schedule checks, and the AMA CPT licensing hole is a real legal problem a candidate would get grilled on. Readpace was the runner-up for the fast-ship slot and lost to Thousand Readers only on memorability; it is the safest thing on this list and is the correct substitute if the ablation panel's validity story feels too thin to defend in an interview.

DROPPED OUTRIGHT. FormBridge, Dependency Dossier and nvtail each had their central claim contradicted verbatim by a shipping product — FormFlow AI and TypelessForm, Socket.dev's own documentation, and Fedora's logdetective respectively. Airlock is a well-executed re-implementation of Presidio-based LLM privacy gateways and inserts latency into every paste. Groundhog and Dissonance both require a pattern-quality miracle on real personal data and cannot be demoed honestly. Callsheet's moat is 40 hand-written YAML playbooks — authored content, not code, with nothing to ask a systems question about. Scope Sentinel, Quotesmith and Open Loops are all precision-is-the-product classification problems where a 4B's error rate is user-visible and trust-destroying: a false out-of-scope flag embarrasses you in front of a client, and a first-run ledger of 200 fake promises never gets opened twice.
