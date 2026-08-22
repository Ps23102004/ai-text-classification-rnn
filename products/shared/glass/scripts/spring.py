"""Damped-spring solver -> CSS linear() easing, with adaptive sampling."""
import math

def spring_progress(m, k, c):
    """Return f(t)->progress in [0,1], and settle time.
    Model: m x'' + c x' + k x = 0, x(0) = 1 (distance still to travel), x'(0) = 0.
    progress(t) = 1 - x(t)."""
    w0 = math.sqrt(k / m)
    zeta = c / (2.0 * math.sqrt(k * m))
    if zeta < 1.0 - 1e-12:                      # underdamped
        wd = w0 * math.sqrt(1.0 - zeta * zeta)
        def x(t):
            return math.exp(-zeta * w0 * t) * (math.cos(wd * t) + (zeta * w0 / wd) * math.sin(wd * t))
    elif abs(zeta - 1.0) <= 1e-12:              # critically damped
        def x(t):
            return math.exp(-w0 * t) * (1.0 + w0 * t)
    else:                                       # overdamped
        r = w0 * math.sqrt(zeta * zeta - 1.0)
        a, b = -zeta * w0 + r, -zeta * w0 - r
        def x(t):
            return (b * math.exp(a * t) - a * math.exp(b * t)) / (b - a)
    return (lambda t: 1.0 - x(t)), w0, zeta

def settle_time(f, w0, zeta, tol=0.0015):
    """Smallest T such that |1-f(t)| < tol for all t >= T (scan on a fine grid)."""
    # analytic upper bound on the envelope decay, then refine
    tmax = 12.0 / (zeta * w0) if zeta * w0 > 0 else 10.0
    steps = 40000
    last_out = 0.0
    for i in range(steps + 1):
        t = tmax * i / steps
        if abs(1.0 - f(t)) >= tol:
            last_out = t
    return last_out

def overshoot(f, T):
    return max(f(T * i / 4000) for i in range(4001)) - 1.0

def sample_linear(f, T, tol=0.0022, max_pts=48):
    """Adaptive subdivision: keep the piecewise-linear error under `tol`."""
    pts = [0.0, T]
    def err_worst(t0, t1):
        y0, y1 = f(t0), f(t1)
        worst_t, worst_e = None, -1.0
        for i in range(1, 24):
            t = t0 + (t1 - t0) * i / 24
            lin = y0 + (y1 - y0) * (t - t0) / (t1 - t0)
            e = abs(f(t) - lin)
            if e > worst_e:
                worst_e, worst_t = e, t
        return worst_e, worst_t
    while len(pts) < max_pts:
        worst_e, worst_t, worst_i = -1.0, None, None
        for i in range(len(pts) - 1):
            e, t = err_worst(pts[i], pts[i + 1])
            if e > worst_e:
                worst_e, worst_t, worst_i = e, t, i
        if worst_e < tol:
            break
        pts.insert(worst_i + 1, worst_t)
    return pts, worst_e

def to_css(f, T, pts):
    out = []
    for t in pts:
        p = 100.0 * t / T
        v = f(t)
        if t == 0.0:
            out.append("0")
        elif abs(t - T) < 1e-12:
            out.append("1")
        else:
            out.append(f"{v:.4f} {p:.2f}%".replace(".00%", "%"))
    return "linear(" + ", ".join(out) + ")"

SPRINGS = [
    # name        m     k      c      intent
    ("snappy",   1.0,  780.0, 54.0, "controls, toggles, selection, small state flips"),
    ("smooth",   1.0,  290.0, 34.5, "panels, sheets, layout, anything large"),
    ("bouncy",   1.0,  430.0, 26.0, "affirmative confirmations, playful reveals"),
    ("exit",     1.0,  910.0, 66.2, "dismissals and removals; overdamped so it CANNOT overshoot"),
]

print(f"{'name':8} {'w0(rad/s)':>10} {'zeta':>7} {'f(Hz)':>7} {'overshoot':>10} {'settle(ms)':>11} {'pts':>4} {'err':>8}")
results = {}
for name, m, k, c, _intent in SPRINGS:
    f, w0, zeta = spring_progress(m, k, c)
    T = settle_time(f, w0, zeta)
    ov = overshoot(f, T)
    pts, err = sample_linear(f, T)
    css = to_css(f, T, pts)
    ms = int(round(T * 1000))
    results[name] = (css, ms)
    print(f"{name:8} {w0:10.3f} {zeta:7.4f} {w0/(2*math.pi):7.3f} {ov*100:9.3f}% {ms:11d} {len(pts):4d} {err:8.5f}")

print()
for name, (css, ms) in results.items():
    print(f"--- {name}  duration {ms}ms")
    print(css)
    print()
