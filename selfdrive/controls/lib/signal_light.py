"""What the car does by the traffic light that the road camera sees (SignalCamera, selfdrive/modeld/signal_light), the reference's.

Standing at a light that was red, the car is held until that same light is green for a while; a green one that appears beside it, a
pedestrian one, does not let it go. Nothing seen is no green. The gas lets it go at once, and so does leaving the stop, and the nav app's
green for the car's way or another light here that turned green, while no red is seen (the lamp of the own one can be missed; for a left
turn the nav app's green alone, the arrow is lit beside the red lamp). The green does not start the car: it only takes the place of the wait
of signal_start.py, once the driving model wants to go too.
With 3 it also slows down early for a red one (signal_prepare.py).

It is not known which lane a light is for: only ones ahead, in the middle of the picture, are looked at, and none as low as the lamps of cars
(selfdrive/modeld/signal_light/geometry.py)."""
import math
import time
from dataclasses import dataclass

import numpy as np

from openpilot.common.realtime import DT_MDL
from openpilot.common.swaglog import cloudlog
from openpilot.common.transformations.orientation import rot_from_euler
from openpilot.selfdrive.controls.lib.signal_prepare import PrepareAccel, SignalPrepare, lead_near
from openpilot.selfdrive.modeld.signal_light import GREEN, HOLD, OFF, RED, SLOW, UNKNOWN, WATCHING
from openpilot.selfdrive.gc.gc_functions import XState
from s20.jetson.light.wire import HEIGHT, WIDTH

SHOWN_S = 2.0             # on the screen after it was seen last
GONE_V = 5 / 3.6          # m/s, the stop is over
NO_HOLD, HOLDS, SLOWS, LETS_GO = range(4)  # longitudinalPlan.cameraSignalAction
BOTH = RED + GREEN        # of cameraSignal
LINK_S = 2.0              # without a word from signal_lightd
MESSAGE_S = .25           # of the services that it goes by


@dataclass(frozen=True)
class Light:
  id: int
  box: tuple              # x1, y1, x2, y2, px of 1344x760
  state: int = UNKNOWN
  raw: int = UNKNOWN
  shown: int = UNKNOWN
  age: float = 0.
  observations: int = 3
  seen_red: bool = False
  source: str = 'detected'
  quality: float = 1.
  red_score: float = 0.
  green_score: float = 1.
  core_diameter: int = 0
  match_score: float = 0.
  car_lamp: bool = False  # too low for a traffic light


@dataclass(frozen=True)
class Seen:
  session: int
  frame: int
  seconds: float
  lights: tuple


def read_seen(msg):
  return Seen(msg.session, msg.frameId, msg.timestampEof / 1e9, tuple(
    Light(t.id, (t.x1, t.y1, t.x2, t.y2), t.state, t.raw, t.shown if t.dimGreen else t.raw, t.age, t.observations, t.seenRed, t.source, t.quality,
          t.redScore, t.greenScore, t.coreDiameter, t.matchScore, t.carLamp) for t in msg.lights))


def ahead(box):
  x, y = (box[0] + box[2]) / (2 * WIDTH), (box[1] + box[3]) / (2 * HEIGHT)
  return .3 <= x <= .75 and .08 <= y <= .55


