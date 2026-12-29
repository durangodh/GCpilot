#!/usr/bin/env python3
"""Makes assets/tesla_others.bin, the shapes of 테슬라모드 that are not cars: a truck, a motorcycle with its rider and a
person, from boxes with round edges, cylinders and capsules. Same parts and vertices as tesla_car.bin (dark, tire, rim,
paint, plate, head, tail, glass; three shorts for the place, three bytes for the normal), after each other:
"TOTH", int16 version, int16 models; for each: float size of one unit in m, int32 vertices, int32 indices, 8 x (first
index, count), the vertices (12 bytes each), the indices (uint16). x right, y up, -z ahead; the middle at 0.
    python3 make_others.py ../app/src/main/assets/tesla_others.bin"""
import struct
import sys

import numpy as np

DARK, TIRE, RIM, PAINT, PLATE, HEAD, TAIL, GLASS = range(8)


def grid(point, rows, cols):
  """a closed or open surface point(u, v) -> place, normal; u, v 0..1"""
  p, n, faces = [], [], []
  for i in range(rows + 1):
    for j in range(cols + 1):
      a, b = point(i / rows, j / cols)
      p.append(a)
      n.append(b)
  for i in range(rows):
    for j in range(cols):
      a, b = i * (cols + 1) + j, (i + 1) * (cols + 1) + j
      faces += [(a, b, a + 1), (a + 1, b, b + 1)]
  return np.array(p, float), np.array(n, float), np.array(faces)


def rounded(size, r, taper=0.0, steps=3):
  """a box with round edges, the middle at 0; taper: how much narrower the top is (part of the width)"""
  half = np.array(size, float) / 2
  r = min(r, *half)
  ps, ns, fs, at = [], [], [], 0
  inner = half - r
  angles = np.linspace(-np.pi / 4, np.pi / 4, 2 * steps + 1)
  t = np.tan(angles)
  for axis in range(3):
    for sign in (-1, 1):
      u, v = (axis + 1) % 3, (axis + 2) % 3
      # the sphere's part of this side, its middle row and column drawn apart to the box's size
      coords = [(-inner[u], a) for a in t[:steps + 1]] + [(inner[u], a) for a in t[steps:]]
      rows = [(-inner[v], a) for a in t[:steps + 1]] + [(inner[v], a) for a in t[steps:]]
      m = len(coords)
      for cu, a in coords:
        for cv, b in rows:
          n = np.zeros(3)
          n[axis], n[u], n[v] = sign, a, b
          n /= np.linalg.norm(n)
          c = np.zeros(3)
          c[axis], c[u], c[v] = sign * inner[axis], cu, cv
          ps.append(c + r * n)
          ns.append(n)
      for i in range(m - 1):
        for j in range(m - 1):
          k = at + i * m + j
          fs += [(k, k + m, k + 1), (k + 1, k + m, k + m + 1)]
      at += m * m
  p, n = np.array(ps), np.array(ns)
  if taper:
    p[:, 0] *= 1 - taper * (p[:, 1] + half[1]) / (2 * half[1])
  return p, n, np.array(fs)


def turned(profile, around=20):
  """a body turned about the y axis; profile: [(y, r)] from below"""
  y, r = np.array(profile, float).T
  dy, dr = np.gradient(y), np.gradient(r)

  def point(u, v):
    s, w = u * (len(y) - 1), 2 * np.pi * v
    i = min(int(s), len(y) - 2)
    k = s - i
    a, b = y[i] + (y[i + 1] - y[i]) * k, r[i] + (r[i + 1] - r[i]) * k
    ny, nr = -(dr[i] + (dr[i + 1] - dr[i]) * k), dy[i] + (dy[i + 1] - dy[i]) * k
    n = np.array([nr * np.cos(w), ny, nr * np.sin(w)])
    return (b * np.cos(w), a, b * np.sin(w)), n / max(np.linalg.norm(n), 1e-9)
  return grid(point, len(y) - 1, around)


