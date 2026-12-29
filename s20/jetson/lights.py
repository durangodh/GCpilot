"""Korean traffic lights: which lamps of the light ahead are lit. For the HUD's picture only.

A small head on the network of cars_server.py finds the lights in the picture (decode), a tiny network of its own reads the
lamps in what is cut out there (Reader), and Signal picks the lights that are meant for us and tells of them only when
several pictures agree: no light is better than a wrong one. Both were taught with train_lights.py.
"""
from collections import deque
from pathlib import Path

import numpy as np

RED, YELLOW, LEFT, GREEN = 1, 2, 4, 8   # lamps, as bits; from left to right on a Korean light
STEP = 8                                # pixels a cell
FOUND = .35                             # how sure the head must be that a light is there
READ = .75                              # and the reader of what is lit
BOTH = .45                              # and the two together
CUT_W, CUT_H = 48, 20
WIDTH = 1.25                            # m, of a light with three or four lamps, about
LOW, HIGH = 2.3, 9.5                    # m over the road: whatever seems to hang elsewhere is no light of ours
NEAR, FAR = 6., 130.                    # m
ASIDE = 13.                             # m from our way at that distance
ROW = 1.7                               # times as far as the nearest one: belongs to the next junction
AGREE = .62                             # share of what one picture says that must be for the same lamps
TWICE, WITHIN = 2, 1.6                  # looks in a row that must agree, and in what time (s)
GONE = 1.3                              # s without the light until nothing is told


def decode(told, least=FOUND):
  """told: 9 x rows x columns. Returns rows of how sure, middle x, y, width, height in the picture's pixels"""
  sure = 1 / (1 + np.exp(-np.clip(told[0], -30, 30)))
  cells = np.argwhere(sure > least)
  out = []
  for i, j in cells[np.argsort(-sure[cells[:, 0], cells[:, 1]])][:200]:
    v = told[5:9, i, j]
    if not np.isfinite(v).all():
      continue
    x, y = (j + .5) * STEP - v[0] * STEP, (i + .5) * STEP - v[1] * STEP
    w, h = 16 * np.exp(min(v[2], 4)), 8 * np.exp(min(v[3], 4))
    if not any(abs(x - o[1]) < (w + o[3]) * .35 and abs(y - o[2]) < (h + o[4]) * .45 for o in out):
      out.append((float(sure[i, j]), float(x), float(y), float(w), float(h)))
  return out[:16]


def cut(picture, x, y, w, h):
  """the light and a little around it: CUT_H x CUT_W x 3 (Y, Cb, Cr as in the JPEG)"""
  u = np.clip(x - .6 * w + (np.arange(CUT_W) + .5) * 1.2 * w / CUT_W - .5, 0, picture.shape[2] - 1.001)
  v = np.clip(y - .7 * h + (np.arange(CUT_H) + .5) * 1.4 * h / CUT_H - .5, 0, picture.shape[1] - 1.001)
  iu, iv = u.astype(int), v.astype(int)
  fu, fv = (u - iu)[None, None], (v - iv)[None, :, None]
  part = picture.astype(np.float32)
  a, b = part[:, iv][:, :, iu], part[:, iv][:, :, iu + 1]
  c, d = part[:, iv + 1][:, :, iu], part[:, iv + 1][:, :, iu + 1]
  return ((a * (1 - fu) + b * fu) * (1 - fv) + (c * (1 - fu) + d * fu) * fv).transpose(1, 2, 0)


class Reader:
  """what is lit: chances of red, yellow, green, green with the left arrow, and of no light or none lit"""
  def __init__(self, path=None):
    w = np.load(path or Path(__file__).parent / "cars" / "lamps.npz")
    self.layers = [(w[f"w{i}"].astype(np.float32), w[f"b{i}"].astype(np.float32)) for i in range(3)]

  def __call__(self, parts):
    x = np.asarray(parts, np.float32).copy()
    x[..., 1:] = (x[..., 1:] - 128) * 2
    x[..., 0] -= 100
    x = (x / 64).reshape(len(x), -1)
    for i, (w, b) in enumerate(self.layers):
      x = x @ w + b
      if i < 2:
        x = np.maximum(x, 0)
    x = np.exp(x - x.max(1, keepdims=True))
    return x / x.sum(1, keepdims=True)


