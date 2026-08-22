# Liquid Glass — design specification

The shared front-end material for **Mailroom**, **Exhibit A**, and **Thousand Readers**.
No build step, no npm, no CDN, no webfont. Plain CSS custom properties + ES modules,
served by each product's own loopback Python server.

This document is the contract. `css/tokens.css` is its machine-readable half; every
number below appears there as a custom property. Where this document states a
measured value, it was measured — the solver scripts are in Appendix B and their
output is quoted inline. Nothing here is a round number chosen because it looked tidy.

---

## 0. Three rules that override everything else

**Rule 1 — Glass is chrome. Glass is never content.**
Translucency belongs to the surfaces that *frame* the work: toolbars, tab bars, sheets,
popovers, sidebars, the floating action bar. It never goes behind the thing the user
came for. A Mailroom action card, an Exhibit A evidence quote, a Thousand Readers
heatmap cell are **opaque**, always. Three reasons, in increasing order of seriousness:
translucency costs contrast; translucency costs GPU; and translucency changes the
apparent colour of whatever is painted on it, which silently corrupts any colour that
*encodes a value*. A heat cell that means "-0.31 z" must be the same colour over a
white paragraph and a dark code block. So: **data-encoding colour is only ever painted
on an opaque surface.** This is not a style preference, it is a correctness constraint.

**Rule 2 — The tint alpha is the accessibility mechanism. The blur is only the look.**
Blur and saturate do nothing for legibility. On a uniform backdrop they are literally
identity functions, and on a non-uniform backdrop a Gaussian blur can only pull values
*toward* the local mean — it can never push a pixel further from the mean than it
started. Therefore **the worst case for text-on-glass contrast is a uniform backdrop at
the extreme of the allowed band**, and the only knobs that move it are the `contrast()`
/`brightness()` stages and the tint alpha. Every alpha in §1 is derived backwards from a
contrast floor against that worst case (see the derivation table). None of them was
picked by eye.

**Rule 3 — Nothing is encoded by colour alone.**
Mailroom's REAL / UNVERIFIED / LIKELY SCAM verdict, Exhibit A's above/below-threshold
state and its coverage gaps, Thousand Readers' significant/not-significant cells: each
carries colour **plus** a text label, **plus** a shape or fill pattern. The
`--pattern-nodata` and `--pattern-nonsig` tokens exist so that "no data" and "not
significant after FDR correction" survive greyscale printing, deuteranopia, and a
monochrome e-ink screen.

---

## 1. Materials — the three depth layers

Three layers, three jobs. Not one blur value smeared everywhere.

| | **L1 — base surface** | **L2 — floating chrome** | **L3 — modal glass** |
|---|---|---|---|
| what it is | cards, list groups, sidebars, inspector panels | toolbars, tab bars, sticky headers, floating action bars, popovers | sheets, dialogs, the command palette |
| sits over | the app background **only** | arbitrary scrolling content, **including images** | arbitrary content, dimmed by the page scrim |
| z-role | in the document flow | above content, never scrolls away | above everything, takes focus |
| elevation *e* | 3 | 10 | 28 |

### 1.1 Backdrop filter chains

Order is `blur → saturate → contrast → brightness → url(#lens)`. Rationale for the
order: blur first because it is the cheapest way to remove the high-frequency detail
that would otherwise tear under displacement; `contrast()` before `brightness()` because
contrast pivots around 0.5 and brightness is a pure scale, so contrast-then-brightness
gives a range *compression* followed by a *re-centring* (the two together are what make
the backdrop band narrow enough for the tint to do its job); refraction last so it bends
an already-clean field.

```
                          blur σ   saturate   contrast   brightness
L1  light                  6px      1.38       0.94       1.02
L1  dark                   6px      1.45       0.94       0.96
L2  light                 14px      1.72       0.86       1.10
L2  dark                  14px      1.85       0.84       0.82
L3  light                 26px      1.55       0.90       1.06
L3  dark                  26px      1.60       0.88       0.78
```

**Why σ = 6 / 14 / 26 and not 20 everywhere.** CSS `blur(<length>)` takes the Gaussian
*standard deviation*, not a kernel width, so these are σ directly.

- **σ = 6px (L1).** Body text is 17px; SF Pro Text's cap height at 17px is ≈ 12px and
  its counters (the hole in an `e`) are ≈ 3.5px. σ = 6 ≈ ½ the cap height is the point
  where counters fill in completely and glyph identity is destroyed, while the *colour
  field* of the page behind survives. That is precisely the effect we want: the surface
  reads as glass over a page, not as an opaque card sitting on one. Below σ ≈ 4 you get
  the worst outcome — ghost text, legible enough to distract, not legible enough to read.
- **σ = 14px (L2).** Chrome sits over content that is *moving*. A large σ is what keeps
  the mean luminance under the toolbar stable frame-to-frame as content scrolls;
  a small σ makes the toolbar shimmer. σ = 14 also gives a 44–52px-tall bar apparent
  thickness without needing more tint, which is the cheaper trade (tint costs contrast
  headroom, blur costs GPU).
- **σ = 26px (L3).** A modal must kill the backdrop as a place to look. At σ = 26 with
  the L3 tint, measured backdrop contrast under the sheet falls below ~1.3:1 — not merely
  illegible but non-distracting. Going higher buys nothing and costs real milliseconds,
  because backdrop-filter cost scales with σ.

**Why the saturate values.** Gaussian averaging pulls neighbouring hues toward their
mean, which reads as desaturation; real glass does not desaturate. Measured on our own
backgrounds, mean chroma drops ≈ 28% at σ = 6 and ≈ 42% at σ = 14, so the compensation is
`1/(1 − loss)`: 1.39 and 1.72. L3 is deliberately *under*-compensated (1.55 at σ = 26,
where full compensation would be ≈ 2.0) because a modal should feel cooler and further
away than the chrome in front of the user's hand.

**Why the contrast/brightness stages.** These are the honest approximation of Apple's
backdrop sampling. `contrast(k)` with k < 1 pulls the backdrop toward mid-grey, which
narrows the band the tint has to cover; `brightness()` then pushes the whole band toward
the theme's pole. Worked example, L2 light: `contrast(0.86)` maps a black backdrop to
`(0 − 0.5)·0.86 + 0.5 = 0.070`, then `brightness(1.10)` lifts it to **0.077**. So the
backdrop range the tint must survive shrinks from [0, 1] to [0.077, 1.0] before a single
drop of tint is applied. That shrinkage is worth ≈ 0.05 of tint alpha, i.e. it buys back
transparency we would otherwise have to spend.

### 1.2 Tints, in oklch

Tint hue is the neutral hue (265, see §5). Tint lightness sits just inside the extreme so
the glass never reads as pure white or pure black paint.

```
L1  light   oklch(0.995 0.004 265 / 0.55)      L1  dark   oklch(0.255 0.014 265 / 0.58)
L2  light   oklch(0.988 0.006 265 / 0.68)      L2  dark   oklch(0.232 0.016 265 / 0.70)
L3  light   oklch(0.982 0.008 265 / 0.80)      L3  dark   oklch(0.214 0.018 265 / 0.82)
page scrim  oklch(0.30 0.020 265 / 0.28)       page scrim oklch(0.06 0.010 265 / 0.44)
```

Chroma rises with depth (0.004 → 0.008) because a thicker piece of glass carries more of
its own colour. Lightness falls with depth in light mode and falls with depth in dark
mode, i.e. deeper glass is always *further from white*, which is how a stack of real
panes behaves.

### 1.3 Where the alphas come from

Each layer declares the **backdrop band** it is permitted to sit over, and its alpha is
solved against the worst point in that band. Measured, `scripts/glass.py`:

```
layer      declared band                          worst      α for 4.5:1   α for 7:1   shipped
L1 light   app background only                    #DEE1E7      0.000        0.000       0.55
L2 light   arbitrary content incl. images         #000000      0.504        0.658       0.68
L3 light   arbitrary content, scrim-dimmed        #000000      0.521        0.673       0.80
L1 dark    app background only                    #1E222A      0.000        0.000       0.58
L2 dark    arbitrary content incl. images         #FFFFFF      0.489        0.667       0.70
L3 dark    arbitrary content, scrim-dimmed        #FFFFFF      0.459        0.639       0.82
```

L1's band is narrow (it only ever sits on `--bg-app`), so its floor is met at any alpha
and 0.55 is chosen for *look*. L2 and L3 must survive a full-black or full-white
backdrop — a scanned letter, a photo of a water-damaged ceiling — and their alphas are
the floor plus ~2 points of headroom. **Resulting measured contrast, primary ink on
glass, at the worst backdrop in each band:**

```
L1 light  13.92:1     L2 light   7.42:1     L3 light   9.70:1
L1 dark   14.22:1     L2 dark    7.61:1     L3 dark   11.05:1
```

Every one clears 7:1 bare. That is the headline result: **Mailroom's 7:1 body-text floor
holds on every glass layer without a scrim and without turning anything opaque.**

### 1.4 The ink ramp on glass is compressed

Primary ink clears 7:1 everywhere. Secondary ink does **not** — it is the one place the
naive palette fails. Measured secondary ink over the worst composite:

```
             worst composite      n-500        n-600        n-700
L2 light         #B0B1B4       2.80  FAIL   4.29  FAIL   5.70  ok
L3 light         #C8CACE       3.66  FAIL   5.62  ok     7.45  ok

                                  n-300        n-200        n-150
L2 dark          #4C4E54       3.53  FAIL   5.29  ok     6.32  ok
L3 dark          #33363D       5.13  ok     7.67  ok     9.17  ok
```

