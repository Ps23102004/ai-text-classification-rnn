/* ============================================================================
   LIQUID GLASS -- DATA COMPONENTS
   products/shared/glass/js/data.js

   Controllers and renderers for the eight components in css/data.css. Plain ES
   module, no build step, no dependency. Every function here is pure DOM: it
   builds nodes, it reads tokens, it never fetches and never writes to storage.

   THREE INVARIANTS THIS MODULE ENFORCES IN CODE, not in review

   1. An estimate without an interval throws.
      createStatTile() requires ci: {lo, hi}. DESIGN.md 10.3 calls a bare point
      estimate a bug in Thousand Readers; a bug you can still ship is a style
      guide, so this one is a TypeError.

   2. A chart without a text alternative throws.
      Every chart factory builds its <table> alternative from the same data
      that drew the graphic, in the same call. There is no code path that
      produces the picture without the numbers.

   3. Nothing is announced by colour alone.
      Every state setter writes the word as well as the class, and the aria
      string always contains the word.

   MOTION
      No transition here is awaited without a timeout, and no state machine
      depends on transitionend (DESIGN.md 4.4). Under reduced motion every
      --dur-* is 1ms and everything below still runs unchanged.

   ========================================================================== */

const NS_SVG = 'http://www.w3.org/2000/svg';
const hasWindow = typeof window !== 'undefined' && typeof document !== 'undefined';


/* ==========================================================================
   1  SMALL UTILITIES
   ========================================================================== */

/** Create an element with attributes, dataset, style custom props, children. */
export function el(tag, spec = {}, ...children) {
  const node = document.createElement(tag);
  applySpec(node, spec);
  append(node, children);
  return node;
}

/** Same, in the SVG namespace. */
export function svg(tag, spec = {}, ...children) {
  const node = document.createElementNS(NS_SVG, tag);
  applySpec(node, spec, true);
  append(node, children);
  return node;
}

function applySpec(node, spec, isSvg = false) {
  for (const [k, v] of Object.entries(spec)) {
    if (v === null || v === undefined || v === false) continue;
    if (k === 'class') node.setAttribute('class', v);
    else if (k === 'text') node.textContent = String(v);
    else if (k === 'html') node.innerHTML = v;          // only ever called with literals below
    else if (k === 'dataset') for (const [dk, dv] of Object.entries(v)) { if (dv !== null && dv !== undefined && dv !== false) node.dataset[dk] = dv === true ? '' : String(dv); }
    else if (k === 'vars') for (const [vk, vv] of Object.entries(v)) node.style.setProperty(vk, String(vv));
    else if (k === 'style') node.setAttribute('style', v);
    else if (k === 'on') for (const [ek, ev] of Object.entries(v)) node.addEventListener(ek, ev);
    else if (!isSvg && k in node && k !== 'list' && typeof node[k] !== 'object') node[k] = v;
    else node.setAttribute(k, String(v));
  }
}

function append(node, children) {
  for (const c of children.flat(Infinity)) {
    if (c === null || c === undefined || c === false) continue;
    node.appendChild(typeof c === 'string' || typeof c === 'number' ? document.createTextNode(String(c)) : c);
  }
}

export const clamp = (v, lo = 0, hi = 1) => (v < lo ? lo : v > hi ? hi : v);
const pct = (v) => `${(clamp(v) * 100).toFixed(4)}%`;
/** Map a value in [min,max] onto a 0..1 plot fraction, clamped. */
export const norm = (v, min, max) => (max === min ? 0.5 : clamp((v - min) / (max - min)));

/**
 * Number formatting. All of these are for values that will be rendered with
 * .tnum, so a fixed decimal count is the point: a column of 0.9 and 0.87 that
 * changes width as the estimate updates is exactly the jitter DESIGN.md 6.4
 * exists to prevent.
 */
export const fmt = {
  /** Fixed-decimal, with a real minus sign (U+2212), not a hyphen. */
  num(v, digits = 2) {
    if (v === null || v === undefined || Number.isNaN(v)) return '—';
    const s = Math.abs(v).toFixed(digits);
    return (v < 0 ? '−' : '') + s;
  },
  /** Signed, so a positive effect is visibly positive. */
  signed(v, digits = 2) {
    if (v === null || v === undefined || Number.isNaN(v)) return '—';
    return (v < 0 ? '−' : '+') + Math.abs(v).toFixed(digits);
  },
  pct(v, digits = 0) {
    if (v === null || v === undefined || Number.isNaN(v)) return '—';
    return `${(v * 100).toFixed(digits)}%`;
  },
  /** A closed interval, printed as an interval. */
  interval(lo, hi, digits = 2) {
    return `${fmt.num(lo, digits)} to ${fmt.num(hi, digits)}`;
  },
  /** Dates go through Intl so a translated Mailroom card is right by default. */
  date(d, locale = undefined, opts = { day: 'numeric', month: 'short', year: 'numeric' }) {
    const dt = toDate(d);
    return dt ? new Intl.DateTimeFormat(locale, opts).format(dt) : '—';
  },
  /** The deadline headline. Short month, not long: at Mailroom's 1.15 scale
      "Thursday, September 27, 2026" wraps to three lines at --t-large and the
      reader has to reassemble a date they are meant to grasp at a glance.
      Weekday stays -- "is that this Thursday?" is the question being asked. */
  dateLong(d, locale = undefined) {
    return fmt.date(d, locale, { weekday: 'short', day: 'numeric', month: 'short', year: 'numeric' });
  },
  /** Hash display: keep the head and the tail, never the middle. A truncated
      hash a user cannot compare is worse than a wrapped one, so the full value
      stays in the DOM as the element's title and its textContent when short. */
  hash(h, head = 10, tail = 6) {
    if (!h) return '—';
    return h.length <= head + tail + 1 ? h : `${h.slice(0, head)}…${h.slice(-tail)}`;
  },
};

function toDate(d) {
  if (d instanceof Date) return Number.isNaN(d.getTime()) ? null : d;
  if (typeof d === 'number') return new Date(d);
  if (typeof d === 'string') { const p = new Date(d); return Number.isNaN(p.getTime()) ? null : p; }
  return null;
}

/** Local midnight, so "days until" is a calendar count and not 23.4 hours. */
function startOfDay(d) {
  const x = new Date(d.getFullYear(), d.getMonth(), d.getDate());
  return x;
}
const DAY_MS = 86400000;
export function daysBetween(a, b) {
  return Math.round((startOfDay(b) - startOfDay(a)) / DAY_MS);
}

/** True when the environment asks for reduced motion, by media query or by the
    manual [data-motion] switch. Both paths are equal; neither is lesser. */
export function reducedMotion(root = hasWindow ? document.documentElement : null) {
  if (!hasWindow) return true;
  if (root && root.dataset.motion === 'reduce') return true;
  if (root && root.dataset.motion === 'full') return false;
  return window.matchMedia('(prefers-reduced-motion: reduce)').matches;
}

/** A rAF-coalesced writer: many calls in one frame produce one write. */
function frameWriter(fn) {
  let queued = false;
  let last = null;
  return (...args) => {
    last = args;
    if (queued) return;
    queued = true;
    requestAnimationFrame(() => { queued = false; fn(...last); });
  };
}


/* ==========================================================================
   2  GLYPHS
   Distinct SILHOUETTES, not distinct colours. Rule 3 asks that meaning survive
   greyscale; three icons that are all "a circle with something in it" do not.
   Shield / circle-question / triangle-bang are separable at 16px, in a
   thumbnail, and to a monochromat.
   All stroke geometry, all currentColor, all aria-hidden -- the word next to
   them is what a screen reader reads.
   ========================================================================== */

const PATHS = {
  shield:   'M12 3 4.5 6v5.2c0 4.5 3.1 8.4 7.5 9.8 4.4-1.4 7.5-5.3 7.5-9.8V6L12 3Z M8.6 12.1l2.4 2.4 4.4-4.6',
  question: 'M12 3a9 9 0 1 0 0 18 9 9 0 0 0 0-18Z M9.4 9.3a2.7 2.7 0 0 1 5.2.9c0 1.8-2.6 2.2-2.6 4',
  bang:     'M12 3.6 2.6 20.4h18.8L12 3.6Z M12 9.6v4.6',
  clock:    'M12 3a9 9 0 1 0 0 18 9 9 0 0 0 0-18Z M12 7v5.4l3.4 2',
  calendar: 'M4.5 6.5h15v13h-15zM8 3.5v4M16 3.5v4M4.5 11h15',
  anchor:   'M4 12h4m8 0h4M12 4v16 M9 7l3-3 3 3',
  quote:    'M8.6 6.5C6.4 7.6 5.2 9.5 5.2 12v5.5h5.4V12H7.9c0-1.7.6-2.9 2-3.7Z M17.4 6.5c-2.2 1.1-3.4 3-3.4 5.5v5.5h5.4V12h-2.7c0-1.7.6-2.9 2-3.7Z',
  lock:     'M6.5 10.5h11v9h-11zM9 10.5V8a3 3 0 0 1 6 0v2.5',
  cross:    'M6 6l12 12M18 6 6 18',
  check:    'M5 12.5l4.5 4.5L19 7.5',
  target:   'M12 3v3m0 12v3M3 12h3m12 0h3M12 7.5a4.5 4.5 0 1 0 0 9 4.5 4.5 0 0 0 0-9Z',
};

