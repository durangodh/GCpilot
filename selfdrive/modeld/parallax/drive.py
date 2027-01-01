"""Parallax beside modeld: its forecast for each frame that the big model answered (selfdrive/controls/lib/parallax_pilot.py uses it).
The Jetson works it out (jetson.py); while it does not answer, the phone does (network.py).

It reads the big model's camera features, the car's speed, curvature, blinkers and blind spots, views cut from the wide camera, and the
microphone's last 1.6 s (only its loudness by pitch goes to the Jetson, no sound is kept). Without the wide camera or the microphone it
runs with them masked.
ParallaxThread works beside modeld, so it cannot make the driving model late. Any error turns it off for a while."""
import os
import queue
import sys
import threading
import time

import numpy as np

import cereal.messaging as messaging
from openpilot.common.swaglog import cloudlog
from openpilot.selfdrive.modeld.parallax import OFF
from openpilot.selfdrive.modeld.parallax.jetson import LATE, JetsonParallax
from openpilot.selfdrive.modeld.parallax.network import ParallaxDrive

RETRY_S = 30.0
CORES = [4, 5, 6]  # not modeld's own
WAIT = 0.044  # s from a frame's start, shortly before the next one
SWITCH_INTERVAL = 0.0005  # s, modeld gets Python back from the thread so soon


class SideView:
  """the views to the sides from the wide camera's picture, and all of it in one; in modeld's thread, as the picture is used again soon"""
  def __init__(self):
    self.strips = None
    self.retry_at = 0.0

  def read(self, buf, intrinsics, rpy):
    if time.monotonic() < self.retry_at:
      return None, None
    try:
      from openpilot.selfdrive.modeld.parallax.vision.side import SideStrips
      if self.strips is None or not np.array_equal(self.strips.intrinsics, intrinsics):
        self.strips = SideStrips(intrinsics)
      self.strips.calibrate(rpy)
      luma = np.frombuffer(buf.data, np.uint8, count=buf.stride * buf.height).reshape(buf.height, buf.stride)[:, :buf.width]
      return self.strips.extract(luma, wide=True)
    except Exception:
      cloudlog.exception("parallax side view")
      self.retry_at = time.monotonic() + RETRY_S
      return None, None


class ParallaxThread:
  """takes each frame from modeld and publishes s20Parallax"""
  def __init__(self):
    self.mode = OFF
    self.drive, self.side, self.jetson = ParallaxDrive(cloudlog.exception), SideView(), JetsonParallax()
    self.frames: queue.Queue = queue.Queue(maxsize=2)
    self.idle = threading.Event()
    self.thread = None

  def start(self):
    sys.setswitchinterval(SWITCH_INTERVAL)
    self.thread = threading.Thread(target=self.run, daemon=True)
    self.thread.start()

  def push(self, mode, frame, valid, host=None):
    """host: the server that runs the big model"""
    self.jetson.host = host
    if self.thread is None:
      self.start()
    self.idle.clear()
    try:
      self.frames.put_nowait((mode, frame, valid))
    except queue.Full:
      pass  # too slow: it goes over the missing frame, or starts over

  def wait(self, until):
    """modeld has nothing to do before the next frame, but its wait for the camera would keep Python from the thread.
    until: time.perf_counter()"""
    self.idle.wait(max(0.0, until - time.perf_counter()))

  def run(self):
    try:
      os.sched_setscheduler(0, os.SCHED_OTHER, os.sched_param(0))  # this thread only, below modeld
      os.sched_setaffinity(0, CORES)
    except OSError:
      pass
    from openpilot.selfdrive.modeld.parallax.audio import AudioBuffer
    pm = messaging.PubMaster(['s20Parallax'])
    mic, alerts, audio = messaging.sub_sock('rawAudioData', conflate=False), messaging.sub_sock('selfdriveState', conflate=False), AudioBuffer()
    while True:
      mode, frame, valid = self.frames.get()
      started = time.perf_counter()
      sound = audio.step(messaging.drain_sock(mic), messaging.drain_sock(alerts), time.monotonic_ns(), cloudlog.error)
      if sound is not None and not sound[1].any():
        sound = None
      forecast = self.jetson.ask(frame, sound)
      if forecast is LATE:
        if self.frames.empty():
          self.idle.set()
        continue
      on_jetson = forecast is not None
      if not on_jetson:
        forecast = self.drive.update(frame, sound)  # also until the Jetson has seen its first frames
      msg = messaging.new_message('s20Parallax', valid=forecast is not None and valid)
      p = msg.s20Parallax
      p.mode, p.frameId = mode, frame.frame_id
      p.jetson = on_jetson
      p.side, p.audio = frame.strips is not None, sound is not None
      if forecast is not None:
        p.accel, p.curvature, p.shouldStop = forecast.accel, forecast.curvature, forecast.should_stop
      p.executionTime = time.perf_counter() - started
      pm.send('s20Parallax', msg)
      if not on_jetson:
        self.drive.ahead()
      if self.frames.empty():
        self.idle.set()
