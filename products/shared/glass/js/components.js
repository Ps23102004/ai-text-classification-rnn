/* ============================================================================
   LIQUID GLASS -- COMPONENT RUNTIME
   products/shared/glass/js/components.js

   The JavaScript half of css/components.css. Kept to exactly the parts a
   native element cannot do alone:

     segmented    write --lg-seg-i / --lg-seg-n so the knob's `transform`
                  tracks the checked radio
     tabs         roving tabindex + arrow-key navigation over role="tab"
     tooltip      position (measure trigger, place, clamp to viewport) and
                  the show/hide delay
     toast        the queue: create, auto-dismiss, remove, aria-live
     sheet        morph open/close (via glass-morph.js), focus trap, Escape,
                  the page scrim
     disclosure   spring the <details> body's height on top of its native,
                  scriptless open/close
     search       the clear button's visibility and behaviour
     slider       write --lg-slider-fill on 'input'
     dropzone     the real drag-over state and the dropped-file list
     progress     a tiny setProgress(el, value) helper

   Every module here is a plain function set, not a class and not a Web
   Component, matching js/material.js and js/glass-motion.js. Call
   `initComponents(root)` once per document (or per route) to wire
   everything under `root` by data-attribute; each piece is also exported on
   its own for a product that only needs one.

   MOTION DISCIPLINE
   Nothing here writes a style property on every animation frame. The
   segmented knob, the slider fill and the progress bar are each written
   ONCE per user interaction (a change/input event), exactly like
   DESIGN.md 9.1's --edge-p -- the CSS transition on the property, not this
   script, is what makes the change appear to move. Where this file DOES run
   a rAF loop (tooltip repositioning while its trigger is mid-scroll) the
   loop is torn down the instant the tooltip closes.

   ACCESSIBILITY, NOT DECORATION (DESIGN.md 8.6)
   Every module keeps or restores the DOM's native semantics rather than
   replacing them: the segmented control stays a fieldset of real radios,
   the disclosure stays a real <details>, the drop zone stays a real
   <input type="file">. Where this file introduces a role that has no native
   element (tabs, tooltip, toast), it is written straight off the WAI-ARIA
   APG patterns for that role and is fully operable with the script absent
   except for tabs' arrow-key roving, which degrades to plain Tab-per-tab.
   ========================================================================== */

import { motionAllowed, readSpring } from './glass-motion.js';
import { morph, unmorph } from './glass-morph.js';

const hasWindow = typeof window !== 'undefined';
const doc = () => (hasWindow ? document : null);

/* ==========================================================================
   0  SHARED HELPERS
   ========================================================================== */

const FOCUSABLE =
  'a[href], button:not([disabled]), input:not([disabled]), select:not([disabled]), ' +
  'textarea:not([disabled]), [tabindex]:not([tabindex="-1"]), summary, [contenteditable]';

function focusableIn(container) {
  return Array.from(container.querySelectorAll(FOCUSABLE)).filter(
    (el) => el.offsetParent !== null || el === document.activeElement
  );
}

function reduced(root = document.documentElement) {
  return !motionAllowed(root);
}


/* ==========================================================================
   1  SEGMENTED CONTROL
   The knob is pure CSS transform (css/components.css section 2); this only
   supplies the two numbers CSS cannot derive on its own -- how many options
   there are, and which one is checked -- as --lg-seg-n / --lg-seg-i.
   ========================================================================== */

function syncSegmented(group) {
  const inputs = Array.from(group.querySelectorAll('input[type="radio"]'));
  if (!inputs.length) return;
  group.style.setProperty('--lg-seg-n', String(inputs.length));
  const i = Math.max(0, inputs.findIndex((el) => el.checked));
  group.style.setProperty('--lg-seg-i', String(i === -1 ? 0 : i));
}

/** Wire every `.lg-segmented` under `root`. Safe to call again after the
 *  option count changes (e.g. a filtered segmented list). */
export function initSegmented(root = document) {
  const groups = root.querySelectorAll('.lg-segmented');
  for (const group of groups) {
    syncSegmented(group);
    if (group.dataset.lgBound === '1') continue;
    group.dataset.lgBound = '1';
    group.addEventListener('change', (e) => {
      if (e.target && e.target.matches('input[type="radio"]')) syncSegmented(group);
    });
  }
  return { refresh: () => groups.forEach(syncSegmented) };
}


