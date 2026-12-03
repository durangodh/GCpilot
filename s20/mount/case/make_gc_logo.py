#!/usr/bin/env python3
"""The GC pilot logo (s20/ui/bootanim/gcpilot.svg) as OpenSCAD 2D outlines for the case's raised logo: the G and C
arcs and the road line from the SVG's stroked paths (round caps, as drawn), in the SVG's units with y up.
PILOT is added in OpenSCAD with text(). Writes gc_logo.scad next to this file.  Needs shapely."""
import math, os
from shapely.geometry import LineString
from shapely.ops import unary_union

W_GC, W_ROAD = 14, 5   # stroke widths in the SVG


def circle_center(p0, p1, r, large, sweep):
  """SVG arc endpoint form -> centre (y down, as SVG)"""
  (x0, y0), (x1, y1) = p0, p1
  mx, my = (x0 + x1) / 2, (y0 + y1) / 2
  dx, dy = (x1 - x0) / 2, (y1 - y0) / 2
  d = math.hypot(dx, dy)
  h = math.sqrt(max(r * r - d * d, 0))
  ux, uy = -dy / d, dx / d
  sign = 1 if large != sweep else -1
  return mx + sign * h * ux, my + sign * h * uy


def arc_points(p0, p1, r, large, sweep, n=120):
  cx, cy = circle_center(p0, p1, r, large, sweep)
  a0 = math.atan2(p0[1] - cy, p0[0] - cx)
  a1 = math.atan2(p1[1] - cy, p1[0] - cx)
  da = a1 - a0
  if sweep:   # SVG sweep 1 = increasing angle (clockwise on screen)
    while da <= 0: da += 2 * math.pi
  else:
    while da >= 0: da -= 2 * math.pi
  if large and abs(da) < math.pi: da += -2 * math.pi if da > 0 else 2 * math.pi
  return [(cx + r * math.cos(a0 + da * i / n), cy + r * math.sin(a0 + da * i / n)) for i in range(n + 1)]


g = arc_points((172.90, 144.00), (186.00, 180.10), 56, 1, 0) + [(140.08, 180.00)]
c = arc_points((307.60, 140.40), (307.60, 219.60), 56, 1, 0)
road = [((1 - t) ** 2 * 90 + 2 * (1 - t) * t * 200 + t * t * 310, (1 - t) ** 2 * 300 + 2 * (1 - t) * t * 270 + t * t * 300)
        for t in [i / 60 for i in range(61)]]
shapes = [LineString(g).buffer(W_GC / 2, quad_segs=12, join_style="round"),
          LineString(c).buffer(W_GC / 2, quad_segs=12),
          LineString(road).buffer(W_ROAD / 2, quad_segs=8)]

out = ["// made by make_gc_logo.py from s20/ui/bootanim/gcpilot.svg: SVG units, y up (y = -y_svg)"]
out.append("module gc_logo_strokes() {")
for sh in shapes:
  for poly in getattr(sh, "geoms", [sh]):
    pts = ", ".join(f"[{x:.2f}, {-y:.2f}]" for x, y in list(poly.exterior.coords)[:-1])
    out.append(f"  polygon([{pts}]);")
out.append("}")
b = unary_union(shapes).bounds
out.append(f"gc_logo_bounds = [[{b[0]:.2f}, {-b[3]:.2f}], [{b[2]:.2f}, {-b[1]:.2f}]];   // the strokes' box (without PILOT)")
open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "gc_logo.scad"), "w").write("\n".join(out) + "\n")
print("strokes box (svg units, y up):", [round(v, 1) for v in (b[0], -b[3], b[2], -b[1])])