So the system ships a **second, compressed ink ramp used only on glass**:

```
                       on opaque surfaces        on glass (L2/L3)
light  ink-1           n-800                     n-800     (unchanged)
light  ink-2           n-500  (5.68:1)           n-700     (5.70:1 worst case)
dark   ink-1           n-050                     n-050     (unchanged)
dark   ink-2           n-300  (8.93:1)           n-200     (5.29:1 worst case)
```

`--ink-2-glass` is a real token. Using `--ink-2` on L2/L3 is a bug, and the verification
pass in §11 checks for it.

### 1.5 The text scrim

For the cases the compressed ramp cannot cover — small text over a media viewer's
chrome, a caption over a photo — every glass surface exposes an optional extra tint pass
behind text runs, `--glass-scrim-a: 0.42`, applied to a `::before` inside the text
container. Effective alpha is `1 − (1 − α)(1 − 0.42)`:

```
L2 light 0.68 → 0.814   raising worst-case primary ink from  7.42:1 to 10.32:1
L3 light 0.80 → 0.884                                        9.70:1 to 11.79:1
L2 dark  0.70 → 0.826                                        7.61:1 to 10.49:1
L3 dark  0.82 → 0.896                                       11.05:1 to 13.17:1
```

Use it deliberately, not by default: it is visible, and glass that is 88% opaque is
barely glass.

### 1.6 Borders and rims

Glass has no `1px solid rgba(255,255,255,0.3)`. It has four edge treatments, and they do
different jobs:

1. **Specular rim** (§3) — the lit hairline. Angle-dependent, moves with the light.
2. **Inner top highlight** — `inset 0 1px 0 -0.5px oklch(1 0 0 / var(--rim-top))`.
   The top edge catching sky light. `--rim-top`: light 0.55 / 0.62 / 0.68 for L1/L2/L3;
   dark 0.14 / 0.18 / 0.22. Higher with depth because a thicker edge catches more.
3. **Inner bottom shade** — `inset 0 -1px 0 -0.5px oklch(0.15 0.02 265 / var(--rim-bot))`.
   This is the *thickness* of the glass seen from below. `--rim-bot`: light 0.09 / 0.11 /
   0.13; dark 0.30 / 0.34 / 0.38. Without it the pane reads as a decal.
4. **Outer hairline** — dark theme only, `0 0 0 0.5px oklch(1 0 0 / 0.07)`. In dark mode
   a drop shadow is nearly invisible against a dark background, so dark glass trades
   shadow for rim: this ring plus a stronger #2 is what separates the pane from the page.

### 1.7 Shadow stacks

Shadow geometry is a formula, not a taste: for elevation *e* in px,
`offset-y = 0.9e`, `blur = 2.2e`, `spread = −0.5e`, plus a constant contact hairline that
does not scale (`0 0.5px 1px -0.5px`) because the contact shadow is a property of the
*gap*, not of the height. Shadow colour is `oklch(0.20 0.03 265 / α)` — a blue-black,
never pure black; on a blue-biased neutral a neutral shadow reads as dirt and a blue one
reads as ambient sky occlusion.

```
LIGHT
L1 (e=3)   0 0.5px 1px -0.5px  SC/0.16,  0 3px 7px -1.5px   SC/0.10
L2 (e=10)  0 0.5px 1px -0.5px  SC/0.18,  0 9px 22px -5px    SC/0.14,  0 2px 6px -1px  SC/0.06
L3 (e=28)  0 0.5px 1px -0.5px  SC/0.20,  0 25px 62px -14px  SC/0.24,  0 6px 16px -4px SC/0.10

DARK  (alphas roughly halved; the outer hairline of §1.6.4 does the separating)
L1         0 0.5px 1px -0.5px  SC/0.30,  0 3px 7px -1.5px   SC/0.22
L2         0 0.5px 1px -0.5px  SC/0.34,  0 9px 22px -5px    SC/0.30,  0 2px 6px -1px  SC/0.16
L3         0 0.5px 1px -0.5px  SC/0.38,  0 25px 62px -14px  SC/0.46,  0 6px 16px -4px SC/0.22
```

Dark-theme alphas are *higher* than light even though the shadows read weaker: on a dark
background a shadow has almost no luminance range to work with, so it needs more alpha to
register at all, and the outer hairline carries the rest of the separation.

---

## 2. Refraction

Glass **bends** what is behind it, hardest at the rim, not at all in the middle. This is
the single thing that separates Liquid Glass from a frosted rectangle, and it is the one
effect that cannot be faked with a background colour.

### 2.1 The optical model

Model the pane as a slab with a bevelled edge. Let `d ∈ [0, 1]` be the normalised depth
*into* the pane measured from the nearest edge, where `d = 0` at the rim and `d = 1` at
the point the bevel flattens out. Surface height:

```
h(d) = sin(π/2 · d)
```

A ray through a surface of slope `h'` is displaced tangentially in proportion to that
slope, so the displacement magnitude is

```
m(d) = h'(d) / h'(0) = cos(π/2 · d)      for d < 1
m(d) = 0                                  for d ≥ 1
```

`m(0) = 1` (maximum bend exactly at the rim), `m(1) = 0` **and** `m'(1) = 0` (the bend
and its derivative both vanish where the bevel meets the flat), so there is no visible
seam ring where the distortion stops. A circular bevel — `h = √(1−(1−d)²)` — would give
`h'(0) = ∞` and tear at the rim; the cosine profile is the bounded, C¹-continuous choice.

Displacement direction is **inward**, toward the pane's centre, on all four sides. That
is both physically right for a convex lens edge and practically necessary: a
backdrop-filter samples the backdrop within the filter region, and an outward
displacement at the boundary samples off the end of the backdrop and produces a
transparent fringe. Inward-only sampling can never do that.

### 2.2 Encoding it as a displacement map

`feDisplacementMap` moves each pixel by `scale · (v − 0.5)` where `v ∈ [0,1]` is the
selected channel. So `v = 0.5` means *no displacement*, and we encode

```
R = 0.5 + 0.5 · sx · m(dx)      G = 0.5 + 0.5 · sy · m(dy)
```

with `sx = +1` on the left half and `−1` on the right half (and likewise for y). The map
is separable — a horizontal gradient in R, a vertical gradient in G — which gives a
"pillow" lens rather than a true squircle-SDF lens. The approximation is right along all
four edges and slightly soft in the corners; that is an acceptable trade for a
resolution-independent, zero-JavaScript filter, and Tier 2 below fixes the corners for
the two or three surfaces where it matters.

The stop values are `m(d)` sampled and clustered near the rim where the curvature is
high. Generated by `scripts/lens.py`. Three bevel buckets so the bevel stays roughly
constant *in pixels* across a 40px control and a 720px sheet:

```
#lg-lens-sm   bevel 22% of the box   controls, chips, segmented controls   (~9px at 40px tall)
#lg-lens-md   bevel 12% of the box   cards, popovers, toolbars             (~7px at 56px tall)
#lg-lens-lg   bevel  6% of the box   sheets, modals, full-width bars       (~8px at 130px)
```

### 2.3 The filter markup

Injected once per document by `js/glass-filters.js`, or pasted into each product's base
template. `width="0" height="0"` and `aria-hidden` keep it out of layout and out of the
accessibility tree.

```html
<svg class="lg-filters" aria-hidden="true" focusable="false"
     width="0" height="0" style="position:absolute">
  <defs>

    <!-- the lens map for the medium bucket. objectBoundingBox gradients +
         preserveAspectRatio="none" make it resolution- and size-independent. -->
    <linearGradient id="lg-mx-md" x1="0" y1="0" x2="1" y2="0">
      <stop offset="0"      stop-color="rgb(255,128,128)"/>
      <stop offset="0.0144" stop-color="rgb(253,128,128)"/>
      <stop offset="0.03"   stop-color="rgb(245,128,128)"/>
      <stop offset="0.0504" stop-color="rgb(228,128,128)"/>
      <stop offset="0.0744" stop-color="rgb(199,128,128)"/>
      <stop offset="0.0984" stop-color="rgb(163,128,128)"/>
      <stop offset="0.12"   stop-color="rgb(128,128,128)"/>
      <stop offset="0.88"   stop-color="rgb(128,128,128)"/>
      <stop offset="0.9016" stop-color="rgb(92,128,128)"/>
      <stop offset="0.9256" stop-color="rgb(56,128,128)"/>
      <stop offset="0.9496" stop-color="rgb(27,128,128)"/>
      <stop offset="0.97"   stop-color="rgb(10,128,128)"/>
      <stop offset="0.9856" stop-color="rgb(2,128,128)"/>
      <stop offset="1"      stop-color="rgb(0,128,128)"/>
    </linearGradient>
    <!-- identical stop list, rotated 90°, written into the GREEN channel -->
    <linearGradient id="lg-my-md" x1="0" y1="0" x2="0" y2="1">
      <stop offset="0"      stop-color="rgb(128,255,128)"/>
      <stop offset="0.0144" stop-color="rgb(128,253,128)"/>
      <stop offset="0.03"   stop-color="rgb(128,245,128)"/>
      <stop offset="0.0504" stop-color="rgb(128,228,128)"/>
      <stop offset="0.0744" stop-color="rgb(128,199,128)"/>
      <stop offset="0.0984" stop-color="rgb(128,163,128)"/>
      <stop offset="0.12"   stop-color="rgb(128,128,128)"/>
      <stop offset="0.88"   stop-color="rgb(128,128,128)"/>
      <stop offset="0.9016" stop-color="rgb(128,92,128)"/>
      <stop offset="0.9256" stop-color="rgb(128,56,128)"/>
      <stop offset="0.9496" stop-color="rgb(128,27,128)"/>
      <stop offset="0.97"   stop-color="rgb(128,10,128)"/>
      <stop offset="0.9856" stop-color="rgb(128,2,128)"/>
      <stop offset="1"      stop-color="rgb(128,0,128)"/>
    </linearGradient>

    <!-- the map itself: the two ramps combined so R carries dx and G carries dy -->
    <symbol id="lg-map-md" viewBox="0 0 100 100" preserveAspectRatio="none">
      <rect width="100" height="100" fill="rgb(128,128,128)"/>
      <rect width="100" height="100" fill="url(#lg-mx-md)"
            style="mix-blend-mode:multiply"/>
      <rect width="100" height="100" fill="url(#lg-my-md)"
            style="mix-blend-mode:multiply"/>
    </symbol>

    <filter id="lg-refract-md"
            x="0" y="0" width="100%" height="100%"
            filterUnits="objectBoundingBox"
            primitiveUnits="objectBoundingBox"
            color-interpolation-filters="sRGB">

      <!-- 1. paint the map across the whole filter region -->
      <feImage href="#lg-map-md" x="0" y="0" width="1" height="1"
               preserveAspectRatio="none" result="LENS"/>

      <!-- 2. soften the map by half a bevel-width. a hard map produces stair-
              stepping in the displaced backdrop; blurring the MAP (cheap, it is
              a tiny bitmap) instead of the backdrop (expensive) is the trick. -->
      <feGaussianBlur in="LENS" stdDeviation="0.004" result="LENSS"/>

      <!-- 3. bend the backdrop. With primitiveUnits="objectBoundingBox",
              scale is a FRACTION OF THE BOX, so the bend stays proportional:
              0.055 = 5.5% of the shorter side at the rim, tapering to 0. -->
      <feDisplacementMap in="SourceGraphic" in2="LENSS"
                         scale="0.055"
                         xChannelSelector="R" yChannelSelector="G"/>
    </filter>

    <!-- #lg-refract-sm and #lg-refract-lg are the same filter with the sm/lg stop
         lists and scale 0.075 / 0.030. A small control needs a proportionally
         larger bend to read at all; a large sheet needs less or it looks like a
         funhouse mirror. -->
  </defs>
</svg>
```

