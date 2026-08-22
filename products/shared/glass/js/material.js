/* ============================================================================
   LIQUID GLASS -- MATERIAL RUNTIME
   products/shared/glass/js/material.js

   Three jobs, and deliberately no more:

     1. put the refraction filters in the document, because a fragment-only
        backdrop-filter: url("#lg-refract-md") resolves against the CURRENT
        document and nothing else;
     2. move the virtual light, by writing --light-x / --light-y on :root once
        per animation frame from pointer position or device tilt;
     3. keep the cost honest: turn itself off completely when the user has
        asked for less motion, when the quality governor has stepped down, or
        when the light it would be computing cannot be seen anyway.

   No framework, no build step, no dependencies. Import it once per document:

       <script type="module" src="/shared/glass/js/material.js"></script>

   or, if you want the API:

       import material from '/shared/glass/js/material.js';
       material.enableTilt();          // needs a user gesture on iOS

   THE ONE STYLE WRITE RULE
   The whole specular system is designed so that pointer movement costs ONE
   custom-property write on :root per frame, never a write per element. The
   broad sheen gets its per-element light direction for free from
   background-attachment: fixed, which resolves the gradient against the
   viewport (DESIGN.md 3.3). The only exception is the pointer hot spot, which
   by definition applies to exactly one element at a time (DESIGN.md 3.4).

   REDUCED MOTION
   Under prefers-reduced-motion: reduce, or <html data-motion="reduce">, NO
   listener is attached at all -- not throttled, not degraded, not attached.
   --light-x / --light-y stay at the values tokens.css pins them to and the rim
   stays frozen at the default light angle, which is depth information rather
   than animation (DESIGN.md 8.2). Everything else about the material is
   untouched: nothing disappears and nothing loses its material.
   ========================================================================== */

const root = document.documentElement;
const hasWindow = typeof window !== 'undefined';

/* ==========================================================================
   1  THE LENS FILTERS

   The maps are built here from the optical model rather than pasted as a
   string, so this file and svg/filters.svg cannot drift: both are the same
   seven-sample ladder through the same m(d).

       h(d) = sin(pi/2 * d)                surface height across the bevel
       m(d) = h'(d)/h'(0) = cos(pi/2 * d)  displacement magnitude, 1 at the rim
       byte = round(255 * (0.5 +/- 0.5 * m(d)))

   m(0) = 1 (maximum bend exactly at the rim), m(1) = 0 AND m'(1) = 0 (the bend
   and its derivative both vanish where the bevel meets the flat), so there is
   no seam ring where the distortion stops. A circular bevel would give
   h'(0) = infinity and tear at the rim; the cosine profile is the bounded,
   C1-continuous choice. (DESIGN.md 2.1)

   The map goes in as a data: URI and not as a <symbol>. Verified in the target
   Chromium 141: feImage pointed at an internal element renders nothing at all,
   the filter silently becomes a pass-through, and the surface ships as a plain
   frosted rectangle. That is the exact failure DESIGN.md 2.5 says must fall
   back rather than ship a lie -- except it would not even announce itself,
   because @supports reports true from parsing alone.
   ========================================================================== */

const LADDER = [0, 0.12, 0.25, 0.42, 0.62, 0.82, 1];

const BUCKETS = [
  // id,  bevel (fraction of the box),  feDisplacementMap scale
  ['sm', 0.22, 0.075],   // controls, chips, segmented controls
  ['md', 0.12, 0.055],   // cards, popovers, toolbars
  ['lg', 0.06, 0.030],   // sheets, modals, full-width bars
];

const m = (t) => (t < 1 ? Math.cos((Math.PI / 2) * t) : 0);

function lensStops(bevel) {
  const out = [];
  for (const t of LADDER) out.push([t * bevel, Math.round(255 * (0.5 + 0.5 * m(t)))]);
  for (let i = LADDER.length - 1; i >= 0; i--) {
    const t = LADDER[i];
    out.push([1 - t * bevel, Math.round(255 * (0.5 - 0.5 * m(t)))]);
  }
  return out;
}

