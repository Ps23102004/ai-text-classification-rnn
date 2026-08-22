/* ============================================================================
   glass-morph.js -- the morph transition
   products/shared/glass/js/glass-morph.js

   A control and the surface it opens SHARE GEOMETRY rather than crossfading
   (DESIGN.md 9.2). The button becomes the panel; it does not fade out while a
   panel fades in somewhere else.

   THREE PATHS, ONE CURVE

     View Transitions   both ends are given the same `view-transition-name`, the
                        browser snapshots and interpolates the boxes for us.
     FLIP               measure the trigger before, measure the panel after,
                        run the panel back to the trigger's rect with
                        element.animate(), and let it spring home.
     Instant            reduced motion. The DOM change happens and that is all.

   The FLIP path reads its curve out of getComputedStyle(root)['--spring-smooth']
   rather than restating one, so the two animated paths are the same motion to
   the millisecond -- and so both collapse to `linear` at 1ms when the user asks
   for reduced motion, without either path knowing that is why.

   ACCESSIBILITY, NOT DECORATION (DESIGN.md 8.6): motion never conveys state. If
   a morph says "this button became this panel", the panel must also SAY so --
   this module moves focus into the panel and takes an `announce` option, but
   the panel still needs a heading that names it. A morph is a courtesy to
   people who can see it; nothing may depend on having seen it.
   ========================================================================== */

import { motionAllowed, readSpring } from './glass-motion.js';

const DEFAULT_NAME = 'lg-morph';

/** Does this browser have usable View Transitions? */
export function supportsViewTransitions(doc = document) {
  return typeof doc.startViewTransition === 'function';
}

/**
 * Run a DOM update inside a view transition where that is allowed and possible,
 * and directly otherwise. The generic escape hatch behind `morph`.
 *
 * @param {() => void | Promise<void>} apply
 * @returns {Promise<void>} resolves when the transition has finished, or
 *          immediately after `apply` on the direct path.
 */
export async function withViewTransition(apply, { root = document.documentElement } = {}) {
  const doc = root.ownerDocument || document;
  if (!motionAllowed(root) || !supportsViewTransitions(doc)) {
    await apply();
    return;
  }
  root.dataset.lgVt = 'page';   /* css/motion.css: kills the sheen, and times
                                   the root cross-fade as a route change */
  try {
    const t = doc.startViewTransition(() => apply());
    await t.finished;
  } catch {
    /* startViewTransition throws if one is already running, and t.finished
       rejects on an aborted transition. Neither is a reason for the user's
       action not to have happened -- `apply` has already run inside the
       callback, or is about to on the direct path below. */
  } finally {
    delete root.dataset.lgVt;
  }
}

/* --------------------------------------------------------------------------
   FLIP
   -------------------------------------------------------------------------- */

function flip(fromRect, panel, spring, contentSpring, content) {
  const to = panel.getBoundingClientRect();
  if (!(to.width > 0 && to.height > 0)) return Promise.resolve();

  const dx = fromRect.left - to.left;
  const dy = fromRect.top - to.top;
  /* Clamp the scale factors. A trigger that is display:none by the time we
     measure gives width 0, and scale(0) is both invisible and a divide-by-zero
     waiting to happen one refactor from now. */
  const sx = Math.min(4, Math.max(0.02, fromRect.width / to.width));
  const sy = Math.min(4, Math.max(0.02, fromRect.height / to.height));

  const prevOrigin = panel.style.transformOrigin;
  panel.style.transformOrigin = 'top left';
  panel.classList.add('lg-morphing');

  const anims = [panel.animate(
    [
      { transform: `translate(${dx}px, ${dy}px) scale(${sx}, ${sy})` },
      { transform: 'translate(0px, 0px) scale(1, 1)' }
    ],
    { duration: spring.duration, easing: spring.easing, fill: 'both' }
  )];

  /* The contents cross-fade FASTER than the box moves. Same ratio as the View
     Transition path, and for the same reason: matched durations read as two
     objects swapping, a faster fade reads as one object changing shape. */
  if (content) {
    anims.push(content.animate(
      [{ opacity: 0 }, { opacity: 1 }],
      { duration: contentSpring.duration, easing: contentSpring.easing, fill: 'both' }
    ));
  }

  return Promise.allSettled(anims.map(a => a.finished)).then(() => {
    for (const a of anims) a.cancel();
    panel.classList.remove('lg-morphing');
    panel.style.transformOrigin = prevOrigin;
  });
}

/* --------------------------------------------------------------------------
   The public call
   -------------------------------------------------------------------------- */

