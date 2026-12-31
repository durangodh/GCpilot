"""
The reference's auto turn control (ATC: its server: _update_tbt, update_auto_turn, calculate_current_speed) on the
phone ROM, fed by the nav app's guide (Naver / TMAP through s20navid, read with NavigationRouteData).

Each planner cycle AutoTurn.update gives the reference's gcMan turn fields:
  xTurnInfo   1 left turn, 2 right turn, 3 fork left, 4 fork right, 5 rotary, 6 tollgate, 7 U-turn, 8 destination
  xDistToTurn m to the maneuver point, carried on by ego's speed between the app's updates (the reference counts it
              down by the distance travelled and takes the app's value whenever one comes)
  atcType     "turn left/right", "atc left/right", "fork left/right" (+ " prepare" / " canceled"), "straight", "none"
              a fork is canceled by the driver's wheel, a turn while the model's path is not the route's (route_check.py)
  atc_desired km/h, the speed for the current and the next maneuver (250 none)
The reference's AutoTurnControl (0 off, 1 steering (lane change / turn), 2 steering and speed, 3 speed only) from the
switch AutoTurnControl (on / off) and AutoTurnControlMode (0 steering, 1 speed, 2 steering and speed), on request.

Only what the nav app gives is used: the reference's helpers that need the car's own navigation (ramp fork speed from
its curve data, the city turn angle, the exit taper, keeping the mainline) have no input here and stay off, as in
the reference without that navigation.
"""
import math
import time

import numpy as np

from s20.navi.params_extra import atc_mode
from s20.navi.route_check import RouteCheck

# the reference's _update_tbt table (TMAP turn types)
TURN_TYPE_MAPPING = {
  12: ("turn", "left", 1),
  16: ("turn", "sharp left", 1),
  13: ("turn", "right", 2),
  19: ("turn", "sharp right", 2),
  102: ("off ramp", "slight left", 3),
  105: ("off ramp", "slight left", 3),
  112: ("off ramp", "slight left", 3),
  115: ("off ramp", "slight left", 3),
  101: ("off ramp", "slight right", 4),
  104: ("off ramp", "slight right", 4),
  111: ("off ramp", "slight right", 4),
  114: ("off ramp", "slight right", 4),
  7: ("fork", "left", 3),
  44: ("fork", "left", 3),
  17: ("fork", "left", 3),
  75: ("fork", "left", 3),
  76: ("fork", "left", 3),
  118: ("fork", "left", 3),
  6: ("fork", "right", 4),
  43: ("fork", "right", 4),
  73: ("fork", "right", 4),
  74: ("fork", "right", 4),
  123: ("fork", "right", 4),
  124: ("fork", "right", 4),
  117: ("fork", "right", 4),
  131: ("rotary", "slight right", 5),
  132: ("rotary", "slight right", 5),
  140: ("rotary", "slight left", 5),
  141: ("rotary", "slight left", 5),
  133: ("rotary", "right", 5),
  134: ("rotary", "sharp right", 5),
  135: ("rotary", "sharp right", 5),
  136: ("rotary", "sharp left", 5),
  137: ("rotary", "sharp left", 5),
  138: ("rotary", "sharp left", 5),
  139: ("rotary", "left", 5),
  142: ("rotary", "straight", 5),
  14: ("turn", "uturn", 7),
  201: ("arrive", "straight", 8),
  51: ("notification", "straight", 0),
  52: ("notification", "straight", 0),
  53: ("notification", "straight", 0),
  54: ("notification", "straight", 0),
  55: ("notification", "straight", 0),
  153: ("", "", 6),  # TG
  154: ("", "", 6),  # TG
  249: ("", "", 6),  # TG
  # GC pilot: the Naver module's own types (s20navid) and the Naver / Kakao destination
  1000: ("turn", "left", 1),
  1001: ("turn", "right", 2),
  1002: ("fork", "left", 3),
  1006: ("fork", "left", 3),
  1003: ("fork", "right", 4),
  1007: ("fork", "right", 4),
  2: ("arrive", "straight", 8),
}

ATC_ADAPTIVE_KEEP_RATIO = 0.8        # keep at least 80% of the approach speed through the maneuver
ATC_ADAPTIVE_MIN_KPH = 50.0          # never target below this on controlled-access roads
ATC_ADAPTIVE_MAIN_LIMIT_RATIO = 0.6
ATC_APPROACH_LATCH_DIST_M = 400.0    # approach speed is frozen inside this distance (before ATC braking starts)
NEXT_TURN_JUMP_M = 40.0              # the app's distance grows by more than this: the next turn
ROUTE_READ_S = 0.2                   # how often the route line is looked at
DIST_TRAVEL_MAX_S = 1.0              # one cycle's distance travelled is counted for at most this long


