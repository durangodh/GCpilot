"""The speed the driving model slows down to for a curve ahead, for the screen and the HUD phone only (curveSpeedKph).

The model slows for curves in its own speed plan, no curve speed is set (see longitudinal_planner_np.py). Shown while that
plan is the one in use and is slower at the curve than now, and on through the curve until the car speeds up again.
"""
import numpy as np

from openpilot.common.constants import ACCELERATION_DUE_TO_GRAVITY

LAT_ACCEL_ON, LAT_ACCEL_OFF = 1.3, 1.0  # m/s^2, a curve
LOOKAHEAD_T = 7.0       # s
MIN_SPEED = 20 / 3.6    # m/s, no turns at a crossing from a stop
SLOWER = 3 / 3.6        # m/s, the plan at the curve below the speed now
BRAKE_ON, SPEED_UP = -0.1, 0.2  # m/s^2, the plan's acceleration
HOLD_S = 1.0            # s, how long after the last reason
TAU = 0.4               # s, a steady number


class CurveDisplay:
  def __init__(self, dt):
    self.dt = dt
    self.reset()

  def reset(self):
    self.speed = 0.0  # m/s, 0: not shown
    self.left = 0.0

  def update(self, model, roll, v_ego, a_target, by_model):
    """by_model: the plan in use is the model's (not a lead's or the set speed's)"""
    t, v, yaw_rate = (np.asarray(x) for x in (model.position.t, model.velocity.x, model.orientationRate.z))
    if not len(t) or len(t) != len(v) or len(t) != len(yaw_rate):
      self.reset()
      return self.speed
    near = t < LOOKAHEAD_T
    lat_accel = np.abs(v * yaw_rate - ACCELERATION_DUE_TO_GRAVITY * roll)[near]
    peak = int(np.argmax(lat_accel))
    v_curve = float(np.min(v[near][:peak + 1]))  # the slowest on the way to the sharpest place
    if self.speed <= 0.0:
      if by_model and v_ego > MIN_SPEED and lat_accel[peak] > LAT_ACCEL_ON and v_curve < v_ego - SLOWER and a_target < BRAKE_ON:
        self.speed, self.left = v_curve, HOLD_S
      return self.speed
    if lat_accel[peak] > LAT_ACCEL_OFF and a_target < SPEED_UP:
      self.left = HOLD_S
      self.speed += (min(v_curve, v_ego) - self.speed) * self.dt / (TAU + self.dt)
    else:
      self.left -= self.dt
      if self.left <= 0.0:
        self.reset()
    return self.speed
