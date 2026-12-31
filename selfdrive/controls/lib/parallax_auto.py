"""When the small network beside the big model (selfdrive/modeld/parallax) is let in by itself, ParallaxMode "Auto": at a red light, on
the way through a turn or a fork of the route, just after a red light the car stood at, and in the city for a curve or a standing car
ahead that the big model slows for too. It chooses the section only: it never engages, starts the car, steers or signals."""
import math
from bisect import bisect_left
from dataclasses import dataclass

# longitudinalPlan.parallaxState, shown on the driving screen
NONE, OFF, READY, ACTIVE, SECTION, CROSSING, CURVE, STOPPED_LEAD, NO_FORECAST = range(9)
DECEL_ONLY = (CURVE, STOPPED_LEAD)
RED, GREEN, YELLOW = 1, 2, 3
E2E_STOP, E2E_STOPPED = 3, 5  # XState
CITY_KPH = 25., 82.


@dataclass
class Plan:
  """this cycle's plan without the small network, and what is known of the light and the route"""
  a_target: float = 0.
  should_stop: bool = False
  fcw: bool = False
  has_lead: bool = False
  x_state: int = 1
  traffic: int = 0         # the model's light: 0 none, RED, GREEN
  color: int = 0           # the nav app's light for ego's way, else the model's
  signal_off: bool = False  # no lights here (a motorway)
  route: bool = False      # the nav app guides
  turn_info: int = -1      # gcMan.xTurnInfo
  turn_dist: float = 0.
  atc_type: str = "none"
  turn_speed: float = 0.   # km/h, gcMan.vTurnSpeed, + right

  @property
  def red(self):
    return self.traffic == RED or self.color in (RED, YELLOW)

  @property
  def green(self):
    return self.traffic == GREEN and self.color == GREEN


def fresh(sm, key, now, limit):
  return sm.seen[key] and sm.valid[key] and sm.alive[key] and 0 <= now - sm.logMonoTime[key] * 1e-9 < limit


def near_maneuver(plan, speed, previous_distance):
  """a turn or a fork of the route close ahead; not one that is prepared or canceled"""
  if not plan.route or plan.turn_info not in (1, 2, 3, 4):
    return False
  if plan.atc_type not in ('', 'none', 'turn left', 'turn right', 'fork left', 'fork right', 'atc left', 'atc right'):
    return False
  approach = min(120., max(35., speed * 6.))
  # braking on the way does not put the same point outside again
  limit = approach if previous_distance is None else max(approach, previous_distance + 10.)
  return 0 < plan.turn_dist <= limit


def pose_ok(sm, now):
  pose = sm['livePose']
  return fresh(sm, 'livePose', now, .15) and pose.inputsOK and pose.sensorsOK and pose.posenetOK and pose.angularVelocityDevice.valid


class ManeuverExit:
  """past the point of the turn: until the car is straight again"""
  def __init__(self, kind, now):
    self.kind = kind
    self.started = self.last = now
    self.distance = 0.
    self.turning = False
    self.straight_since = None

  def continuing(self, cs, sm, now):
    self.distance += cs.vEgo * (now - self.last)
    self.last = now
    elapsed = now - self.started
    if elapsed >= 8. or self.distance >= 65. or cs.standstill or cs.vEgo < .3:
      return False

    if self.kind in (3, 4):
      meta = sm['modelV2'].meta
      return str(meta.laneChangeDirection) == ('left' if self.kind == 3 else 'right') and \
             str(meta.laneChangeState) in ('laneChangeStarting', 'laneChangeFinishing')

    if not pose_ok(sm, now):
      return False
    # yaw is positive to the right, the steering wheel angle to the left
    sign = 1 if self.kind == 1 else -1
    yaw, angle = -sign * math.degrees(sm['livePose'].angularVelocityDevice.z), sign * cs.steeringAngleDeg
    if not (math.isfinite(yaw) and math.isfinite(angle)) or yaw < -5 or angle < -20:
      return False
    if yaw >= 5 and angle >= 15:
      self.turning = True
    if not self.turning:
      return elapsed < 1.5 and self.distance < 12.  # the guide goes to the next point just before the car turns
    if abs(yaw) > 3 or abs(angle) > 12:
      self.straight_since = None
    elif self.straight_since is None:
      self.straight_since = now
    return self.straight_since is None or now - self.straight_since < .5


def predicts_braking(velocity, speed):
  """the big model loses 4 km/h in 3 s and 8 km/h in 5 s"""
  times, values = list(velocity.t), list(velocity.x)
  if (len(times) != len(values) or len(times) < 3 or times[0] != 0 or times[-1] < 5 or
      not all(math.isfinite(t) and math.isfinite(v) for t, v in zip(times, values, strict=True)) or
      any(a >= b for a, b in zip(times, times[1:], strict=False)) or abs(values[0] - speed) >= 5 / 3.6):
    return False

  def loss(t):
    i = bisect_left(times, t)
    f = (t - times[i - 1]) / (times[i] - times[i - 1])
    return values[0] - (values[i - 1] + f * (values[i] - values[i - 1]))

  return loss(3) >= 4 / 3.6 and loss(5) >= 8 / 3.6


