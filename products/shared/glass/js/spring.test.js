/* ============================================================================
   spring.test.js -- tests for the damped-spring solver
   products/shared/glass/js/spring.test.js

   Run:  node js/spring.test.js
         node --test js/                     (whole directory)

   No dependencies, no runner to install. node:test + node:assert only.

   What is actually being asserted, in order of how much it would hurt to get
   wrong:

     1. The closed form is the same function as the ODE. Proved by integrating
        m x'' + c x' + k x = 0 with RK4 and comparing pointwise.
     2. The shipped strings equal what the solver produces today. This is the
        drift guard between spring.js, css/tokens.css and css/motion.css.
     3. `linear()` reconstructs the spring to within the sampler's own stated
        tolerance -- i.e. the adaptive sampler's error bound is real, not a
        comment.
     4. Duration is the settling time, tightly: the band holds after T and is
        violated just before it.
     5. The overdamped springs cannot overshoot, which is the property `exit`
        is chosen for.
   ========================================================================== */

import test from 'node:test';
import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import { fileURLToPath } from 'node:url';
import path from 'node:path';

import {
  SPRINGS, SPRING_ORDER, DEFAULTS,
  coefficients, fromResponseBounce,
  analytic, integrate,
  settleTime, overshoot, sampleAdaptive, toLinear,
  buildSpring, generateAll, toCSSBlock
} from './spring.js';

const HERE = path.dirname(fileURLToPath(import.meta.url));
const CSS = (f) => path.join(HERE, '..', 'css', f);

/* Reference values, independently computed from scripts/spring.py (Appendix B
   of DESIGN.md) and quoted in DESIGN.md 4.2. If these change, the design
   document is wrong or this file is. */
const REFERENCE = {
  snappy: { omega0: 27.928, zeta: 0.9668, overshoot: 0,      durationMs: 281, stops: 21 },
  smooth: { omega0: 17.029, zeta: 1.0130, overshoot: 0,      durationMs: 535, stops: 21 },
  bouncy: { omega0: 20.736, zeta: 0.6269, overshoot: 0.0798, durationMs: 485, stops: 26 },
  exit:   { omega0: 30.166, zeta: 1.0973, overshoot: 0,      durationMs: 362, stops: 21 }
};

/* --------------------------------------------------------------------------
   A parser for the emitted CSS, so the tests read the string the browser will
   read rather than the array it came from.
   -------------------------------------------------------------------------- */

function parseLinear(css) {
  const m = /^linear\((.*)\)$/.exec(css.trim());
  assert.ok(m, `not a linear() function: ${css}`);
  const raw = m[1].split(',').map(s => s.trim());
  const stops = raw.map((s, i) => {
    const parts = s.split(/\s+/);
    const value = Number(parts[0]);
    assert.ok(Number.isFinite(value), `bad value in stop ${i}: "${s}"`);
    let pos = null;
    if (parts.length > 1) {
      assert.match(parts[1], /^-?[\d.]+%$/, `bad position in stop ${i}: "${s}"`);
      pos = Number(parts[1].slice(0, -1)) / 100;
    }
    return { value, pos };
  });
  /* CSS fills in omitted positions: first is 0, last is 1, gaps distribute
     evenly. Also, a position may never move backwards. */
  if (stops[0].pos === null) stops[0].pos = 0;
  if (stops.at(-1).pos === null) stops.at(-1).pos = 1;
  for (let i = 0; i < stops.length; i++) {
    if (stops[i].pos !== null) continue;
    let j = i; while (stops[j].pos === null) j++;
    const a = stops[i - 1].pos, b = stops[j].pos;
    for (let k = i; k < j; k++) stops[k].pos = a + ((b - a) * (k - i + 1)) / (j - i + 1);
  }
  for (let i = 1; i < stops.length; i++) stops[i].pos = Math.max(stops[i].pos, stops[i - 1].pos);
  return stops;
}

/** Evaluate a parsed linear() easing at normalised time u in [0,1]. */
function evalLinear(stops, u) {
  if (u <= stops[0].pos) return stops[0].value;
  if (u >= stops.at(-1).pos) return stops.at(-1).value;
  for (let i = 1; i < stops.length; i++) {
    if (u <= stops[i].pos) {
      const a = stops[i - 1], b = stops[i];
      if (b.pos === a.pos) return b.value;
      return a.value + ((b.value - a.value) * (u - a.pos)) / (b.pos - a.pos);
    }
  }
  return stops.at(-1).value;
}