/* ==========================================================================
   2  TABS
   role="tablist" > [role="tab"], one role="tabpanel" visible at a time.
   WAI-ARIA APG "Tabs" pattern: Left/Right (or Up/Down for a vertical list)
   moves focus AND activates immediately ("automatic activation"); Home/End
   jump to the first/last tab. A disabled tab is skipped, never focused.
   ========================================================================== */

function selectTab(tabs, panels, tab, { focus = true } = {}) {
  for (const t of tabs) {
    const on = t === tab;
    t.setAttribute('aria-selected', on ? 'true' : 'false');
    t.tabIndex = on ? 0 : -1;
  }
  const id = tab.getAttribute('aria-controls');
  for (const p of panels) {
    p.hidden = id ? p.id !== id : true;
  }
  if (focus) tab.focus();
}

function tabKeydown(e, tablist, tabs, panels) {
  const vertical = tablist.getAttribute('aria-orientation') === 'vertical';
  const enabled = tabs.filter((t) => t.getAttribute('aria-disabled') !== 'true');
  const cur = enabled.indexOf(document.activeElement);
  const nextKey = vertical ? 'ArrowDown' : 'ArrowRight';
  const prevKey = vertical ? 'ArrowUp' : 'ArrowLeft';
  let idx = -1;
  if (e.key === nextKey) idx = cur < 0 ? 0 : (cur + 1) % enabled.length;
  else if (e.key === prevKey) idx = cur < 0 ? 0 : (cur - 1 + enabled.length) % enabled.length;
  else if (e.key === 'Home') idx = 0;
  else if (e.key === 'End') idx = enabled.length - 1;
  else return;
  e.preventDefault();
  selectTab(tabs, panels, enabled[idx]);
}

/** Wire every `[role="tablist"]` under `root`. */
export function initTabs(root = document) {
  const disposers = [];
  for (const tablist of root.querySelectorAll('[role="tablist"]')) {
    if (tablist.dataset.lgBound === '1') continue;
    tablist.dataset.lgBound = '1';
    const container = tablist.closest('.lg-tabs') || tablist.parentElement;
    const tabs = Array.from(tablist.querySelectorAll('[role="tab"]'));
    const panels = Array.from(
      (container || root).querySelectorAll('[role="tabpanel"]')
    );
    if (!tabs.length) continue;

    // Establish a sane initial state if the author did not fully mark one up:
    // exactly one aria-selected="true", everyone else in the tab sequence at -1.
    if (!tabs.some((t) => t.getAttribute('aria-selected') === 'true')) {
      tabs[0].setAttribute('aria-selected', 'true');
    }
    for (const t of tabs) {
      t.tabIndex = t.getAttribute('aria-selected') === 'true' ? 0 : -1;
      t.addEventListener('click', () => {
        if (t.getAttribute('aria-disabled') === 'true') return;
        selectTab(tabs, panels, t, { focus: false });
      });
    }
    const onKey = (e) => tabKeydown(e, tablist, tabs, panels);
    tablist.addEventListener('keydown', onKey);
    disposers.push(() => tablist.removeEventListener('keydown', onKey));

    // Sync panel visibility to whatever is already marked selected.
    const initial = tabs.find((t) => t.getAttribute('aria-selected') === 'true');
    if (initial) selectTab(tabs, panels, initial, { focus: false });
  }
  return { destroy: () => disposers.forEach((d) => d()) };
}


/* ==========================================================================
   3  TOOLTIP
   Trigger: any `[data-lg-tooltip]`, whose value is the tooltip text (or
   `data-lg-tooltip-ref="id"` to point at a richer, pre-existing element).
   Shown on hover and on focus, hidden on the opposite plus Escape and
   scroll. Position is measured once per show -- never on a scroll/resize
   listener -- and reclamped only while the tooltip is open, on 'resize'.
   ========================================================================== */

const TOOLTIP_SHOW_DELAY = 400;   // ms; matches the platform's own hover delay
const TOOLTIP_HIDE_DELAY = 80;

