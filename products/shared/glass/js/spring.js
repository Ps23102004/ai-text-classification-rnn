/* ============================================================================
   spring.js -- damped-spring solver -> CSS linear() easing
   products/shared/glass/js/spring.js

   The motion half of the Liquid Glass contract (DESIGN.md 4). No `ease-in-out`
   exists anywhere in this system; every transition is a solved spring, and this
   module is where the numbers come from.

   MODEL
     Free response of   m*x'' + c*x' + k*x = 0,  x(0) = 1, x'(0) = 0,
     where x is the distance STILL TO TRAVEL. Progress is  p(t) = 1 - x(t).

   TWO SOLVERS, ON PURPOSE
     `integrate()`  numerically integrates the ODE with classical RK4 on the
                    state vector [x, v]. This is the ground truth: it makes no
                    assumption about the damping regime and it is what proves
                    the closed form is not a typo.
     `analytic()`   the exact closed-form solution, branched on the damping
                    ratio. Deterministic to the last bit, so the emitted
                    linear() strings are byte-reproducible across machines,
                    which is what lets `--check` diff them against tokens.css.
     spring.test.js asserts the two agree to < 1e-7 over the whole settle window
     for all four shipped springs plus a spread of synthetic ones.

   DURATION IS NOT CHOSEN. It is the settling time: the smallest T beyond which
   |1 - p(t)| < 0.0015 forever (0.15% of travel -- below one device pixel for
   anything under ~660px of movement). A spring curve run at a duration that is
   not its settling time is a different spring, which is why every consumer
   pairs --spring-x with --dur-x.

   SAMPLING IS ADAPTIVE. Uniform sampling wastes stops on the flat tail and
   under-resolves the launch. `sampleAdaptive` repeatedly splits whichever
   interval's midpoint deviates most from its chord until the worst
   piecewise-linear error is under 0.0022 (about two thirds of a pixel on a
   300px translation) or 48 stops are reached.

   USAGE
     import { SPRINGS, buildSpring, generateAll } from './spring.js';
     const s = buildSpring(SPRINGS.snappy);
     s.css          // "linear(0, 0.0064 1.49%, ...)"
     s.durationMs   // 281

   CLI
     node js/spring.js            print the table and the four linear() strings
     node js/spring.js --css      print a paste-ready CSS block
     node js/spring.js --check    regenerate and diff against css/tokens.css
                                  and css/motion.css; exit 1 on any drift
     node js/spring.js --solve k=780 c=54 [m=1]      one-off

   Cross-checked against scripts/spring.py, which produced the values shipped in
   css/tokens.css. `--check` is the guard against drift between the three.
   ========================================================================== */

/* --------------------------------------------------------------------------
   1  The shipped springs (DESIGN.md 4.3)

   These four parameter triples ARE the contract. Everything else in this file
   is machinery for turning them into CSS.
   -------------------------------------------------------------------------- */

export const SPRINGS = Object.freeze({
  snappy: Object.freeze({
    name: 'snappy', mass: 1.0, stiffness: 780.0, damping: 54.0,
    use: 'controls: toggles, checkboxes, segmented selection, chip state, ' +
         'button press/release, list-row selection',
    note: 'zeta 0.967 -- just short of critical, so it arrives without a wobble ' +
          'but is not sluggish. Deliberate deviation from SwiftUI .snappy ' +
          '(response 0.5s): ours is 2*pi/w0 = 225ms, because a pointer is ' +
          'precise and fast in a way a thumb is not.'
  }),
  smooth: Object.freeze({
    name: 'smooth', mass: 1.0, stiffness: 290.0, damping: 34.5,
    use: 'anything large: sheets, panels, sidebars, layout reflow, view transitions',
    note: 'zeta 1.013 -- a hair overdamped, so mathematically zero overshoot. ' +
          'Large things have visual mass; a large thing that arrives in 200ms ' +
          'reads as a jump cut.'
  }),
  bouncy: Object.freeze({
    name: 'bouncy', mass: 1.0, stiffness: 430.0, damping: 26.0,
    use: 'affirmative moments ONLY: a card saved, an exhibit generated, a label committed',
    note: 'zeta 0.627, 8.0% overshoot. Never on destructive actions, never on ' +
          'error states, and never in Mailroom -- tokens.css remaps it to snappy ' +
          'under [data-product="mailroom"].'
  }),
  exit: Object.freeze({
    name: 'exit', mass: 1.0, stiffness: 910.0, damping: 66.2,
    use: 'dismissals and removals',
    note: 'zeta 1.097, overdamped. An overshoot on an exit pulls the eye back to ' +
          'something that is leaving, which is exactly backwards; overdamped ' +
          'cannot overshoot by construction, so this is enforced by physics ' +
          'rather than by code review.'
  })
});

