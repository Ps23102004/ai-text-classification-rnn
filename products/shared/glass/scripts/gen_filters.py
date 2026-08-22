#!/usr/bin/env python3
"""Generate products/shared/glass/svg/filters.svg from the optical model in DESIGN.md 2.1-2.3.

h(d) = sin(pi/2 d)            surface height across the bevel, d=0 at rim, d=1 at flat
m(d) = h'(d)/h'(0) = cos(pi/2 d)   tangential displacement magnitude
byte = round(255 * (0.5 + 0.5 * s * m(d)))    s = +1 near the low edge, -1 near the high edge

Stop positions are m() sampled on a ladder clustered at the rim where curvature is high.
The ladder reproduces DESIGN.md 2.3's shipped md stop list exactly.
"""
import math
import re

LADDER = [0.0, 0.12, 0.25, 0.42, 0.62, 0.82, 1.0]     # normalised depth into the bevel
BUCKETS = [                                            # id, bevel (fraction of box), feDisplacementMap scale
    ("sm", 0.22, 0.075),
    ("md", 0.12, 0.055),
    ("lg", 0.06, 0.030),
]

def m(t):
    return math.cos(math.pi / 2 * t) if t < 1 else 0.0

def stops(bevel):
    """(offset, byte) pairs across the full 0..1 axis, both rims."""
    out = []
    for t in LADDER:                       # low edge: byte 255 -> 128
        out.append((t * bevel, round(255 * (0.5 + 0.5 * m(t)))))
    for t in reversed(LADDER):             # high edge: byte 128 -> 0
        out.append((1 - t * bevel, round(255 * (0.5 - 0.5 * m(t)))))
    return out

def fmt_off(o):
    s = f"{o:.4f}".rstrip("0").rstrip(".")
    return s if s else "0"

def map_datauri(bevel):
    """The displacement map as a standalone SVG in a data: URI.

    feImage href='#internal-element' is a no-op in Chromium (verified 141), so the map
    cannot be a <symbol> in this document -- it has to be a real image. It is still
    resolution independent: viewBox 0 0 100 100 + preserveAspectRatio='none' stretches
    it to whatever box the filter is applied to, so one URI serves every element size.
    """
    st = stops(bevel)
    # The unused channels of each ramp, and the base, are 255 -- NOT 128.
    #
    # multiply is a*b/255 per channel, so a 128 base multiplied by a 128 ramp
    # gives 64, and the second ramp halves it again to 32. The neutral of the
    # map then sits at 32 rather than 128, and because feDisplacementMap reads
    # (channel/255 - 0.5) as the offset, every pixel ends up displaced the same
    # way: the pane slides its backdrop sideways instead of bending it at the
    # rim. Measured before this fix: centre R=G=32, x range squeezed into
    # 3..62, all of it below neutral.
    #
    # With 255 in the unused channels multiply is an identity there, so R is
    # carried by the x ramp alone and G by the y ramp alone. Measured after:
    # centre R=G=128 exactly, left R=246, right R=9 -- symmetric about neutral,
    # no displacement at the centre, opposite bend at each edge. B stays 255
    # and is ignored; feDisplacementMap reads R for x and G for y.
    gx = "".join(f"<stop offset='{fmt_off(o)}' stop-color='rgb({b},255,255)'/>" for o, b in st)
    gy = "".join(f"<stop offset='{fmt_off(o)}' stop-color='rgb(255,{b},255)'/>" for o, b in st)
    svg = (
        "<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 100 100' preserveAspectRatio='none'>"
        "<defs>"
        f"<linearGradient id='x' x1='0' y1='0' x2='1' y2='0'>{gx}</linearGradient>"
        f"<linearGradient id='y' x1='0' y1='0' x2='0' y2='1'>{gy}</linearGradient>"
        "</defs>"
        "<rect width='100' height='100' fill='rgb(255,255,255)'/>"
        "<rect width='100' height='100' fill='url(#x)' style='mix-blend-mode:multiply'/>"
        "<rect width='100' height='100' fill='url(#y)' style='mix-blend-mode:multiply'/>"
        "</svg>"
    )
    # Percent-encode only what a URL parser or an XML attribute would choke on. Everything
    # else is left legible so the map can be read and checked by eye.
    enc = (svg.replace("%", "%25").replace("<", "%3C").replace(">", "%3E")
              .replace("#", "%23").replace('"', "%22").replace(" ", "%20"))
    return "data:image/svg+xml;charset=utf-8," + enc

def stop_table(bevel):
    rows = []
    for o, b in stops(bevel):
        rows.append(f"       offset {fmt_off(o):<8} byte {b:>3}")
    return "\n".join(rows)

