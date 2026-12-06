"""Android timestamps (sensor events, camera frames: CLOCK_BOOTTIME) in openpilot's clock.

openpilot's Python processes stamp logMonoTime with time.monotonic (CLOCK_MONOTONIC), and locationd checks a sensor
reading's timestamp against it (> 100 ms apart: dropped) and times the camera odometry by the frame's end of frame.
On comma's devices the two clocks are the same (they never sleep); on the phone CLOCK_BOOTTIME also counts the time it
slept (offroad with the screen off, before openpilot started), and from then on every reading would be that far off.
"""
import time


def openpilot_ns(ts: int) -> int:
  """ts (ns) in CLOCK_MONOTONIC: moved back by the phone's sleep time when it is a CLOCK_BOOTTIME time (closer to
  BOOTTIME now than to MONOTONIC now); unchanged when it already is monotonic or the phone never slept"""
  boot = time.clock_gettime_ns(time.CLOCK_BOOTTIME)
  mono = time.clock_gettime_ns(time.CLOCK_MONOTONIC)
  slept = boot - mono
  if slept < 1_000_000 or abs(boot - ts) > abs(mono - ts):
    return ts
  return ts - slept
