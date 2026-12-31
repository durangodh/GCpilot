"""
Whether the driving model takes the road of the nav app's route in a turn that the auto turn control asks for (s20/navi/atc.py).

What is compared is the heading along the way, not the position: the app's position is off by many metres and up to a second old.
The route line around the turn (Naver / TMAP "polyline_near") gives the heading that the road has at each distance from its corner,
the driven way (speed, yaw rate) and the model's path give the car's. The corner of the line is put at the app's distance to the turn,
so that the position is needed only to find the right part of the line. A wide crossing is turned well before or after its middle:
the heading may be any that the route has from LATE_M behind to EARLY_M ahead, give or take TOLERANCE_DEG. Two roads closer
together than that are not told apart.

  "early"   the model turns off into a road before the one of the route
  "wrong"   it turns further than the route, or to the other side
  "missed"  it is past the corner and does not turn
  ""        the same, or nothing to compare: no fresh line, no clear corner in it, the car not yet straight before it
"""
import math

import numpy as np

EARLY_M, LATE_M = 32.0, 22.0
TOLERANCE_DEG = 28.0
OFF_S = 0.4  # it is off for so long
CORNER_SEARCH_M = 40.0  # the corner is looked for so far around the app's distance (its position error along the road)
CORNER_MIN_DEG = 35.0
CORNER_SPAN_M = 15.0
PROFILE_BEFORE_M, PROFILE_AFTER_M = 130.0, 75.0
ALIGN_MIN_M, ALIGN_MAX_M = 18.0, 120.0  # the car goes along the road of the route so far before the corner
ALIGN_YAW_RATE = 0.06  # rad/s, straight
ALIGN_OFF_DEG = 30.0
PLAN_S, PLAN_MIN_M, PLAN_MAX_M = 3.0, 8.0, 40.0
MOVING = 1.0  # m/s
DONE_M = 22.0  # past the corner: the turn is over, another one may follow
LOOK_AFTER_M = 32.0  # and the path is looked at up to there


def _wrap(deg):
  return (np.asarray(deg) + 180.0) % 360.0 - 180.0


def corner_profile(points, projected, segment, distance, side):
  """The route's heading (deg, right +, 0 before the corner) every metre from PROFILE_BEFORE_M before its corner; None: no clear one.
  points: metres east and north; distance: the app's to the turn, from projected on; side: -1 left, 1 right"""
  before = [p for p in points[:segment + 1]]
  xy = np.array(before + [projected] + list(points[segment + 1:]), dtype=float)
  at = np.concatenate(([0.0], np.cumsum(np.hypot(*np.diff(xy, axis=0).T))))
  here = at[len(before)]
  keep = np.concatenate(([True], np.diff(at) > 0.01))
  at, xy = at[keep], xy[keep]
  if len(at) < 3:
    return None
  s = np.arange(0.0, at[-1], 1.0)
  if len(s) < 2 * CORNER_SPAN_M + 10:
    return None
  x, y = np.interp(s, at, xy[:, 0]), np.interp(s, at, xy[:, 1])
  k = 4  # m to each side: the heading there
  i = np.arange(len(s))
  lo, hi = np.maximum(i - k, 0), np.minimum(i + k, len(s) - 1)
  heading = np.degrees(np.unwrap(np.arctan2(x[hi] - x[lo], y[hi] - y[lo])))
  span = int(CORNER_SPAN_M)
  bend = side * (heading[np.minimum(i + span, len(s) - 1)] - heading[np.maximum(i - span, 0)])
  off = np.abs(s - here - distance)
  near = off <= CORNER_SEARCH_M
  if not near.any():
    return None
  score = np.where(near, bend - 0.4 * off, -np.inf)
  c = int(np.argmax(score))
  if bend[c] < CORNER_MIN_DEG:
    return None
  # its middle, where half of the bend is done
  a, b = max(c - span, 0), min(c + span, len(s) - 1)
  half = heading[a] + 0.5 * (heading[b] - heading[a])
  c = a + int(np.argmin(np.abs(heading[a:b + 1] - half)))
  u = np.arange(-PROFILE_BEFORE_M, PROFILE_AFTER_M + 1.0)
  profile = np.interp(u + s[c], s, heading)
  return profile - heading[a], float(s[c] - here)