def capsule(a, b, ra, rb, around=12):
  """round ends, from place a (radius ra) to b (rb)"""
  a, b = np.array(a, float), np.array(b, float)
  long = np.linalg.norm(b - a)
  e = np.linspace(-np.pi / 2, 0, 5)
  profile = [(ra * np.sin(x), max(ra * np.cos(x), 1e-3)) for x in e] + [(long + rb * np.sin(x), max(rb * np.cos(x), 1e-3)) for x in -e[::-1]]
  p, n, f = turned(profile, around)
  y = (b - a) / long
  x = np.cross(y, (0, 0, 1) if abs(y[2]) < .9 else (1, 0, 0))
  x /= np.linalg.norm(x)
  frame = np.stack([x, y, np.cross(x, y)])
  return p @ frame + a, n @ frame, f


def wheel(x, z, r, width):
  """tire and rim, the axle along x"""
  w = width / 2
  tire = turned([(-w, r * .55), (-w, r * .92), (-w * .7, r), (w * .7, r), (w, r * .92), (w, r * .55)], 22)
  rim = turned([(-w * .8, 1e-3), (-w * .85, r * .3), (-w * .7, r * .58), (w * .7, r * .58), (w * .85, r * .3), (w * .8, 1e-3)], 22)
  turn = np.array([[0, 1, 0], [1, 0, 0], [0, 0, 1.]])  # y -> x
  return [(part, p @ turn + (x, r, z), n @ turn, f) for part, (p, n, f) in ((TIRE, tire), (RIM, rim))]


def at(part, shape, x=0., y=0., z=0., pitch=0.):
  p, n, f = shape
  c, s = np.cos(pitch), np.sin(pitch)
  turn = np.array([[1, 0, 0], [0, c, s], [0, -s, c]])
  return part, p @ turn + (x, y, z), n @ turn, f


def truck():
  """7.5 m long, 2.35 m wide, 3.05 m high: a box behind a cab"""
  out = [at(PAINT, rounded((2.35, 2.25, 5.35), .07), 0, 1.90, 1.05),        # the box
         at(DARK, rounded((2.1, .34, 7.0), .06), 0, .66, .1),               # the frame
         at(PAINT, rounded((2.2, 1.75, 1.75), .28, .06), 0, 1.38, -2.80),   # the cab
         at(GLASS, rounded((1.96, .72, .5), .12, .05), 0, 1.78, -3.46),
         at(GLASS, rounded((2.215, .55, .8), .12, .05), 0, 1.78, -2.95),
         at(DARK, rounded((2.2, .32, .3), .1), 0, .55, -3.62),
         at(DARK, rounded((2.2, .16, .12), .05), 0, .58, 3.66)]
  for x in (-1, 1):
    out += [at(TAIL, rounded((.34, .15, .06), .03), x * .92, .80, 3.71), at(HEAD, rounded((.36, .2, .08), .03), x * .8, .82, -3.68),
            at(DARK, rounded((.08, .34, .16), .03), x * 1.27, 1.85, -3.35)]
    for z in (-2.55, 1.75, 2.75):
      out += wheel(x * .98, z, .46, .30)
  out.append(at(PLATE, rounded((.5, .16, .03), .01), 0, .80, 3.71))
  # the gap between the two doors of the box
  out.append(at(DARK, rounded((.025, 2.0, .02), .008), 0, 1.90, 3.727))
  return out