/** Build an aria-hidden glyph. `dots` draws the exclamation/question tittle as
    a filled dot, which strokes cannot express at this size. */
export function glyph(name, { dot = false } = {}) {
  const node = svg('svg', { viewBox: '0 0 24 24', 'aria-hidden': 'true', focusable: 'false' });
  for (const d of PATHS[name].split(' M').map((s, i) => (i ? 'M' + s : s))) {
    node.appendChild(svg('path', { d }));
  }
  if (dot) node.appendChild(svg('circle', { cx: 12, cy: 17.4, r: 1.25, 'data-solid': '' }));
  return node;
}


/* ==========================================================================
   3  VERDICT BANNER   (Mailroom)

   Four channels: fill, word, glyph silhouette, and -- on "unverified" only --
   a hatch. The hatch is on the state that means "we could not check", never on
   a state that means "we checked". That asymmetry is the whole point: a user
   must not be able to mistake an unfinished check for a clean one.
   ========================================================================== */

export const VERDICTS = Object.freeze({
  real:       { glyph: 'shield',   dot: false, defaultWord: 'REAL' },
  unverified: { glyph: 'question', dot: true,  defaultWord: 'UNVERIFIED' },
  scam:       { glyph: 'bang',     dot: true,  defaultWord: 'LIKELY SCAM' },
});

/**
 * @param {object} spec
 * @param {'real'|'unverified'|'scam'} spec.verdict
 * @param {string} spec.word     the translated verdict word. NOT uppercased by
 *                               this code -- DESIGN.md 10.1 forbids
 *                               text-transform on a translated string, and
 *                               String.toUpperCase() is the same mistake in
 *                               JavaScript. Pass it capitalised if it should
 *                               be capitalised in that language.
 * @param {string} spec.detail   one plain sentence, the action or the risk.
 * @param {string[]} [spec.reasons]
 * @param {string} [spec.lang]   set on the translated text, so the right font
 *                               and hyphenation apply.
 */
export function createVerdict(spec) {
  const { verdict, word, detail, reasons = [], lang, whyLabel = 'Why we say this' } = spec;
  const def = VERDICTS[verdict];
  if (!def) throw new TypeError(`createVerdict: unknown verdict "${verdict}"`);

  const banner = el('div', { class: 'lg-verdict__banner' },
    el('span', { class: 'lg-verdict__glyph' }, glyph(def.glyph, { dot: def.dot })),
    el('div', { class: 'lg-verdict__text' },
      el('p', { class: 'lg-verdict__word', lang, text: word ?? def.defaultWord }),
      detail ? el('p', { class: 'lg-verdict__detail', lang, text: detail }) : null,
    ),
  );

  const root = el('section', {
    class: 'lg-data lg-verdict',
    dataset: { verdict, lgVerdict: '' },
    role: 'status',
  }, banner);

  if (reasons.length) {
    root.appendChild(el('div', { class: 'lg-verdict__body' },
      el('p', { class: 'lg-verdict__why', lang, text: whyLabel }),
      el('ul', { class: 'lg-verdict__reasons' },
        reasons.map((r) => el('li', { lang }, el('span', { text: r }))),
      ),
    ));
  }
  return root;
}

/** Change a mounted banner's state. Writes the word with the class, always. */
export function setVerdict(node, verdict, { word, detail } = {}) {
  const def = VERDICTS[verdict];
  if (!def) throw new TypeError(`setVerdict: unknown verdict "${verdict}"`);
  node.dataset.verdict = verdict;
  const g = node.querySelector('.lg-verdict__glyph');
  if (g) g.replaceChildren(glyph(def.glyph, { dot: def.dot }));
  const w = node.querySelector('.lg-verdict__word');
  if (w) w.textContent = word ?? def.defaultWord;
  const d = node.querySelector('.lg-verdict__detail');
  if (d && detail !== undefined) d.textContent = detail;
  return node;
}


/* ==========================================================================
   4  DEADLINE CARD   (Mailroom)

   Urgency is computed once, here, and expressed on four channels at the same
   time so no caller can accidentally ship three of them.

   The bands. 7 days is the first band because a US agency response window is
   typically 21 or 30 days and the last week is when a letter still in a pile
   becomes a missed deadline; 21 days is the second because that is a CP14's
   whole window, so "three weeks out" is genuinely a different situation from
   "next month". These are product judgements, and they are overridable via
   `bands` rather than being buried.
   ========================================================================== */

export const URGENCY_BANDS = Object.freeze([
  { key: 'past',   maxDays: -1,       tone: 'critical', pips: 5 },
  { key: 'today',  maxDays: 0,        tone: 'critical', pips: 5 },
  { key: 'urgent', maxDays: 7,        tone: 'critical', pips: 4 },
  { key: 'soon',   maxDays: 21,       tone: 'caution',  pips: 3 },
  { key: 'ok',     maxDays: 60,       tone: 'good',     pips: 2 },
  { key: 'ok',     maxDays: Infinity, tone: 'good',     pips: 1 },
]);

export const DEADLINE_STRINGS = Object.freeze({
  overdue: (n) => (n === 1 ? '1 day overdue' : `${n} days overdue`),
  today:   () => 'Due today',
  left:    (n) => (n === 1 ? '1 day left' : `${n} days left`),
  unknown: () => 'No deadline found',
  kicker:  'Respond by',
  noticeDate: 'Notice date',
  allowed: 'Time allowed',
  rule: 'Rule',
  deadline: 'Deadline',
  days: (n) => (n === 1 ? '1 day' : `${n} days`),
  meter: (pips, of, label) => `Urgency ${pips} of ${of}. ${label}.`,
});

/**
 * Classify a deadline. Returns everything the four channels need, so the
 * renderer has no arithmetic of its own.
 */
export function urgencyFor(deadline, { now = new Date(), bands = URGENCY_BANDS, strings = DEADLINE_STRINGS } = {}) {
  const dt = toDate(deadline);
  if (!dt) {
    return { key: 'unknown', tone: 'unknown', days: null, pips: 3, pipsOf: 5, label: strings.unknown() };
  }
  const days = daysBetween(now, dt);
  const band = bands.find((b) => days <= b.maxDays) || bands[bands.length - 1];
  const label = days < 0 ? strings.overdue(-days) : days === 0 ? strings.today() : strings.left(days);
  return { key: band.key, tone: band.tone, days, pips: band.pips, pipsOf: 5, label };
}

/**
 * @param {object} spec
 * @param {Date|string|number|null} spec.deadline  null renders the "unknown"
 *        state, which is a real designed state and not an error -- "we could
 *        not compute a deadline" must never look like "there is no deadline".
 * @param {Array<{term:string, value:string, sum?:boolean, prov?:object}>} spec.calc
 *        the arithmetic, shown. Mailroom's trust model is that the user can
 *        check the computation, so this is not optional and not collapsed.
 */
export function createDeadline(spec) {
  const {
    deadline, calc = [], now = new Date(), locale, lang,
    strings = DEADLINE_STRINGS, kicker = strings.kicker,
  } = spec;
  const u = urgencyFor(deadline, { now, strings });
  const dt = toDate(deadline);

  const pips = el('div', {
    class: 'lg-deadline__meter',
    role: 'img',
    'aria-label': strings.meter(u.pips, u.pipsOf, u.label),
  }, Array.from({ length: u.pipsOf }, (_, i) =>
    el('span', { class: 'lg-deadline__pip', dataset: { on: i < u.pips ? '' : false } })));

  const dateNode = dt
    ? el('time', { datetime: dt.toISOString().slice(0, 10), text: fmt.dateLong(dt, locale) })
    : el('span', { text: '—' });

  const root = el('section', {
    class: 'lg-data lg-deadline',
    dataset: { urgency: u.key, tone: u.tone, lgDeadline: '' },
  },
    el('div', { class: 'lg-deadline__top' },
      el('span', { class: 'lg-deadline__kicker', lang, text: kicker }),
      el('span', { class: 'lg-deadline__badge' },
        glyph(u.key === 'past' || u.key === 'today' ? 'bang' : u.key === 'unknown' ? 'question' : 'clock',
              { dot: u.key === 'past' || u.key === 'today' || u.key === 'unknown' }),
        el('span', { lang, text: u.label })),
    ),
    el('p', { class: 'lg-deadline__date tnum' }, dateNode),
    pips,
  );

  if (calc.length) {
    root.appendChild(el('dl', { class: 'lg-deadline__calc' },
      calc.map((row) => el('div', { dataset: { sum: row.sum ? '' : false } },
        el('dt', { lang, text: row.term }),
        el('dd', { class: row.ident ? 'tznum' : 'tnum' },
          el('span', { text: row.value }),
          row.prov ? createProvenance(row.prov) : null),
      )),
    ));
  }
  return root;
}

/** Recompute urgency in place -- for a card left open across midnight. */
export function refreshDeadline(node, { now = new Date(), strings = DEADLINE_STRINGS } = {}) {
  const time = node.querySelector('.lg-deadline__date time');
  const u = urgencyFor(time ? time.getAttribute('datetime') : null, { now, strings });
  node.dataset.urgency = u.key;
  node.dataset.tone = u.tone;
  const badge = node.querySelector('.lg-deadline__badge span:last-child');
  if (badge) badge.textContent = u.label;
  const meter = node.querySelector('.lg-deadline__meter');
  if (meter) {
    meter.setAttribute('aria-label', strings.meter(u.pips, u.pipsOf, u.label));
    [...meter.children].forEach((p, i) => { if (i < u.pips) p.dataset.on = ''; else delete p.dataset.on; });
  }
  return u;
}


