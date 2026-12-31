#!/usr/bin/env python3
"""The phone ROM's longitudinal planner (its longitudinal_planner.py), the planner here (stopping included).

Adaptations:
- The set speed is the car's, held down by the nav app's cap (cameras, bumps, section enforcement, route curve) and the
  auto turn control's slowdown (v_cap_kph, from plannerd). While that slowdown is the lowest (atc_slowdown), the cruise
  accel may go down to the deceleration it is planned with (A_ATC_MIN); with the phone ROM's -0.5 the car was still at
  44 km/h where 20 was planned.
- The following time is by the distance button's gap (SccGapAdjust 1..4, read once a second; the phone ROM takes it
  from carState.cruiseState.leadDistanceBars), from nTune's following times (TFollowGap1..4, the phone ROM's
  1.0 / 1.2 / 1.5 / 1.8 s by default).
- The extra braking for a sharp curve ahead is nTune's (CurveExtraBrake, the phone ROM's 0.5 m/s^2 by default, 0 none).
- No navigation obstacles (the phone ROM's nav link is off here).
- Starting from a standstill, as the reference: behind a lead before the model's stop point (lead_follow, from
  plannerd) once it moves away, and with no lead at the reference's green (green, from plannerd). The model's stop is
  left out until the model lets go too. The start accel then stays until the model asks for as much or the car is
  off (START_HOLD_V_EGO), and comes down to the model's at the cruise jerk; a model that brakes is followed at once.
  Stopping keeps the model's stop.
- Behind a lead that start accel is nTune's level's (LeadStartLevel, lead_start.py; longcontrol waits by it too), and
  nothing asks for more until the wheels turn (LEAD_OFF_V_EGO); held to 5 km/h the car fell behind the lead.
- The model's braking for a stop is let up while it is more than the stop takes: behind a standing car to nTune's stop
  distance, else to the model's stop point (model_stop.py).
- The last stop begins at the reference's stopping speed (STOP_V_EGO) while the model's plan ends in a stop: the model
  lets the brake go below ~2 km/h, the car crept on and then stopped hard at the phone ROM's 0.3 m/s.
- The cruise accel is from the predicted speed, not smoothed over 1 s (upstream c06483b, #39589): the car follows late,
  and the speed swung around the set speed. On a hill the prediction stays off for as long as the hill lasts, which
  made the car slower uphill; that lasting part is taken out and half of the hill's accel added (CruiseSpeed).
- Behind a radar lead that pulls away while the model only holds its speed, a light acceleration (lead_catchup.py).
- In a tunnel (tunnel.py, from plannerd) the following distance is longer by the driver's choice (TunnelGapPercent).
- Speeding up in a curve or a turn is held to what the tires' grip leaves beside the sideways pull (turn_accel.py), with the wheel
  as it is and as the model turns it soon.
- The small network beside the big model (selfdrive/modeld/parallax), by choice: it may only slow the car down further.
- With the Autospeed option off the model is no candidate, and nothing here goes by it: the plan is the lead MPC and the set
  speed only (speed_controller.py then lowers the set speed for curves).
"""
import numpy as np

from opendbc.car.interfaces import ACCEL_MIN, ACCEL_MAX
from openpilot.common.constants import CV
from openpilot.common.filter_simple import FirstOrderFilter
from openpilot.common.params import Params
from openpilot.common.realtime import DT_MDL
from openpilot.selfdrive.gc.cruise_gap import GAP_DEFAULT, read_gap
from openpilot.selfdrive.controls.ntune import ntune_scc_get, ntune_stop_distance
from openpilot.selfdrive.modeld.constants import ModelConstants
from openpilot.selfdrive.controls.lib.accel_boost import AccelBoost
from openpilot.selfdrive.controls.lib.curve_display import CurveDisplay
from openpilot.selfdrive.controls.lib.curve_speed import MAX_ACCEL_OFFSET, CurveSpeed
from openpilot.selfdrive.controls.lib.lead_catchup import LeadCatchup
from openpilot.selfdrive.controls.lib.lead_start import LEAD_START_V, LeadStartCap, read_lead_start
from openpilot.selfdrive.controls.lib.longcontrol import LongCtrlState
from openpilot.selfdrive.controls.lib.model_stop import ModelStop
from openpilot.selfdrive.controls.lib.turn_accel import get_future_curvature, limit_accel_in_turns
from openpilot.selfdrive.controls.lib.longitudinal_mpc_lib.long_mpc_np import LongitudinalMpc, LongitudinalPlanSource, \
  get_T_FOLLOW_by_gap