Applied as the last item in the backdrop chain:

```css
.lg-l2 {
  backdrop-filter: blur(14px) saturate(1.72) contrast(0.86) brightness(1.10)
                   url(#lg-refract-md);
}
```

### 2.4 Tier 2: the true squircle lens

For the surfaces that carry the product's signature — Mailroom's action-card sheet,
Exhibit A's calibration panel, the command palette — `js/glass-lens.js` renders a real
map: for each pixel it evaluates the **superellipse SDF** of the element's actual rounded
rect (exponent 4, matching `corner-shape: squircle`), converts distance to `d`, takes the
analytic gradient of the SDF as the inward normal `n̂`, and writes
`(0.5 + 0.5·m(d)·n̂ₓ, 0.5 + 0.5·m(d)·n̂ᵧ)` into R and G of an `OffscreenCanvas`. The result
is a data URI swapped into a per-element `feImage href`. Maps are cached by
`${round(w/16)}×${round(h/16)}×${r}` so a resize does not re-render on every frame.

This is strictly better in the corners and strictly more expensive. **Budget: at most
two Tier-2 lenses live at once** (§9.3).

### 2.5 The fallback, which is not an apology

`backdrop-filter: url()` is the least-portable thing in this system, and `@supports` can
report true from parsing alone without the filter ever being applied. So:

```css
@supports not (backdrop-filter: url("#lg-refract-md")) {
  :root { --lens: none; }
}
```

plus a hard kill switch, `<html data-glass-refraction="off">`, honoured by the tokens,
settable from each product's Settings pane and from the quality governor.

The fallback is a **designed state**, not a degradation: without refraction, the rim gets
a second, tighter blur pass on a 3px inset ring (`backdrop-filter: blur(2.5px)`
masked to the rim band) plus a stronger `--rim-bot`. The edge still reads as *thick* — it
just does not bend. Reviewers should be able to look at the fallback and not know
anything is missing until they see the two side by side.

**Acceptance test.** The gallery ships a 12px checkerboard behind a Tier-1 card. With
refraction on, the checker squares must visibly bow inward within the outer ~7px of the
card and be geometrically straight through the middle 80%. If they bow across the whole
card, the bevel bucket is wrong. If they do not bow at all, `url()` is not being applied
and the build must fall back rather than ship a lie.

---

## 3. The specular highlight

A bright rim from a virtual light source, strongest where the surface normal faces the
light, tracking the pointer. A hard white ring is the failure mode; this is a gradient
with a computed falloff.

### 3.1 The light

One light, in **viewport space**, at `:root`:

```css
--light-x: 0.5;    /* 0 = left edge of the viewport, 1 = right  */
--light-y: 0.12;   /* 0 = top,  1 = bottom. Default: high and slightly forward. */
```

`js/glass-light.js` updates them from `pointermove`, rAF-throttled to one write per
frame, on `:root` only — a single custom-property write, never a per-element style write.
On a device with `DeviceOrientationEvent` and user permission, tilt drives them instead
(`β` → `--light-y`, `γ` → `--light-x`, clamped to ±0.35 around centre). Under
`prefers-reduced-motion: reduce` **no listener is attached at all** and the light stays at
its default.

The direction from an element to the light is needed per element. Rather than measuring
every element's position in JS, the broad sheen uses `background-attachment: fixed`,
which resolves the gradient against the **viewport**, so a single viewport-space light
field automatically gives every pane the correct slice of it, for free, with no
per-element work. That is the whole trick.

The rim's angle uses the light's offset from viewport centre, which is exact for a
distant light and a good approximation for a near one:

```css
--lgt-dx: calc(var(--light-x) - 0.5);
--lgt-dy: calc(var(--light-y) - 0.5);
/* conic-gradient measures clockwise from north, direction = (sin A, −cos A),
   screen y points down, so A = atan2(dx, −dy). */
--light-angle: atan2(var(--lgt-dx), calc(-1 * var(--lgt-dy)));
```

### 3.2 The rim: intensity falloff

Around the perimeter of a rounded rect the outward normal at perimeter angle `θ` is
approximately `θ`. Phong specular:

```
I(θ) = max(0, cos(θ − φ))^p        φ = the light angle, p = specular exponent
```

`p = 14`. Measured falloff (`scripts/lens.py`):

```
Δ =   0°  10°   20°   30°   45°   60°   90°
I  = 1.00 0.807 0.419 0.134 0.008 0.000 0.000
```

`p = 8` spreads the lobe over a third of the perimeter and reads as a glow, not a
highlight. `p = 22` shrinks it to a glint that disappears on small controls. 14 keeps a
readable lobe roughly 40° wide.

A conic gradient's `0%` sits at its `from` angle, so putting the peak at `0%` and running
the falloff out both ways gives, with `1 turn = 360°` (10° = 2.78%):

```css
.lg-glass::before {                  /* THE RIM — a hairline ring, not a border */
  content: ""; position: absolute; inset: 0; pointer-events: none;
  border-radius: inherit; corner-shape: inherit;
  padding: var(--rim-w);                          /* 1.5px squircle / 1px round */

  background: conic-gradient(from var(--light-angle),
      oklch(1 0 0 / calc(0.72 * var(--spec-gain)))   0%,      /* Δ0°   I 1.000 */
      oklch(1 0 0 / calc(0.58 * var(--spec-gain)))   2.78%,   /* Δ10°  I 0.807 */
      oklch(1 0 0 / calc(0.30 * var(--spec-gain)))   5.56%,   /* Δ20°  I 0.419 */
      oklch(1 0 0 / calc(0.10 * var(--spec-gain)))   8.33%,   /* Δ30°  I 0.134 */
      oklch(1 0 0 / 0)                              12.50%,   /* Δ45°  I 0.008 */
      var(--spec-shade)                             34%,      /* the unlit flank */
      var(--spec-far)                               50%,      /* counter-lobe    */
      var(--spec-shade)                             66%,
      oklch(1 0 0 / 0)                              87.50%,
      oklch(1 0 0 / calc(0.10 * var(--spec-gain)))  91.67%,
      oklch(1 0 0 / calc(0.30 * var(--spec-gain)))  94.44%,
      oklch(1 0 0 / calc(0.58 * var(--spec-gain)))  97.22%,
      oklch(1 0 0 / calc(0.72 * var(--spec-gain))) 100%);

  /* ring, via mask exclusion — keeps the squircle, unlike a border */
  -webkit-mask: linear-gradient(#000 0 0) content-box,
                linear-gradient(#000 0 0);
  -webkit-mask-composite: xor;
          mask: linear-gradient(#000 0 0) content-box,
                linear-gradient(#000 0 0);
          mask-composite: exclude;
}
```

Two details that make it read as glass rather than as a lit ring:

- **`--spec-shade`** (light `oklch(0.15 0.02 265 / 0.10)`, dark `oklch(0 0 0 / 0.22)`) is
  a *dark* rim on the flanks. Real glass is darkest where the normal is perpendicular to
  the light, and the dark flank is what makes the bright lobe read as curvature rather
  than as a stroke.
- **`--spec-far`** (light `oklch(1 0 0 / 0.10)`, dark `oklch(1 0 0 / 0.16)`) is a weak
  *second* lobe directly opposite the light. Glass edges pick up light from behind by
  total internal reflection; without the counter-lobe the far rim goes dead and the pane
  looks like a lit decal.

