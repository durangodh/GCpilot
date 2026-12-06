"""
dragonpilot's lateral position offset (dp_lat_offset_cm, -15..15 cm, + = left) for the S20: a phone is often not
mounted in the middle of the windshield, and calibration corrects the angle but not a sideways shift, so the car can
keep that much to one side. LatOffsetCm adds dragonpilot's constant curvature bias 2 * offset / 900 (the offset is
reached about 30 m ahead) to the model's curvature in modeld. Added before the smoothing / standstill hold, so it does
not build up (dragonpilot adds it after them).

openpilot's curvature is in the calibrated frame (x forward, y right): + curvature turns right (controlsd's measured
curvature is minus the vehicle model's, the angle controller steers by -desiredCurvature), so a + (left) offset is a
- bias. Until 2026-12-06 it was added the other way (+ moved the car right); params_extra.DEFAULT_CHANGES flips a
saved value once, so the car keeps where it was.
"""
import os
import time

LIMIT_CM = 15


def curvature_bias(offset_cm: float) -> float:
  """offset_cm + = left -> the curvature to add (+ = right)"""
  return -2.0 * (offset_cm / 100.0) / 900.0


class LatOffset:
  def __init__(self, enabled: bool | None = None):
    self.enabled = os.getenv("S20") is not None if enabled is None else enabled
    self.cm = 0
    self.next_read = 0.0

  def get(self) -> int:
    if not self.enabled:
      return 0
    now = time.monotonic()
    if now >= self.next_read:
      self.next_read = now + 1.0
      try:
        from s20.navi import params_extra
        self.cm = max(-LIMIT_CM, min(LIMIT_CM, params_extra.get_int("LatOffsetCm")))
      except Exception:
        self.cm = 0
    return self.cm