def shared(a, b):
  """the part of both that is in both"""
  both = max(0, min(a[2], b[2]) - max(a[0], b[0])) * max(0, min(a[3], b[3]) - max(a[1], b[1]))
  return both / ((a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - both)


def same_light(box, ident, light):
  """the light at box is this one: at its place, or followed there by the recognition and about as big"""
  other = light.box
  if shared(box, other) >= .6:
    return True
  if light.id != ident or not light.seen_red:
    return False
  w, h = box[2] - box[0], box[3] - box[1]
  return (.5 <= (other[2] - other[0]) * (other[3] - other[1]) / (w * h) <= 2. and shared(box, other) >= .4
          and abs(box[0] + box[2] - other[0] - other[2]) <= .5 * w and abs(box[1] + box[3] - other[1] - other[3]) <= .5 * h)


def much_lower(red, a, b):
  """a red one that is smaller and far below two others: another junction's or a small one beside the road"""
  w, h = min(a[2] - a[0], b[2] - b[0]), min(a[3] - a[1], b[3] - b[1])
  return (red[2] - red[0] <= .7 * w and red[3] - red[1] <= .7 * h
          and red[1] >= max(a[3], b[3]) + 2 * max(a[3] - a[1], b[3] - b[1]))


@dataclass
class Anchor:
  """a light that was red here"""
  box: tuple
  id: int
  red: bool = False       # for long enough
  color: int = UNKNOWN
  since: float = 0.
  n: int = 0


class StartGuard:
  MAX_AGE, MAX_GAP = .65, .7  # s
  RED_S, RED_N = .15, 2
  GREEN_S, GREEN_N = .7, 3
  ANCHORS = 8
  DRIVER_S = 10.
  NAV_S = 1.

  def __init__(self):
    self.driver_until = -math.inf
    self.reset()

  def reset(self):
    self.hold = False
    self.nav_since = None     # the nav app says green and no red is seen
    self.released = False     # its light turned green; not before it was red
    self.green = False        # and still is
    self.forget()

  def forget(self):
    self.seen = (None, -1, -math.inf)  # session, frame, seconds
    self.main = None          # Anchor
    self.anchors = []
    self.other = False        # any of them turned green, no red is seen

  def drop_votes(self):
    self.green = self.other = False
    for a in self.anchors + ([self.main] if self.main else []):
      a.color, a.n = UNKNOWN, 0

  @staticmethod
  def vote(anchor, color, seconds, gap):
    if color == UNKNOWN or color != anchor.color or gap > StartGuard.MAX_GAP:
      anchor.color, anchor.since, anchor.n = color, seconds, 1
    else:
      anchor.n += 1

  def voted(self, anchor, color, seconds):
    least_n, least_s = (self.RED_N, self.RED_S) if color == RED else (self.GREEN_N, self.GREEN_S)
    return anchor.color == color and anchor.n >= least_n and seconds - anchor.since >= least_s - 1e-9

  def turned_green(self, lights, reds, seconds, gap):
    """one near the middle of the picture, with no red left, or two side by side"""
    for t in reds:
      if len(self.anchors) < self.ANCHORS and not any(same_light(a.box, a.id, t) for a in self.anchors):
        self.anchors.append(Anchor(t.box, t.id, since=seconds))
    greens = []
    for a in self.anchors:
      found = [t for t in lights if same_light(a.box, a.id, t)]
      color = found[0].raw if len(found) == 1 else UNKNOWN
      if color == GREEN and (not a.red or any(not much_lower(t.box, a.box, a.box) for t in reds)):
        color = UNKNOWN
      self.vote(a, color, seconds, gap)
      if color == RED:
        a.box, a.id = found[0].box, found[0].id
        a.red = a.red or self.voted(a, RED, seconds)
      elif self.voted(a, GREEN, seconds):
        greens.append(a.box)
    self.other = bool(greens) and not reds
    if not reds and any(.45 <= (box[0] + box[2]) / (2 * WIDTH) <= .55 for box in greens):
      return True
    for i, a in enumerate(greens):
      for b in greens[i + 1:]:
        aw, bw = a[2] - a[0], b[2] - b[0]
        if (min(a[2], b[2]) <= max(a[0], b[0]) and max(aw, bw) <= 2 * min(aw, bw)
            and abs(a[1] + a[3] - b[1] - b[3]) <= 2 * max(a[3] - a[1], b[3] - b[1]) and all(much_lower(t.box, a, b) for t in reds)):
          return True
    return False

  def observe(self, now, seen):
    """-> RED, GREEN, UNKNOWN: confirmed by this picture; None: no new one"""
    if seen is None or not 0 <= now - seen.seconds <= self.MAX_AGE:
      self.drop_votes()
      return UNKNOWN
    if seen.session != self.seen[0]:
      # the recognition started over: a green needs a new red first
      self.released = self.green = False
      self.forget()
    elif seen.seconds <= self.seen[2] or seen.frame <= self.seen[1]:
      return None
    gap = seen.seconds - self.seen[2]
    self.seen = (seen.session, seen.frame, seen.seconds)
    # a light counts from its third picture on, by what this one shows
    lights = [Light(t.id, t.box, raw=t.raw if t.observations >= 3 and t.age == 0 else UNKNOWN, seen_red=t.seen_red)
              for t in seen.lights if ahead(t.box) and not t.car_lamp]
    reds = [t for t in lights if t.raw == RED]
    group = self.turned_green(lights, reds, seen.seconds, gap)
    found = [t for t in lights if self.main and same_light(self.main.box, self.main.id, t)]
    light = None
    if self.main is None or (not found and reds):
      if reds:
        light = min(reds, key=lambda t: abs((t.box[0] + t.box[2]) / (2 * WIDTH) - .5))
        self.main = Anchor(light.box, light.id)
    else:
      light = next((t for t in found if t.raw == RED), found[0] if len(found) == 1 else None)
    color = light.raw if light is not None else UNKNOWN
    if color == RED:
      self.main.box, self.main.id = light.box, light.id
    elif color == GREEN and reds:
      color = UNKNOWN
    if group:
      return GREEN
    if self.main is None:
      return UNKNOWN
    self.vote(self.main, color, seen.seconds, gap)
    return color if color != UNKNOWN and self.voted(self.main, color, seen.seconds) else UNKNOWN

  def update(self, now, seen, active, ok, gas, v_ego):
    """active: the car drives itself in D. ok: what it goes by is fresh. gas: the driver's, while engaged -> hold"""
    if gas:
      self.driver_until = now + self.DRIVER_S
    if not active or gas or abs(v_ego) > GONE_V:
      self.reset()
      return False
    if now < self.driver_until:
      return False
    if not ok:
      self.drop_votes()
      return self.hold
    if not self.hold and abs(v_ego) > .3 and not self.released:
      self.reset()
      return False
    color = self.observe(now, seen)
    if color is not None:
      self.green = color == GREEN
    if color == RED:
      self.released = False
      self.hold = self.hold or abs(v_ego) <= .3
    elif color == GREEN and self.hold:
      self.hold, self.released = False, True
    return self.hold

  def weaker_green(self, now, nav, left=False):
    """ends the hold only, the driving model has to want to go for a while after that: the nav app's green for the car's way, for NAV_S, or
    another light here that was red and is green; with no red in sight. left: the car turns left, whose arrow is lit beside the red lamp"""
    if not nav or not left and any(a.color == RED for a in self.anchors):
      self.nav_since = None
    elif self.nav_since is None:
      self.nav_since = now
    if self.other or self.nav_since is not None and now - self.nav_since >= self.NAV_S:
      self.hold = False

  def lets_go(self, now):
    """its light is green now, after the red that held the car"""
    return self.released and self.green and not self.hold and 0 <= now - self.seen[2] <= self.MAX_AGE


class SignalLight:
  """plannerd's: reads what was seen and says what it means"""
  def __init__(self, dt=DT_MDL):
    self.dt = dt
    self.failed = False       # told once
    self.guard = StartGuard()
    self.prepare = SignalPrepare()
    self.reset(OFF)

  def clear(self):
    self.hold = self.green = False
    self.a_max = None         # m/s^2, while it slows down
    self.color, self.held = UNKNOWN, False
    self.state = self.action = 0
    self.shown, self.shown_at = UNKNOWN, -math.inf

  def look(self, sm, now):
    """what came from signal_lightd"""
    msg = sm['s20SignalLight']
    there = sm.seen['s20SignalLight'] and now - sm.recv_time['s20SignalLight'] <= LINK_S
    self.state = msg.state + 1 if there else 1
    if not there or msg.state != WATCHING:
      self.seen = None
      self.shown = UNKNOWN
    elif sm.logMonoTime['s20SignalLight'] != self.read_at:
      self.read_at = sm.logMonoTime['s20SignalLight']
      self.seen = read_seen(msg)
      colors = {t.shown for t in self.seen.lights if t.age == 0 and t.observations >= 3 and ahead(t.box) and not t.car_lamp} - {UNKNOWN}
      self.held = not colors
      if colors:
        self.shown, self.shown_at = sum(colors), self.seen.seconds
    self.color = self.shown if 0 <= now - self.shown_at <= SHOWN_S else UNKNOWN
    self.held = self.color != UNKNOWN and (self.held or now - self.shown_at > StartGuard.MAX_AGE)

  @staticmethod
  def straight(sm, now):
    """the camera's place is known and the car does not turn"""
    calib, pose = sm['liveCalibration'], sm['livePose']
    rpy = list(calib.rpyCalib)
    if (str(calib.calStatus) != 'calibrated' or len(rpy) != 3 or not np.isfinite(rpy).all() or now - sm.recv_time['livePose'] > .2
        or not (pose.inputsOK and pose.posenetOK and pose.sensorsOK and pose.angularVelocityDevice.valid and pose.orientationNED.valid)):
      return None
    w = pose.angularVelocityDevice
    turn, doubt = np.array([w.x, w.y, w.z]), np.array([w.xStd, w.yStd, w.zStd])
    if not np.isfinite(turn).all() or not np.isfinite(doubt).all() or math.degrees(np.linalg.norm(doubt)) > 2.:
      return None
    return rpy if abs(math.degrees((rot_from_euler(rpy).T @ turn)[2])) <= 1.5 else None

  def update(self, *args):
    """the plan goes on without this if it fails"""
    try:
      return self.look_and_decide(*args)
    except Exception:
      if not self.failed:
        cloudlog.exception("signal light")
      self.failed = True
      self.reset(self.mode)
      return False

  def reset(self, mode):
    self.mode = mode
    self.seen, self.read_at = None, 0
    self.guard.reset()
    self.prepare.reset()
    self.accel = PrepareAccel()
    self.clear()

  def look_and_decide(self, sm, gc, mode, by_model, previous_accel, stopping, nav_green=False):
    """by_model: the car stops and starts by the driving model. previous_accel, stopping: the plan before.
    nav_green: the nav app's light for the car's way, close ahead -> hold"""
    if mode != self.mode:
      self.reset(mode)
    if mode == OFF:
      return False
    now = time.monotonic()
    self.look(sm, now)
    self.hold = self.green = False
    self.action = NO_HOLD
    if mode < HOLD:
      return False

    CS, lead = sm['carState'], sm['radarState'].leadOne
    active = (sm['selfdriveState'].enabled and sm['carControl'].longActive and by_model and str(CS.gearShifter) == 'drive' and not gc.signal_suspended)
    fresh = all(sm.valid[s] and sm.alive[s] and 0 <= now - sm.recv_time[s] <= MESSAGE_S
                for s in ('carState', 'modelV2', 'radarState', 'selfdriveState', 'carControl')) and CS.canValid
    was = self.guard.hold
    self.guard.update(now, self.seen, active, fresh, CS.gasPressed and sm['selfdriveState'].enabled, CS.vEgo)
    self.guard.weaker_green(now, nav_green, CS.leftBlinker)
    hold = self.guard.hold
    if hold != was:
      cloudlog.event('signalLightHold', hold=hold, v_ego=float(CS.vEgo), frame=self.guard.seen[1])
    # behind a car that goes the light is its driver's matter, as without this; the red is remembered
    self.hold = hold and not gc.lead_in_stop_range
    self.green = self.guard.lets_go(now) and not (CS.brakePressed or CS.leftBlinker or CS.rightBlinker)

    rpy = self.straight(sm, now) if mode == SLOW and active and fresh else None
    ok = (rpy is not None and not (stopping or lead_near(sm['radarState']) or CS.leftBlinker or CS.rightBlinker)
          and gc.xState not in (XState.e2eStop, XState.e2eStopped, XState.e2ePrepare) and not (lead.status and gc.lead_in_stop_range))
    was = self.prepare.active
    slow = mode == SLOW and self.prepare.update(now, self.seen, ok, CS.vEgo, CS.gasPressed or CS.brakePressed, rpy, sm['modelV2'])
    if slow != was:
      cloudlog.event('signalLightSlow', slow=slow, v_ego=float(CS.vEgo), frame=self.prepare.seen[1])
    self.a_max = self.accel.update(slow, previous_accel, self.dt)
    self.action = HOLDS if self.hold else SLOWS if slow else LETS_GO if self.green else NO_HOLD
    return self.hold
