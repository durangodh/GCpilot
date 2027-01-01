"""Slowing down early for a red light that the road camera sees (SignalCamera 3), the reference's: gently, never more than TARGET_ACCEL, and
never to a stop. Where to stop is the driving model's.

A light counts while it can stand over the car's own road: its size gives a range of distances, and over one of them it has to be 3 to 9 m
high and between the road's edges, or close beside the car's lane. At night only the lamp is seen and not how far it is; two of them side by
side are needed then. Another way's light can still look like the car's own."""
import math
from dataclasses import dataclass
from itertools import combinations

import numpy as np

from openpilot.common.transformations.orientation import rot_from_euler
from openpilot.selfdrive.modeld.signal_light import GREEN, RED
from s20.jetson.light.wire import FOCAL, HEIGHT, WIDTH

LANE_MARGIN = 3.5        # m beside the car's lane
V_MIN, V_MAX = 5 / 3.6, 82 / 3.6
LEAD_M = 50.             # a car ahead this close is followed instead
DRIVER_S = 10.           # after a pedal
TARGET_ACCEL = -.5
RAMP, RAMP_OFF = .25, .5  # m/s^3
OFF_ACCEL = 1.            # m/s^2
NIGHT = 'night_lamp_core'


def corridor(distances, model, margin=LANE_MARGIN, inset=False, edges=True):
  """the road's left and right side and its height at these distances, by the car's lane and the road's edges as far as the model is sure of
  them. inset: by its doubt narrower -> left, right, z, where it is known, by the lane too; or None"""
  def pair(curves, stds, lanes):
    if len(curves) != 2 or len(stds) != 2 or not all(math.isfinite(s) and 0 <= s <= (1. if inset and not lanes else .5) for s in stds):
      return None
    sides = []
    for curve in curves:
      x, y, z = (np.asarray(a, dtype=float) for a in (curve.x, curve.y, curve.z))
      if len(x) < 2 or y.shape != x.shape or z.shape != x.shape or not all(np.isfinite(a).all() for a in (x, y, z)) or np.any(np.diff(x) <= 0):
        return None
      sides.append((np.interp(distances, x, y), np.interp(distances, x, z), (distances >= x[0]) & (distances <= x[-1])))
    (left, zl, kl), (right, zr, kr) = sides
    return left, right, (zl + zr) / 2, kl & kr & (right - left >= 2.) & (right - left <= (5. if lanes else 20.))

  road = pair(model.roadEdges, model.roadEdgeStds, False) if edges else None
  if road is not None:
    left_in, right_in = .3 + 2 * np.asarray(model.roadEdgeStds) if inset else (.3, .3)
    left, right, z, known = road
    left, right = left + left_in, right - right_in
    road = left, right, z, known & (right - left >= 2.) if inset else known
  lane = None
  if len(model.laneLines) == len(model.laneLineProbs) == len(model.laneLineStds) == 4 and all(.8 <= model.laneLineProbs[i] <= 1. for i in (1, 2)):
    lane = pair(list(model.laneLines)[1:3], list(model.laneLineStds)[1:3], True)
  if lane is None:
    return None if road is None else (*road, False)
  left, right, z, known = lane
  if road is not None:
    known = known & road[3] & (np.maximum(left, road[0]) < np.minimum(right, road[1]))
  left, right = left - margin, right + margin
  if road is not None:
    left, right = np.maximum(left, road[0]), np.minimum(right, road[1])
  return left, right, z, known, True


def ray(u, v, rpy):
  """the direction of a pixel, 1 m ahead; None: not ahead"""
  r = rot_from_euler(rpy).T @ np.array([1., (u - WIDTH / 2) / FOCAL, (v - HEIGHT / 2) / FOCAL])
  return r / r[0] if r[0] > 0 else None


def red_ray(box, rpy):
  """of the red lamp, the left end"""
  return ray(box[0] + .125 * (box[2] - box[0]), (box[1] + box[3]) / 2, rpy)


def housing_range(box, rpy, model):
  """where a light this big can be over the road -> m, m; or None"""
  w, h = box[2] - box[0], box[3] - box[1]
  if not (16 <= w <= 160 and 4 <= h <= 50 and 2.6 <= w / h <= 6.8) or (r := red_ray(box, rpy)) is None:
    return None
  ds = np.linspace(FOCAL * .7 / w, FOCAL * 2.5 / w, 65)  # 0.7 to 2.5 m wide
  if (road := corridor(ds, model)) is None:
    return None
  left, right, z, known, _ = road
  side, height = r[1] * ds, z - r[2] * ds
  there = ds[known & (side >= left) & (side <= right) & (height >= 3.) & (height <= 9.)]
  if len(there) < 3 or there[0] < 25 or there[-1] > 140:
    return None
  return float(there[0]), float(there[-1])


