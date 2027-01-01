"""
The nav app's traffic signal and motorway road category for the planner's reference state machine
(update_nav), which also does the model's light the screen shows; the model
part below (update) is the earlier display-only version, kept for its tests.

  - the nav app's C-ITS signal for ego's way (longitudinalPlan.navSignal): straight, or the left arrow with the left
    blinker on or left turn guidance at the light
  - else the driving model's plan (longitudinalPlan.trafficState), the reference fork's check_model_stopping: a plan
    that stops well short of the lead, within 120-150 m and nearly straight is a red light below 82 km/h; the plan
    speeding up again for 0.2 s is a green one
  - on a motorway (the TMAP module's current lane road_category 0 or 1, fresh within 10 s, on route) no model light
  - GC pilot (on request, a red light in an underground car park): no model light out of D, and the model's red is
    taken only once it was seen at RED_ACQUIRE_KPH or more; a standstill keeps it only after such a stop (a standstill
    alone, a parked car or a car park's slow driving shows none). It is forgotten after RED_CLEAR_S of driving on
    without the stop plan, or on green
"""
from collections import deque
from enum import IntEnum
import time

import numpy as np

DT_MDL = 0.05
MS_TO_KPH = 3.6
ROAD_TIMEOUT = 10.0           # s, the lane stream's road category is used this long (the reference's)
MOTORWAY_CATEGORIES = (0, 1)  # TMAP road category: 0 motorway, 1 urban motorway
RED_ACQUIRE_KPH = 15.0        # km/h, the model's red light is taken from this speed only (then kept down to a stop)
RED_CLEAR_S = 1.0             # s of driving on without the model's stop plan forgets it
NOT_DRIVING_GEARS = ("park", "reverse", "neutral")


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
    age = (time.time() if now is None else now) - float(received) / 1000.0  # noqa: TID251  wall clock, as the stream
    category = lane.get("road_category")
    return -5.0 <= age <= ROAD_TIMEOUT and type(category) is int and category in MOTORWAY_CATEGORIES
  except Exception:
    return False


class SignalDisplay:
  def __init__(self, route=None):
    self.route = route
    self.reset()

  def reset(self):
    self.trafficState = TrafficState.off
    self.vFilter = MovingAverage(10)
    self.stopSignCount = self.startSignCount = 0
    self.nav_phase = None
    self.red_latched = False
    self.clear_count = 0
    self.left_turn = False
    self.nav_distance = -1.0
    self.motorway = False

  # ---- reference check_model_stopping ----
  def check_model_stopping(self, v, v_ego, model_x, y, d_rel):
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
    else:
      stop_sign = False
    # GC pilot: a red only from RED_ACQUIRE_KPH (kept through the stop), forgotten after RED_CLEAR_S without it
    if stop_sign and v_ego_kph >= RED_ACQUIRE_KPH:
      self.red_latched = True
    if v_ego_kph >= 1.0 and not stop_sign:
      self.clear_count += 1
      if self.clear_count * DT_MDL >= RED_CLEAR_S:
        self.red_latched = False
    else:
      self.clear_count = 0
    stop_sign = stop_sign and self.red_latched
    self.stopSignCount = self.stopSignCount + 1 if stop_sign else 0
    self.startSignCount = self.startSignCount + 1 if start_sign and not stop_sign else 0
    if self.stopSignCount > 0:
      self.trafficState = TrafficState.red
    elif self.startSignCount * DT_MDL > 0.2:
      self.trafficState = TrafficState.green
      self.red_latched = False
    else:
      self.trafficState = TrafficState.off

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

  def update(self, CS, radar_lead, model):
    """CS carState, radar_lead radarState.leadOne, model modelV2"""
    self.nav_phase = nav_phase(self.route, self._left_turn_guidance() or CS.leftBlinker)
    x, y, v = model.position.x, model.position.y, model.velocity.x
    if min(len(x), len(y), len(v)) < 33:
      self.trafficState = TrafficState.off
      self.stopSignCount = self.startSignCount = 0
      return
    if on_motorway(self.route):
      self.trafficState = TrafficState.off
      self.stopSignCount = self.startSignCount = 0
      return
    if str(getattr(CS, "gearShifter", "drive")) in NOT_DRIVING_GEARS:
      self.trafficState = TrafficState.off
      self.stopSignCount = self.startSignCount = 0
      self.red_latched = False
      return
    lead = bool(radar_lead.status)
    self.check_model_stopping(v, CS.vEgo, x[-1], y, radar_lead.dRel if lead else 1000)

  def update_nav(self, CS):
    """the nav app's part only (the planner's reference state machine does the model's light): its signal for ego's
    way, left turning, and the motorway road category (no model light there)"""
    self.left_turn = bool(self._left_turn_guidance())
    self.nav_phase = nav_phase(self.route, self.left_turn or CS.leftBlinker)
    self.nav_distance = self._nav_distance()
    self.motorway = on_motorway(self.route)

  def _nav_distance(self):
    """m to the nav app's signal, -1 without one"""
    try:
      return float(self.route.state["signal"]["distance"]) if self.nav_phase is not None else -1.0
    except Exception:
      return -1.0

  @property
  def nav_signal(self) -> int:
    """longitudinalPlan.navSignal: 0 none, 1 red, 2 yellow, 3 green"""
    return {"red": 1, "yellow": 2, "green": 3}.get(self.nav_phase, 0)
