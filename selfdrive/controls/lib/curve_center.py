"""In a curve, a light push from the inside of the lane toward its middle.

The driving model keeps to the inside in curves and does not come back by itself: 0.5-0.8 m from the middle for 10 s in
a 135 m right curve, up to 1.2 m in a 49 m one, with 2-3 cm on straight roads (2026-12-26). Only with the inside line
clear and the outside one seen at a lane's width, only for what is over DEADBAND, never past the middle or toward the
inside. The middle is taken from the inside line: in sharp curves the outside one is the less certain (0.5-0.7).
"""
import numpy as np

V_MIN = 30 / 3.6          # m/s
CURVATURE_MIN = 1 / 400.  # 1/m
PROB_INSIDE, PROB_OUTSIDE = 0.8, 0.5  # the lane lines
WIDTH = (2.7, 4.3)        # m
WIDTH_USED = 3.5          # m, the middle is at most half of it from the inside line
WIDTH_CHANGE = 0.6        # m, here to the look-ahead: more is a fork or a merge
LOOKAHEAD_S, LOOKAHEAD_MIN = 0.8, 8.0  # s, m along the model's path
DEADBAND = 0.3            # m inside of the middle
GAIN = 0.6                # m/s^2 per m
LAT_ACCEL_MAX = 0.3       # m/s^2
JERK_ON, JERK_OFF, JERK_CANCEL = 0.3, 0.6, 1.5  # m/s^3


def get_inside(model, v_ego):
  """m the model's path is inside of the lane's middle at the look-ahead and the curve's side (right 1, left -1);
  0, 0 when it is no curve or the lane is not clear"""
  curvature = model.action.desiredCurvature
  lines, probs, path = model.laneLines, model.laneLineProbs, model.position
  if v_ego < V_MIN or abs(curvature) < CURVATURE_MIN or len(lines) < 4 or len(probs) < 4 or not len(path.x):
    return 0.0, 0.0
  outside, inside = (1, 2) if curvature > 0 else (2, 1)
  if probs[inside] < PROB_INSIDE or probs[outside] < PROB_OUTSIDE:
    return 0.0, 0.0
  x = max(LOOKAHEAD_S * v_ego, LOOKAHEAD_MIN)
  left, right = (np.interp([0.0, x], lines[i].x, lines[i].y) for i in (1, 2))
  width = right - left
  if not (WIDTH[0] < width.min() and width.max() < WIDTH[1] and abs(width[1] - width[0]) < WIDTH_CHANGE):
    return 0.0, 0.0
  side = float(np.sign(curvature))
  line = right[1] if side > 0 else left[1]
  return min(width[1], WIDTH_USED) / 2 - side * float(line - np.interp(x, path.x, path.y)), side


class CurveCenter:
  def __init__(self, dt):
    self.dt = dt
    self.target = 0.0
    self.lat_accel = 0.0  # right +, as the curvature

  def update(self, model, model_updated, v_ego, allowed):
    """the curvature to add"""
    if not allowed:
      self.target = 0.0
    elif model_updated:
      inside, side = get_inside(model, v_ego)
      self.target = -side * float(np.clip(GAIN * (inside - DEADBAND), 0.0, LAT_ACCEL_MAX))
    if not allowed:
      jerk = JERK_CANCEL
    else:
      growing = abs(self.target) > abs(self.lat_accel) and self.target * self.lat_accel >= 0.0
      jerk = JERK_ON if growing else JERK_OFF
    self.lat_accel += float(np.clip(self.target - self.lat_accel, -jerk * self.dt, jerk * self.dt))
    return self.lat_accel / max(v_ego, V_MIN) ** 2