/* ==========================================================================
   1  Coefficients and regimes
   ========================================================================== */

test('coefficients match the published w0 and zeta for all four springs', () => {
  for (const name of SPRING_ORDER) {
    const c = coefficients(SPRINGS[name]);
    assert.ok(Math.abs(c.omega0 - REFERENCE[name].omega0) < 5e-3,
      `${name} w0 ${c.omega0} vs ${REFERENCE[name].omega0}`);
    assert.ok(Math.abs(c.zeta - REFERENCE[name].zeta) < 5e-5,
      `${name} zeta ${c.zeta} vs ${REFERENCE[name].zeta}`);
  }
});

test('regimes are classified as the design document states', () => {
  assert.equal(coefficients(SPRINGS.snappy).regime, 'underdamped');  /* 0.967 */
  assert.equal(coefficients(SPRINGS.bouncy).regime, 'underdamped');  /* 0.627 */
  assert.equal(coefficients(SPRINGS.smooth).regime, 'overdamped');   /* 1.013 */
  assert.equal(coefficients(SPRINGS.exit).regime, 'overdamped');     /* 1.097 */
  /* the critical branch is reachable and is not a division by zero */
  const crit = coefficients({ mass: 1, stiffness: 400, damping: 40 });
  assert.equal(crit.regime, 'critical');
  assert.ok(Number.isFinite(analytic({ mass: 1, stiffness: 400, damping: 40 })(0.05)));
});

test('degenerate parameters are rejected, not silently NaN', () => {
  assert.throws(() => coefficients({ mass: 0, stiffness: 100, damping: 10 }), RangeError);
  assert.throws(() => coefficients({ mass: -1, stiffness: 100, damping: 10 }), RangeError);
  assert.throws(() => coefficients({ mass: 1, stiffness: 0, damping: 10 }), RangeError);
  assert.throws(() => coefficients({ mass: 1, stiffness: 100, damping: -1 }), RangeError);
});

test('fromResponseBounce inverts to the right w0 and zeta', () => {
  const p = fromResponseBounce({ response: 0.225, bounce: 0.0332 });
  const c = coefficients(p);
  assert.ok(Math.abs((2 * Math.PI) / c.omega0 - 0.225) < 1e-12);
  assert.ok(Math.abs(c.zeta - 0.9668) < 1e-4);
});

/* ==========================================================================
   2  The closed form IS the ODE
   ========================================================================== */

test('RK4 integration of the ODE agrees with the closed form (all four springs)', () => {
  for (const name of SPRING_ORDER) {
    const a = analytic(SPRINGS[name]);
    const T = settleTime(a);
    const n = integrate(SPRINGS[name], { horizon: T * 1.2, stepsPerPeriod: 2000 });
    let worst = 0, at = 0;
    for (let i = 0; i <= 4000; i++) {
      const t = (T * i) / 4000;
      const d = Math.abs(a(t) - n(t));
      if (d > worst) { worst = d; at = t; }
    }
    assert.ok(worst < 1e-7,
      `${name}: closed form and RK4 diverge by ${worst.toExponential(3)} at t=${at.toFixed(4)}s`);
  }
});

test('RK4 agrees with the closed form across all three damping regimes', () => {
  const sweep = [];
  for (const k of [80, 290, 430, 780, 910, 2400]) {
    for (const zeta of [0.15, 0.4, 0.7, 0.95, 1, 1.05, 1.4, 2.5]) {
      sweep.push({ mass: 1, stiffness: k, damping: 2 * zeta * Math.sqrt(k) });
    }
  }
  for (const spec of sweep) {
    const a = analytic(spec);
    const T = settleTime(a);
    const n = integrate(spec, { horizon: T * 1.2, stepsPerPeriod: 2000 });
    let worst = 0;
    for (let i = 0; i <= 1500; i++) worst = Math.max(worst, Math.abs(a((T * i) / 1500) - n((T * i) / 1500)));
    assert.ok(worst < 1e-6,
      `k=${spec.stiffness} zeta=${(a.zeta).toFixed(3)} diverged by ${worst.toExponential(3)}`);
  }
});

