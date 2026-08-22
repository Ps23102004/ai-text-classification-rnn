# Liquid Glass — continuation plan

**Written:** 2026-08-22, against commit `4685d13` plus untracked work in the tree.
**Area:** `/home/user/ai-text-classification-rnn/products/shared/glass/`
**Audience:** you, months from now, with no memory of building this and no AI agent.

Every number in this document was either read out of the actual file or produced by running
the actual command on this machine on the day it was written. Screenshots were taken in
Chromium 141 headless (`/opt/pw-browsers/chromium-1194/chrome-linux/chrome`) and looked at.
Where something does not work, it says so in those words. Where something was not verified,
it says "assumed".

> **Companion document.** `docs/plans/frontends.md` is the plan for the three *product*
> front ends — servers, page shells, routes, how each product mounts this directory. It was
> written the same day by a different pass. **That document owns integration; this one owns
> the design system's own internals.** Where they overlap, prefer this one for material,
> token, refraction, contrast and performance facts; prefer that one for "how does Mailroom
> serve `/shared/glass/css/tokens.css`".

> **The tree was moving while this was written.** `css/components.css`, `css/data.css`,
> `js/components.js`, `js/data.js`, `components-lab.html` and `data-gallery.html` all landed
> as untracked files during the session, in that order, and the last three arrived *after*
> most of the measurements below were taken. Run `git status products/shared/glass` first: it will tell
> you what survived. Everything measured in §5, §6 and §8 concerns `tokens.css`,
> `material.css`, `motion.css` and the lens, none of which changed during the session — those
> numbers stand. The component and data layers were read, rendered and smoke-tested but not
> exhaustively measured; §10 item 3 is how you finish that.

---

## 0. Sixty seconds to a running system

There is no build step, no npm, no bundler, no CDN and no webfont. Everything is plain CSS
custom properties and native ES modules. To look at it:

```bash
cd /home/user/ai-text-classification-rnn/products/shared/glass
python3 -m http.server 8791 --bind 127.0.0.1
# then open http://127.0.0.1:8791/components-lab.html
#            http://127.0.0.1:8791/motion-lab.html
```

Both lab pages link their stylesheets **relatively** (`href="css/tokens.css"`), so serving
the `glass/` directory itself is the only thing that works out of the box.

To check the parts that have machine checks:

```bash
cd products/shared/glass
node js/spring.test.js        # 21 tests. All pass. ~420ms.
node js/spring.js --check     # re-solves the springs, diffs tokens.css AND motion.css
                              # -> "16 declaration(s) checked, 0 drifted."  exit 0
python3 scripts/spring.py     # the spring table + the four linear() strings
python3 scripts/color2.py     # neutral ramp, gamut limits, flat contrast checks
python3 scripts/glass2.py     # per-layer alpha derivation, glass ink ramp, opaque surfaces
python3 scripts/lens.py       # a 15-stop exploration + the specular falloff table
python3 scripts/gen_filters.py svg/filters.svg   # regenerates the filters, byte-identical
```

All five Python scripts exit 0 and print to stdout only. **`scripts/gen_filters.py` with no
argument writes `filters.svg` into the current working directory** — always pass the path.

**None of this runs in CI.** `.github/workflows/tests.yml` runs `pytest` for the three
Python products only. `node js/spring.test.js` is enforced by a human remembering to run it.
Adding it to CI is a five-line change and is item 6 in §10.

---

## 1. Inventory: what exists, what is stubbed, what is missing

### 1.1 What is actually on disk

| file | lines | state |
|---|---:|---|
| `DESIGN.md` | 1461 | Complete and excellent. **Its Appendix A file list is wrong** — see §1.3. |
| `css/tokens.css` | 1174 | **Complete and shipped.** The contract. 438 custom properties. |
| `css/material.css` | 829 | **Complete.** L1/L2/L3, rim, sheen, text scrim, page scrim, all three fallback rungs. |
| `css/motion.css` | 613 | **Complete.** Springs, helper classes, press, stagger, view transitions, scroll edge. |
| `css/components.css` | 1433 | **Written, untracked, rendering.** 18 component families. Landed mid-session. |
| `css/data.css` | 1858 | **Written, untracked.** All 9 data components (sections 0–10). Landed mid-session. |
| `js/spring.js` | 505 | **Complete.** Solver + CLI (`--css`, `--check`). |
| `js/spring.test.js` | 380 | **Complete.** 21 tests, all passing, incl. RK4 proof of the closed form. |
| `js/material.js` | 472 | **Complete.** Filter injection, refraction probe, light, scroll governor. |
| `js/glass-motion.js` | 267 | **Complete.** Environment, scroll edge, stagger. |
| `js/glass-morph.js` | 235 | **Complete.** View Transitions + FLIP + instant, one curve. |
| `js/components.js` | 811 | **Written, untracked.** 11 exported initialisers. |
| `js/data.js` | 1559 | **Written, untracked, landed last.** Renderers + controllers for all 9 data components. Never rendered by any lab page — see §1.2. |
| `svg/filters.svg` | 174 | **Generated, correct-per-generator, but the map inside it is wrong.** See §6. |
| `scripts/*.py` | 486 | All five run. Two of them do **not** reproduce what ships — see §1.4. |
| `components-lab.html` | 494 | **Written, untracked.** The component bench. Renders. Loads tokens + material + motion + components; **not** data. |
| `data-gallery.html` | 336 | **Written, untracked, landed last.** The data-component bench. Renders. See §1.2. |
| `motion-lab.html` | 562 | **Complete.** Loads only `tokens.css` + `motion.css` and stands in for the filters itself. |

### 1.2 What does not exist

| named in DESIGN.md | reality |
|---|---|
| `css/base.css` | **Does not exist.** Reset, root type, the global `:focus-visible` rule, print. `components.css` restates the focus rule at `:where()` specificity precisely because base.css is missing (see its header comment, line 38). Every lab page currently hand-rolls `html{font-size:100%}` and body type. |
| `gallery.html` | **Does not exist.** DESIGN.md §11 makes it the whole verification protocol. `components-lab.html`, `data-gallery.html` and `motion-lab.html` cover parts of it; **nothing** covers the automated 18-state theme matrix, the contrast walker, the refraction acceptance test, focus traversal, the scripted scroll, greyscale/colour-blind simulation, or 200% zoom. |
| `js/glass-quality.js` | **Does not exist.** The governor's *tokens* exist (`[data-glass-quality="medium"|"low"]` in tokens.css §11 and material.css §9/§10, and `material.js` honours the attribute). Nothing sets it. About 25 lines of work. |
| `js/glass-verify.js` | **Does not exist.** The automated contrast walker of DESIGN.md §11.2. This is the single most valuable missing file — see §10 item 3. |
| `js/glass-lens.js` | **Does not exist.** Tier-2 squircle-SDF lenses (DESIGN.md §2.4). Do not build this until the Tier-1 lens is fixed (§6); it would inherit the same bug. |
| `js/glass-filters.js`, `js/glass-light.js` | **Do not exist as separate files.** Both jobs live in `js/material.js` — `installFilters()` and the light section. This is a rename, not a gap. |

`data-gallery.html` (336 lines, untracked, landed last) is **not** the `gallery.html` of
DESIGN.md §11 and should not be mistaken for it. It renders the nine data components against
`tokens.css` + `material.css` + `data.css` + `data.js`, with seven `<select>`s that stamp
`data-theme`, `data-transparency`, `data-contrast`, `data-motion`, `data-product`,
`data-density` and `--type-scale` on `<html>` — so it covers DESIGN.md §11.1's matrix
*manually*, one state at a time, for the data layer only. It has no contrast walker, no
refraction test, no focus traversal, no scripted scroll and no colour-blind simulation.
Rendered and inspected: all nine components paint correctly in both themes.

### 1.3 The DESIGN.md Appendix A divergence table

Appendix A is the file map a reader will trust first, and it is stale. Fix it or you will
lose an hour. Real → documented:

| DESIGN.md says | actually |
|---|---|
| `materials.css` | `material.css` (singular). The plural spelling also appears in the load-order comments of `tokens.css:9`, `motion.css:5`, `components.css` and `motion-lab.html`. |
| `js/glass-filters.js` | `js/material.js` → `installFilters()` |
| `js/glass-light.js` | `js/material.js` → the light section (`start()`, `refresh()`, `enableTilt()`) |
| `scripts/glass.py` (§1.3) | `scripts/glass2.py` |
| `.lg-glass` (§3.2, §3.3) | **Nothing. This class does not exist in any stylesheet.** The rim and sheen are implemented on `.lg-l1, .lg-l2, .lg-l3`. `motion-lab.html:344` still writes `class="lg-glass lg-l3 pad"`; the `lg-glass` there is inert. |
| `<symbol id="lg-map-md">` + `feImage href="#lg-map-md"` (§2.3) | A `data:` URI. `feImage` pointing at an internal element renders **nothing** in Chromium 141 — the filter silently becomes a pass-through. Documented at the top of `svg/filters.svg`. The doc's markup, pasted verbatim, would ship a lie. |

### 1.4 The scripts do not all reproduce what ships

DESIGN.md Appendix B says "if a token disagrees with this document, the script is the
tiebreaker". That is true for `spring.py` and for parts of `glass2.py`, and **false** for
the rest. Verified by running them:

