"""What the small network beside the big model (selfdrive/modeld/parallax) may do to the plan, by the driver's choice (ParallaxMode) and
not after the button on the driving screen turned it off for the drive (ParallaxOn):

- it may brake more than the plan and ask for the stop, never drive faster than the plan
- it may steer (modes "Steer" and "Auto"; controlsd.py, ParallaxSteering here): the steering limits after it stay as they are
- in "Auto" only where parallax_auto.py says so; for a curve and a standing car it only adds a little to the plan's braking

A pedal, a missing or old forecast, or the phone's own model driving gives the plan back at once."""
import math

import numpy as np

from cereal import log
from openpilot.common.realtime import DT_MDL
from openpilot.common.swaglog import cloudlog
from openpilot.selfdrive.controls.lib.parallax_auto import ACTIVE, CITY_KPH, CROSSING, DECEL_ONLY, NO_FORECAST, NONE, OFF, READY, SECTION, \
  ParallaxAuto, fresh
from openpilot.selfdrive.modeld.constants import ModelConstants
from openpilot.selfdrive.modeld.parallax import AUTO, SPEED, STEER

LaneChangeState = log.LaneChangeState
Desire = log.Desire

MAX_FRAMES = 2          # so old its forecast may be
A_MIN, A_MAX = -3.5, 2.  # its own limits
TRIM_MAX, TRIM_RATE = .35, .5  # m/s^2, m/s^3: the most it adds to the braking for a curve or a standing car

LANE_X = np.asarray(ModelConstants.X_IDXS)


def read_switch(params):
  """-> ParallaxMode, whether it is on"""
  pressed = params.get("ParallaxOn")  # not set since the start: on
  return params.get("ParallaxMode", return_default=True), pressed is None or bool(pressed)


class LaneAssist:
  """on a motorway the small network drifts slowly from the lane's middle: a small curvature toward it"""
  MIN_SPEED, FULL_SPEED = 20., 22.  # m/s
  MIN_PROB, FULL_PROB = .5, .7      # of the better lane line
  MIN_WIDTH, MAX_WIDTH = 2.8, 4.5   # m
  MAX_OFFSET = 1.5                  # m
  FIT_DIST = 61.                    # m
  LOOK_AHEAD_T = 2.5                # s
  GAIN, MAX_LAT_ACCEL = .3, .3      # m/s^2 per m of error, m/s^2
  BLINKER_HOLD_T = 3.
  FADE_IN_T, FADE_OUT_T, FILTER_T = 2., .5, .2

  def __init__(self):
    self.weight = self.correction = 0.
    self.blinker_t = self.BLINKER_HOLD_T

  def reset(self):
    self.weight = self.correction = 0.

  def lane_error(self, v_ego, lines):
    """from a quadratic fit of the lane's middle -> its offset ahead without the road's curve, at the car, and the lane's width (m, + right)"""
    left, right = (np.asarray(line.y) for line in lines)
    near = LANE_X <= self.FIT_DIST
    c0, c1, _ = np.polynomial.polynomial.polyfit(LANE_X[near], (left[near] + right[near]) / 2., 2)
    return float(c0 + c1 * v_ego * self.LOOK_AHEAD_T), float(c0), float(np.median(right[near] - left[near]))

  def update(self, cs, model, steering):
    """-> curvature to add, 1/m, + right"""
    blinker = cs.leftBlinker or cs.rightBlinker
    self.blinker_t = 0. if blinker else self.blinker_t + DT_MDL
    lines = list(model.laneLines)[1:3]
    if (not steering or cs.steeringPressed or model.meta.laneChangeState != LaneChangeState.off or
        len(lines) != 2 or any(len(line.y) != len(LANE_X) for line in lines)):
      self.reset()
      return 0.
    target, v_ego = 0., cs.vEgo
    if v_ego > self.MIN_SPEED and self.blinker_t >= self.BLINKER_HOLD_T:
      error, offset, width = self.lane_error(v_ego, lines)
      prob = max(model.laneLineProbs[1], model.laneLineProbs[2])
      if math.isfinite(error) and abs(offset) <= self.MAX_OFFSET and self.MIN_WIDTH <= width <= self.MAX_WIDTH and prob > self.MIN_PROB:
        target = np.interp(v_ego, [self.MIN_SPEED, self.FULL_SPEED], [0., 1.]) * np.interp(prob, [self.MIN_PROB, self.FULL_PROB], [0., 1.])
        accel = float(np.clip(self.GAIN * error, -self.MAX_LAT_ACCEL, self.MAX_LAT_ACCEL))
        self.correction += (accel - self.correction) * DT_MDL / (self.FILTER_T + DT_MDL)
    step = DT_MDL / (self.FADE_IN_T if target > self.weight else self.FADE_OUT_T)
    self.weight = float(np.clip(target, self.weight - step, self.weight + step))
    if self.weight == 0.:
      self.correction = 0.
    return self.weight * self.correction / max(v_ego, 1.) ** 2


