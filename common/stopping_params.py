"""Stored and runtime lower bound for the planner's stop-speed threshold (carrot-wip common/stopping_params.py)."""
import math


STOPPING_SPEED_MIN = 10  # hundredths of m/s
STOPPING_SPEED_DEFAULT = 50


def get_stopping_speed(params, *, blocking=False):
  try:
    stored = float(params.get("VEgoStopping", return_default=True))
  except (TypeError, ValueError, OverflowError):
    stored = float("nan")
  value = max(STOPPING_SPEED_MIN, stored) if math.isfinite(stored) else STOPPING_SPEED_DEFAULT
  if value != stored:
    # Repair an out-of-range stored value (GC pilot: typed params, an int)
    if blocking:
      params.put("VEgoStopping", int(value))
    else:
      params.put_nonblocking("VEgoStopping", int(value))
  return value * 0.01