/* ==========================================================================
   5  PROVENANCE CHIP

   Mailroom: fact -> character span in the OCR text.
   Exhibit A: quote -> event id + content hash.

   One component, two shapes, because the question is the same question: where
   did this come from, and can I check it myself?

   The panel is a sibling region rather than a <details>, so a Mailroom card can
   put every field's chip in the card and every field's SPAN in one shared
   drawer underneath -- which is what keeps a six-field card from turning into
   six accordions.
   ========================================================================== */

let provSeq = 0;

/**
 * @param {object} spec
 * @param {string} spec.label      what the chip says, e.g. "Source" or "ev_…"
 * @param {string} [spec.text]     the source text to show
 * @param {[number,number]} [spec.span]  character offsets to mark inside text
 * @param {object} [spec.meta]     key -> value pairs printed above the span.
 *        Values whose key is in IDENT_KEYS render mono with slashed zeros.
 */
export function createProvenance(spec) {
  const { label = 'Source', text = '', span = null, meta = {}, panel = null, icon = 'anchor' } = spec;
  const id = `lg-prov-${++provSeq}`;

  const button = el('button', {
    type: 'button',
    class: 'lg-prov',
    'aria-expanded': 'false',
    'aria-controls': id,
    dataset: { lgProv: '' },
  }, glyph(icon), el('span', { class: 'lg-prov__label', text: label }));
  button.querySelector('svg').setAttribute('class', 'lg-prov__icon');

  const region = panel || createProvenancePanel({ id, text, span, meta });
  region.id = id;

  button.addEventListener('click', () => toggleProvenance(button));
  return el('span', { class: 'lg-prov-wrap' }, button, region);
}

const IDENT_KEYS = new Set(['event', 'event_id', 'ev', 'hash', 'content_hash', 'case', 'notice', 'thread', 'id']);

export function createProvenancePanel({ id, text = '', span = null, meta = {} } = {}) {
  const metaRow = Object.entries(meta).map(([k, v]) =>
    el('span', {},
      el('span', { class: 'lg-ev__k', text: `${k} ` }),
      el(IDENT_KEYS.has(k) ? 'code' : 'span',
        { dataset: { ident: IDENT_KEYS.has(k) ? '' : false }, text: String(v) })));

  const quote = el('p', { class: 'lg-prov-panel__span' });
  if (span && Array.isArray(span) && text) {
    const [a, b] = span;
    quote.append(
      document.createTextNode(text.slice(0, a)),
      el('mark', { text: text.slice(a, b) }),
      document.createTextNode(text.slice(b)),
    );
  } else {
    quote.textContent = text;
  }

  return el('div', { class: 'lg-prov-panel', id, role: 'region', 'aria-label': 'Source' },
    el('div', {}, el('div', { class: 'lg-prov-panel__inner' },
      metaRow.length ? el('div', { class: 'lg-prov-panel__meta' }, metaRow) : null,
      quote)));
}

export function toggleProvenance(button, force) {
  const panel = document.getElementById(button.getAttribute('aria-controls'));
  const open = force === undefined ? button.getAttribute('aria-expanded') !== 'true' : !!force;
  button.setAttribute('aria-expanded', String(open));
  if (!panel) return open;
  if (open) panel.dataset.open = ''; else delete panel.dataset.open;
  return open;
}

/** Wire up declarative chips that were rendered server-side or by a template. */
export function initProvenance(root = document) {
  for (const b of root.querySelectorAll('button.lg-prov[aria-controls]:not([data-lg-wired])')) {
    b.dataset.lgWired = '';
    b.addEventListener('click', () => toggleProvenance(b));
  }
}


/* ==========================================================================
   6  CONFIDENCE INTERVAL

   Geometry only: four percentages against a shared domain. The caller owns the
   domain, because two tiles side by side that silently use different domains
   are a lie told with correct arithmetic.
   ========================================================================== */

/**
 * @param {object} spec  {lo, hi, point, min, max, zero}
 * @returns {{'--lg-lo':string,'--lg-hi':string,'--lg-pt':string,'--lg-zero':string}}
 */
export function ciGeometry({ lo, hi, point, min, max, zero = 0 }) {
  if (lo === undefined || hi === undefined) {
    throw new TypeError('ciGeometry: an interval needs both lo and hi');
  }
  const pt = point === undefined ? (lo + hi) / 2 : point;
  return {
    '--lg-lo': pct(norm(Math.min(lo, hi), min, max)),
    '--lg-hi': pct(norm(Math.max(lo, hi), min, max)),
    '--lg-pt': pct(norm(pt, min, max)),
    '--lg-zero': pct(norm(zero, min, max)),
  };
}

/**
 * Build the interval graphic. role="img" with a full label, because the parts
 * are decorative individually and only mean something together.
 */
export function createCI(spec) {
  const { inline = false, digits = 2, colour = null, label } = spec;
  const vars = ciGeometry(spec);
  const node = el('span', {
    class: `lg-ci${inline ? ' lg-ci--inline' : ' lg-ci--block'}`,
    role: 'img',
    'aria-label': label || `95% confidence interval ${fmt.interval(spec.lo, spec.hi, digits)}, point estimate ${fmt.num(spec.point ?? (spec.lo + spec.hi) / 2, digits)}`,
    vars,
  },
    el('span', { class: 'lg-ci__axis' }),
    el('span', { class: 'lg-ci__zero' }),
    el('span', { class: 'lg-ci__band' }),
    el('span', { class: 'lg-ci__whisk' }),
    el('span', { class: 'lg-ci__cap lg-ci__cap--lo' }),
    el('span', { class: 'lg-ci__cap lg-ci__cap--hi' }),
    el('span', { class: 'lg-ci__pt' }),
  );
  if (colour) node.style.setProperty('--lg-ci-colour', colour);
  return node;
}

export function updateCI(node, spec) {
  const vars = ciGeometry(spec);
  for (const [k, v] of Object.entries(vars)) node.style.setProperty(k, v);
  return node;
}


/* ==========================================================================
   7  STAT TILE

   The invariant: no interval, no tile. Not a warning -- a throw.
   ========================================================================== */

/**
 * @param {object} spec
 * @param {string} spec.label
 * @param {number|string} spec.value
 * @param {object} spec.ci  {lo, hi, min, max, zero} -- REQUIRED
 */
export function createStatTile(spec) {
  const {
    label, value, unit, ci, tone = null, sig = null, note, digits = 2,
    size = '', signed = false, ciLabel = '95% CI',
  } = spec;

  if (!ci || ci.lo === undefined || ci.hi === undefined) {
    throw new TypeError(
      `createStatTile("${label}"): a point estimate with no interval is a bug ` +
      `(DESIGN.md 10.3). Pass ci: {lo, hi, min, max}.`);
  }

  const numeric = typeof value === 'number';
  const shown = typeof value === 'string' ? value
    : signed ? fmt.signed(value, digits) : fmt.num(value, digits);

  const tile = el('div', {
    class: `lg-data lg-stat${size ? ` lg-stat--${size}` : ''}`,
    dataset: { tone: tone || false, sig: sig === null ? false : (sig ? '1' : '0') },
  },
    el('div', { class: 'lg-stat__label', text: label }),
    el('div', { class: 'lg-stat__row' },
      tone ? el('span', { class: 'lg-stat__tone' }) : null,
      el('span', { class: 'lg-stat__value tnum', text: shown }),
      unit ? el('span', { class: 'lg-stat__unit', text: unit }) : null,
    ),
    createCI({ ...ci, point: ci.point ?? (numeric ? value : undefined), digits }),
    el('div', { class: 'lg-stat__ciline tnum', text: `${ciLabel} ${fmt.interval(ci.lo, ci.hi, digits)}` }),
    note ? el('div', { class: 'lg-stat__note', text: note }) : null,
  );
  return tile;
}

/** Patch a mounted tile without rebuilding it -- used by the live calibration
    readout, where the value changes on every label the user commits. */
export function updateStatTile(node, patch = {}) {
  const { value, ci, tone, sig, note, digits = 2, signed = false } = patch;
  if (value !== undefined) {
    const v = node.querySelector('.lg-stat__value');
    if (v) v.textContent = typeof value === 'string' ? value : signed ? fmt.signed(value, digits) : fmt.num(value, digits);
  }
  if (ci) {
    const c = node.querySelector('.lg-ci');
    if (c) updateCI(c, { ...ci, point: ci.point ?? (typeof value === 'number' ? value : undefined) });
    const line = node.querySelector('.lg-stat__ciline');
    if (line) line.textContent = line.textContent.replace(/(CI).*$/, `$1 ${fmt.interval(ci.lo, ci.hi, digits)}`);
  }
  if (tone !== undefined) node.dataset.tone = tone;
  if (sig !== undefined) node.dataset.sig = sig ? '1' : '0';
  if (note !== undefined) {
    const n = node.querySelector('.lg-stat__note');
    if (n) n.textContent = note;
  }
  return node;
}


