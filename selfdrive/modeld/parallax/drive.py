"""Parallax on the phone: its forecast for each frame that the big model answered, for the record and for slowing down.

Only the acceleration is used (longitudinal_planner_np.py), and only to slow down more; the curvature is recorded. The side view
of the wide camera and the microphone are left out: the network then runs with those inputs masked, as it was also trained.
It is worked out after the frame's modelV2 is out, so it cannot make the driving model late. Any error turns it off for a while."""
import math
import time
from dataclasses import dataclass

import numpy as np

from openpilot.common.swaglog import cloudlog
from openpilot.selfdrive.modeld.parallax import EARLY_AT, SUMMARY_AT, VISUAL, WIDTH

MIN_ACCEL, MAX_ACCEL = -3.5, 2.0
MIN_SPEED = 1.0
K2_LOW, K2_HIGH = 3., 5.  # m/s, between them from the curvature output to the yaw output
RETRY_S = 30.0
STOPPED_V = 0.3


@dataclass(frozen=True)
class Forecast:
  accel: float
  curvature: float  # right positive
  should_stop: bool


class ParallaxDrive:
  def __init__(self):
    self.context = self.head = None
    self.retry_at = 0.0
    self.last_row = None

  def reset(self):
    if self.context is not None:
      self.context.reset()
    self.last_row = None

  def load(self):
    from openpilot.selfdrive.modeld.parallax.context.v4 import V4Context
    from openpilot.selfdrive.modeld.parallax.heads.v4 import V4Head
    self.head = V4Head()
    self.context = V4Context(max_bridge=1)

  def update(self, row, frame_id, timestamp_ns, v_ego, curvature, left_blinker, right_blinker, left_blindspot=False, right_blindspot=False):
    """row: the big model's whole output of this frame (the same one again when its answer was late); None: the phone's own model
    drove. -> Forecast, None while there is none (the first 30 frames, no features)"""
    if row is None or row.size != WIDTH:
      self.reset()
      return None
    if time.monotonic() < self.retry_at:
      return None
    try:
      if self.context is None:
        self.load()
        return None  # reading its files took a moment
      return self.step(row, frame_id, timestamp_ns, max(0.0, v_ego), curvature, left_blinker, right_blinker, left_blindspot, right_blindspot)
    except Exception:
      cloudlog.exception("parallax")
      self.reset()
      self.retry_at = time.monotonic() + RETRY_S
      return None

  def step(self, row, frame_id, timestamp_ns, v_ego, curvature, left, right, left_blindspot, right_blindspot):
    if not (math.isfinite(v_ego) and math.isfinite(curvature)):
      raise ValueError("speed or curvature")
    context = self.context
    if context.last_frame_id is not None and not 0 < frame_id - context.last_frame_id <= 1 + context.max_bridge:
      self.reset()  # more frames missing than it can bridge
    context.blindspot = (bool(left_blindspot), bool(right_blindspot))
    inputs = context.begin(frame_id, timestamp_ns, v_ego, curvature, int(left), int(right))
    if row is self.last_row:
      context.finish_missing()
    else:
      # the big model's lanes and plan: the network does not read them
      context.finish(np.zeros(4), np.zeros((2, 5), np.float32), row[VISUAL].reshape(32, 512), row[EARLY_AT:SUMMARY_AT].reshape(128, 24), row[SUMMARY_AT:])
    self.last_row = row
    return None if inputs is None else self.forecast(inputs, v_ego)

  def forecast(self, inputs, v_ego):
    extra = {}
    if self.head.past and self.context.past_inputs is not None:
      extra['past'] = self.context.past_inputs
    if self.head.lamp_hist and self.context.lamp_inputs is not None:
      extra['lamp_history'] = self.context.lamp_inputs
    out = self.head.predict(*inputs, **extra)
    if out.shape != (6,) or not np.isfinite(out).all():
      raise ValueError("not finite")
    accel = float(np.clip(out[0], MIN_ACCEL, MAX_ACCEL))
    blend = float(np.clip((K2_HIGH - v_ego) / (K2_HIGH - K2_LOW), 0., 1.))
    curvature = blend * math.radians(out[2] / 2.) + (1. - blend) * math.radians(out[1]) / max(v_ego, MIN_SPEED)
    return Forecast(accel, float(curvature), bool(v_ego < STOPPED_V and accel < 0.1))
