"""
Conditional Autospeed (Autospeed = 2): the driving model's accel joins the plan only while a condition holds,
otherwise lead following and the set speed alone (as Autospeed off). The conditions and their numbers are
FrogPilot's Conditional Experimental Mode (frogpilot/controls/lib/conditional_experimental_mode.py and
frogpilot_planner.py, FrogPilot-Testing 9723c5b), each one switched on its own in the Options panel:

  curve        AutospeedCurve       a curve ahead on the model's path (peak lateral accel over 0.6 m/s², 0.4 to let go,
                                    more than 1 s away) or driving in one (1.3 m/s² or more), above 5 m/s, no blinker.
                                    Not while following a lead, nor while the nav route's curves do the curve
                                    slowdown (CurveSpeedSource 1, map_curve set by the planner).
  lead         AutospeedLead        a slower lead (keeping the gap needs 0.2 m/s² or more of braking, from the lead's
                                    planned speed) or a stopped one (planned below 1 m/s); held until the braking
                                    need is gone, or below 5 m/s until the lead pulls away.
  blinker      AutospeedSignalSpeed a blinker below this speed (km/h, 0 off): a turn, not with a lane on that side
                                    above the lane change speed (AutoLaneChangeSpeed).
  below        AutospeedBelowSpeed  below this speed (km/h, 0 off), with no relevant lead.
  red light    only with the Traffic lights option off (that feature does red lights otherwise): the model plans
                                    to slow to 70 % of the speed (75 % to let go) or to stop within 8 s, no lead.

Each condition is filtered to about 1 s (FrogPilot's THRESHOLD 1 - 1/e). At a standstill the model stays in only
for a red light / stop (its plan ends short), not for a lead.
"""
import math

import numpy as np

from openpilot.common.filter_simple import FirstOrderFilter
from openpilot.common.realtime import DT_MDL
from openpilot.selfdrive.controls.lib.longitudinal_mpc_lib.long_mpc import STOP_DISTANCE
from openpilot.selfdrive.modeld.constants import ModelConstants

THRESHOLD = 1 - 1 / math.e
CRUISING_SPEED = 5.0           # m/s
PLANNER_TIME = ModelConstants.T_IDXS[-1]
MINIMUM_PLANNED_SPEED = 2.0    # m/s, slower path points are stop approaches, not curves
LATERAL_ACCEL = 2.0            # m/s², curve speed (FrogPilot DEFAULT_LATERAL_ACCELERATION)
GRAVITY = 9.81
CURVE_AHEAD_ENTER = 0.6        # m/s²
CURVE_AHEAD_EXIT = 0.4
MINIMUM_LATERAL_ACCELERATION = 1.3

LEAD_T_IDXS = np.array(ModelConstants.LEAD_T_IDXS)
LEAD_DECELERATION = 0.2
LEAD_RELEASE_DECELERATION = 0.1
LEAD_GAP_RATIO = 0.75
LEAD_DEPARTURE_SPEED = 1.0
LEAD_STOP_MARGIN = 4.0
MAX_T_FOLLOW = 3.0

MIN_LANE_WIDTH = 2.5           # m, s20/controls/lane_side.py

SPEED_RELEASE_MARGIN = 0.5     # m/s
SLOWDOWN_PERCENTAGE = 0.70
SLOWDOWN_RELEASE_PERCENTAGE = 0.75
STOP_TIME = 8.0
STOPPING_TIMES = [0.5, 1.5]
STOPPING_SPEED = 1.0

KPH_TO_MS = 1 / 3.6


class Status:
  OFF = 0
  CURVE = 1
  LEAD = 2
  SIGNAL = 3
  SPEED = 4
  STOP_LIGHT = 5