/* ==========================================================================
   8  PRECISION / RECALL CURVE   (Exhibit A)

   The calibration screen's whole feedback loop. The user hand-labels a message,
   the estimates move, and the operating point slides along the curve. If this
   component is slow, imprecise, or unreadable, forty labels is an hour wasted.

   WHAT IS SVG AND WHAT IS NOT
   Geometry is SVG; type and controls are HTML over it. The reasons are in the
   css/data.css section 6 comment. The consequence for this file: the only
   numbers written into the SVG are path coordinates in a 0..1000 viewBox, and
   every label, tick and readout is a DOM node that inherits the type ramp.

   INTERACTION
   - Pointer: press anywhere in the plot to jump the threshold there, then drag.
     One delegated handler on the plot; the handle needs none of its own.
     Pointer capture on the plot, so a drag that leaves the box still tracks.
   - Keyboard: the handle is role="slider". Arrows step 0.01, shift-arrows and
     PageUp/PageDown step 0.05 and 0.10, Home/End go to the ends. aria-valuetext
     carries the operating point in words, because "0.62" alone tells a screen
     reader user nothing about what it bought them.
   - Announcements are debounced and land on the commit, not on every frame of
     a drag; a live region that fires sixty times a second is a denial of
     service on a screen reader.
   ========================================================================== */

const VB = 1000;                     // viewBox is 0 0 1000 1000, square units
const X = (t) => (clamp(t) * VB).toFixed(2);
const Y = (v) => ((1 - clamp(v)) * VB).toFixed(2);

/** A polyline through the series. */
function linePath(points, key) {
  return points.map((p, i) => `${i ? 'L' : 'M'}${X(p.t)} ${Y(p[key])}`).join(' ');
}
/** A closed band: out along hi, back along lo. */
function bandPath(points, loKey, hiKey) {
  const up = points.map((p, i) => `${i ? 'L' : 'M'}${X(p.t)} ${Y(p[hiKey])}`).join(' ');
  const down = [...points].reverse().map((p) => `L${X(p.t)} ${Y(p[loKey])}`).join(' ');
  return `${up} ${down} Z`;
}

/** Linear interpolation of every numeric field at threshold t. */
export function interpolateAt(points, t) {
  if (!points.length) return null;
  const tt = clamp(t);
  if (tt <= points[0].t) return { ...points[0], t: tt };
  if (tt >= points[points.length - 1].t) return { ...points[points.length - 1], t: tt };
  let i = 1;
  while (i < points.length && points[i].t < tt) i += 1;
  const a = points[i - 1];
  const b = points[i];
  const f = b.t === a.t ? 0 : (tt - a.t) / (b.t - a.t);
  const out = { t: tt };
  for (const k of Object.keys(a)) {
    if (k === 't') continue;
    out[k] = typeof a[k] === 'number' && typeof b[k] === 'number' ? a[k] + (b[k] - a[k]) * f : a[k];
  }
  return out;
}

/**
 * Exhibit A's per-row threshold state (DESIGN.md 10.2): three channels --
 * a semantic tone, the numeric score, and the row's position on the curve.
 * This returns the first; the caller is expected to print the other two, and
 * the returned object carries the word so it cannot print the colour alone.
 */
export function thresholdState(score, threshold, { margin = 0.08 } = {}) {
  const d = score - threshold;
  if (d >= margin) return { tone: 'good', word: 'above threshold', distance: d };
  if (d <= -margin) return { tone: 'critical', word: 'below threshold', distance: d };
  return { tone: 'caution', word: 'near threshold', distance: d };
}

export class PRCurve {
  /**
   * @param {object} spec
   * @param {Array} spec.points  [{t, precision, recall, precisionLo, precisionHi,
   *                               recallLo, recallHi}] sorted by t ascending
   * @param {number} [spec.threshold]
   * @param {string} [spec.title] [spec.sub]
   * @param {number} [spec.labelled] [spec.total]  drives the progress sentence
   * @param {(state)=>void} [spec.onChange]
   */
  constructor(spec = {}) {
    const {
      points = [], threshold = 0.5, title = 'Calibration',
      sub = '', labelled = null, total = null, onChange = null,
      xTitle = 'Score threshold', yTitle = 'Rate',
      names = { precision: 'Precision', recall: 'Recall' },
    } = spec;

    this.points = normalisePoints(points);
    this._t = clamp(threshold);
    this.onChange = onChange;
    this.names = names;
    this._dragging = false;
    this._announce = debounce((text) => { if (this.live) this.live.textContent = text; }, 350);

    /* ---- DOM ---------------------------------------------------------- */
    this.paths = {
      bandR: svg('path', { class: 'lg-prc__band lg-prc__band--recall' }),
      bandP: svg('path', { class: 'lg-prc__band lg-prc__band--precision' }),
      edgeR: svg('path', { class: 'lg-prc__edge lg-prc__edge--recall' }),
      edgeP: svg('path', { class: 'lg-prc__edge lg-prc__edge--precision' }),
      lineR: svg('path', { class: 'lg-prc__line lg-prc__line--recall' }),
      lineP: svg('path', { class: 'lg-prc__line lg-prc__line--precision' }),
    };
    const grid = svg('g', { class: 'lg-prc__grid' });
    for (const v of [0.25, 0.5, 0.75]) {
      grid.appendChild(svg('line', { x1: 0, x2: VB, y1: Y(v), y2: Y(v), 'data-major': v === 0.5 ? '' : null }));
    }
    for (const t of [0.25, 0.5, 0.75]) {
      grid.appendChild(svg('line', { y1: 0, y2: VB, x1: X(t), x2: X(t) }));
    }

    this.svg = svg('svg', {
      class: 'lg-prc__svg', viewBox: `0 0 ${VB} ${VB}`,
      preserveAspectRatio: 'none', 'aria-hidden': 'true', focusable: 'false',
    }, grid, this.paths.bandR, this.paths.bandP, this.paths.edgeR, this.paths.edgeP,
       this.paths.lineR, this.paths.lineP);

    this.dotR = el('span', { class: 'lg-prc__dot lg-prc__dot--recall' });
    this.dotP = el('span', { class: 'lg-prc__dot lg-prc__dot--precision' });

    this.knob = el('span', { class: 'lg-prc__knob' });
    this.handle = el('button', {
      type: 'button', class: 'lg-prc__handle',
      role: 'slider', tabindex: 0,
      'aria-label': `${xTitle}`,
      'aria-valuemin': '0', 'aria-valuemax': '1', 'aria-valuenow': String(this._t),
      'aria-orientation': 'horizontal',
    }, this.knob);

    this.plot = el('div', { class: 'lg-prc__plot' }, this.svg, this.dotR, this.dotP, this.handle);

    this.labelR = endLabel('recall', names.recall);
    this.labelP = endLabel('precision', names.precision);

    /* Every tick and every end label is absolutely positioned, so its column
       would otherwise collapse to zero width and the contents would spill onto
       the neighbour. One static hidden copy of the widest string gives the
       column a real width that re-measures itself at any type scale -- no
       JavaScript measurement, no magic number. */
    const yTicks = el('div', { class: 'lg-prc__ticks lg-prc__ticks--y' },
      el('span', { class: 'lg-prc__sizer', 'aria-hidden': 'true', text: '0.00' }),
      [0, 0.25, 0.5, 0.75, 1].map((v) =>
        el('span', { class: 'lg-prc__tick', vars: { '--lg-v': pct(v) }, text: v.toFixed(2) })));
    const xTicks = el('div', { class: 'lg-prc__ticks lg-prc__ticks--x' },
      [0, 0.25, 0.5, 0.75, 1].map((t) =>
        el('span', { class: 'lg-prc__tick', vars: { '--lg-t': pct(t) }, text: t.toFixed(2) })));
    const widest = [names.precision, names.recall].reduce((a, b) => (b.length > a.length ? b : a));
    const labelSizer = el('span', { class: 'lg-prc__sizer', 'aria-hidden': 'true', text: `${widest} 0.00` });

    this.readout = el('div', { class: 'lg-prc__readout' });
    /* The threshold tile does NOT get a confidence interval. It is a value the
       user chose, not a value we estimated, and drawing a band around it would
       claim an uncertainty that does not exist. It gets its position on the
       range instead -- same tile shape, no borrowed grammar. */
    this.threshValue = el('span', { class: 'lg-stat__value tnum', text: this._t.toFixed(2) });
    this.railFill = el('span', { class: 'lg-prc__railfill' });
    this.railMark = el('span', { class: 'lg-prc__railmark' });
    this.tiles = {
      threshold: el('div', { class: 'lg-data lg-stat lg-stat--sm' },
        el('div', { class: 'lg-stat__label', text: xTitle }),
        el('div', { class: 'lg-stat__row' }, this.threshValue),
        el('div', { class: 'lg-prc__rail', 'aria-hidden': 'true' }, this.railFill, this.railMark),
        el('div', { class: 'lg-prc__posends', 'aria-hidden': 'true' },
          el('span', { text: '0.00' }), el('span', { text: '1.00' })),
        el('div', { class: 'lg-stat__note', text: 'drag the handle or use the arrow keys' }),
      ),
      precision: null, recall: null,
    };
    const now = interpolateAt(this.points, this._t) || { precision: 0, recall: 0 };
    this.tiles.precision = createStatTile({
      label: names.precision, value: now.precision, size: 'sm', digits: 2, tone: 'accent',
      ci: ciOf(now, 'precision'), ciLabel: '95% CI',
    });
    this.tiles.recall = createStatTile({
      label: names.recall, value: now.recall, size: 'sm', digits: 2, tone: 'good',
      ci: ciOf(now, 'recall'), ciLabel: '95% CI',
    });
    this.readout.append(this.tiles.threshold, this.tiles.precision, this.tiles.recall);

    this.live = el('p', { class: 'lg-sr-only', 'aria-live': 'polite', 'aria-atomic': 'true' });

    this.table = el('div');
    this.alt = el('details', { class: 'lg-alt' },
      el('summary', {}, el('span', { text: 'Show the numbers' })), this.table);

    const progress = labelled !== null && total !== null
      ? `${labelled} of ${total} messages labelled.` : '';

    this.el = el('figure', {
      class: 'lg-data lg-figure lg-prc', dataset: { lgPrc: '' },
    },
      el('figcaption', { class: 'lg-figure__cap' },
        el('h3', { class: 'lg-figure__title', text: title }),
        el('p', { class: 'lg-figure__sub', text: [sub, progress].filter(Boolean).join(' ') }),
      ),
      this.readout,
      el('div', { class: 'lg-prc__chart' },
        el('span', { class: 'lg-prc__ytitle', text: yTitle }),
        yTicks, this.plot,
        el('div', { class: 'lg-prc__labels' }, labelSizer, this.labelR.el, this.labelP.el),
        xTicks,
        el('span', { class: 'lg-prc__xtitle', text: xTitle }),
      ),
      this.alt,
      this.live,
    );

    this._bind();
    this.setPoints(this.points, { silent: true });
    this.setThreshold(this._t, { silent: true, announce: false });
  }