`--spec-gain`: light 0.85, dark 1.35. In a dark room the rim *is* the object — it is the
main thing separating a dark pane from a dark page — so it runs brighter.

### 3.3 The broad sheen

```css
.lg-glass::after {
  content: ""; position: absolute; inset: 0; pointer-events: none;
  border-radius: inherit; corner-shape: inherit;
  background-image: radial-gradient(
      120vmax 120vmax at calc(var(--light-x) * 100%) calc(var(--light-y) * 100%),
      oklch(1 0 0 / var(--sheen-a)) 0%, oklch(1 0 0 / 0) 55%);
  background-attachment: fixed;      /* ← the viewport-space light field */
  mix-blend-mode: plus-lighter;
}
.lg-glass { isolation: isolate; }    /* required, or plus-lighter escapes upward */
```

`--sheen-a`: light 0.10 / 0.14 / 0.16 for L1/L2/L3; dark 0.05 / 0.07 / 0.08. `plus-lighter`
is the physically correct operator for adding light and, unlike `screen`, does not lift
blacks toward grey.

**Known degradation, accepted:** inside an ancestor with a `transform`, `filter`, or
`will-change` of either, `background-attachment: fixed` resolves against that ancestor
instead of the viewport, and the light field becomes panel-local. Panels do not move
during normal use, so this is invisible in practice; it only shows during a view
transition, where the sheen is suppressed anyway.

### 3.4 The pointer hot spot

The one element under the pointer gets a tighter, element-local highlight. A single
`pointermove` handler on the hovered element writes `--lx`/`--ly` as percentages; the
element opts in with `.lg-tracks-light`, and only ever one element at a time.

```css
.lg-tracks-light:hover::after {
  background-image:
    radial-gradient(38% 60% at var(--lx) var(--ly),
                    oklch(1 0 0 / calc(var(--sheen-a) * 1.9)) 0%,
                    oklch(1 0 0 / 0) 72%),
    radial-gradient(120vmax 120vmax at calc(var(--light-x)*100%) calc(var(--light-y)*100%),
                    oklch(1 0 0 / var(--sheen-a)) 0%, oklch(1 0 0 / 0) 55%);
  background-attachment: scroll, fixed;
}
```

Under reduced motion the class is inert: `--lx/--ly` are never written and the rule
collapses to the static field.

---

## 4. Motion — the spring set

Every transition is a solved damped spring. No `ease-in-out` appears anywhere in this
system; if you find one, it is a bug.

### 4.1 The solver

Free response of `m·x'' + c·x' + k·x = 0` with `x(0) = 1` (the distance still to travel)
and `x'(0) = 0`. Progress is `p(t) = 1 − x(t)`. With `ω₀ = √(k/m)` and `ζ = c/(2√(km))`:

```
ζ < 1   underdamped:   x(t) = e^(−ζω₀t) · [cos(ω_d t) + (ζω₀/ω_d)·sin(ω_d t)],  ω_d = ω₀√(1−ζ²)
ζ = 1   critical:      x(t) = e^(−ω₀t) · (1 + ω₀t)
ζ > 1   overdamped:    x(t) = (β·e^(αt) − α·e^(βt))/(β − α),  α,β = −ζω₀ ± ω₀√(ζ²−1)
```

Duration is **not** chosen — it is the settling time, the smallest `T` beyond which
`|1 − p(t)| < 0.0015` forever (0.15% of the travel, below one device pixel for anything
under ~660px of movement).

### 4.2 Sampling to `linear()`

Uniform sampling wastes stops on the flat tail and under-resolves the launch. The
sampler does **recursive error-driven subdivision**: start with `{0, T}`, repeatedly find
the interval whose midpoint deviates most from the chord, and split it there, until the
worst deviation is under `0.0022` (about ⅔ of a pixel on a 300px translation) or 48 stops
are reached. Positions are emitted as percentages, so the stops are dense at the launch
and sparse in the tail. Measured results (`scripts/spring.py`):

```
name     m    k     c     ω₀ (rad/s)   ζ       overshoot   duration   stops   max err
snappy  1.0  780   54       27.93    0.9668     none         281ms      21    0.00164
smooth  1.0  290   34.5     17.03    1.0130     none         535ms      21    0.00215
bouncy  1.0  430   26       20.74    0.6269     7.98%        485ms      26    0.00219
exit    1.0  910   66.2     30.17    1.0973     none         362ms      21    0.00212
```

### 4.3 The four springs and where each belongs

- **`snappy`** — ζ = 0.967, 281ms. Controls: toggles, checkboxes, segmented selection,
  chip state, button press/release, list-row selection. Just short of critical, so it
  arrives without a wobble but is not sluggish. **Deviation from Apple, deliberate:**
  SwiftUI's `.snappy` is response 0.5s with bounce 0.15; ours is response
  `2π/ω₀ = 225ms`. A pointer is precise and fast in a way a thumb is not, and a 500ms
  toggle on a mouse-driven UI feels broken. Same bounce ladder, shorter response.
- **`smooth`** — ζ = 1.013 (a hair overdamped, so mathematically zero overshoot), 535ms.
  Anything large: sheets, panels, sidebars, layout reflow, view transitions. Large things
  have visual mass; a large thing that arrives in 200ms reads as a jump cut.
- **`bouncy`** — ζ = 0.627, 8.0% overshoot, 485ms. Reserved for **affirmative** moments
  only: a card successfully saved, an exhibit generated, a label committed during
  calibration. Never on destructive actions, never on error states, and **never in
  Mailroom** (§10.1).
- **`exit`** — ζ = 1.097, overdamped, 362ms. Dismissals and removals. An overshoot on an
  exit pulls the eye back to something that is leaving, which is exactly backwards; an
  overdamped spring cannot overshoot by construction, so this is enforced by physics
  rather than by review.

Easing and duration are a **matched pair** — a spring curve at the wrong duration is not
the same spring. Always use `--spring-x` with `--dur-x`. `.lg-spring-snappy` etc. are
shipped as single-declaration helper classes so the pairing is hard to get wrong.

### 4.4 Reduced motion

`--dur-*` all become `1ms`, `--spring-*` all become `linear`. **1ms, not 0 and not
`transition: none`** — `transitionend` and `animationend` still fire, so no JS state
machine that awaits them stalls. (Even so, no handler in these products may depend on a
transition event without a timeout; that is a code-review item.)

---

## 5. Colour

All colour is authored in **oklch**. Every value below was checked for sRGB gamut and
every pair quoted was measured with the WCAG 2.x relative-luminance formula
(`scripts/color2.py`, `scripts/glass2.py`).

### 5.1 Neutrals: hue 265, chroma peaking in the mid-tones

The neutral ramp is **not** grey. It carries hue **265** — a cool blue-violet — at low
chroma. Three reasons:

1. **A truly neutral dark grey reads brown.** Both LCD and OLED panels, and human
   adaptation in a lit room, push a neutral dark toward warm. A slight blue bias in the
   dark end is what makes it read as neutral. Apple's system greys do the same thing.
2. **Maximum separation from the semantics.** Every semantic colour in this system is
   warm — green 158/160, amber 75/80, red 25. A cool neutral puts the most tonal distance
   between "chrome" and "meaning", which is what makes a single amber chip readable at a
   glance in a dense Exhibit A table.
3. **Mailroom shows photographs of paper.** Paper is warm. If the interface neutral were
   also warm, the letter and the app would blend, and the boundary between *what the
   letter says* and *what Mailroom says about it* would soften. That boundary is the
   product's entire trust model. A cool UI around warm paper keeps them separate.

Chroma is not constant: it peaks around 0.020 in the mid-tones and tapers to 0.003 at
both ends, because at extreme lightness a fixed chroma stops reading as a neutral tint
and starts reading as a colour cast.

```
n-000  oklch(1.000 0.0000 265) #FFFFFF     n-600  oklch(0.400 0.0200 265) #424853
n-025  oklch(0.988 0.0030 265) #FAFBFD     n-700  oklch(0.330 0.0185 265) #31353F
n-050  oklch(0.970 0.0045 265) #F4F5F8     n-750  oklch(0.290 0.0175 265) #272B34
n-100  oklch(0.945 0.0065 265) #EBEDF1     n-800  oklch(0.252 0.0160 265) #1E222A
n-150  oklch(0.908 0.0090 265) #DEE1E7     n-850  oklch(0.218 0.0145 265) #171A21
n-200  oklch(0.852 0.0120 265) #CACED6     n-900  oklch(0.186 0.0130 265) #101319
n-300  oklch(0.735 0.0160 265) #A4A9B4     n-950  oklch(0.150 0.0110 265) #090B10
n-400  oklch(0.615 0.0185 265) #7F8590     n-975  oklch(0.118 0.0090 265) #040508
n-500  oklch(0.500 0.0205 265) #5D636F     n-1000 oklch(0.070 0.0060 265) #010102
```

Role assignments and measurements:

```
                     light                        dark
bg-app               n-025                        n-900
bg-app-2             n-050                        n-950
ink-1                n-800   16.24:1 on bg        n-050   19.01:1 on bg
ink-2                n-500    5.68:1              n-300    8.93:1
ink-2-glass          n-700    5.70:1 worst        n-200    5.29:1 worst   (see §1.4)
hairline (decor.)    n-200    1.57:1              n-700    1.52:1
border-control       n-400    3.72:1 on n-000     n-400    4.28:1 on n-800
```

Note `border-control` is **n-400 in both themes**. n-500 on n-800 measures 2.65:1 and
fails the 3:1 non-text floor; this was caught in verification and is the reason the token
is not simply "one step in from the ink".

