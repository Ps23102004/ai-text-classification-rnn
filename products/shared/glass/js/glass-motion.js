/* ============================================================================
   glass-motion.js -- the motion runtime
   products/shared/glass/js/glass-motion.js

   Three things, all of them the JavaScript half of a rule that is mostly CSS:

     1. Environment: is motion allowed, and what curve is the CSS actually
        using right now. Everything else in the system reads the answer from
        here rather than re-deriving it, so there is exactly one place where
        "reduced motion" is decided.
     2. The scroll edge effect -- an IntersectionObserver that reports how much
        content has passed under a piece of floating chrome, as --edge-p.
     3. Staggered list entrance -- index assignment plus will-change hygiene.

   Pairs with css/motion.css. Neither works properly without the other, and
   both no-op cleanly on their own.

   NOTHING HERE RUNS PER FRAME. There is no scroll handler, no rAF loop, and no
   getBoundingClientRect in a hot path. The scroll edge updates a handful of
   times per scroll gesture, from observer callbacks, and writes one custom
   property. That is the entire per-scroll cost.
   ========================================================================== */

/* --------------------------------------------------------------------------
   1  Environment
   -------------------------------------------------------------------------- */

const REDUCE_QUERY = '(prefers-reduced-motion: reduce)';

/** The OS setting alone. Prefer `motionAllowed()`, which also honours the
    in-app [data-motion] switch. */
export function prefersReducedMotion() {
  return typeof matchMedia === 'function' && matchMedia(REDUCE_QUERY).matches;
}

/**
 * The single source of truth for "may this move".
 *
 * Reads --motion-allowed off the root, which tokens.css section 10 sets to 0
 * under BOTH `prefers-reduced-motion: reduce` and `[data-motion="reduce"]`, and
 * which `[data-motion="full"]` leaves at 1 even when the OS says reduce. Asking
 * CSS rather than asking matchMedia is what keeps the manual toggle and the OS
 * setting from disagreeing -- there is one cascade, and this reads its answer.
 *
 * Falls back to matchMedia if the token is missing (tokens.css not loaded yet,
 * or a product that forgot it), because failing towards "do not move" is the
 * safe direction.
 */
export function motionAllowed(root = document.documentElement) {
  const raw = getComputedStyle(root).getPropertyValue('--motion-allowed').trim();
  if (raw === '') return !prefersReducedMotion();
  return raw !== '0';
}

/** Parse a CSS <time> ("281ms", "0.535s", "1ms") to milliseconds. */
export function parseTime(value) {
  const v = String(value).trim();
  if (v.endsWith('ms')) return parseFloat(v);
  if (v.endsWith('s')) return parseFloat(v) * 1000;
  const n = parseFloat(v);
  return Number.isFinite(n) ? n : 0;
}

/**
 * Read a named spring out of the live cascade as a Web Animations option bag.
 *
 * This is why the FLIP fallback and the View Transition path are the same
 * motion: both end up running the string sitting in --spring-smooth right now,
 * including when that string is `linear` and the duration is 1ms because the
 * user asked for reduced motion. No JS constant anywhere restates a curve.
 *
 * @param {'snappy'|'smooth'|'bouncy'|'exit'} name
 * @returns {{easing: string, duration: number}}
 */
export function readSpring(name, root = document.documentElement) {
  const cs = getComputedStyle(root);
  const easing = cs.getPropertyValue(`--spring-${name}`).trim() || 'linear';
  const duration = parseTime(cs.getPropertyValue(`--dur-${name}`)) || 1;
  return { easing, duration };
}


/* --------------------------------------------------------------------------
   2  The scroll edge effect
   -------------------------------------------------------------------------- */

const EDGE_LAYERS = ['l1', 'l2', 'l3', 'l4'];

/** Build the five-layer edge stack. Authors should not have to hand-write it,
    and a missing layer degrades silently into a wrong-looking ramp. */
export function buildScrollEdge(doc = document) {
  const edge = doc.createElement('div');
  edge.className = 'lg-scroll-edge';
  edge.setAttribute('aria-hidden', 'true');
  for (const n of EDGE_LAYERS) {
    const layer = doc.createElement('div');
    layer.className = `lg-scroll-edge__${n}`;
    edge.append(layer);
  }
  const dim = doc.createElement('div');
  dim.className = 'lg-scroll-edge__dim';
  edge.append(dim);          /* last, so it dims the blurred result           */
  return edge;
}

/**
 * Attach a scroll edge to one scroll container.
 *
 * Expected DOM (the edge must be a SIBLING of the scroller, in a positioned
 * host, or it would scroll away with the content):
 *
 *   <div class="lg-scroll-host">          position: relative
 *     <div class="lg-scroller">           overflow-y: auto
 *     <div class="lg-scroll-edge">        built here if absent
 *     <header class="lg-chrome">          the translucent thing being rescued
 *
 * How the progressive strength is derived, and why there is no scroll handler:
 * a zero-width sentinel exactly --edge-h tall is pinned to the top of the
 * scrolled content and observed against the scroller itself. At rest it is
 * fully visible (ratio 1) and the edge is off. As content scrolls up under the
 * chrome the sentinel leaves the top of the scrollport, its ratio falls to 0,
 * and --edge-p rises to 1 over exactly one edge-height of travel. The observer
 * fires on threshold crossings only -- roughly forty times across the whole
 * ramp, not sixty times a second.
 *
 * Under reduced motion this attaches NOTHING. css/motion.css pins --edge-p to 1
 * there: the edge is a static spatial gradient that is load-bearing for
 * legibility (DESIGN.md 8.2), so it stays, it just stops appearing and
 * disappearing as you scroll -- which is the part that would be motion.
 *
 * @returns {{destroy: () => void}}
 */
