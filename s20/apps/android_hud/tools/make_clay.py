#!/usr/bin/env python3
"""Makes assets/tesla_clay.bin, the smooth clay models of everybody else in 테슬라모드: a car, a truck, a motorcycle and a
person. In: the clay_vehicles.npz of the reference (MIT, as this repository): of each kind its points (x right, y up, z ahead,
as shares of a scale), how light each of them is, and quads. Out: per kind the metres of one step, how many corners and how many
indices, the corners (three int16 around its middle, z backwards, and the light 0..255) and triangles.

    python3 make_clay.py clay_vehicles.npz ../app/src/main/assets/tesla_clay.bin"""
import struct
import sys

import numpy as np


def main(source, target):
  data, out = np.load(source), [struct.pack("<IHH", 0x594C4354, 1, 4)]  # "TCLY"
  for kind in ("car", "truck", "moto", "ped"):
    p, quads = data[kind + "_points"].astype(float) * float(data[kind + "_scale"]) / 32767, data[kind + "_quads"].astype(np.uint16)
    p[:, 2] = (p[:, 2].min() + p[:, 2].max()) / 2 - p[:, 2]
    unit = np.abs(p).max() / 32767
    corners = np.zeros(len(p), [("p", "<i2", 3), ("light", "u1"), ("none", "u1")])
    corners["p"], corners["light"] = np.round(p / unit), data[kind + "_light"]
    indices = np.concatenate([quads[:, [0, 1, 2]], quads[:, [0, 2, 3]]], 1).ravel().astype("<u2")
    out += [struct.pack("<fII", unit, len(corners), len(indices)), corners.tobytes(), indices.tobytes()]
  with open(target, "wb") as file:
    file.write(b"".join(out))


if __name__ == "__main__":
  main(*sys.argv[1:])