class RouteCheck:
  def __init__(self):
    self.reset()

  def reset(self):
    self.key = None
    self.profile = None
    self.yaw = None  # deg, the car's heading as the profile counts it; None: not known yet
    self.off_s = 0.0
    self.kind = ""
    self.seen = ""
    self.deviation = 0.0

  def _bounds(self, u):
    """the lowest and highest heading that the route has around each distance from the corner"""
    lo = np.clip(np.round(u - LATE_M + PROFILE_BEFORE_M), 0, len(self.profile) - 1).astype(int)
    hi = np.clip(np.round(u + EARLY_M + PROFILE_BEFORE_M), 0, len(self.profile) - 1).astype(int)
    parts = [self.profile[a:b + 1] for a, b in zip(lo, hi, strict=True)]
    return np.array([p.min() for p in parts]), np.array([p.max() for p in parts])

  def update(self, side, key, distance, window, v_ego, yaw_rate, path_x, path_y, dt, driver=False):
    """side: -1 left, 1 right turn that the route has next; key: which one; distance: m to it, negative past it;
    window: NavigationRouteData._route_window's, None if there is no fresh one; yaw_rate: rad/s, right +; path_*: the model's, right +;
    driver: he steers, his way counts"""
    if key != self.key:
      self.reset()
      self.key = key
    if self.yaw is not None:
      self.yaw += math.degrees(yaw_rate) * dt
    if window is not None and distance > ALIGN_MIN_M:
      points, segment, projected = window
      found = corner_profile(points, projected, segment, distance, side)
      if found is not None:
        self.profile = found[0]
    if self.profile is None:
      return ""
    # along the route's road before the turn: the car's heading is the road's
    if ALIGN_MIN_M < distance < ALIGN_MAX_M and v_ego > MOVING and abs(yaw_rate) < ALIGN_YAW_RATE:
      road = float(np.interp(-distance, np.arange(-PROFILE_BEFORE_M, PROFILE_AFTER_M + 1.0), self.profile))
      if self.yaw is None:
        self.yaw = road
      elif distance > EARLY_M and abs(road - self.yaw) < ALIGN_OFF_DEG:
        self.yaw += (road - self.yaw) * min(1.0, dt / 1.0)
    if self.yaw is None or v_ego < MOVING or distance < -DONE_M:
      return self.kind

    x, y = np.asarray(path_x, dtype=float), np.asarray(path_y, dtype=float)
    seen = ""
    self.deviation = 0.0
    if len(x) > 2 and len(x) == len(y) and np.isfinite(x).all() and np.isfinite(y).all():
      along = np.concatenate(([0.0], np.cumsum(np.hypot(np.diff(x), np.diff(y)))))
      far = min(PLAN_MAX_M, max(PLAN_MIN_M, v_ego * PLAN_S), along[-1])
      if far >= PLAN_MIN_M:
        q = np.arange(2.0, far - 1.9, 2.0)
        ax, ay = np.interp(q - 2.0, along, x), np.interp(q - 2.0, along, y)
        bx, by = np.interp(q + 2.0, along, x), np.interp(q + 2.0, along, y)
        heading = side * (self.yaw + np.degrees(np.arctan2(by - ay, bx - ax)))
        u = q - distance
        if not (u <= LOOK_AFTER_M).any():
          return self.kind
        heading, u = heading[u <= LOOK_AFTER_M], u[u <= LOOK_AFTER_M]
        lo, hi = self._bounds(u)
        lo, hi = (lo, hi) if side > 0 else (-hi, -lo)
        over, under = heading - hi - TOLERANCE_DEG, lo - TOLERANCE_DEG - heading
        # at two points next to each other
        over2, under2 = np.minimum(over[:-1], over[1:]), np.minimum(under[:-1], under[1:])
        if len(over2) and max(over2.max(), under2.max()) > 0:
          if over2.max() >= under2.max():
            n = int(np.argmax(over2))
            total = float((side * self.profile).max())
            seen = "early" if heading[n] <= total + TOLERANCE_DEG and u[n] < 0 else "wrong"
          else:
            seen = "missed" if u[int(np.argmax(under2))] > 0 else "wrong"
          self.deviation = float(max(over2.max(), under2.max()))
    self.off_s = 0.0 if driver else min(OFF_S, self.off_s + dt) if seen else max(0.0, self.off_s - dt)
    if seen:
      self.seen = seen
    if self.kind in ("wrong", "missed"):
      return self.kind  # not again for this turn
    if self.off_s >= OFF_S - 1e-6:
      self.kind = self.seen
    elif self.off_s <= 0.0:
      self.kind = ""
    return self.kind
