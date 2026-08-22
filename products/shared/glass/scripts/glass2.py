import math
M1=[[1.0,0.3963377774,0.2158037573],[1.0,-0.1055613458,-0.0638541728],[1.0,-0.0894841775,-1.2914855480]]
M2=[[4.0767416621,-3.3077115913,0.2309699292],[-1.2684380046,2.6097574011,-0.3413193965],[-0.0041960863,-0.7034186147,1.7076147010]]
def _lin(L,C,h):
    hr=math.radians(h); lab=(L,C*math.cos(hr),C*math.sin(hr))
    lms=[sum(M1[i][j]*lab[j] for j in range(3)) for i in range(3)]; lms=[v**3 for v in lms]
    return [sum(M2[i][j]*lms[j] for j in range(3)) for i in range(3)]
def g(u): u=max(0.,min(1.,u)); return 12.92*u if u<=0.0031308 else 1.055*u**(1/2.4)-0.055
def ug(u): return u/12.92 if u<=0.04045 else ((u+0.055)/1.055)**2.4
def rgb(L,C,h): return [g(v) for v in _lin(L,C,h)]
def inb(L,C,h,e=0.0004): return all(-e<=v<=1+e for v in _lin(L,C,h))
def maxC(L,h):
    lo,hi=0.,.45
    for _ in range(50):
        m=(lo+hi)/2
        if inb(L,m,h): lo=m
        else: hi=m
    return lo
def hx(c): return "#"+"".join(f"{round(v*255):02X}" for v in c)
def Y(c): r,gg,b=(ug(v) for v in c); return .2126*r+.7152*gg+.0722*b
def K(a,b):
    x,y=Y(a),Y(b)
    if x<y: x,y=y,x
    return (x+.05)/(y+.05)
NH=265.
N={k:rgb(L,C,NH) for k,L,C in [("000",1.,0.),("025",.988,.003),("050",.970,.0045),("100",.945,.0065),
  ("150",.908,.009),("200",.852,.012),("300",.735,.016),("400",.615,.0185),("500",.500,.0205),
  ("600",.400,.020),("700",.330,.0185),("750",.290,.0175),("800",.252,.016),("850",.218,.0145),
  ("900",.186,.013),("950",.150,.011),("975",.118,.009),("1000",.070,.006)]}
W=[1.,1.,1.]; BL=[0.,0.,0.]
def stage(b,ck,bk): return [max(0.,min(1.,(((v-.5)*ck+.5)*bk))) for v in b]
def comp(t,a,b): return [a*t[i]+(1-a)*b[i] for i in range(3)]

LAYERS = {
 "L1 light":((.995,.004,265),.55,.94,1.02,[N["150"],W],           "app background only"),
 "L2 light":((.988,.006,265),.68,.86,1.10,[BL,W],                 "arbitrary content incl. images"),
 "L3 light":((.982,.008,265),.80,.90,1.06,[BL,W],                 "arbitrary content, dimmed by page scrim"),
 "L1 dark": ((.255,.014,265),.58,.94,.96, [N["950"],N["800"]],    "app background only"),
 "L2 dark": ((.232,.016,265),.70,.84,.82, [BL,W],                 "arbitrary content incl. images"),
 "L3 dark": ((.214,.018,265),.82,.88,.78, [BL,W],                 "arbitrary content, dimmed by page scrim"),
}
SCRIM=.42
print("=== PER-LAYER ALPHA DERIVED FROM ITS OWN DECLARED BACKDROP BAND ===")
for name,(tk,a,ck,bk,band,note) in LAYERS.items():
    tint=rgb(*tk); light="light" in name; ink=N["800"] if light else N["050"]
    worst=min(band,key=lambda b:K(ink,comp(tint,a,stage(b,ck,bk))))
    out=[]
    for floor in (4.5,7.0):
        lo,hi=0.,1.
        for _ in range(60):
            m=(lo+hi)/2
            if K(ink,comp(tint,m,stage(worst,ck,bk)))>=floor: hi=m
            else: lo=m
        out.append(hi)
    aeff=1-(1-a)*(1-SCRIM)
    ok45 = "yes" if a>=out[0] else "NO"
    ok70 = "yes (bare)" if a>=out[1] else ("yes (needs scrim)" if aeff>=out[1] else "NO")
    print(f"  {name:<9} band={note:<44} worst={hx(worst)}  a>=4.5:{out[0]:.3f} a>=7.0:{out[1]:.3f}  shipped {a:.2f}/scrim {aeff:.3f} -> 4.5 {ok45}, 7.0 {ok70}")