def night_range(box, rpy, model):
  """where a lamp in this direction can be over the road, not how far it is -> m, m; or None"""
  if (r := red_ray(box, rpy)) is None:
    return None
  ds = np.arange(25., 191.)
  if (road := corridor(ds, model, inset=True)) is None:
    return None
  left, right, z, known, _ = road
  side, height, pixel = r[1] * ds, z - r[2] * ds, ds / FOCAL
  there = np.flatnonzero(known & (height >= 3. + pixel) & (height <= 9. - pixel) & (side >= left + pixel) & (side <= right - pixel))
  if len(there) < 21 or there[-1] - there[0] != len(there) - 1:
    return None
  return float(ds[there[0]]), float(ds[there[-1]])


def beside_lane(box, distance, rpy, model):
  """how far beside the middle of the car's lane its ends are over the whole range, in half lanes -> least, most; or None"""
  lo, hi = distance
  ds = np.unique([lo, hi, *(x for curve in (*model.roadEdges, *model.laneLines) for x in curve.x if lo < x < hi)])
  road, lane = corridor(ds, model, 0.), corridor(ds, model, 0., edges=False)
  if road is None or lane is None or not road[4] or not road[3].all() or not lane[3].all():
    return None
  left, right = lane[:2]
  half = (right - left) / 2
  y = (box[1] + box[3]) / 2
  ends = ray(box[0], y, rpy), ray(box[2], y, rpy)
  if np.any(half < 1.) or None in [None if e is None else 0 for e in ends]:
    return None
  at = np.array([(e[1] * ds - (left + right) / 2) / half for e in ends])
  return float(at.min()), float(at.max())


def over_lane(reds, greens, rpy, model):
  """reds and greens at once: the reds over the car's lane count where every green is well beside it -> their ids, the greens'; or None"""
  reach = {}
  for light, distance, box in reds:
    if (at := beside_lane(box, distance, rpy, model)) is not None:
      reach[light.id] = max(abs(v) for v in at)
  own = tuple(sorted(i for i, v in reach.items() if v <= .75))
  if not own:
    own = tuple(sorted(i for i, v in reach.items() if v <= 1.25))
    if len(own) < 2:
      return None
  farthest = max(reach[i] for i in own)
  for _, distance, box in greens:
    at = beside_lane(box, distance, rpy, model)
    if at is None or at[0] <= 0 <= at[1]:
      return None
    nearest = min(abs(v) for v in at)
    if nearest < 1.75 or nearest - farthest < .5 or any(overlap(box, red) for _, _, red in reds):
      return None
  return own, tuple(sorted(light.id for light, _, _ in greens))


def overlap(a, b):
  return min(a[2], b[2]) > max(a[0], b[0]) and min(a[3], b[3]) > max(a[1], b[1])


def lead_near(radar_state):
  return any(lead.status and not lead.dRel > LEAD_M for lead in (radar_state.leadOne, radar_state.leadTwo))


@dataclass
class Anchor:
  """a lamp at night, as it was seen itself last"""
  seconds: float
  diameter: int
  box: tuple