test('initial conditions hold: p(0)=0 and the spring starts at rest', () => {
  for (const name of SPRING_ORDER) {
    const a = analytic(SPRINGS[name]);
    assert.equal(a(0), 0);
    /* x'(0) = 0  =>  p is flat at the origin: a forward difference of the
       progress over dt must be O(dt^2), not O(dt). */
    const dt = 1e-5;
    assert.ok(a(dt) / dt < a.omega0 * a.omega0 * dt, `${name} does not start at rest`);
  }
});

/* ==========================================================================
   3  Duration is the settling time, and it is tight
   ========================================================================== */

/* T is defined as the smallest value BEYOND which the band holds forever
   (DESIGN.md 4.1: "the smallest T beyond which |1 - p(t)| < 0.0015 forever").
   So the band is open at T: T is itself the last moment outside it. Both
   halves of that definition are asserted, because only together do they pin
   the number -- the first alone would be satisfied by any larger T. */

test('beyond the settle time the response never leaves the tolerance band', () => {
  for (const name of SPRING_ORDER) {
    const a = analytic(SPRINGS[name]);
    const T = settleTime(a);
    for (let i = 1; i <= 20000; i++) {
      const t = T + (T * 4 * i) / 20000;
      assert.ok(Math.abs(1 - a(t)) < DEFAULTS.settleTolerance,
        `${name} left the band at t=${t.toFixed(4)}s (T=${T.toFixed(4)}s)`);
    }
  }
});

test('the settle time is tight: T itself is the last moment outside the band', () => {
  for (const name of SPRING_ORDER) {
    const a = analytic(SPRINGS[name]);
    const T = settleTime(a);
    assert.ok(Math.abs(1 - a(T)) >= DEFAULTS.settleTolerance,
      `${name}: the band already holds at T -- the duration is longer than it needs to be`);
  }
});

test('durations match the shipped --dur-* values', () => {
  for (const name of SPRING_ORDER) {
    assert.equal(buildSpring(SPRINGS[name]).durationMs, REFERENCE[name].durationMs, name);
  }
});

/* ==========================================================================
   4  Overshoot
   ========================================================================== */

test('overdamped springs cannot overshoot -- enforced by physics, not review', () => {
  for (const name of ['smooth', 'exit']) {
    const a = analytic(SPRINGS[name]);
    const T = settleTime(a);
    for (let i = 0; i <= 20000; i++) {
      assert.ok(a((T * 1.5 * i) / 20000) <= 1 + 1e-12, `${name} overshot`);
    }
    assert.ok(overshoot(a, T) <= 0, `${name} reports a positive overshoot`);
  }
});

test('bouncy overshoots by 8.0% and snappy does not overshoot at all', () => {
  const b = buildSpring(SPRINGS.bouncy);
  assert.ok(Math.abs(b.overshoot - REFERENCE.bouncy.overshoot) < 5e-4,
    `bouncy overshoot ${(b.overshoot * 100).toFixed(2)}%`);
  const s = buildSpring(SPRINGS.snappy);
  assert.ok(s.overshoot <= 0, `snappy overshoot ${(s.overshoot * 100).toFixed(3)}% -- should be none`);
});

/* ==========================================================================
   5  The sampler
   ========================================================================== */

test('the emitted linear() reconstructs the spring within the stated tolerance', () => {
  for (const name of SPRING_ORDER) {
    const s = buildSpring(SPRINGS[name]);
    const stops = parseLinear(s.css);
    let worst = 0, at = 0;
    for (let i = 0; i <= 20000; i++) {
      const u = i / 20000;
      const d = Math.abs(evalLinear(stops, u) - s.progress(u * s.durationS));
      if (d > worst) { worst = d; at = u; }
    }
    assert.ok(worst <= DEFAULTS.sampleTolerance * 1.02,
      `${name}: linear() deviates from the spring by ${worst.toFixed(5)} at u=${at.toFixed(3)}`);
  }
});

test('adaptive sampling beats uniform sampling at the same stop count', () => {
  for (const name of SPRING_ORDER) {
    const a = analytic(SPRINGS[name]);
    const T = settleTime(a);
    const { points } = sampleAdaptive(a, T);
    const n = points.length;
    const uniform = Array.from({ length: n }, (_, i) => (T * i) / (n - 1));
    const err = (pts) => {
      const stops = parseLinear(toLinear(a, T, pts));
      let w = 0;
      for (let i = 0; i <= 8000; i++) {
        const u = i / 8000;
        w = Math.max(w, Math.abs(evalLinear(stops, u) - a(u * T)));
      }
      return w;
    };
    const ea = err(points), eu = err(uniform);
    assert.ok(ea < eu, `${name}: adaptive ${ea.toFixed(5)} is not better than uniform ${eu.toFixed(5)}`);
  }
});