print("\n=== GLASS INK RAMP (compressed) : secondary ink token per layer class ===")
for name,(tk,a,ck,bk,band,note) in LAYERS.items():
    tint=rgb(*tk); light="light" in name
    worst=min(band,key=lambda b:Y(comp(tint,a,stage(b,ck,bk)))) if light else max(band,key=lambda b:Y(comp(tint,a,stage(b,ck,bk))))
    cbg=comp(tint,a,stage(worst,ck,bk))
    cands=["500","600","700"] if light else ["300","200","150"]
    row=" ".join(f"n-{c}:{K(N[c],cbg):5.2f}" for c in cands)
    print(f"  {name:<9} worst composite {hx(cbg)}   {row}")

print("\n=== GAMUT-CORRECTED HEAT RAMP (constant L; chroma = 88% of max in gamut) ===")
for theme,Lc,ink in (("light",.945,N["800"]),("dark",.262,N["050"])):
    cells=[]
    for lab,h,frac in [("carries-3",162,1.00),("carries-2",162,.62),("carries-1",162,.30),
                       ("zero",265,.05),("costs-1",28,.30),("costs-2",28,.62),("costs-3",28,1.00)]:
        C=round(maxC(Lc,h)*.88*frac,4); c=rgb(Lc,C,h)
        cells.append(f"{lab}=oklch({Lc} {C} {h}) {hx(c)} {K(ink,c):.1f}:1{'' if inb(Lc,C,h) else ' OUT'}")
    print(f"  {theme}:\n    " + "\n    ".join(cells))

print("\n=== SWATCH RAMP (legend/bars; no text on it) ===")
for lab,L,C,h in [("carries-3",.55,.118,162),("carries-2",.68,.105,162),("carries-1",.82,.075,162),
                  ("zero",.90,.006,265),("costs-1",.82,.075,32),("costs-2",.68,.145,28),("costs-3",.55,.200,25)]:
    c=rgb(L,C,h); print(f"  {lab:<10} oklch({L} {C} {h}) {hx(c)} {'IN ' if inb(L,C,h) else 'OUT'} vs n-025 {K(c,N['025']):.2f}:1  vs n-900 {K(c,N['900']):.2f}:1")

print("\n=== EXHIBIT A curve colours (must separate in greyscale too) ===")
for lab,L,C,h in [("recall (light)",.505,.115,158),("precision (light)",.540,.195,262),
                  ("recall (dark)",.820,.150,160),("precision (dark)",.795,.100,262)]:
    c=rgb(L,C,h); print(f"  {lab:<18} {hx(c)}  Y={Y(c):.4f}")
print("  greyscale separation light: %.2f  dark: %.2f" % (
    K(rgb(.505,.115,158),rgb(.540,.195,262)), K(rgb(.820,.150,160),rgb(.795,.100,262))))

print("\n=== OPAQUE (reduced-transparency) SURFACES ===")
for lab,s,ink in [("light L1",N["000"],N["800"]),("light L2",N["025"],N["800"]),("light L3",N["000"],N["800"]),
                  ("dark L1",N["850"],N["050"]),("dark L2",N["800"],N["050"]),("dark L3",N["750"],N["050"])]:
    print(f"  {lab:<9} {hx(s)}  primary ink {K(ink,s):5.2f}:1")