def turn_info(turn_type, tollgate=False):
  """-> (navType, navModifier, xTurnInfo); a tollgate the module flags (Naver 121-123, Kakao 84/85) as the reference's TG"""
  if turn_type in TURN_TYPE_MAPPING:
    return TURN_TYPE_MAPPING[turn_type]
  if tollgate:
    return "", "", 6
  return "invalid", "", -1


def calculate_current_speed(left_dist, safe_speed_kph, safe_time, safe_decel_rate):
  safe_speed = safe_speed_kph / 3.6
  safe_dist = safe_speed * safe_time
  decel_dist = left_dist - safe_dist

  if decel_dist <= 0:
    return safe_speed_kph

  # v_i^2 = v_f^2 + 2ad
  temp = safe_speed**2 + 2 * safe_decel_rate * decel_dist  # 공식에서 감속 적용

  if temp < 0:
    speed_mps = safe_speed
  else:
    speed_mps = math.sqrt(temp)
  return max(safe_speed_kph, min(250, speed_mps * 3.6))


class AutoTurn:
  def __init__(self, route=None, params=None):
    if route is None:
      from s20.glb.navigation_route import NavigationRouteData
      route = NavigationRouteData()
    self.route = route
    self.params = params
    self.next_params = 0.0
    self.autoTurnControl = 0
    self.autoTurnControlSpeedTurn = 20
    self.autoTurnControlTurnEnd = 6
    # GC pilot: the reference's AutoNaviSpeedDecelRate default (1.2 m/s^2), fixed: our AutoNaviSpeedDecelRate is the
    # camera slowdown (0.4) and too soft for turns
    self.autoNaviSpeedDecelRate = 1.2

    self.nRoadLimitSpeed = 30
    self.road_limit_known = False
    self.nTBTNextRoadWidth = 0
    self.xTurnInfo = self.xTurnInfoNext = -1
    self.xDistToTurn = self.xDistToTurnNext = 0.0
    self.app_key = None
    self.last_t = None
    self.active = False
    self.highway = False

    self.atcType = "none"
    self.atcSpeed = 0
    self.atcDist = 0
    self.atc_desired = 250.0
    self.atc_paused = False
    self.atc_approach = None

    self.route_check = RouteCheck()
    self.turn_id = 0  # counts the turns
    self.next_route_read = 0.0
    self.check_t = None

  def _read_params(self, now):
    if now < self.next_params:
      return
    self.next_params = now + 1.0
    try:
      if self.params is None:
        from openpilot.common.ref_params import RefParams
        self.params = RefParams()
      p = self.params
      self.autoTurnControl = atc_mode(p.get_int("AutoTurnControl"), p.get_int("AutoTurnControlMode"))
      self.autoTurnControlSpeedTurn = p.get_int("AutoTurnControlSpeedTurn")
      self.autoTurnControlTurnEnd = p.get_int("AutoTurnControlTurnEnd")
    except Exception:
      pass

  def _update_guide(self, state, v_ego, now):
    """the reference's _update_tbt and its distance count-down, from the nav app's guide"""
    dt = 0.0 if self.last_t is None else max(0.0, min(DIST_TRAVEL_MAX_S, now - self.last_t))
    self.last_t = now
    delta_dist = max(0.0, v_ego) * dt
    self.xDistToTurn -= delta_dist
    self.xDistToTurnNext -= delta_dist

    self.active = bool(state.get("guidance_fresh"))
    if not self.active:
      self.xTurnInfo = self.xTurnInfoNext = -1
      self.app_key = None
    else:
      road_limit = float(state.get("road_limit_kph") or 0.0) if state.get("speed_fresh") else 0.0
      self.road_limit_known = road_limit > 0
      self.nRoadLimitSpeed = int(road_limit) if road_limit > 0 else 30
      turn_type = int(state.get("turn_type", -1))
      distance = float(state.get("distance", -1.0))
      nxt = state.get("next") or {}
      next_type = int(nxt.get("turn_type", -1)) if nxt else -1
      next_dist = float(nxt.get("segment", -1.0)) if nxt else -1.0
      key = (turn_type, distance, next_type, next_dist)
      if key != self.app_key:  # a new value from the app (they resend an unchanged one)
        self.app_key = key
        last_info = self.xTurnInfo
        self.nTBTNextRoadWidth = float(state.get("next_road_width") or 0.0)
        _, _, self.xTurnInfo = turn_info(turn_type, bool(state.get("tollgate")))
        _, _, self.xTurnInfoNext = turn_info(next_type, bool(nxt.get("tollgate"))) if nxt else ("", "", -1)
        if distance > 0 and self.xTurnInfo > 0:
          if self.xTurnInfo != last_info or distance > self.xDistToTurn + NEXT_TURN_JUMP_M:
            self.turn_id += 1
          self.xDistToTurn = distance
        if next_dist > 0 and self.xTurnInfoNext > 0:
          self.xDistToTurnNext = next_dist + distance

    if self.xTurnInfo < 0 or self.xDistToTurn < -50:
      if self.xDistToTurn > 0:
        self.xDistToTurn = 0
      self.xTurnInfo = -1
      self.xDistToTurnNext = 0
      self.xTurnInfoNext = -1

  def _atc_approach_speed(self, x_turn_info, x_dist_to_turn, v_ego_kph, latch):
    # Speed the car carried into the maneuver, frozen once it is close enough that ATC braking may have begun,
    # so the target does not chase the car's own deceleration down to the floor.
    # The main road's posted limit is latched the same way (it changes to the ramp's sign once the car exits).
    road = float(self.nRoadLimitSpeed)
    if not latch:
      return v_ego_kph, road
    prev = self.atc_approach
    if prev is None or prev[0] != x_turn_info or x_dist_to_turn <= 0 or x_dist_to_turn > prev[1] + 50.0:
      self.atc_approach = [x_turn_info, x_dist_to_turn, v_ego_kph, road]
    else:
      prev[1] = x_dist_to_turn
      if x_dist_to_turn > ATC_APPROACH_LATCH_DIST_M:
        prev[2] = v_ego_kph
        prev[3] = max(prev[3], road)
      else:
        # Never chase deceleration downward once inside the latch distance, but still track acceleration
        # (e.g., accelerating out of an IC tollgate into a fork that first appears < 350 m ahead).
        prev[2] = max(prev[2], v_ego_kph)
        prev[3] = max(prev[3], road)
    return self.atc_approach[2], self.atc_approach[3]

  def update_auto_turn(self, v_ego_kph, carstate, x_turn_info, x_dist_to_turn, check_steer=False, *, highway=False):
    turn_speed = self.autoTurnControlSpeedTurn
    turn_end = self.autoTurnControlTurnEnd
    road_speed = self.nRoadLimitSpeed
    fork_speed = road_speed
    if highway and x_turn_info in (1, 2, 3, 4):
      approach, main_limit = self._atc_approach_speed(x_turn_info, x_dist_to_turn, v_ego_kph, check_steer)
      floor = max(ATC_ADAPTIVE_MIN_KPH, ATC_ADAPTIVE_MAIN_LIMIT_RATIO * main_limit)
      adaptive = max(floor, ATC_ADAPTIVE_KEEP_RATIO * approach)
      turn_speed = fork_speed = max(road_speed, adaptive)
    stop_speed = 1
    tg_speed = road_speed
    turn_dist_for_speed = turn_end * turn_speed / 3.6 # 5
    fork_dist_for_speed = turn_end * fork_speed / 3.6 # 5
    stop_dist_for_speed = 5
    start_fork_dist = np.interp(self.nRoadLimitSpeed, [30, 50, 100], [160, 200, 350])
    start_turn_dist = np.interp(self.nTBTNextRoadWidth, [5, 10], [43, 60])
    turn_info_mapping = {
        1: {"type": "turn left", "speed": turn_speed, "dist": turn_dist_for_speed, "start": start_fork_dist},
        2: {"type": "turn right", "speed": turn_speed, "dist": turn_dist_for_speed, "start": start_fork_dist},
        5: {"type": "straight", "speed": turn_speed, "dist": turn_dist_for_speed, "start": start_turn_dist},
        3: {"type": "fork left", "speed": fork_speed, "dist": fork_dist_for_speed, "start": start_fork_dist},
        4: {"type": "fork right", "speed": fork_speed, "dist": fork_dist_for_speed, "start": start_fork_dist},
        6: {"type": "straight", "speed": tg_speed, "dist": turn_end * tg_speed / 3.6, "start": start_fork_dist},
        7: {"type": "straight", "speed": stop_speed, "dist": stop_dist_for_speed, "start": 1000},
        8: {"type": "straight", "speed": stop_speed, "dist": stop_dist_for_speed, "start": 1000},
    }

    default_mapping = {"type": "none", "speed": 0, "dist": 0, "start": 1000}

    mapping = turn_info_mapping.get(x_turn_info, default_mapping)

    atc_type = mapping["type"]
    atc_speed = mapping["speed"]
    atc_dist = mapping["dist"]
    atc_start_dist = mapping["start"]

    if x_dist_to_turn > atc_start_dist:
      atc_type += " prepare"
    else:
      if atc_type in ["turn left", "turn right"] and x_dist_to_turn > start_turn_dist:
        atc_type = "atc left" if atc_type == "turn left" else "atc right"

    if check_steer:
      if 0 <= x_dist_to_turn < atc_start_dist and atc_type in ["fork left", "fork right"]:
        if not self.atc_paused:
          steering_pressed = carstate.steeringPressed
          steering_torque = carstate.steeringTorque
          if steering_pressed and steering_torque < 0 and atc_type in ["fork left", "atc left"]:
            self.atc_paused = True
          elif steering_pressed and steering_torque > 0 and atc_type in ["fork right", "atc right"]:
            self.atc_paused = True
      else:
        self.atc_paused = False

      if self.atc_paused:
        atc_type += " canceled"

    atc_desired = 250
    # a fork or a tollgate is taken at the road's limit: not known, the car does not slow down to a guess of 30 km/h
    if x_turn_info in (3, 4, 6) and not self.road_limit_known and not (highway and x_turn_info != 6):
      atc_speed = 0
    if atc_speed > 0 and x_dist_to_turn > 0 and not (check_steer and self.atc_paused):
      decel = self.autoNaviSpeedDecelRate
      safe_sec = 2.0
      approach_dist = x_dist_to_turn - atc_dist
      atc_desired = min(atc_desired, calculate_current_speed(approach_dist, atc_speed, safe_sec, decel))

    return atc_desired, atc_type, atc_speed, atc_dist

  def _check_route(self, state, carstate, model, now):
    """-> what is wrong with the way the model takes in the turn ahead, "" nothing or not known (route_check.py)"""
    dt = 0.0 if self.check_t is None else max(0.0, min(0.2, now - self.check_t))
    self.check_t = now
    if model is None or self.xTurnInfo not in (1, 2) or not self.atcType.startswith(("turn ", "atc ")) or not len(model.orientationRate.z):
      self.route_check.reset()
      return ""
    window = None
    if now >= self.next_route_read and state.get("route_fresh"):
      self.next_route_read = now + ROUTE_READ_S
      window = self.route._route_window(state)
    return self.route_check.update(-1 if self.xTurnInfo == 1 else 1, self.turn_id, self.xDistToTurn, window, float(carstate.vEgo),
                                   float(model.orientationRate.z[0]), model.position.x, model.position.y, dt, bool(carstate.steeringPressed))

  def update(self, carstate, highway=False, now=None, model=None):
    """-> atc_desired km/h (250 none); fills xTurnInfo, xDistToTurn, atcType; model: modelV2, None if there is no fresh one"""
    now = time.monotonic() if now is None else now
    self._read_params(now)
    v_ego = float(carstate.vEgo)
    try:
      state = self.route.update()
    except Exception:
      state = {}
    self._update_guide(state if isinstance(state, dict) else {}, v_ego, now)
    self.highway = bool(highway)

    atc_desired, self.atcType, self.atcSpeed, self.atcDist = self.update_auto_turn(
      v_ego * 3.6, carstate, self.xTurnInfo, self.xDistToTurn, True, highway=self.highway)
    atc_desired_next, _, _, _ = self.update_auto_turn(
      v_ego * 3.6, carstate, self.xTurnInfoNext, self.xDistToTurnNext, False, highway=self.highway)

    atc_mode = self.autoTurnControl
    if atc_mode not in [2, 3]:    # auto turn speed control
      atc_desired = atc_desired_next = 250

    if atc_mode not in [1, 2]:    # auto turn control
      self.atcType = "none"
    try:
      off_route = self._check_route(state, carstate, model, now)
    except Exception:
      self.route_check.reset()
      off_route = ""
    if off_route and self.atcType.startswith("turn "):
      self.atcType += " canceled"  # nobody asks the model for this turn; the car stays slow, the driver is told (selfdrived)

    self.atc_desired = float(min(atc_desired, atc_desired_next))
    return self.atc_desired

  def fill(self, msg):
    """msg: gcMan builder"""
    msg.activeGc = 2 if self.active else 0
    msg.nRoadLimitSpeed = int(self.nRoadLimitSpeed)
    msg.xTurnInfo = int(self.xTurnInfo)
    msg.xDistToTurn = int(self.xDistToTurn)
    msg.atcType = self.atcType
    msg.desiredSpeed = int(self.atc_desired)
    msg.desiredSource = "atc" if self.atc_desired < 250 else ""
    msg.externalRouteActive = self.active