  get threshold() { return this._t; }
  set threshold(v) { this.setThreshold(v); }

  /** Current operating point, interpolated. */
  get operatingPoint() { return interpolateAt(this.points, this._t); }

  setPoints(points, { silent = false } = {}) {
    this.points = normalisePoints(points);
    const p = this.points;
    this.paths.lineR.setAttribute('d', linePath(p, 'recall'));
    this.paths.lineP.setAttribute('d', linePath(p, 'precision'));
    const hasR = p.some((q) => q.recallLo !== undefined);
    const hasP = p.some((q) => q.precisionLo !== undefined);
    setBand(this.paths.bandR, this.paths.edgeR, hasR ? p : null, 'recallLo', 'recallHi');
    setBand(this.paths.bandP, this.paths.edgeP, hasP ? p : null, 'precisionLo', 'precisionHi');
    this._buildTable();
    if (!silent) this.setThreshold(this._t);
    return this;
  }

  setThreshold(t, { silent = false, announce = true } = {}) {
    const next = clamp(roundTo(t, 1e-4));
    this._t = next;
    const now = interpolateAt(this.points, next) || { precision: 0, recall: 0 };

    this.handle.style.setProperty('--lg-t', pct(next));
    this.handle.setAttribute('aria-valuenow', next.toFixed(2));
    const words =
      `${this.names.precision} ${now.precision.toFixed(2)}, ` +
      `${this.names.recall} ${now.recall.toFixed(2)}, at threshold ${next.toFixed(2)}`;
    this.handle.setAttribute('aria-valuetext', words);

    this.dotP.style.setProperty('--lg-t', pct(next));
    this.dotP.style.setProperty('--lg-v', pct(now.precision));
    this.dotR.style.setProperty('--lg-t', pct(next));
    this.dotR.style.setProperty('--lg-v', pct(now.recall));

    this.threshValue.textContent = next.toFixed(2);
    this.railFill.style.setProperty('--lg-t', pct(next));
    this.railMark.style.setProperty('--lg-t', pct(next));
    updateStatTile(this.tiles.precision, { value: now.precision, ci: ciOf(now, 'precision') });
    updateStatTile(this.tiles.recall, { value: now.recall, ci: ciOf(now, 'recall') });

    this._placeEndLabels();
    this._markTableRow(next);

    if (announce) this._announce(words);
    if (!silent && this.onChange) this.onChange({ threshold: next, ...now });
    return this;
  }

  /* ---- end labels ------------------------------------------------------
     The two labels are pushed apart when the series end within 0.12 of each
     other. Done in data space rather than by measuring text, so it is stable
     across type scales and does not force a layout during a drag. */
  _placeEndLabels() {
    const last = this.points[this.points.length - 1] || { precision: 1, recall: 0 };
    let p = clamp(last.precision, 0.03, 0.97);
    let r = clamp(last.recall, 0.03, 0.97);
    const gap = 0.12;
    if (Math.abs(p - r) < gap) {
      const mid = (p + r) / 2;
      if (p >= r) { p = clamp(mid + gap / 2, 0.03, 0.97); r = clamp(mid - gap / 2, 0.03, 0.97); }
      else { r = clamp(mid + gap / 2, 0.03, 0.97); p = clamp(mid - gap / 2, 0.03, 0.97); }
    }
    this.labelP.place(p, last.precision);
    this.labelR.place(r, last.recall);
  }

  /* ---- interaction ---------------------------------------------------- */
  _bind() {
    const fromEvent = (e) => {
      const r = this.plot.getBoundingClientRect();
      if (!r.width) return this._t;
      const raw = (e.clientX - r.left) / r.width;
      return clamp(document.dir === 'rtl' || getComputedStyle(this.plot).direction === 'rtl' ? 1 - raw : raw);
    };

    const move = frameWriter((e) => { if (this._dragging) this.setThreshold(fromEvent(e), { announce: false }); });

    this.plot.addEventListener('pointerdown', (e) => {
      if (e.button !== undefined && e.button !== 0) return;
      this._dragging = true;
      this.el.dataset.dragging = '';
      try { this.plot.setPointerCapture(e.pointerId); } catch { /* mouse without capture support */ }
      this.setThreshold(fromEvent(e), { announce: false });
      this.handle.focus({ preventScroll: true });
      e.preventDefault();
    });
    this.plot.addEventListener('pointermove', (e) => { if (this._dragging) move(e); });
    const end = (e) => {
      if (!this._dragging) return;
      this._dragging = false;
      delete this.el.dataset.dragging;
      try { this.plot.releasePointerCapture(e.pointerId); } catch { /* already released */ }
      this.setThreshold(this._t);       // the commit is what gets announced
    };
    this.plot.addEventListener('pointerup', end);
    this.plot.addEventListener('pointercancel', end);

    this.handle.addEventListener('keydown', (e) => {
      const fine = 0.01, coarse = 0.05, page = 0.1;
      const step = e.shiftKey ? coarse : fine;
      let next = null;
      switch (e.key) {
        case 'ArrowLeft': case 'ArrowDown':  next = this._t - step; break;
        case 'ArrowRight': case 'ArrowUp':   next = this._t + step; break;
        case 'PageDown':                     next = this._t - page; break;
        case 'PageUp':                       next = this._t + page; break;
        case 'Home':                         next = 0; break;
        case 'End':                          next = 1; break;
        default: return;
      }
      e.preventDefault();
      this.setThreshold(roundTo(next, step >= coarse ? 0.01 : 0.01));
    });
    // A click on the handle must not re-fire the plot's jump handler.
    this.handle.addEventListener('click', (e) => e.preventDefault());
  }

  /* ---- the text alternative -------------------------------------------
     Built from the same array that drew the curve, in the same call. There is
     no code path that produces the picture without the numbers. Sampled to at
     most 21 rows: a 200-point table is not an alternative, it is a wall. */
  _buildTable() {
    const p = this.points;
    const stride = Math.max(1, Math.ceil(p.length / 21));
    const rows = p.filter((_, i) => i % stride === 0 || i === p.length - 1);
    const body = el('tbody', {}, rows.map((q) => el('tr', { dataset: { t: q.t.toFixed(4) } },
      el('th', { scope: 'row', 'data-num': '', text: q.t.toFixed(2) }),
      el('td', { 'data-num': '', text: ciCell(q, 'precision') }),
      el('td', { 'data-num': '', text: ciCell(q, 'recall') }),
    )));
    this.table.replaceChildren(el('table', { class: 'lg-table' },
      el('caption', { text: `${this.names.precision} and ${this.names.recall} at each score threshold. The current operating point is marked.` }),
      el('thead', {}, el('tr', {},
        el('th', { scope: 'col', text: 'Threshold' }),
        el('th', { scope: 'col', text: this.names.precision }),
        el('th', { scope: 'col', text: this.names.recall }))),
      body));
    this._markTableRow(this._t);
  }

  _markTableRow(t) {
    const rows = this.table.querySelectorAll('tbody tr');
    let best = null, bestD = Infinity;
    for (const r of rows) {
      const d = Math.abs(Number(r.dataset.t) - t);
      if (d < bestD) { bestD = d; best = r; }
      r.removeAttribute('aria-current');
    }
    if (best) best.setAttribute('aria-current', 'true');
  }

  destroy() { this.el.remove(); }
}

function endLabel(kind, name) {
  const value = el('span', { class: 'tnum' });
  const node = el('span', { class: `lg-prc__endlabel lg-prc__endlabel--${kind}` },
    el('span', { class: 'lg-prc__stub' }),
    el('span', { text: name }),
    value);
  return {
    el: node,
    place(shownV, realV) {
      node.style.setProperty('--lg-v', pct(shownV));
      value.textContent = realV === undefined ? '' : realV.toFixed(2);
    },
  };
}

function ciOf(point, key) {
  const lo = point[`${key}Lo`];
  const hi = point[`${key}Hi`];
  return {
    lo: lo === undefined ? point[key] : lo,
    hi: hi === undefined ? point[key] : hi,
    point: point[key], min: 0, max: 1, zero: 0,
  };
}