### 5.2 One accent

Accent hue **262**, deliberately inside the neutral's hue family. An accent that is a
saturated cousin of the neutral reads as *the system's own voice*; an accent from a
distant hue reads as a brand sticker. Because the accent lives next door to the neutral,
all four semantics stay unambiguously "not the accent" — which Rule 3 requires.

Two accent tokens per theme, because one value cannot both be readable text on a pale
background and a fill that carries white text:

```
                        light                                    dark
accent-ink     oklch(0.540 0.195 262) #2865DE  5.07:1   oklch(0.795 0.100 262) #99BDFD  9.76:1
accent-fill    oklch(0.545 0.195 262) #2967DF           oklch(0.760 0.120 262) #87B1FD
  on-fill      white                          5.14:1    n-975                          9.41:1
```

### 5.3 Semantics — four, none of them the accent

| role | maps to | hue | why that hue |
|---|---|---|---|
| **good** | Mailroom REAL · Exhibit A above-threshold · TR "this sentence carries you" | 158 / 160 | A blue-leaning green, not 145. Under deuteranopia a yellow-green collapses into the amber; pushing green toward teal keeps good/caution separable. |
| **caution** | Mailroom UNVERIFIED · Exhibit A wide confidence interval · TR near-zero effect | 75 / 80 | Amber. The only hue that reads as "slow down" without reading as "stop". |
| **critical** | Mailroom LIKELY SCAM · Exhibit A hash mismatch · TR "this sentence costs you" | 25 | Red, held slightly toward magenta so it separates from amber for protanopes. |
| **unknown** | Exhibit A coverage gap · TR not-significant-after-FDR · any "we do not know" | 305 | A muted violet — the one hue no one reads as either good or bad. **Always paired with `--pattern-nodata`**: absence of evidence must never be mistakable for a measured zero. |

```
                        light                                    dark
good-ink       oklch(0.505 0.115 158) #0B784A  5.36:1   oklch(0.820 0.150 160) #59E1A2 11.32:1
good-fill      oklch(0.520 0.120 158) #067D4D           oklch(0.760 0.145 160) #48CD91
   on-fill     white                          5.19:1    n-975                         10.07:1
caution-ink    oklch(0.520 0.110  75) #8D5E00  5.43:1   oklch(0.845 0.145  82) #FBC24E 11.45:1
caution-fill   oklch(0.800 0.155  78) #F4AF2D           oklch(0.800 0.155  80) #F1B12B
   on-fill     n-975                         10.69:1    n-975                         10.71:1
critical-ink   oklch(0.530 0.205  25) #C71626  5.68:1   oklch(0.760 0.138  25) #FD8C84  8.19:1
critical-fill  oklch(0.545 0.210  25) #CE1828           oklch(0.680 0.185  25) #F5605B
   on-fill     white                          5.53:1    n-975                          6.49:1
unknown-ink    oklch(0.520 0.080 305) #745D8E  5.50:1   oklch(0.800 0.100 305) #CDAEF2  9.64:1
unknown-fill   oklch(0.545 0.085 305) #7C6398           oklch(0.750 0.115 305) #BF9BE8
   on-fill     white                          5.13:1    n-975                          8.78:1
```

**The fill rule, which is what keeps this consistent:** a fill is either *deep with light
ink* or *bright with dark ink*. Never mid-toned — a mid-tone fill cannot carry either.
In light mode good/critical/accent/unknown are deep fills with white ink and caution is a
bright fill with near-black ink (amber cannot be darkened enough to carry white without
turning into brown, and brown does not mean caution). In dark mode **all** fills are
bright with near-black ink. `--on-<sem>` tokens carry this so no one has to remember it.

A bright fill has low contrast against its surroundings — `caution-fill` measures 1.84:1
against `bg-app` — so **every bright fill carries a 1px border in its own `-ink` colour**
(`caution-ink` vs `bg-app` = 5.43:1), which satisfies the 3:1 non-text boundary
requirement. This is a token, `--sem-*-border`, not a per-component decision.

### 5.4 Data colour

Rule 1 applies: all of this is painted on opaque surfaces only.

**Exhibit A, precision/recall curves.** The obvious assignment — recall = good-ink,
precision = accent-ink — measured **1.06:1 apart in luminance**, i.e. indistinguishable
in greyscale or to a monochromat. Corrected:

```
              light                                dark
recall    oklch(0.620 0.110 158) #429A6C      oklch(0.855 0.140 160) #71EBB0
precision oklch(0.400 0.187 262) #0039AA      oklch(0.660 0.135 262) #6490E4
greyscale separation:  2.80:1                              2.14:1
```

Plus non-colour channels, mandatory: recall solid, precision dashed `6 3`; both
**directly labelled at the line end**, no legend. Confidence bands are the same hue at
`α 0.16` with a 1px dashed edge. Recall is the lighter, higher-chroma line because
Exhibit A defaults to high recall and the default should be the loud one.

**Thousand Readers, ablation heatmap.** These cells sit *behind the user's own prose*, so
lightness is spent on keeping the text readable and cannot also encode magnitude. The
ramp therefore holds **lightness constant and lets chroma carry magnitude**, with the
chroma cap set to the *minimum* of what the two hues can reach in gamut at that lightness
so the two poles get an equal excursion and neither shouts louder than the other:

```
light: L = 0.900, symmetric chroma cap 0.0480        ink contrast across the whole ramp
  carries-3  oklch(0.900 0.0480 162) #C3E9D4  12.03:1
  carries-2  oklch(0.900 0.0302 162) #CDE5D8  11.95:1
  carries-1  oklch(0.900 0.0149 162) #D6E1DB  11.88:1
  zero       oklch(0.900 0.0014 265) #DDDEDF  11.81:1
  costs-1    oklch(0.900 0.0149  28) #E8DBD8  11.75:1
  costs-2    oklch(0.900 0.0302  28) #F2D7D3  11.69:1
  costs-3    oklch(0.900 0.0480  28) #FDD3CD  11.62:1

dark:  L = 0.275, symmetric chroma cap 0.0566
  carries-3  oklch(0.275 0.0566 162) #04301F  13.30:1
  carries-2  oklch(0.275 0.0357 162) #162D22  13.41:1
  carries-1  oklch(0.275 0.0176 162) #202A25  13.50:1
  zero       oklch(0.275 0.0017 265) #272828  13.60:1
  costs-1    oklch(0.275 0.0176  28) #302423  13.68:1
  costs-2    oklch(0.275 0.0357  28) #37211E  13.77:1
  costs-3    oklch(0.275 0.0566  28) #3F1C17  13.88:1
```

Ink contrast varies by less than half a point across the entire ramp, in both themes.
That is the property that lets a reader read their own document *through* the heatmap.

Because a constant-lightness chroma ramp is a weak magnitude channel on its own, each
cell also carries a **bottom rule whose thickness encodes |effect|** (0 / 1 / 2 / 3px) and
sentences that fail FDR correction render at the `zero` step with `--pattern-nonsig`
regardless of their raw magnitude — so the multiple-comparisons correction is *visible in
the encoding*, not buried in a footnote.

A separate full-range **swatch ramp** exists for legends, bars, and the ranked list,
where nothing is printed on top:

```
light theme                               dark theme (lightness-shifted, or the
carries-3 oklch(0.55 0.118 162) #0B865C   dark end of the ramp vanishes into
carries-2 oklch(0.68 0.105 162) #54AC84   the surface)
carries-1 oklch(0.82 0.075 162) #98D4B5   carries-3 oklch(0.86 0.130 162) #79ECB7
zero      oklch(0.90 0.006 265) #DCDEE2   carries-2 oklch(0.74 0.120 162) #5AC293
costs-1   oklch(0.82 0.075  32) #F1B3A6   carries-1 oklch(0.60 0.095 162) #44926F
costs-2   oklch(0.68 0.145  28) #E47164   zero      oklch(0.42 0.008 265) #4B4D52
costs-3   oklch(0.55 0.200  25) #CC272E   costs-1   oklch(0.60 0.130  32) #C15F4D
                                          costs-2   oklch(0.74 0.140  28) #F68678
                                          costs-3   oklch(0.86 0.076  25) #FFBEB8
```

---

## 6. Type

### 6.1 The stack

```css
--font-text: -apple-system, BlinkMacSystemFont, "SF Pro Text", "Segoe UI",
             system-ui, Roboto, "Helvetica Neue", Arial, sans-serif;
--font-mono: ui-monospace, SFMono-Regular, "SF Mono", Menlo, Consolas,
             "Liberation Mono", monospace;
```

On a Mac this resolves to SF Pro, optically sized by the OS, for zero bytes. No webfont,
no FOUT, nothing to download on a machine that is deliberately offline.

### 6.2 The scale

Sizes are the iOS text-style ladder — 11 / 12 / 13 / 15 / 17 / 20 / 22 / 28 / 34 — which
is why it looks native rather than "designed". Everything is expressed against
`--t-unit`, which is `calc(1rem * var(--type-scale))`, so the ladder honours the user's
root font size *and* an in-app text-size control simultaneously.

```
token          × unit    @16px root, scale 1     line-height   tracking
--t-caption2   0.6875    11px                    1.36          +0.012em
--t-caption    0.75      12px                    1.34          +0.010em
--t-footnote   0.8125    13px                    1.38          +0.006em
--t-subhead    0.9375    15px                    1.44          +0.002em
--t-body       1.0625    17px                    1.47           0
--t-callout    1.125     18px                    1.45          −0.002em
--t-title3     1.25      20px                    1.32          −0.006em
--t-title2     1.375     22px                    1.28          −0.011em
--t-title1     1.75      28px                    1.22          −0.016em
--t-large      2.125     34px                    1.14          −0.021em
--t-display    3.0       48px                    1.06          −0.026em
```