let tooltipEl = null;
let tooltipFor = null;
let showTimer = 0;
let hideTimer = 0;

function ensureTooltipEl() {
  if (tooltipEl) return tooltipEl;
  tooltipEl = document.createElement('div');
  tooltipEl.className = 'lg-tooltip';
  tooltipEl.setAttribute('role', 'tooltip');
  tooltipEl.id = tooltipEl.id || `lg-tooltip-${Math.random().toString(36).slice(2, 9)}`;
  document.body.appendChild(tooltipEl);
  return tooltipEl;
}

function positionTooltip(trigger) {
  const el = tooltipEl;
  if (!el) return;
  const r = trigger.getBoundingClientRect();
  const gap = 8;
  // Measure with visibility hidden but laid out, so offsetWidth is real.
  el.style.visibility = 'hidden';
  el.style.left = '0px';
  el.style.top = '0px';
  const tw = el.offsetWidth;
  const th = el.offsetHeight;
  let top = r.top - th - gap;
  let placement = 'top';
  if (top < 8) { top = r.bottom + gap; placement = 'bottom'; }
  let left = r.left + r.width / 2 - tw / 2;
  left = Math.max(8, Math.min(left, window.innerWidth - tw - 8));
  el.style.left = `${Math.round(left)}px`;
  el.style.top = `${Math.round(top)}px`;
  el.dataset.placement = placement;
  el.style.visibility = '';
}

function showTooltip(trigger) {
  clearTimeout(hideTimer);
  const el = ensureTooltipEl();
  const ref = trigger.getAttribute('data-lg-tooltip-ref');
  el.textContent = ref ? '' : trigger.getAttribute('data-lg-tooltip') || '';
  if (ref) {
    const src = document.getElementById(ref);
    if (src) el.innerHTML = src.innerHTML;
  }
  tooltipFor = trigger;
  trigger.setAttribute('aria-describedby', el.id);
  positionTooltip(trigger);
  // Two rAFs: one to let layout settle after content swap, one to let the
  // browser paint the `opacity: 0` starting frame before flipping data-open,
  // or the transition can be skipped entirely on a fast machine.
  requestAnimationFrame(() => requestAnimationFrame(() => {
    if (tooltipFor === trigger) el.dataset.open = 'true';
  }));
}

function hideTooltip() {
  if (!tooltipEl) return;
  tooltipEl.dataset.open = 'false';
  if (tooltipFor) tooltipFor.removeAttribute('aria-describedby');
  tooltipFor = null;
}

/** Wire every `[data-lg-tooltip]` / `[data-lg-tooltip-ref]` under `root`. */
export function initTooltips(root = document) {
  const triggers = root.querySelectorAll('[data-lg-tooltip], [data-lg-tooltip-ref]');
  const disposers = [];
  for (const trigger of triggers) {
    if (trigger.dataset.lgBound === '1') continue;
    trigger.dataset.lgBound = '1';

    const onEnter = () => {
      clearTimeout(showTimer);
      showTimer = setTimeout(() => showTooltip(trigger), TOOLTIP_SHOW_DELAY);
    };
    const onLeave = () => {
      clearTimeout(showTimer);
      hideTimer = setTimeout(hideTooltip, TOOLTIP_HIDE_DELAY);
    };
    const onFocus = () => showTooltip(trigger);   // no delay for keyboard focus
    const onBlur = hideTooltip;
    const onKey = (e) => { if (e.key === 'Escape') hideTooltip(); };

    trigger.addEventListener('pointerenter', onEnter);
    trigger.addEventListener('pointerleave', onLeave);
    trigger.addEventListener('focus', onFocus);
    trigger.addEventListener('blur', onBlur);
    trigger.addEventListener('keydown', onKey);

    disposers.push(() => {
      trigger.removeEventListener('pointerenter', onEnter);
      trigger.removeEventListener('pointerleave', onLeave);
      trigger.removeEventListener('focus', onFocus);
      trigger.removeEventListener('blur', onBlur);
      trigger.removeEventListener('keydown', onKey);
    });
  }
  const onResize = () => { if (tooltipFor) positionTooltip(tooltipFor); };
  const onScroll = () => hideTooltip();   // simplest correct answer: don't chase a moving trigger
  if (hasWindow) {
    window.addEventListener('resize', onResize, { passive: true });
    window.addEventListener('scroll', onScroll, { passive: true, capture: true });
  }
  return {
    destroy: () => {
      disposers.forEach((d) => d());
      if (hasWindow) {
        window.removeEventListener('resize', onResize);
        window.removeEventListener('scroll', onScroll, { capture: true });
      }
    },
  };
}


