"""
Pre-emptive overtake (S20OvertakeSpeed, 0 = off, the default).

On a highway (the navi's road limit 80 km/h or more), a radar lead 20-100 m ahead that has been slower than the set
speed by S20OvertakeSpeed km/h for 1.5 s asks DesireHelper for one lane change to the left. The request rides the NOO
virtual blinker, so a lane change starts only through the gates a NOO lane change uses (road edge, BSD, speed, the
ESP32 exterior blinker) and, by default (S20OvertakeStart 0), only once the driver nudges the wheel the same way.
With S20OvertakeReturn, once the distance gained on the passed vehicle covers its gap plus a margin and the right
side stays clear, one lane change back to the right.

Fail closed: a missing or stale input (set speed, radar lead, the navi's road limit, camera lane lines, BSD) never
asks for a lane change. Never within 2 km of a turn, fork or tollgate on the route, never while the driver, NOO or
the remote asks for a lane change; the brake (before the move), opposite torque or the opposite blinker cancels it.
"""
import math

from openpilot.common.realtime import DT_MDL

IDLE, LEFT_WAIT, LEFT_CHANGE, PASSING, RIGHT_WAIT, RIGHT_CHANGE = range(6)

HIGHWAY_LIMIT_KPH = 80.0      # the navi's road limit that counts as a highway / motorway
LEAD_RANGE_M = (20.0, 100.0)  # radar lead distance an overtake is planned for
LEAD_MIN_KPH = 30.0           # a crawling lead is a jam, not a car to pass
CRUISE_RANGE_KPH = (30.0, 200.0)
TRIGGER_S = 1.5               # the lead stays that slow this long
RELEASE_KPH = 5.0             # before the move: the lead may speed up this much over the trigger speed
LEAD_LOST_S = 1.0             # before the move: lead gone / fast this long ends the request
START_TIMEOUT_S = 10.0        # a request that does not start moving in this time ends
SIGNAL_S = 3.0                # starting by itself: the blinker at least this long first
COOLDOWN_S = 15.0             # after an overtake (or a request that ended) before the next
CANCEL_COOLDOWN_S = 30.0      # after the driver cancelled one
PASS_MARGIN_M = 20.0          # beyond the gap: a long vehicle's length plus a margin
PASS_HEADWAY_S = 1.0          # and this much of our own speed in front of it
RIGHT_OPEN_S = 1.0            # the right side clear this long before going back
PASSING_MAX_S = 90.0          # no way back in this time: stay
MANEUVER_CLEAR_M = 2000.0     # no overtake this close to a turn, fork or tollgate on the route
MANEUVER_KINDS = ("turn", "fork", "uturn", "rotary")


def _finite(value, default=float("nan")):
  try:
    value = float(value)
  except (TypeError, ValueError):
    return default
  return value if math.isfinite(value) else default


def highway(nav):
  """The navi's road limit (fresh speed stream, on route) is a highway's."""
  if not isinstance(nav, dict) or not nav.get("speed_fresh", False) or nav.get("off_route", False):
    return False
  return _finite(nav.get("road_limit_kph"), 0.0) >= HIGHWAY_LIMIT_KPH


def maneuver_near(nav):
  """A turn, fork or tollgate on the route within MANEUVER_CLEAR_M (the current or the next guidance item)."""
  if not isinstance(nav, dict):
    return False
  distance = _finite(nav.get("distance"), -1.0)
  if 0.0 <= distance <= MANEUVER_CLEAR_M and \
     ((nav.get("fresh", False) and nav.get("kind") in MANEUVER_KINDS) or nav.get("tollgate", False)):
    return True
  following = nav.get("next")
  if isinstance(following, dict) and following.get("fresh", False) and following.get("kind") in MANEUVER_KINDS:
    segment = _finite(following.get("segment"), -1.0)
    return distance >= 0.0 and segment >= 0.0 and distance + segment <= MANEUVER_CLEAR_M
  return False


def lead_of(lead):
  """(distance m, speed m/s) of a radar-confirmed lead in the planning range, else None."""
  # the phone ROM's radarState calls "present" "status"
  if lead is None or not (getattr(lead, "present", False) or getattr(lead, "status", False)) or not getattr(lead, "radar", False):
    return None
  distance, speed = _finite(getattr(lead, "dRel", None)), _finite(getattr(lead, "vLead", None))
  if not LEAD_RANGE_M[0] <= distance <= LEAD_RANGE_M[1] or not math.isfinite(speed):
    return None
  return distance, speed