class ConditionalAutospeed:
  def __init__(self):
    self.curve = True
    self.lead = True
    self.signal_speed = 0.0
    self.below_speed = 0.0
    self.lane_change_speed = 50 * KPH_TO_MS
    self.map_curve = False

    self.curvature_filter = FirstOrderFilter(0, 0.9, DT_MDL)
    self.slow_lead_filter = FirstOrderFilter(0, 0.45, DT_MDL)
    self.stop_light_filter = FirstOrderFilter(0, 1.5, DT_MDL)
    self.lane_width_filter = FirstOrderFilter(np.zeros(2), 0.15, DT_MDL)
    self.road_edge_filter = FirstOrderFilter(np.zeros(2), 0.15, DT_MDL)

    self.active = False
    self.status = Status.OFF
    self.curve_ahead = False
    self.curve_detected = False
    self.slow_lead_detected = False
    self.stop_light_detected = False
    self.lane_detected_left = False
    self.lane_detected_right = False
    self.lead_relevant = False
    self.prev_standstill = False

  def read_params(self, params):
    self.curve = bool(params.get("AutospeedCurve", return_default=True))
    self.lead = bool(params.get("AutospeedLead", return_default=True))
    self.signal_speed = (params.get("AutospeedSignalSpeed", return_default=True) or 0) * KPH_TO_MS
    self.below_speed = (params.get("AutospeedBelowSpeed", return_default=True) or 0) * KPH_TO_MS
    self.lane_change_speed = (params.get("AutoLaneChangeSpeed", return_default=True) or 0) * KPH_TO_MS

  def reset(self):
    self.active = False
    self.status = Status.OFF
    self.curve_ahead = False
    self.curve_detected = False
    self.slow_lead_detected = False
    self.curvature_filter.x = 0
    self.slow_lead_filter.x = 0

  def update(self, enabled, v_ego, t_follow, stop_lights, plan_should_stop, sm):
    """stop_lights: the red light condition is on (Traffic lights option off). -> True: the model joins the plan"""
    car_state = sm['carState']
    model = sm['modelV2']
    lead = sm['radarState'].leadOne
    v_ego = max(v_ego, 0.)
    blinker = car_state.leftBlinker or car_state.rightBlinker

    model_length = model.position.x[-1] if len(model.position.x) else 0.
    model_stopped = model_length < CRUISING_SPEED * PLANNER_TIME
    self.lead_relevant = self._lead_relevant(lead, car_state.standstill, v_ego, model_length)

    if self.prev_standstill and not car_state.standstill:
      self.stop_light_filter.x = 0
    self.prev_standstill = car_state.standstill
    self._stop_light(v_ego, model, stop_lights)

    if not enabled:
      self.reset()
      return False

    self._lane_detection(v_ego, model, car_state)
    if car_state.standstill:
      self.slow_lead_detected = False
      self.slow_lead_filter.x = 0
    else:
      self._slow_lead(v_ego, t_follow, lead, model)
      self._curve(v_ego, model, sm['controlsState'].curvature, sm['liveParameters'].roll, blinker)

    if car_state.standstill:
      self.active &= self.status != Status.LEAD
      self.active &= model_stopped
      if stop_lights and model.action.shouldStop and not plan_should_stop:
        self.active = True
        self.status = Status.STOP_LIGHT
    else:
      self.active = self._check(v_ego, car_state, blinker)
    if not self.active:
      self.status = Status.OFF
    return self.active

  def _check(self, v_ego, car_state, blinker):
    if self.curve and not self.map_curve and self.curve_detected and (not self.lead_relevant or self.status == Status.CURVE):
      self.status = Status.CURVE
      return True
    if self.lead and self.slow_lead_detected:
      self.status = Status.LEAD
      return True
    if blinker and v_ego < self.signal_speed:
      lane_detected = self.lane_detected_left if car_state.leftBlinker else self.lane_detected_right
      if not lane_detected or v_ego < self.lane_change_speed:
        self.status = Status.SIGNAL
        return True
    margin = SPEED_RELEASE_MARGIN if self.status == Status.SPEED else 0.
    if not self.lead_relevant and (v_ego >= 1 or self.active) and v_ego < self.below_speed + margin:
      self.status = Status.SPEED
      return True
    if self.stop_light_detected:
      self.status = Status.STOP_LIGHT
      return True
    return False

  @staticmethod
  def _lead_relevant(lead, standstill, v_ego, model_length):
    following_speed = max(v_ego, CRUISING_SPEED)
    lead_speed = lead.vLead + min(lead.aLeadK, 0) * PLANNER_TIME / 2
    return bool(lead.status and
                lead.dRel < (0 if standstill else model_length) + STOP_DISTANCE + LEAD_STOP_MARGIN and
                lead.dRel < STOP_DISTANCE + following_speed * MAX_T_FOLLOW + max(following_speed - lead_speed, 0) * PLANNER_TIME)

  def _curve(self, v_ego, model, curvature, roll, blinker):
    velocity = np.asarray(model.velocity.x)
    if len(velocity) == 0:
      return
    road_curvature = np.where(velocity >= MINIMUM_PLANNED_SPEED, np.asarray(model.orientationRate.z) / np.maximum(velocity, 1), 0)
    distance = np.concatenate(([0], np.cumsum(np.hypot(np.diff(model.position.x), np.diff(model.position.y)))))
    time_to_point = distance / max(v_ego, CRUISING_SPEED)
    lat_accel = np.maximum(LATERAL_ACCEL + np.sign(road_curvature) * roll * GRAVITY, 0)
    curve_speed = np.maximum(np.sqrt(lat_accel / np.maximum(np.abs(road_curvature), 1e-6)), CRUISING_SPEED)
    required_decel = (v_ego - curve_speed) / np.maximum(time_to_point, 1)
    index = np.argmax(required_decel) if required_decel.max() > 0 else np.argmin(curve_speed)
    time_to_curve = float(time_to_point[index])
    peak_lat_accel = v_ego ** 2 * float(np.abs(road_curvature).max())

    if self.curve_ahead or self.curve_detected:
      self.curve_ahead = peak_lat_accel > CURVE_AHEAD_EXIT
    else:
      self.curve_ahead = peak_lat_accel > CURVE_AHEAD_ENTER and time_to_curve > 1
    self.curve_ahead = self.curve_ahead and v_ego > CRUISING_SPEED and not blinker
    driving_in_curve = abs(v_ego ** 2 * curvature) >= MINIMUM_LATERAL_ACCELERATION

    self.curvature_filter.update(self.curve_ahead or driving_in_curve)
    threshold = 1 - THRESHOLD if self.curve_detected else THRESHOLD
    self.curve_detected = self.curvature_filter.x >= threshold and v_ego > CRUISING_SPEED

  def _slow_lead(self, v_ego, t_follow, lead, model):
    leads = model.leadsV3
    if self.lead_relevant and len(leads) and len(leads[0].v) == len(LEAD_T_IDXS):
      lead_v = np.asarray(leads[0].v)
      lead_speed = np.maximum(lead.vLead + lead_v - lead_v[0], 0)
      lead_distance = lead.dRel + np.cumsum((lead_speed[:-1] + lead_speed[1:]) / 2 * np.diff(LEAD_T_IDXS))
      following = STOP_DISTANCE + t_follow * lead_speed[1:]
      safe = np.minimum(following, LEAD_GAP_RATIO * lead.dRel)
      required_decel = max(2 * (v_ego * LEAD_T_IDXS[1:] + safe - lead_distance) / LEAD_T_IDXS[1:] ** 2)

      slower = required_decel >= LEAD_DECELERATION
      stopped = min(lead_speed) < LEAD_DEPARTURE_SPEED
      departing = lead.vLead >= v_ego + LEAD_DEPARTURE_SPEED
      settled = required_decel < LEAD_RELEASE_DECELERATION and lead.aLeadK >= -LEAD_DECELERATION
      held = self.slow_lead_detected and (not settled or (v_ego < CRUISING_SPEED and not departing))
      self.slow_lead_filter.update(bool(slower or stopped or held))
    else:
      self.slow_lead_filter.update(False)
    threshold = 1 - THRESHOLD if self.slow_lead_detected else THRESHOLD
    self.slow_lead_detected = self.slow_lead_filter.x >= threshold

  def _lane_detection(self, v_ego, model, car_state):
    if v_ego >= self.lane_change_speed and len(model.laneLines) == 4 and len(model.roadEdges) == 2:
      lanes = np.array([line.y for line in model.laneLines])
      edges = np.array([edge.y for edge in model.roadEdges])
      ego = lanes[[1, 2]]
      self.lane_width_filter.update(np.median(np.abs(lanes[[0, 3]] - ego), axis=1))
      self.road_edge_filter.update(np.median(np.abs(edges - ego), axis=1))
      left, right = np.where(self.road_edge_filter.x >= self.lane_width_filter.x, self.lane_width_filter.x, 0).tolist()
    else:
      left = right = 0
    if not car_state.leftBlinker:
      self.lane_detected_left = left >= MIN_LANE_WIDTH
    if not car_state.rightBlinker:
      self.lane_detected_right = right >= MIN_LANE_WIDTH

  def _stop_light(self, v_ego, model, stop_lights):
    t = np.asarray(model.velocity.t)
    v = np.asarray(model.velocity.x)
    if not stop_lights or len(t) == 0 or len(t) != len(v):
      self.stop_light_detected = False
      self.stop_light_filter.x = 0
      return
    upcoming = np.append(v[t < STOP_TIME], np.interp(STOP_TIME, t, v))
    pct = SLOWDOWN_RELEASE_PERCENTAGE if self.stop_light_detected else SLOWDOWN_PERCENTAGE
    slowing = upcoming.min() <= pct * v_ego
    stopping = np.interp(STOPPING_TIMES, t, v).max() < STOPPING_SPEED
    self.stop_light_filter.update(bool(slowing or stopping) and not self.lead_relevant)
    self.stop_light_detected = self.stop_light_filter.x >= THRESHOLD
