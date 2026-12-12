#!/usr/bin/env python3
"""
GC pilot: the reference planner (carrot-wip selfdrive/controls/lib/longitudinal_planner.py, afc25184a, 2026-12-12),
ported as is on request (2026-12-12: "all the longitudinal control as carrot"), with the phone ROM's inputs:

  - the set speed's cap from the nav app (s20/navi/planner_hook.py: cameras, bumps, sections, NOO turns / route
    curves) and the vision curve speed (carrot selfdrive/carrot/curve_speed.py, TurnSpeedControlMode 1) take the
    place of carrotMan.desiredSpeed, the nav app's C-ITS signal the place of carrotMan.trafficState
  - Autospeed (on by default) turns on carrot's model features: the traffic light stop (TrafficLightDetectMode from
    AutospeedSignal: 0 off, 1 stop, 2 stop & go with GreenStartAssist) and the vision curve speed; off, neither
  - the distance button's gap 1..4 is carrot's personality (aggressive, standard, relaxed, moreRelaxed)
  - not ported: Tesla / VW MEB parts, the fast radar planning trigger and the experimental vision signal helpers
    (signal stop prepare / start guard, opt-in and off by default in carrot)
"""
import time
from dataclasses import dataclass
import numpy as np

import cereal.messaging as messaging
from opendbc.car.interfaces import ACCEL_MIN, ACCEL_MAX
from openpilot.common.constants import CV
from openpilot.common.filter_simple import FirstOrderFilter
from openpilot.common.params import Params
from openpilot.common.realtime import DT_MDL
from openpilot.common.stopping_params import get_stopping_speed
from openpilot.selfdrive.modeld.constants import ModelConstants
from openpilot.selfdrive.controls.lib.longcontrol import LongCtrlState
from openpilot.selfdrive.controls.lib.longitudinal_mpc_lib.long_mpc import LongitudinalMpc, N
from openpilot.selfdrive.controls.lib.longitudinal_mpc_lib.long_mpc import T_IDXS as T_IDXS_MPC
from openpilot.selfdrive.controls.lib.drive_helpers import CONTROL_N, get_accel_from_plan_long as get_accel_from_plan
from openpilot.selfdrive.controls.lib.cutin_predecel import apply_cutin_predecel_accel_limit, get_cutin_predecel_accel_limit
from openpilot.selfdrive.controls.lib.longitudinal_preview import (
  apply_preview_target,
  clip_preview_offset,
  get_lead_preview_request,
  rate_limit_preview,
)
from openpilot.selfdrive.controls.lib.turn_accel import get_future_curvature, limit_accel_in_turns
from openpilot.selfdrive.controls.lib.cruise_coasting import CruiseCoastingPlan, coasting_percent, no_coasting_lead
from openpilot.selfdrive.carrot.carrot_functions import CarrotPlanner, XState, TrafficState
from openpilot.selfdrive.carrot.curve_speed import NO_LIMIT_KPH, VisionCurveSpeed, curve_speed
from openpilot.selfdrive.car.cruise import V_CRUISE_MAX, V_CRUISE_UNSET
from openpilot.common.swaglog import cloudlog
from s20.controls.cruise_gap import cruise_gap

LON_MPC_STEP = 0.2  # first step is 0.2s
A_CRUISE_MIN = -2.0 #-1.2
A_CRUISE_MAX_VALS = [1.6, 1.2, 0.8, 0.6]
A_CRUISE_MAX_BP = [0., 10.0, 25., 40.]
CONTROL_N_T_IDX = ModelConstants.T_IDXS[:CONTROL_N]
ALLOW_THROTTLE_THRESHOLD = 0.5
MIN_ALLOW_THROTTLE_SPEED = 2.5
RESET_DECEL_RAMP_TIME = 2.0
GO_SHOWN_S = 2.0  # GC pilot: "신호감지 출발" this long after the reference planner's green start


def get_max_accel(v_ego):
  return np.interp(v_ego, A_CRUISE_MAX_BP, A_CRUISE_MAX_VALS)

def get_coast_accel(pitch):
  return np.sin(pitch) * -5.65 - 0.3  # fitted from data using xx/projects/allow_throttle/compute_coast_accel.py


