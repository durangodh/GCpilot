"""
Traffic light stop / go for openpilot longitudinal control, from the reference fork's longitudinal planner
(check_model_stopping, the xState machine, TrafficLightDetectMode and the navigation signal start), without its camera
signal modules, drive modes, soft hold and user stop distance.

  - red / green from the driving model's plan (check_model_stopping): a plan that stops well short of the lead, within
    120-150 m and nearly straight is a red light below 82 km/h; the plan speeding up again for 0.2 s is a green one
  - no lead and a red: e2eStop. The model's stop point (closer by up to 0.7x at speed) is a stopped obstacle for the
    MPC and the cruise speed falls to what comfortable braking allows; below 0.3 m/s e2eStopped (cruise speed 0)
  - stopped and a green: go (e2eCruise), unless the left blinker is on or the nav's left arrow is still off.
    Mode 1 (stop only) waits for the driver's gas pedal
  - a lead within 2 m of the stop point: follow the lead instead. Gas while stopping: no signal stop for 10 s
  - the nav app's C-ITS signal (s20navid's guide file): red -> green starts the car stopped at the light; turning
    left (left blinker or left turn guidance at the light) it waits for the left arrow
  - on a motorway (the TMAP module's current lane road_category 0 or 1, fresh within 10 s, on route) there is no
    signal stop or start: a stop in progress ends, as the reference's signal_road_policy. Without that road
    category (NAVER / Kakao, no lane info, off route) the lights work as everywhere

TrafficLightDetectMode: 0 off, 1 stop only, 2 stop and go (default, as the reference fork).
"""
from collections import deque
from enum import IntEnum
import math
import time

import numpy as np

DT_MDL = 0.05
MS_TO_KPH = 3.6
STEER_ENTRY_LIMIT_DEG = 50.0  # reference traffic_stop.TRAFFIC_STOP_ENTRY_STEERING_LIMIT_DEG
GAS_IGNORE_S = 10.0           # gas while stopping: no signal stop for this long
STOPPED_HOLD_S = 0.5          # stopped this long before a green may start the car
GO_SHOW_S = 2.0               # "signal go" shown this long after starting
# a start from standstill at a green: the planner drives it by the MPC alone, as the reference's acc mode (its
# shouldStop is the MPC's), until this speed or this long. The model's own action still reads "stop" for a while
# after the light changes and its shouldStop held the car at the line.
START_HANDOVER_MS = 3.0
START_MAX_S = 5.0
# the stop obstacle as the reference: model stop point + TrafficStopDistanceAdjust (-1.5 m) moving, -2.0 m stopped,
# against its 5.5 m default stop distance. The car stops ~7 m before the model's stop point.
REF_STOP_DISTANCE = 5.5
ADJUST_MOVING, ADJUST_STOPPED = -1.5, -2.0
ROAD_TIMEOUT = 10.0           # s, the lane stream's road category is used this long (the reference's)
MOTORWAY_CATEGORIES = (0, 1)  # TMAP road category: 0 motorway, 1 urban motorway


class XState(IntEnum):
  lead = 0
  cruise = 1
  e2eCruise = 2
  e2eStop = 3
  e2ePrepare = 4
  e2eStopped = 5


class TrafficState(IntEnum):
  off = 0
  red = 1
  green = 2


class MovingAverage:
  """reference common/filter_simple.MyMovingAverage"""
  def __init__(self, size):
    self.values = deque(maxlen=size)

  def process(self, value, median=False):
    self.values.append(value)
    return float(np.median(self.values)) if median else float(sum(self.values)) / len(self.values)


def nav_phase(route, left: bool):
  """the nav's signal phase ("red" / "yellow" / "green" / None) for the movement ego makes: the route's own pick
  (straight, or left with left turn guidance at the light), left with the left blinker on"""
  if route is None:
    return None
  try:
    state = route.update()
    signal = state.get("signal") if isinstance(state, dict) else None
    if left and isinstance(signal, dict):
      root = route.cached_root or {}
      raw = root.get("traffic_signal")
      guidance = {"fresh": True, "kind": "turn", "direction": -1, "distance": signal.get("distance", -1.0)}
      signal = route.signal_state(raw, True, guidance)
    return signal.get("phase") if isinstance(signal, dict) else None
  except Exception:
    return None


