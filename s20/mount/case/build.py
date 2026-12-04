# S20 FE holder: the tray (OpenSCAD "shell") - the EON piece's foot pocket + post/tongue/fin ("add") + the neck's fill - the screw holes ("cuts")
import trimesh, numpy as np
ld = trimesh.load
shell, add, pil, e0 = ld('shell.stl'), ld('add.stl'), ld('cuts.stl'), ld('eon.stl')
nn = np.array([0.93, 0, -0.37]); nn /= np.linalg.norm(nn)                # the magnet face's normal
dep = (e0.vertices @ nn).max() - e0.vertices @ nn
fp = e0.vertices[dep > 12]                                               # the foot: deeper than 12 mm under the face
grow = np.array([[dx, dy, dz] for dx in (-.4, .4) for dy in (-.4, .4) for dz in (-.4, .4)])
foot = trimesh.convex.convex_hull((fp[:, None, :] + grow[None]).reshape(-1, 3))
post_face = 2.5 + 10.0 - 6.4
pocket = trimesh.boolean.intersection([foot, trimesh.creation.box(bounds=[[-90, -90, -60], [90, 90, post_face + 0.04]])], engine='manifold')
body = trimesh.boolean.difference([shell, pocket], engine='manifold')
body = trimesh.boolean.union([body, add], engine='manifold')
# the neck: fill what is left between the case and the EON piece (the pocket is the foot's convex hull, the tongue
# narrower than the piece's channel...). The piece goes on along +z (from the windshield side), so the case may only be
# where no part of it lies at or above (+z): per 0.1 mm column, from 0.3 mm over the piece's highest point there (taken
# over 0.3 mm around, for side play) up to the phone's back plane; within the post's footprint and over the back plate.
from scipy.ndimage import maximum_filter
x0, x1, y0, y1, z0, z1, st = 32.05, 44.8, -14.25, 14.25, 0.0, 12.5, 0.1
xs, ys = np.arange(x0, x1, st) + st / 2, np.arange(y0, y1, st) + st / 2
XX, YY = np.meshgrid(xs, ys, indexing='ij')
org = np.stack([XX.ravel(), YY.ravel(), np.full(XX.size, 80.0)], 1)
loc, ray, _ = e0.ray.intersects_location(org, np.tile([0, 0, -1.0], (len(org), 1)))
top = np.full(len(org), -1e3); np.maximum.at(top, ray, loc[:, 2])
r = 3
disk = np.hypot(*np.mgrid[-r:r + 1, -r:r + 1]) <= r + 1e-6
zbot = np.maximum(np.round((maximum_filter(top.reshape(XX.shape), footprint=disk, mode='nearest') + 0.3) / st) * st, z0)
boxes = []
for i in range(len(xs)):
  j = 0
  while j < len(ys):
    k = j
    while k + 1 < len(ys) and zbot[i, k + 1] == zbot[i, j]: k += 1
    if zbot[i, j] < z1 - 0.2:
      boxes.append(trimesh.creation.box(bounds=[[xs[i] - st / 2 - 0.001, ys[j] - st / 2 - 0.001, zbot[i, j]], [xs[i] + st / 2 + 0.001, ys[k] + st / 2 + 0.001, z1]]))
    j = k + 1
neck = trimesh.boolean.union(boxes, engine='manifold')
body = trimesh.boolean.union([body, neck], engine='manifold')
body = trimesh.boolean.difference([body, pil], engine='manifold')
body = sorted(body.split(only_watertight=False), key=lambda q: -abs(q.volume))[0]
body.export('body.stl')
