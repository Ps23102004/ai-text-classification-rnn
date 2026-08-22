import math
M1=[[1.0,0.3963377774,0.2158037573],[1.0,-0.1055613458,-0.0638541728],[1.0,-0.0894841775,-1.2914855480]]
M2=[[4.0767416621,-3.3077115913,0.2309699292],[-1.2684380046,2.6097574011,-0.3413193965],[-0.0041960863,-0.7034186147,1.7076147010]]
def _lin(L,C,h):
    hr=math.radians(h); lab=(L,C*math.cos(hr),C*math.sin(hr))
    lms=[sum(M1[i][j]*lab[j] for j in range(3)) for i in range(3)]
    lms=[v**3 for v in lms]
    return [sum(M2[i][j]*lms[j] for j in range(3)) for i in range(3)]
def g(u): u=max(0.,min(1.,u)); return 12.92*u if u<=0.0031308 else 1.055*u**(1/2.4)-0.055
def ug(u): return u/12.92 if u<=0.04045 else ((u+0.055)/1.055)**2.4
def inb(L,C,h,eps=0.0005): return all(-eps<=v<=1+eps for v in _lin(L,C,h))
def rgb(L,C,h): return [g(v) for v in _lin(L,C,h)]
def hx(c): return "#"+"".join(f"{round(v*255):02X}" for v in c)
def Y(c): r,gg,b=(ug(v) for v in c); return .2126*r+.7152*gg+.0722*b
def K(a,b):
    x,y=Y(a),Y(b)
    if x<y: x,y=y,x
    return (x+.05)/(y+.05)
def maxC(L,h,cap=0.40):
    lo,hi=0.0,cap
    for _ in range(60):
        mid=(lo+hi)/2
        if inb(L,mid,h): lo=mid
        else: hi=mid
    return lo
def solveL(C,h,target,bg,dark_dir):
    """find L giving contrast==target against bg; dark_dir=True -> search downward (dark text)"""
    lo,hi=(0.02,0.99)
    for _ in range(80):
        mid=(lo+hi)/2
        c=K(rgb(mid,min(C,maxC(mid,h)),h),bg)
        if (c>target)==dark_dir: lo=mid
        else: hi=mid
    return (lo+hi)/2

NH=265.0
RAMP=[("000",1.000,0.0000),("025",0.988,0.0030),("050",0.970,0.0045),("100",0.945,0.0065),
      ("150",0.908,0.0090),("200",0.852,0.0120),("300",0.735,0.0160),("400",0.615,0.0185),
      ("500",0.500,0.0205),("600",0.400,0.0200),("700",0.330,0.0185),("750",0.290,0.0175),
      ("800",0.252,0.0160),("850",0.218,0.0145),("900",0.186,0.0130),("950",0.150,0.0110),
      ("975",0.118,0.0090),("1000",0.070,0.0060)]
print("=== NEUTRAL RAMP (hue 265) ===")
N={}
for k,L,C in RAMP:
    N[k]=rgb(L,C,NH)
    print(f"  n-{k:<4} oklch({L:.3f} {C:.4f} 265)  {hx(N[k])}  Y={Y(N[k]):.4f}  {'IN' if inb(L,C,NH) else 'OUT'}")

BG_L, BG_D = N["025"], N["900"]
INK_L, INK_D = N["800"], N["050"]
W = [1.,1.,1.]

print("\n=== MAX IN-GAMUT CHROMA at working lightnesses ===")
for h in (262,158,160,78,25,305):
    row=" ".join(f"L{L:.2f}:{maxC(L,h):.3f}" for L in (0.45,0.50,0.55,0.62,0.70,0.76,0.80,0.84))
    print(f"  h={h:<4} {row}")

def fit(h, C, target, bg, dark):
    L=solveL(C,h,target,bg,dark); Cc=min(C,maxC(L,h))
    return L,Cc,rgb(L,Cc,h)

print("\n=== SOLVED TOKENS (L chosen to hit a stated floor) ===")
solved={}
def emit(name,h,C,target,bg,dark,note):
    L,Cc,c=fit(h,C,target,bg,dark); solved[name]=(L,Cc,h,c)
    print(f"  {name:<22} oklch({L:.3f} {Cc:.3f} {h})  {hx(c)}  measured {K(c,bg):.2f}:1  [{note}]")

emit("accent-ink-l",      262,0.190,4.80,BG_L,True, "link/label text, light")
emit("accent-fill-l",     262,0.190,4.80,W,   True, "solid fill carrying WHITE ink, light")
emit("good-ink-l",        158,0.115,4.80,BG_L,True, "text, light")
emit("good-fill-l",       158,0.125,4.80,W,   True, "solid fill + white ink, light")
emit("caution-ink-l",      75,0.115,4.80,BG_L,True, "text, light")
emit("critical-ink-l",     25,0.200,4.80,BG_L,True, "text, light")
emit("critical-fill-l",    25,0.205,4.80,W,   True, "solid fill + white ink, light")
emit("unknown-ink-l",     305,0.075,4.80,BG_L,True, "text, light")
emit("accent-ink-d",      262,0.130,4.80,BG_D,False,"link/label text, dark")
emit("good-ink-d",        160,0.135,4.80,BG_D,False,"text, dark")
emit("caution-ink-d",      82,0.155,4.80,BG_D,False,"text, dark")
emit("critical-ink-d",     25,0.155,4.80,BG_D,False,"text, dark")
emit("unknown-ink-d",     305,0.075,4.80,BG_D,False,"text, dark")

# bright fills that carry DARK ink (caution in both themes; all fills in dark theme)
print("\n=== BRIGHT FILLS carrying near-black ink (n-975) ===")
DARKINK=N["975"]
for name,(L,C,h) in {"caution-fill-l":(0.800,0.155,78),"caution-fill-d":(0.800,0.155,80),
                     "good-fill-d":(0.760,0.145,160),"critical-fill-d":(0.700,0.170,25),
                     "accent-fill-d":(0.760,0.130,262)}.items():
    Cc=min(C,maxC(L,h)); c=rgb(L,Cc,h)
    print(f"  {name:<18} oklch({L:.3f} {Cc:.3f} {h})  {hx(c)}  dark-ink {K(DARKINK,c):5.2f}:1   vs dark-bg {K(c,BG_D):5.2f}:1")