def on_motorway(route, now=None) -> bool:
  """a fresh, explicit motorway road category from the nav app's current lane, on route"""
  if route is None:
    return False
  try:
    route.update()
    root = route.cached_root
    if not isinstance(root, dict):
      return False
    status = root.get("navigation_status") or {}
    if isinstance(status, dict) and (status.get("off_route") or status.get("offRoute")):
      return False
    lane = root.get("lane_current")
    received = (root.get("stream_updated_at_ms") or {}).get("lane_current")
    if not isinstance(lane, dict) or received is None:
      return False
    age = (time.time() if now is None else now) - float(received) / 1000.0
    category = lane.get("road_category")
    return -5.0 <= age <= ROAD_TIMEOUT and type(category) is int and category in MOTORWAY_CATEGORIES
  except Exception:
    return False


class SignalStop:
  def __init__(self, route=None):
    self.route = route
    self.mode = 2
    self.reset()

  def reset(self):
    self.xState = XState.cruise
    self.trafficState = TrafficState.off
    self.xStopFilter = MovingAverage(3)
    self.xStopFilter2 = MovingAverage(15)
    self.vFilter = MovingAverage(10)
    self.stopSignCount = self.startSignCount = 0
    self.stopping_count = 0
    self.traffic_starting_count = 0
    self.actual_stop_distance = 0.0
    self.stop_x_rl = None
    self.nav_phase_last = None
    self.stay_stop = False
    self.go_count = 0
    self.start_count = 0
    self.stop_dist = 1000.0
    self.suspended = False

  # ---- reference check_model_stopping ----
  def check_model_stopping(self, v_cruise, v, v_ego, a_ego, model_x, y, d_rel):
    v_ego_kph = v_ego * MS_TO_KPH
    model_v = self.vFilter.process(v[-1])
    start_sign = model_v > 5.0 or model_v > (v[0] + 2)
    if v_ego_kph < 1.0:
      stop_sign = model_x < 20.0 and model_v < 10.0
    elif v_ego_kph < 82.0:
      stop_sign = (model_x < d_rel - 3.0 and
                   model_x < np.interp(v[0] * 3.6, [60, 80], [120.0, 150]) and
                   ((model_v < 3.0) or (model_v < v[0] * 0.7)) and
                   abs(y[-1]) < 5.0)
      # slowing while cruising (speed cameras etc.) gives false reds
      if v_cruise != 0 and (self.xState == XState.e2eCruise and a_ego < -1.0):
        stop_sign = False
    else:
      stop_sign = False
    self.stopSignCount = self.stopSignCount + 1 if stop_sign else 0
    self.startSignCount = self.startSignCount + 1 if start_sign and not stop_sign else 0
    if self.stopSignCount > 0:
      self.trafficState = TrafficState.red
    elif self.startSignCount * DT_MDL > 0.2:
      self.trafficState = TrafficState.green
    else:
      self.trafficState = TrafficState.off

  # ---- the reference's navigation signal start, with the nav app's C-ITS phase ----
  def _update_nav(self, left_turn: bool, left_blinker: bool):
    left = left_turn or left_blinker
    phase = None if self.suspended else nav_phase(self.route, left)
    trigger_start = False
    self.stay_stop = False
    if left:
      if self.nav_phase_last in ("red", "yellow") and phase == "green":  # red -> left arrow
        trigger_start = True
      elif phase in ("red", "yellow"):
        self.stay_stop = True
    elif self.nav_phase_last in ("red", "yellow") and phase == "green":  # red -> green
      trigger_start = True
    self.nav_phase_last = phase
    if trigger_start and self.xState in (XState.e2eStop, XState.e2eStopped):
      self.xState = XState.e2eCruise
      self.traffic_starting_count = GAS_IGNORE_S / DT_MDL
      return True
    return False

  def _left_turn_guidance(self):
    try:
      state = self.route.state if self.route is not None else None
      sig = state.get("signal") if isinstance(state, dict) else None
      return (isinstance(state, dict) and isinstance(sig, dict) and state.get("fresh") and
              state.get("kind") in ("turn", "uturn") and
              (state.get("kind") == "uturn" or state.get("direction", 0) < 0) and
              abs(float(state.get("distance", -1.0)) - float(sig.get("distance", -1.0))) <= 30.0)
    except Exception:
      return False

  def update(self, CS, radar_lead, model, v_cruise, comfort_brake, stop_distance):
    """-> (v_cruise m/s, MPC stop obstacle m or None). CS carState, radar_lead radarState.leadOne, model modelV2,
    v_cruise m/s, comfort_brake m/s^2 and stop_distance m of the planner's MPC."""
    went = False
    v_ego, a_ego = CS.vEgo, CS.aEgo
    v_ego_kph = v_ego * MS_TO_KPH
    if self.mode == 0 or min(len(model.position.x), len(model.position.y), len(model.velocity.x)) < 33:
      self.reset()
      return v_cruise, None

    # motorway: no signal detection, a signal stop in progress ends (reference signal_road_policy)
    suspended = on_motorway(self.route)
    if suspended != self.suspended:
      self.vFilter = MovingAverage(10)
      self.stopSignCount = self.startSignCount = 0
    self.suspended = suspended
    if suspended and self.xState in (XState.e2eStop, XState.e2eStopped, XState.e2ePrepare):
      self.xState = XState.e2eCruise
      self.actual_stop_distance = 0.0
      self.stopping_count = 0

    went = self._update_nav(self._left_turn_guidance(), CS.leftBlinker)

    x, y, v = model.position.x, model.position.y, model.velocity.x
    lead_detected = bool(radar_lead.status)

    # reference update_stop_dist and the rate-limited stop point (closes at most v*dt + 0.5 m a frame)
    stop_x_raw = self.xStopFilter2.process(self.xStopFilter.process(x[31], median=True))
    if self.stop_x_rl is None or stop_x_raw > self.stop_x_rl:
      self.stop_x_rl = stop_x_raw
    else:
      self.stop_x_rl = max(self.stop_x_rl - (v_ego * DT_MDL + 0.5), stop_x_raw)
    stop_model_x = self.stop_x_rl
    stop_model_x_rl = self.stop_x_rl
    lead_in_stop_range = (lead_detected and math.isfinite(radar_lead.dRel) and radar_lead.dRel > 0 and
                          math.isfinite(stop_x_raw) and (radar_lead.dRel - stop_x_raw) < 2.0)

    # red slow roll: while a red stop rolls to the line below 3 m/s a green / off frame does not end it
    stop_hold = self.xState == XState.e2eStop and v_ego < 3.0

    if suspended:
      self.trafficState = TrafficState.off
      self.stopSignCount = self.startSignCount = 0
    else:
      self.check_model_stopping(v_cruise, v, v_ego, a_ego, x[-1], y, radar_lead.dRel if lead_detected else 1000)
    cb = comfort_brake

    if self.xState == XState.e2eStopped:
      if CS.gasPressed:
        self.xState = XState.e2eCruise
      elif lead_in_stop_range:
        self.xState = XState.lead
      elif self.stopping_count == 0:
        if (self.trafficState == TrafficState.green and not self.stay_stop and not CS.leftBlinker and
            self.mode != 1):
          self.xState = XState.e2eCruise
          went = True
      self.stopping_count = max(0, self.stopping_count - 1)
      v_cruise = 0.0
    elif self.xState == XState.e2eStop:
      self.stopping_count = 0
      if CS.gasPressed:
        self.xState = XState.e2eCruise
        self.traffic_starting_count = GAS_IGNORE_S / DT_MDL
      elif lead_in_stop_range:
        self.xState = XState.lead
      elif self.trafficState == TrafficState.green and not stop_hold:
        self.xState = XState.e2eCruise
        went = True
      else:
        cb = comfort_brake * 0.9
        ratio = np.interp(v_ego_kph, [0, 100], [1.0, 0.7])  # far model stop points shrink at speed
        stop_dist = stop_model_x_rl * np.interp(stop_model_x_rl, [0, 50], [1.0, ratio])
        if stop_hold:
          # green / off frames carry the go plan into the filters for ~1 s: track only frames that plan a stop
          if self.actual_stop_distance > 10.0 and v[-1] < max(3.0, v[0] * 0.7):
            hold_x = x[31] * np.interp(x[31], [0, 50], [1.0, ratio])
            self.actual_stop_distance += 0.1 * (hold_x - self.actual_stop_distance)
        elif stop_dist > 10.0:
          self.actual_stop_distance = stop_dist
        stop_model_x = 0
        if v_ego < 0.3:
          self.stopping_count = STOPPED_HOLD_S / DT_MDL
          self.xState = XState.e2eStopped
    else:  # lead, cruise, e2eCruise
      self.traffic_starting_count = max(0, self.traffic_starting_count - 1)
      if lead_detected:
        self.xState = XState.lead
      elif (self.trafficState == TrafficState.red and abs(CS.steeringAngleDeg) < STEER_ENTRY_LIMIT_DEG and
            self.traffic_starting_count == 0):
        self.xState = XState.e2eStop
        self.actual_stop_distance = stop_model_x_rl
      else:
        self.xState = XState.e2eCruise

    stopping = self.xState in (XState.e2eStop, XState.e2eStopped)
    if (self.trafficState in (TrafficState.off, TrafficState.green) and not stop_hold) or not stopping:
      stop_model_x = 1000.0
    self.actual_stop_distance = max(0.0, self.actual_stop_distance - v_ego * DT_MDL)
    if stop_model_x == 1000.0:
      self.actual_stop_distance = 0.0
    elif self.actual_stop_distance > 0:
      stop_model_x = 0.0
    if stopping:  # as the reference: the rate limit holds only outside a signal stop
      self.stop_x_rl = stop_x_raw
    self.stop_dist = max(stop_model_x + self.actual_stop_distance, 0.0)

    self.go_count = int(GO_SHOW_S / DT_MDL) if went else max(0, self.go_count - 1)
    if went and v_ego < 1.0:
      self.start_count = int(START_MAX_S / DT_MDL)
    elif (stopping or v_ego > START_HANDOVER_MS or getattr(CS, 'brakePressed', False) or
          self.xState == XState.lead):
      self.start_count = 0
    else:
      self.start_count = max(0, self.start_count - 1)

    if not (stopping and self.stop_dist < 300.0):
      return v_cruise, None
    v_soft = math.sqrt(max(0.0, 2.0 * cb * max(self.stop_dist - 1.0, 0.0)))
    adjust = ADJUST_MOVING if v_ego > 0.1 else ADJUST_STOPPED
    obstacle = max(0.0, self.stop_dist + adjust) - REF_STOP_DISTANCE + stop_distance
    return min(v_cruise, v_soft), obstacle

  @property
  def starting(self) -> bool:
    """starting from standstill at a green: the planner leaves the model's own stop out (START_MAX_S)"""
    return self.start_count > 0

  @property
  def signal(self) -> int:
    """0 none, 1 stopping / stopped for a light, 2 going at a green (2 s)"""
    if self.xState in (XState.e2eStop, XState.e2eStopped):
      return 1
    return 2 if self.go_count > 0 else 0