export function attachScrollEdge(scroller, options = {}) {
  const doc = scroller.ownerDocument || document;
  const host = options.host || scroller.parentElement;
  if (!host) throw new Error('attachScrollEdge: the scroller needs a positioned host');

  let edge = options.edge || host.querySelector(':scope > .lg-scroll-edge');
  if (!edge) { edge = buildScrollEdge(doc); host.append(edge); }

  /* Keep --chrome-h honest: --edge-h is chrome-h + 1.75rem, and a toolbar that
     grows a second line (a filter row, a translated label wrapping) must take
     the edge with it. ResizeObserver, not a measured constant. */
  const chrome = options.chrome || host.querySelector('.lg-chrome, [data-lg-chrome]');
  let ro = null;
  if (chrome && typeof ResizeObserver === 'function') {
    ro = new ResizeObserver(() => {
      host.style.setProperty('--chrome-h', `${chrome.getBoundingClientRect().height}px`);
    });
    ro.observe(chrome);
  }

  if (getComputedStyle(host).position === 'static') host.style.position = 'relative';

  /* Reduced motion: the CSS has already pinned --edge-p. Writing anything here
     would be more specific than the pin and would undo it. */
  if (!motionAllowed(doc.documentElement)) {
    return { destroy() { ro?.disconnect(); } };
  }

  if (getComputedStyle(scroller).position === 'static') scroller.style.position = 'relative';

  const sentinel = doc.createElement('div');
  sentinel.setAttribute('aria-hidden', 'true');
  sentinel.className = 'lg-scroll-edge-sentinel';
  Object.assign(sentinel.style, {
    position: 'absolute', insetBlockStart: '0', insetInlineStart: '0',
    inlineSize: '1px', blockSize: options.travel || 'var(--edge-h)',
    pointerEvents: 'none', visibility: 'hidden'
  });
  scroller.prepend(sentinel);

  /* 41 thresholds: the ramp resolves to ~2.5% steps, which is finer than the
     eye can see on an opacity change and still an order of magnitude fewer
     callbacks than a scroll listener. */
  const thresholds = Array.from({ length: 41 }, (_, i) => i / 40);
  let last = -1;
  const io = new IntersectionObserver((entries) => {
    for (const e of entries) {
      const p = Math.min(1, Math.max(0, 1 - e.intersectionRatio));
      if (Math.abs(p - last) < 0.005) continue;
      last = p;
      host.style.setProperty('--edge-p', String(p));
    }
  }, { root: scroller, threshold: thresholds });
  io.observe(sentinel);

  return {
    destroy() {
      io.disconnect();
      ro?.disconnect();
      sentinel.remove();
      host.style.removeProperty('--edge-p');
    }
  };
}

/** Wire every `[data-lg-scroll-edge]` scroller under `root`. */
export function initScrollEdges(root = document) {
  const out = [];
  for (const scroller of root.querySelectorAll('[data-lg-scroll-edge]')) {
    out.push(attachScrollEdge(scroller));
  }
  return { destroy() { for (const h of out) h.destroy(); } };
}


/* --------------------------------------------------------------------------
   3  Staggered list entrance
   -------------------------------------------------------------------------- */

/**
 * Assign --lg-i to each child of a `.lg-stagger` container.
 *
 * The delay ramp, the cap and the curve all live in css/motion.css; this only
 * supplies the index, and only where `sibling-index()` is unavailable. Two
 * things it does beyond counting:
 *
 *   - drops `will-change` on animationend. A list of 2,000 rows each holding a
 *     compositing hint forever is how you turn a fast list into a slow one.
 *   - starts the ramp at the first VISIBLE row when `from` is given, so
 *     re-rendering the tail of a long list does not restart a 12-step stagger
 *     from zero.
 */
export function stagger(container, { from = 0, selector = null } = {}) {
  const kids = selector
    ? container.querySelectorAll(selector)
    : container.children;
  let i = from;
  for (const el of kids) {
    el.style.setProperty('--lg-i', String(i++));
    if (el.dataset.lgStaggerBound === '1') continue;
    el.dataset.lgStaggerBound = '1';
    const done = (ev) => {
      if (ev.animationName !== 'lg-enter') return;
      el.classList.add('lg-entered');          /* drops will-change            */
      el.removeEventListener('animationend', done);
      el.removeEventListener('animationcancel', done);
    };
    el.addEventListener('animationend', done);
    /* animationcancel too: a row removed from the DOM mid-entrance, or one
       whose animation is interrupted by a re-render, never fires animationend,
       and would keep its compositing hint for as long as it lives. */
    el.addEventListener('animationcancel', done);
  }
  return kids.length ?? 0;
}

/** Wire every `.lg-stagger` under `root`. */
export function initStagger(root = document) {
  for (const c of root.querySelectorAll('.lg-stagger')) stagger(c);
}


/* --------------------------------------------------------------------------
   4  One call for a product's boot sequence
   -------------------------------------------------------------------------- */

/**
 * Wire the whole motion layer. Idempotent enough to call again after a route
 * change; returns a disposer for the observers it created.
 */
export function initMotion(root = document) {
  const edges = initScrollEdges(root);
  initStagger(root);
  return { destroy() { edges.destroy(); } };
}