/* ==========================================================================
   4  TOAST
   A single shared `.lg-toast-region`, created on first use. Each toast is
   `role="status"` (or `role="alert"` for a critical one, which interrupts a
   screen reader rather than waiting for a pause) so the region's own
   aria-live is redundant-but-harmless belt-and-braces for engines that
   handle live-region roles inconsistently.
   ========================================================================== */

let toastRegion = null;
let toastSeq = 0;

function ensureToastRegion() {
  if (toastRegion) return toastRegion;
  toastRegion = document.createElement('div');
  toastRegion.className = 'lg-toast-region';
  toastRegion.setAttribute('aria-live', 'polite');
  toastRegion.setAttribute('aria-relevant', 'additions');
  document.body.appendChild(toastRegion);
  return toastRegion;
}

const TOAST_ICONS = {
  good: '<svg viewBox="0 0 20 20" fill="currentColor" aria-hidden="true"><path d="M8.3 13.3 4.9 9.9l1.4-1.4 2 2 5.4-5.4 1.4 1.4z"/></svg>',
  caution: '<svg viewBox="0 0 20 20" fill="currentColor" aria-hidden="true"><path d="M10 2 1 17h18zm0 5.5 1 6h-2zM9 15h2v2H9z"/></svg>',
  critical: '<svg viewBox="0 0 20 20" fill="currentColor" aria-hidden="true"><path d="M10 2a8 8 0 1 0 0 16 8 8 0 0 0 0-16zm1 12H9v-2h2zm0-4H9V6h2z"/></svg>',
};

/**
 * Show a toast. Returns a handle with `dismiss()`.
 * @param {object} opts
 * @param {string} opts.title
 * @param {string} [opts.detail]
 * @param {'neutral'|'good'|'caution'|'critical'} [opts.tone='neutral']
 * @param {number} [opts.duration=5000]  ms before auto-dismiss; 0 = sticky
 * @param {string} [opts.materialClass='lg-l2']  glass composed onto the toast
 */
export function toast(opts = {}) {
  const {
    title = '',
    detail = '',
    tone = 'neutral',
    duration = 5000,
    materialClass = 'lg-l2',
  } = opts;
  const region = ensureToastRegion();
  const el = document.createElement('div');
  const id = `lg-toast-${++toastSeq}`;
  el.id = id;
  el.className = `lg-toast ${materialClass}${tone !== 'neutral' ? ` lg-toast--${tone}` : ''}`;
  el.setAttribute('role', tone === 'critical' ? 'alert' : 'status');
  el.innerHTML = `
    ${TOAST_ICONS[tone] ? `<span class="lg-toast__icon">${TOAST_ICONS[tone]}</span>` : ''}
    <span class="lg-toast__body">
      <span class="lg-toast__title"></span>
      ${detail ? '<span class="lg-toast__detail"></span>' : ''}
    </span>
    <button type="button" class="lg-toast__close" aria-label="Dismiss">
      <svg viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true">
        <path d="M5 5l10 10M15 5L5 15"/>
      </svg>
    </button>`;
  el.querySelector('.lg-toast__title').textContent = title;
  if (detail) el.querySelector('.lg-toast__detail').textContent = detail;

  region.appendChild(el);
  requestAnimationFrame(() => requestAnimationFrame(() => { el.dataset.open = 'true'; }));

  let timer = 0;
  const dismiss = () => {
    clearTimeout(timer);
    if (!el.isConnected) return;
    if (reduced()) { el.remove(); return; }
    el.dataset.leaving = 'true';
    const { duration: ms } = readSpring('exit');
    setTimeout(() => el.remove(), ms + 30);
  };
  el.querySelector('.lg-toast__close').addEventListener('click', dismiss);
  if (duration > 0) timer = setTimeout(dismiss, duration);

  return { id, element: el, dismiss };
}