@dataclass
class NavInput:
  """GC pilot: the reference planner's carrotMan input (selfdrive/carrot/carrot_functions.py _update_carrot_man)"""
  desiredSpeed: float = NO_LIMIT_KPH  # km/h as shown, the nav app's cap and the vision curve speed
  trafficState: int = 0               # 0 none, 1 red, 2 green, 3 the left arrow green
  atcType: str = ""
  activeCarrot: int = 0
  xDistToTurn: float = 0.0
  xTurnInfo: int = -1


def nav_traffic_state(nav_signal: int, left: bool) -> int:
  """the nav app's signal for ego's way (signal_display.nav_signal: 1 red, 2 yellow, 3 green) as carrotMan's
  trafficState; ego's way turning left is already the left arrow's phase there"""
  if nav_signal in (1, 2):
    return 1
  if nav_signal == 3:
    return 3 if left else 2
  return 0


class LongitudinalPlanner:
  def __init__(self, CP, init_v=0.0, init_a=0.0, dt=DT_MDL):
    self.CP = CP
    self.mpc = LongitudinalMpc(dt=dt)
    self.fcw = False
    self.dt = dt
    self.allow_throttle = True

    self.a_desired = init_a
    self.v_desired_filter = FirstOrderFilter(init_v, 2.0, self.dt)
    self.prev_accel_clip = [ACCEL_MIN, ACCEL_MAX]
    self.output_a_target = 0.0
    self.output_a_target_base = 0.0
    self.output_v_target_now = 0.0
    self.output_j_target_now = 0.0
    self.output_should_stop = False
    self.lead_preview = 0.0
    self.lead_preview_action_time = 0.0
    self.lead_preview_accel = 0.0
    self.lead_track_ids = [-1, -1]
    self.lead_track_frames = [0, 0]

    self.v_desired_trajectory = np.zeros(CONTROL_N)
    self.a_desired_trajectory = np.zeros(CONTROL_N)
    self.j_desired_trajectory = np.zeros(CONTROL_N)
    self.solverExecutionTime = 0.0

    self.vCluRatio = 1.0
    self.reset_decel_timer = 0
    self.reset_decel_start_a = 0.0

    self.v_cruise_kph = 0.0

    self.params = Params()
    self.coasting = CruiseCoastingPlan()
    self.coasting_percent = 0
    self.coasting_param_time = 1.0
    self.coasting_target = 0.0

    # GC pilot: the reference planner's state (carrot plannerd: CarrotPlanner), the phone ROM's options
    self.carrot = CarrotPlanner()
    self.autospeed = True
    self.signal_on = True
    self.green_start_on = True
    self.curve_source = 0
    self.curve_factor = 1.2
    self.curve_lower_kph = 30.0
    self.param_time = 1.0
    self.vision_curve = VisionCurveSpeed()
    self.curve_kph = 0.0
    self.signal_stop_go = 0
    self.go_left = 0.0
    self.nav_signal = 0

    # GC pilot: speed cameras / speed bumps / section enforcement / NOO turns from the nav app (s20/navi/planner_hook.py)
    self.s20_navi = None
    self.signal_display = None
    try:
      import os
      if os.path.exists("/etc/npilot-rootfs-version"):
        from s20.navi.planner_hook import NaviPlannerHook
        from s20.controls.signal_display import SignalDisplay
        from s20.glb.navigation_route import NavigationRouteData
        self.s20_navi = NaviPlannerHook()
        self.signal_display = SignalDisplay(NavigationRouteData())
    except Exception:
      cloudlog.exception("planner: nav hook")

  def read_params(self):
    self.autospeed = bool(self.params.get("Autospeed", return_default=True))
    self.signal_on = bool(self.params.get("AutospeedSignal", return_default=True))
    self.green_start_on = bool(self.params.get("GreenStartAssist", return_default=True))
    try:
      self.curve_source = int(self.params.get("CurveSpeedSource", return_default=True) or 0)
      self.curve_factor = int(self.params.get("AutoCurveSpeedFactor", return_default=True) or 120) * 0.01
      self.curve_lower_kph = float(int(self.params.get("AutoCurveSpeedLowerLimit", return_default=True) or 30))
    except (TypeError, ValueError):
      pass

  def traffic_light_mode(self) -> int:
    """carrot's TrafficLightDetectMode from the phone ROM's options: Autospeed and its signal stop / go
    (AutospeedSignal) on: 2 stop & go with GreenStartAssist, 1 stop only without; else 0"""
    if not (self.autospeed and self.signal_on):
      return 0
    return 2 if self.green_start_on else 1

  def update_nav(self, sm, v_cruise_kph):
    """the nav app's cap, the vision curve speed and the C-ITS signal for the reference planner (carrotMan)"""
    cs = sm['carState']
    v_ego = cs.vEgo
    cap_kph = NO_LIMIT_KPH
    if self.s20_navi is not None:
      set_ms = max(v_cruise_kph, 1.0) * CV.KPH_TO_MS
      capped, _ = self.s20_navi.apply(set_ms, v_ego, self.CP.openpilotLongitudinalControl, A_CRUISE_MIN, cs.brakePressed)
      if capped < set_ms - 1e-3:
        cap_kph = capped * CV.MS_TO_KPH

    # carrot carrot_man.py vturn_speed (TurnSpeedControlMode 1): the vision curve speed, at least the lower limit
    # (carrot_serv.py speed_n_sources "vturn"); CurveSpeedSource 1 (the nav route's curves) leaves it to the route
    # while the route gives them
    self.curve_kph = 0.0
    map_curve = self.curve_source == 1 and self.s20_navi is not None and self.s20_navi.noo.map_ok
    if self.autospeed and not map_curve:
      ok = sm.alive['modelV2'] and sm.valid['modelV2'] and sm.alive['carState'] and sm.valid['carState']
      ratio = cs.exState.vCluRatio
      result = curve_speed(sm['modelV2'], v_ego, self.curve_factor, self.curve_lower_kph,
                           speed_ratio=ratio, a_ego=cs.aEgo) if ok else None
      vturn = abs(self.vision_curve.update(result, time.monotonic(), model_time=sm.logMonoTime['modelV2']))
      if vturn < NO_LIMIT_KPH:
        vturn = max(vturn, self.curve_lower_kph)
        if vturn < min(cap_kph, v_cruise_kph):
          self.curve_kph = float(vturn)
        cap_kph = min(cap_kph, vturn)
    else:
      self.vision_curve = VisionCurveSpeed()

    self.nav_signal = 0
    suspended = False
    left = bool(cs.leftBlinker)
    if self.signal_display is not None:
      try:
        self.signal_display.update_nav(cs)
        self.nav_signal = self.signal_display.nav_signal
        left = self.signal_display.left_turn or left
        suspended = self.signal_display.motorway
      except Exception:
        cloudlog.exception("planner: nav signal")

    if self.s20_navi is None and cap_kph >= NO_LIMIT_KPH:
      self.carrot.nav = None
    else:
      self.carrot.nav = NavInput(desiredSpeed=cap_kph, trafficState=nav_traffic_state(self.nav_signal, left),
                                 atcType="turn left" if left else "")
    self.carrot.signal_suspended = suspended
    self.carrot.not_driving = str(cs.gearShifter) in ("park", "reverse", "neutral")
    self.carrot.traffic_light_mode = self.traffic_light_mode()

  def update_lead_tracks(self, radar_state):
    for index, lead in enumerate((radar_state.leadOne, radar_state.leadTwo)):
      track_id = int(lead.radarTrackId) if lead.status and lead.radar and lead.radarTrackId >= 0 else -1
      if track_id >= 0 and track_id == self.lead_track_ids[index]:
        self.lead_track_frames[index] += 1
      elif track_id >= 0:
        self.lead_track_ids[index] = track_id
        self.lead_track_frames[index] = 1
      else:
        self.lead_track_ids[index] = -1
        self.lead_track_frames[index] = 0
    return tuple(self.lead_track_frames)

  @staticmethod
  def parse_model(model_msg):
    if (len(model_msg.position.x) == ModelConstants.IDX_N and
      len(model_msg.velocity.x) == ModelConstants.IDX_N and
      len(model_msg.acceleration.x) == ModelConstants.IDX_N):
      x = np.interp(T_IDXS_MPC, ModelConstants.T_IDXS, model_msg.position.x)
      v = np.interp(T_IDXS_MPC, ModelConstants.T_IDXS, model_msg.velocity.x)
      a = np.interp(T_IDXS_MPC, ModelConstants.T_IDXS, model_msg.acceleration.x)
      j = np.zeros(len(T_IDXS_MPC))
    else:
      x = np.zeros(len(T_IDXS_MPC))
      v = np.zeros(len(T_IDXS_MPC))
      a = np.zeros(len(T_IDXS_MPC))
      j = np.zeros(len(T_IDXS_MPC))
    if len(model_msg.meta.disengagePredictions.gasPressProbs) > 1:
      throttle_prob = model_msg.meta.disengagePredictions.gasPressProbs[1]
    else:
      throttle_prob = 1.0
    return x, v, a, j, throttle_prob

  def update(self, sm):
    carrot = self.carrot
    self.param_time += self.dt
    if self.param_time >= 1.0:
      self.param_time = 0.0
      self.read_params()
    self.coasting_param_time += self.dt
    if self.coasting_param_time >= 1.0:
      self.coasting_param_time = 0.0
      self.coasting_percent = coasting_percent(int(self.params.get('CruiseCoastingPercent', return_default=True) or 0))
    self.mpc.mode = 'blended' if sm['selfdriveState'].experimentalMode else 'acc'

    if len(sm['carControl'].orientationNED) == 3:
      accel_coast = get_coast_accel(sm['carControl'].orientationNED[1])
    else:
      accel_coast = ACCEL_MAX

    v_ego = sm['carState'].vEgo
    v_cruise_kph = min(sm['carState'].vCruise, V_CRUISE_MAX)

    self.update_nav(sm, v_cruise_kph)
    self.v_cruise_kph = carrot.update(sm, v_cruise_kph, self.mpc.mode)
    self.mpc.mode = carrot.mode
    v_cruise = self.v_cruise_kph * CV.KPH_TO_MS

    vCluRatio = sm['carState'].exState.vCluRatio
    if vCluRatio > 0.5:
      self.vCluRatio = vCluRatio
      v_cruise *= vCluRatio

    v_cruise_initialized = sm['carState'].vCruise != V_CRUISE_UNSET

    long_control_off = sm['controlsState'].longControlState == LongCtrlState.off
    force_slow_decel = sm['controlsState'].forceDecel

    # Reset current state when not engaged, or user is controlling the speed
    reset_state = long_control_off if self.CP.openpilotLongitudinalControl else not sm['selfdriveState'].enabled
    # PCM cruise speed may be updated a few cycles later, check if initialized
    reset_state = reset_state or not v_cruise_initialized or carrot.soft_hold_active

    # No change cost when user is controlling the speed, or when standstill
    prev_accel_constraint = not (reset_state or sm['carState'].standstill)

    if self.mpc.mode == 'acc':
      #accel_limits = [A_CRUISE_MIN, get_max_accel(v_ego)]
      accel_limits = [A_CRUISE_MIN, carrot.get_carrot_accel(v_ego)]
      curvature_future = get_future_curvature(sm['modelV2'], sm['controlsState'].desiredCurvature)
      a_lat_max = 3.0
      accel_limits_turns = limit_accel_in_turns(
        v_ego, curvature_future, accel_limits, a_lat_max,
        model_msg=sm['modelV2'], v_cruise=v_cruise,
        current_curvature=sm['controlsState'].curvature,
      )
    else:
      accel_limits = [ACCEL_MIN, ACCEL_MAX]
      accel_limits_turns = [ACCEL_MIN, ACCEL_MAX]

    coasting_turn_blocked = accel_limits_turns[1] < accel_limits[1] - 0.05

    if reset_state:
      self.v_desired_filter.x = v_ego
      # Clip aEgo to cruise limits to prevent large accelerations when becoming active
      self.a_desired = np.clip(sm['carState'].aEgo, accel_limits[0], accel_limits[1])

      self.mpc.prev_a = np.full(N+1, self.a_desired) ## carrot

      self.reset_decel_timer = int(RESET_DECEL_RAMP_TIME / self.dt)
      self.reset_decel_start_a = self.a_desired

    elif self.reset_decel_timer > 0:
      ramp_steps = max(1, int(RESET_DECEL_RAMP_TIME / self.dt))
      t = float(np.clip(self.reset_decel_timer / ramp_steps, 0.0, 1.0))
      self.reset_decel_timer -= 1

      # 2초 동안 감속 하한을 현재 가속도 근처에서 원래 limit으로 천천히 복귀
      soft_min_accel = min(0.0, self.reset_decel_start_a - 0.05)
      ramped_min_accel = soft_min_accel * t + accel_limits_turns[0] * (1.0 - t)

      accel_limits_turns[0] = max(
        accel_limits_turns[0],
        min(0.0, ramped_min_accel)
      )

    # Prevent divergence, smooth in current v_ego
    self.v_desired_filter.x = max(0.0, self.v_desired_filter.update(v_ego))
    x, v, a, j, throttle_prob = self.parse_model(sm['modelV2'])
    # Don't clip at low speeds since throttle_prob doesn't account for creep
    self.allow_throttle = True #throttle_prob > ALLOW_THROTTLE_THRESHOLD or v_ego <= MIN_ALLOW_THROTTLE_SPEED

    if not self.allow_throttle:
      clipped_accel_coast = max(accel_coast, accel_limits_turns[0])
      clipped_accel_coast_interp = np.interp(v_ego, [MIN_ALLOW_THROTTLE_SPEED, MIN_ALLOW_THROTTLE_SPEED*2], [accel_limits_turns[1], clipped_accel_coast])
      accel_limits_turns[1] = min(accel_limits_turns[1], clipped_accel_coast_interp)

    if force_slow_decel:
      v_cruise = 0.0
    cutin_predecel_limit = (
      get_cutin_predecel_accel_limit(sm['radarState'])
      if not reset_state and not sm['carState'].gasPressed
      else None
    )
    # clip limits, cannot init MPC outside of bounds
    accel_limits_turns[0] = min(accel_limits_turns[0], self.a_desired + 0.05)
    accel_limits_turns[1] = apply_cutin_predecel_accel_limit(
      accel_limits_turns[1],
      self.a_desired,
      cutin_predecel_limit,
    )

    lead_track_frames = self.update_lead_tracks(sm['radarState'])
    # Response strength is a driver preference at every following-distance level.
    lead_accel_response_enabled = (
      carrot.leadAccelResponse > 0
      and not carrot.lane_change_active
      and not reset_state
      and not sm['carState'].gasPressed
      and not force_slow_decel
      and accel_limits_turns[1] > 0.0
      and not self.output_should_stop
    )
    self.mpc.set_accel_limits(accel_limits_turns[0], accel_limits_turns[1])
    self.mpc.set_cur_state(self.v_desired_filter.x, self.a_desired)
    self.mpc.update(
      carrot, reset_state, sm['radarState'], v_cruise, x, v, a, j,
      personality=sm['selfdriveState'].personality,
      prev_accel_constraint=prev_accel_constraint,
      jerk_factor=carrot.jerk_factor,
      a_change_cost_starting=carrot.aChangeCostStarting,
      lead_accel_response_enabled=lead_accel_response_enabled,
      lead_gap_enabled=(
        not reset_state and not sm['carState'].gasPressed
        and not force_slow_decel and not carrot.lane_change_active
      ),
      cutout_relief_enabled=(
        not reset_state and not sm['carState'].gasPressed
        and not force_slow_decel and not self.output_should_stop
      ),
      lead_track_frames=lead_track_frames,
      measured_a_ego=sm['carState'].aEgo,
    )

    self.v_desired_trajectory = np.interp(CONTROL_N_T_IDX, T_IDXS_MPC, self.mpc.v_solution)
    self.a_desired_trajectory = np.interp(CONTROL_N_T_IDX, T_IDXS_MPC, self.mpc.a_solution)
    self.j_desired_trajectory = np.interp(CONTROL_N_T_IDX, T_IDXS_MPC[:-1], self.mpc.j_solution)

    # TODO counter is only needed because radar is glitchy, remove once radar is gone
    self.fcw = self.mpc.crash_cnt > 2 and not sm['carState'].standstill and not reset_state
    if self.fcw:
      cloudlog.info("FCW triggered")

    # Interpolate 0.05 seconds and save as starting point for next iteration
    a_prev = self.a_desired
    self.a_desired = float(np.interp(self.dt, CONTROL_N_T_IDX, self.a_desired_trajectory))
    self.v_desired_filter.x = self.v_desired_filter.x + self.dt * (self.a_desired + a_prev) / 2.0

    longitudinalActuatorDelay = int(self.params.get("LongActuatorDelay", return_default=True) or 20) * 0.01
    vEgoStopping = get_stopping_speed(self.params)
    action_t =  longitudinalActuatorDelay + DT_MDL

    output_a_target_base, output_should_stop_mpc, output_v_target_mpc, _ = get_accel_from_plan(
      self.v_desired_trajectory,
      self.a_desired_trajectory,
      CONTROL_N_T_IDX,
      action_t=action_t,
      vEgoStopping=vEgoStopping,
    )

    lead_index = 1 if self.mpc.source == 'lead1' else 0
    leads = (sm['radarState'].leadOne, sm['radarState'].leadTwo)
    lead = leads[lead_index]
    preview_enabled = (
      self.mpc.mode == 'acc'
      and not reset_state
      and not sm['carState'].gasPressed
      and not sm['carState'].brakePressed
    )
    preview_request = get_lead_preview_request(
      carrot.myDrivingMode,
      lead_status=(
        preview_enabled
        and lead.status
        and lead.radar
        and lead.radarTrackId >= 0
      ),
      a_lead=lead.aLeadK,
      a_ego=sm['carState'].aEgo,
    )
    if preview_enabled:
      # Losing radar support stops requesting preview; it must not erase an
      # existing braking correction in one frame. Release on the current MPC
      # trajectory, without retaining the old lead or delaying new braking.
      requested_preview = rate_limit_preview(
        preview_request.offset_s,
        self.lead_preview,
      )
      self.lead_preview = clip_preview_offset(action_t, requested_preview)
      self.lead_preview_accel = preview_request.lead_accel_signal
      self.lead_preview_action_time = action_t + self.lead_preview
    else:
      self.lead_preview = 0.0
      self.lead_preview_accel = 0.0
      self.lead_preview_action_time = action_t

    output_a_target_preview, _, _, _ = get_accel_from_plan(
      self.v_desired_trajectory,
      self.a_desired_trajectory,
      CONTROL_N_T_IDX,
      action_t=self.lead_preview_action_time,
      vEgoStopping=vEgoStopping,
    )
    output_a_target_mpc = apply_preview_target(
      output_a_target_base,
      output_a_target_preview,
      carrot.myDrivingMode,
    ) if preview_enabled else output_a_target_base
    output_a_target_e2e = sm['modelV2'].action.desiredAcceleration
    output_should_stop_e2e = sm['modelV2'].action.shouldStop
    # GC pilot: the phone ROM's model action has no desiredVelocity (blended mode only)
    output_v_target_now_e2e = getattr(sm['modelV2'].action, 'desiredVelocity', output_v_target_mpc)

    if self.mpc.mode == 'acc':
      output_a_target = output_a_target_mpc
      output_v_target_now = output_v_target_mpc
      self.output_should_stop = output_should_stop_mpc
    else:
      output_a_target = min(output_a_target_mpc, output_a_target_e2e)
      output_v_target_now = min(output_v_target_mpc, output_v_target_now_e2e)
      self.output_should_stop = output_should_stop_e2e or output_should_stop_mpc

    self.output_a_target_base = output_a_target_base
    self.output_a_target = output_a_target
    self.output_v_target_now = output_v_target_now
    self.output_j_target_now = self.j_desired_trajectory[0]

    self.update_coasting(sm, carrot, v_cruise_kph, v_cruise, reset_state,
                         force_slow_decel, coasting_turn_blocked, cutin_predecel_limit)
    self.update_signal_alert(sm)

  def update_signal_alert(self, sm):
    """GC pilot: the reference planner's signal notices as the phone ROM's alerts (longitudinalPlan.signalStopGo:
    "신호감지 정지" / "신호감지 출발", selfdrived s20SignalStop / s20SignalGo)"""
    carrot = self.carrot
    if 'trafficSignGreen' in carrot.notices:
      self.go_left = GO_SHOWN_S
    else:
      self.go_left = max(0.0, self.go_left - self.dt)
    self.signal_stop_go = 0
    if not sm['carControl'].longActive or carrot.trafficLightDetectMode == 0:
      self.go_left = 0.0
      return
    if self.go_left > 0.0:
      self.signal_stop_go = 2
    elif (carrot.xState in (XState.e2eStop, XState.e2eStopped) and carrot.trafficState == TrafficState.red
          and not sm['radarState'].leadOne.status):
      self.signal_stop_go = 1

  def update_coasting(self, sm, carrot, v_cruise_kph, v_cruise, reset_state,
                      force_slow_decel, coasting_turn_blocked, cutin_predecel_limit):
    self.coasting_target = 0.0
    # Reject cheap controller/driver states before walking subscriber health or
    # reading navigation. Every veto still clears the coasting stability history.
    if not self.coasting_percent > 0 or not self.CP.openpilotLongitudinalControl or reset_state or self.reset_decel_timer != 0:
      self.coasting.reset()
      return
    if self.mpc.mode != 'acc' or self.mpc.source != 'cruise' or self.mpc.solution_status != 0:
      self.coasting.reset()
      return
    if force_slow_decel or self.output_should_stop or self.fcw:
      self.coasting.reset()
      return
    cs = sm['carState']
    if cs.gasPressed or cs.brakePressed or cs.standstill or carrot.soft_hold_active:
      self.coasting.reset()
      return
    if cutin_predecel_limit is not None or coasting_turn_blocked or carrot.atc_active or carrot.lane_change_active:
      self.coasting.reset()
      return
    if (carrot.xState.name not in ('cruise', 'e2eCruise') or carrot.eco_target_speed != 0
        or not abs(self.v_cruise_kph - v_cruise_kph) < 0.001 or not abs(carrot.v_cruise - v_cruise) < 0.001):
      self.coasting.reset()
      return
    if not no_coasting_lead(sm['radarState']) or not sm.all_checks(
        service_list=('carState', 'controlsState', 'selfdriveState', 'radarState', 'modelV2')):
      self.coasting.reset()
      return
    carrot_man = carrot.nav
    ratio = cs.exState.vCluRatio if cs.exState.vCluRatio > 0.5 else 1.0
    external_limit = carrot_man.desiredSpeed * CV.KPH_TO_MS * ratio if carrot_man is not None else 250 * CV.KPH_TO_MS
    self.coasting_target = self.coasting.update(
      enabled=True, percent=self.coasting_percent, set_speed=v_cruise_kph,
      target=v_cruise, external_limit=external_limit, dt=self.dt,
    )

  def publish(self, sm, pm):
    carrot = self.carrot
    plan_send = messaging.new_message('longitudinalPlan')

    plan_send.valid = sm.all_checks(service_list=['carState', 'controlsState', 'selfdriveState'])

    longitudinalPlan = plan_send.longitudinalPlan
    longitudinalPlan.modelMonoTime = sm.logMonoTime['modelV2']
    longitudinalPlan.processingDelay = (plan_send.logMonoTime - sm.logMonoTime['modelV2']) / 1e9
    longitudinalPlan.solverExecutionTime = self.mpc.solve_time

    longitudinalPlan.speeds = self.v_desired_trajectory.tolist()
    longitudinalPlan.accels = self.a_desired_trajectory.tolist()
    longitudinalPlan.jerks = self.j_desired_trajectory.tolist()

    longitudinalPlan.hasLead = sm['radarState'].leadOne.status
    longitudinalPlan.longitudinalPlanSource = self.mpc.source
    longitudinalPlan.fcw = self.fcw

    longitudinalPlan.aTarget = float(self.output_a_target)
    longitudinalPlan.aTargetBase = float(self.output_a_target_base)
    longitudinalPlan.vTargetNow = float(self.output_v_target_now)
    longitudinalPlan.jTargetNow = float(self.output_j_target_now)
    longitudinalPlan.shouldStop = bool(self.output_should_stop)
    longitudinalPlan.allowBrake = True
    longitudinalPlan.allowThrottle = bool(self.allow_throttle)

    longitudinalPlan.xState = carrot.xState.value
    longitudinalPlan.cruiseTarget = float(self.v_cruise_kph)
    longitudinalPlan.cruiseCoastingTarget = float(self.coasting_target)
    longitudinalPlan.cruiseCoastingPercent = int(self.coasting_percent)
    longitudinalPlan.tFollow = float(self.mpc.t_follow)
    longitudinalPlan.desiredDistance = float(self.mpc.desired_distance)
    longitudinalPlan.myDrivingMode = carrot.myDrivingMode.value

    # GC pilot: the phone ROM's screen / HUD fields
    step = cruise_gap(sm['carState'].cruiseState.leadDistanceBars)
    longitudinalPlan.autoGap = step
    longitudinalPlan.personalityStep = step
    longitudinalPlan.gapAuto = False
    longitudinalPlan.curveSpeedKph = self.curve_kph
    # the screen's traffic light: the reference planner's (it stops by it), the nav app's signal; none unless the
    # traffic light stop is on
    shown = carrot.trafficLightDetectMode != 0
    longitudinalPlan.trafficState = carrot.trafficState.value if shown else 0
    longitudinalPlan.navSignal = self.nav_signal if shown else 0
    longitudinalPlan.signalStopGo = self.signal_stop_go

    pm.send('longitudinalPlan', plan_send)
