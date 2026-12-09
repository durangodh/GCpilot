"""
The torque controller's friction input as on g_blinker (selfdrive/controls/lib/latcontrol_torque.py there):
  LatAccelFrictionFactor x (desired - actual lateral accel) + LatJerkFrictionFactor x the lateral jerk the driving
  model predicts over the next steer delay + 0.3 s.
The jerk is the smallest of the model's predicted jerks while they keep one sign (0 when the sign flips, e.g. an S
bend), minus a small speed-dependent deadzone near the lane centre. It puts the friction torque on before the turn
and takes it off before the wheel comes back, where the phone ROM only looked 0.19 s ahead at its own request.
"""
import numpy as np

from openpilot.selfdrive.modeld.constants import ModelConstants

T_IDXS = np.array(ModelConstants.T_IDXS)
T_DIFFS = np.diff(T_IDXS)
LAT_PLAN_MIN_IDX = 5
JERK_TIME_EXTRA = 0.3  # s past the steer delay (g_blinker: SteerActuatorDelay + 0.3)

# small model jerks near the lane centre would wake the friction again and again on a straight
CENTER_JERK_DEADZONE_SPEED_BP = [0.0, 5.0, 12.0, 25.0]  # m/s
CENTER_JERK_DEADZONE_SPEED_V = [0.08, 0.12, 0.18, 0.18]  # m/s^3
CENTER_JERK_DEADZONE_LAT_ACCEL_BP = [0.0, 0.18, 0.35]  # m/s^2
CENTER_JERK_DEADZONE_LAT_ACCEL_V = [1.0, 1.0, 0.0]

ACCEL_FACTOR_DEFAULT, JERK_FACTOR_DEFAULT = 70, 40  # x0.01, g_blinker's defaults


def _sign(x):
  return 1.0 if x > 0.0 else (-1.0 if x < 0.0 else 0.0)


def lookahead_value(future_vals, current_val):
  if len(future_vals) == 0:
    return current_val
  same_sign = [v for v in future_vals if _sign(v) == _sign(current_val)]
  if len(same_sign) < len(future_vals):
    return 0.0
  return min(same_sign + [current_val], key=abs)


def center_jerk_deadzone(v_ego, desired_lateral_accel):
  speed_deadzone = np.interp(v_ego, CENTER_JERK_DEADZONE_SPEED_BP, CENTER_JERK_DEADZONE_SPEED_V)
  center_weight = np.interp(abs(desired_lateral_accel), CENTER_JERK_DEADZONE_LAT_ACCEL_BP, CENTER_JERK_DEADZONE_LAT_ACCEL_V)
  return float(speed_deadzone * center_weight)


def _int_param(params, key, default, lo=0, hi=100):
  try:
    v = params.get(key)
    v = int(float(v)) if v not in (None, b"", "") else default
  except Exception:
    v = default
  return max(lo, min(hi, v))


class LatFriction:
  def __init__(self):
    self.accel_factor = ACCEL_FACTOR_DEFAULT * 0.01
    self.jerk_factor = JERK_FACTOR_DEFAULT * 0.01
    self._frame_id = -1
    self._jerks = None

  def read_params(self, params):
    self.accel_factor = _int_param(params, "LatAccelFrictionFactor", ACCEL_FACTOR_DEFAULT) * 0.01
    self.jerk_factor = _int_param(params, "LatJerkFrictionFactor", JERK_FACTOR_DEFAULT) * 0.01

  def lookahead_jerk(self, model, v_ego, desired_lateral_accel, lat_delay):
    """the model's lateral jerk ahead (m/s^3), None without a usable model message"""
    if model is None:
      return None
    try:
      acc_y = np.array(model.acceleration.y, dtype=float)
      if len(acc_y) != len(T_IDXS) or not np.all(np.isfinite(acc_y)):
        return None
      frame_id = int(model.frameId)
      if frame_id != self._frame_id or self._jerks is None:
        self._jerks = np.diff(acc_y) / T_DIFFS
        self._frame_id = frame_id
      t = max(0.1, float(lat_delay) + JERK_TIME_EXTRA)
      upper = next((i for i, ti in enumerate(T_IDXS) if ti > t), len(T_IDXS))
      current = (float(np.interp(t, T_IDXS, acc_y)) - desired_lateral_accel) / t
      jerk = lookahead_value(self._jerks[LAT_PLAN_MIN_IDX:upper].tolist(), current)
      deadzone = center_jerk_deadzone(v_ego, desired_lateral_accel)
      return float(np.copysign(max(abs(jerk) - deadzone, 0.0), jerk))
    except (AttributeError, TypeError, ValueError, ZeroDivisionError):
      return None

  def friction_input(self, accel_error, jerk):
    return self.accel_factor * accel_error + self.jerk_factor * jerk