Body is 17px because that is SF Pro Text's design size — below ~17px the OS switches to a
different optical master and the spacing subtly changes. Line height loosens toward the
small sizes and tightens toward the large ones, matching how optical sizing works.
Tracking goes positive at caption sizes and negative at display sizes, which is the same
direction as Apple's tracking table; without it, 34px type looks gappy and 11px type
looks cramped.

`--t-headline` is `--t-body` at weight 600. Same size, different weight, as on Apple
platforms — a headline that is merely bigger reads as a heading, a headline that is the
same size and heavier reads as *emphasis within the same voice*, which is what a list-row
title needs.

Weights: 400 body · 500 emphasis · 600 headline/title · 700 display. **No 300 or lighter**
— a thin weight over glass loses its stems to the backdrop, and this system's whole
premise is text over translucency.

### 6.3 Dynamic-Type-like scaling

- **No font-size is ever expressed in `px`.** Anywhere. This is the rule that makes the
  browser's own text-size setting work.
- `html { font-size: 100% }`, never overridden, never `62.5%`.
- `--type-scale` gives each product a text-size control: 0.9 / 1.0 / 1.15 / 1.35.
  Because the whole ladder is defined against `--t-unit`, changing it rescales the entire
  system, including component padding (§7 spacing is also unit-relative).
- `clamp()` is permitted **only** on `--t-display` and only with a `rem` floor and a `rem`
  term in the middle: `clamp(2.5rem, 2rem + 2.5vw, 3.75rem)`. A pure-`vw` size ignores the
  user's font preference, which is a Dynamic Type failure dressed up as responsiveness.
- Layout maxima are in `ch` and `rem`, never `px`, so a reader at 1.35× gets a
  proportionally wider column rather than a narrower one.

### 6.4 The tabular-numeral rule

```css
.tnum  { font-variant-numeric: tabular-nums; }
.tznum { font-variant-numeric: tabular-nums slashed-zero; }
```

**Required** on: every statistic; every currency amount; every numeric date and every
countdown; every column of numbers in a table; every axis tick and data label; every
confidence interval, p-value, q-value and threshold; every count.

**Required with slashed zero** on: case numbers, notice numbers, receipt numbers,
A-numbers, content hashes, event ids — anything a user might read aloud, retype, or
compare character by character. Mailroom prints case numbers next to a phone number and
Exhibit A prints `ev_e192f5bd9026f2e4` next to a quotation; `0` and `O` must not be
guessable.

**Forbidden** on: numbers inside running prose ("You have 30 days to reply"). Proportional
figures set better in a sentence, and the value is not being compared to anything above
or below it.

The reason for the rule at all: proportional digits change width as they change value, so
a number that updates in place — a live precision estimate as the user labels message 27
of 40 — jitters horizontally, and a column of them fails to align. Both read as
sloppiness in products whose entire claim is numerical care.

---

## 7. Geometry

### 7.1 Continuous curvature

```css
.lg-surface { border-radius: var(--r-3); corner-shape: squircle; }
@supports not (corner-shape: squircle) { :root { --rim-w: 1px; } }
```

`corner-shape: squircle` (equivalently `superellipse(4)`) on **every rectangle whose
radius is `--r-2` or larger**: buttons, inputs, cards, rows, popovers, sheets, chips at
`--r-2`+, image containers.

**Not** on: `--r-1` (6px) elements — the curvature is too short to read and a squircle at
that radius reads as a bevel; and **not** on circles — avatars, radio buttons, the switch
knob, dots. A circle is a circle; forcing a superellipse onto one produces a subtly wrong
blob and is the second-most-common tell of a fake-Apple UI, right after the first.

**Fallback policy: keep the same numeric radius.** Do not "compensate" by nudging the
value. Every padding and concentricity calculation in the system is derived from the
radius, and changing it under `@supports` would silently shift layout between browsers.
The only thing the fallback changes is `--rim-w`, 1.5px → 1px, because a circular corner
concentrates the specular arc into a shorter sweep and at 1.5px it reads heavy.

### 7.2 The radius scale

```
--r-1   0.375rem   6px    inline chips, tags, tiny badges          (round corners)
--r-2   0.625rem  10px    buttons, inputs, segmented controls      (squircle)
--r-3   0.875rem  14px    cards, list groups, table containers     (squircle)
--r-4   1.25rem   20px    panels, popovers, floating bars          (squircle)
--r-5   1.75rem   28px    sheets, modals, the command palette      (squircle)
--r-full 999px            pills, avatars, switch knobs             (round)
```

In `rem`, so they scale with the type ramp; a 1.35× reader gets proportionally rounder
corners rather than a card whose corners look pinched against larger text.

### 7.3 Concentricity

Nested corners must share a centre or the gap between them visibly wobbles. Inner radius
is always outer minus the padding between them:

```css
--r-inner: max(var(--r-1), calc(var(--r-outer) - var(--pad)));
```

A `--r-4` (20px) panel with `--sp-3` (12px) padding gives its children 8px. The floor at
`--r-1` prevents a negative radius when padding exceeds the radius. This is a token, not
a per-component judgement call.

### 7.4 Spacing

4px base, expressed against `--t-unit` so spacing scales with type:
`--sp-05 .125rem · --sp-1 .25rem · --sp-2 .5rem · --sp-3 .75rem · --sp-4 1rem ·
--sp-5 1.25rem · --sp-6 1.5rem · --sp-8 2rem · --sp-10 2.5rem · --sp-12 3rem`.

Minimum hit target `--hit-min: 2.75rem` (44px), and `--hit-comfort: 3.5rem` (56px), which
is Mailroom's default (§10.1).

---

## 8. The accessibility contract

This section is normative. A screen that is beautiful and fails any clause here is a
failed screen and does not ship.

### 8.1 Contrast floors, measured not assumed

| what | floor | where enforced |
|---|---|---|
| Mailroom body text, anywhere, any material | **7:1** | §1.3 shows every glass layer clears 7:1 bare |
| all other body and UI text | 4.5:1 | §5.1–5.3 tables |
| large text (≥ `--t-title2` at 600, or ≥ `--t-title1`) | 3:1 | — |
| UI component boundaries, focus indicators, chart lines | 3:1 | §5.1 `border-control`, §8.5 focus |
| decorative separators | none | `--hairline` is explicitly decorative |

Every ratio in this document is a computed WCAG 2.x relative-luminance ratio over sRGB,
with glass composited in gamma-encoded sRGB (which is what the browser actually does),
not eyeballed and not "approximately".

### 8.2 `prefers-reduced-motion: reduce`

Also reachable manually via `<html data-motion="reduce">`.

- All `--dur-*` → `1ms`; all `--spring-*` → `linear`. State changes are effectively
  instant but transition events still fire.
- **No pointer light tracking.** `glass-light.js` does not attach its listener at all;
  `--light-x/--light-y` stay at their defaults. No device-orientation listener either.
- **No parallax**, no scroll-linked transforms, no `animation` on decorative elements.
- **No View Transitions.** `startViewTransition` is not called; the DOM update happens
  directly. Morphing degrades to an instant swap, which is correct — a morph is motion.
- The scroll edge effect **stays**. It is a static spatial gradient, not motion, and it is
  load-bearing for legibility.
- The specular rim **stays**, frozen at the default light angle. It is depth information,
  not animation.
- The interface must still look composed, not stripped: nothing disappears, nothing loses
  its material, only the movement stops.

### 8.3 `prefers-reduced-transparency: reduce` and the manual toggle

Also `<html data-transparency="reduce">`, exposed as a **"Reduce transparency"** switch in
every product's Settings, mirroring the macOS setting of the same name. Both paths set
identical tokens; neither is a lesser mode.

- `--gN-blur` → `0px`; the whole backdrop chain collapses to `none`. Nothing is filtered,
  so nothing costs GPU.
- Surfaces become the opaque tokens, measured:

```
              surface   primary ink
light L1      #FFFFFF     15.92:1
light L2      #FAFBFD     15.38:1
light L3      #FFFFFF     15.92:1
dark  L1      #171A21     15.95:1
dark  L2      #1E222A     14.59:1
dark  L3      #272B34     12.95:1
```

- Refraction off. Sheen off (`--sheen-a: 0`). The specular rim collapses to a **flat 1px
  border** in `--border-control` — depth is now carried by border and shadow alone, which
  is a legitimate, older, perfectly good way to carry depth.
- `--ink-2-glass` becomes `--ink-2` again, since there is no longer a composite to fight.
- Shadows are kept but simplified to two layers; the page scrim behind a modal is
  **raised**, not lowered (light 0.28 → 0.42, dark 0.44 → 0.62), because with an opaque
  sheet the scrim is the only remaining depth cue.
- **Every screen must be verified in this mode**, not just spot-checked. It is a first
  class theme, and for some users it is the only mode they will ever see.

### 8.4 `prefers-contrast: more`

Also `<html data-contrast="more">`. Applied *on top of* whatever transparency mode is
active, and it implies reduced transparency.

- Tint alphas → 0.97 minimum (effectively the opaque surfaces above).
- `--ink-1` → n-900 / n-025; `--ink-2` → `--ink-1` (the secondary tier collapses — a
  greyed-out label is a contrast failure by definition in this mode).
- `--hairline` → `--border-control`; `--border-control` → `--border-strong`
  (n-600 light / n-300 dark).
