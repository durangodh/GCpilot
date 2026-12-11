#!/usr/bin/env python3
import os
import numpy as np

import cereal.messaging as messaging
from cereal import log
from opendbc.car.interfaces import ACCEL_MIN, ACCEL_MAX
from openpilot.common.constants import CV
from openpilot.common.params import Params
from openpilot.common.realtime import DT_MDL
from openpilot.selfdrive.controls.ntune import ntune_scc_get
from openpilot.selfdrive.modeld.constants import ModelConstants
from openpilot.selfdrive.controls.lib.accel_boost import AccelBoost
from openpilot.selfdrive.controls.lib.curve_speed import CurveSpeed
from openpilot.selfdrive.controls.lib.longcontrol import LongCtrlState
from openpilot.selfdrive.controls.lib.longitudinal_mpc_lib.long_mpc import LongitudinalMpc, LongitudinalPlanSource, get_T_FOLLOW_by_gap
from openpilot.selfdrive.controls.lib.longitudinal_mpc_lib.long_mpc import T_IDXS as T_IDXS_MPC
from openpilot.selfdrive.controls.lib.drive_helpers import CONTROL_N, get_accel_from_plan, should_stop, smooth_value
from openpilot.selfdrive.car.cruise import V_CRUISE_MAX, V_CRUISE_UNSET
from openpilot.common.swaglog import cloudlog
from s20.controls.signal_stop import TrafficState, XState

J_CRUISE_VALS = [1.6, 1.2, 0.8, 0.6]
J_CRUISE_BP = [0., 10.0, 25., 40.]
A_CRUISE_MIN = -0.5
CLOSE_STOP_DIST = 3.0    # m
CLOSE_STOP_V_EGO = 0.6   # m/s
CLOSE_STOP_V_LEAD = 0.5  # m/s
CONTROL_N_T_IDX = ModelConstants.T_IDXS[:CONTROL_N]
# GC pilot: the most accel with Autospeed off (radar lead and the set speed only), by speed, as carrot's acc mode
# (carrot_functions.get_carrot_accel: A_CRUISE_MAX_BP_CARROT and the CruiseMaxVals0-6 defaults, normal drive mode):
# strong from a stop, gentler the faster. Otherwise ACCEL_MAX (2.0) at any speed felt too sudden
A_ACC_MAX_BP = [0., 10 * CV.KPH_TO_MS, 40 * CV.KPH_TO_MS, 60 * CV.KPH_TO_MS, 80 * CV.KPH_TO_MS, 110 * CV.KPH_TO_MS,
                140 * CV.KPH_TO_MS]
A_ACC_MAX_VALS = [1.6, 2.0, 1.6, 1.3, 1.1, 0.95, 0.8]


def get_acc_max_accel(v_ego):
  return float(np.interp(v_ego, A_ACC_MAX_BP, A_ACC_MAX_VALS))


