#!/usr/bin/env python3
"""
GC pilot: the reference planner (562c031a6, 2026-12-18, longitudinal_planner.py), on request as is for
Autospeed on ('blended', the reference's experimental mode) and off ('acc'), with these adaptations for the phone ROM:
  - the reference planner's set speed inputs from the nav app (update_nav): its cap (cameras, bumps, sections, NOO
    turns / route curves), the vision curve speed (curve_speed.py) and its C-ITS signal, as the nav service's
  - the action time from nTune (longActuatorDelay, on request; the reference's LongActuatorDelay)
  - the top accel by speed (nTune CruiseMax) with Autospeed on too (on request)
  - no soft hold, the car's vCluRatio in carState.exState, no VW MEB
  - left out, off by default or not for this car in the reference: cruise coasting (CruiseCoastingPercent 0), the vision
    signal helpers (stop prepare, start guard, model course: SignalAssistMode 0, ModelVSignalDecel 0), the Tesla stop
  - the phone ROM's screen / HUD fields in publish (the signal alerts, the gap, the curve speed, the nav signal)
"""
import time
import numpy as np

from dataclasses import dataclass

import cereal.messaging as messaging
from opendbc.car.interfaces import ACCEL_MIN, ACCEL_MAX
from openpilot.common.constants import CV
from openpilot.common.filter_simple import FirstOrderFilter
from openpilot.common.realtime import DT_MDL
from openpilot.selfdrive.modeld.constants import ModelConstants
from openpilot.selfdrive.controls.lib.longcontrol import LongCtrlState
from openpilot.selfdrive.controls.lib.longitudinal_mpc_lib.long_mpc import LongitudinalMpc, N
from openpilot.selfdrive.controls.lib.longitudinal_mpc_lib.long_mpc import T_IDXS as T_IDXS_MPC
from openpilot.selfdrive.controls.lib.drive_helpers import CONTROL_N, get_accel_from_plan
from openpilot.selfdrive.controls.lib.cutin_predecel import (
  apply_cutin_predecel_accel_limit,
  get_cutin_predecel_accel_limit,
)
from openpilot.selfdrive.controls.lib.longitudinal_preview import (
  apply_preview_target,
  clip_preview_offset,
  get_lead_preview_request,
  rate_limit_preview,
)
from openpilot.selfdrive.controls.lib.turn_accel import get_future_curvature, limit_accel_in_turns
from openpilot.selfdrive.car.cruise import V_CRUISE_MAX, V_CRUISE_UNSET
from openpilot.common.swaglog import cloudlog
from openpilot.common.stopping_params import get_stopping_speed
from openpilot.common.ref_params import RefParams
from openpilot.selfdrive.gc.gc_functions import XState, TrafficState
from openpilot.selfdrive.gc.curve_speed import NO_LIMIT_KPH, VisionCurveSpeed, curve_speed
from openpilot.selfdrive.controls.ntune import ntune_long_delay


LON_MPC_STEP = 0.2  # first step is 0.2s
A_CRUISE_MIN = -2.0 #-1.2
A_CRUISE_MAX_VALS = [1.6, 1.2, 0.8, 0.6]
A_CRUISE_MAX_BP = [0., 10.0, 25., 40.]
CONTROL_N_T_IDX = ModelConstants.T_IDXS[:CONTROL_N]
ALLOW_THROTTLE_THRESHOLD = 0.5
MIN_ALLOW_THROTTLE_SPEED = 2.5
RESET_DECEL_RAMP_TIME = 2.0


GO_SHOWN_S = 2.0  # GC pilot: "신호감지 출발" this long after the green start


@dataclass
class NavInput:
  """GC pilot: the nav service's input to the reference planner, from the nav app"""
  desiredSpeed: float = NO_LIMIT_KPH  # km/h as shown, the nav app's cap and the vision curve speed
  trafficState: int = 0               # 0 none, 1 red, 2 green, 3 the left arrow green
  atcType: str = ""
  activeGc: int = 0
  xDistToTurn: float = 0.0
  xTurnInfo: int = -1


def nav_traffic_state(nav_signal: int, left: bool) -> int:
  """the nav app's signal for ego's way (signal_display.nav_signal: 1 red, 2 yellow, 3 green) as the nav
  service's trafficState; ego's way turning left is already the left arrow's phase there"""
  if nav_signal in (1, 2):
    return 1
  if nav_signal == 3:
    return 3 if left else 2
  return 0


def get_max_accel(v_ego):
  return np.interp(v_ego, A_CRUISE_MAX_BP, A_CRUISE_MAX_VALS)