function ciCell(q, key) {
  const lo = q[`${key}Lo`], hi = q[`${key}Hi`];
  return lo === undefined ? q[key].toFixed(2) : `${q[key].toFixed(2)} [${lo.toFixed(2)}, ${hi.toFixed(2)}]`;
}

function setBand(bandNode, edgeNode, points, loKey, hiKey) {
  if (!points) { bandNode.removeAttribute('d'); edgeNode.removeAttribute('d'); return; }
  bandNode.setAttribute('d', bandPath(points, loKey, hiKey));
  edgeNode.setAttribute('d', `${linePath(points, hiKey)} ${linePath(points, loKey)}`);
}

function normalisePoints(points) {
  const p = [...points].filter((q) => q && typeof q.t === 'number').sort((a, b) => a.t - b.t);
  if (!p.length) return [{ t: 0, precision: 0, recall: 0 }, { t: 1, precision: 0, recall: 0 }];
  return p;
}

const roundTo = (v, step) => Math.round(v / step) * step;

function debounce(fn, ms) {
  let id = 0;
  return (...args) => { clearTimeout(id); id = setTimeout(() => fn(...args), ms); };
}


/* ==========================================================================
   9  TIMELINE / INCIDENT CLUSTERS   (Exhibit A)

   The part that matters is the gaps. DESIGN.md 10.2: "Coverage gaps must not
   read as zero." A timeline that draws only what it has is claiming
   completeness it does not have, and in a legal dispute that claim is the
   dangerous one -- opposing counsel does not need to disprove your evidence if
   they can show you did not know what you were missing.

   So gaps are first-class input, they are rendered as holes punched through
   the rail, they carry the words "no data in any source", and they appear in
   the data table as their own rows.
   ========================================================================== */

export const TIMELINE_STRINGS = Object.freeze({
  gap: (days) => `${days} days · no data in any source`,
  gapLong: (days, a, b) => `Coverage gap of ${days} days, ${a} to ${b}. No data in any source.`,
  cluster: (n, label, a, b) => `${label}: ${n} ${n === 1 ? 'event' : 'events'}, ${a} to ${b}`,
});

export class Timeline {
  /**
   * @param {object} spec
   * @param {Date|string} spec.start  domain start
   * @param {Date|string} spec.end    domain end
   * @param {Array<{id,label,start,end,count,tone}>} spec.clusters
   * @param {Array<{start,end,label?}>} spec.gaps
   * @param {(cluster|null)=>void} [spec.onSelect]
   */
  constructor(spec = {}) {
    const {
      start, end, clusters = [], gaps = [], title = 'Incident timeline', sub = '',
      onSelect = null, locale, strings = TIMELINE_STRINGS,
    } = spec;

    this.t0 = toDate(start) || new Date();
    this.t1 = toDate(end) || new Date();
    this.span = Math.max(1, this.t1 - this.t0);
    this.strings = strings;
    this.locale = locale;
    this.onSelect = onSelect;
    this.selected = null;

    this.gaps = gaps.map((g) => ({ ...g, a: toDate(g.start), b: toDate(g.end) }))
      .filter((g) => g.a && g.b);
    this.clusters = clusters
      .map((c, i) => ({ tone: 'accent', ...c, id: c.id ?? `c${i}`, a: toDate(c.start), b: toDate(c.end) }))
      .filter((c) => c.a && c.b)
      .sort((x, y) => x.a - y.a);

    this.track = el('div', {
      class: 'lg-tl__track', role: 'group', 'aria-label': title,
      vars: { '--lg-tl-lanes': 1 },
    }, el('div', { class: 'lg-tl__rail' }));

    for (const g of this.gaps) {
      const days = Math.max(1, daysBetween(g.a, g.b));
      g.node = el('div', {
        class: 'lg-tl__gap',
        vars: { '--lg-a': pct(this._f(g.a)), '--lg-b': pct(this._f(g.b)) },
        role: 'img',
        'aria-label': g.label || strings.gapLong(days, fmt.date(g.a, locale), fmt.date(g.b, locale)),
      });
      // The label is a sibling, not a child: it has to be free to be wider
      // than the hole. The hole carries the accessible name, so the label is
      // decorative to a screen reader and would otherwise be read twice.
      g.days = days;
      g.labelNode = el('span', {
        class: 'lg-tl__gaplabel', 'aria-hidden': 'true',
        vars: { '--lg-x': '0px' },
        text: g.short || strings.gap(days),
      });
      this.track.append(g.node, g.labelNode);
    }

    for (const c of this.clusters) {
      const a = pct(this._f(c.a));
      const b = pct(this._f(c.b));
      const name = strings.cluster(c.count ?? 0, c.label, fmt.date(c.a, locale), fmt.date(c.b, locale));

      // 1. the true extent, on the rail. Encodes time and nothing else.
      c.span = el('span', { class: 'lg-tl__span', dataset: { tone: c.tone },
        'aria-hidden': 'true', vars: { '--lg-a': a, '--lg-b': b } });
      // 2. the anchor. Stays at the true start even when the callout slides.
      c.stem = el('span', { class: 'lg-tl__stem', dataset: { tone: c.tone },
        'aria-hidden': 'true', vars: { '--lg-a': a, '--lg-lane': 0 } });
      // 3. the callout, sized to its content.
      const node = el('button', {
        type: 'button', class: 'lg-tl__cluster',
        dataset: { tone: c.tone, id: c.id },
        'aria-pressed': 'false',
        'aria-label': name,
        vars: { '--lg-a': a, '--lg-b': b, '--lg-lane': 0, '--lg-x': '0px' },
      },
        el('span', { class: 'lg-tl__count tnum', text: String(c.count ?? 0) }),
        el('span', { class: 'lg-tl__clabel', text: c.label }));
      node.addEventListener('click', () => this.select(this.selected === c.id ? null : c.id));
      c.node = node;
      this.track.append(c.span, c.stem, node);
    }

    this.axis = el('div', { class: 'lg-tl__axis', 'aria-hidden': 'true' },
      niceTicks(this.t0, this.t1).map((tk) =>
        el('span', { class: 'lg-tl__tick', vars: { '--lg-a': pct(this._f(tk.at)) }, text: tk.label })));

    this.el = el('figure', {
      class: 'lg-data lg-figure lg-tl',
      dataset: { lgTimeline: '', gaps: this.gaps.length ? '' : false },
    },
      el('figcaption', { class: 'lg-figure__cap' },
        el('h3', { class: 'lg-figure__title', text: title }),
        el('p', { class: 'lg-figure__sub', text: sub })),
      el('div', {}, this.track, this.axis),
      el('details', { class: 'lg-alt' },
        el('summary', {}, el('span', { text: 'Show the events and the gaps' })),
        this._table()),
    );

    this._observe();
  }

  _f(d) { return clamp((d - this.t0) / this.span); }

  select(id) {
    this.selected = id;
    for (const c of this.clusters) c.node.setAttribute('aria-pressed', String(c.id === id));
    if (this.onSelect) this.onSelect(id ? this.clusters.find((c) => c.id === id) || null : null);
    return this;
  }

  /* A gap narrower than its label is worse than a gap with no label: a
     truncated word inside a six-pixel column reads as a rendering bug. Below
     the threshold the hatch and the aria-label carry it, and the data table
     carries the rest. Measured, not guessed, and re-measured on resize. */
  /* Narrowness is measured, not guessed, and re-measured on resize. Both the
     gap label and the cluster label are all-or-nothing: a truncated word in a
     six-pixel column reads as a rendering bug, and "127 days . no data" cut to
     "127 d..." is worse than no label at all, because the number it leaves
     behind is wrong. Below the threshold the hatch, the count and the
     accessible name carry the meaning, and the data table carries the rest. */
  _observe() {
    this._lastW = -1;
    const check = () => this._layout();
    if (typeof ResizeObserver !== 'undefined') {
      this._ro = new ResizeObserver(check);
      this._ro.observe(this.track);
    }
    check();
  }

  /**
   * Pack the callouts into lanes from their MEASURED widths, and clamp the
   * ones near the right edge back inside the track.
   *
   * Measured rather than estimated because a callout's width depends on the
   * label, the type scale, the root font size and the resolved system font --
   * four things a stylesheet cannot know and a magic number would get wrong
   * for at least one of them.
   *
   * Guarded against the obvious ResizeObserver loop: writing --lg-tl-lanes
   * changes the track's HEIGHT, which fires the observer again. The width is
   * what this layout depends on, so an unchanged width is an early return.
   */
  _layout() {
    const w = this.track.clientWidth;
    if (!w) return;
    if (w === this._lastW) return;
    this._lastW = w;

    const GUTTER = 8;
    const lanes = [];
    for (const c of this.clusters) {
      const wpx = c.node.offsetWidth;
      const x = Math.max(0, Math.min(this._f(c.a) * w, w - wpx));
      let lane = 0;
      while (lanes[lane] !== undefined && lanes[lane] > x) lane += 1;
      lanes[lane] = x + wpx + GUTTER;
      c.lane = lane;
      c.node.style.setProperty('--lg-x', `${x.toFixed(1)}px`);
      c.node.style.setProperty('--lg-lane', String(lane));
      c.stem.style.setProperty('--lg-lane', String(lane));
    }
    this.track.style.setProperty('--lg-tl-lanes', String(Math.max(1, lanes.length)));

    /* Gap callouts: centred on the hole, clamped inside the track, and stood
       down only when two of them would actually collide. Measured, because a
       label's width depends on the string, the type scale and the resolved
       system font. */
    let placed = -Infinity;
    for (const g of this.gaps) {
      delete g.labelNode.dataset.narrow;
      const lw = g.labelNode.offsetWidth;
      const mid = ((this._f(g.a) + this._f(g.b)) / 2) * w;
      const x = Math.max(0, Math.min(mid - lw / 2, w - lw));
      if (x < placed) { g.labelNode.dataset.narrow = ''; continue; }
      placed = x + lw + GUTTER;
      g.labelNode.style.setProperty('--lg-x', `${x.toFixed(1)}px`);
    }
  }