from openpilot.selfdrive.controls.lib.longitudinal_mpc_lib.long_mpc_np import T_IDXS as T_IDXS_MPC
from openpilot.selfdrive.controls.lib.drive_helpers import CONTROL_N, get_accel_from_plan, get_accel_from_plan_rom, should_stop
from openpilot.selfdrive.car.cruise import V_CRUISE_MAX, V_CRUISE_UNSET
from openpilot.common.swaglog import cloudlog

J_CRUISE_VALS = [1.6, 1.2, 0.8, 0.6]
J_CRUISE_BP = [0., 10.0, 25., 40.]
A_CRUISE_MIN = -0.5
A_FORCE_DECEL_MIN = -1.2  # unresponsive driver, soft disable
A_ATC_MIN = -1.2  # the auto turn control's (s20/navi/atc.py autoNaviSpeedDecelRate)
CLOSE_STOP_DIST = 3.0    # m
CLOSE_STOP_V_EGO = 0.6   # m/s
CLOSE_STOP_V_LEAD = 0.5  # m/s
STOP_V_EGO = 0.5         # m/s, the reference's vEgoStopping
CRUISE_PREDICT_TAU = 2.0  # s, upstream's v_desired_filter
CRUISE_HILL_TAU = 3.0     # s, how soon a lasting difference counts as a hill
CRUISE_HILL_GAIN = 0.5    # the part of the hill's accel that is added; all of it swings more after the hill
CRUISE_HILL_MAX = 0.6     # m/s^2, a 6% hill
START_HOLD_V_EGO = 5 / 3.6  # m/s, the car is off (the reference's start zone)
LEAD_OFF_V_EGO = 1 / 3.6     # m/s, the wheels turn: the end of the level's start accel behind a lead
CONTROL_N_T_IDX = ModelConstants.T_IDXS[:CONTROL_N]
PARALLAX_A_MIN = -2.0  # m/s^2, the most the small network may brake by itself; harder is the lead's and the model's
PARALLAX_V_MIN = 1.5   # m/s, below it neither holds the car nor keeps it from driving off
A_LAT_MAX = 3.0  # m/s^2, of which turn_accel.py uses 70 %
T_FOLLOW_MIN, T_FOLLOW_MAX = 0.4, 3.0  # nTune's range, s
T_FOLLOW_RATE = 0.05  # s per s, how the following time goes to a tunnel's and back
TUNNEL_PERCENT_MAX = 50


def get_cruise_accel(v_cruise, v_ego, a_cruise_prev, a_target_prev, dt, a_min=A_CRUISE_MIN, a_hill=0.0):
  target_accel = np.clip(v_cruise - v_ego + a_hill, a_min, ACCEL_MAX)
  j_cruise = np.interp(v_ego, J_CRUISE_BP, J_CRUISE_VALS)
  target_accel = float(np.clip(target_accel, min(a_cruise_prev, a_target_prev) - j_cruise * dt, a_cruise_prev + j_cruise * dt))

  return target_accel


class CruiseSpeed:
  """the speed the car is about to have: the measured one, ahead by the planned accel the car has not followed yet"""
  def __init__(self, dt):
    self.dt = dt
    self.v = FirstOrderFilter(0.0, CRUISE_PREDICT_TAU, dt)
    self.lasting = FirstOrderFilter(0.0, CRUISE_HILL_TAU, dt)  # m/s, the part of v - v_ego that stays: a hill

  def reset(self, v_ego):
    self.v.x = v_ego
    self.lasting.x = 0.0

  def update(self, v_ego):
    """the predicted speed and the accel a hill takes (+ uphill)"""
    self.v.x = max(0.0, self.v.update(v_ego))
    limit = CRUISE_HILL_MAX * CRUISE_PREDICT_TAU
    self.lasting.x = float(np.clip(self.lasting.update(self.v.x - v_ego), -limit, limit))
    return self.v.x - self.lasting.x, CRUISE_HILL_GAIN * self.lasting.x / CRUISE_PREDICT_TAU

  def follow(self, a_prev, a_target):
    self.v.x += self.dt * (a_target + a_prev) / 2.0


def read_t_follow(params, gap):
  """nTune's following time at the gap (TFollowGap1..4, 0.01 s); the phone ROM's when missing or out of range"""
  try:
    t = int(float(params.get(f"TFollowGap{gap}", return_default=True))) * 0.01
  except (TypeError, ValueError):
    t = 0.
  return t if T_FOLLOW_MIN <= t <= T_FOLLOW_MAX else get_T_FOLLOW_by_gap(gap)