/* ==========================================================================
   5  SHEET / MODAL
   Opens with js/glass-morph.js's morph() so the trigger becomes the sheet;
   closes with unmorph() so it becomes the trigger again. This module adds
   the three things a morph alone does not give a dialog: the page scrim,
   a focus trap, and Escape-to-close.
   ========================================================================== */

let openSheetState = null;   // { host, sheet, trigger, scrim, restoreFocus, onKey }

function trapFocus(e, container) {
  if (e.key !== 'Tab') return;
  const items = focusableIn(container);
  if (!items.length) { e.preventDefault(); return; }
  const first = items[0];
  const last = items[items.length - 1];
  const active = document.activeElement;
  if (e.shiftKey && (active === first || !container.contains(active))) {
    e.preventDefault(); last.focus();
  } else if (!e.shiftKey && active === last) {
    e.preventDefault(); first.focus();
  }
}

/**
 * Open a sheet, morphing it out of `trigger`.
 * @param {Element} trigger
 * @param {Element} host   the `.lg-sheet-host` (created if it does not exist)
 * @param {Element} sheet  the `.lg-sheet.lg-l3` inside the host
 * @param {object}  [opts]
 * @param {boolean} [opts.dismissible=true]  Escape + scrim-click close it
 */
export async function openSheet(trigger, host, sheet, opts = {}) {
  const { dismissible = true } = opts;
  if (openSheetState) await closeSheet(opts.forceRestoreFocus === false);

  // Appended to <body> directly rather than `insertBefore(scrim, host)`: the
  // sheet host is commonly nested wherever the author's layout puts it, not
  // necessarily a direct child of <body>, and `position: fixed` makes DOM
  // position irrelevant to where either paints. Stacking is by z-index
  // instead (host: 200 in components.css; scrim pinned below it here), so
  // this works no matter where in the document the sheet host lives.
  let scrim = document.querySelector('.lg-page-scrim');
  if (!scrim) {
    scrim = document.createElement('div');
    scrim.className = 'lg-page-scrim';
    scrim.setAttribute('aria-hidden', 'true');
    scrim.style.zIndex = '190';
    scrim.style.opacity = '0';
    document.body.appendChild(scrim);
  }
  sheet.setAttribute('role', sheet.getAttribute('role') || 'dialog');
  sheet.setAttribute('aria-modal', 'true');
  sheet.tabIndex = -1;

  const restoreFocus = document.activeElement;
  document.body.style.overflow = 'hidden';

  await morph(trigger, sheet, () => {
    host.hidden = false;
    trigger.hidden = true;
    requestAnimationFrame(() => { scrim.style.opacity = '1'; });
  }, { spring: 'smooth', contentSpring: 'snappy' });

  scrim.style.opacity = '1';

  const onKey = (e) => {
    if (e.key === 'Escape' && dismissible) {
      e.preventDefault();
      closeSheet();
      return;
    }
    trapFocus(e, sheet);
  };
  const onScrimClick = () => { if (dismissible) closeSheet(); };
  document.addEventListener('keydown', onKey, true);
  scrim.addEventListener('click', onScrimClick);

  openSheetState = { host, sheet, trigger, scrim, restoreFocus, onKey, onScrimClick };
  return openSheetState;
}

/** Close whatever sheet is currently open, morphing it back into its trigger. */
export async function closeSheet() {
  const s = openSheetState;
  if (!s) return;
  openSheetState = null;
  document.removeEventListener('keydown', s.onKey, true);
  s.scrim.removeEventListener('click', s.onScrimClick);
  s.scrim.style.opacity = '0';
  document.body.style.overflow = '';

  await unmorph(s.sheet, s.trigger, () => {
    s.host.hidden = true;
    s.trigger.hidden = false;
  });
  if (s.restoreFocus && s.restoreFocus.focus) {
    try { s.restoreFocus.focus({ preventScroll: true }); } catch { /* detached */ }
  }
}

