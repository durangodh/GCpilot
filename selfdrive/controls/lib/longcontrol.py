"""Longitudinal control: the phone ROM's (its longcontrol.py): the state machine (stopping, starting: waits for the
lead to move away) and the accel PID (accel error with the car's ki, the Hyundai brake and slope
compensation). Standard and sport stop the same, as the phone ROM, held at the reference's -0.5 m/s^2.

update() keeps this controlsd's call (the plan message, its age, radarState) and returns the plan's accel and jerk now
for the actuators' log.

The start behind a lead waits and pushes off by nTune's level (LeadStartLevel, lead_start.py), read once a second.
With no lead (a red light) the brake is let off only once the plan's go has lasted (GO_HOLD_S).
"""
import numpy as np
from cereal import car, log
from openpilot.common.realtime import DT_CTRL
from openpilot.common.params import Params
from openpilot.common.pid import PIDController
from openpilot.selfdrive.controls.lib.lead_start import LEAD_START_V, LeadStartWait, read_lead_start
from openpilot.selfdrive.controls.ntune import ntune_scc_get

# the phone ROM's: the car delivers less braking than requested by a varying amount (0.16-0.48 m/s^2 in stop-and-go),
# which decides how close it stops behind the lead. Compare the request from the actuator delay ago with
# the measured accel and add the missing braking. Hyundai only: measured there, and the cars with a longitudinal
# integrator (kiV) or their own accel PID in the car controller (Toyota) already close this loop.
BRAKE_COMP_KI = 0.5     # 1/s
BRAKE_COMP_MAX = 0.5    # m/s^2
BRAKE_COMP_DECAY = 1.0  # m/s^2 per s when not braking
BRAKE_COMP_MIN_SPEED = 0.5  # m/s

SLOPE_COMP_GAIN = 0.4
SLOPE_COMP_MAX = 0.5        # m/s^2
SLOPE_COMP_FULL_DECEL = -0.5  # m/s^2
SLOPE_COMP_SPEED_BP = [15., 20.]  # m/s
SLOPE_EST_TAU = 1.0         # s
SLOPE_EST_LIMIT = 1.5       # m/s^2

# the last stop: the reference's stopping hold (its StoppingAccel default and base stoppingDecelRate), not the car's
# stop accel (-2.0) the phone ROM squeezes down to
STOPPING_ACCEL = -0.5      # m/s^2
STOPPING_DECEL_RATE = 0.8  # m/s^2/s while trying to stop
# standing with no lead (a red light) the model's stop wobbles: one frame of go let the brake off and pushed off at the
# start accel, then braked again. The go has to last this long before the brake is let off
GO_HOLD_S = 0.75

LongCtrlState = car.CarControl.Actuators.LongControlState


def long_control_state_trans(CP, active, long_control_state, v_ego, should_stop, brake_pressed, cruise_standstill, lead=None,
                             start_wait=False):
  starting_condition = (not should_stop and
                        not cruise_standstill and
                        not brake_pressed and
                        not start_wait)

  # don't start until the lead is moving away
  if lead is not None and lead.status:
    starting_condition = starting_condition and lead.vLeadK > LEAD_START_V

  # kick off with startAccel until the car moves
  started_condition = v_ego > CP.vEgoStarting
  start_state = LongCtrlState.starting if CP.startingState else LongCtrlState.pid

  if not active:
    long_control_state = LongCtrlState.off

  else:
    if long_control_state == LongCtrlState.off:
      if not starting_condition:
        long_control_state = LongCtrlState.stopping
      else:
        long_control_state = start_state

    elif long_control_state == LongCtrlState.stopping:
      if starting_condition:
        long_control_state = start_state

    elif long_control_state in (LongCtrlState.starting, LongCtrlState.pid):
      if should_stop:
        long_control_state = LongCtrlState.stopping
      elif started_condition:
        long_control_state = LongCtrlState.pid

  return long_control_state


