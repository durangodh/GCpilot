"""The top accel by speed for the accel PID (controlsd): the phone ROM's Hyundai gas limits (its
CarInterface.get_pid_accel_limits) as nTune's "Top accel" page (CruiseMaxVals0..5, Params in 0.01 m/s^2 at
CRUISE_MAX_BP_KPH), read once a second; a missing or out of range value takes the phone ROM's."""
import numpy as np

from openpilot.common.params import Params

CRUISE_MAX_BP_KPH = (0., 10., 30., 70., 130., 150.)
CRUISE_MAX_DEFAULTS = (1.8, 1.4, 1.0, 0.5, 0.15, 0.1)  # the phone ROM's, m/s^2
CRUISE_MAX_MIN, CRUISE_MAX_MAX = 0.05, 2.0  # nTune's range; ACCEL_MAX 2.0
READ_FRAMES = 100  # at 100 Hz: once a second


def read_cruise_max(params) -> tuple[float, ...]:
  values = []
  for i, default in enumerate(CRUISE_MAX_DEFAULTS):
    try:
      v = int(float(params.get(f"CruiseMaxVals{i}", return_default=True))) * 0.01
    except (TypeError, ValueError):
      v = default
    values.append(v if CRUISE_MAX_MIN - 1e-6 <= v <= CRUISE_MAX_MAX + 1e-6 else default)
  return tuple(values)


class CruiseMaxAccel:
  def __init__(self, params=None):
    self.params = params if params is not None else Params()
    self.values = read_cruise_max(self.params)
    self.frame = 0

  def update(self, v_ego: float) -> float:
    """the top accel (m/s^2) at v_ego (m/s)"""
    self.frame += 1
    if self.frame >= READ_FRAMES:
      self.frame = 0
      self.values = read_cruise_max(self.params)
    return float(np.interp(v_ego * 3.6, CRUISE_MAX_BP_KPH, self.values))