export const SPRING_ORDER = Object.freeze(['snappy', 'smooth', 'bouncy', 'exit']);

/* Defaults, all from DESIGN.md 4.1-4.2. Exported so a caller can see them
   rather than having to read them out of a call site. */
export const DEFAULTS = Object.freeze({
  settleTolerance: 0.0015,   /* |1 - p| below this, forever, defines duration  */
  settleSteps: 40000,        /* scan resolution for the settle search          */
  settleHorizons: 12,        /* envelope decay multiples of 1/(zeta*w0) to scan */
  sampleTolerance: 0.0022,   /* max piecewise-linear error of the emitted curve */
  maxPoints: 48,             /* CSS linear() stop budget                        */
  probesPerInterval: 24,     /* midpoint search resolution during subdivision   */
  overshootSamples: 4000
});

/* --------------------------------------------------------------------------
   2  Coefficients
   -------------------------------------------------------------------------- */

/** Natural frequency and damping ratio for m x'' + c x' + k x = 0. */
export function coefficients({ mass = 1, stiffness, damping }) {
  if (!(mass > 0)) throw new RangeError('mass must be > 0');
  if (!(stiffness > 0)) throw new RangeError('stiffness must be > 0');
  if (!(damping >= 0)) throw new RangeError('damping must be >= 0');
  const omega0 = Math.sqrt(stiffness / mass);
  const zeta = damping / (2 * Math.sqrt(stiffness * mass));
  const regime = zeta < 1 - 1e-12 ? 'underdamped'
               : Math.abs(zeta - 1) <= 1e-12 ? 'critical'
               : 'overdamped';
  return { mass, stiffness, damping, omega0, zeta, regime };
}

/**
 * SwiftUI-flavoured convenience: response is the undamped period 2*pi/w0,
 * bounce is 1 - zeta (so bounce 0 is critical, positive bounces, negative
 * is overdamped). Returns the {mass, stiffness, damping} this module wants.
 * Not used by the shipped four -- they are specified in physical units so the
 * ODE stays the source of truth -- but useful when porting a value from a
 * SwiftUI spec.
 */
export function fromResponseBounce({ response, bounce = 0, mass = 1 }) {
  if (!(response > 0)) throw new RangeError('response must be > 0');
  const omega0 = (2 * Math.PI) / response;
  const zeta = 1 - bounce;
  if (!(zeta >= 0)) throw new RangeError('bounce must be <= 1');
  return { mass, stiffness: mass * omega0 * omega0, damping: 2 * zeta * mass * omega0 };
}

/* --------------------------------------------------------------------------
   3  The two solvers
   -------------------------------------------------------------------------- */

/**
 * Closed-form progress function p(t) = 1 - x(t), branched on damping regime.
 * Exact, allocation-free, and bit-deterministic -- this is what generates the
 * shipped strings.
 */
export function analytic(params) {
  const c = coefficients(params);
  const { omega0, zeta } = c;
  let x;
  if (c.regime === 'underdamped') {
    const wd = omega0 * Math.sqrt(1 - zeta * zeta);
    const a = (zeta * omega0) / wd;
    x = (t) => Math.exp(-zeta * omega0 * t) * (Math.cos(wd * t) + a * Math.sin(wd * t));
  } else if (c.regime === 'critical') {
    x = (t) => Math.exp(-omega0 * t) * (1 + omega0 * t);
  } else {
    const r = omega0 * Math.sqrt(zeta * zeta - 1);
    const alpha = -zeta * omega0 + r;
    const beta = -zeta * omega0 - r;
    x = (t) => (beta * Math.exp(alpha * t) - alpha * Math.exp(beta * t)) / (beta - alpha);
  }
  return Object.assign((t) => 1 - x(t), c, { displacement: x, method: 'analytic' });
}

/**
 * Classical RK4 integration of the state vector y = [x, v]:
 *     x' = v
 *     v' = -(c*v + k*x) / m
 * Returns the same p(t) interface as `analytic`, backed by a cached trajectory
 * with CUBIC HERMITE dense output between steps. The Hermite form matters: the
 * integrator already knows x' = v at both ends of every step, so interpolating
 * with those slopes costs nothing and is O(h^4), where naive linear
 * interpolation would be O(h^2 * |x''|) -- and x''(0) = w0^2 is large, so a
 * linear read-back of an otherwise excellent trajectory disagrees with the
 * closed form by ~1e-6 in the first millisecond. That is interpolation error
 * masquerading as integration error, and it is the kind of thing this pair of
 * solvers exists to catch.
 *
 * This exists to VALIDATE the closed form, and to be the answer to "did you
 * actually integrate the ODE". It is not on the generation path, because a
 * cached trajectory is not bit-reproducible across step counts and the shipped
 * strings must be.
 */