class ParallaxPilot:
  """in plannerd: the state, the plan with it, and whether it steers"""
  def __init__(self):
    self.auto = ParallaxAuto()
    self.lane_assist = LaneAssist()
    self.trim = 0.
    self.state, self.steer, self.lane_curvature = NONE, False, 0.
    self.lower = False  # it holds the plan down now
    self.jetson = False  # where the forecast is from, for the screen
    self.last = None
    self.logged = -math.inf

  def allowed(self, sm, now):
    """the car drives itself, with no pedal"""
    cs, cc = sm['carState'], sm['carControl']
    return (cs.canValid and str(cs.gearShifter) == 'drive' and math.isfinite(cs.vEgo) and cs.vEgo > -.05 and
            not (cs.gasPressed or cs.brakePressed or cs.brakeHoldActive or cs.parkingBrake) and cc.enabled and cc.longActive and
            fresh(sm, 'carState', now, .15) and fresh(sm, 'carControl', now, .15))

  def forecast(self, sm, mode):
    p, model = sm['s20Parallax'], sm['modelV2']
    ok = (sm.valid['s20Parallax'] and sm.alive['s20Parallax'] and p.mode == mode and model.big and
          0 <= model.frameId - p.frameId <= MAX_FRAMES and A_MIN <= p.accel <= A_MAX and math.isfinite(p.curvature))
    return p if ok else None

  def select(self, sm, now, mode, on, autospeed, plan):
    """-> the state of this cycle"""
    if mode not in (SPEED, STEER, AUTO):
      return NONE
    if not on or not autospeed:
      return OFF
    if self.forecast(sm, mode) is None:
      return NO_FORECAST
    if not self.allowed(sm, now):
      return READY
    if mode != AUTO:
      return ACTIVE
    if sm['carState'].steeringPressed:
      return READY
    return self.auto.update(sm['carState'], sm, now, plan) or READY

  def update(self, sm, now, mode, on, autospeed, plan):
    """plan: parallax_auto.Plan -> the accel and the stop that go out"""
    try:
      return self.apply(sm, now, mode, on, autospeed, plan)
    except Exception:
      # the plan goes on without it
      if now - self.logged > 10.:
        cloudlog.exception("parallax plan")
        self.logged = now
      self.auto.reset()
      self.lane_assist.reset()
      self.trim, self.state, self.steer, self.lane_curvature, self.lower = 0., NO_FORECAST, False, 0., False
      return plan.a_target, plan.should_stop

  def apply(self, sm, now, mode, on, autospeed, plan):
    if self.last is not None and not 0 <= now - self.last < .15:
      self.auto.reset()
    self.last = now
    accel, stop = plan.a_target, plan.should_stop
    self.jetson = sm.alive['s20Parallax'] and sm.valid['s20Parallax'] and bool(sm['s20Parallax'].jetson)
    cs = sm['carState']
    self.state = self.select(sm, now, mode, on, autospeed, plan)
    active = self.state in (ACTIVE, SECTION, CROSSING, *DECEL_ONLY)
    if not active and (mode != AUTO or self.state != READY or not self.allowed(sm, now) or cs.steeringPressed):
      self.auto.reset()
    p = sm['s20Parallax']
    if self.state in (CROSSING, *DECEL_ONLY) and (cs.standstill or plan.fcw or plan.should_stop or plan.red):
      active, self.state = False, READY
    if self.state in DECEL_ONLY:
      wanted = CITY_KPH[0] <= cs.vEgo * 3.6 < CITY_KPH[1] and not p.shouldStop and p.accel < min(0., accel)
      self.trim = min(TRIM_MAX, self.trim + TRIM_RATE * DT_MDL, accel - p.accel) if wanted else 0.
      accel -= self.trim
      if not wanted:
        self.state = READY
    else:
      self.trim = 0.
      if active:
        accel, stop = min(accel, float(p.accel)), stop or bool(p.shouldStop)
    self.lower = accel < plan.a_target - 1e-3 or stop and not plan.should_stop
    self.steer = active and mode in (STEER, AUTO) and self.state in (ACTIVE, SECTION, CROSSING)
    self.lane_curvature = self.lane_assist.update(cs, sm['modelV2'], self.steer and sm['carControl'].latActive)
    return accel, stop


class ParallaxSteering:
  """in controlsd: whether the small network's curvature is taken now, and how"""
  def __init__(self):
    self.active = False
    self.turn_sign = 0
    self.exit_until = self.hold_until = 0.

  def select(self, now, cs, meta, wanted, model_curvature, curvature, lat_active):
    self.active = False
    if not lat_active:
      self.turn_sign = 0
      self.exit_until = self.hold_until = 0.
      return False
    # watched also while it is not wanted: the wheel goes back some seconds after the turn desire ends
    turning = meta.desire in (Desire.turnLeft, Desire.turnRight)
    if turning:
      self.turn_sign = -1 if meta.desire == Desire.turnLeft else 1
      self.exit_until = now + 6.
    if cs.steeringPressed or meta.laneChangeState in (LaneChangeState.laneChangeStarting, LaneChangeState.laneChangeFinishing):
      self.hold_until = max(self.hold_until, now + .75)
    if not wanted:
      return False
    # not into the old turn once more, when the big model's way is straight again
    if not turning and now < self.exit_until and self.turn_sign * model_curvature <= 0. and self.turn_sign * curvature > .003:
      self.hold_until = max(self.hold_until, self.exit_until)
    self.active = now >= self.hold_until
    return self.active

  @staticmethod
  def target(cs, meta, curvature, previous, dt):
    """above 72 km/h on a straight road a 0.1 s filter, none in bends"""
    if cs.vEgo <= 20. or cs.leftBlinker or cs.rightBlinker or meta.laneChangeState != LaneChangeState.off or meta.desire != Desire.none:
      return curvature
    accel = max(abs(curvature), abs(previous)) * cs.vEgo ** 2
    weight = min(1., (cs.vEgo - 20.) / 2., max(0., (.8 - accel) / .4))
    return curvature + weight * math.exp(-dt / .10) * (previous - curvature)