class LongControl:
  def __init__(self, CP):
    self.CP = CP
    self.long_control_state = LongCtrlState.off
    self.pid = PIDController(0.0, (CP.longitudinalTuning.kiBP, CP.longitudinalTuning.kiV),
                             rate=1 / DT_CTRL)
    self.last_output_accel = 0.0
    self.brake_comp_enabled = CP.brand == "hyundai" and not any(CP.longitudinalTuning.kiV)
    self.brake_comp = 0.0
    self.a_target_hist = []
    self.slope_accel = 0.0
    self.params = Params()
    self.lead_start = LeadStartWait(DT_CTRL)
    self.start_part_level = 1.0  # nTune's part of the start accel behind a lead
    self.start_part = 1.0        # this start's
    self.level_read_t = 0.0
    self.go_t = 0.0

  def reset(self):
    self.pid.reset()
    self.brake_comp = 0.0
    self.a_target_hist = []

  def update_lead_start(self, CS, lead):
    """the start behind a lead still waits (nTune's level); never while the car rolls"""
    self.level_read_t -= DT_CTRL
    if self.level_read_t <= 0.0:
      self.level_read_t = 1.0
      self.lead_start.wait, self.start_part_level = read_lead_start(self.params)
    self.lead_start.update(lead)
    return CS.vEgo <= self.CP.vEgoStarting and self.lead_start.waiting(lead)

  def update_go_wait(self, CS, should_stop, lead):
    """held at a standstill with no lead: the plan's go has not lasted yet"""
    held = self.long_control_state == LongCtrlState.stopping and CS.vEgo <= self.CP.vEgoStarting and not (lead is not None and lead.status)
    self.go_t = self.go_t + DT_CTRL if held and not should_stop else 0.0
    return held and self.go_t < GO_HOLD_S - 1e-6

  def update_brake_comp(self, CS, a_target):
    if not self.brake_comp_enabled:
      return 0.
    delay_n = max(int(round(ntune_scc_get('longActuatorDelay') / DT_CTRL)), 1)
    self.a_target_hist.append(a_target)
    del self.a_target_hist[:-(delay_n + 1)]
    a_expected = self.a_target_hist[0] if len(self.a_target_hist) > delay_n else a_target

    if a_target < 0. and a_expected < 0. and CS.vEgo > BRAKE_COMP_MIN_SPEED:
      self.brake_comp += BRAKE_COMP_KI * (CS.aEgo - a_expected) * DT_CTRL
    else:
      self.brake_comp -= BRAKE_COMP_DECAY * DT_CTRL
    self.brake_comp = float(np.clip(self.brake_comp, 0., BRAKE_COMP_MAX))
    return self.brake_comp

  def update_slope_est(self, CS):
    if not (self.brake_comp_enabled and CS.exState.aBasisValid):
      self.slope_accel = 0.
      return
    alpha = DT_CTRL / (SLOPE_EST_TAU + DT_CTRL)
    self.slope_accel += alpha * ((CS.exState.aBasis - CS.aEgo) - self.slope_accel)
    self.slope_accel = float(np.clip(self.slope_accel, -SLOPE_EST_LIMIT, SLOPE_EST_LIMIT))

  def get_slope_comp(self, a_target, v_ego):
    weight = float(np.interp(a_target, [SLOPE_COMP_FULL_DECEL, 0.], [1., 0.]) * np.interp(v_ego, SLOPE_COMP_SPEED_BP, [1., 0.]))
    return min(SLOPE_COMP_GAIN * max(-self.slope_accel, 0.) * weight, SLOPE_COMP_MAX)

  def update(self, active, CS, long_plan, accel_limits, t_since_plan=0., radarState=None,
             personality=log.LongitudinalPersonality.standard):
    """Update longitudinal control. This updates the state machine and runs a PID loop"""
    a_target = long_plan.aTarget
    lead = radarState.leadOne if radarState is not None else None
    self.pid.neg_limit = accel_limits[0]
    self.pid.pos_limit = accel_limits[1]
    self.update_slope_est(CS)

    start_wait = self.update_lead_start(CS, lead)
    start_wait = self.update_go_wait(CS, long_plan.shouldStop, lead) or start_wait
    prev_state = self.long_control_state
    self.long_control_state = long_control_state_trans(self.CP, active, self.long_control_state, CS.vEgo,
                                                       long_plan.shouldStop, CS.brakePressed, CS.cruiseState.standstill,
                                                       lead, start_wait)
    if self.long_control_state == LongCtrlState.off:
      self.reset()
      output_accel = 0.

    elif self.long_control_state == LongCtrlState.stopping:
      output_accel = self.last_output_accel
      if output_accel > STOPPING_ACCEL:
        output_accel = min(output_accel, 0.0)
        output_accel -= STOPPING_DECEL_RATE * DT_CTRL
      self.reset()

    elif self.long_control_state == LongCtrlState.starting:
      if prev_state != LongCtrlState.starting:
        self.start_part = self.start_part_level if self.lead_start.behind_lead(lead) else 1.0
      output_accel = self.CP.startAccel * self.start_part
      self.reset()

    else:  # LongCtrlState.pid
      error = a_target - CS.aEgo
      output_accel = self.pid.update(error, speed=CS.vEgo,
                                     feedforward=a_target)
      output_accel -= self.update_brake_comp(CS, a_target) + self.get_slope_comp(a_target, CS.vEgo)

    self.last_output_accel = np.clip(output_accel, accel_limits[0], accel_limits[1])
    return self.last_output_accel, a_target, long_plan.jTargetNow