export function integrate(params, { horizon, stepsPerPeriod = 240 } = {}) {
  const c = coefficients(params);
  const { mass, stiffness, damping, omega0, zeta } = c;
  const T = horizon != null
    ? horizon
    : DEFAULTS.settleHorizons / Math.max(zeta * omega0, 1e-9);
  const period = (2 * Math.PI) / omega0;
  const steps = Math.max(1024, Math.ceil((T / period) * stepsPerPeriod));
  const h = T / steps;

  const deriv = (x, v) => [v, -(damping * v + stiffness * x) / mass];

  const xs = new Float64Array(steps + 1);
  const vs = new Float64Array(steps + 1);
  xs[0] = 1; vs[0] = 0;
  for (let i = 0; i < steps; i++) {
    const x = xs[i], v = vs[i];
    const [k1x, k1v] = deriv(x, v);
    const [k2x, k2v] = deriv(x + (h / 2) * k1x, v + (h / 2) * k1v);
    const [k3x, k3v] = deriv(x + (h / 2) * k2x, v + (h / 2) * k2v);
    const [k4x, k4v] = deriv(x + h * k3x, v + h * k3v);
    xs[i + 1] = x + (h / 6) * (k1x + 2 * k2x + 2 * k3x + k4x);
    vs[i + 1] = v + (h / 6) * (k1v + 2 * k2v + 2 * k3v + k4v);
  }

  const displacement = (t) => {
    if (t <= 0) return xs[0];
    if (t >= T) return xs[steps];
    const i = Math.min(Math.floor(t / h), steps - 1);
    const s = t / h - i;                       /* local coordinate in [0,1)   */
    const s2 = s * s, s3 = s2 * s;
    const h00 = 2 * s3 - 3 * s2 + 1;
    const h10 = s3 - 2 * s2 + s;
    const h01 = -2 * s3 + 3 * s2;
    const h11 = s3 - s2;
    return h00 * xs[i] + h10 * h * vs[i] + h01 * xs[i + 1] + h11 * h * vs[i + 1];
  };
  return Object.assign((t) => 1 - displacement(t), c, {
    displacement, method: 'rk4', horizon: T, steps, stepSize: h
  });
}

/* --------------------------------------------------------------------------
   4  Duration = settling time
   -------------------------------------------------------------------------- */

/**
 * Smallest T such that |1 - p(t)| < tolerance for every t >= T.
 * Scanned rather than solved: the envelope of an underdamped response touches
 * the tolerance band once per half-period, so a root-find on the envelope can
 * land a whole lobe early. A dense forward scan cannot.
 */
export function settleTime(p, {
  tolerance = DEFAULTS.settleTolerance,
  steps = DEFAULTS.settleSteps,
  horizons = DEFAULTS.settleHorizons
} = {}) {
  const decay = p.zeta * p.omega0;
  const tmax = decay > 0 ? horizons / decay : 10.0;
  let last = 0.0;
  for (let i = 0; i <= steps; i++) {
    const t = (tmax * i) / steps;
    if (Math.abs(1 - p(t)) >= tolerance) last = t;
  }
  return last;
}

/** Peak progress above 1, as a fraction (0.0798 = 7.98% overshoot). */
export function overshoot(p, T, { samples = DEFAULTS.overshootSamples } = {}) {
  let max = -Infinity;
  for (let i = 0; i <= samples; i++) {
    const v = p((T * i) / samples);
    if (v > max) max = v;
  }
  return max - 1;
}

/* --------------------------------------------------------------------------
   5  Adaptive sampling
   -------------------------------------------------------------------------- */

/**
 * Error-driven recursive subdivision. Start with {0, T}; repeatedly find the
 * interval whose worst interior point deviates most from its chord and split
 * there. Stop when the worst deviation is under `tolerance`, or at `maxPoints`.
 *
 * The result is dense at the launch (where curvature is high) and sparse in the
 * tail, which is the whole point: a uniform 48-stop sample of `smooth` spends
 * half its budget describing a straight line.
 */