/** Wire every `[data-lg-sheet-trigger]` to open the host its value names. */
export function initSheetTriggers(root = document) {
  const disposers = [];
  for (const trigger of root.querySelectorAll('[data-lg-sheet-trigger]')) {
    if (trigger.dataset.lgBound === '1') continue;
    trigger.dataset.lgBound = '1';
    const hostId = trigger.getAttribute('data-lg-sheet-trigger');
    const host = document.getElementById(hostId);
    if (!host) continue;
    const sheet = host.querySelector('.lg-sheet');
    const onClick = () => openSheet(trigger, host, sheet);
    trigger.addEventListener('click', onClick);
    disposers.push(() => trigger.removeEventListener('click', onClick));
    for (const closer of host.querySelectorAll('[data-lg-sheet-close]')) {
      const onClose = () => closeSheet();
      closer.addEventListener('click', onClose);
      disposers.push(() => closer.removeEventListener('click', onClose));
    }
  }
  return { destroy: () => disposers.forEach((d) => d()) };
}


/* ==========================================================================
   6  DISCLOSURE
   <details class="lg-row lg-disclosure"> already opens and closes with zero
   script. This module intercepts the summary's click ONLY to spring the
   body's max-block-size instead of the browser's instant show/hide, and
   sets --lg-detail-h once per toggle to the content's real height so the
   CSS transition in components.css has a real target instead of the
   `60rem` placeholder ceiling.
   ========================================================================== */

function animateDisclosure(details, wrap) {
  const opening = details.open;
  wrap.style.setProperty('--lg-detail-h', `${wrap.scrollHeight}px`);
  if (!opening) {
    // Closing: force a reflow at the current height first, THEN collapse,
    // so the transition has a real starting value instead of jumping from
    // the browser's own instant `display: none` on the <details>.
    requestAnimationFrame(() => wrap.style.setProperty('--lg-detail-h', '0px'));
  }
}

/** Wire every `.lg-disclosure` under `root` for a sprung open/close. */
export function initDisclosures(root = document) {
  const disposers = [];
  for (const details of root.querySelectorAll('.lg-disclosure')) {
    const wrap = details.querySelector('.lg-row-detail-wrap');
    if (!wrap || details.dataset.lgBound === '1') continue;
    details.dataset.lgBound = '1';

    if (details.open) wrap.style.setProperty('--lg-detail-h', 'none');

    const summary = details.querySelector(':scope > summary');
    const onClick = (e) => {
      if (reduced()) return;   // let the native instant toggle happen
      e.preventDefault();
      const opening = !details.open;
      if (opening) {
        details.open = true;
        // next frame: browser has laid the body out, now spring it in from 0
        requestAnimationFrame(() => animateDisclosure(details, wrap));
      } else {
        animateDisclosure(details, wrap);
        const { duration } = readSpring('smooth');
        setTimeout(() => { details.open = false; }, duration);
      }
    };
    summary.addEventListener('click', onClick);
    disposers.push(() => summary.removeEventListener('click', onClick));
  }
  return { destroy: () => disposers.forEach((d) => d()) };
}


/* ==========================================================================
   7  SEARCH FIELD
   ========================================================================== */

/** Wire every `.lg-search` under `root`: clear-button visibility + action. */
export function initSearchFields(root = document) {
  const disposers = [];
  for (const search of root.querySelectorAll('.lg-search')) {
    const input = search.querySelector('input');
    const clear = search.querySelector('.lg-search__clear');
    if (!input || !clear || search.dataset.lgBound === '1') continue;
    search.dataset.lgBound = '1';

    const sync = () => search.classList.toggle('lg-search--has-value', input.value.length > 0);
    sync();
    const onInput = sync;
    const onClear = () => {
      input.value = '';
      sync();
      input.focus();
      input.dispatchEvent(new Event('input', { bubbles: true }));
    };
    const onKey = (e) => { if (e.key === 'Escape' && input.value) onClear(); };

    input.addEventListener('input', onInput);
    input.addEventListener('keydown', onKey);
    clear.addEventListener('click', onClear);
    disposers.push(() => {
      input.removeEventListener('input', onInput);
      input.removeEventListener('keydown', onKey);
      clear.removeEventListener('click', onClear);
    });
  }
  return { destroy: () => disposers.forEach((d) => d()) };
}