parts = []
for name, bevel, scale in BUCKETS:
    parts.append(f"""
    <!-- ==================================================================
         #lg-refract-{name}   bevel {bevel*100:g}% of the box   scale {scale}
         m(d) sampled on the rim-clustered ladder {LADDER}:
{stop_table(bevel)}
         ================================================================== -->
    <filter id="lg-refract-{name}"
            x="0" y="0" width="100%" height="100%"
            filterUnits="objectBoundingBox"
            primitiveUnits="objectBoundingBox"
            color-interpolation-filters="sRGB">

      <!-- 1. paint the lens map across the whole filter region. -->
      <feImage href="{map_datauri(bevel)}"
               x="0" y="0" width="1" height="1"
               preserveAspectRatio="none" result="LENS-{name}"/>

      <!-- 2. soften the map by about half a device pixel. A hard map stair-steps the
              displaced backdrop; blurring the MAP (a tiny bitmap) instead of the
              backdrop (expensive) is the trick. -->
      <feGaussianBlur in="LENS-{name}" stdDeviation="0.004" result="LENSS-{name}"/>

      <!-- 3. bend the backdrop. primitiveUnits="objectBoundingBox" makes scale a
              fraction of the box diagonal, so the bend stays proportional at every
              element size. -->
      <feDisplacementMap in="SourceGraphic" in2="LENSS-{name}"
                         scale="{scale}"
                         xChannelSelector="R" yChannelSelector="G"/>
    </filter>
""")

doc = f"""<?xml version="1.0" encoding="UTF-8"?>
<!--
  LIQUID GLASS : REFRACTION FILTERS
  products/shared/glass/svg/filters.svg          GENERATED, do not hand edit
  regenerate:  python3 scripts/gen_filters.py svg/filters.svg
  optical model: DESIGN.md 2.1 to 2.3

  Three filters, one per bevel bucket, named by the lens-sm / lens-md / lens-lg custom
  properties in tokens.css and consumed by material.css inside each layer's
  backdrop-filter chain.

  HOW TO USE THIS FILE
    A fragment only reference, backdrop-filter: url("%23lg-refract-md"), resolves against
    the CURRENT document, never against this file. So this markup has to be IN the page.
    Two supported ways:
      1. js/material.js injects it on import (it holds a byte identical copy).
      2. Paste the svg element below into the product's base template, before the first
         glass element. material.js then finds it and injects nothing.
    An external reference, url("svg/filters.svg%23lg-refract-md"), does NOT work for
    backdrop-filter in Chromium and must not be used.

  WHY THE MAP IS A data: URI AND NOT A symbol
    DESIGN.md 2.3 shows the map as a symbol with id lg-map-md and feImage href="%23lg-map-md".
    Verified in the target Chromium (141.0.7390.37): feImage pointed at an internal element
    renders NOTHING. The filter silently becomes a pass through and the glass ships as a
    plain frosted rectangle, which is exactly the lie DESIGN.md 2.5 forbids. The identical
    map as a data: URI displaces correctly. The gradient stop lists below are byte for byte
    the ones in DESIGN.md 2.3; only the delivery changed.

  SIGN CONVENTION, verified by measurement rather than assumed
    A constant map of rgb(255,128,128) over a 400x200 box at scale 0.055 moves the backdrop
    +9px in x. So byte 255 at the LEFT rim samples from outside the pane, and byte 0 at the
    RIGHT rim likewise: the pane magnifies, and the compression band sits just inside the
    bevel. Chromium's backdrop image extends past the element box, so this does not produce
    the transparent fringe DESIGN.md 2.1 warns about (measured: real backdrop content, not
    transparency, in the outer 9px). The mirrored sign was built and compared; it tears the
    top and bottom edges into visible stubs. These bytes are the ones that look like glass
    in this engine.

  aria-hidden, focusable="false" and width/height 0 keep it out of layout and out of the
  accessibility tree.
-->
<svg xmlns="http://www.w3.org/2000/svg" class="lg-filters"
     aria-hidden="true" focusable="false"
     width="0" height="0" style="position:absolute;width:0;height:0;overflow:hidden">
  <defs>
{"".join(parts)}  </defs>
</svg>
"""

for _c in re.findall(r"<!--(.*?)-->", doc, re.S):
    assert "--" not in _c, "XML comments may not contain a double hyphen: " + _c[:120]

import pathlib, sys
# Default to the real destination resolved from THIS script's location, not from
# the caller's cwd. Running `python3 scripts/gen_filters.py` with no argument used
# to drop a stray filters.svg wherever you happened to be standing, and a second
# copy of a generated file is a copy that will drift.
DEFAULT = pathlib.Path(__file__).resolve().parent.parent / "svg" / "filters.svg"
out = pathlib.Path(sys.argv[1]) if len(sys.argv) > 1 else DEFAULT
out.parent.mkdir(parents=True, exist_ok=True)
out.write_text(doc, encoding="utf-8")
print(f"wrote {out}  ({len(doc)} bytes)")
for name, bevel, scale in BUCKETS:
    print(f"  {name}: bevel {bevel*100:g}%  scale {scale}  stops {len(stops(bevel))}")