function lensMapURI(bevel) {
  const s = lensStops(bevel);
  const off = (o) => String(+o.toFixed(4));
  // The unused channels of each ramp, and the base, must be 255 -- NOT 128.
  //
  // multiply is a*b/255 per channel, so a 128 base multiplied by a 128 ramp
  // gives 64, and the second ramp halves it again to 32. The map's neutral
  // then sits at 32 instead of 128, and since feDisplacementMap reads
  // (channel/255 - 0.5) as the offset, EVERY pixel comes out displaced in one
  // direction: the pane slides its backdrop sideways instead of bending it at
  // the rim. Measured before this fix: centre R=G=32, and the whole x range
  // compressed into 3..62 -- entirely below neutral.
  //
  // With 255 in the unused channels, multiply is an identity there, so R is
  // carried by the x ramp alone and G by the y ramp alone. Measured after:
  // centre R=G=128 exactly, left R=246, right R=9 -- symmetric about neutral,
  // zero displacement at the centre, opposite bend at each edge. B is 255 and
  // ignored; feDisplacementMap uses R for x and G for y.
  const gx = s.map(([o, b]) => `<stop offset='${off(o)}' stop-color='rgb(${b},255,255)'/>`).join('');
  const gy = s.map(([o, b]) => `<stop offset='${off(o)}' stop-color='rgb(255,${b},255)'/>`).join('');
  const svg =
    "<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 100 100' preserveAspectRatio='none'>" +
    `<defs><linearGradient id='x' x1='0' y1='0' x2='1' y2='0'>${gx}</linearGradient>` +
    `<linearGradient id='y' x1='0' y1='0' x2='0' y2='1'>${gy}</linearGradient></defs>` +
    "<rect width='100' height='100' fill='rgb(255,255,255)'/>" +
    "<rect width='100' height='100' fill='url(#x)' style='mix-blend-mode:multiply'/>" +
    "<rect width='100' height='100' fill='url(#y)' style='mix-blend-mode:multiply'/></svg>";
  return 'data:image/svg+xml;charset=utf-8,' + encodeURIComponent(svg);
}

function filtersMarkup() {
  const filters = BUCKETS.map(([id, bevel, scale]) => `
    <filter id="lg-refract-${id}" x="0" y="0" width="100%" height="100%"
            filterUnits="objectBoundingBox" primitiveUnits="objectBoundingBox"
            color-interpolation-filters="sRGB">
      <feImage href="${lensMapURI(bevel)}" x="0" y="0" width="1" height="1"
               preserveAspectRatio="none" result="LENS"/>
      <feGaussianBlur in="LENS" stdDeviation="0.004" result="LENSS"/>
      <feDisplacementMap in="SourceGraphic" in2="LENSS" scale="${scale}"
                         xChannelSelector="R" yChannelSelector="G"/>
    </filter>`).join('');
  return `<svg xmlns="http://www.w3.org/2000/svg" class="lg-filters" aria-hidden="true"
     focusable="false" width="0" height="0"
     style="position:absolute;width:0;height:0;overflow:hidden">
  <defs>${filters}
  </defs>
</svg>`;
}

/**
 * Put the lens filters in the document. No-op if a product has already pasted
 * svg/filters.svg into its base template -- that copy wins, so a product can
 * ship the filters with zero JavaScript and still get the same lens.
 * @returns {boolean} true if this call injected them.
 */
export function installFilters() {
  if (!hasWindow || document.querySelector('svg.lg-filters')) return false;
  const markup = filtersMarkup();
  let node = null;
  try {
    // Parsed as XML so the camelCased attribute names survive exactly, with no
    // reliance on the HTML parser's SVG attribute fixup table.
    const doc = new DOMParser().parseFromString(markup, 'image/svg+xml');
    if (!doc.querySelector('parsererror')) node = document.importNode(doc.documentElement, true);
  } catch { /* fall through to the HTML path */ }
  if (!node) {
    const host = document.createElement('div');
    host.innerHTML = markup;
    node = host.firstElementChild;
  }
  if (!node) return false;
  (document.body || root).appendChild(node);
  return true;
}