  _table() {
    const rows = [
      ...this.clusters.map((c) => ({
        kind: 'Events', label: c.label, a: c.a, b: c.b, n: String(c.count ?? 0),
      })),
      ...this.gaps.map((g) => ({
        kind: 'No data',
        // The same sentence the callout carries, plus the span in days -- the
        // table is the version that survives a screen reader and a printer,
        // so it does not get a shorter story than the picture.
        label: g.short || this.strings.gap(g.days),
        a: g.a, b: g.b, n: '—',
      })),
    ].sort((x, y) => x.a - y.a);

    return el('table', { class: 'lg-table' },
      el('caption', { text: 'Every cluster and every coverage gap in the window, in order. A gap is an absence of data in all sources, not a period with no events.' }),
      el('thead', {}, el('tr', {},
        el('th', { scope: 'col', text: 'Kind' }),
        el('th', { scope: 'col', text: 'What' }),
        el('th', { scope: 'col', text: 'From' }),
        el('th', { scope: 'col', text: 'To' }),
        el('th', { scope: 'col', text: 'Count' }))),
      el('tbody', {}, rows.map((r) => el('tr', {},
        el('th', { scope: 'row', text: r.kind }),
        el('td', { text: r.label }),
        el('td', { 'data-num': '', text: fmt.date(r.a, this.locale) }),
        el('td', { 'data-num': '', text: fmt.date(r.b, this.locale) }),
        el('td', { 'data-num': '', text: r.n })))));
  }

  destroy() { if (this._ro) this._ro.disconnect(); this.el.remove(); }
}

/** Ticks on calendar boundaries where the span allows it, evenly spaced where
    it does not. Never more than eight, because a ninth is noise. */
function niceTicks(t0, t1) {
  const days = (t1 - t0) / DAY_MS;
  const out = [];
  const push = (d, label) => { if (d >= t0 && d <= t1) out.push({ at: d, label }); };

  if (days > 730) {
    const y0 = t0.getFullYear(), y1 = t1.getFullYear();
    const stride = Math.max(1, Math.ceil((y1 - y0 + 1) / 8));
    for (let y = y0; y <= y1; y += stride) push(new Date(y, 0, 1), String(y));
  } else if (days > 120) {
    const stride = Math.max(1, Math.ceil(days / 30 / 8));
    const d = new Date(t0.getFullYear(), t0.getMonth(), 1);
    while (d <= t1) {
      push(new Date(d), new Intl.DateTimeFormat(undefined, { month: 'short', year: '2-digit' }).format(d));
      d.setMonth(d.getMonth() + stride);
    }
  } else {
    const n = 5;
    for (let i = 0; i < n; i += 1) {
      const d = new Date(t0.getTime() + ((t1 - t0) * i) / (n - 1));
      push(d, new Intl.DateTimeFormat(undefined, { month: 'short', day: 'numeric' }).format(d));
    }
  }
  if (!out.length) push(t0, fmt.date(t0));
  return out;
}


/* ==========================================================================
   10  EVIDENCE BLOCK

   Five things make it read as evidence rather than as chat; they are listed in
   css/data.css section 8. The one this file is responsible for is the third:
   the text goes in as a text node, never as HTML, and its whitespace is never
   normalised. createEvidence() takes a string and puts it in a text node. It
   does not accept markup, and the marked span is applied by SLICING that
   string at character offsets -- so the bytes on screen are provably the bytes
   that were passed in.
   ========================================================================== */

/**
 * @param {object} spec
 * @param {string} spec.text        the verbatim quote. Whitespace preserved.
 * @param {[number,number]} [spec.mark]  character offsets to highlight
 * @param {Array<[number,number,string]>} [spec.redactions]
 *        offsets to replace with a labelled block. A redaction is a positive
 *        statement that bytes were removed, so it is drawn, not elided.
 * @param {string} [spec.id]        ev_ id, rendered mono with slashed zeros
 * @param {string} [spec.hash]      content hash, same
 * @param {'verified'|'mismatch'|'unchecked'} [spec.hashState]
 */
export function createEvidence(spec) {
  const {
    text = '', mark = null, redactions = [], id, hash, when, source,
    hashState = 'unchecked', mono = false, lang,
    labels = { verbatim: 'Verbatim', hash: 'content_hash', id: 'event' },
  } = spec;

  const quote = el('blockquote', { class: 'lg-ev__quote', lang, cite: source || null });
  for (const part of sliceQuote(text, mark, redactions)) {
    if (part.kind === 'mark') quote.appendChild(el('mark', { text: part.text }));
    else if (part.kind === 'redacted') quote.appendChild(el('span', { dataset: { redacted: '' }, text: part.text }));
    else quote.appendChild(document.createTextNode(part.text));
  }

  const seal = {
    verified:  { tone: 'good',     icon: 'check', word: 'hash verified' },
    mismatch:  { tone: 'critical', icon: 'cross', word: 'HASH MISMATCH' },
    unchecked: { tone: 'unknown',  icon: 'question', word: 'not checked' },
  }[hashState] || { tone: 'unknown', icon: 'question', word: 'not checked' };

  return el('figure', {
    class: `lg-data lg-ev${mono ? ' lg-ev--mono' : ''}`,
    dataset: { tone: seal.tone, lgEvidence: '' },
  },
    el('figcaption', { class: 'lg-ev__head' },
      el('span', { class: 'lg-ev__badge' }, glyph('quote'), el('span', { text: labels.verbatim })),
      id ? el('span', {}, el('span', { class: 'lg-ev__k', text: `${labels.id} ` }),
        el('code', { class: 'lg-ev__id tznum', text: id })) : null,
      when ? el('time', { class: 'lg-ev__time tnum', datetime: toDate(when) ? toDate(when).toISOString() : null,
        text: fmt.date(when, undefined, { day: 'numeric', month: 'short', year: 'numeric', hour: '2-digit', minute: '2-digit' }) }) : null,
      source ? el('span', { class: 'lg-ev__k', text: source }) : null,
    ),
    quote,
    (hash || hashState !== 'unchecked') ? el('div', { class: 'lg-ev__foot' },
      hash ? el('span', {}, el('span', { class: 'lg-ev__k', text: `${labels.hash} ` }),
        el('code', { class: 'lg-ev__hash tznum', title: hash, text: fmt.hash(hash) })) : null,
      el('span', { class: 'lg-ev__seal' }, glyph(seal.icon, { dot: seal.icon === 'question' }),
        el('span', { text: seal.word })),
    ) : null,
  );
}

/** Split a string into plain / marked / redacted runs without ever losing or
    reordering a character. Overlaps resolve in favour of the redaction. */
function sliceQuote(text, mark, redactions) {
  const cuts = [];
  if (mark) cuts.push({ a: mark[0], b: mark[1], kind: 'mark' });
  for (const [a, b, label] of redactions) cuts.push({ a, b, kind: 'redacted', label });
  cuts.sort((x, y) => x.a - y.a || (x.kind === 'redacted' ? -1 : 1));

  const out = [];
  let i = 0;
  for (const c of cuts) {
    const a = Math.max(i, Math.min(c.a, text.length));
    const b = Math.max(a, Math.min(c.b, text.length));
    if (a > i) out.push({ kind: 'plain', text: text.slice(i, a) });
    if (b > a) out.push({ kind: c.kind, text: c.kind === 'redacted' ? (c.label || 'redacted') : text.slice(a, b) });
    i = Math.max(i, b);
  }
  if (i < text.length) out.push({ kind: 'plain', text: text.slice(i) });
  return out;
}


/* ==========================================================================
   11  ABLATION HEATMAP   (Thousand Readers)

   Two things this component must show that a naive heatmap does not:

   1. The FDR correction doing its work. A tool whose selling point is that it
      corrects for multiple comparisons has to show the correction. Sentences
      that fail Benjamini-Hochberg render at the zero step with the nonsig
      hatch REGARDLESS of raw magnitude -- so a sentence with a big raw effect
      and a bad q-value looks like nothing, which is exactly what it is.

   2. That magnitude is not carried by colour alone. The constant-lightness
      chroma ramp is a weak channel by construction (that is the price of
      keeping the prose readable through it), so every cell also gets a bottom
      rule 0/1/2/3px thick in the full-range swatch colour.
   ========================================================================== */

/**
 * Benjamini-Hochberg step-up. Returns, per input index, whether the hypothesis
 * is rejected at level q, plus the adjusted p-value.
 * Written out rather than approximated because the correction is the product's
 * claim, and a claim implemented as "p < 0.05 / n" is a different claim.
 */