def read_curve_brake(params):
  """nTune's extra braking for a sharp curve (CurveExtraBrake, 0.01 m/s^2); the phone ROM's when missing or out of range"""
  try:
    a = int(float(params.get("CurveExtraBrake", return_default=True))) * 0.01
  except (TypeError, ValueError):
    return MAX_ACCEL_OFFSET
  return a if 0. <= a <= MAX_ACCEL_OFFSET else MAX_ACCEL_OFFSET


def read_tunnel_gap(params):
  """how much longer the following distance is in a tunnel (TunnelGapPercent, %), as a part; none when missing or out of range"""
  try:
    percent = int(float(params.get("TunnelGapPercent", return_default=True)))
  except (TypeError, ValueError):
    return 0.
  return percent * 0.01 if 0 <= percent <= TUNNEL_PERCENT_MAX else 0.


class LongitudinalPlannerNp:
  def __init__(self, CP, init_a=0.0, dt=DT_MDL):
    self.CP = CP
    self.mpc = LongitudinalMpc(dt=dt)
    self.fcw = False
    self.dt = dt
    self.accel_boost = AccelBoost()
    self.curve_speed = CurveSpeed(dt)
    self.params = Params()
    self.gap = GAP_DEFAULT
    self.t_follow_gap = get_T_FOLLOW_by_gap(GAP_DEFAULT)
    self.gap_read_t = 0.0

    self.a_cruise = init_a
    self.cruise_speed = CruiseSpeed(dt)
    self.output_a_target = init_a
    self.output_should_stop = False
    self.early_start = False
    self.start_handover = False
    self.a_start = 0.0
    self.lead_start_part = 1.0  # nTune's part of the start accel behind a lead
    self.lead_start_cap = LeadStartCap()
    self.model_stop = ModelStop(dt)
    self.lead_catchup = LeadCatchup(dt)
    self.autospeed = True
    self.curve_display = CurveDisplay(dt)
    self.curve_kph = 0.0  # shown over the set speed, the cluster's km/h; 0 none
    self.lead_catchup_on = True
    self.tunnel_gap = 0.0      # the part a tunnel adds to the following distance
    self.t_follow_extra = 0.0  # s, what of it is on

    self.v_desired_trajectory = np.zeros(CONTROL_N)
    self.a_desired_trajectory = np.zeros(CONTROL_N)
    self.j_desired_trajectory = np.zeros(CONTROL_N)

  def update_early_start(self, sm, lead_follow, green, reset_state):
    """on from a standstill once the lead moves away or, with no lead, at green; off when the model lets go, the lead
    stops or is past the stop point (a red light ahead), the green is gone, or the driver takes over"""
    lead = sm['radarState'].leadOne
    go = (lead_follow and lead.vLeadK > LEAD_START_V) if lead.status else green
    allowed = go and not reset_state and self.autospeed
    waiting = sm['modelV2'].action.shouldStop
    self.start_handover = bool(allowed and not waiting and (self.early_start or self.start_handover))
    self.early_start = bool(allowed and waiting and (self.early_start or sm['carState'].standstill))

  def update(self, sm, v_cap_kph=V_CRUISE_MAX, lead_follow=False, green=False, atc_slowdown=False, tunnel=False, nav_a_min=0.0, parallax_accel=None):
    v_ego = sm['carState'].vEgo
    v_cruise_kph = min(sm['carState'].vCruise, v_cap_kph, V_CRUISE_MAX)
    v_cruise = v_cruise_kph * CV.KPH_TO_MS

    # match the set speed to the cluster speed
    vCluRatio = sm['carState'].exState.vCluRatio
    if vCluRatio > 0.5:
      v_cruise *= vCluRatio
      v_cruise = int(v_cruise * CV.MS_TO_KPH + 0.25) * CV.KPH_TO_MS

    # a slowdown for the nav app may brake as hard as it was planned with, else the car is still too fast at the camera
    a_cruise_min = min(A_ATC_MIN if atc_slowdown else A_CRUISE_MIN, nav_a_min)
    if sm['controlsState'].forceDecel:
      v_cruise = 0.0
      a_cruise_min = A_FORCE_DECEL_MIN

    long_control_off = sm['controlsState'].longControlState == LongCtrlState.off

    # Reset current state when not engaged, or user is controlling the speed
    reset_state = long_control_off if self.CP.openpilotLongitudinalControl else not sm['selfdriveState'].enabled
    # PCM cruise speed may be updated a few cycles later, check if initialized
    v_cruise_initialized = sm['carState'].vCruise != V_CRUISE_UNSET
    reset_state = reset_state or not v_cruise_initialized
    reset_state = reset_state or sm['carState'].gasPressed or sm['carState'].brakePressed

    if reset_state:
      self.output_a_target = np.clip(sm['carState'].aEgo, ACCEL_MIN, ACCEL_MAX)
      self.a_cruise = self.output_a_target
      self.cruise_speed.reset(v_ego)
      self.accel_boost.reset()
      self.curve_speed.reset()
      self.model_stop.reset()
      self.lead_catchup.reset()
      self.curve_display.reset()

    # No change cost when user is controlling the speed, or when standstill
    prev_accel_constraint = not (reset_state or sm['carState'].standstill)

    # following time by the distance button's gap (1..4)
    self.gap_read_t -= self.dt
    if self.gap_read_t <= 0.0:
      self.gap_read_t = 1.0
      self.tunnel_gap = read_tunnel_gap(self.params)
      self.autospeed = self.params.get("Autospeed", return_default=True)
      self.lead_catchup_on = self.params.get_bool("LeadCatchup")
      self.gap = read_gap(self.params)
      self.t_follow_gap = read_t_follow(self.params, self.gap)
      self.curve_speed.max_offset = read_curve_brake(self.params)
      self.lead_start_part = read_lead_start(self.params)[1]
    self.update_early_start(sm, lead_follow, green, reset_state)
    personality = sm['selfdriveState'].personality
    # of the whole distance, the stop distance too; slowly, so that it neither brakes nor pulls
    extra = self.tunnel_gap * (self.t_follow_gap + ntune_scc_get('stopDistance') / max(v_ego, 10.)) if tunnel else 0.0
    self.t_follow_extra += float(np.clip(extra - self.t_follow_extra, -T_FOLLOW_RATE * self.dt, T_FOLLOW_RATE * self.dt))
    t_follow = self.t_follow_gap + self.t_follow_extra

    self.mpc.set_weights(prev_accel_constraint, personality=personality)
    # start from the measured speed so the plan reacts to how the car actually follows it,
    # keep the planned accel for openpilot longitudinal since aEgo is noisy
    if self.CP.openpilotLongitudinalControl:
      self.mpc.set_cur_state(v_ego, self.output_a_target)
      self.mpc.update(sm['modelV2'], sm['radarState'], t_follow)
    else:
      self.mpc.set_cur_state(v_ego, sm['carState'].aEgo)
      self.mpc.update(None, sm['radarState'], t_follow)

    self.v_desired_trajectory = np.interp(CONTROL_N_T_IDX, T_IDXS_MPC, self.mpc.v_solution)
    self.a_desired_trajectory = np.interp(CONTROL_N_T_IDX, T_IDXS_MPC, self.mpc.a_solution)
    self.j_desired_trajectory = np.interp(CONTROL_N_T_IDX, T_IDXS_MPC[:-1], self.mpc.j_solution)

    # TODO counter is only needed because radar is glitchy, remove once radar is gone
    self.fcw = self.mpc.crash_cnt > 2 and not sm['carState'].standstill
    if self.fcw:
      cloudlog.info("FCW triggered")

    action_t = ntune_scc_get('longActuatorDelay') + DT_MDL
    output_a_target_mpc = get_accel_from_plan_rom(self.v_desired_trajectory, self.a_desired_trajectory, CONTROL_N_T_IDX,
                                                  action_t=action_t)
    output_should_stop_mpc = should_stop(v_ego, output_a_target_mpc)
    curve_offset = self.curve_speed.update(sm['modelV2'], sm['liveParameters'].roll)
    a_model = sm['modelV2'].action.desiredAcceleration
    output_a_target_e2e = self.model_stop.update(v_ego, a_model, sm['modelV2'],
                                                 (sm['radarState'].leadOne, sm['radarState'].leadTwo),
                                                 ntune_stop_distance()) + curve_offset
    output_should_stop_e2e = sm['modelV2'].action.shouldStop

    v_predicted, a_hill = self.cruise_speed.update(v_ego)
    self.a_cruise = get_cruise_accel(v_cruise, v_predicted, self.a_cruise, self.output_a_target, self.dt, a_cruise_min, a_hill)
    cruise_should_stop = should_stop(v_ego, self.a_cruise)

    # every personality (ECO the least, SPORT the most) boosts the model's accel while its plan runs ahead of the current
    # speed and no curve slowdown is on
    # (a sharp curve holds it back without the extra braking too)
    output_a_target_e2e = self.accel_boost.update(sm, output_a_target_e2e, curve_offset or -float(self.curve_speed.sharp))

    j_start = np.interp(v_ego, J_CRUISE_BP, J_CRUISE_VALS) * self.dt
    if self.early_start:
      # in the model's place: the car's start accel, as longcontrol's start (the cruise accel is wound up at a standstill)
      self.a_start = self.CP.startAccel * (self.lead_start_part if sm['radarState'].leadOne.status else 1.0)
      output_a_target_e2e = self.a_start
      output_should_stop_e2e = False
    elif self.start_handover:
      # the start accel until the car is off, then down to the model's at the cruise jerk
      if v_ego > START_HOLD_V_EGO:
        self.a_start -= j_start
      self.start_handover = bool(0.0 <= a_model and output_a_target_e2e < self.a_start)
      if self.start_handover:
        output_a_target_e2e = self.a_start
    output_a_target_e2e = self.lead_start_cap.update(output_a_target_e2e, self.CP.startAccel, self.lead_start_part,
                                                     sm['radarState'].leadOne.status, sm['carState'].standstill,
                                                     v_ego > LEAD_OFF_V_EGO, reset_state, j_start)

    lead = sm['radarState'].leadOne
    follow_distance = t_follow * v_ego + ntune_scc_get('stopDistance')  # at the lead's speed
    output_a_target_e2e = self.lead_catchup.update(
      output_a_target_e2e, a_model, output_should_stop_e2e, sm['modelV2'].velocity.x, v_ego, lead, follow_distance,
      min(output_a_target_mpc, self.a_cruise),
      self.lead_catchup_on and not (reset_state or self.early_start or self.start_handover or self.curve_speed.sharp
                                    or sm['carState'].leftBlinker or sm['carState'].rightBlinker))

    candidates = [(output_a_target_mpc, self.mpc.source, output_should_stop_mpc),
                  (self.a_cruise, LongitudinalPlanSource.cruise, cruise_should_stop)]
    if self.autospeed:
      candidates.append((output_a_target_e2e, LongitudinalPlanSource.e2e, output_should_stop_e2e))

    output_a_target, self.mpc.source, _ = min(candidates, key=lambda c: c[0])
    if parallax_accel is not None and self.autospeed and v_ego > PARALLAX_V_MIN and not reset_state:
      parallax_accel = max(parallax_accel, PARALLAX_A_MIN)
      if parallax_accel < output_a_target:
        output_a_target, self.mpc.source = parallax_accel, LongitudinalPlanSource.e2e
    if output_a_target > 0. and not reset_state:
      output_a_target = min(output_a_target, limit_accel_in_turns(
        v_ego, get_future_curvature(sm['modelV2'], sm['controlsState'].desiredCurvature), [ACCEL_MIN, ACCEL_MAX], A_LAT_MAX,
        model_msg=sm['modelV2'], v_cruise=v_cruise, current_curvature=sm['controlsState'].curvature)[1])
    self.output_should_stop = any(stop for _, _, stop in candidates)
    # crawling up close to a stopped lead -> stop now,
    # the car barely follows small decel requests below ~2 km/h and the plan keeps re-solving from the crawl
    if (lead.status and lead.dRel < CLOSE_STOP_DIST and lead.vLead < CLOSE_STOP_V_LEAD and
        v_ego < CLOSE_STOP_V_EGO and output_a_target_mpc < 0.):
      self.output_should_stop = True
    # the last of a stop: the brake holds from here on instead of letting go and creeping
    if self.autospeed and v_ego < STOP_V_EGO and output_a_target < 0. and not (self.early_start or self.start_handover):
      vel, acc = sm['modelV2'].velocity.x, sm['modelV2'].acceleration.x
      if len(vel) and get_accel_from_plan(vel, acc, ModelConstants.T_IDXS, action_t=action_t, vEgoStopping=STOP_V_EGO)[1]:
        self.output_should_stop = True
    a_prev = self.output_a_target
    self.output_a_target = float(np.clip(output_a_target, ACCEL_MIN, ACCEL_MAX))
    self.cruise_speed.follow(a_prev, self.output_a_target)

    if not self.autospeed:
      self.curve_display.reset()
    v_curve = 0.0 if reset_state or not self.autospeed else self.curve_display.update(sm['modelV2'], sm['liveParameters'].roll, v_ego, self.output_a_target,
                                                                self.mpc.source == LongitudinalPlanSource.e2e)
    self.curve_kph = v_curve * CV.MS_TO_KPH / (vCluRatio if vCluRatio > 0.5 else 1.0)