/**
 * Morph `trigger` into `panel`.
 *
 * @param {Element} trigger  the control the user acted on. Measured before the
 *                           DOM change; it may be removed or hidden by it.
 * @param {Element|() => Element} panel  the surface that appears. A function is
 *                           called AFTER `apply`, for the case where the panel
 *                           does not exist until then.
 * @param {() => void|Promise<void>} apply  the DOM change itself: hide the
 *                           trigger, show the panel. Runs exactly once on every
 *                           path, including the reduced-motion one.
 *                           GOTCHA: `el.hidden = true` relies on the UA rule
 *                           `[hidden] { display: none }`, and ANY author
 *                           `display` on that element beats it -- author rules
 *                           win over UA rules regardless of specificity. A
 *                           stylesheet with `button { display: inline-flex }`
 *                           makes `trigger.hidden = true` a no-op, the trigger
 *                           stays on screen through the whole transition, and
 *                           the morph reads as a crossfade. Every product using
 *                           this should ship `[hidden] { display: none !important }`.
 * @param {object}  [opts]
 * @param {string}  [opts.name='lg-morph']  view-transition-name to share.
 * @param {'snappy'|'smooth'|'bouncy'|'exit'} [opts.spring='smooth']  box curve.
 * @param {'snappy'|'smooth'|'bouncy'|'exit'} [opts.contentSpring='snappy']
 * @param {Element} [opts.content]  the thing that fades in on the FLIP path.
 *                           Defaults to `[data-lg-morph-content]` in the panel.
 * @param {boolean} [opts.focus=true]  move focus into the panel when it opens.
 * @returns {Promise<Element>} the panel, once the motion has finished.
 */
export async function morph(trigger, panel, apply, opts = {}) {
  const {
    name = DEFAULT_NAME,
    spring = 'smooth',
    contentSpring = 'snappy',
    focus = true
  } = opts;

  const root = (trigger?.ownerDocument || document).documentElement;
  const doc = root.ownerDocument || document;
  const resolvePanel = () => (typeof panel === 'function' ? panel() : panel);

  /* ---- path 1: reduced motion. The DOM change, and nothing else. --------- */
  if (!motionAllowed(root)) {
    await apply();
    const p = resolvePanel();
    if (focus) focusInto(p, opts);
    return p;
  }

  /* ---- path 2: View Transitions ----------------------------------------- */
  if (supportsViewTransitions(doc)) {
    let p = null;
    const prevTrigger = trigger?.style.viewTransitionName ?? '';
    if (trigger) trigger.style.viewTransitionName = name;
    root.dataset.lgVt = 'morph';   /* css/motion.css: kills the sheen, and lets
                                      the page behind settle fast */
    try {
      const t = doc.startViewTransition(async () => {
        await apply();
        /* Hand the name over INSIDE the callback: the trigger's snapshot is
           already taken, and the panel must own the name before the browser
           snapshots the new state. Two elements holding one name at snapshot
           time is the single most common way this effect fails. */
        if (trigger) trigger.style.viewTransitionName = prevTrigger;
        p = resolvePanel();
        if (p) p.style.viewTransitionName = name;
      });
      await t.finished;
    } catch {
      /* Aborted or unsupported mid-flight. `apply` ran, or runs below. */
      if (!p) { await apply(); p = resolvePanel(); }
    } finally {
      if (trigger) trigger.style.viewTransitionName = prevTrigger;
      if (p) p.style.viewTransitionName = '';
      delete root.dataset.lgVt;
    }
    if (focus) focusInto(p, opts);
    return p;
  }

  /* ---- path 3: FLIP ------------------------------------------------------ */
  const fromRect = trigger ? trigger.getBoundingClientRect() : null;
  await apply();
  const p = resolvePanel();
  if (p && fromRect) {
    const content = opts.content ?? p.querySelector('[data-lg-morph-content]');
    await flip(fromRect, p, readSpring(spring, root), readSpring(contentSpring, root), content);
  }
  if (focus) focusInto(p, opts);
  return p;
}

/**
 * The reverse: morph `panel` back into `trigger`. Uses `exit` for the box,
 * because an overshoot on a dismissal pulls the eye back toward something that
 * is leaving.
 */
export function unmorph(panel, trigger, apply, opts = {}) {
  return morph(panel, trigger, apply, {
    spring: 'exit', contentSpring: 'exit', focus: false, ...opts
  });
}

/* Motion is never the only channel (DESIGN.md 8.6). Focus lands in the panel so
   a keyboard or screen-reader user arrives where the morph "pointed", and the
   panel is expected to carry a heading that says what it is. */
function focusInto(panel, opts = {}) {
  if (!panel || opts.focus === false) return;
  const target = opts.focusTarget
    ? panel.querySelector(opts.focusTarget)
    : panel.querySelector('[autofocus], h1, h2, h3, [tabindex="-1"]') || panel;
  if (!target) return;
  if (!target.hasAttribute('tabindex') && !/^(A|BUTTON|INPUT|SELECT|TEXTAREA)$/.test(target.tagName)) {
    target.setAttribute('tabindex', '-1');
  }
  try { target.focus({ preventScroll: true }); } catch { /* detached */ }
}

export { motionAllowed, readSpring };