def side_reason(direction, ego_lane, edge_open, blindspot):
  """None when the camera sees a lane on that side (its outer line, not the road edge) and BSD is clear."""
  if not isinstance(ego_lane, dict):
    return "no_lane"
  try:
    current, count = int(ego_lane.get("current", 0)), int(ego_lane.get("count", 0))
  except (TypeError, ValueError):
    return "no_lane"
  if direction < 0:
    lane = ego_lane.get("left_adjacent") is True and current >= 2
  else:
    lane = ego_lane.get("right_adjacent") is True and 1 <= current < count
  if not lane:
    return "no_lane"
  if not edge_open:
    return "road_edge"
  if blindspot:
    return "blindspot"
  return None


class AutoOvertake:
  def __init__(self):
    self.speed_diff_kph = 0    # S20OvertakeSpeed: 0 off
    self.min_speed_kph = 60    # S20OvertakeMinSpeed
    self.return_right = True   # S20OvertakeReturn
    self.nudge = True          # S20OvertakeStart 0: the driver's nudge starts the move
    self.cooldown = 0.0
    self.reason = "off"
    self._idle()

  def _idle(self, cooldown=0.0):
    self.state = IDLE
    self.timer = 0.0
    self.slow_timer = 0.0
    self.lost_timer = 0.0
    self.open_timer = 0.0
    self.finishing_seen = False
    self.lead = None           # (distance, speed) of the vehicle being passed, as last seen
    self.passed_m = 0.0        # distance gained on it since the move started
    self.can_move = False      # waiting: the camera still sees the lane on that side, BSD clear
    self.cooldown = max(self.cooldown, cooldown)

  @property
  def direction(self):
    return -1 if self.state in (LEFT_WAIT, LEFT_CHANGE) else 1 if self.state in (RIGHT_WAIT, RIGHT_CHANGE) else 0

  @property
  def changing(self):
    return self.state in (LEFT_CHANGE, RIGHT_CHANGE)

  def _lead_reason(self, v_cruise_kph, lead, release=False):
    if lead is None:
      return "no_lead"
    lead_kph = lead[1] * 3.6
    if lead_kph < LEAD_MIN_KPH:
      return "slow_traffic"
    if lead_kph > v_cruise_kph - self.speed_diff_kph + (RELEASE_KPH if release else 0.0):
      return "lead_fast"
    return None

  def _road_reason(self, v_ego, v_cruise_kph, nav):
    if not CRUISE_RANGE_KPH[0] <= v_cruise_kph <= CRUISE_RANGE_KPH[1]:
      return "no_set_speed"
    if not highway(nav):
      return "not_highway"
    if maneuver_near(nav):
      return "maneuver"
    if v_ego * 3.6 < self.min_speed_kph:
      return "low_speed"
    return None

  def update(self, active, car, v_cruise_kph, lead, nav, ego_lane, left_open, right_open,
             busy=False, starting=False, finishing=False):
    """One model frame. Returns the lane change asked for: -1 left, 1 right, 0 none.

    active: lateral control on and lane change assist on. lead: radarState.leadOne (or None).
    nav: NavigationRouteData state. ego_lane: lane_count.estimate()'s position (or None).
    left_open / right_open: no road edge on that side. busy: NOO or the remote asks for a lane change.
    starting / finishing: DesireHelper's lane change state (last frame)."""
    self.cooldown = max(0.0, self.cooldown - DT_MDL)
    if self.speed_diff_kph <= 0:
      self._idle()
      self.cooldown = 0.0
      self.reason = "off"
      return 0
    if not active:
      self._idle()
      self.reason = "standby"
      return 0

    v_ego = _finite(car.vEgo, 0.0)
    v_cruise_kph = _finite(v_cruise_kph, 0.0)
    changing = starting or finishing
    seen = lead_of(lead)
    direction = self.direction

    if direction:
      opposite_torque = car.steeringPressed and ((direction < 0 and car.steeringTorque < 0) or
                                                 (direction > 0 and car.steeringTorque > 0))
      opposite_blinker = car.rightBlinker if direction < 0 else car.leftBlinker
      # The brake cancels a request that has not moved yet; a move under way is
      # only stopped by steering intent (finishing it is calmer than swinging back).
      if opposite_torque or opposite_blinker or (car.brakePressed and not self.changing):
        self._idle(CANCEL_COOLDOWN_S)
        self.reason = "canceled"
        return 0
      if busy and not self.changing:
        self._idle(COOLDOWN_S)
        self.reason = "busy"
        return 0

    if self.state in (LEFT_CHANGE, PASSING, RIGHT_CHANGE):
      # Distance gained on the passed vehicle (its speed as last seen).
      self.passed_m += (v_ego - self.lead[1]) * DT_MDL if self.lead else 0.0

    if self.state == IDLE:
      reason = ("blinker" if car.leftBlinker or car.rightBlinker else
                "busy" if busy or changing else
                "brake" if car.brakePressed else
                self._road_reason(v_ego, v_cruise_kph, nav) or self._lead_reason(v_cruise_kph, seen))
      self.slow_timer = self.slow_timer + DT_MDL if reason is None else 0.0
      if reason is None:
        side = side_reason(-1, ego_lane, left_open, car.leftBlindspot)
        reason = ("confirm_slow" if self.slow_timer < TRIGGER_S else
                  "cooldown" if self.cooldown > 0.0 else side)
      if reason is None:
        self.state = LEFT_WAIT
        self.lead = seen
        self.can_move = True
        reason = "nudge" if self.nudge else "signal"
      self.reason = reason

    elif self.state in (LEFT_WAIT, RIGHT_WAIT):
      if starting:
        self.state = LEFT_CHANGE if self.state == LEFT_WAIT else RIGHT_CHANGE
        self.finishing_seen = False
        self.can_move = False
        self.timer = 0.0
        if self.state == LEFT_CHANGE:
          self.passed_m = 0.0
        self.reason = "changing"
      else:
        self.timer += DT_MDL
        if self.state == LEFT_WAIT:
          road = self._road_reason(v_ego, v_cruise_kph, nav)
          lead_reason = self._lead_reason(v_cruise_kph, seen, release=True)
          self.lost_timer = self.lost_timer + DT_MDL if lead_reason else 0.0
          if seen is not None:
            self.lead = seen
          if road:
            self._idle(COOLDOWN_S)
            self.reason = road
            return 0
          if self.lost_timer > LEAD_LOST_S:
            self._idle(COOLDOWN_S)
            self.reason = lead_reason
            return 0
        if self.timer > START_TIMEOUT_S:
          self._idle(COOLDOWN_S)
          self.reason = "timeout"
          return 0
        # DesireHelper holds the start while this side is not confirmed (only the road edge and
        # BSD gate a NOO start there); the request ends by START_TIMEOUT_S if it stays so.
        if self.state == LEFT_WAIT:
          side = side_reason(-1, ego_lane, left_open, car.leftBlindspot)
        else:
          side = side_reason(1, ego_lane, right_open, car.rightBlindspot)
        self.can_move = side is None
        self.reason = side or ("nudge" if self.nudge else "signal")

    elif self.state in (LEFT_CHANGE, RIGHT_CHANGE):
      self.finishing_seen = self.finishing_seen or finishing
      if not changing:
        if not self.finishing_seen:
          self._idle(CANCEL_COOLDOWN_S)
          self.reason = "aborted"
        elif self.state == LEFT_CHANGE and self.return_right and self.lead is not None:
          self.state = PASSING
          self.timer = 0.0
          self.open_timer = 0.0
          self.reason = "passing"
        else:
          self._idle(COOLDOWN_S)
          self.reason = "done"

    elif self.state == PASSING:
      self.timer += DT_MDL
      if changing or busy:
        # The driver (or NOO / the remote) took over the lanes: no way back from here. (Not the
        # blinker: ours may still be blinking from the move; a held left one cancels the way back.)
        self._idle(COOLDOWN_S)
        self.reason = "busy"
        return 0
      if self.timer > PASSING_MAX_S:
        self._idle(COOLDOWN_S)
        self.reason = "return_timeout"
        return 0
      needed = self.lead[0] + PASS_MARGIN_M + v_ego * PASS_HEADWAY_S
      reason = "passing" if self.passed_m < needed else side_reason(1, ego_lane, right_open, car.rightBlindspot)
      self.open_timer = self.open_timer + DT_MDL if reason is None else 0.0
      if reason is None:
        reason = "confirm_right"
        if self.open_timer >= RIGHT_OPEN_S:
          self.state = RIGHT_WAIT
          self.timer = 0.0
          self.can_move = True
          reason = "nudge" if self.nudge else "signal"
      self.reason = reason

    return self.direction