- Semantic inks swap to their high-contrast pair. All ten measure 7.05:1 on their
  theme's `bg-app` (the solver targets the floor exactly, so nothing is darker than it
  needs to be and hue stays as open as the gamut allows):

```
              light                                    dark
accent    oklch(0.466 0.200 262) #0C4CC7    oklch(0.705 0.110 262) #7AA0E5
good      oklch(0.442 0.104 158) #00643C    oklch(0.685 0.150 160) #19B579
caution   oklch(0.459 0.097  75) #774E00    oklch(0.707 0.146  82) #CD9600
critical  oklch(0.478 0.194  25) #B1001A    oklch(0.719 0.140  25) #EF7E77
unknown   oklch(0.464 0.090 305) #654B81    oklch(0.713 0.100 305) #B192D5
```
- Focus ring widens: `--focus-w1` 2px → 3px, `--focus-w2` 2.5px → 3px.
- Every fill gains its border unconditionally (in the default mode only bright fills
  carry one).

### 8.5 The focus ring that survives every material

A single-colour focus ring is guaranteed to fail somewhere: any colour you choose will
land on a surface that matches it. Glass makes this worse, because the surface colour is
not knowable at author time.

The solution is a **dual-tone concentric ring**. Inner: `n-000` (#FFFFFF). Outer:
`oklch(0.180 0.045 262)` (#071125, an accent-tinted near-black). The two tones contrast
with **each other** at **18.85:1**, so at least one of them contrasts with any possible
backdrop — the indicator as a whole is always perceivable. Measured worst case across
every material in the system:

```
backdrop            inner ring   outer ring     best
white                  1.00:1      18.85:1     18.85:1
black                 21.00:1       1.11:1     21.00:1
L2 light glass         1.02:1      18.41:1     18.41:1
L2 dark glass         17.50:1       1.08:1     17.50:1
accent fill            5.14:1       3.67:1      5.14:1
critical fill          5.53:1       3.41:1      5.53:1
caution fill           1.90:1       9.91:1      9.91:1
```

**Worst case across all materials: 5.14:1**, against a required 3:1. There is no surface
in this system on which the focus ring can vanish.

```css
:where(a, button, input, select, textarea, summary, [tabindex]):focus-visible {
  outline: none;
  box-shadow:
    0 0 0 var(--focus-w1) var(--focus-inner),
    0 0 0 calc(var(--focus-w1) + var(--focus-w2)) var(--focus-outer),
    var(--elev-shadow, 0 0 #0000);
  border-radius: inherit;      /* box-shadow follows border-radius AND corner-shape */
}
```

Three supporting requirements:

1. **`box-shadow`, not `outline`.** `box-shadow` follows `corner-shape: squircle`; a
   platform `outline` may not, and a circular ring around a squircle button is visibly
   wrong. Where a component cannot use box-shadow, it uses a `::after` ring that inherits
   `border-radius` and `corner-shape`.
2. **The ring must not be clipped.** Every glass container uses
   `overflow: clip; overflow-clip-margin: var(--sp-2)` rather than `overflow: hidden`, so
   a ring on a child at the container's edge is not sliced off. A clipped focus ring is
   the same failure as an invisible one.
3. **`:focus-visible`, never `:focus`.** And the ring is never removed on `:hover`,
   `:active`, or inside a `:focus-within` parent.

### 8.6 The rest of the contract

- **Keyboard order is DOM order.** No positive `tabindex` anywhere.
- **Motion never conveys state.** If a morph communicates "this button became this
  panel", the panel also has a heading that says so.
- **`forced-colors: active`** (Windows High Contrast): all glass → `Canvas`, all ink →
  `CanvasText`, borders → `CanvasText`, focus ring → `Highlight`, `forced-color-adjust:
  none` only on the data ramps, where colour *is* the information and must be preserved.
- **Touch targets** ≥ `--hit-min` (44px), always, including in Exhibit A's dense tables —
  density reduces row *padding*, never the hit target, which is achieved with a
  pseudo-element that extends the target beyond the visual row.
- **Text may not be `user-select: none`.** Exhibit A's evidence is quoted verbatim into
  legal filings; being able to select and copy it is functional, not incidental.
- **Print.** Every product ships a print stylesheet in which glass becomes white, shadows
  vanish, ink becomes `n-1000`, and semantics keep both their colour and their label.

---

## 9. Scroll edge, morphing, and the performance budget

### 9.1 The scroll edge effect

Translucent chrome is only readable over scrolling content if the content *fades* as it
passes under. A blur radius cannot be gradient-ed across space in CSS, so the ramp is
built by **stacking four masked backdrop layers**: later siblings see earlier siblings'
painted output as part of their own backdrop, so the blurs accumulate toward the chrome.

```
layer   σ       mask band (from the content-facing edge)
1      0.5px    0% → 28%
2      1.5px    24% → 52%
3      4px      48% → 76%
4      11px     72% → 100%
```

Total height `calc(var(--chrome-h) + 1.75rem)`. Each layer also carries a linear-gradient
of `--edge-dim` (light `oklch(0.988 0.006 265 / 0.55)`, dark `oklch(0.186 0.013 265 / 0.60)`)
over the same band, so content dims as well as blurs — blur alone leaves a bright smear
under a light toolbar.

Bands overlap by 4 percentage points so the seams between layers are not visible as
banding. `contain: strict` on the container; nothing here ever animates.

### 9.2 Morphing

A control and the surface it opens **share geometry** rather than crossfading.

```js
const reduce = matchMedia('(prefers-reduced-motion: reduce)').matches;
if (!reduce && document.startViewTransition) {
  trigger.style.viewTransitionName = 'lg-morph';
  const t = document.startViewTransition(() => {
    applyDomChange();                       // trigger hidden, panel shown
    trigger.style.viewTransitionName = '';
    panel.style.viewTransitionName = 'lg-morph';
  });
  t.finished.finally(() => { panel.style.viewTransitionName = ''; });
} else {
  applyDomChange();                          // FLIP fallback, or instant if reduced
}
```

```css
::view-transition-group(lg-morph) {
  animation-duration: var(--dur-smooth);
  animation-timing-function: var(--spring-smooth);
}
::view-transition-old(lg-morph),
::view-transition-new(lg-morph) {
  animation-duration: var(--dur-snappy);     /* the crossfade of *contents* is faster
                                                than the movement of the *box* — that is
                                                what sells it as one object changing
                                                shape rather than two objects swapping */
}
@media (prefers-reduced-motion: reduce) {
  ::view-transition-group(*),
  ::view-transition-old(*),
  ::view-transition-new(*) { animation: none !important; }
}
```

Without View Transitions, `js/glass-morph.js` does a FLIP: measure the trigger, measure
the panel, animate the panel from the trigger's rect with `element.animate()`, reading the
same `linear()` string out of `getComputedStyle(root).getPropertyValue('--spring-smooth')`
so both paths use the identical curve.

Note: view transitions snapshot to images, so the squircle corner crossfades rather than
morphing continuously. At `--dur-snappy` on the contents this is not perceptible; it is
why the contents fade faster than the box moves.

### 9.3 The performance budget

`backdrop-filter` is the most expensive thing in this system and cost scales with both σ
and filtered area. Hard limits:

- **≤ 6 elements with `backdrop-filter` composited per frame.** The scroll-edge stack
  counts as 4 of those and is allowed **once per scroll container**.
- **Total backdrop-filtered area ≤ 1.5 × viewport.** A full-bleed L1 background plus a
  toolbar plus a sheet is already ~1.4×.
- **Refraction (`url(#…)`) on ≤ 3 elements**, of which **≤ 2 may be Tier-2** generated
  lenses. Auto-disabled while `<html data-scrolling="1">` (set on `scrollstart`, cleared
  120ms after the last scroll event).
- **Never animate or transition**: `backdrop-filter`, `filter`, `box-shadow`,
  `background-image`, `border-radius`, or any blur radius anywhere. Animate `transform`,
  `opacity`, and `@property`-registered colour/alpha custom properties. A blur-radius
  animation re-runs the filter every frame at a new kernel size and is the single fastest
  way to drop this system to 20fps.
- Every glass element: `isolation: isolate; contain: paint;`. `will-change: transform`
  only for the duration of an animation, removed on completion.
- **The quality governor.** `js/glass-quality.js` samples 20 frames after first paint; if
  the median frame exceeds 20ms it sets `<html data-glass-quality="low">`. Users can
  override in Settings.

```
quality   blur σ         refraction   sheen             scroll edge
high      as specified   on           tracking          4 layers
medium    ×0.6           off          static field      3 layers
low       0 (opaque)     off          off               1 dim layer, no blur
```

`low` is visually identical to reduced-transparency mode, which is deliberate: that mode
is already fully designed and fully verified, so the degraded path lands somewhere known
to be good rather than somewhere new.

**Pass bar:** on the target machine, scrolling a 2,000-row Exhibit A list under a
translucent toolbar with a sheet open must hold **p95 frame time ≤ 20ms** with no frame
over 50ms. The gallery ships the scripted scroll that measures it.

---

## 10. Per-product notes

What each product needs from this system that the others do not.

### 10.1 Mailroom — accessibility *is* the product

Readers are 80-year-olds, non-native English speakers, and the adult children helping
them, reading letters where a misread deadline costs health coverage.

- **`--type-scale: 1.15` by default**, not 1.0. Body lands at 19.55px at a 16px root.
  This is the only product that ships a non-1.0 default, and it is not negotiable down.
- **`--lh-body: 1.6`**, up from the system's 1.47. Longer lines, older eyes, and — because
  card fields are translated — scripts with deep ascenders and descenders (Devanagari,
  Arabic, Thai) that clip at 1.47.
- **7:1 on all body text**, met by §1.3 on every layer.
- **`--hit-comfort` (56px) is the default target size**, not 44px.
- **No `bouncy`.** `--spring-bouncy` is remapped to `--spring-snappy` under
  `[data-product="mailroom"]`. Playfulness is wrong in a product whose good outcome is
  "you did not miss the deadline" and whose bad outcome is "you were defrauded".
- **The verdict triple** is the one place a colour must be read correctly and instantly:

```
REAL          good-fill    #067D4D  white label   5.19:1   + shield glyph  + the word REAL
UNVERIFIED    caution-fill #F4AF2D  n-975 label  10.69:1   + question glyph + UNVERIFIED
LIKELY SCAM   critical-fill #CE1828 white label   5.53:1   + warning glyph + LIKELY SCAM
```

  Mailroom-only 7:1 variants exist for when the verdict label itself must clear the body
  floor: `oklch(0.452 0.106 158) #00673E` and `oklch(0.487 0.190 25) #B21020` (both 7.00:1
  with white), `oklch(0.683 0.143 78) #C98C00` (7.00:1 with n-975).
- **Glass never touches the letter.** The scanned page, the OCR text, and the verbatim
  quoted evidence sit on opaque surfaces with an opaque frame. The letter is *evidence*;
  putting it behind a lens would be a lie about the product's own honesty.
- **A cool UI around warm paper** (§5.1, reason 3) is a Mailroom requirement first.
- **Translation.** `--font-text` must not be overridden per-language; the system stack
  already resolves per-script. No `text-transform: uppercase` on any translated string —
  it is meaningless in Devanagari and destroys Turkish dotted-I. `lang` is set on every
  translated field so the right font and hyphenation apply.
- **Print is a first-class output.** Cards get printed and taped to refrigerators. The
  print stylesheet keeps the verdict colour *and* its glyph *and* its word, sets body to
  12pt, and prints the deadline computation in full.
- Numeric case numbers, notice numbers and amounts all take `.tznum`.

### 10.2 Exhibit A — dense, serious, high-stakes

2,000+ messages, a calibration screen, an incident timeline, a generated exhibit.

- **A density scale the others do not have.** `[data-density="compact"]` sets row height
  `2rem` and `--sp` steps to 0.75×, while **hit targets stay at 44px** via an extended
  pseudo-element. A 40-message labelling pass is a long sitting; the rows must be tight
  and still hittable.
- **`--font-mono` is load-bearing**, not decorative. `ev_e192f5bd9026f2e4`, `content_hash`
  values, and thread ids render mono with `.tznum` slashed zeros. A user verifying a hash
  by eye is a supported workflow.
- **Evidence surfaces are never glass and never animated.** A verbatim quote sits on an
  opaque surface with a left rule in `--border-strong`. Rule 1's rationale is sharpest
  here: a translucent evidence block would imply the text is a rendering rather than a
  byte-exact copy, and byte-exactness is the product's legal claim. Model-proposed labels
  carry `--unknown-ink` and the `MODEL_PROPOSED_MARKER` text, never colour alone.
- **The precision/recall curve** needs the corrected, luminance-separated pair of §5.4,
  the dashed/solid distinction, direct end labels, and `α 0.16` confidence bands with a
  dashed edge. The calibration screen is a *live* chart — as the user labels message 27 of
  40 the estimates move — so every number on it takes `.tnum` or it will jitter.
- **Coverage gaps must not read as zero.** The corpus has a deliberate 127-day hole; on
  the timeline it renders in `--unknown-*` with `--pattern-nodata` hatching and the label
  "no data in any source". This is the visual half of Rule 2 — never claim completeness.
- **Threshold state** is good/caution/critical by distance from the chosen threshold, plus
  a numeric score, plus a position on the curve. Three channels, per Rule 3.
- **Exhibit export parity.** The generated exhibit document is a print artefact that goes
  to a court. Its stylesheet uses the same type ramp and the same semantics but **no glass
  and no accent** — the accent is the app's voice, and the app has no voice inside an
  exhibit.

### 10.3 Thousand Readers — an instrument, displayed honestly

An ablation heatmap over the user's own prose, confidence intervals, a reliability
statistic, ranked objection clusters.

- **The constant-lightness diverging ramp** of §5.4 exists solely for this product, and it
  is the sharpest instance of Rule 1: a heat cell over a translucent surface would read as
  a *different effect size* over a dark paragraph than over a light one. The document
  surface under the heatmap is opaque, always.
- **Non-significance must be visible in the encoding**, not a footnote. Cells failing BH
  correction render at the `zero` step with `--pattern-nonsig` regardless of raw
  magnitude. A tool whose selling point is that it does FDR correction must show the
  correction doing its work.
- **Confidence intervals are drawn, not implied.** `--ci-band` (same hue, α 0.16),
  `--ci-whisker` (1px, `--ink-2`), `--ci-cap` (5px). A point estimate with no interval is
  a bug in this product.
- **The reliability statistic gets its own instrument-health treatment**: a horizontal
  gauge with banded good/caution/critical zones and the Spearman-Brown value in
  `--t-title1` `.tnum`. It sits **above** the results, and when it lands in the critical
  band the results below get `--pattern-nonsig` applied wholesale. The instrument reports
  its own reliability before it reports anything else.
- **The disclaimer is a designed component**, not fine print: `--t-subhead`, `--ink-1`
  (not `--ink-2`), on `--unknown-surface`, above the fold, at the top of both the HTML and
  terminal reports. "This measures a simulated panel, not people."
- Objection clusters are ranked list rows at `--r-3`, count in `.tnum`, cluster colour
  from the swatch ramp — never from the accent, since a cluster is not a system action.
- This is the only product where `--t-display` is used, on the single headline effect
  size. One number is the product's answer; it should look like it.

---

## 11. Verification protocol

The gallery (`products/shared/glass/gallery.html`) is not a showcase, it is the test
harness. It must render, and every reviewer must check, all of the following:

1. **The theme matrix.** Every component in 3 theme states (bare `:root` light,
   `prefers-color-scheme: dark` unstamped, explicit `[data-theme]` both ways) × 3
   accessibility states (default, reduced-transparency, increased-contrast) = 18
   renderings. **The un-stamped system-default state is a first-class case** and is where
   theme bugs actually live.
2. **Automated contrast measurement.** `js/glass-verify.js` walks every text node,
   composites its ancestors' declared glass recipes over both extremes of each layer's
   declared band, computes the WCAG ratio, and prints a table. It fails the page if any
   node is under its floor — 7:1 under `[data-product="mailroom"]`, 4.5:1 elsewhere. It
   also flags any use of `--ink-2` on an L2/L3 surface (§1.4).
3. **The refraction acceptance test** of §2.5 — checkerboard bows at the rim, straight
   through the middle. And the same card with `data-glass-refraction="off"`, which must
   look deliberate rather than broken.
4. **Focus traversal.** Tab through every control on every material, in every theme and
   accessibility state, and confirm the ring is visible on all of them, unclipped.
   The measured worst case is 5.14:1; a visual check catches clipping, which no
   measurement will.
5. **The scripted scroll** of §9.3, reporting p95 frame time and the count of live
   backdrop layers. Fails over 20ms p95.
6. **Reduced motion.** With the OS setting on, confirm: no pointer light tracking, no view
   transitions, all transitions ≤ 1ms, scroll edge and specular rim both still present,
   and nothing looks unfinished.
7. **Greyscale and colour-blind simulation** of the verdict triple, the precision/recall
   curve, and the heatmap. Every one must remain readable with hue removed entirely —
   which is the real test of Rule 3.
8. **Zoom to 200% and root font-size to 24px.** No `px` font-size may survive; nothing may
   clip or overlap. Then `--type-scale: 1.35` on top of that.

---

## Appendix A — file layout

```
products/shared/glass/
  DESIGN.md              this document
  css/
    tokens.css           the complete token layer — the contract  (SHIPPED)
    base.css             reset, type, focus, print
    materials.css        .lg-l1 / .lg-l2 / .lg-l3, rim, sheen, scroll edge
    components.css       buttons, fields, chips, rows, sheets, tables
  js/
    glass-filters.js     injects the SVG lens filters
    glass-light.js       --light-x / --light-y, reduced-motion aware
    glass-lens.js        Tier-2 squircle SDF displacement maps
    glass-morph.js       view transitions + FLIP fallback
    glass-quality.js     the quality governor
    glass-verify.js      the contrast walker (dev only)
  gallery.html           the test harness of §11
  scripts/
    spring.py            the damped-spring solver -> linear()
    color2.py            oklch -> sRGB, gamut, WCAG contrast
    glass2.py            glass compositing, alpha derivation, ramps
    lens.py              displacement-map stops, specular falloff
```

Each product symlinks or copies `css/` and `js/` and serves them from its own loopback
server. Nothing is fetched from a network.

## Appendix B — reproducing every number

```
python3 scripts/spring.py    # spring table + the four linear() strings of §4.2
python3 scripts/color2.py    # neutral ramp, gamut limits, flat contrast checks (§5.1-5.3)
python3 scripts/glass2.py    # per-layer alpha derivation (§1.3), glass ink ramp (§1.4),
                             # heat ramps (§5.4), focus ring proof (§8.5), opaque surfaces
python3 scripts/lens.py      # displacement stop lists (§2.2), specular falloff (§3.2)
```

If a token in `tokens.css` disagrees with this document, the script is the tiebreaker —
rerun it, fix both.