export function benjaminiHochberg(pvalues, q = 0.1) {
  const m = pvalues.length;
  if (!m) return [];
  const order = pvalues.map((p, i) => ({ p, i })).sort((a, b) => a.p - b.p);

  // adjusted p, enforced monotone non-decreasing from the largest down
  const adj = new Array(m);
  let running = 1;
  for (let k = m - 1; k >= 0; k -= 1) {
    running = Math.min(running, (order[k].p * m) / (k + 1));
    adj[order[k].i] = Math.min(1, running);
  }
  // largest k with p(k) <= (k/m) q
  let cut = -1;
  for (let k = 0; k < m; k += 1) if (order[k].p <= ((k + 1) / m) * q) cut = k;
  const reject = new Array(m).fill(false);
  for (let k = 0; k <= cut; k += 1) reject[order[k].i] = true;

  return pvalues.map((_, i) => ({ significant: reject[i], q: adj[i] }));
}

/** Map a signed effect onto {bucket, mag}. `scale` is the magnitude that
    saturates the ramp; pass the same scale to every heatmap in a document or
    two paragraphs will disagree about what dark green means. */
export function bucketFor(effect, scale) {
  const s = scale > 0 ? scale : 1;
  const mag = Math.min(3, Math.ceil((Math.abs(effect) / s) * 3 - 1e-9));
  if (mag <= 0) return { bucket: 'zero', mag: 0 };
  return { bucket: `${effect > 0 ? 'carries' : 'costs'}-${mag}`, mag };
}

export const ABLATION_STRINGS = Object.freeze({
  cell: (i, effect, lo, hi, q, sig) =>
    `Sentence ${i}. Effect ${fmt.signed(effect)} z, 95% CI ${fmt.interval(lo, hi)}, q ${q.toFixed(3)}. ` +
    (sig ? 'Survives correction.' : 'Does not survive multiple-comparison correction.'),
  legendLow: 'this sentence costs you',
  legendHigh: 'this sentence carries you',
  nonsig: 'did not survive FDR correction',
});

export class Ablation {
  /**
   * @param {object} spec
   * @param {Array<{text, effect, lo, hi, p}>} spec.sentences
   * @param {number} [spec.q]      the FDR level. Printed, never implied.
   * @param {number} [spec.scale]  effect magnitude that saturates the ramp
   */
  constructor(spec = {}) {
    const {
      sentences = [], q = 0.1, scale = null, title = 'Which sentence costs you',
      sub = '', strings = ABLATION_STRINGS, onSelect = null, unit = 'z',
    } = spec;

    this.strings = strings;
    this.q = q;
    this.onSelect = onSelect;
    this.unit = unit;

    const bh = benjaminiHochberg(sentences.map((s) => (s.p === undefined ? 1 : s.p)), q);
    const maxAbs = scale || Math.max(1e-6, ...sentences.map((s) => Math.abs(s.effect || 0)));
    this.scale = maxAbs;

    this.items = sentences.map((s, i) => {
      const sig = bh[i].significant;
      const { bucket, mag } = bucketFor(s.effect || 0, maxAbs);
      return {
        ...s, index: i + 1, sig, qvalue: bh[i].q,
        bucket: sig ? bucket : 'zero',
        mag: sig ? mag : 0,
        rawBucket: bucket,
      };
    });

    this.doc = el('div', { class: 'lg-ab__doc', lang: spec.lang });
    let para = el('p');
    for (const item of this.items) {
      if (item.break) { this.doc.appendChild(para); para = el('p'); }
      const cell = el('span', {
        class: 'lg-ab__s',
        role: 'button', tabindex: 0,
        'aria-pressed': 'false',
        dataset: { bucket: item.bucket, mag: item.mag, sig: item.sig ? '1' : '0', i: item.index },
        'aria-label': strings.cell(item.index, item.effect || 0, item.lo, item.hi, item.qvalue, item.sig),
      }, el('span', { class: 'lg-ab__t', text: item.text }));
      item.node = cell;
      cell.addEventListener('click', () => this.select(item.index));
      cell.addEventListener('keydown', (e) => {
        if (e.key === 'Enter' || e.key === ' ' || e.key === 'Spacebar') { e.preventDefault(); this.select(item.index); }
      });
      cell.addEventListener('focus', () => this.preview(item.index));
      cell.addEventListener('mouseenter', () => this.preview(item.index));
      para.append(cell, document.createTextNode(' '));
    }
    this.doc.appendChild(para);

    this.inspector = el('div', { class: 'lg-ab__inspect' });
    this._renderInspector(this.items[0] || null);

    this.el = el('article', { class: 'lg-data lg-figure lg-ab', dataset: { lgAblation: '' } },
      el('div', { class: 'lg-figure__cap' },
        el('h3', { class: 'lg-figure__title', text: title }),
        el('p', { class: 'lg-figure__sub', text: sub || `Effect of deleting each sentence, in ${unit}. Benjamini-Hochberg at q = ${q}.` })),
      this._legend(),
      el('div', { class: 'lg-ab__layout' }, this.doc, this.inspector),
      el('details', { class: 'lg-alt' },
        el('summary', {}, el('span', { text: 'Show the numbers' })),
        this._table()),
    );
  }

  select(index) {
    const item = this.items.find((s) => s.index === index) || null;
    for (const s of this.items) s.node.setAttribute('aria-pressed', String(s.index === index));
    this._renderInspector(item);
    if (this.onSelect) this.onSelect(item);
    return this;
  }

  /** Hover/focus preview does not change selection -- it only re-points the
      inspector, so a keyboard user tabbing through sentences reads each one's
      numbers without committing to any of them. */
  preview(index) {
    const item = this.items.find((s) => s.index === index) || null;
    this._renderInspector(item);
  }

  _renderInspector(item) {
    if (!item) { this.inspector.replaceChildren(); return; }
    const tone = !item.sig ? 'unknown' : item.effect > 0 ? 'good' : 'critical';
    const tile = createStatTile({
      label: `Sentence ${item.index}`,
      value: item.effect || 0,
      unit: this.unit,
      signed: true,
      tone,
      sig: item.sig,
      ci: { lo: item.lo, hi: item.hi, point: item.effect, min: -this.scale * 1.15, max: this.scale * 1.15, zero: 0 },
      note: item.sig
        ? `q = ${item.qvalue.toFixed(3)} · survives correction at q = ${this.q}`
        : `q = ${item.qvalue.toFixed(3)} · ${this.strings.nonsig}`,
    });
    this.inspector.replaceChildren(tile);
  }

  _legend() {
    const ramp = el('span', { class: 'lg-ab__ramp', 'aria-hidden': 'true' },
      ['--sw-costs-3', '--sw-costs-2', '--sw-costs-1', '--sw-zero', '--sw-carries-1', '--sw-carries-2', '--sw-carries-3']
        .map((v) => el('i', { style: `background-color: var(${v})` })));
    return el('div', { class: 'lg-ab__legend' },
      el('span', { text: this.strings.legendLow }),
      ramp,
      el('span', { text: this.strings.legendHigh }),
      el('span', { class: 'lg-ab__key' }, el('i', {}), el('span', { text: this.strings.nonsig })));
  }

  _table() {
    return el('table', { class: 'lg-table' },
      el('caption', { text: `Every sentence, its effect, its 95% interval and its Benjamini-Hochberg adjusted q-value at q = ${this.q}. Rows marked "no" did not survive correction and are drawn at the zero step regardless of their raw effect.` }),
      el('thead', {}, el('tr', {},
        el('th', { scope: 'col', text: '#' }),
        el('th', { scope: 'col', text: 'Sentence' }),
        el('th', { scope: 'col', text: `Effect (${this.unit})` }),
        el('th', { scope: 'col', text: '95% CI' }),
        el('th', { scope: 'col', text: 'q' }),
        el('th', { scope: 'col', text: 'Survives' }))),
      el('tbody', {}, this.items.map((s) => el('tr', {},
        el('th', { scope: 'row', 'data-num': '', text: String(s.index) }),
        el('td', { text: s.text }),
        el('td', { 'data-num': '', text: fmt.signed(s.effect || 0) }),
        el('td', { 'data-num': '', text: fmt.interval(s.lo, s.hi) }),
        el('td', { 'data-num': '', text: s.qvalue.toFixed(3) }),
        el('td', { text: s.sig ? 'yes' : 'no' })))));
  }

  destroy() { this.el.remove(); }
}


/* ==========================================================================
   12  INITIALISATION

   Upgrades markup that a product rendered itself. The factories above are the
   main path; this exists so a Python server can emit a deadline card or a
   provenance chip in its template and still get the behaviour.
   ========================================================================== */

export function initData(root = document) {
  if (!hasWindow) return;
  initProvenance(root);
  for (const node of root.querySelectorAll('[data-lg-deadline]:not([data-lg-wired])')) {
    node.dataset.lgWired = '';
    refreshDeadline(node);
  }
  // A card left open across midnight silently becomes wrong. Re-check on the
  // hour: cheap, and the alternative is a deadline card that says "1 day left"
  // on the morning it was due.
  if (!initData._timer && root.querySelector('[data-lg-deadline]')) {
    initData._timer = setInterval(() => {
      for (const n of document.querySelectorAll('[data-lg-deadline]')) refreshDeadline(n);
    }, 3600000);
  }
}

if (hasWindow) {
  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', () => initData(), { once: true });
  } else {
    initData();
  }
}

export default {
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
};