/* ==========================================================================
   2  THE REFRACTION PROBE   (DESIGN.md 2.5)

   @supports can report true from parsing alone without the filter ever being
   applied, so a supports check on its own is not evidence. This probe adds the
   failure that actually happens in the field -- the filter is not in THIS
   document, because nobody injected it and nobody pasted it -- and turns
   refraction off when either half is missing.

   Being straight about the limit: a genuine pixel-level probe would have to
   read back the composited backdrop, and there is no API that lets a page do
   that. So the acceptance test of DESIGN.md 2.5 stays a human, visual step:
   a 12px checkerboard behind a card, squares bowing inward within the outer
   ~7px and geometrically straight through the middle 80%. This function only
   catches the case where nothing could possibly have been applied.

   It never turns refraction ON. An explicit off, from Settings or from dev,
   is a user decision and outranks anything measured here.
   ========================================================================== */

export function probeRefraction() {
  if (!hasWindow) return false;
  if (root.getAttribute('data-glass-refraction') === 'off') return false;
  const declared =
    (window.CSS && CSS.supports && (
      CSS.supports('backdrop-filter', 'url("#lg-refract-md")') ||
      CSS.supports('-webkit-backdrop-filter', 'url("#lg-refract-md")'))) || false;
  const present = !!document.getElementById('lg-refract-md');
  if (!declared || !present) {
    root.setAttribute('data-glass-refraction', 'off');
    return false;
  }
  return true;
}

/* ==========================================================================
   3  THE LIGHT

   One light, in viewport space, written to :root and nowhere else.
   0 = left/top edge of the viewport, 1 = right/bottom.
   ========================================================================== */

const clamp01 = (v) => (v < 0 ? 0 : v > 1 ? 1 : v);

let frame = 0;          // rAF handle, 0 when nothing is scheduled
let queuedX = 0;
let queuedY = 0;
let queuedTarget = null;
let hot = null;         // the single .lg-tracks-light element under the pointer
let attached = false;
let tiltAttached = false;

/**
 * Is there any point in computing the light?
 * Four ways the answer is no, and all four are somebody's explicit setting:
 *   - reduced motion, via the media query or <html data-motion="reduce">.
 *     tokens.css folds both into --motion-allowed, so this reads one value
 *     instead of duplicating the logic and drifting from it.
 *   - the quality governor at medium or low. tokens.css PINS --light-x/-y in
 *     those tiers; an inline style from here would beat that rule and quietly
 *     undo the governor's decision.
 *   - reduced transparency / increased contrast, which zero --spec-gain and
 *     --sheen-a. There is then no rim and no sheen for the light to fall on,
 *     so tracking it would be a frame of work per frame for nothing.
 *   - forced colors, which zeroes the same two.
 */
function lightIsVisible() {
  if (!hasWindow) return false;
  const cs = getComputedStyle(root);
  if (cs.getPropertyValue('--motion-allowed').trim() === '0') return false;
  const q = root.getAttribute('data-glass-quality');
  if (q === 'medium' || q === 'low') return false;
  const gain = parseFloat(cs.getPropertyValue('--spec-gain'));
  const sheen = parseFloat(cs.getPropertyValue('--sheen-a'));
  if ((gain || 0) <= 0 && (sheen || 0) <= 0) return false;
  return true;
}

/* One frame of work: read layout first, then write styles. Doing it the other
   way round makes getBoundingClientRect() flush the style change we just made
   and turns one pointer move into a forced synchronous layout. */
