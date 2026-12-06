#!/usr/bin/env python3
import os
import numpy as np

import openpilot.cereal.messaging as messaging
from opendbc.car.interfaces import ACCEL_MIN, ACCEL_MAX
from openpilot.common.constants import CV
from openpilot.common.filter_simple import FirstOrderFilter
from openpilot.common.realtime import DT_MDL
from openpilot.selfdrive.modeld.constants import ModelConstants
from openpilot.selfdrive.controls.lib.accel_boost import AccelBoost
from openpilot.selfdrive.controls.lib.curve_speed import CurveSpeed
from openpilot.selfdrive.controls.lib.longcontrol import LongCtrlState
from openpilot.selfdrive.controls.lib.longitudinal_mpc_lib.long_mpc import LongitudinalMpc, LongitudinalPlanSource, get_T_FOLLOW
from openpilot.selfdrive.controls.lib.longitudinal_mpc_lib.long_mpc import T_IDXS as T_IDXS_MPC
from openpilot.selfdrive.controls.lib.drive_helpers import CONTROL_N, get_accel_from_plan, should_stop
from openpilot.selfdrive.car.cruise import V_CRUISE_MAX, V_CRUISE_UNSET
from openpilot.common.swaglog import cloudlog

S20 = os.getenv("S20") is not None  # s20: navigation speed cap (speed cameras, bumps, section enforcement)

J_CRUISE_VALS = [1.6, 1.2, 0.8, 0.6]
J_CRUISE_BP = [0., 10.0, 25., 40.]
A_CRUISE_MIN = -0.5
A_FORCE_DECEL_MIN = -1.2  # unresponsive driver, soft disable
CONTROL_N_T_IDX = ModelConstants.T_IDXS[:CONTROL_N]


def get_cruise_accel(v_cruise, v_ego, a_cruise_prev, a_target_prev, dt, a_min=A_CRUISE_MIN):
  target_accel = np.clip(v_cruise - v_ego, a_min, ACCEL_MAX)
  j_cruise = np.interp(v_ego, J_CRUISE_BP, J_CRUISE_VALS)
  target_accel = float(np.clip(target_accel, min(a_cruise_prev, a_target_prev) - j_cruise * dt, a_cruise_prev + j_cruise * dt))

  return target_accel