class SignalPrepare:
  MAX_AGE, MAX_GAP, NIGHT_AGE = .2, .25, .35  # s
  ANCHOR_S = .5
  CONFIRM_S, CONFIRM_N = .6, 4

  def __init__(self):
    self.seen = (None, -1, -math.inf)  # session, frame, seconds
    self.driver_until = -math.inf
    self.reset()

  def reset(self, keep_anchors=False):
    if not keep_anchors:
      self.anchors = {}
    self.streaks = {}          # id -> since, pictures
    self.group = None          # what of it counts, since, pictures
    self.group_since, self.group_n = None, 0
    self.night_at = -math.inf
    self.active = False
    return False

  def night_box(self, light, seconds):
    """a lamp seen itself, or found again close to where it was; the lamp alone"""
    anchor = self.anchors.get(light.id)
    if anchor is None:
      return None
    box = light.box
    if light.source == NIGHT:
      d = light.core_diameter
      if not 3 <= d <= 22 or anchor.seconds != seconds:
        return None
    elif light.source == 'causal_template' and light.match_score >= .9:
      d, old = anchor.diameter, anchor.box
      if (abs(box[0] + box[2] - old[0] - old[2]) > 4 * d or abs(box[1] + box[3] - old[1] - old[3]) > 4 * d
          or not .8 <= (box[2] - box[0]) / (old[2] - old[0]) <= 1.25 or not .8 <= (box[3] - box[1]) / (old[3] - old[1]) <= 1.25):
        return None
    else:
      return None
    x, y = box[0] + .125 * (box[2] - box[0]), (box[1] + box[3]) / 2
    return x - d / 2, y - d / 2, x + d / 2, y + d / 2

  def update(self, now, seen, ok, v_ego, pedal, rpy, model):
    """seen: signal_light.Seen. ok: the car drives itself on a straight road with no car close ahead, and the model does not stop it already
    -> slow down"""
    if pedal:
      self.driver_until = now + DRIVER_S
    if not ok or pedal or not V_MIN < v_ego < V_MAX or now < self.driver_until or seen is None:
      return self.reset()
    lights, seconds = seen.lights, seen.seconds
    night = self.group is not None and self.group[0] == 'night' or any(
      t.age == 0 and t.raw == RED and (t.source == NIGHT or t.id in self.anchors) for t in lights)
    if now < seconds:
      return self.reset()
    if now - seconds > (self.NIGHT_AGE if night else self.MAX_AGE):
      # the same picture grown old is no new look at the road: what was confirmed waits for the next one, and nothing is done meanwhile
      if (seen.session, seen.frame, seconds) == self.seen and now - seconds <= self.MAX_GAP + self.MAX_AGE:
        self.active = False
        return False
      return self.reset()
    session, frame, last = self.seen
    fresh = (seen.session, seen.frame, seconds) != self.seen
    if fresh:
      if seen.session != session:
        self.reset()
      elif seen.frame <= frame or seconds <= last:
        return self.reset()
      elif seconds - last > self.MAX_GAP:
        self.reset()
      self.seen = (seen.session, seen.frame, seconds)
    self.anchors = {i: a for i, a in self.anchors.items() if 0 <= seconds - a.seconds <= self.ANCHOR_S}
    if night:
      if any(t.age == 0 and t.raw == GREEN and .25 * WIDTH <= (t.box[0] + t.box[2]) / 2 <= .8 * WIDTH for t in lights):
        return self.reset()
      for t in lights:
        d, box = t.core_diameter, t.box
        if (fresh and t.age == 0 and t.raw == RED and t.source == NIGHT and t.quality >= .5 and 3 <= d <= 22
            and abs(box[2] - box[0] - 4 * d) <= 2 and abs(box[3] - box[1] - 2 * d) <= 2):
          self.anchors[t.id] = Anchor(seconds, d, box)

    reds, greens = [], []
    for t in lights:
      if t.age != 0 or t.state not in (RED, GREEN) or t.raw != t.state or not (night or t.source == 'detected') or t.observations < 3 or t.quality < .5:
        continue
      distance = (night_range if night else housing_range)(t.box, rpy, model)
      if distance is None:
        continue
      if t.state == GREEN:
        greens.append((t, distance, t.box))
      elif t.red_score >= .4 and t.green_score < .08:
        box = self.night_box(t, seconds) if night else t.box
        if box is not None:
          reds.append((t, distance, box))
    least = 2 if night else 1
    if not least <= len(reds) <= 4:
      if night and len(reds) < least and seconds - self.night_at <= self.NIGHT_AGE:
        self.active = False
        return False
      return self.reset(keep_anchors=True)
    if max(d[0] for _, d, _ in reds) >= min(d[1] for _, d, _ in reds):
      return self.reset()
    for (_, _, a), (_, _, b) in combinations(reds, 2):  # in one row, of one size, not one lamp twice
      wide, narrow = max(a[2] - a[0], b[2] - b[0]), min(a[2] - a[0], b[2] - b[0])
      if overlap(a, b) or wide > 2 * narrow or abs(a[1] + a[3] - b[1] - b[3]) > 4 * max(a[3] - a[1], b[3] - b[1]):
        return self.reset()
    group = ('night' if night else 'day', (), ())
    if greens:
      both = over_lane(reds, greens, rpy, model)
      if both is None:
        return self.reset()
      group = ('both', *both)

    # each light by itself and, with greens, the same ones on both sides: in CONFIRM_N pictures over CONFIRM_S
    if group != self.group:
      if self.group is not None and (self.group[0] == 'night') != night:
        self.streaks = {}
      self.group, self.group_since, self.group_n = group, None, 0
    ids = {t.id for t, _, _ in reds}
    self.streaks = {i: s for i, s in self.streaks.items() if i in ids}
    if fresh:
      if night:
        self.night_at = seconds
      self.group_since = seconds if self.group_since is None else self.group_since
      self.group_n += 1
      for i in ids:
        since, n = self.streaks.get(i, (seconds, 0))
        self.streaks[i] = (since, n + 1)
    sure = {i for i, s in self.streaks.items() if self.confirmed(*s, seconds)}
    self.active = len(sure) >= least
    if greens:
      self.active = self.active and sure >= set(group[1]) and self.confirmed(self.group_since, self.group_n, seconds)
    return self.active

  def confirmed(self, since, n, seconds):
    return since is not None and n >= self.CONFIRM_N and seconds - since >= self.CONFIRM_S - 1e-9


class PrepareAccel:
  """the most accel while it slows down: from the one before down to TARGET_ACCEL, and up again after it"""
  def __init__(self):
    self.cap = None

  def update(self, active, previous, dt):
    """-> m/s^2, or None"""
    if active:
      self.cap = max(TARGET_ACCEL, (max(TARGET_ACCEL, previous) if self.cap is None else self.cap) - RAMP * dt)
    elif self.cap is not None:
      self.cap += RAMP_OFF * dt
      if self.cap > OFF_ACCEL:
        self.cap = None
    return self.cap
