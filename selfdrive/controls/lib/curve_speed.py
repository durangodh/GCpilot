import numpy as np

from openpilot.common.constants import ACCELERATION_DUE_TO_GRAVITY

MAX_LAT_ACCEL = 2.8
MAX_ACCEL_OFFSET = 0.5
MAX_OFFSET_JERK = 0.5
LOOKAHEAD_TIME = 6.0


class CurveSpeed:
  def __init__(self, dt):
    self.dt = dt
    self.accel_offset = 0.0
    self.target_kph = 0.0  # GC pilot: the curve's speed at MAX_LAT_ACCEL sideways within LOOKAHEAD_TIME, 0 none

  def reset(self):
    self.accel_offset = 0.0
    self.target_kph = 0.0

  def update(self, model, roll):
    target = 0.0
    # GC pilot: for the screen, the lowest speed the curves ahead take at MAX_LAT_ACCEL (curvature yaw rate / v)
    v_min = float('inf')
    for t, v, yaw_rate in zip(model.position.t, model.velocity.x, model.orientationRate.z, strict=False):
      if t < LOOKAHEAD_TIME and v > 1.0 and abs(yaw_rate) > 1e-3:
        v_min = min(v_min, float(np.sqrt(MAX_LAT_ACCEL * v / abs(yaw_rate))))
    for t, v, yaw_rate in zip(model.position.t, model.velocity.x, model.orientationRate.z, strict=False):
      # lat_accel = v * yaw_rate - ACCELERATION_DUE_TO_GRAVITY * (roll + predicted_roll)
      lat_accel = v * yaw_rate - ACCELERATION_DUE_TO_GRAVITY * roll
      if t < LOOKAHEAD_TIME and abs(lat_accel) >= MAX_LAT_ACCEL:
        target = -MAX_ACCEL_OFFSET
        break
    max_step = MAX_OFFSET_JERK * self.dt
    self.accel_offset = float(np.clip(target, self.accel_offset - max_step, self.accel_offset + max_step))
    self.target_kph = v_min * 3.6 if self.accel_offset < 0.0 and np.isfinite(v_min) else 0.0
    return self.accel_offset
