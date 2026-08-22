# The three front ends — continuation plan

**Written:** 2026-08-22, against commit `f8364e3` plus untracked work in the tree.
**Repo root:** `/home/user/ai-text-classification-rnn`
**Audience:** you, six months from now, with no memory of building this and no AI agent.

Everything in this document was read out of the actual code or produced by running the
actual commands on this machine on the day it was written. Where a number appears, it was
measured. Where something does not exist, it says so in those words.

> **Four files landed in `products/shared/glass/` while this was being written** —
> `css/components.css`, `js/components.js`, `css/data.css`, `js/data.js`, plus the lab pages
> `components-lab.html` and `data-gallery.html`. All were untracked at the time; `git status`
> will tell you whether they survived. I read all four, and the component vocabularies in
> §3.6 and §3.7 are taken from their actual class names and exports, not from a wish list.
> **`css/base.css` still does not exist**, and both `components.css` and `data.css` declare a
> load order that includes it. Writing it is Stage 0, §7.

---

## Contents

| § | |
|---|---|
| **0** | [Two-minute orientation](#0-the-two-minute-orientation) — the hard constraint (no build step) |
| **1** | [Measured current state](#1-measured-current-state) — suites, demo timings, what each front end is today |
| **2** | [Glass: what is actually shipped](#2-glass-what-is-actually-shipped) — DESIGN.md's file list vs. the disk |
| **3** | [The shared substrate](#3-the-shared-substrate-build-this-once-before-any-screen) — servers, loopback guard, CSP, base.css, component + data vocabulary, the page shell |
| **4** | [Mailroom](#4-mailroom) — screens, API, Python work, triage board, tap-to-source, keyboard |
| **5** | [Exhibit A](#5-exhibit-a) — screens, API, calibration + live curve, incident timeline, keyboard |
| **6** | [Thousand Readers](#6-thousand-readers) — screens, API, live read grid, marked-up document, keyboard |
| **7** | [Build order](#7-build-order) — nine stages, demoable at every one |
| **8** | [Testing the front ends](#8-testing-the-front-ends) |
| **9** | [Cross-cutting traps](#9-cross-cutting-traps) — 13 of them, worst first |
| **10** | [File manifest](#10-file-manifest--everything-you-are-creating) |

**If you read only three things:** §3.2 (how each server serves glass, and why two of them
are stdlib), §4.5 (the provenance split view — the demo that justifies the repository), and
§9 (the traps).

---

## 0. The two-minute orientation

There are three products and one design system.

| | what it is | back end | front end today |
|---|---|---|---|
| **Mailroom** | offline reader for official mail | complete, 624 tests | 5 server-rendered pages, inline CSS, zero JS |
| **Exhibit A** | issue-scoped evidence selection over a personal archive | complete, 221 tests | **none. No HTTP server exists.** |
| **Thousand Readers** | per-sentence ablation panel | complete, 179 tests | one static HTML report file. **No HTTP server exists.** |
| **Glass** | Liquid Glass design system (Apple iOS 26 material language) | — | tokens + material + motion + components CSS/JS; no product uses any of it |

**This document is the plan for the missing 90%.** It is the largest remaining piece of
work in the repository, and it is greenfield: nothing you build here has to fight existing
front-end code, because there almost isn't any.

### The hard constraint, stated once so it is never in doubt

**No build step. No npm. No bundler. No CDN. No webfont. No framework.**

Every page is HTML served by that product's own Python process. Every stylesheet is a
`.css` file served from disk. Every script is a native ES module (`<script type="module">`)
served from disk and imported by URL path. There is no `package.json` anywhere in this
repository and there must never be one. If you find yourself wanting JSX, a bundler, or
`npm install`, the answer is no — the whole point of these three products is that they run
on a machine with the network off, from a checkout, with `pip install -e .` and nothing
else.

This is not asceticism. It is the same rule as the back ends: a user must be able to read
every byte that runs on their own private mail, their own message archive, and their own
unpublished writing. A minified bundle from a CDN cannot be read.

### What "done" looks like

Three loopback web apps, each started with one command, each serving its own screens plus
the shared `products/shared/glass/` directory, each fully operable from the keyboard, each
passing the glass accessibility contract in DESIGN.md §8.

---

## 1. Measured current state

Run on 2026-08-22 in this container.

### Test suites (all green)

```
$ cd products/mailroom         && python3 -m pytest      # 624 passed in 5.56s
$ cd products/exhibit-a        && python3 -m pytest      # 221 passed in 38.39s
$ cd products/thousand-readers && python3 -m pytest      # 179 passed in 17.61s
```

**None of those 1,024 tests exercises a front end**, because there is almost no front end.
Mailroom's `tests/test_m7_cli.py` drives its five routes through `fastapi.testclient`; that
is the entire front-end test surface in the repository.

### The two demo pipelines, timed

```
$ exhibit-a demo --out ./demo-out
...
Ingested:             2026 event(s), 2022-09-05 .. 2025-08-10 span
Candidates retrieved: 400
Messages judged:      516
Incidents found:      49
Threshold chosen:     0.34
Measured recall:      1.000 (95% CI 0.476-1.000) on 40 hand-labeled messages
Measured precision:   0.406 (95% CI 0.170-0.695)
Exhibit entries:      140
Coverage gaps found:  1
  gap: 2023-11-10 .. 2024-03-19 (130 days)
Verification: PASS (140 entries checked, 0 failure(s))

real    0m2.130s
```

```
$ thousand-readers demo --cache-dir ./tr-runs
...
  run id ................. 8570486db69a
  document ............... cold_pitch (sha256 4a38ca148847ab31)
  grid ................... 24 personas x (6 baseline + 14 x 2 ablated) reads
  calls planned .......... 817
  duration ............... 0.46 s

real    0m1.317s
```

**Read that twice, because it changes the front-end design.** Both "long-running" pipelines
finish in about two seconds with the shipped offline backends. The live read grid and the
judging progress bar are only *live* when a real model (Ollama) is behind them; with the
simulated/keyword backends every cell fills before the first frame paints.

Consequences you must design for:

1. You cannot develop or demo a progress UI against the offline backends without
   **deliberately inserting latency**. §6.5 specifies exactly where.
2. Do not build a job queue, a worker process, or a task database. One background thread
   per run, in the same process, is correct at this scale and for a single local user.
3. Never make a screen *require* streaming. Every streaming screen must have a correct
   final state that renders from a single GET, because the stream will frequently be over
   before the browser attaches to it.

### Mailroom's existing front end, exactly

`products/mailroom/mailroom/web.py`, 500 lines. FastAPI, Jinja2 via `DictLoader` with three
templates defined as Python string constants inside the module, plus the card page which
comes from `mailroom/card/templates/card.html.j2` through `mailroom.card.render_html`.

| method | path | handler | returns |
|---|---|---|---|
| `GET` | `/` | `index` | upload form + up to 20 recent cards as a `<table>` |
| `POST` | `/letters` | `upload_letter` | 303 to `/letters/{doc_id}`, or a 400 error page |
| `GET` | `/letters/{doc_id}` | `show_letter` | `render_card_html(card)` — a whole standalone page |
| `GET` | `/search?q=` | `search` | hits table |
| `GET` | `/deadlines.ics` | `deadlines_ics` | `text/calendar` |

Verified by driving the app in-process:

```python
from fastapi.testclient import TestClient
from mailroom.web import create_app
c = TestClient(create_app(archive_path=tmp/"archive.sqlite3"))
c.get("/")                 # 200
c.post("/letters", files={"letter": ("irs_cp2000.txt", data, "text/plain")})   # 303 -> 200
c.get("/search", params={"q": "notice"})   # 200
c.get("/deadlines.ics")    # 200
```

There is **no static file mount**, no `/api/*`, no JSON endpoint, no JavaScript of any kind,
and no `mailroom web` CLI subcommand — you start the server with:

```bash
python3 -c "from mailroom.web import run; run()"    # http://127.0.0.1:8899
```

Two behaviours in that file are load-bearing and must be preserved exactly as you extend it,
because both were bugs that were found and fixed:

- **The loopback guard is in the app, not in `run()`.** `_is_local_request` (web.py:196)
  checks the peer address *and* the `Host` header. The peer check stops another machine on
  the Wi-Fi; the Host check stops DNS rebinding, where a browser on this same machine is
  pointed at an attacker-controlled name that resolves to 127.0.0.1. `run()` additionally
  refuses a non-loopback bind before uvicorn is called. **Every new route inherits this
  automatically** because it is `@app.middleware("http")` — do not add a route on a second
  app object, and do not mount a sub-application that bypasses middleware.
- **`_ocr_for_web()` never returns `FixtureOcrBackend`.** It used to. A file whose stem
  matched a bundled test letter was answered *with that letter* — a fabricated sender,
  deadline and amount on a card naming the user's own upload. Do not reintroduce a fixture
  backend anywhere a user-supplied file can reach.

### Thousand Readers' existing front end, exactly

`thousand_readers/report/html.py` (308 lines) renders one self-contained HTML file from a
`PanelResult` via `thousand_readers/report/templates/report.html.j2`. Section order is
normative (SPEC.md M7): **disclaimer → reliability → ablation map → objection clusters →
run manifest**. A real one is on disk at
`products/thousand-readers/data/runs/0216aaecabd5/report.html`.

It is genuinely good and it is genuinely finished — inline CSS, inline SVG error bars, no
scripts, no network. **It is not a web app.** There is no server, no route, no interaction,
no drawer, and no live anything. Everything in §6 is new; the report file is the thing your
`/report/{run_id}/table` tab should *become*, not something to throw away.

### Exhibit A's existing front end

There is none. `grep -rn "html\|http" products/exhibit-a/exhibit_a/` finds only the PDF
renderer and the Ollama HTTP client. The CLI is the only interface.

---

## 2. Glass: what is actually shipped

> **`docs/plans/glass.md` (1,210 lines) is the continuation plan for the design system
> itself**, written in the same session. It is the authority on the token vocabulary, the
> refraction lens (which it measured and found wrong), the browser-support fallback chain,
> the performance budget, and glass's own traps. Read its §0 and §4 before you write a page,
> and let it win any disagreement with this section. This document is about what the three
> *products* do with glass, not about glass.

DESIGN.md's Appendix A lists a file layout. **Most of it does not exist.** Here is the truth
as of the moment this was written:

| DESIGN.md says | actually on disk | state |
|---|---|---|
| `css/tokens.css` | `css/tokens.css` (57,902 b) | **shipped.** ~380 custom properties. The contract. |
| `css/base.css` | — | **MISSING.** You must write it. §3.4. |
| `css/materials.css` | `css/material.css` (40,695 b) — *singular* | **shipped**, under a different name. `.lg-l1/.lg-l2/.lg-l3`, rim, sheen, text scrim, page scrim, pointer light. |
| `css/components.css` | `css/components.css` | **shipped** (landed mid-session, untracked). 17 component families. |
| — | `css/data.css` | **shipped**, not in the appendix. The eight data components. §3.7. |
| — | `css/motion.css` (30,395 b) | **shipped**, not in the appendix. Springs, press, stagger, morph, scroll edge. |
| `js/glass-filters.js` | folded into `js/material.js` | **shipped** as `installFilters()`. |
| `js/glass-light.js` | folded into `js/material.js` | **shipped** as `start()`/`stop()`/`enableTilt()`. |
| `js/glass-lens.js` | folded into `js/material.js` | **shipped**; `svg/filters.svg` is the static equivalent. |
| `js/glass-morph.js` | `js/glass-morph.js` | **shipped.** `morph`, `unmorph`, `withViewTransition`. |
| `js/glass-quality.js` | — | **MISSING.** The quality governor. Tokens reference `[data-glass-quality]`; nothing sets it. |
| `js/glass-verify.js` | — | **MISSING.** The contrast walker of DESIGN.md §11.2. |
| `gallery.html` | `components-lab.html` + `data-gallery.html` + `motion-lab.html` | **three lab pages, no unified gallery.** Each covers one layer. The 18-state theme matrix of §11.1 across *all* layers on one page still does not exist. |
| — | `js/components.js` | **shipped**, not in the appendix. |
| — | `js/data.js` | **shipped**, not in the appendix. Controllers for the eight data components. §3.7. |
| — | `js/spring.js` + `spring.test.js` | **shipped.** The solver that generates the `linear()` strings. |
| `scripts/*.py` | all five present | **shipped.** `spring.py color2.py glass2.py lens.py gen_filters.py`. |

**Nothing in `products/` imports any of it.** `grep -rn "glass" products/mailroom products/exhibit-a products/thousand-readers` returns nothing. Glass has never been loaded by a
product page. It has been exercised only by the three lab pages — and `motion-lab.html`
contains its own fenced local stand-in for the material layer, so even that page has never
loaded `material.css` for real.

**Practical consequence:** the first time you load `tokens.css` + `material.css` +
`components.css` into a real product page, expect to spend a day on integration surprises
that have nothing to do with your screens. §7 puts that day first, on purpose.

### The three rules of DESIGN.md, which override anything in this document

1. **Glass is chrome, never content.** Toolbars, sidebars, sheets, popovers are translucent.
   A Mailroom action card, an Exhibit A evidence quote, a Thousand Readers heat cell are
   **opaque, always**. Data-encoding colour is only ever painted on an opaque surface —
   this is a correctness constraint, not taste: a heat cell meaning "−0.31 z" must be the
   same colour over a white paragraph and a dark code block.
2. **Tint alpha is the accessibility mechanism; blur is only the look.** Do not invent new
   glass recipes. Use `.lg-l1` / `.lg-l2` / `.lg-l3`.
3. **Nothing is encoded by colour alone.** Every verdict, every threshold state, every
   significance flag carries colour **plus** a text label **plus** a shape or fill pattern.
   `--pattern-nodata` and `--pattern-nonsig` exist for exactly this.

---

## 3. The shared substrate: build this once, before any screen

Everything in §4–§6 assumes this section exists. Do it first. It is about two days.

### 3.1 Directory layout you are creating

```
products/mailroom/mailroom/
  web.py                     EXISTS -- extend it
  webui/                     NEW
    templates/               Jinja2 files on disk (stop using DictLoader string constants)
      _shell.html.j2
      triage.html.j2
      letter.html.j2
      search.html.j2
      settings.html.j2
    static/
      css/mailroom.css
      js/triage.js
      js/provenance.js
      js/app.js

products/exhibit-a/exhibit_a/
  web.py                     NEW -- stdlib http.server
  webui/
    templates/  ...          (same shape)
    static/css/exhibit.css
    static/js/{app,calibrate,timeline,drawer,search}.js

products/thousand-readers/thousand_readers/
  web.py                     NEW -- stdlib http.server
  webui/
    templates/ ...
    static/css/readers.css
    static/js/{app,grid,markup,drawer}.js

products/shared/glass/
  css/base.css               NEW -- see 3.4          (the one real gap)
  css/data.css               EXISTS -- see 3.7
  js/data.js                 EXISTS -- see 3.7
  js/glass-quality.js        NEW -- see 3.5
  js/glass-verify.js         NEW -- dev only, see 8.2
  gallery.html               NEW -- the DESIGN.md 11 harness (three lab pages exist;
                                    the unified 18-state matrix does not)
```

### 3.2 Serving glass from three different servers

Each product's package sits at `products/<product>/<pkg>/`, so from any `web.py`:

```python
GLASS_DIR = Path(__file__).resolve().parents[2] / "shared" / "glass"
# mailroom/mailroom/web.py       -> parents[2] == products/   -> products/shared/glass  OK
# exhibit-a/exhibit_a/web.py     -> parents[2] == products/   -> products/shared/glass  OK
# thousand-readers/thousand_readers/web.py -> same            -> products/shared/glass  OK
```

This works **because all three are installed editable** (`pip install -e .`), exactly as
`mailroom/config.py` already documents for `data/`. If anyone ever builds a wheel, glass has
to be copied into each package and this line changes. Assert it at startup rather than
serving 404s all afternoon:

```python
if not (GLASS_DIR / "css" / "tokens.css").is_file():
    raise RuntimeError(
        f"glass design system not found at {GLASS_DIR}. This server expects an editable "
        f"install ('pip install -e .') from a checkout of the monorepo."
    )
```

**Mailroom** (already has FastAPI/starlette):

```python
from fastapi.staticfiles import StaticFiles
app.mount("/shared/glass", StaticFiles(directory=str(GLASS_DIR)), name="glass")
app.mount("/static", StaticFiles(directory=str(STATIC_DIR)),  name="static")
```

The mount path is `/shared/glass` in all three products, deliberately: it makes every code
snippet in `docs/plans/glass.md` copy-pasteable without rewriting URLs, and it keeps the
served path identical to the repository path so `view-source` and `find` agree.

`starlette.staticfiles` imports fine here (verified). **But**: `app.mount` installs a
sub-application, and starlette runs `@app.middleware("http")` before routing, so the
loopback guard still applies to mounted paths. Verify that with a test before you trust it —
serving the whole `products/` tree to the LAN would be a spectacular own goal. See §8.1 for
the exact test.

**Exhibit A and Thousand Readers**: neither declares `fastapi` or `uvicorn` in its
`pyproject.toml`. They are importable *in this container only* because Mailroom pulled them
in globally. On a fresh machine, `pip install -e products/exhibit-a` gets you numpy,
rapidfuzz, dateutil, jinja2, reportlab, tzdata — and no web server.

**Use the standard library.** `http.server.ThreadingHTTPServer` is enough for a
single-user loopback app, adds zero dependencies, and handles Server-Sent Events. I proved
that here rather than assuming it:

```python
# verified working on this machine, 2026-08-22
class H(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    def do_GET(self):
        if self.path == "/api/events":
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Connection", "close")
            self.close_connection = True          # <- required: no Content-Length
            self.end_headers()
            for i in range(3):
                self.wfile.write(f"event: cell\ndata: {json.dumps({'i': i})}\n\n".encode())
                self.wfile.flush()                # <- required: BufferedWriter otherwise
```

Output observed: `Content-Type: text/event-stream`, then three well-formed events. The two
lines marked required are the two that people get wrong; without `close_connection = True`
the client waits forever for a `Content-Length`, and without `flush()` nothing arrives until
the handler returns.

`http.server` is documented as "not recommended for production". That warning is about
untrusted clients on a public interface. This binds `127.0.0.1`, refuses non-loopback peers,
and serves one person their own files. Say so in the module docstring so nobody
"upgrades" it to a framework in six months.

### 3.3 The loopback guard, ported to stdlib

Copy the *reasoning* from `mailroom/web.py:196` (`_is_local_request`), not the FastAPI code:

```python
_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "::1", "localhost"})

def _is_local(handler) -> bool:
    """Peer must be loopback AND Host header must be a loopback name.

    Peer check: stops another machine on the same Wi-Fi.
    Host check: stops DNS rebinding -- a browser ON THIS MACHINE pointed at a name the
    attacker controls that resolves to 127.0.0.1 connects from a loopback peer and would
    otherwise read the entire archive.
    """
    try:
        peer = ipaddress.ip_address(handler.client_address[0].split("%")[0])
    except (ValueError, IndexError):
        return False
    if isinstance(peer, ipaddress.IPv6Address) and peer.ipv4_mapped:
        peer = peer.ipv4_mapped
    if not peer.is_loopback:
        return False
    host = handler.headers.get("Host", "")
    host = host[1:host.find("]")] if host.startswith("[") else host.rsplit(":", 1)[0] if ":" in host else host
    return host in _LOOPBACK_HOSTS
```

Plus, on every state-changing request (`POST`/`PUT`/`DELETE`), the `Sec-Fetch-Site` check
Mailroom already does: reject unless the header is absent, `same-origin`, or `none`. Browsers
always send it; command-line clients send nothing and are not the threat.

And send these response headers on every HTML response, in all three products:

```
Content-Security-Policy: default-src 'none'; script-src 'self'; style-src 'self';
                         img-src 'self' data:; font-src 'self'; connect-src 'self';
                         form-action 'self'; frame-ancestors 'none'; base-uri 'none'
Referrer-Policy: no-referrer
X-Content-Type-Options: nosniff
```

`'self'` with no `'unsafe-inline'` is the whole point: it makes "no CDN, no build step" a
thing the browser enforces rather than a thing you remember. **It also means you cannot use
inline `<style>` or inline event handlers.** Mailroom's current pages are inline-CSS only,
so adding this header breaks them until you move that CSS into a file — do the two together.

### 3.4 `css/base.css` — the missing foundation

`tokens.css` paints nothing, `material.css` owns only the three glass layers, and
`components.css` explicitly says base.css "is still being built by another engineer". It is
not built. Write it. It is small and it is entirely specified by DESIGN.md:

1. **Reset**: `*, *::before, *::after { box-sizing: border-box }`; margin zero; `html { font-size: 100% }` — **never overridden, never `62.5%`** (DESIGN.md §6.3).
2. **Body**: `font-family: var(--font-text)`, `font-size: var(--t-body)`,
   `line-height: var(--lh-body)`, `color: var(--ink-1)`, `background: var(--bg-app)`.
3. **The type ramp bound to elements**: `h1..h6`, `p`, `small`, `code`, `pre` mapped onto
   `--t-*` / `--lh-*` / `--tr-*` / `--fw-*`. **No `font-size` in `px`. Anywhere.**
4. **The focus ring** exactly as DESIGN.md §8.5 gives it — dual-tone concentric
   `box-shadow` (not `outline`, because box-shadow follows `corner-shape: squircle`),
   `:focus-visible` only, never removed on `:hover`/`:active`/`:focus-within`.
5. **`.tnum` / `.tznum`** helper classes (§6.4).
6. **`.visually-hidden`** for screen-reader-only text (you will need it constantly).
7. **`@media print`**: glass → white, shadows → none, ink → `--n-1000`, semantics keep both
   colour and label (§8.6).
8. **`forced-colors: active`** mapping (§8.6).

Do not put components in it. Do not put colour literals in it — every value is a token.

### 3.5 `js/glass-quality.js` — the missing governor

`tokens.css` has a whole section keyed on `[data-glass-quality]` and **nothing ever sets that
attribute**. Until you write this, the quality ladder is dead code. Minimum viable version:

```js
// products/shared/glass/js/glass-quality.js
// Steps the whole document down a rung when frames get expensive.
// Rungs: "high" (default, unset) -> "medium" -> "low".
export function startGovernor({sampleMs = 2000, p95BudgetMs = 20} = {}) { ... }
```

Measure with `requestAnimationFrame` deltas, keep a rolling window, and set
`document.documentElement.dataset.glassQuality` when p95 exceeds the budget (DESIGN.md §9.3
fails a scripted scroll over 20 ms p95). It must be **one-way sticky within a session** —
oscillating between rungs is worse than staying on the low one.

### 3.6 Component vocabulary: what glass actually gives you today

Read from `css/components.css` and `js/components.js` on 2026-08-22. These are the real
class names; the front ends in §4–§6 use only these plus the data components of §3.7.

| family | classes | JS |
|---|---|---|
| buttons | `.lg-btn` + `--plain --prominent --destructive --borderless --icon --compact --comfort`, `.lg-btn-group` | — (native `<button>`) |
| segmented | `.lg-segmented`, `.lg-segmented__opt` | `initSegmented(root)` |
| toolbar | `.lg-toolbar` + `--sticky`, `__title __group __spacer __divider` | — |
| sidebar | `.lg-sidebar`, `__section __item __label __count` | — |
| sheet/modal | `.lg-sheet` + `--center`, `.lg-sheet-host`, `__header __title __subtitle __body __footer` | `openSheet(trigger, host, sheet, opts)`, `closeSheet()`, `initSheetTriggers(root)` |
| list rows | `.lg-list` + `--flush`, `.lg-row`, `__lead __icon __avatar __body __title __subtitle __trail`, `.lg-row-detail`, `.lg-row-detail-wrap` | — |
| disclosure | `.lg-disclosure`, `.lg-disclosure-summary`, `__chevron` | `initDisclosures(root)` (native `<details>/<summary>`) |
| text field | `.lg-field`, `__label __control __hint __error __optional`, `.lg-input` + `--tnum --ident`, `.lg-textarea` | — |
| select | `.lg-select`, `__chevron` | — (native `<select>`) |
| toggle | `.lg-toggle`, `__label` | — (native `<input type=checkbox role=switch>`) |
| slider | `.lg-slider`, `.lg-slider-thumb`, `.lg-slider-field`, `__row __value` | `initSliders(root)` |
| search | `.lg-search` + `--has-value`, `__icon __clear` | `initSearchFields(root)` |
| tabs | `.lg-tabs`, `.lg-tablist`, `.lg-tab`, `.lg-tabpanel` | `initTabs(root)` (roving tabindex) |
| tooltip | `.lg-tooltip` | `initTooltips(root)` |
| toast | `.lg-toast-region`, `.lg-toast` + `--good --caution --critical`, `__icon __title __body __detail __close` | `toast(opts)` |
| progress | `.lg-progress`, `__fill`, `.lg-spinner` + `--lg` | `setProgress(el, value, max)` |
| empty state | `.lg-empty`, `__icon __title __detail __actions` | — |
| drop zone | `.lg-dropzone`, `__icon __title __hint __files __file __file-name __file-size` | `initDropzones(root)` |
| chip | `.lg-chip` | — |
| hit target | `.lg-hit` (pseudo-element that restores 44px in compact density) | — |
| materials | `.lg-l1` `.lg-l2` `.lg-l3`, `.lg-text-scrim`, `.lg-page-scrim`, `.lg-tracks-light` | `material.js` default export |
| motion | `.lg-spring-{snappy,smooth,bouncy,exit}`, `.lg-press`, `.lg-stagger`, `.lg-stagger-snappy`, `.lg-anim-colour`, `.lg-scroll-edge` + `__l1..__l4 __dim`, `.lg-morphing` | `initMotion(root)`, `initScrollEdges`, `initStagger`, `morph`, `unmorph` |

`initComponents(root = document)` wires all of the above in one call. Its default export is
`{initComponents, initSegmented, initTabs, initTooltips, initSheetTriggers, initDisclosures,
initSearchFields, initSliders, initDropzones, openSheet, closeSheet, toast, setProgress}`.

**Composition rule from the file's own header:** glass is applied by the *author*, alongside
the component class — `<div class="lg-toolbar lg-l2">`. `components.css` never paints a
translucent surface itself.

### 3.7 `css/data.css` + `js/data.js` — the eight data components

**These landed while this document was being written** (2026-08-22 03:26 and 03:31, both
untracked and still growing while I read them — check `git status` and re-read the file
headers, which are the authority). Two lab pages came with them: `components-lab.html` and
`data-gallery.html`. **Read those two pages in a browser before you write a single screen** —
they are the fastest possible introduction to the whole kit, and they are the reference
rendering you check against when a screen looks wrong.

`docs/plans/glass.md` is the continuation plan for the design system itself, written in the
same session. It is the authority on the token layer, the refraction lens, the fallback
chain, the performance budget and the system's own traps. **Where that document and this one
disagree about glass, it wins.** This document is about what the three products do with it.

`data.css` sections, in file order, with the class prefix each owns:

| # | component | prefix | used by |
|---|---|---|---|
| 0 | shared primitives, figure frame, data tables | `.lg-data`, `.lg-figure` + `__title __sub __cap`, `.lg-table`, `.lg-sr-only`, `.lg-alt` | all |
| 1 | verdict banner | `.lg-verdict` + `__banner __glyph __word __text __body __detail __why __reasons` | Mailroom |
| 2 | deadline card | `.lg-deadline` + `__top __kicker __date __badge __calc __meter __pip` | Mailroom |
| 3 | provenance chip + panel | `.lg-prov` + `__icon __label`, `.lg-prov-panel` + `__inner __meta __span` | Mailroom, Exhibit A |
| 4 | confidence interval | `.lg-ci` + `--inline --block`, `__axis __band __whisk __cap __cap--lo __cap--hi __pt __zero` | Thousand Readers, Exhibit A |
| 5 | stat tile | `.lg-stat` + `--sm --lg --display`, `__label __value __unit __tone __note __ciline __row`, `.lg-stat-row` | all three |
| 6 | precision/recall curve | `.lg-prc` + `__svg __plot __grid __band __edge __line __dot __endlabel __handle __knob __readout __ticks __xtitle __ytitle __stub __labels __tick __chart` | Exhibit A |
| 7 | timeline / incident clusters | `.lg-tl` + `__rail __track __cluster __clabel __count __gap __gaplabel __tick __axis` | Exhibit A |
| 8 | evidence block | `.lg-ev` + `--mono`, `__head __badge __id __hash __time __quote __foot __seal __k` | Exhibit A, Mailroom |
| 9 | ablation heatmap | `.lg-ab` + `__layout __doc __s __t __inspect __legend __ramp __key` | Thousand Readers |

`js/data.js` exports, which is the API your screens actually call:

```js
import data, {
  el, svg, glyph, fmt, clamp, norm, daysBetween, reducedMotion,
  createVerdict, setVerdict, VERDICTS,
  createDeadline, refreshDeadline, urgencyFor, URGENCY_BANDS, DEADLINE_STRINGS,
  createProvenance, createProvenancePanel, toggleProvenance, initProvenance,
  createCI, updateCI, ciGeometry,
  createStatTile, updateStatTile,
  PRCurve, interpolateAt, thresholdState,
  Timeline, TIMELINE_STRINGS,
  createEvidence,
  Ablation, benjaminiHochberg, bucketFor, ABLATION_STRINGS,
  initData,
} from '/shared/glass/js/data.js';
```

The three constructors you will spend the most time with:

```js
new PRCurve({ points: [{t, precision, recall, precisionLo, precisionHi, recallLo, recallHi}],
              threshold, title, sub, labelled, total, onChange(state) {},
              xTitle, yTitle, names: {precision, recall} })
    .setThreshold(t, {silent, announce})   .destroy()

new Timeline({ start, end,
               clusters: [{id, label, start, end, count, tone}],
               gaps:     [{start, end, label}],
               title, sub, onSelect(cluster|null) {}, locale, strings })
    .destroy()

new Ablation({ sentences: [{text, effect, lo, hi, p}],
               q,            // the FDR level -- printed, never implied
               scale,        // effect magnitude that saturates the ramp
               title, sub, unit, onSelect(item) {}, strings })
    .destroy()
```

**Four things this module enforces in code that you must design around rather than fight.**
They are stated in its own header as invariants, not preferences:

1. **`createStatTile()` requires `ci: {lo, hi}` and throws a `TypeError` without it.**
   DESIGN.md §10.3 calls a bare point estimate a bug in Thousand Readers; this makes it an
   exception. If you have a number with no interval, either compute the interval or do not
   use a stat tile.
2. **Every chart factory builds its `<table>` text alternative from the same data, in the
   same call.** There is no code path that produces the picture without the numbers. Do not
   hide the table with `display: none` — `.lg-alt` and `.lg-sr-only` are how it is meant to
   be presented.
3. **Every state setter writes the word as well as the class**, and the aria string always
   contains the word. Rule 3 is enforced rather than reviewed.
4. **`Ablation` runs Benjamini-Hochberg itself** (`benjaminiHochberg(pvalues, q)`) from the
   `p` you pass, and `bucketFor(effect, scale)` picks the heat step. In Thousand Readers you
   already have `q_value` and `significant` computed by the Python side with the run's own
   `alpha` — **pass the p-values and the same `q`, then assert the JS and Python agree on
   which sentences are significant** in a test. Two independent FDR implementations that
   disagree on one sentence is the worst possible bug in this product.

**One thing DESIGN.md §10.3 asks for is not in this kit: the reliability gauge.**
`grep -in "reliab\|gauge\|spearman" css/data.css js/data.js` returns nothing. Thousand
Readers needs "a horizontal gauge with banded good/caution/critical zones and the
Spearman-Brown value in `--t-title1` `.tnum`", sitting above the results. Build it as a ninth
component in `data.css` rather than as a one-off inside the product: it is the same shape as
`.lg-deadline__meter` (a pip meter whose count survives greyscale) with a banded track. Until
it exists, `createStatTile({..., ci})` plus a `.lg-ci--inline` is an honest stand-in — but it
does not carry the band, and the band is the point.

Everything in `data.css` declares its own opaque ground (`--bg-opaque`, `--bg-sunken`, or a
semantic fill) and **none of them is `.lg-l1/.lg-l2/.lg-l3`**. They *sit on* glass; they are
never *made* of it. That is Rule 1, implemented.

`initData(root = document)` wires the declarative bits (`[data-lg-evidence]`, provenance
chips) the same way `initComponents` does for the general kit. Call both from `app.js`.
`docs/plans/glass.md` §4.1's bootstrap snippet predates `data.js` and calls only
`initMotion` + `initComponents`; add `initData` to it.

**`material.js` self-starts on import** — it calls `installFilters()` immediately (the
filters must be in the document before the first glass element paints) and `start()` on
`DOMContentLoaded`. `glass-motion.js`, `components.js` and `data.js` do **not** self-start;
you call `initMotion()`, `initComponents()` and `initData()` yourself, once per document.

### 3.8 The page shell — one skeleton, three products

```html
<!doctype html>
<html lang="en"
      data-product="mailroom"           <!-- exhibit-a | thousand-readers -->
      data-density="comfortable">       <!-- exhibit-a may use "compact"  -->
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>...</title>
<link rel="stylesheet" href="/shared/glass/css/tokens.css">
<link rel="stylesheet" href="/shared/glass/css/base.css">
<link rel="stylesheet" href="/shared/glass/css/material.css">
<link rel="stylesheet" href="/shared/glass/css/motion.css">
<link rel="stylesheet" href="/shared/glass/css/components.css">
<link rel="stylesheet" href="/shared/glass/css/data.css">
<link rel="stylesheet" href="/static/css/mailroom.css">
<script type="module" src="/static/js/app.js"></script>
</head>
<body>
  <a class="visually-hidden" href="#main">Skip to main content</a>
  <header class="lg-toolbar lg-toolbar--sticky lg-l2"> ... </header>
  <main id="main" tabindex="-1"> ... </main>
  <div class="lg-toast-region" aria-live="polite" aria-atomic="false"></div>
  <div class="lg-sheet-host" hidden></div>
</body>
</html>
```

Load order is **not** negotiable: `tokens → base → material → motion → components → data →
product`. Both `material.css` and `components.css` state it in their headers.

`data-product` is what switches the per-product token block in `tokens.css` §7. Setting it
gives Mailroom its 1.15 type scale, 1.6 body line-height, 56px hit targets, no bouncy
spring, and the 7:1 verdict colours — all of it, for free, from one attribute. Forgetting it
is the single most likely cause of "why does Mailroom look wrong".

`app.js` is per-product and is the only script tag on the page:

```js
// products/<p>/<pkg>/webui/static/js/app.js
import components from '/shared/glass/js/components.js';
import { initData } from '/shared/glass/js/data.js';
import { initMotion } from '/shared/glass/js/glass-motion.js';
import '/shared/glass/js/material.js';                 // self-starting: installs filters, tracks light
import { startGovernor } from '/shared/glass/js/glass-quality.js';

components.initComponents();
initData();
initMotion();
startGovernor();

// then page-specific modules, chosen by a data attribute on <main>
const page = document.querySelector('main')?.dataset.page;
if (page === 'triage')     (await import('./triage.js')).init();
if (page === 'letter')     (await import('./provenance.js')).init();
```

Dynamic `import()` of a relative path from a module works natively; no bundler, no import
map. Keep every import path either `/shared/glass/...` (absolute) or `./...` (sibling). Do not use
bare specifiers — there is no resolver.

### 3.9 The three rules for every module you write

1. **Server-rendered first, JS enhances.** Every screen must show its content and its most
   important number with JavaScript disabled. Mailroom's audience is 80-year-olds on
   unpredictable machines; Exhibit A's output is evidence. A screen that is blank without JS
   is a screen that is blank when something goes wrong.
2. **No client-side templating of untrusted text.** Message bodies, letter text, model
   rationales and objection quotes are attacker-influenced. Build them with
   `textContent` / `document.createTextNode`, never `innerHTML`. The CSP will not save you
   here — `innerHTML` with `'self'` script-src still lets you inject markup.
3. **No state in the URL that the server cannot reconstruct.** Deep links must work on a
   cold server after a reboot.

---

## 4. Mailroom

`data-product="mailroom"`, `data-density="comfortable"` (never compact). Port 8899.

### 4.1 Screen inventory

| # | route | screen | purpose | data it needs from Python |
|---|---|---|---|---|
| **M1** | `GET /` | **Triage board** | "what will hurt me first?" | one row per letter: `doc_id`, `sender_display`, first summary sentence, `due_date`, `days_from_now`, `verdict`, `handled`, `created_at` |
| **M2** | `GET /letters/{doc_id}` | **Card + tap-to-source split** | act on one letter; check every number against the letter | full `card_to_dict(card)` **plus** the page texts |
| **M3** | `GET /search?q=` | Search | find a letter again | `SearchHit` rows (`doc_id, title, snippet, score, created_at, due_date`) |
| **M4** | `GET /add` | Add a letter | ingest one or many | `SUPPORTED_EXTENSIONS`; per-file progress + per-file error |
| **M5** | `GET /problems` | Problems tray | letters that failed to read | failed-ingest rows (**new table**) |
| **M6** | `GET /settings` | Reading settings | text size, language, transparency, "Forget everything" | current config + archive path + counts |
| **M7** | `GET /help` | What this is / shortcuts | first-run explanation, disclaimer, keyboard sheet | `config.DISCLAIMER` |
| — | `GET /deadlines.ics` | (not a screen) | calendar feed | unchanged |

M4 renders as a full page *and* as a sheet over M1 (`openSheet`) — same template partial,
so the deep link works when JS is off.

### 4.2 The HTTP API

Existing routes stay exactly as they are, with M1/M2/M3's HTML bodies rewritten. Everything
under `/api/` is new.

#### Existing, unchanged in shape

```
GET  /deadlines.ics                 -> text/calendar         (mailroom/web.py:451)
POST /letters   multipart "letter"  -> 303 /letters/{doc_id} (mailroom/web.py:392)
```

#### Existing, HTML body rewritten

```
GET  /                     -> triage board          (replaces the recent-letters table)
GET  /letters/{doc_id}     -> split view            (replaces render_card_html's whole page)
GET  /search?q=            -> search screen
```

> **`render_card_html` is used by two callers.** `mailroom/web.py:441` serves it, and
> `mailroom/cli.py::_write_out_dir` writes it to disk for `mailroom scan --out-dir`. The CLI
> output must stay a **single self-contained file with inline CSS and no scripts** — that is
> the file people print and tape to a refrigerator (DESIGN.md §10.1). So: **do not change
> `card.html.j2`.** Build the web split view as a separate template that renders the same
> `ActionCard` fields. Two renderings of one card is correct here; one shared template that
> is neither printable nor interactive is not.

#### New: JSON

```
GET /api/cards?band=&limit=&offset=&as_of=YYYY-MM-DD
200 {
  "as_of": "2026-08-22",
  "counts": {"overdue":2,"this_week":1,"later":3,"no_deadline":1,"scam":1,"handled":4},
  "cards": [
    {"doc_id":"7392910984c64d7f",
     "sender_display":"Internal Revenue Service",
     "sender_id":"us-irs",
     "line":"This letter is from Internal Revenue Service.",
     "due_date":"2026-09-04",
     "days_from_now":13,
     "verdict":"LIKELY_LEGITIMATE",
     "handled":false,
     "created_at":"2026-08-22T10:00:00",
     "band":"this_week"}
  ]
}
```

```
GET /api/letters/{doc_id}
200 <exactly mailroom.types.card_to_dict(card)>          # schema_version 1
404 {"error":"no letter with id ..."}
```

```
GET /api/letters/{doc_id}/pages
200 {"doc_id":"...",
     "pages":[{"index":0,"text":"Internal Revenue Service\n...","chars":2841}],
     "geometry_available": false,
     "geometry_note":"page pixel dimensions are not stored in the archive; bbox overlays are unavailable for archived letters"}
```

```
POST /api/letters/{doc_id}/handled     {"handled": true}
200  {"doc_id":"...","handled":true}
```

```
GET /api/search?q=&sender=&limit=20
200 {"q":"...","hits":[{"doc_id","source_path","title","snippet","score","created_at","due_date"}]}
```

```
GET /api/problems
200 {"problems":[{"id":1,"filename":"letter.jpg","stored_name":"a1b2c3d4_letter.jpg",
                  "reason":"Mailroom could not read this image...","at":"2026-08-22T10:03:11",
                  "kind":"ocr_unavailable"}]}
DELETE /api/problems/{id}   -> 204
```

```
GET  /api/config
200 {"archive_path":"/home/u/.mailroom/archive.sqlite3",
     "uploads_dir":"/home/u/.mailroom/uploads",
     "language":"en","llm":"scripted","ocr_available":false,
     "supported_extensions":[".jpeg",".jpg",".pdf",".png",".tif",".tiff",".txt"],
     "disclaimer":"Mailroom explains what a letter says..."}
```

Every JSON response must set `Cache-Control: no-store`. This is somebody's mail.

### 4.3 Python-side work required (all of it small, all of it in Mailroom)

Ordered by how much the front end depends on it.

**1. `Archive.get_doc_text(doc_id) -> str | None`** — *new method, ~8 lines,
`mailroom/outputs/archive.py`.* This is the single most important addition in this section:
without it the provenance view cannot exist. The column is already there
(`documents.doc_text`, schema line 93) and `_search_like` (line 307) already reads it.

```python
def get_doc_text(self, doc_id: str) -> str | None:
    """The stored (SSN-redacted) canonical text of one letter.

    Pages are separated by '\\f', exactly as Document.text produced them, and every
    ExtractedFact char span on the card indexes into the page at fact.page_index.
    """
    row = self._con.execute(
        "SELECT doc_text FROM documents WHERE doc_id = ?", (doc_id,)
    ).fetchone()
    return None if row is None else row["doc_text"]
```

**I verified the span invariant survives storage**, because the whole feature rests on it:

```
irs_cp2000              17/17 facts round-trip verbatim against stored doc_text
ssa_overpayment         17/17
uscis_rfe               13/13
medicaid_redetermination 13/13
scam_gift_card           5/5
```

for every fact, `stored_page_text[fact.char_start:fact.char_end] == fact.raw_text`, where
`stored_page_text = get_doc_text(doc_id).split("\f")[fact.page_index]`.

That holds **even for letters containing a Social Security number**, because
`mailroom.extract.idnum._mask_in_place` is length- and separator-preserving by design
(`123-45-6789` → `***-**-6789`, `546-22-9187A` → `***-**-9187A`, `546229187` → `*****9187`).
I constructed a letter with both forms and confirmed: stored text does not contain the SSN,
the card's SSN fact `raw_text` comes back **already masked**, and the masked raw_text matches
the masked stored span exactly.

**2. `documents.handled`** — *new column + migration.* `_init_schema` currently runs one
`CREATE TABLE IF NOT EXISTS`, which will not add a column to an existing archive. Add:

```python
def _migrate(self) -> None:
    cols = {r["name"] for r in self._con.execute("PRAGMA table_info(documents)")}
    if "handled" not in cols:
        self._con.execute("ALTER TABLE documents ADD COLUMN handled INTEGER NOT NULL DEFAULT 0")
    if "handled_at" not in cols:
        self._con.execute("ALTER TABLE documents ADD COLUMN handled_at TEXT")
```

called from `_init_schema` after the `CREATE TABLE`. Plus `set_handled(doc_id, handled: bool,
*, now: dt.datetime | None = None)`. **`handled` is not on `ActionCard`** and must not be —
`mailroom/types.py`'s header says later phases must not edit it, and `card_to_dict` is a
versioned wire format. Keep it a column and a separate field in the `/api/cards` row.

**3. A `problems` table** — *new.* Today a failed upload calls `dest.unlink(missing_ok=True)`
and returns a 400 page; the file and the reason are both gone the moment the user navigates
away (`web.py:396-431`). For a Problems tray, stop unlinking, and record:

```sql
CREATE TABLE IF NOT EXISTS problems (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    filename    TEXT NOT NULL,      -- what the user called it
    stored_name TEXT NOT NULL,      -- the sanitized name under uploads/
    kind        TEXT NOT NULL,      -- ocr_unavailable | unsupported | unreadable | error
    reason      TEXT NOT NULL,      -- the exact sentence the user was shown
    at          TEXT NOT NULL
);
```

Keeping the file is the point: the tray's action is "try again" (after installing tesseract,
say), and re-photographing a letter is exactly what an 80-year-old should not have to do.
The uploads directory is already `0700` and files `0600` (`web.py:406-409`).

**4. Static mounts + CSP middleware + `web.py` template move.** The three templates in
`web.py` (`_INDEX_TEMPLATE`, `_SEARCH_TEMPLATE`, `_ERROR_TEMPLATE`) are Python string
constants in a `DictLoader`. Move to `FileSystemLoader(str(TEMPLATES_DIR))` over
`mailroom/webui/templates/`. Keep `select_autoescape` on — and note the trap
`card/render.py:60` documents: `select_autoescape`'s stock `enabled_extensions` matches the
*final* suffix, so `"letter.html.j2".endswith("html")` is **False** and autoescape would be
silently OFF. Pass `enabled_extensions=("html.j2",)`.

**5. `mailroom web` CLI subcommand.** There is no such command; the README tells people to
run `python3 -c "from mailroom.web import run; run()"`. Add a subparser in
`cli.py::build_parser` with `--host` (default `config.DEFAULT_WEB_HOST`), `--port`
(`DEFAULT_WEB_PORT` = 8899), `--archive`, `--llm`. `run()` already refuses a non-loopback
host before uvicorn is called; keep that.

**6. `/api/cards` should not deserialize every card.** `Archive.all_cards()` JSON-parses
every `card_json` and reconstructs a full `ActionCard` per row (archive.py:225). For a board
you need six fields. SQLite here is 3.45.1 and JSON1 is compiled in (verified:
`json_extract('{"a":[1,2]}','$.a[0]')` → `1`), so:

```sql
SELECT doc_id, sender_id, sender_display, due_date, verdict, created_at, handled,
       json_extract(card_json, '$.summary[0]') AS line
FROM documents
ORDER BY (due_date IS NULL), due_date ASC, created_at DESC
```

One indexed scan, no Python object graph. Add `CREATE INDEX IF NOT EXISTS idx_documents_due
ON documents (due_date)` in the migration.

### 4.4 M1 — the triage board, in detail

**The question this screen answers is not "list my documents", it is "what will hurt me
first".** Everything else is subordinate to that.

**Bands, and their precedence.** A letter appears in exactly one band. Precedence, highest
first — this order is a product decision, write it in a comment:

| band | rule | why it is where it is |
|---|---|---|
| `handled` | `handled = 1` | the user said they dealt with it. Nothing outranks that, not even a scam verdict; re-shouting at someone who already acted is how a tool teaches people to ignore it. Rendered collapsed, at the bottom. |
| `scam` | `verdict = 'LIKELY_SCAM'` | a scam letter's deadline is a pressure tactic, so it must never be sorted by that deadline among real ones |
| `overdue` | `due_date < as_of` | |
| `this_week` | `as_of <= due_date <= as_of + 7d` | |
| `later` | `due_date > as_of + 7d` | |
| `no_deadline` | `due_date IS NULL` | **a band, never an absence.** The README notes a missing deadline section used to read as "this letter has no deadline". It means "Mailroom did not find one; go and look." |

**`as_of` must be one value for the whole request.** The band SQL uses `due_date` strings and
`Archive._refresh_countdown` recomputes `days_from_now` against `as_of` (or `date.today()`).
If the board computes bands with one date and countdowns with another you get a row in
THIS WEEK reading "3 days ago". Take `as_of` as an optional query parameter (tests pass it;
the browser does not) and thread the single value through both.

**Layout.**

```
┌ header .lg-toolbar.lg-toolbar--sticky.lg-l2 ────────────────────────────┐
│  Mailroom      [ Add a letter ]  [ Search ]        Aa  ☾  ?             │
└─────────────────────────────────────────────────────────────────────────┘
   <h1 class="attention">3 letters need attention</h1>      <- --t-large, .tnum
   .lg-l1 opaque band card, one per non-empty band:
   ┌ OVERDUE  2 ─────────────────────────────────────────────────────────┐
   │ .lg-list .lg-list--flush                                            │
   │  .lg-row  [.lg-verdict] Internal Revenue Service                    │
   │           This letter is from Internal Revenue Service.             │
   │           .lg-row__trail  [.lg-deadline  -4 days]  [ Done ]         │
   └─────────────────────────────────────────────────────────────────────┘
```

- The band container is `.lg-l1` — a **base surface**, opaque. `.lg-verdict` and
  `.lg-deadline` are data-encoding colour, so Rule 1 forbids them over glass.
- Each row: `.lg-row` with `__lead` = `createVerdict(...)`, `__title` = sender display name
  (or "Unknown sender" when `card.sender is None`), `__subtitle` = `summary[0]`,
  `__trail` = `createDeadline(...)` + a "Done" toggle.
- **`urgencyFor(deadline, {now})` already computes the band from a date**, using
  `URGENCY_BANDS`, and `refreshDeadline(node, {now})` re-runs it without a rebuild. Map the
  Python bands onto it rather than writing a second classifier in JS — and keep the *server*
  as the authority for which band a row is in (§4.4's precedence table has rules, like
  `handled` outranking `scam`, that a date-only classifier cannot express).
- `VERDICTS` in `data.js` is the state table for `.lg-verdict`; `setVerdict(node, verdict,
  {word, detail})` changes it in place and writes the word as well as the class.
- The whole row is one link to `/letters/{doc_id}`. The Done button is a separate control
  inside it — **do not nest a `<button>` inside an `<a>`**; use a CSS-stretched pseudo-element
  link (`.lg-row__title a::after { position:absolute; inset:0 }`) and let the button sit
  above it in z-order.
- The count in the `<h1>` is `overdue + this_week + scam`. Not the total. The total is a
  number nobody needs.

**Empty state.** `.lg-empty` with `__title` "No letters yet", `__detail` explaining what this
is, and `__actions` containing (a) a `.lg-dropzone`, (b) the literal command
`python3 -m mailroom.cli scan ~/Documents/letters` in a `.lg-input--ident` block with a copy
button, and (c) **"Try the eight bundled example letters"**, which POSTs each of
`tests/fixtures/*.txt` through the normal ingest path. That button is the difference between
a demo and a blank screen; the fixtures are `collections_midland, irs_cp2000,
medicaid_redetermination, scam_gift_card, scam_lookalike_domain, ssa_overpayment, uscis_rfe,
utility_shutoff`.

**Marking handled.** `POST /api/letters/{id}/handled` then move the row. The move is a
`morph`/FLIP animation from `glass-morph.js` using `--spring-smooth`. **Not `bouncy`** —
`tokens.css` already remaps `--spring-bouncy` to `--spring-snappy` under
`[data-product="mailroom"]`, deliberately (DESIGN.md §10.1: "Playfulness is wrong in a
product whose good outcome is 'you did not miss the deadline'"). If you find yourself
fighting that remap, you are building the wrong interaction.

With JS off, "Done" is a `<form method="post" action="/letters/{id}/handled">` that 303s
back to `/`. Build that first; the fetch version is the enhancement.

### 4.5 M2 — the card and the tap-to-source split view, in detail

This is the headline screen of the product. It converts the central architectural claim —
*the model reads, the code decides, and every number has a span back into the letter* — from
a paragraph in the README into something you can point at.

**Layout: two panes, one column on narrow screens.**

```
┌ .lg-toolbar.lg-l2  ← back   Internal Revenue Service   [Print] [.ics] [Done] ┐
├──────────────────────────────┬───────────────────────────────────────────────┤
│  LEFT: the action card       │  RIGHT: the letter, verbatim                  │
│  .lg-l1, opaque, --measure   │  .lg-l1, opaque, <pre> monospace or --font-text│
│                              │                                               │
│  [verdict banner]            │  Internal Revenue Service                     │
│  From                        │  Department of the Treasury                   │
│  What it says                │  ...                                          │
│  ▸ Deadline  Sept 4, 2026 ◂──┼──▶ ...receive it by ⟦September 4, 2026⟧.       │
│  ▸ Amount    $2,473.00    ◂──┼──▶ ...you owe ⟦$2,473.00⟧...                   │
│  Do next                     │                                               │
│  Documents to gather         │  [ Text ] [ Page image ]   ← segmented        │
│  Why we think so             │                                               │
└──────────────────────────────┴───────────────────────────────────────────────┘
```

**The mechanism.** Every fact-bearing element on the left carries the span, straight out of
`card_to_dict`:

```html
<button class="fact-link" type="button"
        data-page="0" data-start="1040" data-end="1057"
        aria-describedby="src-0-1040">Reply or act by September 4, 2026</button>
```

Clicking it: scroll the right pane so the span is centred, wrap `[start,end)` in a `<mark>`,
move focus to the mark (`tabindex="-1"`), and announce it in a polite live region ("showing
the source of the deadline, page 1 of 1").

**`data.js` already has this component.** `createProvenance({...})` builds the chip,
`createProvenancePanel({id, text, span, meta})` builds the source panel with the span
marked, `toggleProvenance(button, force)` flips one, and `initProvenance(root)` wires every
`.lg-prov` on the page declaratively. The classes are `.lg-prov` + `__icon __label` and
`.lg-prov-panel` + `__inner __meta __span`. Use them; do not write a third highlighter.
Those exact span numbers come from the real card I built on this machine:

```json
"deadline": {"due_date":"2026-09-04","basis":"EXPLICIT_DATE",
  "source":{"kind":"DEADLINE_DATE","raw_text":"September 4, 2026",
            "page_index":0,"char_start":1040,"char_end":1057,
            "extractor":"extract.dates/v1","bbox":[522.0,666.0,684.0,684.0]},
  "computation":"Stated in the letter: \"Response form and return it to us so we receive it by September 4, 2026.\""}
```

**How to slice the text without breaking it.** Fetch `/api/letters/{id}/pages`, take
`pages[page_index].text`, and build the pane as a document fragment of alternating plain text
nodes and `<mark>` elements — which is exactly what `createProvenancePanel`'s internal
`sliceQuote` does, and what `createEvidence({text, mark, redactions})` does for a verbatim
block. **Never `innerHTML`.** Letter text is OCR of an untrusted
document; `card/render.py`'s docstring notes a letter whose text contains `<b>evil</b>` must
render as four literal characters.

Precompute the highlight list once, sorted by `(page_index, char_start)`, and render all
spans at load with `class="prov-span"` (invisible), then just toggle `prov-hit` on click.
That way a click is a class change, not a re-render, and the browser keeps scroll position.

**Which elements get a span** (all of these are already on the card):

| left-pane element | span source |
|---|---|
| deadline date | `card.deadline.source` (+ `card.deadline.anchor` when `basis == COMPUTED_FROM_NOTICE_DATE` — highlight **both**, and label them "the deadline" and "the date it was counted from") |
| each secondary deadline | `d.source` (+ `d.anchor`) |
| amount due | `card.amount_due` |
| any case/account/receipt/notice number shown | the matching `card.facts[]` entry by `kind` |
| sender evidence lines | `card.sender.evidence[]` — **these are prose, not spans.** They read like `letterhead pattern "(?i)\binternal revenue service\b" matched line 1`. See the trap below. |
| scam signal evidence | `sig.evidence[0]` is a quoted string, not a span. Same trap. |
| each summary sentence | **no span exists.** See the trap below. |

**Three traps in this screen, in descending order of how much time they will cost you.**

> **Trap 1 — summary sentences have no provenance spans, and you cannot invent them.**
> `card.summary` is validated by `mailroom/llm/validate.py` against the extracted facts, but
> the validator's grounding decisions are not recorded on the card. There is no
> `summary[i].spans`. FEATURES.md's "hovering a summary sentence dims everything except the
> tokens the validator grounded it against" therefore **requires a change to
> `mailroom/llm/validate.py` to return and persist the grounding set**, and a
> `schema_version` bump in `types.py` — which that file's own header forbids later phases
> from doing. Options, honestly: (a) ship without summary-hover, which loses nothing
> essential because every *number* has a real span; (b) do the validator change as its own
> project with its own tests. Do not fake it by string-matching the summary against the
> letter — that is exactly the class of plausible-looking lie the whole product exists to
> avoid.

> **Trap 2 — for a `.txt` letter, `bbox` is a synthetic character grid, not page geometry.**
> `mailroom/testing.py::page_from_text` lays every word out on a fixed grid:
> `CHAR_WIDTH = 9.0`, `LINE_HEIGHT = 18.0`, `MARGIN = 36.0`, `PAGE_WIDTH = 850.0`,
> `PAGE_HEIGHT = 1100.0`. That is why the IRS deadline above has
> `bbox: [522, 666, 684, 684]` even though the source is a plain text file. Those numbers are
> *internally consistent* and useless as an overlay on anything except a monospace re-render
> at exactly that metric. **Drawing them over a scanned page would be a fabricated overlay
> on a real document** — the worst thing this product could do. So: the "Page image" tab is
> **disabled with an explanation** for any letter whose facts came from a `.txt`
> (`born_digital` is not stored either — infer it from `source_path`'s suffix, or store it).

> **Trap 3 — always read the card back from the `Archive`, never render a fresh one.**
> `Archive.add_card` redacts the whole `card_json` blob, so a card fetched with
> `get_card()` has **already-masked** `raw_text` on its SSN fact. A card object straight out
> of `build_action_card` has the real SSN in `fact.raw_text` — by the very provenance
> invariant that makes the product trustworthy. The current upload flow is already correct
> (it 303s to `/letters/{id}`, which reads from the archive). If you ever add a "preview
> before saving" screen, it must redact first. Related and deliberate: SSA prints claim
> numbers as `546-22-9187A`, which redacts to `***-**-9187A`, so a `CASE_NUMBER` band may
> legitimately show stars. That is not a bug. `idnum.py`'s docstring: "when the choice is
> between redacting a claim number and leaking a Social Security number, redact."

**The image tab, if you build it.** It needs two things the archive does not store: page
pixel dimensions, and the page image. Minimum honest version:
1. add a `pages_json` column holding `[{"index":0,"width":612.0,"height":792.0}]` from
   `doc.pages` at `add_card` time (this is cheap and worth doing now even if you never build
   the tab, because it is unrecoverable later);
2. serve the original upload from `<archive dir>/uploads/` at
   `GET /letters/{doc_id}/source` — **path-check it against `uploads_dir.resolve()` before
   opening**, and refuse anything outside;
3. rasterize PDFs. `pdfplumber` is a dependency; `pdf2image`/poppler is not, and poppler is
   not installed here. For an uploaded `.png`/`.jpg` you can serve the bytes directly and
   scale `bbox` by `img.naturalWidth / page.width`.

Only offer the tab when all of that is true for the letter in hand. Anything else, show the
text tab and say why.

### 4.6 M1/M2 keyboard control and accessibility

Mailroom's contract is stricter than the others': **7:1 on all body text**, 56px hit
targets, `--type-scale: 1.15`, `--lh-body: 1.6`. All of that arrives from
`data-product="mailroom"`; your job is not to undo it.

| screen | key | action |
|---|---|---|
| all | `/` | focus search |
| all | `?` | shortcuts sheet |
| all | `g` then `h` | go home (triage) |
| all | `Esc` | close sheet / drawer / clear highlight |
| M1 | `j` / `k` or `↓` / `↑` | move between rows (roving `tabindex`, one tab stop per band) |
| M1 | `Enter` | open the focused letter |
| M1 | `d` | toggle handled on the focused row |
| M1 | `1`..`6` | jump to band 1..6 |
| M2 | `Tab` | walks the card's fact links in DOM order — **no positive `tabindex` anywhere** |
| M2 | `Enter` / `Space` on a fact link | reveal the source span and move focus to it |
| M2 | `n` / `p` | next / previous fact span in document order |
| M2 | `t` | toggle Text / Page image |
| M2 | `Esc` | clear the highlight, return focus to the card element that set it |

Non-negotiables:

- **Every fact link is a real `<button>`**, not a `<span>` with a click handler. It is
  focusable, it announces as a button, and it works with `Enter` and `Space` for free.
- **Focus is never lost.** After revealing a span, focus goes to the `<mark>`
  (`tabindex="-1"`); `Esc` returns it to the originating button. Store the origin element,
  not a selector.
- **One polite live region** (`aria-live="polite"`) in the shell announces span reveals,
  handled toggles, and upload results. Not `assertive` — nothing here is an emergency.
- **The verdict is never colour alone**: fill + glyph + the words `REAL` / `UNVERIFIED` /
  `LIKELY SCAM`. Measured contrasts, from DESIGN.md §10.1, using the Mailroom 7:1 variants
  that `[data-product="mailroom"]` selects: `--verdict-real-7` `#00673E` and
  `--verdict-scam-7` `#B21020` at 7.00:1 on white; `--verdict-unverif-7` `#C98C00` at 7.00:1
  on `--n-975`.
- **No `text-transform: uppercase` on any translated string** (DESIGN.md §10.1) — meaningless
  in Devanagari, destroys Turkish dotted-I. The verdict words are English constants and may
  be uppercase in the source string; a translated `summary` sentence may not be transformed.
- **`lang` on every translated field.** `card.language` is on the card; set it on the
  elements that carry translated text (summary, next steps, evidence checklist), not on
  `<html>`, because the chrome stays English.
- **Print.** `@media print` keeps the verdict colour, glyph and word, sets body to 12pt, and
  prints `card.deadline.computation` in full. The existing `card.html.j2` already does this;
  match it.
- **Kitchen-table mode** (`--type-scale: 1.35`, from the `Aa` control in the toolbar) is
  persisted in `localStorage` and applied on `<html>` before first paint by a tiny inline...
  no. Inline script is forbidden by the CSP. Apply it in `app.js` as the very first
  statement, and accept one frame of flash, or send it from the server as an attribute on
  `<html>` from a cookie. The cookie version is better and is what you should build.

---

## 5. Exhibit A

`data-product="exhibit-a"`. Density toggle `comfortable` / `compact`. Suggested port **8901**.

Read `docs/plans/exhibit-a.md` first — it has the back-end state, and its §7.2 describes a
bug that lands directly in the screen you are about to build (see §5.5 below).

### 5.1 There is no server. Build one.

`exhibit_a/web.py`, new, on `http.server.ThreadingHTTPServer` (see §3.2 for why not FastAPI,
and for the verified SSE handler). It needs:

- the loopback guard of §3.3, in `do_GET`/`do_POST`, before routing;
- a tiny path router (a list of `(regex, method, handler)` is plenty — do not import a
  framework);
- `Jinja2` for templates (already a declared dependency: `jinja2>=3.1`);
- static serving for `/shared/glass/*` and `/static/*` with a **resolved-path containment check**:

```python
target = (BASE / rel).resolve()
if not target.is_file() or BASE.resolve() not in target.parents:
    return self.send_error(404)
```

- **one `EventStore` per request, opened and closed.** `sqlite3` connections are not
  thread-safe by default and `ThreadingHTTPServer` gives you a thread per connection.
  `EventStore.__enter__`/`__exit__` already exist (db.py:216). Opening a SQLite file is
  microseconds; do not build a pool.
- `--data-dir` (default `./data`) matching the CLI's, so the web UI and the CLI operate on
  the same `store.db`, `issue.json`, `incidents.json`, `calibration.json`, `meta.json`. The
  CLI's path helpers are `cli._store_path`, `_index_path`, `_issue_path`, `_incidents_path`,
  `_calibration_path`, `_meta_path` (cli.py:116-138). **Import and reuse them.** Two
  independent notions of where `calibration.json` lives is a bug waiting for a rainy day.

Add `exhibit-a web --data-dir ... --port 8901` as a subcommand in `cli.py::build_parser`.

### 5.2 Screen inventory

| # | route | screen | purpose | data from Python |
|---|---|---|---|---|
| **X1** | `GET /` | Case overview | where am I, what is in the store | `StoreStats`, `Issue`, `CoverageReport` summary, whether judgments/labels/incidents/calibration exist |
| **X2** | `GET /ingest` | Import | add exports, see what parsed | `ParseStats` per file, `InsertStats` |
| **X3** | `GET /issue` | Issue editor | describe the dispute in plain words | `Issue` |
| **X4** | `GET /search` | Candidates | preview retrieval before spending judgments | `Candidate[]` + `Event` previews |
| **X5** | `GET /judge` | Judge run | run the relevance pass, watch it, see failures | progress; `JudgeFailure[]` |
| **X6** | `GET /calibrate` | **Labeling + live PR curve** | turn 40 human labels into a defensible threshold | `ThreadWindow` per sample item, `CalibrationSummary` after each label |
| **X7** | `GET /incidents` | **Incident timeline + coverage voids** | see the shape of the dispute and the holes | `Incident[]`, `CoverageReport`, per-source spans |
| **X8** | `GET /exhibit` | Assemble & export | produce the PDF + sidecar | `ExhibitManifest` preview, entry count, output paths |
| **X9** | `GET /verify` | Verification | re-derive the exhibit from the store | `VerificationReport` |
| — | `GET /entry/{event_id}` | **Provenance drawer** | where exactly did this come from | `ThreadWindow` (±30), `Event`, judgment, source row ref |

The drawer is an overlay on X4/X6/X7/X8 *and* a real route, so it deep-links and so it works
with JS off.

### 5.3 The HTTP API

Nothing here exists. Every endpoint is new. Shapes below use `exhibit_a.types.to_jsonable`,
which the CLI already uses for `--json` output, so the wire format is the one the CLI prints.

```
GET /api/store
200 {"total_events":2026,"total_threads":181,
     "events_by_source_kind":{"email_mbox":409,"generic_csv":545,"photo_exif":4,"whatsapp":1068},
     "earliest_event":"2022-09-05T12:30:00+00:00","latest_event":"2025-08-10T19:47:00+00:00",
     "has_judgments":true,"n_judgments":516,"n_labels":40,
     "has_incidents":true,"has_calibration":true,
     "judge_backend":"keyword","embedding_backend":"offline-hashing-ngram"}
```

```
GET  /api/issue                -> {"description","name","seed_event_ids","date_start","date_end"}
PUT  /api/issue   <same shape> -> 200 the stored issue     (writes data/issue.json via cli._save_issue)
```

```
GET /api/search?limit=300
200 {"candidates":[{"event_id":"ev_...","bm25_score":8.13,"vector_score":0.41,
                    "fused_score":0.0312,"rank":1,
                    "preview":{"sender":"Dale Kowalski","timestamp":"2024-04-08T13:12:03+00:00",
                               "thread_id":"whatsapp:landlord-dale","source_kind":"whatsapp",
                               "body":"first 240 chars, verbatim"}}]}
```
`retrieve_candidates(store, index, issue, limit=...)` returns `Candidate` (no body); the
preview is `store.get_events([...])`. **Note:** `cli._build_index` rebuilds the vector index
from scratch on every invocation (`exhibit-a.md` §9 flags this); ~1 s on 2,026 events, minutes
on 200,000. The web server must build it **once at startup** and hold it, or call
`VectorIndex.load(_index_path(data_dir), backend)`.

```
POST /api/judge   {"limit":300,"backend":"keyword","promote_rounds":1,"max_retries":1}
202  {"job_id":"j_7f21"}
GET  /api/jobs/{job_id}            (SSE)
     event: progress  data: {"done":128,"total":516}
     event: done      data: {"judged":516,"failures":[],"backend":"keyword"}
     event: error     data: {"message":"..."}
GET  /api/jobs/{job_id}            (Accept: application/json -> the final state, for JS-off polling)
```

```
GET  /api/calibrate/sample?n=40&seed=7
200  {"size":40,"n_bins":8,"labeled":12,"skipped":1,
      "order":["ev_...","ev_..."],
      "population_bin_counts":[...], "sampled_bin_counts":[...]}

GET  /api/calibrate/next
200  {"event_id":"ev_...","index":13,"total":40,"window":{...see below...}}
204  (nothing left to label)

GET  /api/calibrate/window/{event_id}
200  {"focus_id":"ev_...",
      "events":[{"id","sender","sender_is_user","timestamp","body","is_focus"}],
      "thread_id":"whatsapp:landlord-dale","source_kind":"whatsapp"}
      # NOTE: no score, no rationale. See 5.5.

POST /api/calibrate/label   {"event_id":"ev_...","relevant":true,"note":""}
POST /api/calibrate/skip    {"event_id":"ev_..."}
POST /api/calibrate/undo    {"event_id":"ev_..."}
200  -> the same body as GET /api/calibrate/curve, so one round trip updates everything

GET  /api/calibrate/curve
200  {"ready":true,
      "chosen_threshold":0.34,
      "policy":"Recall-first policy: chose the highest threshold ...",
      "sample_size":40,"positives_in_sample":17,
      "precision_at_chosen":0.406,"recall_at_chosen":1.0,
      "precision_ci":{"low":0.170,"high":0.695},
      "recall_ci":{"low":0.476,"high":1.0},
      "rows":[{"threshold":0.0,"precision":0.29,"recall":1.0,"f1":0.45,"chosen":false}, ...],
      "missed":{"point":0,"low":0,"high":40,
                "estimated_relevant_total":75.8,"estimated_selected_relevant":75.8,
                "basis":"This is an estimate, not a count, ..."}}
200  {"ready":false,"reason":"no positive labels yet",
      "labeled":3,"positives":0}          <- see 5.5, this is a real and frequent state
```

```
GET /api/incidents?threshold=0.34&gap_hours=72
200 {"threshold":0.34,"gap_hours":72.0,"selected":140,
     "incidents":[{"id":"inc_...","ordinal":1,"start":"...","end":"...",
                   "event_ids":[...],"participants":["Dale Kowalski"],
                   "model_proposed_label":"", "heading":"Incident 1"}]}
```

```
GET /api/coverage?min_gap_days=14
200 {"generated_at":"...","total_events":2026,"min_gap_days":14.0,
     "sources":[{"source_kind":"whatsapp","source_file":".../sharma-fam.txt",
                 "first_event":"2022-09-05T...","last_event":"2025-08-10T...","event_count":959}],
     "gaps":[{"start":"2023-11-10T...","end":"2024-03-19T...","days":130.0}],
     "unknowns":["This report describes only files that were ingested. ...", ...]}
```

```
GET  /api/events/{event_id}/thread?before=30&after=30
200  {"focus":{...event...},"events":[...],"judgment":{"score":0.72,"model_rationale":"...",
       "decided_by":"model","backend_name":"keyword"},"label":{"relevant":true,"note":""}}

POST /api/exhibit  {"out":"exhibit.pdf","threshold":null,"title":null,"text":true,"json":true}
200  {"pdf_path":"...","manifest_path":"...","entries":140,"incidents":49,
      "manifest":{...ExhibitManifest...}}

GET  /api/verify?manifest=exhibit.pdf.manifest.json
200  {"ok":true,"entries_checked":140,"pdf_present":true,"pdf_sha256_matches":true,
      "manifest_statement_ok":true,"failures":[]}
```

### 5.4 Component vocabulary per screen

| screen | glass components |
|---|---|
| shell (all) | `.lg-toolbar.lg-toolbar--sticky.lg-l2`, `.lg-sidebar.lg-l1` (X1..X9 nav with `__count` badges), `.lg-toast-region`, `.lg-sheet-host` |
| X1 | `.lg-stat` / `.lg-stat-row` tiles (`createStatTile`, which **requires a `ci`**), `.lg-tl` coverage strip, `.lg-empty` when the store is empty |
| X2 | `.lg-dropzone`, `.lg-list` of parsed files, `.lg-progress`, `.lg-toast--caution` for skipped records |
| X3 | `.lg-field` + `.lg-textarea`, two `.lg-input` date fields, `.lg-chip` per seed event |
| X4 | `.lg-search`, `.lg-list.lg-list--flush` of `.lg-row` (compact density), `.lg-segmented` for sort, score in `.tnum`, `.lg-ev` (`createEvidence`) for the expanded body |
| X5 | `.lg-progress` + `.lg-progress__fill`, `.lg-toast--critical` for failures, `.lg-disclosure` for the failure list |
| X6 | `.lg-ev` evidence block (**opaque, never glass**), `.lg-btn--prominent` y / `.lg-btn` n / `.lg-btn--borderless` skip, `.lg-prc` (`new PRCurve({...})`), `.lg-stat` readouts with `.lg-ci--inline`, `.lg-progress`, `.lg-toast` for undo |
| X7 | `.lg-tl` (`new Timeline({...})`), `.lg-row` incident list, `.lg-chip` for `[model-proposed]`, `.lg-tooltip` |
| X8 | `.lg-list` package checklist with `.lg-toggle`, `.lg-btn--prominent` Export, `.lg-sheet` for the pre-export summary |
| X9 | `.lg-l1` result card, `.lg-list` of failures, `.lg-verdict` reused for PASS/FAIL, `.lg-ev__seal` hash states (`verified` / `mismatch` / `unchecked`) per entry |
| drawer | `.lg-sheet` (side variant), `.lg-ev--mono` (`createEvidence({mono: true, id, hash, when, source, hashState})`) which already renders `ev_...`, the `content_hash` and the timestamp in the ident font, `.lg-disclosure` for the raw source line |

**Two vocabulary rules specific to this product** (DESIGN.md §10.2):

- **`--font-mono` is load-bearing, not decorative.** `ev_e192f5bd9026f2e4`, `content_hash`
  values and thread ids render in `--ident-font` with `--ident-numeric` (tabular + slashed
  zero). `[data-product="exhibit-a"]` already sets both. A user verifying a hash by eye is a
  supported workflow; `0` vs `O` must not be guessable.
- **Evidence surfaces are never glass and never animated.** A verbatim quote sits on an
  opaque surface with a left rule in `--evidence-rule` (`3px solid var(--border-strong)`,
  set by the product hook). The rationale is sharper here than anywhere else: a translucent
  evidence block implies the text is a *rendering* rather than a byte-exact copy, and
  byte-exactness is this product's legal claim.
- **Model-proposed labels carry `--unknown-ink` and the literal
  `types.MODEL_PROPOSED_MARKER` string (`[model-proposed]`), never colour alone.**
  `incidents.segment.format_incident_heading` already produces
  `"Incident 3 - deposit dispute [model-proposed]"`. Render that string; do not strip the
  marker to make the heading tidier.

### 5.5 X6 — the calibration labeling screen with the live curve

This is the screen the product's credibility rests on, and it is the screen a user is most
likely to abandon. Forty labels is the price of admission for every precision, recall and
missed-message number the tool prints.

**The measurement that makes the design possible.** On the demo store (516 judgments,
40 labels), a full recompute — `summarize_calibration`, which runs `calibrate` (51-threshold
weighted sweep + Wilson intervals) *and* `estimate_missed_relevant` (Horvitz-Thompson) —
takes **0.51 ms**, averaged over 20 calls. Recomputing the entire curve on **every single
keypress** is free. Do it. Do not cache, do not debounce, do not compute deltas.

**Layout.**

```
┌ .lg-toolbar.lg-l2   Calibrate      labeled 22 · skipped 3 · 15 to go   [ Stop here ] ┐
├──────────────────────────────────────────┬────────────────────────────────────────────┤
│  LEFT — the message, in its thread        │  RIGHT — the estimate, live                │
│  .lg-l1 OPAQUE                            │  .lg-l1 OPAQUE                             │
│                                           │                                            │
│   Dale Kowalski   2024-04-08 13:12 -04:00 │   threshold        0.34   .tnum            │
│   the boiler's out again                  │   recall     1.00  [0.48 – 1.00]           │
│  ▸ Priya Sharma   13:14                   │   precision  0.41  [0.17 – 0.70]           │
│  ▸ >>> again?                       FOCUS │                                            │
│  ▸ Dale Kowalski  13:31                   │   ┌ precision / recall ────────────┐       │
│   i'll get someone out thursday           │   │      ╱‾‾‾‾ recall (solid)      │       │
│                                           │   │     ╱  ╲                       │       │
│  [ Yes, about the issue ]  [ No ]  [Skip] │   │  ╱      ╲‾ ‾ precision (dashed)│       │
│                                    [Undo] │   └────────────────────────────────┘       │
│                                           │   about 7 more labels gets ±0.05           │
└──────────────────────────────────────────┴────────────────────────────────────────────┘
```

**The seven design rules for this screen. Each one is load-bearing.**

1. **The model's score is never shown.** `calibrate/session.py`'s module docstring is
   explicit: "A labeler who can see that the model said 0.94 is no longer an independent
   measurement of the model." `GET /api/calibrate/window/{id}` must not include the score,
   the rationale, or the sample bin. Not hidden behind a toggle — **absent from the
   response**. If somebody later adds a "show score" button, the numbers this product prints
   stop meaning anything and nothing in the code will notice.

2. **The human sees exactly what the model saw: a `ThreadWindow`, not a bare message.**
   `LabelingSession.next_unlabeled()` returns one, sized `before=3, after=3`
   (`DEFAULT_CONTEXT_BEFORE/AFTER`), matching M4's judging window. "again?" is unlabelable
   alone and perfectly labelable three lines under a photo of a ceiling.

3. **Render the window yourself. Do not reuse `judge.build_prompt`.**
   `cli._render_window_lines` (cli.py:546) currently does exactly that, and it shows the
   human a **model prompt** — `=== CASE ===`, `EVENT_ID: ev_...`, `=== TASK ===` and the
   JSON schema instructions. `docs/plans/exhibit-a.md` §7.2 already flags this as a bug. In
   the web UI, build the transcript from `window.events_in_order()` directly: sender,
   local time with offset, body, and a `FOCUS` marker on `window.focus`. Keep the focus
   marker — it is genuinely useful to a human.

4. **Labels persist the instant they are made.** `LabelingSession.record()` writes through to
   `EventStore.save_labels` before returning. So the server holds a `LabelingSession` per
   `(data_dir, sample seed, n)` and a browser refresh, a crash, or a closed lid resumes at
   label 27. Rebuild the session on demand from `stratified_sample(judgments, n, seed)` +
   `store.load_labels()` — it is cheap and it means you never have to serialize session
   state.

5. **Skip is not "no".** `LabelingSession.skip()` exists precisely so a skip is not silently
   recorded as not-relevant, "which would bias recall downward and is exactly the kind of
   quiet lie this product refuses". The UI must offer three buttons, not two, and the header
   must show the skip count.

6. **Handle the not-ready state, because you will be in it for the first several labels.**
   With fewer than one *positive* label, `summarize_calibration` raises:

   ```
   ValueError: no positive labels; label more or lower the sampling floor
   ```

   Verified: 1 label → raises; 5 labels → threshold 0.48, recall CI [0.207, 1.000]. Catch it
   in the handler and return `{"ready": false, "reason": "no positive labels yet"}`. The
   right pane then shows the *shape* of the chart with an empty plot area and the sentence
   "The curve appears once you mark your first relevant message." **Do not show a zeroed
   chart** — a flat line at zero looks like a measurement.

7. **Every number on this pane takes `.tnum`.** They update on every keypress; proportional
   digits change width as they change value, so an untagged live estimate jitters
   horizontally. DESIGN.md §6.4 makes this mandatory, and this screen is the example it uses.

**The curve itself** — `new PRCurve({points, threshold, labelled, total, onChange})` from
`data.js`, whose `points` are `{t, precision, recall, precisionLo, precisionHi, recallLo,
recallHi}` sorted by `t`. Map `/api/calibrate/curve`'s `rows[]` straight onto that shape;
`setThreshold(t)` moves the operating point, and `onChange(state)` fires when the user drags
the knob — which is how "the user picks their own threshold after seeing the curve" becomes
`threshold_override` on the exhibit. It draws (DESIGN.md §5.4):

- recall: **solid**, `--dv-recall` (`oklch(0.620 0.110 158)` light / `oklch(0.855 0.140 160)`
  dark);
- precision: **dashed `6 3`** (`--dash-precision`), `--dv-precision`
  (`oklch(0.400 0.187 262)` / `oklch(0.660 0.135 262)`);
- both **directly labelled at the line end. No legend.**
- confidence bands: same hue at `α 0.16` (`--dv-ci-a`) with a `3 3` dashed edge
  (`--dash-ci`);
- the chosen operating point is a filled marker (`.lg-prc__knob` / `__handle`) plus a
  `.lg-prc__readout` in `.tnum`, never the marker alone.

`PRCurve` builds its own `<table>` text alternative from the same points in the same call —
that is an enforced invariant of `data.js`, not an option. Do not hide it.

The obvious colour assignment (recall = good-ink, precision = accent-ink) measured **1.06:1
apart in luminance** — indistinguishable in greyscale and to a monochromat. The corrected
pair above measures 2.80:1 in light and 2.14:1 in dark. Use the tokens; do not re-pick.

**Watching the numbers move is the reward loop.** Real progression from the demo store as
labels arrive: threshold 0.48 → 0.48 → 0.48 → 0.34, recall CI [0.207,1.000] → [0.496,1.000]
→ [0.476,1.000]. Show the CI **width** as a small meter under the readout with a marked
"good enough" position, and a plain-language line — "recall 1.00, ±0.26 — about 7 more labels
gets you to ±0.05." That converts an opaque chore into a progress bar with a finish line.

**Undo.** Keep a client-side stack of the last N `(event_id, previous_state)`; `u` pops it
and re-POSTs the previous state (`record` overwrites; re-recording an id is explicitly
supported and clears any skip). Surface it as a `.lg-toast` with an Undo action, and keep the
keyboard binding working after the toast auto-dismisses.

**Do not implement information-gain sampling.** FEATURES.md floats picking the next message
near the decision boundary rather than in sample order. `stratified_sample` deliberately
shuffles the order so that presentation carries no information about the model's scores, and
the weights in `StratifiedSample.population_bin_counts` are what make the estimator unbiased.
Changing the selection rule without changing the estimator silently corrupts every number on
the right-hand pane. If you want it, it is a statistics project, not a UI project.

### 5.6 X7 — the incident timeline with visible coverage gaps

The two hardest things this product has to communicate are "here is the shape of the dispute
over three years" and "here is a 130-day hole where no data exists". Today both are
paragraphs in a coverage report nobody reads.

**Measured, on the demo store:** `build_coverage` takes **23 ms** over 2,026 events and
returns **8 sources** and **1 gap** (2023-11-10 → 2024-03-19, 130 days).
`selected_event_ids` + `store.get_events` + `segment_incidents` takes **2 ms** and produces
**140 selected events in 49 incidents**. So the whole screen is one request with no caching.

**Layout — one full-width strip, four horizontal registers.**

```
2022-09                    2023-11 ▒▒▒▒ 2024-03                       2025-08
├──────────────────────────────────────────────────────────────────────────────┤
① incidents   ▌  ▌▌   ▌        ▌            ▒▒▒▒▒▒▒▒▒▒▒      ▌▌  ▌   ▌▌▌   ▌
② selected    · ·· ·  ·   ·  ·  ·           ▒ no data ▒     ·· ·  ·· · ·· ·
③ sources     ▬▬▬▬▬▬▬▬▬▬▬▬▬▬▬▬▬▬▬▬▬▬▬▬▬▬▬▬▬▒▒▒▒▒▒▒▒▒▒▒▒▬▬▬▬▬▬▬▬▬▬▬▬▬▬▬▬▬▬▬▬▬▬  whatsapp/sharma-fam.txt  959
              ▬▬▬ ▬▬▬▬  ▬▬▬▬▬▬▬  ▬▬▬▬  ▬▬▬ ▒▒▒▒▒▒▒▒▒▒▒▒  ▬▬▬▬ ▬▬▬▬▬▬  ▬▬▬▬▬▬▬  generic_csv/sms_export.csv 545
                                                                               (+6 more)
④ axis        2022        2023            2024              2025
```

- **① incidents** — one block per `Incident`, x from `start` to `end`, click opens the
  incident. 49 blocks over three years, many of them **one message wide** (the first
  incident on the demo store is a single event on 2022-09-06). At the natural zoom a
  single-message incident is sub-pixel. Give every block a **minimum width of 3px** and
  merge overlapping blocks visually while keeping them separate for hit-testing, or the
  strip is a smear. Do **not** fix this by dropping small incidents.
- **② selected events** — a tick per selected event id, same x scale.
- **③ sources** — one thin density band per `SourceCoverage`, ordered by `source_file`.
  **Four of the eight demo sources are single photos** (`IMG_1247.jpg`, one event, one
  instant). A photo source has `first_event == last_event`, so its band has zero width.
  Render those as a point marker on their own register and label them "1 event", or the
  legend lists eight sources and the chart shows four.
- **④ axis** — years and months, `.tnum`.

**`Timeline` in `data.js` already does most of this.** `new Timeline({start, end, clusters:
[{id, label, start, end, count, tone}], gaps: [{start, end, label}], onSelect})` renders the
rail, the clusters, the gaps and the axis, plus its own table alternative, and it handles
resize through a `ResizeObserver`. What it does **not** have is the multi-register layout
(one band per source) — so instantiate one `Timeline` for the incident register and render
registers ② and ③ as sibling tracks sharing the same `t0`/`span`, or extend the component
with a `tracks` option. Extending it is the better answer, because a second implementation of
the date→x mapping will drift from the first by a pixel and the two registers will stop
lining up.

**Coverage gaps are the point of the screen.** A gap renders as a hatched void spanning all
registers — `.lg-tl__gap` + `.lg-tl__gaplabel`, using `--unknown-surface` with
`--pattern-nodata` — with the day count and the words **"no data in any source"** printed
inside it. It must **not** read as zero, and it
must survive greyscale — that is why the hatch exists as a token. Clicking a gap opens the
coverage report scrolled to that gap's sentence from `CoverageReport.unknowns`, which reads:

> "No source contains any message between 2023-11-10 and 2024-03-19 (130 days). The tool
> cannot know whether messages existed."

`COVERAGE_BASE_UNKNOWNS` sentences are always present and `CoverageReport.__post_init__`
refuses to construct without them. **Render all of them.** They are not boilerplate; they
are the product's second rule made visible.

**Interaction.**

- **Drag on the axis sets a date filter.** Emit it as `Issue.date_start` / `Issue.date_end`
  via `PUT /api/issue`, because that is where the rest of the pipeline reads a date bound
  from (`retrieve_candidates` runs both rankers to full depth when the issue is date-bounded
  — see `retrieve/pipeline.py:117`). Do not invent a second, UI-only date filter.
- **Click an incident** → scroll the list below to it and open it.
- **Click a tick** → open the provenance drawer for that event.
- **`gap-hours` and `threshold` are controls on this screen**, not settings buried elsewhere.
  Changing either re-requests `/api/incidents` (2 ms) and re-renders. Show the incident count
  next to the control, because the honest thing about "49 incidents from 140 messages at
  72 h" is that it is probably wrong, and letting the user see the number move is how they
  find that out.
- **Sticky variant.** FEATURES.md wants a compact version of this strip under the header on
  X4 and X8 too. Build the renderer as a function `renderTimeline(el, data, {height})` in
  `timeline.js` and call it twice; do not fork the code.

**Trap: the timeline is honest only if it shows unselected events too.** Register ② shows
what you selected. If register ③ is missing, a user reads a dense band of ticks as "this is
my archive" when it is "this is what the threshold kept". Coverage is a property of what was
*ingested*, and `build_coverage` deliberately scans every event regardless of relevance
(coverage.py:70). Keep both registers or the screen lies by omission.

### 5.7 Keyboard control and accessibility

Density is the distinguishing feature here: `[data-density="compact"]` sets `--row-h: 2rem`
and scales `--sp-*` to 0.75×, **and `--hit-min` is explicitly NOT reduced** — the 44px hit
target is restored by `.lg-hit`, a pseudo-element that extends the target beyond the visual
row. A 40-message labelling pass is a long sitting; rows must be tight and still hittable.

| screen | key | action |
|---|---|---|
| all | `g` then `1..9` | go to screen X1..X9 |
| all | `?` | shortcut sheet |
| all | `Esc` | close drawer / sheet |
| all | `[` / `]` | previous / next selected event **without leaving the drawer** |
| X4 | `j` / `k` | move through candidates |
| X4 | `Enter` | open the drawer on the focused candidate |
| X6 | `y` | relevant |
| X6 | `n` | not relevant |
| X6 | `s` | skip |
| X6 | `u` | undo last label |
| X6 | `Enter` | commit and advance (when a choice is focused) |
| X7 | `←` / `→` | pan the timeline; `+` / `-` zoom |
| X7 | `Home` / `End` | jump to first / last event |
| X8 | `e` | export |

Non-negotiables:

- **X6 must be fully operable with one hand on `y`/`n`/`s`/`u` and never require the mouse.**
  It is the screen people do forty times in a row.
- **Text is never `user-select: none`.** Evidence is quoted verbatim into legal filings;
  selecting and copying it is functional, not incidental (DESIGN.md §8.6).
- **The timeline needs a non-visual equivalent.** An SVG chart is not accessible by being an
  SVG. Give the timeline `role="img"` with an `aria-label` that states the span, the source
  count, the incident count and **every gap with its day count**, and put a real `<table>`
  of incidents (ordinal, start, end, message count, participants) immediately below it as the
  accessible peer — it is useful sighted too.
- **Threshold state uses three channels**: good/caution/critical by distance from the chosen
  threshold, **plus** the numeric score, **plus** position on the curve.
- **Focus order is DOM order. No positive `tabindex`.** The drawer traps focus while open
  (`openSheet` already does this) and returns it to the trigger on close.
- **The exhibit export is a print artefact** and uses the same type ramp and semantics with
  **no glass and no accent** — the accent is the app's voice and the app has no voice inside
  an exhibit. That rendering already exists as `exhibit/render_pdf.py`; do not try to make
  the web preview look like the app.

---

## 6. Thousand Readers

`data-product="thousand-readers"`. Suggested port **8902**.

Read `docs/plans/thousand-readers.md` first for back-end state.

### 6.1 Server

`thousand_readers/web.py`, new, stdlib `ThreadingHTTPServer` exactly as §3.2/§3.3. `jinja2`
is already a declared dependency. Add `thousand-readers web --cache-dir data/runs --port 8902`.

**The one piece of real machinery this server needs** is a run registry: an in-process dict
of `run_id -> RunHandle`, where `RunHandle` holds the thread, the `GridConfig`, the
`ReadCache`, a `threading.Event` for pause, and the terminal state. It lives in memory only;
on restart the server rediscovers finished runs by scanning `cache_root` for directories
containing `result.json`. That is enough, because a run that was interrupted is resumed by
re-issuing the same request — the on-disk cache is the durable state, by design.

### 6.2 Screen inventory

| # | route | screen | purpose | data from Python |
|---|---|---|---|---|
| **T1** | `GET /` | Runs | pick up where you left off | one row per run dir: `run_id`, document id, backend, model, reads done / planned, finished? |
| **T2** | `GET /new` | New run | paste prose, choose a grid, see the real cost first | `Document` (segmented), `CostEstimate`, `GridConfig` |
| **T3** | `GET /run/{run_id}` | **Live read grid** | watch the picture form; pause / stop | per-read events; `RunManifest` |
| **T4** | `GET /report/{run_id}` | **Marked-up document + sentence drawer** (default landing) | fix the prose where the words are | `PanelResult` |
| **T5** | `GET /report/{run_id}/table` | Dense effects table | compare numbers | same `PanelResult` |
| **T6** | `GET /report/{run_id}/objections` | Objection clusters | what they actually said | `ObjectionCluster[]` + `ClusterRow` intervals |
| **T7** | `GET /report/{run_id}/panel` | Personas + manifest | who read it, with what settings | `Persona[]`, `PersonaBaseline[]`, `RunManifest` |

T4–T7 are `.lg-tabs` over one `PanelResult` fetch, not four page loads.

### 6.3 The HTTP API

```
GET /api/runs
200 {"runs":[{"run_id":"8570486db69a","document_id":"cold_pitch",
              "document_sha256":"4a38ca14...","backend_name":"simulated","model":"simulated",
              "reads_on_disk":817,"reads_planned":817,"finished":true,
              "started_at":"2026-08-22T03:17:09.871524+00:00","duration_s":0.46,
              "dir":"data/runs/8570486db69a"}]}
```
Built by scanning `cache_root/*/manifest.json` and counting lines in `reads.jsonl`. A run
directory with `result.json` is finished; without it, resumable.

```
POST /api/segment  {"text":"...", "title":"...", "id":"cold_pitch"}
200  {"id":"cold_pitch","title":"...","text_sha256":"4a38ca14...","n_sentences":14,
      "sentences":[{"index":0,"text":"Hi Dr. Chen,","start":0,"end":12}]}
```
Straight from `document_from_text` (re-exported by `thousand_readers.pipeline`). The user
must see the segmentation **before** committing to a run, because sentence boundaries are the
unit of measurement and the spans include leading list markers by design.

```
POST /api/estimate  {"document":{...},"grid":{...},"latency_s":2.5,"concurrency":2}
200  {"run_id":"8570486db69a",
      "n_calls":817,"est_prompt_tokens":...,"est_completion_tokens":...,
      "est_total_tokens":...,"est_wall_clock_s":1021.0,
      "reads_on_disk":0,"new_calls":817,
      "grid":{"n_personas":24,"ablated_repeats":2,"baseline_repeats":6,
              "max_sentences":25,"panel_seed":1234},
      "assumptions":"..."}
```
`run_id` here is `run_id_for(document, backend_name, grid)` — deterministic, so the estimate
already knows whether a cache exists.

```
POST /api/runs  {"document":{...},"grid":{...},"backend":"simulated","model":"...",
                 "ground_truth":null,"allow_truncate":false,"max_workers":2}
202  {"run_id":"8570486db69a","total_reads":817,"cache_hits":0}
409  {"error":"grid too large","detail":"<GridTooLargeError message, verbatim>"}
```

```
GET /api/runs/{run_id}/events        (SSE)
  event: hello     data: {"total":817,"cache_hits":0,"grid":{...},"personas":[{"id","axes"}],
                          "n_sentences":14,"variant_ids":["baseline","ablate_000",...]}
  event: read      data: {"persona_id":"p_07","variant_id":"ablate_003","repeat_index":1,
                          "composite":3.85,"scores":{"clarity":4,...},"latency_s":0.9}
  event: progress  data: {"done":412,"total":817}
  event: failed    data: {"message":"<BackendError message>","completed":412,"cache_dir":"..."}
  event: done      data: {"result_url":"/api/runs/8570486db69a/result"}
```

```
GET /api/runs/{run_id}/result     -> PanelResult.to_dict()   (the exact result.json shape)
GET /api/runs/{run_id}/manifest   -> RunManifest.to_dict()
GET /api/runs/{run_id}/reads?variant_id=ablate_003   -> the reads for one column, with objections
POST /api/runs/{run_id}/pause  {"paused":true}
POST /api/runs/{run_id}/stop
```

**How to produce the `read` events without touching the library.** `ReadCache.append` writes
one JSON object per line to `<cache_dir>/reads.jsonl` and flushes immediately (cache.py:138).
So the SSE handler **tails that file**: open it, seek to 0, emit a `read` event per line, then
poll for growth every ~100 ms until the run handle reports terminal state. Zero changes to
`runner.py`, works for a run started by the CLI in another process, and survives a server
restart mid-run. Line format is exactly `Read.to_dict()`:

```json
{"key":{"persona_id":"p_07","variant_id":"ablate_003","repeat_index":1},
 "scores":{"clarity":4,"credibility":3,"interest":4,"intent_to_act":3},
 "objection":"...","seed":1234567,"model":"simulated","latency_s":0.0}
```

Compute `composite` server-side with `Rubric.composite(scores)` (`DEFAULT_RUBRIC` is the
rubric every read uses — `runner.py:_execute` passes it explicitly) so the client does no
statistics.

If you later want lower latency than a 100 ms poll, add an optional
`on_read: Callable[[Read], None]` keyword to `panel.runner.run_panel` and call it inside
`_execute` right after `cache.append(read)`. That is a five-line change and it is additive;
the file-tail path must keep working regardless, because it is the only one that works
across processes.

### 6.4 Component vocabulary per screen

| screen | components |
|---|---|
| shell | `.lg-toolbar.lg-l2`, `.lg-tabs/.lg-tablist/.lg-tab/.lg-tabpanel`, `.lg-toast-region` |
| T1 | `.lg-list` of `.lg-row`, `.lg-progress` per unfinished run, `.lg-empty` |
| T2 | `.lg-field` + `.lg-textarea`, `.lg-slider-field` ×4 for the grid knobs, `.lg-l1` estimate card, `.lg-btn--prominent` Run, `.lg-sheet` confirmation over `--max-calls` |
| T3 | the read grid — **not** in `data.css`; build it in `readers.css` reusing the `--heat-*` ramp and `bucketFor(effect, scale)` from `data.js`. Plus `.lg-toolbar` control bar, `.lg-progress`, `.lg-toast--critical` on failure, `.lg-disclosure` for the error detail |
| T4 | disclaimer block (**`--disclaimer-surface` + `--disclaimer-ink`, `--t-subhead`** — a designed component, not fine print), the reliability gauge (**does not exist yet** — §3.7), `.lg-ab` (`new Ablation({sentences, q, scale, onSelect})`) for the marked-up document, sentence drawer as `.lg-sheet` side variant |
| T5 | `.lg-table` with `.tnum` throughout, `.lg-ci--inline` per row (`createCI` / `updateCI` / `ciGeometry`) |
| T6 | `.lg-list` ranked rows, `.lg-chip` `[model-proposed]`, share + Wilson interval as `.lg-stat` + `.lg-ci--inline` |
| T7 | `.lg-list` of personas with axis chips, `.lg-disclosure` per persona for the system prompt |

Product-specific rules (DESIGN.md §10.3):

- **The constant-lightness diverging ramp exists solely for this product**, and it is the
  sharpest instance of Rule 1: a heat cell over a translucent surface would read as a
  *different effect size* over a dark paragraph than over a light one. **The document surface
  under the heatmap is opaque, always.** Ink contrast across the whole ramp varies by less
  than half a point (11.62:1 to 12.03:1 light; 13.30:1 to 13.88:1 dark) — that is the property
  that lets a reader read their own prose *through* the heat.
- **Non-significance is visible in the encoding, not in a footnote.** A sentence failing BH
  correction renders at the `--heat-zero` step with `--pattern-nonsig` **regardless of raw
  magnitude**. A tool whose selling point is FDR correction must show the correction doing
  its work. `report/html.py::_document_html` already does exactly this; port the logic.
- **Confidence intervals are drawn, not implied.** `--ci-band` (α 0.16), `--ci-whisker` (1px,
  `--ink-2`), `--ci-cap` (5px). *A point estimate with no interval is a bug in this product.*
- **The reliability statistic gets its own instrument-health treatment and sits above the
  results.** Horizontal gauge, banded good/caution/critical, Spearman-Brown in `--t-title1`
  `.tnum`. When it lands in the critical band, **the results below get `--pattern-nonsig`
  applied wholesale.** The instrument reports its own reliability before it reports anything
  else. `report/common.py::reliability_band(spearman_brown)` already returns the band and its
  plain-language `reading` sentence; **the gauge component itself does not exist in
  `data.css` yet** (§3.7) — build it there, not in `readers.css`, so Exhibit A can reuse it
  for judge agreement later.
- **`--t-display` is used exactly once**, on the single headline effect size. One number is
  the product's answer; it should look like it.
- **Cluster colour comes from the swatch ramp** (`--sw-costs-*` / `--sw-carries-*`), never
  from the accent — a cluster is not a system action.

### 6.5 T3 — the live read grid

**Geometry.** Rows = personas. Columns = variants: one baseline column plus one per measured
sentence. A **cell** is one `(persona, variant)` pair and holds `baseline_repeats` or
`ablated_repeats` reads.

| grid | personas | columns | cells | reads |
|---|---|---|---|---|
| shipped default (`GridConfig()`) | 32 | 1 + 25 | 832 | 32 × (6 + 25×2) = **1,792** |
| demo (`--personas 24`, `cold_pitch`, 14 sentences) | 24 | 1 + 14 | 360 | 24 × (6 + 14×2) = **816** (+1 labeling call = 817) |
| existing run `0216aaecabd5` (`cover_letter`, 18 sentences) | 32 | 1 + 18 | 608 | 32 × (6 + 18×2) = 1,344 (+1 = 1,345) |

**Use DOM, not canvas.** 832 elements is nothing; a CSS `grid` of `<div>`s gets focus,
`aria` semantics and a tooltip for free, and a canvas would need a parallel accessibility
tree you would then have to maintain. Batch cell updates into one `requestAnimationFrame`
write (accumulate incoming SSE events in a `Map`, flush once per frame) so a burst of 400
reads is one style recalc, not 400. Canvas only becomes necessary past roughly 5,000 cells —
i.e. a 100-sentence document, which `max_sentences` already refuses.

**Cell encoding** — three channels, per Rule 3:

- **fill**: `--heat-*` by sign and magnitude of `(cell mean composite) − (that persona's
  baseline mean)`, stepped with `bucketFor(effect, scale)` from `data.js` so the grid and the
  marked-up document of T4 use identical steps. Positive = **the document scored better without this sentence** = the
  sentence is costing you. Get this sign backwards and every conclusion inverts; the
  convention is normative in `types.SentenceEffect`'s docstring.
- **fill state**: unfilled cells are `--bg-sunken`, partially-filled (1 of 2 reads) are
  drawn at reduced opacity with a corner notch, complete cells are solid.
- **failure**: `--caution-surface` plus a `!` glyph plus the error on hover.

**Row order matters.** Personas are sampled across five axes (`role`, `seniority`,
`skepticism`, `time_pressure`, `domain_familiarity` — `personas/axes.py::DEFAULT_AXES`).
Group rows by `role` and sort within group by `skepticism`, with a labelled gutter per group.
A grid sorted by persona id is a grid of noise; a grid sorted by axis lets you see "every
skeptical gatekeeper hated sentence 7", which is the whole point of having axes.

**Under the grid**: the live ranked list. Recompute nothing — the grid is a *progress*
display, not an estimate. Show per-sentence running mean and read counts only, and say so:
"live means, not the final estimate — CIs, FDR correction and reliability are computed once
the grid is full." The real statistics (`bootstrap_n = 2000` persona resamples,
Benjamini-Hochberg, split-half reliability) run once, at the end, inside `run_panel`. Showing
a live q-value would be a lie about how the estimator works.

**The control bar**: elapsed, reads/min, ETA, cache hits, and Pause / Stop-after-current /
Stop. Pause is a `threading.Event` the run handle checks between reads — **`run_panel` has no
pause parameter**, so implement it by wrapping the backend:

```python
class PausableBackend:
    """Wraps an LlmBackend; blocks in read() while the gate is closed.
    Not in the library: run_panel has no pause hook and does not need one."""
    def __init__(self, inner, gate: threading.Event): ...
    @property
    def name(self): return self._inner.name      # MUST pass through -- run_id_for()
                                                 # hashes backend.name into the cache id
    def read(self, *a, **kw):
        self._gate.wait()
        return self._inner.read(*a, **kw)
```

The `name` passthrough is not optional: `run_id_for(document, backend_name, grid)` hashes
the backend name into the run id, so a wrapper that reports `"pausable(simulated)"` gets its
own cache directory and every resume misses.

> **Trap: with the shipped backends there is nothing to watch.** The 817-read demo run
> completes in **0.46 s**. Any progress UI you build against `SimulatedBackend` fills before
> the browser has attached to the SSE stream. `SimulatedBackend.__init__` has **no latency
> parameter** — I checked. Add a dev-only wrapper in `web.py`:
> ```python
> class SlowBackend:   # dev only; never the default; --demo-latency 0.05
>     def __init__(self, inner, delay_s): ...
>     @property
>     def name(self): return self._inner.name   # same passthrough rule as above
>     def read(self, *a, **kw):
>         time.sleep(self._delay); return self._inner.read(*a, **kw)
> ```
> and expose it as `--demo-latency SECONDS`, default 0. 817 reads × 0.05 s ÷ 2 workers ≈ 20 s,
> which is a real progress bar you can actually design against.

> **Trap: one failed read kills the whole run, and FEATURES.md describes a UI that does not
> exist.** `runner.run_panel` collects `BackendError`s from all in-flight reads, lets the
> executor drain, and then **raises**. There is no runner-level retry and no partial result.
> `OllamaBackend` retries internally (`max_retries=2`), and that is the only retry there is.
> So the honest UI is: on `failed`, show what completed, show the cache directory verbatim
> from the error message, and offer **Resume** (which re-issues the same POST — the plan is
> rebuilt and only the missing reads execute). Do **not** build the "N reads failed, retried,
> M unrecoverable" strip from FEATURES.md until the runner actually supports per-read
> tolerance; that is a library change with its own tests, not a UI feature.

> **Trap: the objection-labeling call is never cached and runs on every invocation,
> including a pure resume of an already-complete cache.** `cli._run_or_resume` computes
> `planned_new_calls = (total - cache_hits) + 1` and comments on exactly this. Your progress
> bar must count `total_reads` for the grid and mention the "+1 labeling call" separately, or
> a fully-cached resume shows "0 of 0 reads" and then sits there for one model call with no
> explanation.

### 6.6 T4 — the marked-up document with the sentence drawer

**This is the default landing view after a run, not the table.** Writers think in the
document, not in row indices; a results table divorced from the prose makes you re-find every
sentence by eye.

**Layout.**

```
┌ .lg-toolbar.lg-l2   cold_pitch   [Document] [Table] [Objections] [Panel]   [Apply cuts] ┐
├──────────────────────────────────────────────────────────────────────────────────────────┤
│  DISCLAIMER  --disclaimer-surface, --t-subhead, --ink-1, above the fold                  │
│  "This measures a simulated panel, not people."                                          │
│                                                                                          │
│  RELIABILITY  ▓▓▓▓▓▓▓▓▓▓░░░  Spearman-Brown 0.949   GOOD          <- --t-title1 .tnum    │
├───────────────────────────────────────────┬──────────────────────────────────────────────┤
│  the document, tinted sentence by sentence │  SENTENCE DRAWER  .lg-sheet (side)           │
│  .lg-l1 OPAQUE, --measure                  │                                              │
│                                            │   Sentence 7                    +0.41 z      │
│  ▌ Hi Dr. Chen,                            │   95% CI  [0.18, 0.63]          .tnum        │
│  ▌▌▌ I loved your recent post on ...  ¹    │   q = 0.004   p = 0.0007   ★                 │
│  ▌ We are an AI-powered, best-in-class ... │   64 reads · 32 personas                     │
│  ▌ Could you book a call tomorrow?    ¹    │                                              │
│                                            │   per-persona dots  · ·· ····· ·· ·          │
│  gutter bar: width = |mean_z_delta|        │                                              │
│  colour     = sign                         │   what they said, verbatim:                  │
│  hatched    = q > alpha                    │   "Generic flattery about my post is a       │
│                                            │    copy-pasted compliment, not a reason..."  │
└───────────────────────────────────────────┴──────────────────────────────────────────────┘
```

**Building the marked-up text.** Two implementations already exist and you should reconcile
them rather than write a third. `report/common.py::document_segments(document, effects)` does
the walk in Python and guarantees "every character of `document.text` appears exactly once,
in order"; `new Ablation({sentences: [{text, effect, lo, hi, p}], q, scale})` in `data.js`
does the equivalent in the browser, with classes `.lg-ab` + `__layout __doc __s __t __inspect
__legend __ramp __key`. Use `Ablation` for the screen and keep `document_segments` for the
static report. Its three cases (which `Ablation` must also honour):

| segment | render |
|---|---|
| `sentence is None` | inter-sentence whitespace and paragraph breaks — reproduce **verbatim** so the map looks like the document |
| `sentence` set, `effect` set | tinted span, gutter bar, significance marker |
| `sentence` set, `effect is None` | **"not measured"** — a sentence dropped by `grid.max_sentences`. Render explicitly as unmeasured, **never as a zero effect.** `_document_html` uses `class="sent-unmeasured"` with the title "not measured in this run (dropped by the grid limit); its effect is unknown." |

The document lives inside `white-space: pre-wrap`, so **template indentation becomes visible
whitespace** — that is precisely why `_document_html` builds its markup in Python string
concatenation rather than in the Jinja template, and its docstring says so. Same trap in JS:
build with `document.createTextNode` and `append`, never with a template literal you have
indented for readability.

**The gutter bar** encodes `|mean_z_delta|` as *width*, colour as sign, and hatch
(`--pattern-nonsig`) as "failed FDR". Three channels again. Scale with
`common.delta_scale(effects, floor=0.5)`, which floors the domain so a run with no real
effects does not render noise at full saturation, and pass that value as `Ablation`'s
`scale`.

> **You must pass `q` explicitly.** `Ablation`'s default is `q = 0.1`; every run's real level
> is `result.manifest.stats.alpha`, which defaults to **0.05** (`StatsConfig.alpha`). Call it
> as `new Ablation({sentences, q: result.manifest.stats.alpha, scale})`. Getting this wrong
> does not error — it silently flags a different set of sentences in the browser than the
> Python report and the terminal output flag, on the same run. See §9 trap 13.

**The drawer**, opened by click or by `j`/`k` walking sentences **in effect order** (not
document order — `common.ranked_effects(result)` gives you that order; the map stays in
document order but the keyboard walks the ranking, which is what a writer wants):

| field | source |
|---|---|
| effect + CI | `effect.mean_z_delta`, `ci_low`, `ci_high` — `fmt_signed`, `fmt_ci` |
| q and p | `effect.q_value`, `p_value` — `fmt_q`; the marker from `significance_marker(effect, alpha)` |
| counts | `effect.n_reads`, `effect.n_personas` |
| per-persona dot strip | `GET /api/runs/{id}/reads?variant_id=ablate_007`, one dot per persona at its own delta |
| the three most associated objections, **verbatim** | reads for that variant, `objection` field |

> **Trap: `PanelResult` does not link objections to sentences.** `ObjectionCluster.member_keys`
> is a tuple of `ReadKey`, and a `ReadKey` carries `variant_id` — so "the objections most
> associated with sentence 7" means "objections from reads of variants *other than*
> `ablate_007`, weighted by how much more often they appear when sentence 7 is **present**".
> That is a real computation and it is not in the library. The cheap, honest version for v1:
> show the objections from reads of `ablate_007` compared with the baseline's, labelled
> "objections raised when this sentence was removed" — which is literally what the data says.
> Do not label the cheap version as attribution.

**Marking sentences for cutting.** `x` marks (inline strikethrough), `u` undoes, `U` undoes
all. Persist in `localStorage` keyed by `run_id` — this is a per-viewer convenience, not a
result, and it must not touch `result.json`, which is an artifact of a measurement. "Apply
cuts" builds Draft 2 text by removing the marked spans and POSTs it to `/api/segment` +
`/api/estimate`; the estimate will show a large `reads_on_disk` because a draft with exactly
sentence *i* deleted **is** the `ablate_i` variant already read 64 times. That warm-start is
real and it is the best demo this product has.

### 6.7 Keyboard control and accessibility

| screen | key | action |
|---|---|---|
| all | `?` | shortcut sheet |
| all | `1`..`4` | switch tab (Document / Table / Objections / Panel) |
| T3 | `space` | pause / resume |
| T3 | `←→↑↓` | move the focused cell; the cell announces persona, variant, reads done, delta |
| T4 | `j` / `k` | next / previous sentence **in effect order** |
| T4 | `Enter` | open the drawer on the focused sentence |
| T4 | `x` / `u` / `U` | mark for cutting / undo / undo all |
| T4 | `Esc` | close drawer, focus returns to the sentence |
| T5 | `s` | cycle sort (rank / document order / q) |

Non-negotiables:

- **The heat ramp is never the only channel.** Every tinted sentence also carries a bottom
  rule whose thickness encodes magnitude (`--rule-effect-0..3`), a significance marker
  character, and a `title`/drawer with the numbers. Greyscale-print the report and every
  conclusion must survive; that is DESIGN.md §11.7 and it is the real test of Rule 3.
- **The grid needs a text equivalent.** Give the grid `role="grid"` with
  `aria-rowcount`/`aria-colcount`, each cell `role="gridcell"` and an `aria-label` naming
  persona, sentence, reads-done and delta. A live region announces coarse progress
  ("400 of 817 reads") **at most every 5 seconds** — announcing every read would be an
  unusable scream.
- **`prefers-reduced-motion`.** Cells must not animate in individually under reduced motion;
  paint them on the next frame with no transition. `--dur-*` all become `1ms` and
  `--spring-*` become `linear` automatically (DESIGN.md §4.4) — **1 ms, not 0 and not
  `transition: none`**, so `transitionend` still fires and no state machine stalls. Even so,
  never await a transition event without a timeout.
- **The disclaimer is a component, above the fold, in both the HTML and the terminal report**,
  at `--t-subhead` on `--disclaimer-surface` with `--disclaimer-ink` (which is `--ink-1`,
  **not** `--ink-2` — it is not fine print). `PanelResult.disclaimer` is a required non-empty
  field and `VALIDITY_DISCLAIMER` is its default. Render it verbatim.
  `report/html.py::_text_markup` exists precisely because `markupsafe.escape` rewrites
  apostrophes to `&#39;` and would mangle "the model's simulated panel" — the one string in
  this product that must never be paraphrased. Do the same in JS: escape `&`, `<`, `>` only,
  or set it with `textContent`.
- **Reliability outranks everything.** If `reliability_band(spearman_brown)` is critical, the
  results section renders with `--pattern-nonsig` wholesale and the header says plainly that
  the instrument could not distinguish signal from noise today. Do not let a visual design
  make a failed instrument look tidy.

---

## 7. Build order

The ordering principle: **something demoable at the end of every stage**, and the riskiest
unknown (does glass actually work in a product page?) is retired first. Estimates assume one
person who has read this document and the two other plans.

### Stage 0 — Prove glass works in a product page *(1 day)*

Do **not** start with a screen. Start with one page that loads
`tokens → base → material → motion → components → data` and renders one of each component,
served by Mailroom's existing FastAPI app at `/glass-check`.

1. **Open `components-lab.html` and `data-gallery.html` in a browser first.** They already
   exist and they are the reference rendering. Everything you build is checked against them.
2. Write `css/base.css` (§3.4). It is the only missing layer, and both `components.css` and
   `data.css` declare a load order that includes it — they currently restate the focus rule
   themselves precisely because base.css was not finished.
3. Add the two static mounts and the CSP header (§3.2, §3.3).
4. Build `/glass-check`: the shell of §3.8, one of each component, served by Python from disk
   rather than opened as a `file://` page. This is not the same test — `file://` has no CSP,
   different module resolution, and no server-side theme attribute.
5. Load it at `data-product="mailroom"` and again at `"exhibit-a"`, in light, dark, and
   unstamped-system-default.

**Deliverable:** a page proving the design system loads over HTTP under the real CSP, the
focus ring is visible on glass, the theme matrix works, and no `px` font-size survives a
root-size change. If something in `material.css`, `components.css` or `data.css` breaks when
served rather than opened, you find out on day one on a throwaway page — not on day nine
inside the triage board.

> This is also the moment to fold the three lab pages into the single `gallery.html` of
> DESIGN.md §11, because you are already doing 80% of it. It pays for itself the first time
> a token changes.

### Stage 1 — Mailroom triage board *(2–3 days)*  ← **first demo**

`Archive` migration (`handled`, `idx_documents_due`), `GET /api/cards`, the M1 rewrite, the
shell template, `mailroom web` subcommand.

**Why first:** the smallest screen with the biggest visible change, on the only product that
already has a working server, and it needs zero new interaction machinery — it is rows in
bands. At the end of it you can put a laptop in front of someone and they immediately
understand what the product is for. It also forces the shell, the toolbar, the theme toggle,
the text-size control and the toast region into existence, all of which every later screen
reuses.

**Demo script:** empty archive → "Try the eight bundled example letters" → the board fills
with OVERDUE / THIS WEEK / LIKELY SCAM / NO DEADLINE FOUND → mark one handled → it moves.

### Stage 2 — Mailroom tap-to-source split view *(3–4 days)*  ← **the headline demo**

`Archive.get_doc_text`, `GET /api/letters/{id}` + `/pages`, the split-view template,
`provenance.js`.

**Why second:** it is the single most persuasive thing in the entire repository. Clicking
"Reply or act by September 4, 2026" and watching the letter scroll to the exact seventeen
characters that produced it is the whole product argument in one gesture, and it needs one
new Python method.

**Demo script:** open the IRS letter → click the deadline → the span highlights → click the
amount → `$2,473.00` highlights → press `n` to walk every fact in the letter.

### Stage 3 — Thousand Readers report screens *(3–4 days)*

`web.py` (stdlib), `/api/runs`, `/api/runs/{id}/result`, T1, T4, T5.

**Why third:** the data is already on disk (`data/runs/0216aaecabd5/result.json` is a real
32-persona, 18-sentence result), the rendering logic already exists in
`report/html.py` and `report/common.py`, and **there is nothing live to get wrong** — no
streaming, no jobs, no threads. It is the cheapest possible way to get the second product
onto glass, and it forces the stdlib server, the router and the static handler into
existence, which Exhibit A then inherits.

**Demo script:** `thousand-readers demo` in one terminal → open `/` → the run is listed →
open it → the marked-up document with the reliability gauge above it → `j`/`k` through the
ranked sentences → drawer with CI, q-value and verbatim objections.

### Stage 4 — Exhibit A shell, overview, search and provenance drawer *(4–5 days)*

`web.py`, `/api/store`, `/api/issue`, `/api/search`, `/api/events/{id}/thread`, X1, X3, X4,
the drawer.

**Why here:** it is the third product's on-ramp, and the drawer is reused by four later
screens. Hold the `VectorIndex` at startup rather than rebuilding per request (§5.3).

**Demo script:** point it at `demo-out/data` → 2,026 events across 8 sources → type an issue
in plain words → 400 candidates ranked → open one → the thread around it, the source file,
the row ref, the sha256.

### Stage 5 — Exhibit A calibration screen *(4–5 days)*

X6, `/api/calibrate/*`, the PR curve component, the not-ready state, undo.

**Why not earlier:** it needs the drawer's window renderer, and it is the screen with the
most ways to be subtly wrong (hidden scores, skip semantics, the zero-positive-labels error).
Give it a clear run.

**Demo script:** 40 unlabelled messages → answer `y`/`n`/`s` with one hand → watch the curve
appear at the first "yes", the threshold move 0.48 → 0.34, and the recall interval narrow
[0.207, 1.000] → [0.476, 1.000] → "good enough, stop here".

### Stage 6 — Exhibit A incident timeline *(4–5 days)*

X7, `/api/incidents`, `/api/coverage`, the timeline component, drag-to-filter.

**Demo script:** three years of dispute in one strip → 49 incident blocks → the hatched
130-day void labelled "no data in any source" → click it → the coverage report's own sentence
about it.

### Stage 7 — Thousand Readers live grid *(4–5 days)*

T2, T3, `/api/segment`, `/api/estimate`, `POST /api/runs`, SSE by tailing `reads.jsonl`, the
`--demo-latency` wrapper, pause/stop.

**Why last of the headline screens:** it is the only one that needs threads, streaming and a
run registry, and it is the only one that cannot be demoed at all without deliberately
inserting latency. Everything else is finished by now, so this is the only moving part.

**Demo script:** paste a cover letter → see the segmentation → see "817 calls, ~17 minutes" →
Run → watch 24 × 15 cells fill by persona group → pause → resume → the report opens itself.

### Stage 8 — The rest *(ongoing)*

Mailroom M4–M7, Exhibit A X2/X5/X8/X9, Thousand Readers T6/T7, the print stylesheets, and
`glass-verify.js`. All useful, none of them a demo.

### What to cut if time runs out

Cut **Stage 8 entirely**, then **Stage 7**, then **Stage 6**. Do not cut Stage 0 (you will
pay for it five times over) and do not cut Stage 2 (it is the reason the repository exists).

---

## 8. Testing the front ends

There are 1,024 back-end tests and zero front-end tests. Do not try to fix that with a
browser-automation stack — there is no npm, and Playwright/Selenium would be a bigger
dependency than everything else in the repo combined. Test the seams you actually control.

### 8.1 Python: routes, shapes, and the loopback guard

`fastapi.testclient` for Mailroom (already used by `tests/test_m7_cli.py`); for the two
stdlib servers, start `ThreadingHTTPServer` on port 0 in a fixture and drive it with
`urllib.request`. Test list, per product:

- every route returns 200 and the documented content type;
- every `/api/*` response validates against the shape in §4.2 / §5.3 / §6.3 — assert on keys
  and types, not on values;
- **the loopback guard covers mounted static paths too.** This is the test that matters most:

```python
def test_static_mount_is_behind_the_loopback_guard(tmp_path):
    app = create_app(archive_path=tmp_path / "a.sqlite3")
    with TestClient(app, client=("10.0.0.7", 51234)) as c:
        assert c.get("/shared/glass/css/tokens.css").status_code == 403
        assert c.get("/").status_code == 403

def test_dns_rebinding_is_refused(tmp_path):
    app = create_app(archive_path=tmp_path / "a.sqlite3")
    # client= MUST be a real loopback IP. See the note below -- with the default
    # TestClient this test passes vacuously and proves nothing.
    with TestClient(app, client=("127.0.0.1", 51234)) as c:
        assert c.get("/", headers={"Host": "evil.example.com"}).status_code == 403
        assert c.get("/", headers={"Host": "127.0.0.1:8899"}).status_code == 200
        assert c.get("/", headers={"Host": "localhost:8899"}).status_code == 200
```

> **The trap that cost me a wrong draft of that test, so it does not cost you one.**
> Starlette's default `TestClient` sets the ASGI peer to the string `"testclient"`, and its
> default `Host` is `testserver`. `mailroom.web._peer_address` calls
> `ipaddress.ip_address("testclient")`, gets a `ValueError`, and returns `None` — which
> `_is_local_request` deliberately treats as "in-process call, never crossed a network" and
> allows. **So the Host check is skipped entirely for a default `TestClient`, and
> `TestClient(app).get("/", headers={"Host": "evil.example.com"})` returns 200.** I ran both
> versions: default client → 200 (guard never consulted), `client=("127.0.0.1", 51234)` →
> 403 (guard fires). The `None` behaviour is correct and documented in `_peer_address`'s
> docstring; the test just has to opt in to having a peer.

- **static path containment**: `GET /shared/glass/../../../etc/passwd` and its URL-encoded variants
  return 404, not a file;
- **the CSP header is present on every HTML response** and contains neither
  `'unsafe-inline'` nor a scheme other than `'self'`/`data:`;
- **no HTML response contains a `<script>` with inline content or an `http(s)://` URL.** One
  test, a regex over every rendered page, and the "no CDN" rule stops being a promise:

```python
FORBIDDEN = re.compile(r"https?://(?!127\.0\.0\.1|localhost)|<script(?![^>]*\ssrc=)")
```

- **provenance spans**: for each bundled fixture letter, build the card, archive it, read it
  back, and assert `get_doc_text(doc_id).split("\f")[f.page_index][f.char_start:f.char_end]
  == f.raw_text` for every fact. I ran this by hand and it was 17/17, 17/17, 13/13, 13/13,
  5/5 — make it a test so it stays true.

### 8.2 JavaScript: `glass-verify.js` and a node-free unit runner

`js/spring.test.js` already exists and shows the pattern: a plain ES module of assertions,
runnable in a browser. Follow it. Put pure logic (span slicing, band assignment, effect
ordering, grid coordinate math) in modules with no DOM dependency and test them the same way.

Then write `js/glass-verify.js` (DESIGN.md §11.2), which is the highest-value front-end test
in the system: it walks every text node, composites its ancestors' declared glass recipes
over both extremes of each layer's declared band, computes the WCAG ratio, and **fails the
page** if any node is under its floor — **7:1 under `[data-product="mailroom"]`, 4.5:1
elsewhere**. It must also flag any use of `--ink-2` on an L2/L3 surface (§1.4). Run it on
`gallery.html` and on one real page per product.

### 8.3 The manual checklist (DESIGN.md §11), per screen

1. The **theme matrix**: 3 theme states (bare `:root` light, `prefers-color-scheme: dark`
   unstamped, explicit `[data-theme]` both ways) × 3 accessibility states (default,
   reduced-transparency, increased-contrast) = 18 renderings. **The unstamped system-default
   state is a first-class case and is where theme bugs actually live.**
2. **Focus traversal** on every control on every material, in every theme. The measured worst
   case is 5.14:1; a visual check catches *clipping*, which no measurement will.
3. **Reduced motion**: no pointer light tracking, no view transitions, all transitions ≤ 1 ms,
   scroll edge and specular rim both still present, nothing looks unfinished.
4. **Greyscale and colour-blind simulation** of the verdict triple, the PR curve, and the heat
   ramp. Each must remain readable with hue removed entirely.
5. **Zoom to 200% and root font-size to 24px**; then `--type-scale: 1.35` on top. Nothing may
   clip or overlap, and no `px` font-size may survive.
6. **Keyboard-only pass** through every screen with the mouse physically unplugged.

---

## 9. Cross-cutting traps

Ordered by how much time each will cost you if you meet it unprepared.

**1. `data-product` on `<html>` is not decoration.** It selects an entire token block. Without
it Mailroom renders at scale 1.0 with 44px targets and 5:1 verdict colours, which is a
different (and non-compliant) product. Set it in the shell template, server-side, never from
JS.

**2. The reliability band names do not match the token names.**
`report/common.py::reliability_band` returns `key` ∈ `{"stable", "moderate", "unstable",
"unusable"}`; the tokens are `--reliability-good`, `--reliability-caution`,
`--reliability-critical`. Map them explicitly and once:
`stable → good`, `moderate → caution`, `unstable → critical`, `unusable → critical`. Do not
rename either side: the band keys are stable slugs used in markup and the tokens follow the
system's semantic ladder.

**3. `select_autoescape`'s defaults are wrong for `.j2` templates.** It matches the *final*
suffix, so `"letter.html.j2".endswith("html")` is `False` and autoescape is silently **off**
for exactly the templates where it is a security requirement.
`mailroom/card/render.py:60` documents this and passes
`enabled_extensions=("html.j2",)`. Do the same in all three products. There is no warning if
you get it wrong; you just start serving OCR text as markup.

**4. A backend wrapper must pass through `.name`.** Both Thousand Readers
(`run_id_for(document, backend_name, grid)`) and Exhibit A (the manifest's `judge_backend`
field) hash or record the backend name. A `PausableBackend` or `SlowBackend` that reports its
own name gets its own cache directory, misses every resume, and writes a manifest that names
a thing that does not exist.

**5. `as_of` must be one value per request.** Mailroom's bands come from SQL over `due_date`
while countdowns come from `Archive._refresh_countdown` against `as_of` (or `date.today()`).
Two different dates in one response produces "THIS WEEK / 3 days ago". Thread one value.

**6. Never render a card that has not been through the archive.** `add_card` redacts the
whole `card_json` blob; a freshly built `ActionCard` carries the real SSN in
`fact.raw_text` by the provenance invariant. The current upload flow is correct because it
303s to a route that reads from the archive. Any "preview" screen breaks that.

**7. The exhibit and the printable card are *print artefacts*, not app screens.** They use the
same type ramp and semantics with **no glass and no accent** — the accent is the app's voice
and the app has no voice inside an exhibit or on a card taped to a refrigerator. Do not
"unify" `card.html.j2` or `render_pdf.py` with the web templates.

**8. Model output is always marked, everywhere it appears.** Exhibit A:
`types.MODEL_PROPOSED_MARKER` (`[model-proposed]`) plus `--unknown-ink`; `RelevanceJudgment.
model_rationale` is audit-only and must be visually boxed as model output in the drawer and
must never appear near an evidence body. Thousand Readers: `ObjectionCluster.label_source`
is validated at construction to contain the word "model" — render it. These are structural
guarantees in the type layer; the front end is the last place they can be broken.

**9. Rule 1 is a correctness constraint, not a style rule.** Data-encoding colour on a
translucent surface changes its apparent value. The heat cell, the verdict pill, the
threshold state chip, the coverage band and the PR curve all sit on `--bg-opaque` or an
`.lg-l1` opaque surface. If a design review ever says "this card would look better as glass",
the answer is the DESIGN.md §0 paragraph, not a compromise.

**10. `docs/plans/exhibit-a.md` §7.2 lands in your calibration screen.**
`cli._render_window_lines` shows the human a model prompt. Fix it in the CLI *and* do not
reproduce it in the web UI. Build the transcript from `window.events_in_order()`.

**11. `mailroom/types.py` and `exhibit_a/types.py` are frozen contracts.** Both say so in
their headers. `handled`, `problems`, `pages_json` and every other front-end need go in the
database and the API layer, never into `card_to_dict` (a versioned wire format) or into
`ExhibitEntry` (which has **no field that could carry model text**, structurally, on purpose,
with a test named after it).

**12. `data.js`'s Benjamini-Hochberg default disagrees with the product's alpha.**
`benjaminiHochberg(pvalues, q = 0.1)` and `new Ablation({q = 0.1})` default to 0.1;
`thousand_readers.types.StatsConfig.alpha` defaults to **0.05** and is recorded per run in
`result.manifest.stats.alpha`. Always pass the run's own value, and write a test that
compares the JS decision to the Python `effect.significant` flag for every sentence of a real
`result.json`. Two FDR implementations that disagree on one sentence is the worst bug this
product can have, and neither side will complain.

**13. The offline backends are honest stand-ins, not mocks — and they are weak.** Exhibit A's
demo selects 140 messages at precision 0.406 and reports 49 incidents where the truth is 9.
The front end must not paper over that: show the precision interval next to the count, show
the incident count next to the `gap-hours` control, and let the user see the numbers move.
A UI that makes a word-counting judge look confident is worse than no UI.

---

## 10. File manifest — everything you are creating

```
docs/plans/frontends.md                                  this file

products/shared/glass/
  css/base.css                                    NEW  §3.4  (~250 lines; the one real gap)
  css/data.css                                    EDIT  §3.7  add the reliability gauge
                                                        (the one DESIGN.md 10.3 component
                                                         the kit does not have -- re-check,
                                                         this file was still growing)
  js/data.js                                      EDIT  §3.7  its controller
  js/glass-quality.js                             NEW  §3.5
  js/glass-verify.js                              NEW  §8.2  (dev only)
  gallery.html                                    NEW  §8.3  (unified 18-state matrix;
                                                        components-lab.html, data-gallery.html
                                                        and motion-lab.html already exist)

products/mailroom/mailroom/
  web.py                                          EDIT  mounts, CSP, FileSystemLoader,
                                                        /api/*, M1-M7 routes
  cli.py                                          EDIT  `mailroom web` subcommand
  outputs/archive.py                              EDIT  get_doc_text, _migrate, set_handled,
                                                        problems table, idx_documents_due
  webui/templates/{_shell,triage,letter,search,settings,help,add,problems}.html.j2   NEW
  webui/static/css/mailroom.css                   NEW
  webui/static/js/{app,triage,provenance,shortcuts}.js                               NEW
  tests/test_m8_web.py                            NEW  §8.1

products/exhibit-a/exhibit_a/
  web.py                                          NEW  stdlib server, router, SSE, jobs
  cli.py                                          EDIT  `exhibit-a web`; fix _render_window_lines
  webui/templates/*.j2                            NEW  X1..X9 + drawer
  webui/static/css/exhibit.css                    NEW
  webui/static/js/{app,search,calibrate,timeline,drawer,shortcuts}.js                 NEW
  tests/test_m9_web.py                            NEW

products/thousand-readers/thousand_readers/
  web.py                                          NEW  stdlib server, run registry,
                                                       reads.jsonl tail, SlowBackend,
                                                       PausableBackend
  cli.py                                          EDIT  `thousand-readers web`
  panel/runner.py                                 EDIT (optional) on_read callback
  webui/templates/*.j2                            NEW  T1..T7
  webui/static/css/readers.css                    NEW
  webui/static/js/{app,grid,markup,drawer,shortcuts}.js                              NEW
  tests/test_m9_web.py                            NEW
```

### The commands that must work when you are done

```bash
# each in its own terminal; each refuses any non-loopback bind and any non-loopback peer
python3 -m mailroom.cli web                         # http://127.0.0.1:8899
exhibit-a web --data-dir ./demo-out/data            # http://127.0.0.1:8901
thousand-readers web --cache-dir ./data/runs        # http://127.0.0.1:8902

# and the three suites stay green
cd products/mailroom         && python3 -m pytest   # was 624
cd products/exhibit-a        && python3 -m pytest   # was 221
cd products/thousand-readers && python3 -m pytest   # was 179
```

### One last thing

If, six months from now, you open this and the honest answer is "I have two weekends, not two
months" — build **Stage 0 and Stage 2** and nothing else. A Mailroom card whose every number
you can click to see the exact characters in the letter that produced it is a finished,
demonstrable, genuinely useful thing. Three half-built web apps are not.
