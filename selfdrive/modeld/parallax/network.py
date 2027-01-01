"""Parallax's forecast from what is known of each frame. It runs on the Jetson (s20/jetson/parallax_server.py) or, without it, on the
phone (drive.py): numpy and this folder only."""
import math
import time
from dataclasses import dataclass

import numpy as np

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


@dataclass(frozen=True)
class Frame:
  """what modeld knows of a frame once its driving model has answered"""
  row: np.ndarray | None  # the big model's whole output (the same one again when its answer was late); None: the phone's own model drove
  frame_id: int
  timestamp_ns: int
  v_ego: float
  curvature: float
  left_blinker: bool = False
  right_blinker: bool = False
  left_blindspot: bool = False
  right_blindspot: bool = False
  strips: np.ndarray | None = None  # vision/side.py, from the wide camera: the two sides
  wide: np.ndarray | None = None    # and all of it in one


class ParallaxDrive:
  def __init__(self, report=print):
    self.report = report  # of an error, called while it is handled
    self.context = self.head = self.side_net = None
    self.retry_at = 0.0
    self.last_row = None

  def reset(self):
    if self.context is not None:
      self.context.reset()
    self.last_row = None

  def load(self):
    from openpilot.selfdrive.modeld.parallax.context.v4 import V4Context
    from openpilot.selfdrive.modeld.parallax.heads.v4 import V4Head
    from openpilot.selfdrive.modeld.parallax.vision.sidenet import SideNet, side_weights
    self.head = V4Head()
    self.side_net = SideNet(side_weights(self.head.params))
    self.context = V4Context(max_bridge=1)

  def update(self, frame, audio=None):
    """audio: audio.AudioBuffer.step() -> Forecast, None while there is none (the first 30 frames, no features)"""
    if frame.row is None or frame.row.size != WIDTH:
      self.reset()
      return None
    if time.monotonic() < self.retry_at:
      return None
    try:
      if self.context is None:
        self.load()
        return None  # reading its files took a moment
      return self.step(frame, max(0.0, frame.v_ego), audio)
    except Exception:
      self.failed()
      return None

  def ahead(self):
    """Once a forecast is given: the half of the next one's work that is known already. The same numbers without it, only later."""
    if self.context is None:
      return
    try:
      self.look()
    except Exception:
      self.failed()

  def look(self):
    """the views of the last frame, which the next forecast reads (SOURCE_LAG)"""
    context, seen = self.context, self.context.last_frame_id
    if seen is None or seen in context.side_answers:
      return
    pair, pictures = context.side_pair(seen), context.wide_pictures(seen)
    if pair is not None:
      context.add_side_tokens(seen, self.head.side.tokens(pair))
    if pictures is not None:
      context.add_side_answer(seen, self.side_net(pictures))

  def failed(self):
    self.report("parallax")
    self.reset()
    self.retry_at = time.monotonic() + RETRY_S

  def step(self, frame, v_ego, audio):
    if not (math.isfinite(v_ego) and math.isfinite(frame.curvature)):
      raise ValueError("speed or curvature")
    context = self.context
    if context.last_frame_id is not None and not 0 < frame.frame_id - context.last_frame_id <= 1 + context.max_bridge:
      self.reset()  # more frames missing than it can bridge
    self.look()
    if frame.strips is not None:
      context.add_strips(frame.frame_id, frame.strips, frame.wide)
    context.blindspot = (bool(frame.left_blindspot), bool(frame.right_blindspot))
    inputs = context.begin(frame.frame_id, frame.timestamp_ns, v_ego, frame.curvature, int(frame.left_blinker), int(frame.right_blinker))
    row = frame.row
    if row is self.last_row:
      context.finish_missing()
    else:
      # the big model's lanes and plan: the network does not read them
      context.finish(np.zeros(4), np.zeros((2, 5), np.float32), row[VISUAL].reshape(32, 512), row[EARLY_AT:SUMMARY_AT].reshape(128, 24), row[SUMMARY_AT:])
    self.last_row = row
    return None if inputs is None else self.forecast(inputs, v_ego, audio)

  def forecast(self, inputs, v_ego, audio):
    extra = {}
    if self.head.past and self.context.past_inputs is not None:
      extra['past'] = self.context.past_inputs
    if self.head.lamp_hist and self.context.lamp_inputs is not None:
      extra['lamp_history'] = self.context.lamp_inputs
    if audio is not None:
      extra['audio'] = audio
    extra['side_tokens'], extra['delta'] = self.context.side_inputs
    extra['side_answer'] = self.context.side_answer
    out = self.head.predict(*inputs, **extra)
    if out.shape != (6,) or not np.isfinite(out).all():
      raise ValueError("not finite")
    accel = float(np.clip(out[0], MIN_ACCEL, MAX_ACCEL))
    blend = float(np.clip((K2_HIGH - v_ego) / (K2_HIGH - K2_LOW), 0., 1.))
    curvature = blend * math.radians(out[2] / 2.) + (1. - blend) * math.radians(out[1]) / max(v_ego, MIN_SPEED)
    return Forecast(accel, float(curvature), bool(v_ego < STOPPED_V and accel < 0.1))