class LongitudinalPlanner:
  def __init__(self, CP, init_v=0.0, init_a=0.0, dt=DT_MDL):
    self.CP = CP
    self.mpc = LongitudinalMpc(dt=dt)
    self.fcw = False
    self.dt = dt
    self.accel_boost = AccelBoost()
    self.curve_speed = CurveSpeed(dt)

    self.v_desired_filter = FirstOrderFilter(init_v, 2.0, self.dt)
    self.a_cruise = init_a
    self.output_a_target = init_a
    self.output_should_stop = False

    self.s20_navi = None
    self.s20_gap = None
    self.s20_skip = None
    if S20:
      from s20.navi.planner_hook import NaviPlannerHook
      from s20.controls.signal_stop import SignalSkip
      self.s20_navi = NaviPlannerHook()
      self.s20_skip = SignalSkip(dt)  # signal stop off: the model's red-light stop left out (s20/controls/signal_stop.py)
      # s20: g_blinker's 4 cruise gaps (MAD with openpilot longitudinal, card's s20Mad.cruiseGap)
      from s20.controls.mad import mad_in_car_params
      if CP.openpilotLongitudinalControl and mad_in_car_params(CP):
        from s20.controls.cruise_gap import GapTFollow
        self.s20_gap = GapTFollow()
    # s20: openpilot longitudinal tuning and stops (s20/controls/long_tune.py)
    self.s20_tune = self.s20_clu = None
    if S20 and CP.openpilotLongitudinalControl:
      from s20.controls.long_tune import ClusterRatio, Tuning
      self.s20_tune, self.s20_clu = Tuning(), ClusterRatio(dt)
    # s20: a lead closing in lowers the cruise speed early (s20/controls/lead_speed.py, S20LeadSlowdown)
    self.s20_lead = None
    if S20 and CP.openpilotLongitudinalControl:
      from s20.controls.lead_speed import LeadSlowdown
      self.s20_lead = LeadSlowdown(dt)
    # s20: the driving mode ECO / SAFE / NORM / FAST around the gap (s20/controls/drive_mode.py)
    self.s20_mode = None
    if S20 and CP.openpilotLongitudinalControl:
      from s20.controls.drive_mode import DriveMode
      self.s20_mode = DriveMode()

    self.v_desired_trajectory = np.zeros(CONTROL_N)
    self.a_desired_trajectory = np.zeros(CONTROL_N)
    self.j_desired_trajectory = np.zeros(CONTROL_N)

  def update(self, sm):
    v_ego = sm['carState'].vEgo
    personality = sm['selfdriveState'].personality
    v_cruise_kph = min(sm['carState'].vCruise, V_CRUISE_MAX)
    v_cruise = v_cruise_kph * CV.KPH_TO_MS
    a_cruise_min = A_CRUISE_MIN
    if sm['controlsState'].forceDecel:
      v_cruise = 0.0
      a_cruise_min = A_FORCE_DECEL_MIN

    long_control_off = sm['controlsState'].longControlState == LongCtrlState.off

    # Reset current state when not engaged, or user is controlling the speed
    reset_state = long_control_off if self.CP.openpilotLongitudinalControl else not sm['selfdriveState'].enabled
    # PCM cruise speed may be updated a few cycles later, check if initialized
    v_cruise_initialized = sm['carState'].vCruise != V_CRUISE_UNSET
    reset_state = reset_state or not v_cruise_initialized

    if reset_state:
      self.v_desired_filter.x = v_ego
      self.output_a_target = np.clip(sm['carState'].aEgo, ACCEL_MIN, ACCEL_MAX)
      self.a_cruise = self.output_a_target
      self.accel_boost.reset()
      self.curve_speed.reset()

    # Prevent divergence, smooth in current v_ego
    self.v_desired_filter.x = max(0.0, self.v_desired_filter.update(v_ego))

    # No change cost when user is controlling the speed, or when standstill
    prev_accel_constraint = not (reset_state or sm['carState'].standstill)

    t_follow = None
    if self.s20_gap is not None and sm.alive['s20Mad'] and sm['s20Mad'].cruiseGap:
      t_follow = self.s20_gap.update(sm['s20Mad'].cruiseGap, v_ego, self.dt)

    if self.s20_mode is not None:
      try:
        card_mode = sm['s20Mad'].driveMode if sm.alive['s20Mad'] else 0
      except (KeyError, AttributeError):  # no s20Mad (tests' plain dict)
        card_mode = 0
      self.s20_mode.update(card_mode, self.dt)
      t_follow = self.s20_mode.t_follow(get_T_FOLLOW(personality) if t_follow is None else t_follow)

    if self.s20_tune is not None:
      self.mpc.s20_tuning = self.s20_tune.update()
      if self.s20_mode is not None:
        self.mpc.s20_tuning = (self.mpc.s20_tuning[0], self.s20_mode.comfort_brake(self.mpc.s20_tuning[1]))
    self.mpc.set_weights(prev_accel_constraint, personality=personality)
    if self.CP.openpilotLongitudinalControl:
      self.mpc.set_cur_state(self.v_desired_filter.x, self.output_a_target)
      self.mpc.update(sm['modelV2'], sm['radarState'], personality=personality, t_follow=t_follow)
    else:
      self.mpc.set_cur_state(v_ego, sm['carState'].aEgo)
      self.mpc.update(None, sm['radarState'], personality=personality)

    self.v_desired_trajectory = np.interp(CONTROL_N_T_IDX, T_IDXS_MPC, self.mpc.v_solution)
    self.a_desired_trajectory = np.interp(CONTROL_N_T_IDX, T_IDXS_MPC, self.mpc.a_solution)
    self.j_desired_trajectory = np.interp(CONTROL_N_T_IDX, T_IDXS_MPC[:-1], self.mpc.j_solution)

    # TODO counter is only needed because radar is glitchy, remove once radar is gone
    self.fcw = self.mpc.crash_cnt > 2 and not sm['carState'].standstill
    if self.fcw:
      cloudlog.info("FCW triggered")

    # Save starting point for next iteration
    a_prev = self.output_a_target

    action_t =  self.CP.longitudinalActuatorDelay + DT_MDL
    output_a_target_mpc = get_accel_from_plan(self.v_desired_trajectory, self.a_desired_trajectory, CONTROL_N_T_IDX,
                                              action_t=action_t)
    output_should_stop_mpc = should_stop(v_ego, output_a_target_mpc)
    curve_offset = self.curve_speed.update(sm['modelV2'], sm['vehicleParameters'].roll)
    output_a_target_e2e = sm['modelV2'].action.desiredAcceleration + curve_offset
    output_should_stop_e2e = sm['modelV2'].action.shouldStop

    lead_kph = None
    if self.s20_lead is not None:  # s20: eases off early for a lead closing in (cluster speeds, before the ratio)
      v_set = v_cruise
      v_cruise = self.s20_lead.update(v_cruise, sm['carState'].vEgoCluster, sm['radarState'].leadOne,
                                      self.s20_navi.lead_slowdown() and not reset_state)
      lead_kph = v_cruise * 3.6 if v_cruise < v_set - 0.01 else None  # for the screen's slowdown reason
    if self.s20_clu is not None:  # s20: the set speed as the cluster shows it, like the stock SCC
      v_cruise *= self.s20_clu.update(v_ego, sm['carState'].vEgoCluster, sm['carState'].aEgo)
    if self.s20_navi is not None:  # a_cruise_min starts at the force decel min when the driver is unresponsive
      v_cruise, a_cruise_min = self.s20_navi.apply(v_cruise, v_ego, self.CP.openpilotLongitudinalControl, a_cruise_min,
                                                   sm['carState'].brakePressed, sm, lead_kph)
    self.a_cruise = get_cruise_accel(v_cruise, self.v_desired_filter.x, self.a_cruise, self.output_a_target, self.dt, a_cruise_min)
    cruise_should_stop = should_stop(v_ego, self.a_cruise)

    output_a_target_e2e = self.accel_boost.update(sm, output_a_target_e2e, curve_offset)

    a_mpc, a_cruise_out = output_a_target_mpc, self.a_cruise
    if self.s20_mode is not None:  # s20: the driving mode scales positive accelerations (FAST: not the lead's plan)
      a_mpc = self.s20_mode.accel(a_mpc, lead_plan=True)
      a_cruise_out = self.s20_mode.accel(a_cruise_out)
      output_a_target_e2e = self.s20_mode.accel(output_a_target_e2e)
    candidates = [(a_mpc, self.mpc.source, output_should_stop_mpc),
                  (a_cruise_out, LongitudinalPlanSource.cruise, cruise_should_stop),
                  (output_a_target_e2e, LongitudinalPlanSource.e2e, output_should_stop_e2e)]
    if self.s20_skip is not None and self.s20_signal_skip(sm, v_ego):
      # s20: signal stop off (S20SignalStopGo off, or the FAST driving mode) and the model's plan stops at a red light:
      # its speed is left out, its curve slowing stays (CurveSpeed on the set speed)
      candidates[2] = (a_cruise_out + curve_offset, LongitudinalPlanSource.cruise, False)

    output_a_target, self.mpc.source, _ = min(candidates, key=lambda c: c[0])
    self.output_should_stop = any(should_stop for _, _, should_stop in candidates)
    if self.s20_tune is not None:  # s20: wait behind a stopped lead until it pulls away; stop crawling up to one
      from s20.controls.long_tune import hold_stop
      if hold_stop(v_ego, sm['radarState'].leadOne):
        self.output_should_stop = True
        output_a_target = min(output_a_target, 0.)
    self.output_a_target = np.clip(output_a_target, ACCEL_MIN, ACCEL_MAX)

    self.v_desired_filter.x = self.v_desired_filter.x + self.dt * (self.output_a_target + a_prev) / 2.0

  def s20_signal_skip(self, sm, v_ego) -> bool:
    off = not self.s20_navi.signal_stop_go() or (self.s20_mode is not None and self.s20_mode.mode == 4)  # 4: FAST
    md = sm['modelV2']
    if not off or not (len(md.position.x) and len(md.velocity.x) and len(md.position.y)):
      self.s20_skip.reset()
      return False
    lead = sm['radarState'].leadOne
    return self.s20_skip.update(md.position.x[-1], md.velocity.x[-1], md.position.y[-1], md.velocity.x[0], v_ego,
                                lead.dRel if lead.present else float('inf'))

  def publish(self, sm, pm):
    plan_send = messaging.new_message('longitudinalPlan')

    plan_send.valid = sm.all_checks()

    longitudinalPlan = plan_send.longitudinalPlan
    longitudinalPlan.modelMonoTime = sm.logMonoTime['modelV2']
    longitudinalPlan.processingDelay = (plan_send.logMonoTime - sm.logMonoTime['modelV2']) / 1e9
    longitudinalPlan.solverExecutionTime = self.mpc.solve_time

    longitudinalPlan.speeds = self.v_desired_trajectory.tolist()
    longitudinalPlan.accels = self.a_desired_trajectory.tolist()
    longitudinalPlan.jerks = self.j_desired_trajectory.tolist()

    longitudinalPlan.hasLead = sm['radarState'].leadOne.present or sm['radarState'].leadTwo.present
    longitudinalPlan.longitudinalPlanSource = self.mpc.source
    longitudinalPlan.fcw = self.fcw

    longitudinalPlan.aTarget = float(self.output_a_target)
    longitudinalPlan.shouldStop = bool(self.output_should_stop)
    longitudinalPlan.allowBrake = True

    pm.send('longitudinalPlan', plan_send)