/* ==========================================================================
   8  SLIDER
   ========================================================================== */

function syncSlider(input) {
  const min = parseFloat(input.min || '0');
  const max = parseFloat(input.max || '100');
  const val = parseFloat(input.value);
  const pct = max > min ? ((val - min) / (max - min)) * 100 : 0;
  input.style.setProperty('--lg-slider-fill', `${Math.max(0, Math.min(100, pct))}%`);
  const field = input.closest('.lg-slider-field');
  const out = field && field.querySelector('.lg-slider-field__value');
  if (out) out.textContent = input.dataset.lgFormat === 'raw' ? input.value : val.toLocaleString();
}

/** Wire every `.lg-slider` under `root`. */
export function initSliders(root = document) {
  const disposers = [];
  for (const input of root.querySelectorAll('.lg-slider')) {
    syncSlider(input);
    if (input.dataset.lgBound === '1') continue;
    input.dataset.lgBound = '1';
    const onInput = () => syncSlider(input);
    input.addEventListener('input', onInput);
    disposers.push(() => input.removeEventListener('input', onInput));
  }
  return { destroy: () => disposers.forEach((d) => d()), refresh: () => root.querySelectorAll('.lg-slider').forEach(syncSlider) };
}


/* ==========================================================================
   9  FILE DROP ZONE
   ========================================================================== */

function fmtBytes(n) {
  if (!Number.isFinite(n)) return '';
  const units = ['B', 'KB', 'MB', 'GB'];
  let i = 0; let v = n;
  while (v >= 1024 && i < units.length - 1) { v /= 1024; i++; }
  return `${v.toFixed(v >= 10 || i === 0 ? 0 : 1)} ${units[i]}`;
}

function renderDroppedFiles(zone, files) {
  const list = zone.querySelector('.lg-dropzone__files');
  if (!list) return;
  list.innerHTML = '';
  for (const f of files) {
    const row = document.createElement('div');
    row.className = 'lg-dropzone__file';
    row.innerHTML =
      `<span class="lg-dropzone__file-name"></span>` +
      `<span class="lg-dropzone__file-size tnum"></span>`;
    row.querySelector('.lg-dropzone__file-name').textContent = f.name;
    row.querySelector('.lg-dropzone__file-size').textContent = fmtBytes(f.size);
    list.appendChild(row);
  }
}

/**
 * Wire every `.lg-dropzone` under `root`. Dispatches `lg-drop`
 * (`detail: { files: FileList }`) on the zone when files land, whether by
 * drag-and-drop or the native picker -- one event, one place to listen.
 */
