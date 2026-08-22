import math
# Lens height profile across the bevel: h(d) = sin(pi/2 * d), d = 0 at rim, 1 at end of bevel.
# Tangential displacement magnitude m(d) = h'(d)/h'(0) = cos(pi/2 * d)  -> 1 at rim, 0 at bevel end.
# Encoded into a channel as v = 0.5 + 0.5 * s * m(d), s = +1 or -1 (inward direction).
BEVEL = 0.16   # bevel width as a fraction of the box's half-extent... see below
def m(d): return math.cos(math.pi/2*d) if d < 1 else 0.0

print("Tier-1 separable map: 1-D profile across the FULL width, bevel = %.0f%% of the width each side" % (BEVEL*100))
print("stops (offset%%, channel value 0..1, byte):")
stops=[]
N=9
for i in range(N):
    u = i/(N-1)                              # 0..1 across the width
    du = min(u, 1-u)/BEVEL                   # normalized depth into the bevel from nearest edge
    s  = 1.0 if u < 0.5 else -1.0            # displace INWARD (toward centre) on both sides
    v  = 0.5 + 0.5*s*m(du)
    stops.append((u,v))
    print(f"   {u*100:6.2f}%   v={v:.4f}   byte={round(v*255):3d}")

# denser stop set actually used (13 stops, tighter near the rim where curvature is high)
offs = [0.0,0.02,0.04,0.07,0.11,0.16,0.30,0.50,0.70,0.84,0.89,0.93,0.96,0.98,1.0]
print("\nshipped stop set (15 stops, clustered at the rim):")
parts=[]
for u in offs:
    du = min(u,1-u)/BEVEL
    s  = 1.0 if u < 0.5 else (-1.0 if u > 0.5 else 0.0)
    v  = 0.5 + 0.5*s*m(du)
    b  = round(v*255)
    parts.append(f"<stop offset='{u:.2f}' stop-color='rgb({b},128,128)'/>")
    print(f"   offset {u:.2f}  v={v:.4f}  byte={b}")
print("\nX-channel gradient markup:")
print("<linearGradient id='lgx' x1='0' y1='0' x2='1' y2='0'>")
for p in parts: print("  "+p)
print("</linearGradient>")

print("\n=== specular conic stops: I = max(0,cos(dtheta))^p ===")
for p in (8,14,22):
    row=[(dd, max(0.0,math.cos(math.radians(dd)))**p) for dd in (0,10,20,30,45,60,90)]
    print(f"  p={p:>2}: " + "  ".join(f"{d}deg={v:.4f}" for d,v in row))
p=14
print("\n  shipped p=14, alphas = gain * I, conic offsets (deg -> % of turn):")
for dd in (0,10,20,30,45,60,90):
    print(f"    {dd:3d}deg = {dd/360*100:6.2f}%   I={max(0.0,math.cos(math.radians(dd)))**p:.4f}")