export function sampleAdaptive(p, T, {
  tolerance = DEFAULTS.sampleTolerance,
  maxPoints = DEFAULTS.maxPoints,
  probes = DEFAULTS.probesPerInterval
} = {}) {
  const points = [0.0, T];

  const worstInInterval = (t0, t1) => {
    const y0 = p(t0), y1 = p(t1);
    let worstT = null, worstE = -1.0;
    for (let i = 1; i < probes; i++) {
      const t = t0 + ((t1 - t0) * i) / probes;
      const lin = y0 + ((y1 - y0) * (t - t0)) / (t1 - t0);
      const e = Math.abs(p(t) - lin);
      if (e > worstE) { worstE = e; worstT = t; }
    }
    return [worstE, worstT];
  };

  let maxError = Infinity;
  while (points.length < maxPoints) {
    let worstE = -1.0, worstT = null, worstI = -1;
    for (let i = 0; i < points.length - 1; i++) {
      const [e, t] = worstInInterval(points[i], points[i + 1]);
      if (e > worstE) { worstE = e; worstT = t; worstI = i; }
    }
    maxError = worstE;
    if (worstE < tolerance) break;
    points.splice(worstI + 1, 0, worstT);
  }
  return { points, maxError };
}

/* --------------------------------------------------------------------------
   6  Emitting linear()
   -------------------------------------------------------------------------- */

/* Match Python's %.Nf so the JS and Python generators emit identical text. */
function fixed(v, n) {
  let s = v.toFixed(n);
  if (/^-0\.?0*$/.test(s)) s = s.slice(1);   /* no "-0.0000" */
  return s;
}

/**
 * Format sampled points as a CSS `linear()` easing function.
 * Positions are percentages of the total duration, so the string is
 * duration-independent -- but only correct AT its own duration, because a
 * spring curve is not time-scalable. Hence the matched-pair rule.
 */
export function toLinear(p, T, points, { valueDigits = 4, positionDigits = 2 } = {}) {
  const out = [];
  for (const t of points) {
    if (t === 0.0) { out.push('0'); continue; }
    if (Math.abs(t - T) < 1e-12) { out.push('1'); continue; }
    const pct = fixed((100 * t) / T, positionDigits);
    const val = fixed(p(t), valueDigits);
    out.push(`${val} ${pct}%`.replace('.00%', '%'));
  }
  return `linear(${out.join(', ')})`;
}

/* --------------------------------------------------------------------------
   7  The one call that does everything
   -------------------------------------------------------------------------- */

/**
 * Solve, settle, sample and format one spring.
 * @returns {{name, mass, stiffness, damping, omega0, zeta, regime,
 *            frequencyHz, responseMs, overshoot, durationS, durationMs,
 *            stops, maxError, css, use, note}}
 */
export function buildSpring(spec, options = {}) {
  const p = (options.method === 'rk4' ? integrate : analytic)(spec, options);
  const T = settleTime(p, options);
  const ov = overshoot(p, T, options);
  const { points, maxError } = sampleAdaptive(p, T, options);
  return {
    name: spec.name ?? null,
    mass: p.mass, stiffness: p.stiffness, damping: p.damping,
    omega0: p.omega0, zeta: p.zeta, regime: p.regime,
    frequencyHz: p.omega0 / (2 * Math.PI),
    responseMs: (2 * Math.PI) / p.omega0 * 1000,
    overshoot: ov,
    durationS: T,
    durationMs: Math.round(T * 1000),
    stops: points.length,
    maxError,
    css: toLinear(p, T, points),
    progress: p,
    use: spec.use ?? null,
    note: spec.note ?? null
  };
}

/** Build all four shipped springs, in declaration order. */
export function generateAll(options = {}) {
  const out = {};
  for (const name of SPRING_ORDER) out[name] = buildSpring(SPRINGS[name], options);
  return out;
}

/** The CSS custom-property block that css/motion.css commits. */
export function toCSSBlock(springs = generateAll(), { indent = '  ' } = {}) {
  const lines = [];
  for (const name of SPRING_ORDER) {
    const s = springs[name];
    lines.push(`${indent}/* ${name}: m=${s.mass} k=${s.stiffness} c=${s.damping}` +
      `  ->  w0=${s.omega0.toFixed(3)} rad/s  zeta=${s.zeta.toFixed(4)}` +
      `  overshoot=${s.overshoot > 1e-6 ? (s.overshoot * 100).toFixed(2) + '%' : 'none'}` +
      `  settle=${s.durationMs}ms  ${s.stops} stops  max err ${s.maxError.toFixed(5)} */`);
    lines.push(`${indent}--spring-${name}: ${s.css};`);
  }
  lines.push('');
  for (const name of SPRING_ORDER) {
    lines.push(`${indent}--dur-${name}: ${springs[name].durationMs}ms;`);
  }
  return lines.join('\n');
}

