#!/usr/bin/env python3
import os
import numpy as np

import cereal.messaging as messaging
from opendbc.car.interfaces import ACCEL_MIN, ACCEL_MAX
from openpilot.common.constants import CV
from openpilot.common.params import Params
from openpilot.common.realtime import DT_MDL
from openpilot.selfdrive.controls.ntune import ntune_scc_get
from openpilot.selfdrive.modeld.constants import ModelConstants
from openpilot.selfdrive.controls.lib.accel_boost import AccelBoost
from openpilot.selfdrive.controls.lib.curve_speed import CurveSpeed
from openpilot.selfdrive.controls.lib.longcontrol import LongCtrlState
from openpilot.selfdrive.controls.lib.longitudinal_mpc_lib.long_mpc import LongitudinalMpc, LongitudinalPlanSource
from s20.controls.cruise_gap import AutoGap, cruise_gap, lead_t_follow, personality_step
from openpilot.selfdrive.controls.lib.longitudinal_mpc_lib.long_mpc import T_IDXS as T_IDXS_MPC
from openpilot.selfdrive.controls.lib.drive_helpers import CONTROL_N, get_accel_from_plan, should_stop, smooth_value
from openpilot.selfdrive.car.cruise import V_CRUISE_MAX, V_CRUISE_UNSET
from openpilot.common.swaglog import cloudlog

J_CRUISE_VALS = [1.6, 1.2, 0.8, 0.6]
J_CRUISE_BP = [0., 10.0, 25., 40.]
A_CRUISE_MIN = -0.5
CLOSE_STOP_DIST = 3.0    # m
CLOSE_STOP_V_EGO = 0.6   # m/s
CLOSE_STOP_V_LEAD = 0.5  # m/s
CONTROL_N_T_IDX = ModelConstants.T_IDXS[:CONTROL_N]


def get_cruise_accel(v_cruise, v_ego, a_cruise_prev, a_target_prev, dt, a_cruise_min=A_CRUISE_MIN):
  target_accel = smooth_value(v_cruise - v_ego, a_cruise_prev, tau=1.0, dt=dt)
  target_accel = np.clip(target_accel, a_cruise_min, ACCEL_MAX)
  j_cruise = np.interp(v_ego, J_CRUISE_BP, J_CRUISE_VALS)
  target_accel = float(np.clip(target_accel, min(a_cruise_prev, a_target_prev) - j_cruise * dt, a_cruise_prev + j_cruise * dt))

  return target_accel