def get_cruise_accel(v_cruise, v_ego, a_cruise_prev, a_target_prev, dt, a_cruise_min=A_CRUISE_MIN, a_cruise_max=ACCEL_MAX):
  target_accel = smooth_value(v_cruise - v_ego, a_cruise_prev, tau=1.0, dt=dt)
  target_accel = np.clip(target_accel, a_cruise_min, a_cruise_max)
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

    # GC pilot: Autospeed option (Options panel), as carrot: 0 off (default): no driving model candidate, the plan is the
    # lead MPC and the set speed only; the model only gives the traffic light stop / go (signal_stop, a stop point for the
    # MPC) and the curve slowdown of the set speed (speed_controller). 1 always: the model is always a candidate (carrot's
    # experimental mode). The old 2 (conditional, taken out) reads as off. Read once a second.
    self.params = Params()
    self.autospeed = 1
    # GC pilot: curve slowdown source (CurveSpeedSource): 0 the driving model, 1 the nav route's curves (the model while
    # there is no route), 2 both (s20/glb/noo_speed.py does the route curve through s20_navi's speed cap)
    self.curve_source = 0
    self.param_count = 0

    # GC pilot: speed cameras / speed bumps / section enforcement from the nav app (s20/navi/planner_hook.py, as s20_dev)
    self.s20_navi = None
    if os.path.exists("/etc/npilot-rootfs-version"):
      from s20.navi.planner_hook import NaviPlannerHook
      self.s20_navi = NaviPlannerHook()
    # GC pilot: traffic light stop / go (TrafficLightDetectMode, Options panel)
    self.signal_stop = None
    if self.s20_navi is not None and CP.openpilotLongitudinalControl:
      from s20.controls.signal_stop import SignalStop
      from s20.glb.navigation_route import NavigationRouteData
      self.signal_stop = SignalStop(NavigationRouteData())
    # GC pilot: low-speed stop & go behind a lead (StopGoLongAssist, Options panel)
    from s20.controls.stop_go_assist import StopGoAssist
    self.stop_go = StopGoAssist(dt)

  def update(self, sm):
    if self.param_count % int(round(1. / self.dt)) == 0:
      self.autospeed = int(self.params.get("Autospeed", return_default=True) or 0)
      self.curve_source = int(self.params.get("CurveSpeedSource", return_default=True) or 0)
      if self.signal_stop is not None:
        self.signal_stop.mode = self.params.get("TrafficLightDetectMode", return_default=True)
      self.stop_go.read_params(self.params)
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

    stop_obstacle = None
    if self.signal_stop is not None:
      v_cruise, stop_obstacle = self.signal_stop.update(sm['carState'], sm['radarState'].leadOne, sm['modelV2'], v_cruise,
                                                        ntune_scc_get('comfortBrake'), ntune_scc_get('stopDistance'))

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

    # neokii: following time by the car's distance bars
    t_follow = get_T_FOLLOW_by_gap(sm['carState'].cruiseState.leadDistanceBars)

    personality = sm['selfdriveState'].personality
    # GC pilot: the jerk factor of the gap (1 sport 0.5, 2 normal 0.7, 3 steady / 4 safe 1.0)
    self.mpc.set_weights(prev_accel_constraint, personality=personality, gap=sm['carState'].cruiseState.leadDistanceBars)
    # GC pilot: Autospeed off: the speed's most accel for the lead MPC and the set speed (A_ACC_MAX_VALS, as carrot)
    a_acc_max = get_acc_max_accel(v_ego) if self.autospeed != 1 else ACCEL_MAX
    self.mpc.a_max = a_acc_max
    # neokii: start from the measured speed so the plan reacts to how the car actually follows it,
    # keep the planned accel for openpilot longitudinal since aEgo is noisy
    if self.CP.openpilotLongitudinalControl:
      self.mpc.set_cur_state(v_ego, self.output_a_target)
      self.mpc.update(sm['modelV2'], sm['radarState'], t_follow, sm['naviObstacles'], stop_obstacle)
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

    self.a_cruise = get_cruise_accel(v_cruise, v_ego, self.a_cruise, self.output_a_target, self.dt, a_cruise_min,
                                     a_acc_max)
    cruise_should_stop = should_stop(v_ego, self.a_cruise)

    # upstream 8ca7fef60: Standard / Aggressive (the Options panel's Driving Personality) boost the model's accel
    # while its plan runs ahead of the current speed and no curve slowdown is on
    output_a_target_e2e = self.accel_boost.update(sm, output_a_target_e2e, curve_offset)

    candidates = [(output_a_target_mpc, self.mpc.source, output_should_stop_mpc),
                  (self.a_cruise, LongitudinalPlanSource.cruise, cruise_should_stop)]
    # a signal start at a green: the MPC alone (s20/controls/signal_stop.py START_MAX_S), the model's action lags
    signal_start = self.signal_stop is not None and self.signal_stop.starting
    if self.autospeed == 1 and not signal_start:
      candidates.append((output_a_target_e2e, LongitudinalPlanSource.e2e, output_should_stop_e2e))

    lead_mpc = self.mpc.source == LongitudinalPlanSource.lead0
    output_a_target, self.mpc.source, _ = min(candidates, key=lambda c: c[0])
    self.output_should_stop = any(should_stop for _, _, should_stop in candidates)
    # GC pilot: stop guard / departure go / soft stop behind a lead (s20/controls/stop_go_assist.py)
    red_light = self.signal_stop is not None and (self.signal_stop.trafficState == TrafficState.red or
                                                  self.signal_stop.xState in (XState.e2eStop, XState.e2eStopped))
    blocked = (reset_state or sm['controlsState'].forceDecel or
               sm['modelV2'].meta.laneChangeState != log.LaneChangeState.off)
    output_a_target, self.output_should_stop = self.stop_go.update(
      output_a_target, self.output_should_stop, sm['carState'], sm['radarState'].leadOne, sm['radarState'].leadTwo,
      lead_mpc, self.mpc.source == LongitudinalPlanSource.lead0, v_cruise, ACCEL_MAX, ntune_scc_get('stopDistance'),
      blocked, red_light)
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
    if self.signal_stop is not None:
      longitudinalPlan.xState = int(self.signal_stop.xState)
      longitudinalPlan.trafficState = int(self.signal_stop.trafficState)
      longitudinalPlan.signalStopGo = self.signal_stop.signal
      longitudinalPlan.navSignal = {"red": 1, "yellow": 2, "green": 3}.get(self.signal_stop.nav_phase_last, 0)

    pm.send('longitudinalPlan', plan_send)