function flush() {
  frame = 0;
  const x = queuedX;
  const y = queuedY;
  const target = queuedTarget;
  queuedTarget = null;

  const next = target && target.closest ? target.closest('.lg-tracks-light') : null;
  const rect = next ? next.getBoundingClientRect() : null;

  const w = window.innerWidth || 1;
  const h = window.innerHeight || 1;
  root.style.setProperty('--light-x', clamp01(x / w).toFixed(4));
  root.style.setProperty('--light-y', clamp01(y / h).toFixed(4));

  if (next !== hot) {
    clearHot();
    hot = next;
  }
  if (hot && rect && rect.width && rect.height) {
    hot.style.setProperty('--lx', (((x - rect.left) / rect.width) * 100).toFixed(2) + '%');
    hot.style.setProperty('--ly', (((y - rect.top) / rect.height) * 100).toFixed(2) + '%');
  }
}

function clearHot() {
  if (!hot) return;
  hot.style.removeProperty('--lx');
  hot.style.removeProperty('--ly');
  hot = null;
}

function schedule() {
  if (frame) return;                      // one write per frame, never more
  frame = requestAnimationFrame(flush);
}

function onPointerMove(e) {
  // A finger sits on top of the thing it is lighting, so touch drives nothing.
  // Tilt is the touch-device input for the light (section 4).
  if (e.pointerType === 'touch') return;
  queuedX = e.clientX;
  queuedY = e.clientY;
  queuedTarget = e.target;
  schedule();
}

function onPointerLeave() {
  clearHot();
}

/* ==========================================================================
   4  DEVICE TILT   (DESIGN.md 3.1)
   On a device with DeviceOrientationEvent and the user's permission, tilt
   drives the light instead of the pointer: beta (front/back) to --light-y,
   gamma (left/right) to --light-x, clamped to +/-0.35 around centre so the
   light never leaves the viewport and the rim never swings a full turn from a
   wrist movement.

   iOS requires requestPermission() to be called from a user gesture, so this
   is never automatic. Call material.enableTilt() from a click handler.
   ========================================================================== */

function onOrientation(e) {
  const gamma = typeof e.gamma === 'number' ? e.gamma : 0;   // -90 .. 90
  const beta = typeof e.beta === 'number' ? e.beta : 45;     // -180 .. 180
  const gx = Math.max(-1, Math.min(1, gamma / 45));
  const by = Math.max(-1, Math.min(1, (beta - 45) / 45));
  queuedX = (0.5 + 0.35 * gx) * (window.innerWidth || 1);
  queuedY = (0.5 + 0.35 * by) * (window.innerHeight || 1);
  queuedTarget = null;
  schedule();
}

/**
 * Ask for device-orientation permission and, if granted, let tilt drive the
 * light. Must be called from a user gesture on iOS. Refused outright under
 * reduced motion, exactly like the pointer listener.
 * @returns {Promise<boolean>} whether tilt is now driving the light.
 */
export async function enableTilt() {
  if (!hasWindow || tiltAttached) return tiltAttached;
  if (!('DeviceOrientationEvent' in window)) return false;
  if (!lightIsVisible()) return false;
  const DOE = window.DeviceOrientationEvent;
  if (typeof DOE.requestPermission === 'function') {
    try {
      if ((await DOE.requestPermission()) !== 'granted') return false;
    } catch { return false; }
  }
  window.addEventListener('deviceorientation', onOrientation, { passive: true });
  tiltAttached = true;
  return true;
}

export function disableTilt() {
  if (!tiltAttached) return;
  window.removeEventListener('deviceorientation', onOrientation);
  tiltAttached = false;
}

/* ==========================================================================
   5  THE SCROLL GOVERNOR   (DESIGN.md 9.3)
   Refraction is the most expensive thing on the page and content moving under
   it is when the cost is highest and the effect is least visible. So it is
   dropped for the duration of a scroll and for 120ms after the last scroll
   event. material.css deliberately does NOT buy a replacement blur pass during
   those 120ms: the point of dropping refraction was to spend less.

   capture: true so scrolls inside a pane are caught as well as the document's.
   ========================================================================== */

let scrollTimer = 0;
let governorAttached = false;