| script | reproduces the shipped values? |
|---|---|
| `scripts/spring.py` | **Yes, exactly.** Same four `linear()` strings as tokens.css and motion.css. `node js/spring.js --check` proves it mechanically. |
| `scripts/gen_filters.py` | **Yes** — `python3 scripts/gen_filters.py /tmp/x.svg && diff /tmp/x.svg svg/filters.svg` is empty. (The generator is faithful; the *optics* it encodes are wrong — §6.) |
| `scripts/color2.py` | **Yes** for the neutral ramp and the gamut table. |
| `scripts/glass2.py` | **Partly.** Its alpha-derivation and glass-ink-ramp sections match DESIGN.md §1.3/§1.4 exactly. Its **heat ramp section prints a different ramp from the one that ships** (`L=0.945 / chroma 88% of max` vs the shipped `L=0.900 / cap 0.0480`), and its **Exhibit A curve section prints the *rejected* colour pair**, the one that measures 1.06:1 apart in greyscale — the diagnosis, not the fix. Nothing in any script derives the shipped corrected pair (`--dv-recall`, `--dv-precision`). |
| `scripts/lens.py` | **No.** It uses `BEVEL = 0.16` and prints a 15-stop set; the shipped filters use a 7-sample ladder at bevels 0.22/0.12/0.06. Only its **specular falloff table** (`p = 14`) matches what ships (`--spec-i0..i4` in tokens.css). |

**Do not delete these scripts.** They are the derivations for numbers you cannot otherwise
justify. Just do not believe Appendix B's claim that running them regenerates the tokens.

---

## 2. What actually renders today

Screenshots taken at 1280×900 and 1400×1200 in Chromium 141 headless and inspected.

**It works, and it looks like the thing it is trying to be.** L1/L2/L3 render as three
distinguishable depths over a saturated gradient bed; the specular rim reads as a lit edge
rather than a stroke; the drop shadows separate the panes; dark mode is correct and the
brighter `--spec-gain: 1.35` genuinely does the separating work the design claims. The
component kit renders: buttons, segmented control, toolbar, sidebar, list rows, fields,
tabs, tooltip/toast triggers, progress, spinner, empty state, drop zone all lay out
correctly in both themes.

Feature support in the target engine, probed directly (all `true`):

```
corner-shape: squircle ......... true      mask-composite: exclude ....... true
backdrop-filter: url("#…") ..... true      mix-blend-mode: plus-lighter .. true
backdrop-filter: blur(1px) ..... true      oklch(from … l c h / a) ....... true
rotate: atan2(1,1) ............. true      document.startViewTransition .. true
calc(sibling-index() * 1ms) .... true
```

So on this engine **no `@supports` fallback in the system is currently exercised**. Every
degradation path in §8 is written but has never been seen. That is the largest untested
surface in the design system.

Modes that were rendered and looked at, all of which look deliberate:

- `?transparency=reduce` — fully opaque surfaces, 1px `--border-control`, blur gone,
  shadows simplified. Composed, not stripped.
- `?contrast=more` — same, plus the collapsed ink tiers.
- `?glass-quality=low` — visually identical to reduced transparency, as designed.
- `?glass-refraction=off` — the rung-2 fallback: wider rim band at half peak plus the inset
  depth ring. Indistinguishable from the full material at a glance, which is the stated goal.
- `?theme=dark`, `?product=mailroom` — both correct.