def rider():
  """a motorcycle 2.0 m long and who rides it"""
  out = wheel(0, -.72, .31, .13) + wheel(0, .68, .31, .17)
  out += [at(PAINT, rounded((.30, .30, .78), .12), 0, .78, -.18, .08), at(DARK, rounded((.26, .32, .56), .1), 0, .48, 0),
          at(DARK, rounded((.26, .12, .66), .06), 0, .84, .42, -.12), at(TAIL, rounded((.17, .08, .05), .02), 0, .86, .80),
          at(HEAD, rounded((.17, .15, .08), .04), 0, .86, -.66)]
  shapes = [(DARK, capsule((-.34, 1.02, -.50), (.34, 1.02, -.50), .022, .022)),     # the handlebar
            (PAINT, capsule((0, .98, .22), (0, 1.40, .02), .15, .19, 16)),          # the back
            (GLASS, capsule((0, 1.60, -.04), (0, 1.66, -.05), .135, .135, 16))]     # the helmet
  for x in (-1, 1):
    shapes += [(PAINT, capsule((x * .20, 1.40, .02), (x * .30, 1.15, -.20), .062, .052)),
               (PAINT, capsule((x * .30, 1.15, -.20), (x * .31, 1.04, -.46), .05, .042)),
               (DARK, capsule((x * .11, .92, .24), (x * .21, .76, -.16), .085, .068)), (DARK, capsule((x * .21, .76, -.16), (x * .19, .34, .06), .062, .05)),
               (DARK, capsule((x * .055, .31, -.72), (x * .055, .88, -.52), .028, .028))]
  return out + [(part, *shape) for part, shape in shapes]


def person():
  """1.74 m high, in the middle of a step"""
  shapes = [(PLATE, capsule((0, 1.585, -.01), (0, 1.635, -.015), .098, .105, 16)), (PAINT, capsule((0, 1.44, 0), (0, 1.52, 0), .055, .05)),
            (PAINT, capsule((0, 1.02, 0), (0, 1.28, 0), .135, .165, 16)), (PAINT, capsule((-.15, 1.37, 0), (.15, 1.37, 0), .075, .075)),
            (PAINT, capsule((-.06, .94, 0), (.06, .94, 0), .125, .125))]
  for x in (-1, 1):
    shapes += [(PAINT, capsule((x * .205, 1.36, 0), (x * .245, 1.08, x * .07), .055, .045)),
               (PAINT, capsule((x * .245, 1.08, x * .07), (x * .235, .84, x * .01 - .06), .043, .036)),
               (PAINT, capsule((x * .085, .90, 0), (x * .095, .49, -x * .12), .088, .062)),
               (PAINT, capsule((x * .095, .49, -x * .12), (x * .095, .09, -x * .15 + .06), .06, .042)),
               (DARK, capsule((x * .095, .05, -x * .15 + .09), (x * .10, .045, -x * .15 - .09), .045, .038))]
  return [(part, *shape) for part, shape in shapes]


def pack(parts):
  size = max(np.abs(p).max() for _, p, _, _ in parts) / 32000
  vertices, indices, ranges, count = [], [], [], 0
  for part in range(8):
    first = sum(map(len, indices))
    for kind, p, n, f in parts:
      if kind != part:
        continue
      n = n / np.linalg.norm(n, axis=1, keepdims=True)
      one = np.zeros(len(p), np.dtype([("p", "<i2", 3), ("n", "i1", 3), ("pad", "i1", 3)]))
      one["p"], one["n"] = np.round(p / size), np.round(n * 127)
      vertices.append(one.tobytes())
      indices.append((f + count).ravel())
      count += len(p)
    ranges += [first, sum(map(len, indices)) - first]
  assert count < 65536
  told = np.concatenate(indices).astype("<u2")
  return struct.pack("<fii", size, count, len(told)) + struct.pack("<16i", *ranges) + b"".join(vertices) + told.tobytes(), count, len(told) // 3


def main(path):
  data = b"TOTH" + struct.pack("<hh", 1, 3)
  for name, parts in (("truck", truck()), ("motorcycle", rider()), ("person", person())):
    one, vertices, triangles = pack(parts)
    data += one
    print(f"{name}: {vertices} vertices, {triangles} triangles")
  with open(path, "wb") as f:
    f.write(data)
  print(len(data), "bytes")


if __name__ == "__main__":
  main(sys.argv[1])