export function initDropzones(root = document) {
  const disposers = [];
  for (const zone of root.querySelectorAll('.lg-dropzone')) {
    const input = zone.querySelector('input[type="file"]');
    if (!input || zone.dataset.lgBound === '1') continue;
    zone.dataset.lgBound = '1';

    let depth = 0;   // dragenter/dragleave fire on every descendant; count them
    const accept = input.accept
      ? input.accept.split(',').map((s) => s.trim().toLowerCase())
      : null;
    const extPatterns = accept ? accept.filter((a) => a.startsWith('.')) : [];
    const typePatterns = accept ? accept.filter((a) => !a.startsWith('.')) : [];
    const typeMatches = (type, a) => (a.endsWith('/*') ? type.startsWith(a.slice(0, -1)) : type === a);

    /**
     * `entry` is a real `File` on drop (has `.name` and `.type`) but only a
     * `DataTransferItem` during dragenter/dragover -- browsers withhold the
     * file itself (and its name) until the drop, for the same reason a page
     * cannot read a pasted password: a `.type` MIME guess is all that is
     * available while the pointer is still moving.
     *
     * Pre-drop, an extension pattern (".pdf") is therefore unknowable and is
     * excluded from the check entirely rather than counted as a mismatch --
     * but it must also not count as an automatic PASS: `accept.some(...)`
     * across the raw pattern list would let a single unrelated extension
     * pattern (".pdf") wave through a file that fails every TYPE pattern
     * (e.g. a .zip against "image/*,.pdf"), which defeats the reject state
     * for any accept list that mixes the two kinds. So pre-drop judges only
     * the type patterns when there are any; an accept list that is nothing
     * but extensions truly cannot be judged before the drop, and stays
     * lenient rather than flashing a false reject.
     */
    const matches = (entry) => {
      if (!accept) return true;
      const type = (entry.type || '').toLowerCase();
      const name = typeof entry.name === 'string' ? entry.name.toLowerCase() : null;
      if (name === null) {
        if (typePatterns.length === 0) return true;
        return typePatterns.some((a) => typeMatches(type, a));
      }
      return typePatterns.some((a) => typeMatches(type, a)) || extPatterns.some((a) => name.endsWith(a));
    };

    const setState = (entries) => {
      if (!entries || !entries.length) { delete zone.dataset.drag; return; }
      const ok = Array.from(entries).every(matches);
      zone.dataset.drag = ok ? 'over' : 'reject';
    };

    const onDragEnter = (e) => { e.preventDefault(); depth++; setState(e.dataTransfer?.items); };
    const onDragOver = (e) => { e.preventDefault(); };
    const onDragLeave = (e) => { e.preventDefault(); depth = Math.max(0, depth - 1); if (depth === 0) delete zone.dataset.drag; };
    const onDrop = (e) => {
      e.preventDefault();
      depth = 0;
      delete zone.dataset.drag;
      const files = e.dataTransfer?.files;
      if (!files || !files.length) return;
      try { input.files = files; } catch { /* engines that forbid assigning FileList */ }
      renderDroppedFiles(zone, files);
      zone.dispatchEvent(new CustomEvent('lg-drop', { detail: { files }, bubbles: true }));
    };
    const onChange = () => {
      if (input.files && input.files.length) {
        renderDroppedFiles(zone, input.files);
        zone.dispatchEvent(new CustomEvent('lg-drop', { detail: { files: input.files }, bubbles: true }));
      }
    };

    zone.addEventListener('dragenter', onDragEnter);
    zone.addEventListener('dragover', onDragOver);
    zone.addEventListener('dragleave', onDragLeave);
    zone.addEventListener('drop', onDrop);
    input.addEventListener('change', onChange);

    disposers.push(() => {
      zone.removeEventListener('dragenter', onDragEnter);
      zone.removeEventListener('dragover', onDragOver);
      zone.removeEventListener('dragleave', onDragLeave);
      zone.removeEventListener('drop', onDrop);
      input.removeEventListener('change', onChange);
    });
  }
  return { destroy: () => disposers.forEach((d) => d()) };
}


/* ==========================================================================
   10  PROGRESS
   ========================================================================== */

/** Set a `.lg-progress`'s value. `value`/`max` in the same units; clamps. */
export function setProgress(el, value, max = 100) {
  const p = max > 0 ? Math.max(0, Math.min(1, value / max)) : 0;
  el.style.setProperty('--lg-progress', String(p));
  el.setAttribute('role', el.getAttribute('role') || 'progressbar');
  el.setAttribute('aria-valuenow', String(value));
  el.setAttribute('aria-valuemin', '0');
  el.setAttribute('aria-valuemax', String(max));
}


/* ==========================================================================
   11  BOOT
   ========================================================================== */

/** Wire every component under `root` that needs JavaScript. Idempotent. */
export function initComponents(root = document) {
  const parts = [
    initSegmented(root),
    initTabs(root),
    initTooltips(root),
    initSheetTriggers(root),
    initDisclosures(root),
    initSearchFields(root),
    initSliders(root),
    initDropzones(root),
  ];
  return { destroy: () => parts.forEach((p) => p.destroy && p.destroy()) };
}

if (hasWindow) {
  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', () => initComponents(document), { once: true });
  } else {
    initComponents(document);
  }
}

export default {
  initComponents,
  initSegmented,
  initTabs,
  initTooltips,
  initSheetTriggers,
  initDisclosures,
  initSearchFields,
  initSliders,
  initDropzones,
  openSheet,
  closeSheet,
  toast,
  setProgress,
};