def get_coast_accel(pitch):
  return np.sin(pitch) * -5.65 - 0.3  # fitted from data using xx/projects/allow_throttle/compute_coast_accel.py


class LongitudinalPlanner:
  def __init__(self, CP, init_v=0.0, init_a=0.0, dt=DT_MDL):
    self.CP = CP
    self.mpc = LongitudinalMpc(dt=dt)
    self.fcw = False
    self.is_vw_meb = False  # GC pilot: Hyundai only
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
    self.nav_cap_kph = NO_LIMIT_KPH  # the nav app's and the auto turn control's cap (update_nav)
    self.atc_slowdown = False  # the auto turn control's is the lowest, below the set speed too
    self.nav_a_min = 0.0  # m/s^2, how hard the nav app's cap may brake (camera, bump, section, route curve); 0: it is not below the set speed
    self.gap = 4  # the distance button's gap 1..4, for the screen (plannerd)

    self.params = RefParams()
    self.coasting_percent = 0  # GC pilot: no cruise coasting (the reference's CruiseCoastingPercent 0)
    self.coasting_target = 0.0

    # GC pilot: the nav app's input (s20/navi/planner_hook.py) and the screen's signal alerts
    self.curve_factor = 1.0
    self.curve_lower_kph = 30.0
    self.param_time = 1.0
    # the reference gcMan.vTurnSpeed (gc_curve_speed): the vision turn speed, signed, always on
    self.lane_vturn = VisionCurveSpeed()
    self.v_turn_speed = NO_LIMIT_KPH
    self.curve_kph = 0.0  # shown only, from plannerd (curve_display.py); no vision curve speed lowers the set speed
    self.signal_stop_go = 0
    self.go_left = 0.0
    self.nav_signal = 0
    self.nav_signal_distance = -1.0
    self.signal_held = self.signal_red = False
    self.signal_light = None  # plannerd's SignalLight, for the message
    self.parallax = None  # plannerd's ParallaxPilot, for the message
    self.s20_navi = None
    self.signal_display = None
    self.atc = None  # the reference's auto turn control from the nav app's guide (s20/navi/atc.py)
    try:
      import os
      if os.path.exists("/etc/npilot-rootfs-version"):
        from s20.navi.planner_hook import NaviPlannerHook
        from s20.controls.signal_display import SignalDisplay
        from s20.glb.navigation_route import NavigationRouteData
        from s20.navi.atc import AutoTurn
        self.s20_navi = NaviPlannerHook()
        route = NavigationRouteData()
        self.signal_display = SignalDisplay(route)
        self.atc = AutoTurn(route)
    except Exception:
      cloudlog.exception("planner: nav hook")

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

  def update(self, sm, gc):
    self.param_time += self.dt
    if self.param_time >= 1.0:
      self.param_time = 0.0
      self.read_params()
    self.mpc.mode = 'blended' if sm['selfdriveState'].experimentalMode else 'acc'

    if len(sm['carControl'].orientationNED) == 3:
      accel_coast = get_coast_accel(sm['carControl'].orientationNED[1])
    else:
      accel_coast = ACCEL_MAX

    v_ego = sm['carState'].vEgo
    v_cruise_kph = min(sm['carState'].vCruise, V_CRUISE_MAX)

    self.update_nav(sm, gc, v_cruise_kph)  # GC pilot: the nav app's input
    self.v_cruise_kph = gc.update(sm, v_cruise_kph, self.mpc.mode)
    self.mpc.mode = gc.mode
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
    reset_state = reset_state or not v_cruise_initialized or gc.soft_hold_active

    # No change cost when user is controlling the speed, or when standstill
    prev_accel_constraint = not (reset_state or sm['carState'].standstill)

    if self.mpc.mode == 'acc':
      #accel_limits = [A_CRUISE_MIN, get_max_accel(v_ego)]
      accel_limits = [A_CRUISE_MIN, gc.get_gc_accel(v_ego)]
      curvature_future = get_future_curvature(sm['modelV2'], sm['controlsState'].desiredCurvature)
      a_lat_max = 3.0
      accel_limits_turns = limit_accel_in_turns(
        v_ego, curvature_future, accel_limits, a_lat_max,
        model_msg=sm['modelV2'], v_cruise=v_cruise,
        current_curvature=sm['controlsState'].curvature,
      )
    else:
      # GC pilot (on request): the top accel by speed (nTune CruiseMax) with Autospeed too; the reference allows the
      # car's ACCEL_MAX here, too strong
      accel_limits = [ACCEL_MIN, gc.get_gc_accel(v_ego)]
      accel_limits_turns = [ACCEL_MIN, accel_limits[1]]


    if reset_state:
      self.v_desired_filter.x = v_ego
      # Clip aEgo to cruise limits to prevent large accelerations when becoming active
      self.a_desired = np.clip(sm['carState'].aEgo, accel_limits[0], accel_limits[1])

      self.mpc.prev_a = np.full(N+1, self.a_desired) ## gc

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
      gc.leadAccelResponse > 0
      and not gc.lane_change_active
      and not reset_state
      and not sm['carState'].gasPressed
      and not force_slow_decel
      and accel_limits_turns[1] > 0.0
      and not self.output_should_stop
    )
    self.mpc.set_accel_limits(accel_limits_turns[0], accel_limits_turns[1])
    self.mpc.set_cur_state(self.v_desired_filter.x, self.a_desired)
    self.mpc.update(
      gc, reset_state, sm['radarState'], v_cruise, x, v, a, j,
      personality=sm['selfdriveState'].personality,
      prev_accel_constraint=prev_accel_constraint,
      jerk_factor=gc.jerk_factor,
      a_change_cost_starting=gc.aChangeCostStarting,
      lead_accel_response_enabled=lead_accel_response_enabled,
      lead_gap_enabled=(
        not reset_state and not sm['carState'].gasPressed
        and not force_slow_decel and not gc.lane_change_active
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
    # VW MEB: 운전자가 가속페달을 밟는 중(오버라이드)이면 출발 FCW 오탐을 억제. 정지 후 급출발 시
    # 레이더 dRel 지연(stale)·vLead 음수 아티팩트로 한 프레임 충돌예측이 떴음. gasPressed 동안엔
    # 운전자가 직접 가속 제어 중이라 경고 의미가 약하고, FCW는 경고표시일 뿐 제동에는 영향 없음.
    # 또 MEB는 crash_cnt 문턱을 높여(>15 ≈ 0.8s 지속) 잠깐 스치는 marginal 예측의 nuisance "삐"를
    # 줄인다. 실제 제동(MPC)은 fcw와 무관하게 동작하므로 안전성 저하 없음. 타 차종은 기존 >2 유지.
    # MEB 추가 억제: 차가 '가속 중'(aEgo>1.0)이면 충돌 임박 상태가 아니므로(임박하면 감속부터 함)
    # 출발/따라잡기 중 nuisance "삐"를 끈다. gasPressed가 순간 누락돼도 이걸로 커버. 진짜 위험은
    # 차가 감속(aEgo<0)으로 들어가면서 그때 FCW가 뜨고, 제동은 fcw와 무관하게 이미 작동한다.
    fcw_crash_thresh = 15 if self.is_vw_meb else 2
    meb_suppress = self.is_vw_meb and (sm['carState'].gasPressed or sm['carState'].aEgo > 1.0)
    self.fcw = (self.mpc.crash_cnt > fcw_crash_thresh and not sm['carState'].standstill and not reset_state
                and not meb_suppress)
    if self.fcw:
      cloudlog.info("FCW triggered")

    # Interpolate 0.05 seconds and save as starting point for next iteration
    a_prev = self.a_desired
    self.a_desired = float(np.interp(self.dt, CONTROL_N_T_IDX, self.a_desired_trajectory))
    self.v_desired_filter.x = self.v_desired_filter.x + self.dt * (self.a_desired + a_prev) / 2.0

    longitudinalActuatorDelay = ntune_long_delay()  # GC pilot: nTune's (on request), the reference's LongActuatorDelay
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
      gc.myDrivingMode,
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
      gc.myDrivingMode,
    ) if preview_enabled else output_a_target_base
    output_a_target_e2e = sm['modelV2'].action.desiredAcceleration
    output_should_stop_e2e = sm['modelV2'].action.shouldStop
    output_v_target_now_e2e = sm['modelV2'].action.desiredVelocity

    if self.mpc.mode == 'acc':
      output_a_target = output_a_target_mpc
      output_v_target_now = output_v_target_mpc
      self.output_should_stop = output_should_stop_mpc
    else:
      output_a_target = min(output_a_target_mpc, output_a_target_e2e)
      output_v_target_now = min(output_v_target_mpc, output_v_target_now_e2e)
      self.output_should_stop = output_should_stop_e2e or output_should_stop_mpc

    #for idx in range(2):
    #  accel_clip[idx] = np.clip(accel_clip[idx], self.prev_accel_clip[idx] - 0.05, self.prev_accel_clip[idx] + 0.05)
    #self.output_a_target = np.clip(output_a_target, accel_clip[0], accel_clip[1])
    #self.prev_accel_clip = accel_clip
    self.output_a_target_base = output_a_target_base
    # GC pilot (on request): the plan's output, with Autospeed the driving model's accel too, at most the top accel
    # by speed (nTune CruiseMax)
    self.output_a_target = min(output_a_target, gc.get_gc_accel(v_ego))
    self.output_v_target_now = output_v_target_now
    self.output_j_target_now = self.j_desired_trajectory[0]

    self.update_signal_alert(sm, gc)  # GC pilot: the screen's signal alerts

  def read_params(self):
    self.curve_factor = (self.params.get_int("AutoCurveSpeedFactor") or 100) * 0.01
    self.curve_lower_kph = float(self.params.get_int("AutoCurveSpeedLowerLimit") or 30)

  def update_nav(self, sm, gc, v_cruise_kph):
    """the nav app's cap, the vision curve speed and the C-ITS signal for the reference planner"""
    cs = sm['carState']
    v_ego = cs.vEgo
    cap_kph = NO_LIMIT_KPH
    self.nav_a_min = 0.0
    if self.s20_navi is not None:
      set_ms = max(v_cruise_kph, 1.0) * CV.KPH_TO_MS
      # the nav app's cap (cameras, bumps, section enforcement, route curve), the set speed it holds down
      capped, a_min = self.s20_navi.apply(set_ms, v_ego, self.CP.openpilotLongitudinalControl, 0.0, cs.brakePressed)
      if capped < set_ms - 1e-3:
        cap_kph = capped * CV.MS_TO_KPH
        self.nav_a_min = a_min

    # the curve slowdown as the phone ROM: the model slows for curves itself (with its curve offset in the phone ROM's
    # planner); the map choices are in the nav app's cap above. No vision curve speed lowers the set speed (GC pilot)
    self.nav_cap_kph = cap_kph  # the nav app's cap, for the phone ROM planner (plannerd)
    self.atc_slowdown = False
    turn_ok = sm.alive['modelV2'] and sm.valid['modelV2'] and sm.alive['carState'] and sm.valid['carState']
    turn = curve_speed(sm['modelV2'], v_ego, self.curve_factor, self.curve_lower_kph, speed_ratio=cs.exState.vCluRatio,
                       a_ego=cs.aEgo) if turn_ok else None
    self.v_turn_speed = float(self.lane_vturn.update(turn, time.monotonic(),
                                                     model_time=sm.logMonoTime['modelV2'] if turn_ok else None))

    self.nav_signal, self.nav_signal_distance = 0, -1.0
    suspended = False
    left = bool(cs.leftBlinker)
    if self.signal_display is not None:
      try:
        self.signal_display.update_nav(cs)
        self.nav_signal, self.nav_signal_distance = self.signal_display.nav_signal, self.signal_display.nav_distance
        left = self.signal_display.left_turn or left
        suspended = self.signal_display.motorway
      except Exception:
        cloudlog.exception("planner: nav signal")

    # the reference's auto turn control (ATC on, mode speed only or steering and speed, slows for the turn: speed_n_sources "atc", "atc2")
    atc_type, x_dist, x_info, active = "", 0.0, -1, 0
    if self.atc is not None:
      try:
        atc_kph = self.atc.update(cs, highway=suspended, model=sm['modelV2'] if turn_ok else None)
        cap_kph = min(cap_kph, atc_kph)
        self.atc_slowdown = atc_kph < min(self.nav_cap_kph, v_cruise_kph)
        self.nav_cap_kph = min(self.nav_cap_kph, atc_kph)  # and the auto turn control's slowdown
        atc_type, x_dist, x_info, active = self.atc.atcType, self.atc.xDistToTurn, self.atc.xTurnInfo, 2 if self.atc.active else 0
      except Exception:
        cloudlog.exception("planner: auto turn control")
    if left and atc_type not in ("turn left", "atc left"):
      atc_type = "turn left"  # GC pilot: ego's way turns left at the signal (the nav app) or the left blinker

    if self.s20_navi is None and cap_kph >= NO_LIMIT_KPH:
      gc.nav = None
    else:
      gc.nav = NavInput(desiredSpeed=cap_kph, trafficState=nav_traffic_state(self.nav_signal, left),
                            atcType=atc_type, activeGc=active, xDistToTurn=x_dist, xTurnInfo=x_info)
    gc.signal_suspended = suspended

  def fill_gc_man(self, msg):
    """the auto turn control's gcMan for the lane change helper (modeld), and the vision turn speed"""
    msg.vTurnSpeed = int(self.v_turn_speed)
    if self.atc is not None:
      self.atc.fill(msg)
    else:
      msg.atcType = "none"
      msg.xTurnInfo = -1

  def update_signal_alert(self, sm, gc):
    """GC pilot: the reference planner's signal notices as the phone ROM's alerts (longitudinalPlan.signalStopGo:
    "신호감지 정지" / "신호감지 출발", selfdrived s20SignalStop / s20SignalGo)"""
    if 'trafficSignGreen' in gc.notices:
      self.go_left = GO_SHOWN_S
    else:
      self.go_left = max(0.0, self.go_left - self.dt)
    self.signal_stop_go = 0
    if not sm['carControl'].longActive or gc.trafficLightDetectMode == 0:
      self.go_left = 0.0
      return
    if self.go_left > 0.0:
      self.signal_stop_go = 2
    elif (gc.xState in (XState.e2eStop, XState.e2eStopped) and gc.trafficState == TrafficState.red
          and not sm['radarState'].leadOne.status):
      self.signal_stop_go = 1

  def hold_signal_alert(self, hold, ready, CS, red=False):
    """the car may not start yet at this light (signal_start.py): no "go" before it does, and with the driver's start a notice of its own.
    red: the camera sees it"""
    if hold:
      self.go_left = 0.0
      self.signal_red = self.signal_red or self.signal_stop_go == 1 or red  # shown on while the model makes up its mind
      self.signal_stop_go = 3 if ready else int(self.signal_red)
    elif self.signal_held and CS.standstill and not CS.gasPressed and self.signal_stop_go != 1:
      self.go_left, self.signal_stop_go = GO_SHOWN_S, 2
    self.signal_held = hold
    self.signal_red = self.signal_red and hold

  def publish(
    self,
    sm,
    pm,
    gc,
    *,
    planner_execution_time=0.0,
    live_tracks_mono_time=0,
    fast_lead_mask=0,
    fast_lead_track_id=-1,
    planning_trigger="modelV2",
    fast_radar_execution_time=0.0,
    fast_lead_reason="inactive",
  ):
    # GC pilot: the reference's fields this ROM's longitudinalPlan has (no fast radar / preview / signal assist
    # diagnostics), then the phone ROM's screen / HUD fields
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

    longitudinalPlan.xState = gc.xState.value
    longitudinalPlan.cruiseTarget = self.v_cruise_kph
    longitudinalPlan.cruiseCoastingTarget = self.coasting_target
    longitudinalPlan.cruiseCoastingPercent = self.coasting_percent
    longitudinalPlan.tFollow = float(self.mpc.t_follow)
    longitudinalPlan.desiredDistance = float(self.mpc.desired_distance)
    longitudinalPlan.myDrivingMode = gc.myDrivingMode.value

    # GC pilot: the phone ROM's screen / HUD fields; the gap bars are the distance button's gap (plannerd sets
    # self.gap from the phone ROM's planner)
    step = self.gap
    longitudinalPlan.autoGap = step
    longitudinalPlan.personalityStep = step
    longitudinalPlan.gapAuto = False
    longitudinalPlan.curveSpeedKph = self.curve_kph
    # the screen's traffic light: the model's light only where the planner acts on a light (the "신호감지 정지 /
    # 출발" alerts: stopping for a red with no lead, the green start)
    longitudinalPlan.trafficState = {1: TrafficState.red.value, 2: TrafficState.green.value, 3: TrafficState.green.value}.get(self.signal_stop_go, 0)
    longitudinalPlan.navSignal = self.nav_signal
    longitudinalPlan.signalStopGo = self.signal_stop_go
    if self.signal_light is not None:
      longitudinalPlan.cameraSignal = self.signal_light.color
      longitudinalPlan.cameraSignalHeld = self.signal_light.held
      longitudinalPlan.cameraSignalState = self.signal_light.state
      longitudinalPlan.cameraSignalAction = self.signal_light.action
    if self.parallax is not None:
      longitudinalPlan.parallaxState = self.parallax.state
      longitudinalPlan.parallaxLower = bool(self.parallax.lower)
      longitudinalPlan.parallaxSteer = bool(self.parallax.steer)
      longitudinalPlan.parallaxJetson = bool(self.parallax.jetson)
      longitudinalPlan.parallaxLaneCurvature = float(self.parallax.lane_curvature)

    pm.send('longitudinalPlan', plan_send)