/* --------------------------------------------------------------------------
   8  CLI
   -------------------------------------------------------------------------- */

const isMain = (() => {
  try {
    return typeof process !== 'undefined' && process.argv?.[1] &&
      import.meta.url === new URL(`file://${process.argv[1]}`).href;
  } catch { return false; }
})();

/* Read a `--spring-x: linear(...)` / `--dur-x: 281ms` declaration out of a CSS
   file, whitespace-normalised, so a reflow in the source does not read as drift. */
function readDeclaration(css, prop) {
  const re = new RegExp(`--${prop}\\s*:\\s*([^;]+);`);
  const m = css.match(re);
  return m ? m[1].replace(/\s+/g, ' ').trim() : null;
}

async function cliCheck() {
  const { readFile } = await import('node:fs/promises');
  const { fileURLToPath } = await import('node:url');
  const path = await import('node:path');
  const here = path.dirname(fileURLToPath(import.meta.url));
  const springs = generateAll();
  const targets = [
    path.join(here, '..', 'css', 'tokens.css'),
    path.join(here, '..', 'css', 'motion.css')
  ];
  let bad = 0, checked = 0;
  for (const file of targets) {
    let css;
    try { css = await readFile(file, 'utf8'); }
    catch { console.log(`SKIP  ${path.relative(process.cwd(), file)} (not present)`); continue; }
    for (const name of SPRING_ORDER) {
      const s = springs[name];
      for (const [prop, want] of [
        [`spring-${name}`, s.css],
        [`dur-${name}`, `${s.durationMs}ms`]
      ]) {
        const got = readDeclaration(css, prop);
        if (got == null) continue;             /* file does not carry it       */
        checked++;
        const norm = want.replace(/\s+/g, ' ').trim();
        if (got !== norm) {
          bad++;
          console.log(`DRIFT ${path.basename(file)}  --${prop}`);
          console.log(`  file:   ${got}`);
          console.log(`  solver: ${norm}`);
        }
      }
    }
    console.log(`ok    ${path.basename(file)}`);
  }
  console.log(`\n${checked} declaration(s) checked, ${bad} drifted.`);
  process.exit(bad ? 1 : 0);
}

/** @param {Array} rows  built springs, in the order to print them. */
function cliTable(rows) {
  const h = ['name', 'w0(rad/s)', 'zeta', 'f(Hz)', 'overshoot', 'settle(ms)', 'stops', 'max err'];
  console.log(
    h[0].padEnd(8) + h[1].padStart(10) + h[2].padStart(8) + h[3].padStart(8) +
    h[4].padStart(11) + h[5].padStart(11) + h[6].padStart(7) + h[7].padStart(10)
  );
  for (const s of rows) {
    console.log(
      String(s.name ?? 'custom').padEnd(8) +
      s.omega0.toFixed(3).padStart(10) +
      s.zeta.toFixed(4).padStart(8) +
      s.frequencyHz.toFixed(3).padStart(8) +
      (s.overshoot > 1e-6 ? (s.overshoot * 100).toFixed(2) + '%' : 'none').padStart(11) +
      String(s.durationMs).padStart(11) +
      String(s.stops).padStart(7) +
      s.maxError.toFixed(5).padStart(10)
    );
  }
}

if (isMain) {
  const args = process.argv.slice(2);
  if (args.includes('--check')) {
    await cliCheck();
  } else if (args.some(a => a.startsWith('k='))) {
    const kv = Object.fromEntries(args.filter(a => a.includes('=')).map(a => a.split('=')));
    const s = buildSpring({
      name: kv.name ?? 'custom',
      mass: Number(kv.m ?? 1), stiffness: Number(kv.k), damping: Number(kv.c)
    });
    cliTable([s]);
    console.log('\n' + s.css);
  } else {
    const springs = generateAll();
    cliTable(SPRING_ORDER.map(n => springs[n]));
    if (args.includes('--css')) {
      console.log('\n:root {\n' + toCSSBlock(springs) + '\n}');
    } else {
      console.log();
      for (const name of SPRING_ORDER) {
        const s = springs[name];
        console.log(`--- ${name}  duration ${s.durationMs}ms`);
        console.log(s.css);
        console.log();
      }
    }
  }
}