class ModelRedLight:
  """Autospeed Always with Traffic lights off: whether the driving model plans a red light stop right now, by the
  same red as the traffic light stop (SignalStop.check_model_stopping: a plan that stops well short of the lead, within
  120-150 m, nearly straight, below 82 km/h; at a standstill a plan that stays short and slow). The planner leaves the
  model's speed out then, so red lights belong to the Traffic lights option alone (on request). Held HOLD_S after the
  red ends, so the model's slowing does not come back for a frame or two between reds."""
  HOLD_S = 1.0

  def __init__(self):
    self.sig = SignalStop()
    self.hold = 0.0

  def reset(self):
    self.sig.reset()
    self.hold = 0.0

  def update(self, CS, radar_lead, model, v_cruise) -> bool:
    x, y, v = model.position.x, model.position.y, model.velocity.x
    if min(len(x), len(y), len(v)) < 33:
      self.reset()
      return False
    lead = bool(radar_lead.status)
    self.sig.check_model_stopping(v_cruise, v, CS.vEgo, CS.aEgo, x[-1], y, radar_lead.dRel if lead else 1000)
    if self.sig.trafficState == TrafficState.red:
      self.hold = self.HOLD_S
    else:
      self.hold = max(0.0, self.hold - DT_MDL)
    return self.hold > 0.0