test('stop counts stay inside the CSS budget and match the published table', () => {
  for (const name of SPRING_ORDER) {
    const s = buildSpring(SPRINGS[name]);
    assert.ok(s.stops <= DEFAULTS.maxPoints, `${name} used ${s.stops} stops`);
    assert.equal(s.stops, REFERENCE[name].stops, name);
    assert.ok(s.maxError < DEFAULTS.sampleTolerance, `${name} max err ${s.maxError}`);
  }
});

test('every emitted string is syntactically well formed', () => {
  for (const name of SPRING_ORDER) {
    const css = buildSpring(SPRINGS[name]).css;
    assert.match(css, /^linear\(0, .*, 1\)$/, `${name}: ${css}`);
    assert.ok(!/\bNaN\b|Infinity|undefined/.test(css), `${name} emitted a non-number`);
    assert.ok(!/-0\.0+\b/.test(css), `${name} emitted negative zero`);
    const stops = parseLinear(css);
    assert.equal(stops[0].value, 0);
    assert.equal(stops.at(-1).value, 1);
    assert.equal(stops[0].pos, 0);
    assert.equal(stops.at(-1).pos, 1);
    for (let i = 1; i < stops.length; i++) {
      assert.ok(stops[i].pos >= stops[i - 1].pos, `${name} positions run backwards`);
      assert.ok(stops[i].pos >= 0 && stops[i].pos <= 1, `${name} position out of range`);
    }
    /* Values may exceed 1 (bouncy does) but must stay sane. */
    for (const s of stops) assert.ok(s.value >= -0.5 && s.value <= 1.5);
  }
});

test('generation is deterministic', () => {
  const a = generateAll(), b = generateAll();
  for (const name of SPRING_ORDER) {
    assert.equal(a[name].css, b[name].css, name);
    assert.equal(a[name].durationMs, b[name].durationMs, name);
  }
});

/* ==========================================================================
   6  Drift guard -- the shipped CSS must equal what the solver produces
   ========================================================================== */

function declaration(css, prop) {
  const m = css.match(new RegExp(`--${prop}\\s*:\\s*([^;]+);`));
  return m ? m[1].replace(/\s+/g, ' ').trim() : null;
}

for (const file of ['tokens.css', 'motion.css']) {
  test(`${file} carries exactly the values this solver generates`, async (t) => {
    let css;
    try { css = await readFile(CSS(file), 'utf8'); }
    catch { return t.skip(`${file} not present`); }
    const springs = generateAll();
    let found = 0;
    for (const name of SPRING_ORDER) {
      const want = springs[name].css.replace(/\s+/g, ' ').trim();
      const got = declaration(css, `spring-${name}`);
      if (got !== null) {
        found++;
        assert.equal(got, want, `${file}: --spring-${name} has drifted from the solver`);
      }
      const gotDur = declaration(css, `dur-${name}`);
      if (gotDur !== null) {
        found++;
        assert.equal(gotDur, `${springs[name].durationMs}ms`,
          `${file}: --dur-${name} has drifted from the solver`);
      }
    }
    assert.ok(found > 0, `${file} declares no spring tokens at all`);
  });
}

test('no ease-in-out, ease-out, or cubic-bezier survives in the motion layer', async (t) => {
  let css;
  try { css = await readFile(CSS('motion.css'), 'utf8'); }
  catch { return t.skip('motion.css not present'); }
  const stripped = css.replace(/\/\*[\s\S]*?\*\//g, '');
  for (const banned of ['ease-in-out', 'ease-out', 'ease-in', 'cubic-bezier']) {
    assert.ok(!stripped.includes(banned),
      `motion.css contains "${banned}" -- DESIGN.md 4 says every transition is a solved spring`);
  }
  /* `ease` and `linear` on their own are legal: `linear` is what reduced
     motion collapses the springs to. */
});

test('the CSS block generator emits parseable declarations', () => {
  const block = toCSSBlock();
  for (const name of SPRING_ORDER) {
    assert.match(block, new RegExp(`--spring-${name}: linear\\(`));
    assert.match(block, new RegExp(`--dur-${name}: \\d+ms;`));
    assert.match(block, new RegExp(`${name}: m=1 k=`));   /* parameters are shown */
  }
});