LAMPS = RED, YELLOW, GREEN, LEFT | GREEN, 0


def lamps_of(part, kind):
  """the arrow is lit with the red lamp too: then red shines at the left end and nothing at the right one"""
  if LAMPS[kind] != LEFT | GREEN:
    return LAMPS[kind]
  mid = part[4:-4].astype(np.float32)
  red = np.percentile(mid[:, 4:16, 2] - 128, 90) - np.percentile(mid[:, 4:16, 1] - 128, 50) * .3
  green = -np.percentile(mid[:, -16:-4, 2] - 128, 10)
  return LEFT | RED if red > 28 and red > 1.6 * green else LEFT | GREEN


def _most(a, n):
  return float(np.sort(a, axis=None)[-n:].mean())


def shines(part, lamps):
  """whether that color is really to be seen there. A light whose lamps are all dark in a picture (they flicker, or the sky is
  behind it) looks to the reader like a green one, as most lights are green"""
  mid = np.asarray(part, np.float32)[4:16]
  bright, blue, red = mid[..., 0], mid[..., 1] - 128, mid[..., 2] - 128
  usual, dark = float(np.median(red[:, 6:42])), float(np.median(bright[:, 8:40]))
  if lamps & GREEN:
    green = _most(-red[:, 24:43], 14) + min(usual, 8.)
    other = _most(-red[:, 5:18], 14) + min(usual, 8.)  # the red end must not be as green
    return green > 8 and (green - other > 4 or _most(bright[:, 33:43], 14) - _most(bright[:, 5:15], 14) > 40)
  if lamps & RED:
    return _most(red[:, 5:26], 14) - max(usual, -8.) > 9
  return _most(np.minimum(1.6 * red, -blue)[:, 6:42], 14) > 9 and _most(bright[:, 6:42], 14) > dark + 20


class Signal:
  def __init__(self):
    self.looks, self.told, self.at = deque(maxlen=8), 0, None

  def see(self, t, lights, camera, way=None):
    """lights: [(how sure, lamps, u, v, width)] in the camera's own pixels; camera: places.Camera; way: 2 x n, where we go
    (x, y to the left). Returns {"lamps", "x", "y"} or None"""
    if self.looks and not 0 <= t - self.looks[-1][0] < 3:
      self.__init__()
    here = []
    for sure, lamps, u, v, width in lights:
      ray = np.array([(u - camera.width / 2) / camera.focal, (v - camera.height / 2) / camera.focal, 1.]) @ camera.turn
      if ray[0] < .3:
        continue
      far = WIDTH * camera.focal / max(width, 1.)
      up = -float(camera.turn.T[2] @ camera.shift) + far * ray[2] / ray[0]
      y = far * ray[1] / ray[0]
      off = y - (float(np.interp(far, *way)) if way is not None else 0.)
      if NEAR < far < FAR and LOW < up < HIGH and abs(off) < ASIDE:
        here.append((sure / (1 + (off / 5) ** 2), lamps, far, y))
    if here:
      nearest = min(one[2] for one in here)
      here = [one for one in here if one[2] < ROW * nearest]
      votes = {}
      for weight, lamps, _, _ in here:
        votes[lamps] = votes.get(lamps, 0.) + weight
      best = max(votes, key=votes.get)
      agreed = votes[best] >= AGREE * sum(votes.values())
      main = max((one for one in here if one[1] == best), key=lambda one: one[0])
      self.looks.append((t, best if agreed else 0, main[2], main[3]))
    recent = [one for one in self.looks if one[1] and t - one[0] < WITHIN]
    if len(recent) >= TWICE and len({one[1] for one in recent[-TWICE:]}) == 1:
      self.told = recent[-1][1]
    if self.told and recent:
      self.at = recent[-1]
    if self.at is None or t - self.at[0] > GONE:
      self.told, self.at = 0, None
      return None
    return {"lamps": self.told, "x": round(self.at[2], 1), "y": round(self.at[3], 1)} if self.told else None