class Approach:
  """a curve or a standing car ahead: the big model slows for some time already AND the radar or the curve speed says why"""
  def __init__(self):
    self.key = self.since = self.forecast_since = None

  def update(self, cs, sm, now, plan):
    if not predicts_braking(sm['modelV2'].velocity, cs.vEgo):
      self.forecast_since = None
    elif self.forecast_since is None:
      self.forecast_since = now
    if self.forecast_since is None or not CITY_KPH[0] <= cs.vEgo * 3.6 < CITY_KPH[1] or plan.should_stop or plan.red:
      self.key = None
      return 0
    lead = sm['radarState'].leadOne
    key = None
    if lead.status:
      if (lead.radar and lead.radarTrackId >= 0 and 4 < lead.dRel <= 80 and abs(lead.vLead) < 2 and
          -cs.vEgo - 3 < lead.vRel < -2 and abs(cs.vEgo + lead.vRel - lead.vLead) < 3):
        key = (STOPPED_LEAD, lead.radarTrackId)
    elif not plan.has_lead and 0 < abs(plan.turn_speed) <= cs.vEgo * 3.6 + 5:
      key = (CURVE, plan.turn_speed > 0)
    if key != self.key:
      self.key, self.since = key, now
    if key is not None and now - self.since >= .25 and now - self.forecast_since >= .5:
      return key[0]
    return 0


class Crossing:
  """the way over the junction after a red light the car stood at in front. It only watches the start, it never makes one"""
  def __init__(self):
    self.reset()

  def reset(self):
    self.red = self.green = self.started = self.last = self.straight = None
    self.distance = 0.

  def update(self, cs, sm, now, plan, lat_active):
    if plan.signal_off or plan.has_lead or sm['radarState'].leadOne.status:
      self.reset()
      return 0
    if plan.red:
      self.green = self.started = None
      if cs.standstill and abs(cs.vEgo) < .1 and plan.traffic == RED and plan.x_state == E2E_STOPPED and plan.color == RED:
        self.red = now
      elif not cs.standstill or plan.color == YELLOW:
        self.red = None
      return 0

    if self.green is None:
      if self.red is None or now - self.red > 3 or not plan.green or cs.vEgo >= 5 / 3.6:
        return 0
      self.red, self.green = None, now

    if self.started is None:
      if now - self.green > 4:
        self.reset()
        return 0
      if cs.standstill or cs.vEgo < 5 / 3.6 or plan.should_stop:
        return 0
      self.started = self.last = now
      self.distance, self.straight = 0., None

    yaw, angle = abs(math.degrees(sm['livePose'].angularVelocityDevice.z)), abs(cs.steeringAngleDeg)
    self.distance += cs.vEgo * (now - self.last)
    self.last = now
    if (cs.standstill or cs.vEgo < .3 or plan.should_stop or not lat_active or not pose_ok(sm, now) or
        not (yaw <= 8 and angle <= 25) or now - self.started >= 9 or self.distance >= 65):
      self.reset()
      return 0
    if self.distance < 35 or yaw > 3 or angle > 12:
      self.straight = None
    elif self.straight is None:
      self.straight = now
    elif now - self.straight >= .5:
      self.reset()
      return 0
    return CROSSING if now - self.started >= .2 else 0


class ParallaxAuto:
  def __init__(self):
    self.reset()

  def reset(self):
    self.crossing = Crossing()
    self.approach = Approach()
    self.clear_section()

  def clear_section(self):
    self.since = self.nearest = self.exit = self.source = None
    self.active = False

  def update(self, cs, sm, now, plan):
    """-> SECTION, CROSSING, CURVE, STOPPED_LEAD or 0; the caller resets it while the car does not drive itself"""
    source = None
    previous = self.nearest if self.active and self.source == plan.turn_info else None
    # some metres after the point again are the GPS, not another turn
    same_exit = self.exit is not None and self.source == plan.turn_info and plan.turn_dist <= 15
    if not same_exit and near_maneuver(plan, cs.vEgo, previous):
      self.exit = None
      source = plan.turn_info
      self.nearest = min(previous, plan.turn_dist) if previous is not None else plan.turn_dist
    elif (self.active and self.nearest is not None and self.nearest <= 15 and plan.route and 'canceled' not in plan.atc_type and
          (self.exit is not None or plan.turn_dist <= 0 or plan.turn_info != self.source or plan.turn_dist > self.nearest + 10)):
      if self.exit is None:
        self.exit = ManeuverExit(self.source, now)
      if self.exit.continuing(cs, sm, now):
        source = self.source
    # a clear road can look green to the model: only a red light the car stops for counts
    if source is None and plan.traffic == RED and plan.x_state in (E2E_STOP, E2E_STOPPED):
      source = 'signal'
      self.nearest = self.exit = None

    extra = 0
    if (source not in (None, 'signal') or plan.fcw or cs.leftBlinker or cs.rightBlinker or not fresh(sm, 'radarState', now, .15) or
        str(sm['modelV2'].meta.laneChangeState) != 'off'):
      self.crossing.reset()
      self.approach = Approach()
    else:
      extra = self.crossing.update(cs, sm, now, plan, sm['carControl'].latActive)
      if self.crossing.green is None:
        extra = self.approach.update(cs, sm, now, plan)
      else:
        self.approach = Approach()
    if source is None:
      self.clear_section()
      return extra
    if source != self.source:
      self.source, self.since = source, now
    self.active = self.active or now - self.since >= .2
    return SECTION if self.active else 0