function onScroll() {
  if (!scrollTimer) root.setAttribute('data-scrolling', '1');
  else clearTimeout(scrollTimer);
  scrollTimer = setTimeout(() => {
    scrollTimer = 0;
    root.removeAttribute('data-scrolling');
  }, 120);
}

function attachGovernor() {
  if (governorAttached || !hasWindow) return;
  window.addEventListener('scroll', onScroll, { passive: true, capture: true });
  governorAttached = true;
}

function detachGovernor() {
  if (!governorAttached) return;
  window.removeEventListener('scroll', onScroll, { passive: true, capture: true });
  if (scrollTimer) clearTimeout(scrollTimer);
  scrollTimer = 0;
  root.removeAttribute('data-scrolling');
  governorAttached = false;
}

/* ==========================================================================
   6  ATTACH, DETACH, AND STAY IN SYNC
   The user can turn Reduce Motion on while the page is open, flip the Reduce
   Transparency switch in Settings, or have the quality governor step down
   mid-session. All three have to be able to stop this file mid-flight, and
   detaching has to leave the light exactly where tokens.css wants it -- which
   means removing the inline properties, not writing a default over them.
   ========================================================================== */

function attach() {
  if (attached || !hasWindow) return;
  window.addEventListener('pointermove', onPointerMove, { passive: true });
  document.addEventListener('pointerleave', onPointerLeave, { passive: true });
  attached = true;
}

function detach() {
  if (!attached) return;
  window.removeEventListener('pointermove', onPointerMove);
  document.removeEventListener('pointerleave', onPointerLeave);
  if (frame) cancelAnimationFrame(frame);
  frame = 0;
  queuedTarget = null;
  clearHot();
  // Hand the light back to the stylesheet rather than pinning our own guess.
  root.style.removeProperty('--light-x');
  root.style.removeProperty('--light-y');
  attached = false;
}

/**
 * Re-read the environment and attach or detach accordingly. Cheap, idempotent,
 * and safe to call as often as you like.
 */
export function refresh() {
  if (!hasWindow) return;
  if (lightIsVisible()) attach();
  else { detach(); disableTilt(); }

  // The governor only earns its listener while refraction is actually live.
  const refracting =
    root.getAttribute('data-glass-refraction') !== 'off' &&
    root.getAttribute('data-glass-quality') !== 'medium' &&
    root.getAttribute('data-glass-quality') !== 'low';
  if (refracting) attachGovernor();
  else detachGovernor();
}

let started = false;

/** Install the filters, probe refraction, and start tracking if allowed. */
export function start() {
  if (started || !hasWindow) return;
  started = true;
  installFilters();
  probeRefraction();
  refresh();

  for (const q of [
    '(prefers-reduced-motion: reduce)',
    '(prefers-reduced-transparency: reduce)',
    '(prefers-contrast: more)',
    '(forced-colors: active)',
  ]) {
    const mq = matchMedia(q);
    if (mq.addEventListener) mq.addEventListener('change', refresh);
    else if (mq.addListener) mq.addListener(refresh);
  }

  // The manual switches live on <html>, so watch it for the same reasons.
  new MutationObserver(refresh).observe(root, {
    attributes: true,
    attributeFilter: [
      'data-motion', 'data-transparency', 'data-contrast',
      'data-glass-quality', 'data-glass-refraction', 'data-theme',
    ],
  });
}

/** Stop everything and put every property this module wrote back. */
export function stop() {
  detach();
  disableTilt();
  detachGovernor();
  started = false;
}

if (hasWindow) {
  // The filters have to be in the document before the first glass element
  // paints, so they do not wait for DOMContentLoaded. Everything else does.
  installFilters();
  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', start, { once: true });
  } else {
    start();
  }
}

export default {
  installFilters, probeRefraction, enableTilt, disableTilt, refresh, start, stop,
  get lensBuckets() { return BUCKETS.map(([id, bevel, scale]) => ({ id, bevel, scale })); },
};