**One visible defect found in reduced-transparency light mode:** `--bg-opaque` resolves to
`--n-000` (#FFFFFF) and `--g1-opaque` / `--g3-opaque` also resolve to `--n-000`. An opaque
content block (an evidence quote, a heat surface) sitting on an L1 card or an L3 sheet is
therefore **invisible** — 1.00:1 against its own container — unless it carries its own
border. Anything in `data.css` that paints on `--bg-opaque` inside a glass surface must
carry `border: 1px solid var(--hairline)` unconditionally, or set `--bg-opaque` to
`--n-025` under `[data-transparency="reduce"]`. Not currently handled anywhere.

---

## 3. The token vocabulary

This is the complete list. It is generated from `css/tokens.css`, not remembered.

**The rule that keeps this system coherent:** a page or a component reads **Tier 1 only**.
Never read a `--n-###`, never read a `--good-l-ink`, never read a `--dk-*`. Tier 0 primitives
that are *not* colour (springs, type, geometry, spacing, patterns) are fine to read directly
— they have no theme variants.

### 3.1 Tier 1 — role tokens (the ones a page uses)

**Ground and ink**
```
--bg-app  --bg-app-2  --bg-sunken  --bg-opaque
--ink-1  --ink-2  --ink-3  --ink-inverse  --ink-on-fill  --ink-on-bright  --ink-2-glass
--hairline  --border-control  --border-strong
```

**Accent and the four semantics** (each: ink · fill · on-fill · surface · border)
```
--accent  --accent-fill  --on-accent  --accent-soft
--good      --good-fill      --on-good      --good-surface      --good-border
--caution   --caution-fill   --on-caution   --caution-surface   --caution-border
--critical  --critical-fill  --on-critical  --critical-surface  --critical-border
--unknown   --unknown-fill   --on-unknown   --unknown-surface   --unknown-border
```
Note the border tokens are named `--good-border`, not `--sem-good-border` as DESIGN.md §5.3
writes them.

**Glass, per layer N ∈ {1,2,3}**
```
--gN-tint  --gN-blur  --gN-sat  --gN-con  --gN-bri  --gN-lens  --gN-backdrop
--gN-rim-top  --gN-rim-bot  --gN-sheen-a  --gN-shadow  --gN-opaque
```
`--gN-backdrop` is the whole filter chain as one value. **Always consume it whole.** Every
accessibility and quality mode flips exactly that one property to `none`; re-composing the
chain from `--gN-blur` + `--gN-sat` + … would leave a live `backdrop-filter` running under
`prefers-contrast: more`. This is why `material.css` reads it as a single token.

**Shared glass parts**
```
--glass-scrim-a  --glass-border  --glass-outer-ring
--shadow-c-a … --shadow-c-f
--spec-gain  --spec-shade  --spec-far  --sheen-a
--scrim-a  --scrim
--edge-b1..b4  --edge-m1..m4  --edge-dim  --edge-h
```

**Focus**
```
--focus-inner  --focus-outer  --focus-w1  --focus-w2  --focus-ring  --focus-clip-margin
```

**Data colour** (Rule 1: opaque surfaces only)
```
--dv-recall  --dv-precision  --dv-ci-a  --dv-grid  --dv-axis
--heat-carries-3 … --heat-carries-1  --heat-zero  --heat-costs-1 … --heat-costs-3
--sw-carries-3 … --sw-carries-1  --sw-zero  --sw-costs-1 … --sw-costs-3
--ci-band  --ci-whisker  --ci-cap
```

### 3.2 Tier 0 — theme-independent primitives a page may read

**Motion** (always in matched pairs)
```
--spring-snappy  --spring-smooth  --spring-bouncy  --spring-exit
--dur-snappy     --dur-smooth     --dur-bouncy     --dur-exit
```

**Type**
```
--font-text  --font-mono  --type-scale  --t-unit
--t-caption2 --t-caption --t-footnote --t-subhead --t-body --t-headline --t-callout
--t-title3 --t-title2 --t-title1 --t-large --t-display
--lh-caption --lh-footnote --lh-subhead --lh-body --lh-title --lh-large --lh-display
--tr-caption2 --tr-caption --tr-footnote --tr-subhead --tr-body --tr-callout
--tr-title3 --tr-title2 --tr-title1 --tr-large --tr-display
--fw-body --fw-emphasis --fw-headline --fw-title --fw-display
--num-tabular --num-ident --num-prose
```

**Geometry and spacing**
```
--corner  --corner-round  --r-1 --r-2 --r-3 --r-4 --r-5 --r-full
--r-outer  --pad  --r-inner
--sp-05 --sp-1 --sp-2 --sp-3 --sp-4 --sp-5 --sp-6 --sp-8 --sp-10 --sp-12
--hit-min  --hit-comfort  --measure
```

**Refraction, specular geometry, encoding channels**
```
--lens-sm  --lens-md  --lens-lg
--lgt-dx  --lgt-dy  --light-angle  --spec-i0..i4  --rim-w
--pattern-nodata  --pattern-nonsig  --dash-precision  --dash-ci
--rule-effect-0 --rule-effect-1 --rule-effect-2 --rule-effect-3
```

**Runtime flags** (read by JS, not by CSS)
```
--motion-allowed   0 or 1. glass-motion.js motionAllowed() and material.js read this.
--parallax         0 or 1. Nothing reads it yet.
--rim-bot-boost    1 or 1.35. material.css reads it.
```

### 3.3 Registered properties (`@property`) — these interpolate, the rest snap

In `tokens.css`: `--light-x` `--light-y` `--lx` `--ly` `--spec-gain` `--sheen-a`
`--type-scale` `--scrim-a`.
In `motion.css`: `--lg-i` `--lg-stagger-cap` `--lg-stagger-step` `--lg-enter-dy`
`--lg-enter-scale` `--lg-press-scale` `--edge-p`.
In `material.css`: `--lg-clip-margin`.
In `components.css`: `--lg-progress` `--lg-slider-fill` `--lg-spin`.
In `data.css`: `--lg-t` `--lg-v` `--lg-a` `--lg-b` `--lg-lo` `--lg-hi` `--lg-pt`
`--lg-zero` `--lg-lane`.

### 3.4 Tokens set by JavaScript, never by CSS

| token | written by | fallback if absent |
|---|---|---|
| `--light-x`, `--light-y` | `material.js` `flush()`, on `:root`, once per frame | `@property` initial 0.5 / 0.12 |
| `--lx`, `--ly` | `material.js`, on the one `.lg-tracks-light` element under the pointer | 50% / 50% |
| `--edge-p` | `glass-motion.js` `attachScrollEdge()`, on the host | `0` |
| `--chrome-h` | `glass-motion.js` ResizeObserver, on the host | `var(--chrome-h, 3rem)` ✔ |
| `--lg-i` | `glass-motion.js` `stagger()` | `sibling-index()` where supported |
| `--lg-detail-h` | `components.js` `initDisclosures()` | `var(--lg-detail-h, 60rem)` ✔ |

Two tokens are consumed with a fallback and set only by an **author**, never by the system:
`--lg-edge-z` (default 40) and `--lg-tl-lanes` (default 1). A machine cross-check of all 438
definitions against all 416 `var()` uses found **no undefined token without a fallback**.

### 3.5 Product and density hooks

Stamp on `<html>`:

```html
<html data-product="mailroom">          <!-- type-scale 1.15, lh-body 1.6, hit-min 56px,
                                             measure 58ch, bouncy remapped to snappy,
                                             the three 7:1 verdict fills -->
<html data-product="exhibit-a">         <!-- measure 78ch, row-h 2.5rem, --ident-font,
                                             --ident-numeric, --evidence-rule -->
<html data-product="thousand-readers">  <!-- measure 72ch, --heat-cell-pad,
                                             --reliability-*, --disclaimer-* -->
<html data-density="compact">           <!-- row-h 2rem, sp-2/3/4 ×0.75. --hit-min NOT reduced -->
```

Also settable on `<html>`, all honoured by the tokens and by `material.js`'s
MutationObserver: `data-theme` (`light`/`dark`), `data-transparency` (`reduce`/`allow`),
`data-contrast` (`more`/`normal`), `data-motion` (`reduce`/`full`), `data-glass-quality`
(`medium`/`low`), `data-glass-refraction` (`off`). `data-scrolling="1"` is set and cleared
by `material.js` itself — do not set it by hand.

**Defined and shipped but read by no stylesheet** as of this snapshot (re-check with the
script in §11 step 4 — it is thirty seconds and this list will drift):

```
--dv-axis  --ink-inverse  --bg-app-2  --n-150  --num-prose  --parallax  --lens-sm
--ident-font  --ident-numeric  --heat-cell-pad
--reliability-good  --reliability-caution  --reliability-critical
--disclaimer-surface  --disclaimer-ink
```

Two of these matter:

- **`--lens-sm` is a real gap.** No component applies the small bevel bucket, so
  `#lg-refract-sm` ships in `svg/filters.svg` and is referenced by nothing. DESIGN.md §2.2
  assigns it to "controls, chips, segmented controls". Either wire it up or stop generating it.
- **`--reliability-*` and `--disclaimer-*` are unused because the components that would read
  them do not exist.** See the remaining-components table in §10.

The other `data-product` hooks (`--measure`, `--row-h`, `--evidence-rule`, `--verdict-*`,
`--type-scale`, `--lh-body`, `--hit-min`) *are* consumed.

---

## 4. How a product page consumes the system today

### 4.1 Load order — exact, and it matters

```html
<link rel="stylesheet" href="/shared/glass/css/tokens.css">
<!-- base.css goes here. It does not exist yet. -->
<link rel="stylesheet" href="/shared/glass/css/material.css">
<link rel="stylesheet" href="/shared/glass/css/motion.css">
<link rel="stylesheet" href="/shared/glass/css/components.css">
<link rel="stylesheet" href="/shared/glass/css/data.css">
```

`tokens.css` must be first: it declares nothing but custom properties and two `@property`
blocks, and everything downstream substitutes against it. Its own internal order is
load-bearing and is documented in its header — in particular §2.11's plain-`:root` runtime
flags are declared *before* the override sections, because a bare `:root` rule written after
§10 or §12 would win on source order and silently clobber them.

Scripts, deferred by being modules:

```html
<script type="module" src="/shared/glass/js/material.js"></script>
<script type="module">
  import { initMotion } from '/shared/glass/js/glass-motion.js';
  import { initComponents } from '/shared/glass/js/components.js';
  initMotion(document);        // scroll edges + stagger
  initComponents(document);    // segmented, tabs, tooltips, sheets, disclosures,
                               // search, sliders, dropzones
</script>
```

**`material.js` self-starts on import.** It calls `installFilters()` immediately (the filters
must be in the document before the first glass element paints) and then `start()` on
`DOMContentLoaded`. You do not call anything. Its exported API — `installFilters()`,
`probeRefraction()`, `enableTilt()`, `disableTilt()`, `refresh()`, `start()`, `stop()` — is
for the Settings pane. `enableTilt()` must be called from a user gesture (iOS
`requestPermission`).

`glass-motion.js` and `components.js` do **not** self-start; call `initMotion()` and
`initComponents()` yourself, once per document or per route change.

### 4.2 The material classes

```html
<article class="lg-l1">    <!-- cards, list groups, sidebars, inspector panels. r-3.   -->
<nav     class="lg-l2">    <!-- toolbars, tab bars, sticky headers, popovers. r-4.     -->
<div     class="lg-l3">    <!-- sheets, dialogs, the command palette. r-5.             -->
```

Three modifiers you add alongside:

```html
class="lg-l2 lg-tracks-light"   <!-- opt in to the pointer hot spot. One element at a time. -->
class="lg-text-scrim"            <!-- the extra tint pass behind a text run (§1.5).          -->
class="lg-page-scrim"            <!-- the fixed dimmer under an L3 sheet.                    -->
```

Each layer class already brings: `position: relative`, its own `border-radius` and
`corner-shape`, `isolation: isolate`, `contain: paint`, `overflow: clip` +
`overflow-clip-margin`, the tint, the whole backdrop chain, `--elev-shadow`, the specular rim
(`::before`), the broad sheen (`::after`), and a `transform`/`opacity`-only transition. You
supply padding and content.

**Concentricity works automatically.** Each layer restates
`--r-outer` and `--r-inner: max(var(--r-1), calc(var(--r-outer) - var(--pad)))` on itself, so
a child reading `border-radius: var(--r-inner)` gets the right radius for *that* surface.
Set `--pad` on the surface to match its actual padding, or the inner radius is wrong.

### 4.3 Motion classes

```html
class="lg-spring-snappy"   <!-- controls. ζ 0.967, 281ms  -->
class="lg-spring-smooth"   <!-- anything large. ζ 1.013, 535ms -->
class="lg-spring-bouncy"   <!-- affirmative only. 8.0% overshoot, 485ms. Never in Mailroom. -->
class="lg-spring-exit"     <!-- dismissals. Overdamped: cannot overshoot. 362ms -->
class="lg-press"           <!-- scale(0.97) down on snappy, back on bouncy -->
class="lg-anim-colour"     <!-- the ONLY sanctioned widening of the property list -->
<ul class="lg-stagger">    <!-- staggered entrance; lg-stagger-snappy for dense tables -->
```

Each spring class sets `transition-property`, `-duration` and `-timing-function` at once and
republishes the pair as `--lg-ease` / `--lg-dur` so a child, a keyframe or `element.animate()`
can read the same curve. Default `--lg-props` is `transform, opacity`, which means a component
that adopts a spring class **physically cannot** transition `backdrop-filter`, `box-shadow` or
a blur radius by accident.

### 4.4 The scroll edge

```html
<div class="lg-scroll-host">              <!-- position: relative (forced by the JS if static) -->
  <div class="lg-scroller" data-lg-scroll-edge>…scrolling content…</div>
  <!-- .lg-scroll-edge is built here by the JS if absent -->
  <header class="lg-chrome lg-l2">…</header>
</div>
```

`attachScrollEdge(scroller, { host, edge, chrome, travel })` or, for every
`[data-lg-scroll-edge]` under a root, `initScrollEdges(root)`. It builds five children
(`__l1 __l2 __l3 __l4 __dim`), pins a 1px hidden sentinel `--edge-h` tall to the top of the
scrolled content, observes it against the scroller with 41 thresholds, and writes `--edge-p`
on the host — about forty writes across the whole ramp. There is **no scroll listener and no
rAF loop in the motion layer at all.** Under reduced motion it attaches nothing; the CSS pins
`--edge-p: 1`.

### 4.5 Morphing

```js
import { morph, unmorph, withViewTransition } from '/shared/glass/js/glass-morph.js';

await morph(triggerEl, panelEl, () => { trigger.hidden = true; panel.hidden = false; }, {
  name: 'lg-morph',        // view-transition-name shared by both ends
  spring: 'smooth',        // the BOX
  contentSpring: 'snappy', // the CONTENTS — faster, deliberately
  content: panel.querySelector('[data-lg-morph-content]'),
  focus: true,             // moves focus into the panel
  focusTarget: 'h2',       // optional selector
});
```

Three paths, one curve: View Transitions when available and motion is allowed, FLIP via
`element.animate()` otherwise, instant under reduced motion. The FLIP path reads
`--spring-smooth` out of `getComputedStyle(root)` rather than restating a curve, so both
animated paths are identical to the millisecond and both collapse to `linear`/1ms when the
user asks for less.

**The `hidden` gotcha, documented in the source and worth repeating:** `el.hidden = true`
relies on the UA rule `[hidden] { display: none }`, and *any* author `display` on that
element beats it — author rules outrank UA rules regardless of specificity. A stylesheet with
`button { display: inline-flex }` makes `trigger.hidden = true` a no-op, the trigger stays on
screen through the transition, and the morph reads as a crossfade. **Every product using this
must ship `[hidden] { display: none !important }`.** `components-lab.html` does; nothing else
does.

### 4.6 The component kit (`components.css` + `components.js`)

Eighteen families, plain classes on native elements, no Web Components:

`.lg-btn` (`--plain --prominent --destructive --borderless --icon --comfort --compact`) ·
`.lg-btn-group` · `.lg-segmented`/`__opt` · `.lg-toolbar`(`--sticky`, `__title __group
__divider __spacer`) · `.lg-sidebar`(`__section __item __label __count`) ·
`.lg-sheet`(`--center`, `__header __title __subtitle __body __footer`, `.lg-sheet-host`) ·
`.lg-list`(`--flush`) + `.lg-row`(`__lead __icon __avatar __body __title __subtitle __trail`)
+ `.lg-disclosure`/`-summary`/`__chevron` + `.lg-row-detail`/`-wrap` · `.lg-field`(`__label
__control __hint __error __optional`) · `.lg-input`(`--tnum --ident`) · `.lg-textarea` ·
`.lg-select`/`__chevron` · `.lg-toggle`/`__label` · `.lg-slider`/`-thumb`/`-field` ·
`.lg-search`(`--has-value`, `__icon __clear`) · `.lg-tabs`/`-tablist`/`-tab`/`-tabpanel` ·
`.lg-tooltip` · `.lg-toast`(`--good --caution --critical`, `-region`, `__icon __title
__body __detail __close`) · `.lg-progress`/`__fill` · `.lg-spinner`(`--lg`) ·
`.lg-empty`(`__icon __title __detail __actions`) · `.lg-dropzone`(`__icon __title __hint
__files __file __file-name __file-size`) · plus the primitives `.lg-hit`,
`.lg-control-reset`, `.lg-sr-only`, `.lg-alt`, `.lg-figure`.

Exports from `js/components.js`: `initSegmented` `initTabs` `initTooltips` `toast`
`openSheet` `closeSheet` `initSheetTriggers` `initDisclosures` `initSearchFields`
`initSliders` `initDropzones` `setProgress` `initComponents`.

Glass is **composed by the author**, not baked in: `<div class="lg-toolbar lg-l2">`,
`<div class="lg-sheet lg-l3">`. `components.css` owns what goes inside; `material.css` owns
the glass.

### 4.7 The data components (`css/data.css` + `js/data.js`)

Nine families, all of them **opaque by construction** — none of them is `.lg-l1/2/3`, all of
them *sit on* glass. Rendered and inspected in `data-gallery.html`; all nine paint correctly
in both themes.

| § | class root | product | JS API in `js/data.js` |
|---|---|---|---|
| 1 | `.lg-verdict` (`__banner __glyph __word __text __detail __why __reasons __body`) | Mailroom | `createVerdict(spec)` · `setVerdict(node, verdict, {word, detail})` · `VERDICTS` |
| 2 | `.lg-deadline` (`__top __kicker __badge __date __meter __pip __calc`) | Mailroom | `createDeadline(spec)` · `refreshDeadline(node, {now})` · `urgencyFor()` · `URGENCY_BANDS` · `DEADLINE_STRINGS` |
| 3 | `.lg-prov` / `.lg-prov-panel` (`__icon __label`; `__inner __span __meta`) | Mailroom + Exhibit A | `createProvenance()` · `createProvenancePanel()` · `toggleProvenance()` · `initProvenance()` |
| 4 | `.lg-ci` (`--inline --block`, `__axis __band __whisk __cap __cap--hi/--lo __pt __zero`) | shared | `createCI(spec)` · `updateCI(node, spec)` · `ciGeometry({lo,hi,point,min,max,zero})` |
| 5 | `.lg-stat` (`--sm --lg --display`, `__value __unit __label __note __tone __ciline __row`) | all three | `createStatTile(spec)` · `updateStatTile(node, patch)` |
| 6 | `.lg-prc` (`__chart __svg __plot __grid __line __band __edge __dot __endlabel __handle __knob __readout __ticks __xtitle __ytitle __yaxis __stub __labels`) | Exhibit A | `class PRCurve` · `interpolateAt(points, t)` · `thresholdState(score, threshold, {margin})` |
| 7 | `.lg-tl` / `.lg-tl__cluster` | Exhibit A | `class Timeline` · `TIMELINE_STRINGS` |
| 8 | `.lg-ev` | Exhibit A + Mailroom | `createEvidence(spec)` |
| 9 | **`.lg-ab`** (`__doc __s __t __layout`, `[data-bucket] [data-mag] [data-sig]`) — the **ablation heatmap** | Thousand Readers | `class Ablation` · `benjaminiHochberg(pvalues, q)` · `bucketFor(effect, scale)` · `ABLATION_STRINGS` |

Plus the shared primitives `.lg-data`, `.lg-table`, `.lg-figure` (`__title __sub __cap`).

`data.js` **self-starts on import** (like `material.js`, unlike `glass-motion.js` and
`components.js`): on `DOMContentLoaded` it calls `initData()`, which wires provenance
disclosures and every `[data-lg-deadline]`, and installs a **one-hour `setInterval`** that
re-runs `refreshDeadline` on every deadline card — because a card left open across midnight
silently becomes wrong. That timer is process-lifetime; there is no teardown. If a product
ever tears down and rebuilds its document, `initData._timer` will leak.

The three-channel encoding (Rule 3) is carried structurally: `.lg-ab__s` takes
`data-bucket` (colour, seven steps), `data-mag` (bottom-rule thickness, `--rule-effect-0..3`)
and `data-sig` (`--pattern-nonsig` hatching when BH correction is not survived). Colour lives
on the cell, the text lives in an inner `.lg-ab__t` that sets its own `--ink-1`, so the heat
never touches the glyph colour.

**Rule 1 in practice:** `.lg-ab__doc` sets its own opaque ground. The document under the
heatmap is opaque *always* — a heat cell over a translucent surface would read as a different
effect size over a dark paragraph than over a light one, which is a correctness bug, not a
style preference.

---

## 5. The accessibility contract: verified vs assumed

### 5.1 Measured in the browser, not derived

The numbers in DESIGN.md §1.3 are a *derivation*: tint composited over a filtered backdrop, in
gamma-encoded sRGB. I reproduced that derivation exactly in Python — it is correct arithmetic.
Then I measured what Chromium actually paints, by scanning every pixel of a text-free pane
(corners excluded, since the antialiased squircle edge is not a text surface) and computing
WCAG against the theme's `--ink-1`:

| surface | DESIGN.md §1.3 derived | **measured worst** | measured best | `--ink-2-glass` at worst |
|---|---:|---:|---:|---:|
| L2 light over `#000000` | 7.42 | **8.02** | 10.11 | 6.17 |
| L3 light over `#000000` | 9.70 | **10.33** | 13.36 | 7.95 |
| L2 dark over `#FFFFFF` | 7.61 | **7.28** | 7.63 | 5.03 |
| L3 dark over `#FFFFFF` | 11.05 | **9.22** | 10.92 | 6.37 |
| L1 light over `--bg-app` | 13.92 | **15.30** | — | 5.79 (`--ink-2`) |
| L1 dark over `--bg-app` | 14.22 | **13.57** | — | 6.28 (`--ink-2`) |

**Light mode measures better than the derivation. Dark mode measures worse.** Two causes,
both isolated by re-measuring with the offending layer disabled:

1. **The broad sheen is not in the derivation.** `plus-lighter` adds light to the surface. In
   light mode the ink is dark, so a lighter surface *raises* contrast. In dark mode the ink is
   light, so it *lowers* it. Measured: L2 dark over white with `::after { display: none }`
   gives `#4C4E54` = **7.63:1**, which is DESIGN.md's derived 7.61 to within rounding. With the
   sheen on it is **7.28:1**. The sheen costs 0.35 points on L2 dark.
2. **The refraction lens drags unfiltered backdrop into the pane near the rims.** Measured on
   L3 dark over white: lens on = **9.22:1**, lens off = **10.27:1**. That is the "transparent
   fringe" failure DESIGN.md §2.1 warns about, and it happens because the shipped map is wrong
   (§6). Fixing §6 recovers about a point on L3 dark.

**Everything still clears its stated floor.** But Mailroom's 7:1 body floor on L2 dark has
**0.28 points of headroom, not 0.61**, and that headroom is spent by two effects the
derivation does not model. Before Mailroom ships a dark-mode toolbar with body text on it,
re-measure with `js/glass-verify.js` (§10 item 3) rather than trusting the table.

### 5.2 Verified by looking at pixels

- **The focus ring.** Confirmed visually and by computed style on all three glass layers, on
  an L1 with `contain: paint`, and on the accent / caution / critical fills, in light and
  dark. Rendered `box-shadow` on a real component in `components-lab.html`:
  `oklch(1 0 265) 0 0 0 2px, oklch(0.18 0.045 262) 0 0 0 4.5px`, `outline-style: none`.
  Unclipped in every case, including on a child button flush to the pane's edge.
- **`overflow-clip-margin` accepts a plain length and silently rejects a `calc()`** in this
  Chromium. `material.css` §0 works around it with a registered `<length>` alias
  (`--lg-clip-margin`), because a registered custom property computes to a *resolved* length.
  `_ocm.html` was the lab page that established this; it has been deleted (§11.3).
  **This is the trap most likely to be "fixed" back into a bug.** If someone simplifies
  `overflow-clip-margin: var(--lg-clip-margin)` to `overflow-clip-margin: var(--focus-clip-margin)`,
  every focus ring on a child at a surface's edge is clipped, with no console warning.
- **`contain: paint` does not clip the focus ring** and does not break the viewport-space
  sheen. Both were measured (the measurements are quoted in `material.css` §1.2) rather than
  argued about, and the answer was "DESIGN.md 9.3 stands as written".
- **The `plus-lighter` sheen sits at `z-index: -1`.** That is load-bearing for contrast, not
  for looks: inside a stacking context the paint order is background → negative-z children →
  in-flow content, so the sheen lands *on* the tint and *under* the text. Painted over the
  text instead, white is added to the glyphs as well as the surface and every ratio above
  falls.

### 5.3 Assumed, never verified

Be honest about this list — it is most of DESIGN.md §8.

| clause | status |
|---|---|
| `forced-colors: active` (Windows High Contrast) | **Never rendered.** The token mapping exists in tokens.css §12 and material.css §12. No Windows machine was involved. |
| Print stylesheets | **Never rendered.** `material.css` §12 has an `@media print` block; no product print stylesheet exists. Mailroom's "cards get printed and taped to refrigerators" requirement is entirely unbuilt. |
| Screen-reader behaviour | **Never tested with a screen reader.** Roles and `aria-live` are written off the APG patterns in `components.js`; nobody listened to them. |
| Colour-blind / greyscale simulation of the verdict triple, the P/R curve, the heatmap | **Never done.** DESIGN.md §11.7 requires it. |
| 200% zoom and a 24px root font | **Never tested.** DESIGN.md §11.8. |
| `--type-scale: 1.35` | **Never rendered.** |
| The 18-state theme matrix of DESIGN.md §11.1 | **Never rendered as a matrix.** Individual states were spot-checked (§2). The un-stamped system-default state — the one the doc calls "where theme bugs actually live" — was rendered and is correct. |
| Touch targets ≥ 44px in `data-density="compact"` | The `.lg-hit` pseudo-element mechanism exists in `components.css` §0. Never measured against a real dense table. |
| `prefers-reduced-motion` end-to-end | The tokens and the JS guards are right (verified by reading; `motionAllowed()` reads `--motion-allowed` from the cascade so the OS setting and the in-app switch cannot disagree). Not rendered under an actual OS-level reduce. |

---

## 6. The refraction lens is wrong, and here is the measurement

This is the most important finding in this document. **Read it before you touch anything
else in the material layer.**

### 6.1 The symptom

`_lens.html` (deleted; restore it — §11.3) puts a card with only `backdrop-filter: var(--lens-md)`
over a fine grid. What DESIGN.md §2.5's acceptance test demands is: *squares bow inward within
the outer ~7px, geometrically straight through the middle 80%.* What renders is: **the whole
backdrop translated by a constant offset, with almost no bend at the rim.**

Measured. A 400×300 bed striped every 80px, an inset 320×220 pane carrying only `#lg-refract-md`:

```
stripe centre outside the pane :  0.5   80.5  160.5  240.5  320.5
stripe centre inside the pane  :  0.5   87.5  167.5  247.5  327.5
                                        ^^^^   ^^^^   ^^^^   ^^^^
                                        every line displaced by exactly +7px
```

A uniform +7px shift of a blurred backdrop is invisible. That is why panel C ("full L1 chain,
what ships") and panel D ("`data-glass-refraction=off`, the fallback") in `_lens.html` look
identical: **the refraction currently contributes essentially nothing except a constant offset
and a contrast penalty.**

### 6.2 The cause

The displacement map is built by painting two channel ramps over a grey base with
`mix-blend-mode: multiply`. Multiply is `a·b/255`, so:

```
base 128  ×  x-ramp 128  =  64      (first multiply halves the neutral)
        64  ×  y-ramp 128  =  32      (second multiply halves it again)
```

The map's neutral is **32, not 128**, and the gradient range is compressed from `[0,255]` to
`[1,64]`. Sampled straight out of the shipped `svg/filters.svg` by rendering the `data:` URI
to a canvas:

| sample | shipped map | should be |
|---|---|---|
| centre (flat, no displacement) | `(32, 32, 32)` | `(128, 128, 128)` |
| left rim (max +x) | `(64, 32, 32)` | `(255, 128, 128)` |
| right rim (max −x) | `(1, 32, 32)` | `(0, 128, 128)` |
| top rim (max +y) | `(32, 64, 32)` | `(128, 255, 128)` |
| bottom rim (max −y) | `(32, 0, 32)` | `(128, 0, 128)` |

`feDisplacementMap` displaces by `scale · (v − 0.5)`. With `v = 32/255 = 0.1255` everywhere in
the flat middle, `(v − 0.5) = −0.3745` — a large constant displacement across the entire
element. That is the +7px. The intended edge bend is what is left of the range, about a
quarter of its amplitude.

This is also why the panes drag unfiltered backdrop in at the rims and lose contrast (§5.1):
the constant outward component samples off the end of the filter region.

### 6.3 The fix, tested

Make each ramp carry exactly one channel and composite with `screen` instead of `multiply`.
`screen(a, 0) = a`, so three channel-isolated layers compose to the exact per-channel result.

**`scripts/gen_filters.py`, `map_datauri()` — lines 46–47 and 54–56:**

```python
# before
gx = "".join(f"<stop offset='{fmt_off(o)}' stop-color='rgb({b},128,128)'/>" for o, b in st)
gy = "".join(f"<stop offset='{fmt_off(o)}' stop-color='rgb(128,{b},128)'/>" for o, b in st)
    "<rect width='100' height='100' fill='rgb(128,128,128)'/>"
    "<rect width='100' height='100' fill='url(#x)' style='mix-blend-mode:multiply'/>"
    "<rect width='100' height='100' fill='url(#y)' style='mix-blend-mode:multiply'/>"

# after
gx = "".join(f"<stop offset='{fmt_off(o)}' stop-color='rgb({b},0,0)'/>" for o, b in st)
gy = "".join(f"<stop offset='{fmt_off(o)}' stop-color='rgb(0,{b},0)'/>" for o, b in st)
    "<rect width='100' height='100' fill='rgb(0,0,128)'/>"
    "<rect width='100' height='100' fill='url(#x)' style='mix-blend-mode:screen'/>"
    "<rect width='100' height='100' fill='url(#y)' style='mix-blend-mode:screen'/>"
```

**`js/material.js`, `lensMapURI()` — lines 94–95 and 100–102: the same change.** These two
must stay byte-identical; `material.js`'s own header says so, and nothing enforces it (§10
item 5).

Then `python3 scripts/gen_filters.py svg/filters.svg`.

**Verified after the change**, same probe and same measurement:

```
map pixels : centre (128,128,128)   left (254,128,128)   right (1,128,128)
                                    top  (128,254,128)   bottom (128,1,128)

stripe centres, 80px pitch, outside : 0.5  80.5  160.5  240.5  320.5
stripe centres, 80px pitch, inside  : 0.5  80.5  160.5  240.5  320.5
                                      ^ the middle is now undisplaced, exactly as designed
```

With a 20px-pitch grid the rim band shows a real ±7.5–8px bend on a 320px pane while the
middle stays put — the acceptance test of DESIGN.md §2.5 passes for the first time.

### 6.4 What to do about it

1. Apply the fix to both files, regenerate `svg/filters.svg`, and diff the three filters.
2. Restore `_lens.html` (§11.3) and run the checkerboard acceptance test by eye. Bow in the
   outer band, straight through the middle 80%.
3. Re-measure §5.1's dark-mode composites. Expect L3 dark over white to move from 9.22 back
   toward 10.3 and L2 dark toward 7.5.
4. Re-read `svg/filters.svg`'s "SIGN CONVENTION" comment block. It was written from a
   measurement taken *with the broken map* ("a constant map of rgb(255,128,128) … moves the
   backdrop +9px in x", "the pane magnifies"). The conclusion that the mirrored sign "tears
   the top and bottom edges into visible stubs" may or may not survive a correct map —
   re-measure before trusting it.
5. Only then consider `js/glass-lens.js` (Tier 2). Building the SDF lens on top of a broken
   Tier 1 would hide the bug behind a better one.

---

## 7. Browser-support reality and the fallback chain

### 7.1 What is actually portable

| feature | Chromium 141 (target) | Safari | Firefox |
|---|---|---|---|
| `backdrop-filter: blur()` | yes | yes (`-webkit-` prefix shipped) | yes |
| `backdrop-filter: url(#…)` | **yes** | **no** | **no** |
| `corner-shape: squircle` | **yes** | **no** | **no** |
| `mask-composite: exclude` | yes | `-webkit-mask-composite: xor` | yes |
| `mix-blend-mode: plus-lighter` | yes | yes | yes |
| `oklch(from … l c h / α)` | yes | yes | yes |
| `atan2()` in CSS | yes | yes | yes |
| `sibling-index()` | yes | no | no |
| View Transitions | yes | yes | no (as of writing) |

Everything above was probed live on Chromium 141 and is `true`; the Safari/Firefox column is
**stated from knowledge, not measured** — no other engine was available on this machine. Treat
it as the reason the fallbacks exist, not as a test result.

### 7.2 The three rungs, and what each looks like

**Rung 1 — full glass.** `blur → saturate → contrast → brightness → url(#lg-refract-*)`.
Chromium only. What §2 shows.

**Rung 2 — no refraction.** Reached four ways: `@supports not (backdrop-filter: url("#lg-refract-md"))`,
`<html data-glass-refraction="off">`, `[data-glass-quality="medium"]`, and
`[data-scrolling="1"]` (set by `material.js` for the duration of a scroll and 120ms after).
`tokens.css` empties `--lens-*`; `material.css` §9 supplies the other half:

- the rim band widens from `--rim-w` (1.5px) to `--lg-rim-band` (3px) at half the peak alpha
  (0.36 instead of 0.72), so the same light is spread over twice the band rather than becoming
  the hard white ring DESIGN.md calls the failure mode;
- `--lg-edge-depth` adds a soft inset ring in the same blue-black as the bottom shade, all the
  way round, over the same 3px band;
- `--rim-bot-boost` goes to 1.35.

**This is not what DESIGN.md §2.5 specifies, deliberately.** The doc asks for "a second,
tighter blur pass on a 3px inset ring". That was built and measured and it is wrong in this
engine: **Chromium clips `backdrop-filter` by `border-radius` but not by `mask` or
`clip-path`.** The mask cuts the ring's *paint* to 3px and the filter still runs across the
whole box — and because the rim sits above the content, the thing it blurs is the surface's
own text. Measured glyph edge energy (mean absolute horizontal gradient) on an L2 headline:
7.60 with refraction and no rim pass, **2.59** with the masked rim pass — 34% of sharp. A
fallback that blurs the copy is not a fallback. Do not re-implement it.

Rendered: `?glass-refraction=off` is very hard to tell from rung 1, which is the stated goal.

**Rung 3 — opaque.** Reached five ways: `prefers-reduced-transparency: reduce`, the manual
`[data-transparency="reduce"]` switch, `prefers-contrast: more`, `[data-glass-quality="low"]`,
and `@supports not (backdrop-filter: blur(1px))`. `tokens.css` collapses `--gN-backdrop` to
`none`, swaps `--gN-tint` for `--gN-opaque`, zeroes `--sheen-a` and `--spec-gain`, makes
`--spec-shade`/`--spec-far` transparent, gives `--glass-border` a real 1px line, restores
`--ink-2-glass` to `--ink-2`, raises the modal scrim (0.28→0.42 light, 0.44→0.62 dark) and
simplifies the shadows to two layers. `material.css` §10 retires rung 2's inset depth ring and
stops the rim consuming a mask and a conic gradient it cannot show. `motion.css` §11 removes
the scroll-edge stack outright rather than leaving it at `blur(0px)` — a `blur(0px)` layer
still costs a backdrop root.

Rendered and measured: opaque surfaces at 15.92 / 15.38 / 15.92 (light L1/L2/L3) and
15.95 / 14.59 / 12.95 (dark). It reads as a deliberate, older, perfectly good way to carry
depth. **The one defect in this rung is the `--bg-opaque` collision described in §2.**

**`corner-shape` fallback** is separate and orthogonal: `@supports not (corner-shape: squircle)`
sets `--rim-w: 1px` and `--corner: round`. **The numeric radius is deliberately unchanged.**
Every padding and concentricity calculation derives from the radius; nudging it under
`@supports` would silently shift layout between browsers. Only the rim width changes, because a
circular corner concentrates the specular arc into a shorter sweep and 1.5px reads heavy there.

**`atan2()` fallback**: `@supports not (rotate: atan2(1, 1))` pins `--light-angle: 315deg` — a
fixed top-left key light, which is a perfectly good older look.

### 7.3 The probe, and its honest limit

`@supports` can report `true` from parsing alone without the filter ever being applied. So
`material.js` ships `probeRefraction()`, which combines the `CSS.supports()` answer with
"is `#lg-refract-md` actually in *this* document" and sets `data-glass-refraction="off"` if
either half fails. It never turns refraction *on* — an explicit off from Settings or dev
outranks anything measured.

Its limit is stated in the source and is real: a genuine pixel-level probe would have to read
back the composited backdrop, and no API lets a page do that. So the acceptance test stays a
human, visual step. **Which is exactly how the §6 bug survived.** If you build one automated
check in this area, make it the one in §10 item 4: render the map to a canvas and assert the
centre pixel is `(128, 128, 128)`.

---

## 8. Performance budget

### 8.1 What DESIGN.md §9.3 says

- ≤ **6** elements with a live `backdrop-filter` composited per frame. The scroll-edge stack
  counts as 4 of them and is allowed **once per scroll container**.
- Total backdrop-filtered area ≤ **1.5 × viewport**.
- Refraction (`url(#…)`) on ≤ **3** elements, of which ≤ 2 may be Tier-2 generated lenses.
- **Never animate or transition**: `backdrop-filter`, `filter`, `box-shadow`,
  `background-image`, `mask-image`, `border-radius`, or any blur radius anywhere. Animate
  `transform`, `opacity`, and `@property`-registered custom properties. A blur-radius
  animation re-runs the filter every frame at a new kernel size and is the single fastest way
  to drop this system to 20fps.
- Every glass element: `isolation: isolate; contain: paint`. `will-change: transform` only for
  the duration of an animation, dropped on completion.
- Pass bar: p95 frame time ≤ 20ms with no frame over 50ms, scrolling a 2,000-row list under a
  translucent toolbar with a sheet open.

The "never animate" list is enforced structurally, not by review: the spring helper classes
default `transition-property` to `transform, opacity`.

### 8.2 What was measured on this machine

Headless Chromium 141, ANGLE/SwiftShader, **no GPU**. Scripted scroll, 85 frames, 800-row
`_perf.html` (an L2 toolbar + an L1 list + an L3 sheet + a page scrim):

| mode | live `backdrop-filter` elements | median | p95 | max |
|---|---:|---:|---:|---:|
| full stack | 3 | 33.4ms | **83.4ms** | 133.3ms |
| `?glass-refraction=off` | 3 | 33.3ms | **33.4ms** | 50.0ms |
| `?glass-quality=low` | 0 | 16.7ms | 16.7ms | 16.8ms |
| `?transparency=reduce` | 0 | 16.7ms | 16.7ms | 16.8ms |

Read it as an ordering, not a verdict — 16.7ms is the vsync floor, so the opaque rows are
simply "as fast as the machine goes", and a software rasteriser exaggerates filter cost. The
ordering is unambiguous and matches the design's own budget:

**Refraction is the single most expensive thing in the system.** Turning it off removes the
entire p95 spike (83.4 → 33.4ms) at no change to the median. This is why the scroll governor
exists and why it drops the lens during a scroll rather than reducing anything else. It is
also, given §6, currently a cost paid for almost no visible effect.

An earlier measurement recorded in `motion.css` §9 on the same class of machine: a scripted
scroll of the motion lab's panel under an L2 toolbar ran at a median 233ms/frame with the
full scroll-edge stack, 133ms with the edge removed, 150ms with all backdrop-filters
disabled. Same caveat, same conclusion: **the four scroll-edge layers are the most expensive
thing the motion layer adds**, which is why they are removed outright (not set to `blur(0px)`)
in every opaque mode.

### 8.3 Budget compliance today

`components-lab.html` has **18 live `backdrop-filter` elements** — three times the budget. It
is a bench, so that is defensible, but nothing counts them and nothing fails. `_perf.html`
ships `window.__glassLayers()`, which is the counter; wire it into the harness.

Practical rules for a product page, restated so they are hard to get wrong:

- One `.lg-l2` toolbar. One `.lg-l3` sheet at a time. One scroll-edge stack per scroll
  container. That is 1 + 1 + 4 = 6. **You have no budget left for a full-bleed `.lg-l1`
  background.** An `.lg-l1` that covers the viewport is the item to drop first — it sits over
  `--bg-app` only, so its entire visible effect is a tint you could paint opaquely.
- Never put a glass surface inside another glass surface unless the inner one is small.
  `_lab.html`'s "nested L1" demo is a demo, not a pattern.
- `will-change: transform` is set by `.lg-stagger > *` and dropped by
  `.lg-entered`, which `glass-motion.js` adds on `animationend` **and `animationcancel`** — a
  row removed mid-entrance never fires `animationend` and would otherwise hold a compositing
  hint for its whole life. Do not remove the `animationcancel` listener.
- Exhibit A's 2,000-message list **must be virtualised**. Past `--lg-stagger-cap` (12) every
  remaining row shares one delay, so a non-virtualised 2,000-row `.lg-stagger` starts two
  thousand simultaneous transform+opacity animations. `stagger(container, { from })` takes a
  starting index exactly so a virtualised window can continue the ramp instead of restarting it.

---

## 9. Traps

### 9.1 Things that look wrong and are deliberate — do not "fix" them

| looks wrong | why it is right |
|---|---|
| `--lens-sm: ;` (an empty value) | An empty custom property substitutes to *nothing*, which is legal inside a `filter` list. `none` is **not** a legal list item and would invalidate the whole chain. This is how refraction is switched off. tokens.css says so in its header; say it again in review. |
| Sections 5 and 6 of `tokens.css` are two identical 62-line mapping lists | `prefers-color-scheme` (guarded against an explicit light choice) and `[data-theme="dark"]` need the same mapping, and there is no build step to generate one from the other. They are kept adjacent and banner-marked. **Edit both or neither.** Nothing checks them. |
| `motion.css` §1 restates the four springs `tokens.css` already declares | Deliberate duplication: this is the file that owns motion and a reader should see the parameters next to the curve. The values are byte-identical, both files are machine-checked by `node js/spring.js --check`, and every override in tokens.css is (0,2,0) against this block's (0,1,0) so the cascade is unaffected. |
| Reduced motion sets durations to **1ms, not 0** and not `transition: none` | `transitionend` / `animationend` still fire, so no JS state machine stalls waiting for an event that never comes. |
| `material.css` §0 registers `--lg-clip-margin` as a `<length>` alias for `--focus-clip-margin` | `overflow-clip-margin` silently computes a `calc()` to `0px` in this Chromium. A registered `<length>` computes to a resolved length, which the property accepts. Remove the alias and every focus ring at a surface's edge is clipped, with no warning. |
| The sheen `::after` is at `z-index: -1` | Paint order inside a stacking context puts it on the tint and under the text. Move it above the text and `plus-lighter` adds white to the glyphs too; every contrast number in §5.1 falls. |
| The rim `::before` drops to `z-index: 0` under `:has(:focus-visible)` | The rim is a bright hairline at the exact perimeter and a focus ring sits just outside it; the rim yields so a focused child's ring is not painted over. |
| `.lg-scroll-edge` uses `contain: layout size style`, **not** `paint` | Paint containment creates a *backdrop root*, which would cut the child `backdrop-filter`s off from the page and render the whole effect as nothing. `overflow: clip` does the clipping without grouping. |
| Opacity is on each scroll-edge layer, never on the container | Same reason: an ancestor with `opacity < 1` becomes a backdrop root. |
| The scroll edge's dim is **one** layer, not four | Four `--edge-dim` passes at α 0.55 composite to 0.86 — a curtain, not an edge. |
| `data-scrolling` is *not* in material.css §9's `--rim-bot-boost` list | It comes and goes on a 120ms timer; a bottom shade that changed weight every time the user flicked a list would be a flicker, not a depth cue. |
| View-transition `old`/`new` share one spring and one duration | `mix-blend-mode: plus-lighter` is only correct for a cross-fade when the two opacities sum to 1. Giving the outgoing snapshot its own `exit` curve looks right on paper and makes the pair brighten through the middle of the transition. |
| `::view-transition-old/new(lg-morph)` force `block-size: 100%; inline-size: 100%; object-fit: cover` | The UA default preserves each snapshot's own aspect ratio, so a 190×44 button and a 480×390 panel render at two different heights inside one group and a solid ghost of the old control hangs above the new panel. `cover` rather than `fill` because a 9× vertical stretch is grotesque even for 120ms. |
| `border-control` is `--n-400` in **both** themes | `n-500` on `n-800` measures 2.65:1 and fails the 3:1 non-text floor. This was caught in verification; it is not "one step in from the ink". |
| `--verdict-*` tokens exist only under `[data-product="mailroom"]` | They are Mailroom's 7:1 variants. Reading them anywhere else yields nothing. |
| `data.css` components are never `.lg-l1/2/3` | Rule 1. Data-encoding colour on a translucent surface changes value with the backdrop, which is a correctness bug, not a style preference. |

### 9.2 Things that look fine and are fragile

1. **The lens map (§6).** Renders, looks plausible, does almost nothing, costs the entire p95
   budget and about a point of dark-mode contrast. Nothing catches it.
2. **`svg/filters.svg` and `js/material.js` hold two hand-maintained copies of the same
   generator.** `material.js`'s `lensMapURI()` and `gen_filters.py`'s `map_datauri()` must
   produce byte-identical output. Nothing checks it. Fix one and forget the other and half
   your surfaces get a different lens depending on whether the product pasted the SVG or let
   the JS inject it.
3. **`installFilters()` no-ops if `svg.lg-filters` already exists** — by design, so a product
   can paste the SVG and get zero-JS refraction. But if a product pastes a *stale* copy of
   `filters.svg`, `material.js` will silently defer to it forever.
4. **The `@media (prefers-*)` blocks and the `[data-*]` blocks in `tokens.css` are duplicated
   by hand** (sections 8, 9, 10 each appear twice). Same fragility as sections 5/6.
5. **`--bg-opaque` == `--g1-opaque` == `--g3-opaque` == `#FFFFFF` in reduced-transparency
   light mode** (§2). An opaque content block on a card is invisible.
6. **The specular light is written to `:root` as an inline style.** `tokens.css` §11 *pins*
   `--light-x`/`--light-y` for `[data-glass-quality="medium"|"low"]`, and an inline style beats
   a stylesheet rule. `material.js`'s `lightIsVisible()` therefore refuses to attach in those
   tiers, and `detach()` **removes** the inline properties rather than writing a default over
   them. Both halves are required. Break either and the quality governor's decision is quietly
   undone.
7. **`background-attachment: fixed` is the whole trick behind the sheen** — one viewport-space
   light field gives every pane the right slice of it with zero per-element work. Inside an
   ancestor with a `transform`, `filter`, or `will-change` of either, it resolves against that
   ancestor and the field becomes panel-local. This is a known, accepted degradation; it is
   why `motion.css` sets `--sheen-a: 0` for the duration of a view transition
   (`:root[data-lg-vt]` and `:root:active-view-transition`). If you add a `transform` to a
   layout wrapper, you will silently break the sheen across the whole page.
8. **`el.hidden = true` and author `display`** — §4.5. Every product needs
   `[hidden] { display: none !important }`.
9. **`node js/spring.test.js` is not in CI.** The claim "the springs in the CSS are the
   springs the solver produces" is currently enforced by memory.
10. **`components.css` restates the focus rule** because `base.css` does not exist. When you
    write `base.css`, do not delete the restatement — `components.css` names custom-role parts
    (tabs, disclosure summaries, the drop zone) that base.css's selector list will not.

### 9.3 The lab pages were deleted mid-session

Ten diagnostic pages existed at commit `6a9ea12` and were removed in a cleanup pass while this
document was being written. They are the evidence behind several of the measurements above and
are worth having back:

```bash
cd /home/user/ai-text-classification-rnn
for f in _clip _contrast _contrast2 _focus _lab _lens _ocm _paint _perf _sheen; do
  git show 6a9ea12:products/shared/glass/$f.html > products/shared/glass/$f.html
done
```

| page | what it establishes |
|---|---|
| `_lab.html` | The three layers over a saturated bed, with `?theme= ?bed= ?transparency= ?contrast= ?motion= ?glass-quality= ?glass-refraction= ?product= ?density= ?lx= ?ly= ?focus=` all wired to `<html>` attributes. **The most useful page in the set.** |
| `_lens.html` | The refraction acceptance test: lens alone, blur alone, full chain, fallback, sm and lg buckets. This is the page that shows §6. |
| `_contrast.html` / `_contrast2.html` | L1/L2/L3 over black and white side by side, with `window.__boxes()` returning every text node's rect for pixel measurement. |
| `_focus.html` | The focus ring on all three layers, on `contain: paint`, and on the three fills, forced visible for a screenshot. |
| `_perf.html` | The scripted-scroll bench. `?rows=N&scrim=0`, and `window.__glassLayers()`. |
| `_clip.html` | What clips `backdrop-filter`: mask-xor vs clip-path vs nothing. The evidence for §7.2's rung-2 decision. |
| `_paint.html` | `contain: paint` vs the focus ring, four variants. |
| `_sheen.html` | `contain: paint` vs the viewport-space light field, four panes across a wide viewport. |
| `_ocm.html` | Nine ways of writing `overflow-clip-margin`, with `window.__r` reporting the computed value of each. The evidence for `material.css` §0. |

They link `/css/tokens.css` **absolutely**, so they need the `glass/` directory served at the
server root (`python3 -m http.server 8791` from inside `products/shared/glass`).
`components-lab.html` and `motion-lab.html` use relative paths and work either way.

---

## 10. The work, in the order it should be done

**1. Fix the lens map. (§6)** Half an hour. Two files, five lines, one regeneration, one
visual acceptance test. Everything else in the material layer is measured against a lens that
is not doing its job, so do this before you re-measure anything.

**2. Write `css/base.css`.** The one missing foundation file. It owns:
`html { font-size: 100% }` (never overridden, never `62.5%`); the box-sizing reset;
`body` type from `--font-text`/`--t-body`/`--lh-body`/`--ink-1`/`--bg-app`;
`[hidden] { display: none !important }` (§4.5);
the canonical `:where(a, button, input, select, textarea, summary, [tabindex]):focus-visible`
rule from DESIGN.md §8.5 using `--focus-ring` and `var(--elev-shadow, 0 0 #0000)`;
`.lg-sr-only`; `::selection` from `--accent-soft`; and the `@media print` base (glass → white,
shadows gone, ink → `--n-1000`, semantics keep colour *and* label). Roughly 150 lines. Every
lab page currently hand-rolls the first three of those, which is how you can tell it is missing.

**3. Write `js/glass-verify.js`.** The highest-value missing file. DESIGN.md §11.2 specifies
it: walk every text node, composite its ancestors' declared glass recipes over both extremes
of each layer's declared band, compute the WCAG ratio, print a table, and fail the page if any
node is under its floor — 7:1 under `[data-product="mailroom"]`, 4.5:1 elsewhere. It must also
flag any use of `--ink-2` on an L2/L3 surface. **Add one thing the spec does not have:** since
§5.1 showed the derivation misses the sheen and the lens, make it *also* sample the real
rendered pixel under each text node (via `html2canvas`-free means — the harness can screenshot
and read back with Playwright) and report derived vs measured side by side. The working
version of that measurement is reproduced in §5.1 and took about forty lines of Python plus a
pixel scan.

**4. Add a map-correctness assertion.** The cheapest guard against §6 recurring: render the
`data:` URI from `lensMapURI()` to an `OffscreenCanvas` and assert the centre pixel is
`(128, 128, 128)` and the four rim midpoints are `(≥250,128,128)`, `(≤5,128,128)`,
`(128,≥250,128)`, `(128,≤5,128)`. Put it in `js/spring.test.js`'s neighbour — a new
`js/material.test.js` under `node --test`.

**5. Add a drift check for the two map generators.** `scripts/gen_filters.py` and
`material.js`'s `lensMapURI()` must agree. A ten-line Node test that imports `material.js`'s
`filtersMarkup()` (it is not exported — export it) and diffs it against `svg/filters.svg`
closes trap 9.2.2.

**6. Put the JS tests in CI.** `.github/workflows/tests.yml` currently runs only the three
pytest suites. Add a `glass` matrix entry that runs `node js/spring.test.js`,
`node js/spring.js --check`, and the two new tests above. No dependencies — Node 22 is on the
box and none of these import anything.

**7. Write `js/glass-quality.js`.** ~25 lines. Sample 20 frames after first paint with
`requestAnimationFrame`; if the median exceeds 20ms set `<html data-glass-quality="low">`;
expose an override the Settings pane can call. Everything downstream already honours the
attribute — `tokens.css` §11, `material.css` §9/§10, `motion.css` §8/§11, and `material.js`'s
`lightIsVisible()` and `refresh()`.

**8. Build `gallery.html` — the real one.** Not a showcase, a test harness. DESIGN.md §11
lists eight checks; `components-lab.html`, `data-gallery.html` and `motion-lab.html` between
them cover about three. **Start from `data-gallery.html`** — its seven-`<select>` control bar
already stamps every mode on `<html>`; what it needs is to cover the component and material
layers too, and to turn the manual selects into an automated matrix. The missing checks, in
value order:
- the **18-state matrix** (3 theme states × 3 accessibility states, every component). This is
  mechanical: one iframe grid driven by the `?theme=&transparency=&contrast=` query
  parameters `_lab.html` already implements, or by scripting `data-gallery.html`'s selects.
- the **refraction acceptance test** (§6.4 step 2) with a 12px checkerboard.
- **focus traversal** through every control on every material in every state, screenshotted.
- the **scripted scroll**, reporting p95 and the live backdrop-layer count from
  `window.__glassLayers()`, failing over 20ms p95 or over 6 layers.
- **greyscale and colour-blind simulation** of the verdict triple, the P/R curve and the
  heatmap. A CSS `filter: grayscale(1)` on a wrapper gets you the greyscale half for free;
  the dichromacy half needs a colour-matrix, which is another `feColorMatrix` in
  `svg/filters.svg`.
- **zoom to 200% + root 24px + `--type-scale: 1.35`**, which is three Playwright contexts.

**9. Apply `--lens-sm`.** Nothing uses the small bevel bucket. DESIGN.md §2.2 assigns it to
controls, chips and segmented controls. Either wire it into `components.css` for those, or
delete the bucket from `gen_filters.py` and `material.js` and stop shipping a filter nothing
references. Do this *after* §6 — the sm bucket has the largest bevel (22%) and will show the
bug most.

**10. Fix the reduced-transparency `--bg-opaque` collision.** (§2) Either give every
data-surface an unconditional `border: 1px solid var(--hairline)`, or add
`--bg-opaque: var(--n-025)` to the light-mode reduced-transparency and increased-contrast
blocks in `tokens.css` §8/§9. The second is one line in four places and is probably right.

**11. Reconcile `DESIGN.md` Appendix A and B with reality.** (§1.3, §1.4) Rename
`materials.css` → `material.css` in five files' load-order comments; replace `glass-filters.js`
/ `glass-light.js` with `material.js` in Appendix A; replace `scripts/glass.py` with
`glass2.py` in §1.3; replace `.lg-glass` with `.lg-l1/.lg-l2/.lg-l3` in §3.2 and §3.3; replace
§2.3's `<symbol>` markup with the `data:` URI form; and annotate Appendix B with which script
reproduces what. Do this *last*, after §6, so the corrected optics go in at the same time.

**12. Everything in §5.3 that says "never".** Forced colours. Print. A screen reader. 200%
zoom. Those are not optional in a system whose §8 opens with "This section is normative."

### Remaining components, with their markup contract

Everything listed in §4.6 and §4.7 exists in some form. What is **specified in DESIGN.md and
has no implementation anywhere**:

| component | where specified | markup contract | tokens |
|---|---|---|---|
| **Command palette** | §1 ("sheets, dialogs, the command palette"), §7.2 (`--r-5`) | `<div class="lg-palette lg-l3" role="dialog" aria-modal="true">` containing a `.lg-search`, a `.lg-list` of `.lg-row`s with a roving `aria-activedescendant`, and a footer of key hints. Opens via `morph()` from its trigger. | `--r-5`, `--g3-*`, `--lens-lg`, `--spring-smooth` for the box, `--spring-snappy` for the contents |
| **Floating action bar** | §1 (L2, "floating action bars") | `<div class="lg-fab lg-l2">` — a fixed-position L2 group of `.lg-btn`s. Note `.lg-ab` is **taken**: it is the ablation heatmap (§4.7). | `--r-4`, `--g2-*`, `--hit-comfort` |
| **Tab bar** (as distinct from `.lg-tabs`) | §1 (L2, "tab bars") | `.lg-tabbar.lg-l2` pinned to the bottom on narrow viewports, with `.lg-tab` items. | `--g2-*`, `--hit-min` |
| **Reliability gauge** | §10.3 | Exists today only as a `.lg-stat` tile with a CI ("Panel reliability (Spearman-Brown) 0.82"). DESIGN.md asks for an **instrument-health gauge**: a horizontal bar with banded good/caution/critical zones, the value in `--t-title1` `.tnum`, sitting **above** the results — and when it lands in the critical band the results below get `--pattern-nonsig` applied wholesale. That banding and that consequence are unbuilt. | `--reliability-good/-caution/-critical` (defined, **never read by any stylesheet**), `--t-title1`, `--num-tabular`, `--pattern-nonsig` |
| **Disclaimer block** | §10.3 | **Nothing anywhere contains the string "simulated panel".** `<aside class="lg-disclaimer">` — `--t-subhead`, `--ink-1` (**not** `--ink-2`; it is not fine print), on `--unknown-surface`, above the fold, at the top of both the HTML and terminal reports: "This measures a simulated panel, not people." | `--disclaimer-surface`, `--disclaimer-ink` (both defined, **never read**) |
| **Coverage-gap marker** | §10.2 | **Built** — `.lg-tl` renders the 127-day hole as a hatched `--unknown-*` block labelled "127 days · no data in any source". Listed here only so you do not rebuild it. | `--unknown-fill`, `--unknown-border`, `--pattern-nodata` |
| **Exhibit export stylesheet** | §10.2 | A print artefact that goes to a court. Same type ramp, same semantics, **no glass and no accent** — the accent is the app's voice and the app has no voice inside an exhibit. | `--t-*`, `--lh-*`, the four semantics, `--n-1000` |

---

## 11. A verification protocol you can actually run today

Until `gallery.html` and `glass-verify.js` exist, this is the checklist. Every command was run.

```bash
cd /home/user/ai-text-classification-rnn/products/shared/glass

# 1. the springs are the springs the solver produces
node js/spring.test.js && node js/spring.js --check

# 2. the filters regenerate byte-identically
python3 scripts/gen_filters.py /tmp/f.svg && diff /tmp/f.svg svg/filters.svg && echo IDENTICAL

# 3. every derivation still runs
for s in spring color2 glass2 lens; do python3 scripts/$s.py > /tmp/$s.txt || echo "FAIL $s"; done

# 4. no undefined custom property (see §3.4 — expect exactly four, all with fallbacks)
python3 - <<'EOF'
import re, pathlib
D=set(); U=set()
for f in ["css/tokens.css","css/material.css","css/motion.css","css/components.css","css/data.css"]:
    t=pathlib.Path(f).read_text()
    D |= set(re.findall(r'(--[A-Za-z0-9_-]+)\s*:', t))
    D |= set(re.findall(r'@property\s+(--[A-Za-z0-9_-]+)', t))
    U |= set(re.findall(r'var\(\s*(--[A-Za-z0-9_-]+)', t))
print(sorted(U - D))
EOF

# 5. no ease-in-out anywhere in the motion layer (spring.test.js also asserts this)
grep -n "ease-in-out\|ease-out\|cubic-bezier" css/*.css || echo "clean"

# 6. render it and look at it
python3 -m http.server 8791 --bind 127.0.0.1
```

Three benches exist and all three render. Open each and look at it:

| page | loads | covers |
|---|---|---|
| `components-lab.html` | tokens + material + motion + components | the 18 control families |
| `data-gallery.html` | tokens + material + data + `data.js` | the 9 data components, with 7 selects for theme / transparency / contrast / motion / product / density / type-scale |
| `motion-lab.html` | tokens + motion only, with its own inline filter stand-in | the four springs plotted, the scroll edge, the stagger, the morph |

Then, in a browser or Playwright, against `http://127.0.0.1:8791/_lab.html`:

| query string | what you are checking |
|---|---|
| *(none)* | The un-stamped system default. DESIGN.md calls this "where theme bugs actually live". |
| `?theme=dark` / `?theme=light` | Explicit choice wins in both directions. |
| `?bed=extremes` | Half black, half white behind the same pane. The worst case both alphas were solved for. |
| `?bed=paper` | L1 over its actual declared band. |
| `?transparency=reduce` | Rung 3. Verify, do not spot-check — for some users it is the only mode they see. |
| `?contrast=more` | Rung 3 plus the collapsed ink tiers and the wider focus ring. |
| `?glass-refraction=off` | Rung 2. Should be hard to tell from the default. |
| `?glass-quality=low` / `=medium` | The governor's two steps. `low` must be identical to `transparency=reduce`. |
| `?product=mailroom` | 1.15 type scale, 1.6 line height, 56px targets, bouncy remapped to snappy. |
| `?density=compact` | Rows at 2rem, hit targets still 44px. |
| `?focus=1` | The focus ring on a glass toolbar button. |
| `?lx=0.05&ly=0.05` … `?lx=0.95&ly=0.9` | Drag the light around the four corners; the rim's bright lobe must follow and the dark flank must stay opposite it. |

And on `_lens.html`: panel A must show a bend confined to the outer band and a geometrically
straight middle. **Today it does not** — see §6. That is the single check that would have
caught the biggest bug in the system, and it is a check a human has to make with their eyes.

---

## 12. If you only read one page

- The system **works and looks right**. `tokens.css`, `material.css` and `motion.css` are
  finished, careful, and worth building on. The springs are machine-checked. The focus ring
  genuinely survives every material. The three fallback rungs are real, designed states.
- **The refraction lens is broken** and has been the whole time: the displacement map's neutral
  is 32 instead of 128 because of a `mix-blend-mode: multiply`. It costs the entire p95 frame
  budget and about a point of dark-mode contrast, and delivers a constant 7px offset instead of
  an edge bend. The fix is five lines and is verified in §6.3. **Do this first.**
- **`base.css`, `gallery.html`, `glass-verify.js`, `glass-quality.js` and `glass-lens.js` do not
  exist.** `components.css`, `components.js`, `data.css`, `data.js`, `components-lab.html` and
  `data-gallery.html` all do, and all were written the same day as this document — they are
  the newest and least-verified part of the system, and they were untracked when this was
  written. Check `git status` before you trust this paragraph.
- **DESIGN.md Appendix A is a map of a directory that was never built.** The code is right; the
  file list is wrong. §1.3 has the translation table. `.lg-glass` does not exist; `.lg-ab` is
  the ablation heatmap, not an action bar.
- **Most of the accessibility contract is asserted, not verified.** Contrast on glass is
  measured (§5.1) and dark mode has thinner margins than the doc claims. Forced colours, print,
  screen readers, colour-blind simulation and 200% zoom have never been rendered even once.
- The whole system is **5,907 lines of CSS and 4,229 of JS** (of which 380 are tests) plus 486
  lines of Python solvers and 1,392 lines of bench HTML, with **no build step and no
  dependencies**. Every command in this document runs offline on a laptop with Python 3.11 and
  Node 22 and nothing else.