class LongitudinalPlanner:
  def __init__(self, CP, init_a=0.0, dt=DT_MDL):
    self.CP = CP
    self.mpc = LongitudinalMpc(dt=dt)
    self.fcw = False
    self.dt = dt
    self.accel_boost = AccelBoost()
    self.curve_speed = CurveSpeed(dt)

    self.a_cruise = init_a
    self.output_a_target = init_a
    self.output_should_stop = False

    self.v_desired_trajectory = np.zeros(CONTROL_N)
    self.a_desired_trajectory = np.zeros(CONTROL_N)
    self.j_desired_trajectory = np.zeros(CONTROL_N)

    # npilot: Autospeed option (Options panel). Off: no driving model candidate, the plan is the lead MPC and the set speed only
    # (speed_controller then lowers the set speed for curves). Read once a second, unset reads as on (params_keys.h default).
    self.params = Params()
    self.autospeed = True
    # GC pilot: curve slowdown source (CurveSpeedSource): 0 the driving model, 1 the nav route's curves (the model while
    # there is no route), 2 both (s20/glb/noo_speed.py does the route curve through s20_navi's speed cap)
    self.curve_source = 0
    self.param_count = 0
    self.auto_gap = AutoGap()
    self.gap_auto = True
    self.ui_personality = 3
    self.personality_step = 3

    # GC pilot: speed cameras / speed bumps / section enforcement from the nav app (s20/navi/planner_hook.py, as s20_dev)
    self.s20_navi = None
    if os.path.exists("/etc/npilot-rootfs-version"):
      from s20.navi.planner_hook import NaviPlannerHook
      self.s20_navi = NaviPlannerHook()
    # GC pilot: the driving screen's top middle traffic light, display only (s20/controls/signal_display.py)
    self.signal_display = None
    if self.s20_navi is not None:
      from s20.controls.signal_display import SignalDisplay
      from s20.glb.navigation_route import NavigationRouteData
      self.signal_display = SignalDisplay(NavigationRouteData())
    # GC pilot: green start assist (s20/controls/green_start.py): one start without the driving model's stop after a
    # red light turns green, at the front of the line
    self.green_start = None
    self.green_start_on = True
    self.signal_on = True  # AutospeedSignal: Autospeed stops at red lights / starts at green ones (s20/controls/green_start.py)
    if self.signal_display is not None:
      from s20.controls.green_start import GreenStart
      self.green_start = GreenStart()
    self.signal_stop_go = 0
    self.curve_kph = 0.0

  def update(self, sm):
    if self.param_count % int(round(1. / self.dt)) == 0:
      self.autospeed = self.params.get("Autospeed", return_default=True)
      self.green_start_on = self.params.get("GreenStartAssist", return_default=True)
      self.signal_on = self.params.get("AutospeedSignal", return_default=True)
      self.curve_source = int(self.params.get("CurveSpeedSource", return_default=True) or 0)
      self.auto_gap.read_params(self.params)
      self.gap_auto = self.params.get("GapAutoMode", return_default=True)
      self.ui_personality = self.params.get("GcPersonality", return_default=True)
    self.param_count += 1
    v_ego = sm['carState'].vEgo
    v_cruise_kph = min(sm['carState'].vCruise, V_CRUISE_MAX)
    v_cruise = v_cruise_kph * CV.KPH_TO_MS

    # neokii: match the set speed to the cluster speed
    vCluRatio = sm['carState'].exState.vCluRatio
    if vCluRatio > 0.5:
      v_cruise *= vCluRatio
      v_cruise = int(v_cruise * CV.MS_TO_KPH + 0.25) * CV.KPH_TO_MS

    if sm['controlsState'].forceDecel:
      v_cruise = 0.0

    a_cruise_min = A_CRUISE_MIN
    if self.s20_navi is not None:
      v_cruise, a_cruise_min = self.s20_navi.apply(v_cruise, v_ego, self.CP.openpilotLongitudinalControl, a_cruise_min,
                                                       sm['carState'].brakePressed)

    if self.signal_display is not None:
      self.signal_display.update(sm['carState'], sm['radarState'].leadOne, sm['modelV2'])

    long_control_off = sm['controlsState'].longControlState == LongCtrlState.off

    # Reset current state when not engaged, or user is controlling the speed
    reset_state = long_control_off if self.CP.openpilotLongitudinalControl else not sm['selfdriveState'].enabled
    # PCM cruise speed may be updated a few cycles later, check if initialized
    v_cruise_initialized = sm['carState'].vCruise != V_CRUISE_UNSET
    reset_state = reset_state or not v_cruise_initialized
    # neokii
    reset_state = reset_state or sm['carState'].gasPressed or sm['carState'].brakePressed

    if reset_state:
      self.output_a_target = np.clip(sm['carState'].aEgo, ACCEL_MIN, ACCEL_MAX)
      self.a_cruise = self.output_a_target
      self.accel_boost.reset()
      self.curve_speed.reset()

    # No change cost when user is controlling the speed, or when standstill
    prev_accel_constraint = not (reset_state or sm['carState'].standstill)

    # GC pilot: gap auto mode (s20/controls/cruise_gap.py): the following time by the speed (AutoGap, on the cluster's
    # speed as shown) and the distance button sets the personality; off, the button sets the time's step and the
    # Options panel the personality
    v_kph = (sm['carState'].vEgoCluster if sm['carState'].vEgoCluster > 0. else v_ego) * CV.MS_TO_KPH
    lead = sm['radarState'].leadOne
    lead_room = float('inf')
    if lead.status:
      lead_room = lead_t_follow(lead.dRel, v_ego, lead.vLead, ntune_scc_get('stopDistance'), ntune_scc_get('comfortBrake'))
    bars = sm['carState'].cruiseState.leadDistanceBars
    t_follow = self.auto_gap.update(v_kph, self.dt, lead_room, None if self.gap_auto else cruise_gap(bars))
    self.personality_step = personality_step(self.gap_auto, bars, self.ui_personality)

    personality = sm['selfdriveState'].personality
    # GC pilot: the jerk factor of the personality's step (s20/controls/cruise_gap.py: 1 0.4, 2 0.65, 3 0.9, 4 1.0)
    self.mpc.set_weights(prev_accel_constraint, personality=personality, gap=self.personality_step)
    # neokii: start from the measured speed so the plan reacts to how the car actually follows it,
    # keep the planned accel for openpilot longitudinal since aEgo is noisy
    if self.CP.openpilotLongitudinalControl:
      self.mpc.set_cur_state(v_ego, self.output_a_target)
      self.mpc.update(sm['modelV2'], sm['radarState'], t_follow, sm['naviObstacles'])
    else:
      self.mpc.set_cur_state(v_ego, sm['carState'].aEgo)
      self.mpc.update(None, sm['radarState'], t_follow, sm['naviObstacles'])

    self.v_desired_trajectory = np.interp(CONTROL_N_T_IDX, T_IDXS_MPC, self.mpc.v_solution)
    self.a_desired_trajectory = np.interp(CONTROL_N_T_IDX, T_IDXS_MPC, self.mpc.a_solution)
    self.j_desired_trajectory = np.interp(CONTROL_N_T_IDX, T_IDXS_MPC[:-1], self.mpc.j_solution)

    # TODO counter is only needed because radar is glitchy, remove once radar is gone
    self.fcw = self.mpc.crash_cnt > 2 and not sm['carState'].standstill
    if self.fcw:
      cloudlog.info("FCW triggered")

    action_t = ntune_scc_get('longActuatorDelay') + DT_MDL
    output_a_target_mpc = get_accel_from_plan(self.v_desired_trajectory, self.a_desired_trajectory, CONTROL_N_T_IDX,
                                              action_t=action_t)
    output_should_stop_mpc = should_stop(v_ego, output_a_target_mpc)
    curve_offset = self.curve_speed.update(sm['modelV2'], sm['liveParameters'].roll)
    map_curve = self.curve_source == 1 and self.s20_navi is not None and self.s20_navi.noo.map_ok
    if map_curve:
      curve_offset = 0.0
    output_a_target_e2e = sm['modelV2'].action.desiredAcceleration + curve_offset
    output_should_stop_e2e = sm['modelV2'].action.shouldStop

    self.a_cruise = get_cruise_accel(v_cruise, v_ego, self.a_cruise, self.output_a_target, self.dt, a_cruise_min)
    cruise_should_stop = should_stop(v_ego, self.a_cruise)

    # upstream 8ca7fef60: Standard / Aggressive (the Options panel's Driving Personality) boost the model's accel
    # while its plan runs ahead of the current speed and no curve slowdown is on
    output_a_target_e2e = self.accel_boost.update(sm, output_a_target_e2e, curve_offset, self.personality_step)

    candidates = [(output_a_target_mpc, self.mpc.source, output_should_stop_mpc),
                  (self.a_cruise, LongitudinalPlanSource.cruise, cruise_should_stop)]
    green_go = False
    if self.green_start is not None:
      from s20.controls.green_start import Light, light_of, skip_signal_stop
      cs = sm['carState']
      green_go = self.green_start.update(
        bool(self.autospeed and self.signal_on and self.green_start_on and sm['carControl'].longActive), v_ego,
        cs.standstill, bool(sm['radarState'].leadOne.status), cs.leftBlinker or cs.rightBlinker, cs.gasPressed,
        cs.brakePressed, int(self.signal_display.trafficState), self.signal_display.nav_signal)
      # Autospeed's signal stop / go off: no stop for a red light by the driving model
      red_now = light_of(int(self.signal_display.trafficState), self.signal_display.nav_signal) == Light.red
      green_go = green_go or skip_signal_stop(self.signal_on, red_now, v_ego)
    if self.autospeed and not green_go:
      candidates.append((output_a_target_e2e, LongitudinalPlanSource.e2e, output_should_stop_e2e))

    output_a_target, self.mpc.source, _ = min(candidates, key=lambda c: c[0])
    # GC pilot: the screen's "curve" and its speed while the model's curve slowdown sets the speed (Autospeed)
    self.curve_kph = 0.0
    if curve_offset < 0.0 and self.mpc.source == LongitudinalPlanSource.e2e:
      self.curve_kph = float(self.curve_speed.target_kph)
    # GC pilot: "신호감지 정지" / "신호감지 출발" (s20/controls/green_start.py signal_stop_go)
    self.signal_stop_go = 0
    if self.green_start is not None:
      from s20.controls.green_start import Light, light_of, signal_stop_go
      cs = sm['carState']
      red = light_of(int(self.signal_display.trafficState), self.signal_display.nav_signal) == Light.red
      self.signal_stop_go = signal_stop_go(self.green_start, bool(self.autospeed and self.signal_on and sm['carControl'].longActive), red,
                                           self.mpc.source == LongitudinalPlanSource.e2e,
                                           cs.standstill or v_ego < 0.1, bool(sm['radarState'].leadOne.status))
    self.output_should_stop = any(should_stop for _, _, should_stop in candidates)
    # neokii: crawling up close to a stopped lead -> stop now,
    # the car barely follows small decel requests below ~2 km/h and the plan keeps re-solving from the crawl
    lead = sm['radarState'].leadOne
    if (lead.status and lead.dRel < CLOSE_STOP_DIST and lead.vLead < CLOSE_STOP_V_LEAD and
        v_ego < CLOSE_STOP_V_EGO and output_a_target_mpc < 0.):
      self.output_should_stop = True
    self.output_a_target = np.clip(output_a_target, ACCEL_MIN, ACCEL_MAX)

  def publish(self, sm, pm):
    plan_send = messaging.new_message('longitudinalPlan')

    plan_send.valid = sm.all_checks(service_list=['carState', 'controlsState', 'selfdriveState', 'radarState'])

    longitudinalPlan = plan_send.longitudinalPlan
    longitudinalPlan.modelMonoTime = sm.logMonoTime['modelV2']
    longitudinalPlan.processingDelay = (plan_send.logMonoTime - sm.logMonoTime['modelV2']) / 1e9
    longitudinalPlan.solverExecutionTime = self.mpc.solve_time

    longitudinalPlan.speeds = self.v_desired_trajectory.tolist()
    longitudinalPlan.accels = self.a_desired_trajectory.tolist()
    longitudinalPlan.jerks = self.j_desired_trajectory.tolist()

    longitudinalPlan.hasLead = sm['radarState'].leadOne.status or sm['radarState'].leadTwo.status
    longitudinalPlan.longitudinalPlanSource = self.mpc.source
    longitudinalPlan.fcw = self.fcw

    longitudinalPlan.aTarget = float(self.output_a_target)
    longitudinalPlan.shouldStop = bool(self.output_should_stop)
    longitudinalPlan.allowBrake = True
    longitudinalPlan.autoGap = self.auto_gap.step
    longitudinalPlan.curveSpeedKph = self.curve_kph
    longitudinalPlan.personalityStep = self.personality_step
    longitudinalPlan.gapAuto = bool(self.gap_auto)
    if self.signal_display is not None:
      from s20.controls.green_start import shown_signal
      longitudinalPlan.trafficState, longitudinalPlan.navSignal = shown_signal(
        self.autospeed, self.signal_on, int(self.signal_display.trafficState), self.signal_display.nav_signal)
    longitudinalPlan.signalStopGo = self.signal_stop_go

    pm.send('longitudinalPlan', plan_send)
